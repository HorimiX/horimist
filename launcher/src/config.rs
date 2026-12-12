//! The launcher's settings and the builds it knows, kept in <state dir>/launcher.json. Paths only: nothing of the
//! game, the keys or the saves is stored.
use serde::{Deserialize, Serialize};
use std::fs;
use std::path::{Path, PathBuf};

use crate::paths;

#[derive(Serialize, Deserialize, Clone, Debug)]
#[serde(default)]
pub struct Config {
    /// Install folders the launcher shows, each holding a totk-install.json.
    pub installs: Vec<String>,
    /// The install Play starts; the first one when unset.
    pub default: Option<String>,
    /// Launcher language (a catalog name of installer/text); unset follows Windows.
    pub ui_lang: Option<String>,
    /// What the launcher does once the game started: "close", "minimize" or "stay".
    pub on_play: String,
    /// Where new builds go; unset is %USERPROFILE%\Games\TotK Recomp.
    pub builds_dir: Option<String>,
    /// Transparency and animations: "system", "on" or "off".
    pub motion: String,
    /// Builds the recommended settings were offered for once (autoconf.rs), so the offer does not come back.
    pub offered: Vec<String>,
    /// The game's own loading window (runtime/loadwin.c) when Play starts it; off by default, so only the game window
    /// shows (TOTK_LOADING_WINDOW=0 in setup::play).
    pub loading_window: bool,
    /// Asks GitHub for a newer Horimist release at start (updates.rs); on by default.
    pub check_updates: bool,
}

impl Default for Config {
    fn default() -> Self {
        Config { installs: vec![], default: None, ui_lang: None, on_play: "close".into(), builds_dir: None, motion: "system".into(), offered: vec![], loading_window: false, check_updates: true }
    }
}

fn file() -> PathBuf {
    paths::state_dir().join("launcher.json")
}

pub fn is_install(p: &Path) -> bool {
    p.join("totk-install.json").is_file()
}

/// The settings, with the install folder the installer's window last used added the first time (installer/recent.py
/// keeps it), so a player who built with the old window finds the game on the launcher's first start.
pub fn load() -> Config {
    let path = file();
    let existed = path.is_file();
    let mut c: Config = fs::read_to_string(&path).ok().and_then(|s| serde_json::from_str(&s).ok()).unwrap_or_default();
    if !existed {
        if let Some(dest) = recent_dest() {
            if is_install(Path::new(&dest)) && !c.installs.contains(&dest) {
                c.installs.push(dest);
            }
        }
        let _ = save(&c);
    }
    c.installs.retain(|p| Path::new(p).is_dir());
    c
}

pub fn save(c: &Config) -> Result<(), String> {
    let path = file();
    fs::create_dir_all(path.parent().unwrap()).map_err(|e| e.to_string())?;
    let tmp = path.with_extension("json.tmp");
    fs::write(&tmp, serde_json::to_string_pretty(c).unwrap()).map_err(|e| e.to_string())?;
    fs::rename(&tmp, &path).map_err(|e| e.to_string())
}

/// The installer window's last paths (installer/recent.py): dest, exefs, romfs, fonts. Paths only.
pub fn recent() -> serde_json::Value {
    fs::read_to_string(paths::setup_recent()).ok().and_then(|s| serde_json::from_str(&s).ok()).unwrap_or(serde_json::Value::Null)
}

fn recent_dest() -> Option<String> {
    recent().get("dest").and_then(|v| v.as_str()).map(String::from)
}
