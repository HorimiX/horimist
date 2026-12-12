//! Running the installer: `python -m installer ...` in the release folder, its JSON events (installer/events.py)
//! passed to the page as they come, and cancelling it the way the installer's own window does
//! (installer/guilogic.py, Process and send_break).
use serde::Deserialize;
use std::io::{BufRead, BufReader};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::Mutex;
use tauri::{AppHandle, Emitter};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

use crate::{paths, util};

/// The pid of the running installer, if any.
static RUNNING: Mutex<Option<u32>> = Mutex::new(None);

#[derive(Deserialize)]
pub struct Options {
    pub dest: String,
    /// The dumped ExeFS folder and RomFS (folder or raw image), installer/cli.py --exefs and --romfs.
    pub exefs: Option<String>,
    pub romfs: Option<String>,
    /// The player's own six shared font files for Chinese and Korean text (--fonts); without it the setup downloads
    /// Noto Sans CJK.
    #[serde(default)]
    pub fonts: Option<String>,
    pub lang: Option<String>,
    #[serde(default)]
    pub dlss: bool,
    #[serde(default)]
    pub fsr: bool,
}

pub fn command(root: &Path, o: &Options) -> Command {
    let mut c = Command::new(paths::python(root));
    c.arg("-m").arg("installer").arg("--dest").arg(&o.dest);
    for (flag, value) in [("--exefs", &o.exefs), ("--romfs", &o.romfs), ("--fonts", &o.fonts), ("--lang", &o.lang)] {
        if let Some(v) = value.as_ref().filter(|v| !v.is_empty()) {
            c.arg(flag).arg(v);
        }
    }
    if o.dlss {
        c.arg("--dlss");
    }
    if o.fsr {
        c.arg("--fsr");
    }
    c.current_dir(root)
        .env("PYTHONIOENCODING", "utf-8")
        .env("PYTHONUTF8", "1")
        .env("PYTHONUNBUFFERED", "1")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    // Its own process group, so a Ctrl+Break reaches it and the tools it runs, and no console window.
    #[cfg(windows)]
    c.creation_flags(util::CREATE_NEW_PROCESS_GROUP | util::CREATE_NO_WINDOW);
    c
}

/// Starts the installer and sends "setup-event" (one parsed JSON event), "setup-line" (any other output, for the
/// log) and finally "setup-exit" (the exit code: 0 done, 1 failed, 2 bad command line, 3 cancelled).
pub fn start(app: AppHandle, root: PathBuf, o: Options) -> Result<(), String> {
    let mut running = RUNNING.lock().unwrap();
    if running.is_some() {
        return Err("already_running".into());
    }
    std::fs::create_dir_all(&o.dest).map_err(|e| e.to_string())?;
    let mut child = command(&root, &o).spawn().map_err(|e| e.to_string())?;
    *running = Some(child.id());
    let stdout = child.stdout.take().unwrap();
    let stderr = child.stderr.take().unwrap();
    let err_app = app.clone();
    std::thread::spawn(move || {
        for line in BufReader::new(stderr).lines().map_while(Result::ok) {
            let _ = err_app.emit("setup-line", line);
        }
    });
    std::thread::spawn(move || {
        for line in BufReader::new(stdout).lines().map_while(Result::ok) {
            let t = line.trim();
            match t.starts_with('{').then(|| serde_json::from_str::<serde_json::Value>(t).ok()).flatten() {
                Some(event) if event.get("type").and_then(|v| v.as_str()).is_some() => {
                    let _ = app.emit("setup-event", event);
                }
                _ => {
                    let _ = app.emit("setup-line", line);
                }
            }
        }
        let code = child.wait().ok().and_then(|s| s.code()).unwrap_or(1);
        *RUNNING.lock().unwrap() = None;
        let _ = app.emit("setup-exit", code);
    });
    Ok(())
}

/// Ctrl+Break to the installer's process group; it records what finished and exits with code 3. The launcher has no
/// console, so a short helper attaches to the installer's console to send it, as installer/guilogic.py does.
#[cfg(windows)]
const BREAK: &str = "import ctypes, sys, time\nk = ctypes.windll.kernel32\npid = int(sys.argv[1])\nk.FreeConsole()\nif k.AttachConsole(pid):\n    k.SetConsoleCtrlHandler(None, True)\n    k.GenerateConsoleCtrlEvent(1, pid)\n    time.sleep(1)\n    k.FreeConsole()\nelse:\n    sys.exit(1)\n";

pub fn cancel(root: &Path) -> Result<(), String> {
    let Some(pid) = *RUNNING.lock().unwrap() else { return Ok(()) };
    #[cfg(windows)]
    {
        let ok = util::quiet(paths::python(root)).arg("-c").arg(BREAK).arg(pid.to_string()).status().map(|s| s.success()).unwrap_or(false);
        if ok { Ok(()) } else { Err("cancel_failed".into()) }
    }
    #[cfg(not(windows))]
    {
        let _ = root;
        Command::new("kill").args(["-TERM", &format!("-{}", pid)]).status().map(|_| ()).map_err(|e| e.to_string())
    }
}

pub fn running() -> bool {
    RUNNING.lock().unwrap().is_some()
}

/// Starts the game from its install folder, on its own: closing the launcher does not stop it.
pub fn play(path: &Path) -> Result<(), String> {
    let exe = crate::installs::game_exe(path);
    if !exe.is_file() {
        return Err("no_game".into());
    }
    let mut c = Command::new(exe);
    c.current_dir(path).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
    // Another save profile than the main one: the game takes its profile folder from TOTK_PROFILE_DIR (runtime/main.c
    // portable_paths, the environment before totk.ini). A restart the game starts itself inherits it.
    match crate::profiles::selected(path).1 {
        Some(dir) => c.env("TOTK_PROFILE_DIR", dir),
        None => c.env_remove("TOTK_PROFILE_DIR"),
    };
    // The game's loading window: off unless the launcher's setting turns it on. The environment comes before totk.ini
    // (runtime/cfg.c), and builds before loading_window ignore it and keep their window.
    c.env("TOTK_LOADING_WINDOW", if crate::config::load().loading_window { "1" } else { "0" });
    #[cfg(windows)]
    c.creation_flags(util::DETACHED_PROCESS | util::CREATE_NEW_PROCESS_GROUP);
    c.spawn().map(|_| ()).map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn command_passes_exefs_romfs() {
        let o = Options {
            dest: "D:/Games/Horimist".into(),
            exefs: Some("E:/dump/ExeFS".into()),
            romfs: Some("E:/dump/RomFS".into()),
            fonts: None,
            lang: Some("fr".into()),
            dlss: true,
            fsr: false,
        };
        let c = command(Path::new("."), &o);
        let args: Vec<String> = c.get_args().map(|a| a.to_string_lossy().to_string()).collect();
        let pos = |flag: &str| args.iter().position(|a| a == flag).map(|i| args[i + 1].clone());
        assert_eq!(pos("--exefs").as_deref(), Some("E:/dump/ExeFS"));
        assert_eq!(pos("--romfs").as_deref(), Some("E:/dump/RomFS"));
        assert_eq!(pos("--lang").as_deref(), Some("fr"));
        for gone in ["--keys", "--base", "--update", "--firmware", "--fonts", "--fsr"] {
            assert!(!args.iter().any(|a| a == gone), "{gone} in {args:?}");
        }
        assert!(args.iter().any(|a| a == "--dlss"));
    }
}
