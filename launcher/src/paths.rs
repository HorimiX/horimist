//! Where things are: the release folder the launcher works from, the Python that runs the installer, the launcher's
//! own state folder and the player's folders.
use std::env;
use std::path::{Path, PathBuf};

/// The release folder (or repository checkout) whose `installer/` builds the game: HORIMIST_ROOT when it names one,
/// else the nearest folder at or above the launcher's own exe that holds `installer/__main__.py`. In a release the
/// launcher sits in that folder; in a repository it runs from `launcher/target/<profile>/`.
pub fn root() -> Option<PathBuf> {
    if let Ok(r) = env::var("HORIMIST_ROOT") {
        let p = PathBuf::from(r);
        if p.join("installer").join("__main__.py").is_file() {
            return Some(p);
        }
    }
    let exe = env::current_exe().ok()?;
    let mut dir = exe.parent();
    while let Some(d) = dir {
        if d.join("installer").join("__main__.py").is_file() {
            return Some(d.to_path_buf());
        }
        dir = d.parent();
    }
    None
}

/// The Python that runs `python -m installer`, picked as installer/layout.py picks the one for its tools: the
/// release's own, else the repository's copy of the embeddable Python the release ships, else the one on PATH.
pub fn python(root: &Path) -> PathBuf {
    let candidates = [
        root.join("python").join("python.exe"),
        root.join("python").join("bin").join("python3"),
        root.join("build").join("py314-embed").join("py").join("python.exe"),
        root.join(".venv-py314").join("Scripts").join("python.exe"),
    ];
    for c in candidates {
        if c.is_file() {
            return c;
        }
    }
    PathBuf::from(if cfg!(windows) { "python" } else { "python3" })
}

/// The release string of the root (its VERSION file), as the installer reports it.
pub fn release(root: &Path) -> Option<String> {
    std::fs::read_to_string(root.join("VERSION")).ok().map(|s| s.trim().to_string())
}

/// The launcher's state folder: %LOCALAPPDATA%\Horimist on Windows, $XDG_STATE_HOME/horimist elsewhere.
pub fn state_dir() -> PathBuf {
    if cfg!(windows) {
        let base = env::var_os("LOCALAPPDATA").map(PathBuf::from).unwrap_or_else(|| home().join("AppData").join("Local"));
        base.join("Horimist")
    } else {
        let base = env::var_os("XDG_STATE_HOME").map(PathBuf::from).unwrap_or_else(|| home().join(".local").join("state"));
        base.join("horimist")
    }
}

/// The file where the installer's window keeps the last paths it ran with (installer/recent.py).
pub fn setup_recent() -> PathBuf {
    if cfg!(windows) {
        let base = env::var_os("LOCALAPPDATA").map(PathBuf::from).unwrap_or_else(|| home().join("AppData").join("Local"));
        base.join("TotK Recomp").join("setup.json")
    } else {
        let base = env::var_os("XDG_STATE_HOME").map(PathBuf::from).unwrap_or_else(|| home().join(".local").join("state"));
        base.join("totk-recomp").join("setup.json")
    }
}

pub fn home() -> PathBuf {
    env::var_os(if cfg!(windows) { "USERPROFILE" } else { "HOME" }).map(PathBuf::from).unwrap_or_default()
}

/// Where "Back up now" writes: Documents\Horimist\Saves.
pub fn backups_dir() -> PathBuf {
    home().join("Documents").join("Horimist").join("Saves")
}

/// Where new builds go by default: %USERPROFILE%\Games\TotK Recomp.
pub fn default_builds_dir() -> PathBuf {
    home().join("Games").join("TotK Recomp")
}

/// A path for display, with the home folder written as %USERPROFILE% (or ~), so screenshots of the window that
/// players share in bug reports do not show their user name.
pub fn display(p: &Path) -> String {
    let s = p.to_string_lossy().to_string();
    let h = home().to_string_lossy().to_string();
    if !h.is_empty() && s.len() >= h.len() && s[..h.len()].eq_ignore_ascii_case(&h) {
        let tag = if cfg!(windows) { "%USERPROFILE%" } else { "~" };
        return format!("{}{}", tag, &s[h.len()..]);
    }
    s
}
