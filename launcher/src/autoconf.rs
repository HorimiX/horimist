//! Recommended settings for this PC (the first start of a build, and Settings > Graphics): from the graphics card with
//! the most video memory, the RAM and the main screen's size, one of the game's quality presets (graphics.rs) and its
//! scene upscaler. The tiers below are a first guess written from the presets' contents (what each draws further away
//! and sharper), not measured on other PCs; the page says so and the player can pick another preset at any time.
use serde::Serialize;
use std::path::Path;

use crate::{graphics, ini, memory, util};

#[derive(Serialize, Clone, Debug, PartialEq)]
pub struct Gpu {
    pub name: String,
    pub vram_mib: u64,
}

#[derive(Serialize, Debug, PartialEq)]
pub struct Recommendation {
    pub gpu: Option<Gpu>,
    pub ram_mib: u64,
    pub screen: (u32, u32),
    /// A quality preset of graphics::PRESETS.
    pub preset: String,
    /// scene_upscaler: off, dlss or fsr3.
    pub upscaler: String,
    /// The DLSS or FSR mode (dlss = ...), when an upscaler is chosen.
    pub mode: Option<String>,
    /// Whether the build knows the presets and the scene upscaler (builds after 0.5.2-rc1).
    pub supported: bool,
}

/// The display adapters Windows lists under the display class key, with the video memory their driver reports
/// (HardwareInformation.qwMemorySize, else the 32-bit MemorySize).
#[cfg(windows)]
pub fn gpus() -> Vec<Gpu> {
    use windows_sys::Win32::System::Registry::{RegGetValueW, HKEY_LOCAL_MACHINE, RRF_RT_REG_BINARY, RRF_RT_REG_DWORD, RRF_RT_REG_QWORD, RRF_RT_REG_SZ};
    let wide = |s: &str| s.encode_utf16().chain([0]).collect::<Vec<u16>>();
    let mut out = vec![];
    for i in 0..32 {
        let key = wide(&format!(r"SYSTEM\CurrentControlSet\Control\Class\{{4d36e968-e325-11ce-bfc1-08002be10318}}\{i:04}"));
        let mut name = vec![0u16; 256];
        let mut len = (name.len() * 2) as u32;
        let ok = unsafe { RegGetValueW(HKEY_LOCAL_MACHINE, key.as_ptr(), wide("DriverDesc").as_ptr(), RRF_RT_REG_SZ, std::ptr::null_mut(), name.as_mut_ptr().cast(), &mut len) };
        if ok != 0 {
            continue;
        }
        let name = String::from_utf16_lossy(&name[..(len as usize / 2).saturating_sub(1)]);
        let mut q: u64 = 0;
        let mut qlen = 8u32;
        let mut vram = 0u64;
        if unsafe { RegGetValueW(HKEY_LOCAL_MACHINE, key.as_ptr(), wide("HardwareInformation.qwMemorySize").as_ptr(), RRF_RT_REG_QWORD | RRF_RT_REG_BINARY, std::ptr::null_mut(), (&mut q as *mut u64).cast(), &mut qlen) } == 0 {
            vram = q;
        } else {
            let mut d: u32 = 0;
            let mut dlen = 4u32;
            if unsafe { RegGetValueW(HKEY_LOCAL_MACHINE, key.as_ptr(), wide("HardwareInformation.MemorySize").as_ptr(), RRF_RT_REG_DWORD | RRF_RT_REG_BINARY, std::ptr::null_mut(), (&mut d as *mut u32).cast(), &mut dlen) } == 0 {
                vram = d as u64;
            }
        }
        if !name.is_empty() && !out.iter().any(|g: &Gpu| g.name == name) {
            out.push(Gpu { name, vram_mib: vram >> 20 });
        }
    }
    out
}

#[cfg(not(windows))]
pub fn gpus() -> Vec<Gpu> {
    vec![]
}

#[cfg(windows)]
fn screen() -> (u32, u32) {
    use windows_sys::Win32::UI::WindowsAndMessaging::{GetSystemMetrics, SM_CXSCREEN, SM_CYSCREEN};
    unsafe { (GetSystemMetrics(SM_CXSCREEN).max(0) as u32, GetSystemMetrics(SM_CYSCREEN).max(0) as u32) }
}

#[cfg(not(windows))]
fn screen() -> (u32, u32) {
    (1920, 1080)
}

/// The recommendation for a card, RAM and screen, and whether the build has the DLSS model next to totk.exe.
fn decide(gpu: Option<&Gpu>, ram_mib: u64, screen: (u32, u32), has_dlss: bool) -> (String, String, Option<String>) {
    let vram = gpu.map(|g| g.vram_mib).unwrap_or(0);
    let name = gpu.map(|g| g.name.to_ascii_lowercase()).unwrap_or_default();
    let pixels = screen.0 as u64 * screen.1 as u64;
    let four_k = pixels > 2560 * 1440 * 3 / 2;
    // Video memory first: the further and sharper presets keep more models and larger shadow maps; then RAM, which
    // the further draw distance of Ultra raises (the heaps grow with it, memory.rs).
    let mut tier = if vram >= 11 * 1024 && ram_mib >= 24 * 1024 {
        2
    } else if vram >= 7 * 1024 && ram_mib >= 12 * 1024 {
        1
    } else {
        0
    };
    let rtx = name.contains("nvidia") && name.contains("rtx");
    let (upscaler, mode) = if rtx && has_dlss {
        // DLSS: native anti-aliasing up to 1440p on a card with room, else its Quality mode.
        let mode = if !four_k && vram >= 11 * 1024 { "dlaa" } else { "quality" };
        ("dlss", Some(mode))
    } else if four_k && vram >= 4 * 1024 {
        // At 4K without DLSS the GPU limits the frame rate; FSR 3's Quality mode pays there (totk.ini.example).
        ("fsr3", Some("quality"))
    } else {
        ("off", None)
    };
    // 4K drawn at full size costs about twice 1440p: one tier lower unless an upscaler draws the scene smaller.
    if four_k && upscaler == "off" && tier > 0 {
        tier -= 1;
    }
    let preset = ["game", "high", "ultra"][tier];
    (preset.into(), upscaler.into(), mode.map(String::from))
}

pub fn recommend(install: &Path) -> Recommendation {
    let all = gpus();
    let gpu = all.iter().max_by_key(|g| g.vram_mib).cloned();
    let ram = memory::ram_mib();
    let scr = screen();
    let (preset, upscaler, mode) = decide(gpu.as_ref(), ram, scr, install.join("nvngx_dlss.dll").is_file());
    let supported = graphics::get(install).supported && ini::knows(install, "scene_upscaler", "SCENE_UPSCALER");
    Recommendation { gpu, ram_mib: ram, screen: scr, preset, upscaler, mode, supported }
}

/// Writes the recommendation into totk.ini: the preset's keys, scene_upscaler and its mode.
pub fn apply(install: &Path) -> Result<Recommendation, String> {
    if util::game_running() {
        return Err("game_running".into());
    }
    let r = recommend(install);
    if !r.supported {
        return Err("graphics_unsupported".into());
    }
    graphics::set(install, &r.preset)?;
    let mut text = ini::read(install);
    text = ini::set(&text, "display", "scene_upscaler", Some(&r.upscaler));
    if let Some(m) = &r.mode {
        text = ini::set(&text, "display", "dlss", Some(m));
    }
    ini::write(install, &text)?;
    Ok(r)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn g(name: &str, gib: u64) -> Gpu {
        Gpu { name: name.into(), vram_mib: gib * 1024 }
    }

    #[test]
    fn tiers() {
        let q = |gpu: Option<Gpu>, ram: u64, scr: (u32, u32), dlss: bool| decide(gpu.as_ref(), ram * 1024, scr, dlss);
        // The user's PC: RTX 5070 12 GB, 32 GB, 1440p, DLSS model present.
        assert_eq!(q(Some(g("NVIDIA GeForce RTX 5070", 12)), 31, (2560, 1440), true), ("ultra".into(), "dlss".into(), Some("dlaa".into())));
        // The same without the DLSS model: the game's own scaling.
        assert_eq!(q(Some(g("NVIDIA GeForce RTX 5070", 12)), 31, (2560, 1440), false), ("ultra".into(), "off".into(), None));
        // 8 GB card, 16 GB RAM, 1080p.
        assert_eq!(q(Some(g("AMD Radeon RX 7600", 8)), 16, (1920, 1080), false), ("high".into(), "off".into(), None));
        // At 4K without DLSS: FSR 3 Quality.
        assert_eq!(q(Some(g("AMD Radeon RX 7900 XTX", 24)), 32, (3840, 2160), false), ("ultra".into(), "fsr3".into(), Some("quality".into())));
        // An integrated GPU or none: the game's look.
        assert_eq!(q(Some(g("AMD Radeon(TM) Graphics", 0)), 16, (1920, 1080), false), ("game".into(), "off".into(), None));
        assert_eq!(q(None, 8, (1920, 1080), false), ("game".into(), "off".into(), None));
        // A big card held back by 16 GB of RAM.
        assert_eq!(q(Some(g("NVIDIA GeForce RTX 4080", 16)), 16, (2560, 1440), true), ("high".into(), "dlss".into(), Some("dlaa".into())));
    }
}
