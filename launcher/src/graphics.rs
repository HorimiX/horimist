//! The quality preset of a build (Settings, "Graphics"): the in-game menu's own presets (runtime/ui/menu.cpp
//! k_presets, Screen > Graphics), written into totk.ini the same way, so the menu and the launcher always show the same
//! one. A preset sets seven keys at once; the one the keys match is found from their values, as row_gfx_preset does,
//! so a key changed in the game or by hand shows as Custom.
use serde::Serialize;
use std::path::Path;

use crate::{ini, util};

/// The keys a preset sets, and their defaults when totk.ini leaves them out (runtime/cfg.c metas).
const KEYS: [(&str, &str); 7] = [
    ("shadow_res", "game"),
    ("shadow_scale", "1"),
    ("aniso", "game"),
    ("draw_distance", "100"),
    ("lod_steady", "0"),
    ("lod_distance", "100"),
    ("fog_strength", "100"),
];
/// runtime/ui/menu.cpp k_presets, in KEYS' order. Keep the two tables the same.
pub const PRESETS: [(&str, [&str; 7]); 4] = [
    ("game", ["game", "1", "game", "100", "0", "100", "100"]),
    ("high", ["2048", "2", "16", "115", "1", "150", "100"]),
    ("ultra", ["2048", "3", "16", "130", "1", "200", "75"]),
    ("max", ["2048", "3", "16", "130", "1", "250", "50"]),
];

#[derive(Serialize)]
pub struct Graphics {
    /// Whether the build's runtime has the presets (they came after 0.5.2-rc1).
    pub supported: bool,
    /// "game", "high", "ultra", "max", or "custom" when the keys match none.
    pub preset: String,
}

fn current(text: &str) -> String {
    let vals: Vec<String> = KEYS.iter().map(|&(k, d)| ini::value(text, k).filter(|v| !v.is_empty()).unwrap_or_else(|| d.into())).collect();
    PRESETS.iter().find(|(_, v)| v.iter().zip(&vals).all(|(a, b)| a == b)).map(|(n, _)| n.to_string()).unwrap_or_else(|| "custom".into())
}

fn supported(install: &Path) -> bool {
    ini::knows(install, "gfx_preset", "GFX_PRESET")
}

pub fn get(install: &Path) -> Graphics {
    Graphics { supported: supported(install), preset: current(&ini::read(install)) }
}

/// The text with a preset's keys written under [display], and gfx_preset as the in-game menu writes it.
fn apply(text: &str, name: &str) -> Option<String> {
    let (_, vals) = PRESETS.iter().find(|(n, _)| *n == name)?;
    let mut t = text.to_string();
    for ((k, _), v) in KEYS.iter().zip(vals) {
        t = ini::set(&t, "display", k, Some(v));
    }
    Some(ini::set(&t, "display", "gfx_preset", Some(name)))
}

pub fn set(install: &Path, name: &str) -> Result<(), String> {
    if util::game_running() {
        return Err("game_running".into());
    }
    if !supported(install) {
        return Err("graphics_unsupported".into());
    }
    let text = ini::read(install);
    let out = apply(&text, name).ok_or("bad_preset")?;
    ini::write(install, &out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn presets_round_trip() {
        // No key set: the game's defaults, which are the "game" preset.
        assert_eq!(current("[display]\nfov = 90\n"), "game");
        for (name, _) in PRESETS {
            let t = apply("[display]\nfov = 90\n# aniso = game\n", name).unwrap();
            assert_eq!(current(&t), name);
            assert!(t.contains("fov = 90") && t.contains("# aniso = game"), "other lines stay: {t}");
            assert_eq!(ini::value(&t, "gfx_preset").as_deref(), Some(name));
        }
        // One key moved by hand: Custom.
        let t = apply("", "ultra").unwrap();
        assert_eq!(current(&ini::set(&t, "display", "fog_strength", Some("80"))), "custom");
        assert!(apply("", "extreme").is_none());
    }

    /// The table must stay the in-game menu's: read it from runtime/ui/menu.cpp when the source is there.
    #[test]
    fn same_table_as_the_game_menu() {
        let src = Path::new(env!("CARGO_MANIFEST_DIR")).join("../runtime/ui/menu.cpp");
        let Ok(text) = std::fs::read_to_string(src) else { return };
        for (name, vals) in PRESETS {
            let quoted: Vec<String> = vals.iter().map(|v| format!("\"{v}\"")).collect();
            let row = format!("{{\"{name}\", {{{}}}}}", quoted.join(", "));
            assert!(text.contains(&row), "menu.cpp lacks {row}");
        }
        let keys: Vec<String> = KEYS.iter().map(|(k, _)| format!("\"TOTK_{}\"", k.to_uppercase())).collect();
        for k in keys {
            assert!(text.contains(&k), "menu.cpp k_preset_keys lacks {k}");
        }
    }
}
