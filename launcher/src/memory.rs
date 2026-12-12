//! The game's memory (Settings, "Game memory"): what the game asks for at start is its application pool, 3285 MiB as
//! shipped (runtime/memory.c DEFAULT_POOL), plus the room added to seven of its heaps, which the pool grows by
//! (runtime/resolution.c world_heaps and the texture heap). Unset, those grow with draw_distance above 100 %, each by
//! ((draw_distance / 100)^2 - 1) times its shipped size, at most 4096 MiB (world_heap_auto). The slider sets the total
//! instead: it writes the seven *_heap_extra_mb keys of totk.ini, split in the same proportions, so the value that
//! matches a draw distance gives what the automatic sizing gives.
use serde::Serialize;
use std::fs;
use std::path::Path;

use crate::{ini, util};

/// The shipped application pool, MiB (runtime/memory.c DEFAULT_POOL 0xCD500000).
pub const POOL_MIB: u64 = 0xCD5;
/// What one *_heap_extra_mb key takes at most (runtime/resolution.c world_heap_kib).
const HEAP_CAP_MIB: f64 = 4096.0;
/// The slider's ends: 4 GiB, and three quarters of the PC's RAM.
pub const MIN_MIB: u64 = 4096;
const STEP_MIB: u64 = 512;
/// The totk.ini keys and their heaps' shipped sizes in MiB (runtime/resolution.c world_heaps, TEX_HEAP_KIB); Actor's
/// share is its own 80 MiB, without the ActorInstanceHeap inside it.
const HEAPS: [(&str, f64); 7] = [
    ("terrain_heap_extra_mb", 291.0),
    ("cave_heap_extra_mb", 17.5),
    ("actor_heap_extra_mb", 80.0),
    ("actor_instance_heap_extra_mb", 376.0),
    ("graphics_heap_extra_mb", 197.0),
    ("va_heap_extra_mb", 1076.0),
    ("tex_heap_extra_mb", 495.0),
];
/// A comment line in totk.ini that says the keys above are the launcher's, and the total they were made for.
const MARK: &str = "# horimist_memory_mb =";

#[derive(Serialize)]
pub struct GameMemory {
    pub ram_mib: u64,
    pub min_mib: u64,
    pub max_mib: u64,
    pub step_mib: u64,
    /// The launcher's total, None when the game sizes its heaps itself.
    pub chosen_mib: Option<u64>,
    /// What the automatic sizing gives at this draw distance.
    pub auto_mib: u64,
    pub draw_distance: u32,
    /// Heap keys set in totk.ini by hand (not by the launcher): the slider replaces them.
    pub by_hand: bool,
    /// Whether the build reads the world heap keys: they came with draw_distance after 0.5.2-rc1, which knows only
    /// tex_heap_extra_mb.
    pub supported: bool,
}

/// Whether a build's runtime reads terrain_heap_extra_mb and the others: they came with draw_distance after
/// 0.5.2-rc1, which knows only tex_heap_extra_mb.
fn supported(install: &Path) -> bool {
    ini::knows(install, "terrain_heap_extra_mb", "TERRAIN_HEAP_EXTRA_MB")
}

/// The PC's RAM in MiB.
pub fn ram_mib() -> u64 {
    #[cfg(windows)]
    unsafe {
        use windows_sys::Win32::System::SystemInformation::{GlobalMemoryStatusEx, MEMORYSTATUSEX};
        let mut m: MEMORYSTATUSEX = std::mem::zeroed();
        m.dwLength = std::mem::size_of::<MEMORYSTATUSEX>() as u32;
        if GlobalMemoryStatusEx(&mut m) != 0 {
            return m.ullTotalPhys >> 20;
        }
        0
    }
    #[cfg(not(windows))]
    {
        fs::read_to_string("/proc/meminfo")
            .ok()
            .and_then(|s| s.lines().find(|l| l.starts_with("MemTotal:")).and_then(|l| l.split_whitespace().nth(1)?.parse::<u64>().ok()))
            .map(|kib| kib >> 10)
            .unwrap_or(0)
    }
}

pub fn max_mib(ram: u64) -> u64 {
    (ram * 3 / 4 / STEP_MIB * STEP_MIB).max(MIN_MIB)
}

/// The automatic room of each heap at a draw distance in percent (world_heap_auto).
fn auto_extras(pct: u32) -> Vec<u64> {
    let pct = pct.min(400) as f64;
    HEAPS
        .iter()
        .map(|&(_, mib)| if pct <= 100.0 { 0 } else { (mib * (pct * pct - 10000.0) / 10000.0).min(HEAP_CAP_MIB) as u64 })
        .collect()
}

/// The room of each heap for a total: the part above the shipped pool, shared in proportion to the heaps' sizes, a
/// heap at its 4096 MiB cap passing what it cannot take to the others.
pub fn split(total_mib: u64) -> Vec<u64> {
    let mut left = total_mib.saturating_sub(POOL_MIB) as f64;
    let mut out = vec![0f64; HEAPS.len()];
    let mut open: Vec<usize> = (0..HEAPS.len()).collect();
    while left > 0.5 && !open.is_empty() {
        let weight: f64 = open.iter().map(|&i| HEAPS[i].1).sum();
        let mut spent = 0.0;
        let mut still = vec![];
        for &i in &open {
            let want = left * HEAPS[i].1 / weight;
            let take = want.min(HEAP_CAP_MIB - out[i]);
            out[i] += take;
            spent += take;
            if out[i] < HEAP_CAP_MIB {
                still.push(i);
            }
        }
        left -= spent;
        if still.len() == open.len() {
            break;
        }
        open = still;
    }
    out.into_iter().map(|m| m as u64).collect()
}

fn mark(text: &str) -> Option<u64> {
    text.lines().find_map(|l| l.trim().strip_prefix(MARK)).and_then(|v| v.split_whitespace().next()?.parse().ok())
}

/// totk.ini with the heap keys and the mark taken out, and `lines` put under [mods] (a new [mods] at the end when the
/// file has none). Every other line, and the file's line ends, stay.
pub fn rewrite(text: &str, lines: &[String]) -> String {
    let nl = if text.contains("\r\n") { "\r\n" } else { "\n" };
    let mut kept: Vec<&str> = text
        .lines()
        .filter(|l| !l.trim().starts_with(MARK) && !ini::key_of(l).is_some_and(|k| HEAPS.iter().any(|&(h, _)| h == k)))
        .collect();
    let at = kept.iter().position(|l| l.trim().eq_ignore_ascii_case("[mods]"));
    let mut out: Vec<String> = kept.drain(..).map(String::from).collect();
    if !lines.is_empty() {
        match at {
            Some(i) => {
                for (n, l) in lines.iter().enumerate() {
                    out.insert(i + 1 + n, l.clone());
                }
            }
            None => {
                if out.last().is_some_and(|l| !l.trim().is_empty()) {
                    out.push(String::new());
                }
                out.push("[mods]".into());
                out.extend(lines.iter().cloned());
            }
        }
    }
    let mut s = out.join(nl);
    if text.ends_with('\n') || text.is_empty() {
        s.push_str(nl);
    }
    s
}

pub fn get(install: &Path) -> GameMemory {
    let text = fs::read_to_string(install.join("totk.ini")).unwrap_or_default();
    let draw_distance = ini::value(&text, "draw_distance").and_then(|v| v.parse().ok()).unwrap_or(100u32).clamp(10, 400);
    let chosen = mark(&text);
    let by_hand = chosen.is_none() && HEAPS.iter().any(|&(k, _)| ini::value(&text, k).is_some());
    let ram = ram_mib();
    GameMemory {
        ram_mib: ram,
        min_mib: MIN_MIB,
        max_mib: max_mib(ram),
        step_mib: STEP_MIB,
        chosen_mib: chosen,
        auto_mib: POOL_MIB + auto_extras(draw_distance).iter().sum::<u64>(),
        draw_distance,
        by_hand,
        supported: supported(install),
    }
}

/// Writes the total into the install's totk.ini (None: back to the automatic sizing). The game reads it at start.
pub fn set(install: &Path, total_mib: Option<u64>) -> Result<(), String> {
    if util::game_running() {
        return Err("game_running".into());
    }
    if !supported(install) {
        return Err("memory_unsupported".into());
    }
    let path = install.join("totk.ini");
    let text = fs::read_to_string(&path).unwrap_or_default();
    let lines: Vec<String> = match total_mib {
        None => vec![],
        Some(t) => {
            let t = t.clamp(MIN_MIB, max_mib(ram_mib()));
            let mut v = vec![format!("{MARK} {t}  (Horimist, Settings > Game memory: the heap room below)")];
            v.extend(HEAPS.iter().zip(split(t)).map(|(&(k, _), mib)| format!("{k} = {mib}")));
            v
        }
    };
    let tmp = path.with_extension("ini.horimist-tmp");
    fs::write(&tmp, rewrite(&text, &lines)).map_err(|e| e.to_string())?;
    fs::rename(&tmp, &path).map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn split_matches_the_automatic_sizing() {
        // At 200 % each heap grows by 3 times its size: the total that gives is what the split gives back.
        let auto = auto_extras(200);
        let total = POOL_MIB + auto.iter().sum::<u64>();
        for (a, s) in auto.iter().zip(split(total)) {
            assert!(a.abs_diff(s) <= 1, "{a} vs {s}");
        }
        assert!(split(POOL_MIB).iter().all(|&m| m == 0));
        // A heap at its cap passes the rest on, and nothing goes above 4096.
        let big = split(POOL_MIB + 20000);
        assert!(big.iter().all(|&m| m <= 4096));
        assert!(big.iter().sum::<u64>() >= 19990);
    }

    #[test]
    fn set_and_get_on_a_build() {
        let root = std::env::temp_dir().join(format!("horimist-mem-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(root.join("build-kit")).unwrap();
        fs::write(root.join("totk.ini"), "[display]
draw_distance = 200
[mods]
").unwrap();
        // A build whose kit does not know the keys refuses the setting and leaves totk.ini alone.
        fs::write(root.join("build-kit/totk.ini.example"), "# tex_heap_extra_mb = 0
").unwrap();
        assert!(!get(&root).supported);
        assert_eq!(set(&root, Some(8192)).unwrap_err(), "memory_unsupported");
        fs::write(root.join("build-kit/totk.ini.example"), "# terrain_heap_extra_mb = 0
").unwrap();
        let m = get(&root);
        assert!(m.supported && m.chosen_mib.is_none() && !m.by_hand);
        assert_eq!(m.draw_distance, 200);
        set(&root, Some(8192)).unwrap();
        let text = fs::read_to_string(root.join("totk.ini")).unwrap();
        assert_eq!(get(&root).chosen_mib, Some(8192));
        let sum: u64 = HEAPS.iter().map(|&(k, _)| ini::value(&text, k).unwrap().parse::<u64>().unwrap()).sum();
        assert!((8192 - POOL_MIB).abs_diff(sum) <= HEAPS.len() as u64, "{sum}");
        set(&root, None).unwrap();
        assert_eq!(fs::read_to_string(root.join("totk.ini")).unwrap(), "[display]
draw_distance = 200
[mods]
");
        fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn rewrite_keeps_the_rest() {
        let ini = "[display]\r\ndraw_distance = 200\r\n[mods]\r\n# tex_heap_extra_mb = 0\r\nTOTK_VA_HEAP_EXTRA_MB = 64\r\nfoo = 1\r\n";
        let lines = vec![format!("{MARK} 8192"), "va_heap_extra_mb = 900".to_string()];
        let out = rewrite(ini, &lines);
        assert_eq!(out, "[display]\r\ndraw_distance = 200\r\n[mods]\r\n# horimist_memory_mb = 8192\r\nva_heap_extra_mb = 900\r\n# tex_heap_extra_mb = 0\r\nfoo = 1\r\n");
        assert_eq!(mark(&out), Some(8192));
        assert_eq!(ini::value(&out, "va_heap_extra_mb").as_deref(), Some("900"));
        // Back to automatic: the keys and the mark go, the comment the game ships stays.
        assert_eq!(rewrite(&out, &[]), "[display]\r\ndraw_distance = 200\r\n[mods]\r\n# tex_heap_extra_mb = 0\r\nfoo = 1\r\n");
        // No [mods]: one is added at the end.
        assert_eq!(rewrite("[display]\nfov = 90\n", &["a = 1".into()]), "[display]\nfov = 90\n\n[mods]\na = 1\n");
    }
}
