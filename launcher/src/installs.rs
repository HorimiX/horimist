//! What the launcher reads from an install folder (the layout of docs/installer.md): totk-install.json, the saves
//! under profile/, the play time and the folder's sizes. Nothing here writes into the folder except the save
//! restore, which runs only while the game is closed.
use serde::Serialize;
use serde_json::Value;
use std::fs;
use std::path::{Path, PathBuf};

use crate::{paths, profiles, util};

#[derive(Serialize)]
pub struct Install {
    pub path: String,
    pub shown: String,
    /// The release that built it, e.g. "0.5.2-rc1+9109efab".
    pub release: String,
    /// "stable", "rc" or "nightly", from the release string.
    pub track: String,
    /// The game update it was built from, e.g. "1.4.3".
    pub game_version: Option<String>,
    /// The game language (a Switch language code).
    pub lang: Option<String>,
    /// When totk.exe was written (Unix seconds).
    pub built: Option<u64>,
    pub playtime: Option<u64>,
    pub upscalers: Vec<String>,
    /// totk.exe is there: the build finished.
    pub ready: bool,
}

pub fn track_of(release: &str) -> &'static str {
    let r = release.to_ascii_lowercase();
    if r.contains("nightly") || r.contains("-dev") {
        "nightly"
    } else if r.contains("-rc") {
        "rc"
    } else {
        "stable"
    }
}

fn state(p: &Path) -> Value {
    fs::read_to_string(p.join("totk-install.json")).ok().and_then(|s| serde_json::from_str(&s).ok()).unwrap_or(Value::Null)
}

fn exe(p: &Path) -> PathBuf {
    p.join(if cfg!(windows) { "totk.exe" } else { "totk" })
}

pub fn game_exe(p: &Path) -> PathBuf {
    exe(p)
}

/// The seconds of <profile>/playtime.txt ("total_seconds <n>", runtime/playtime.c).
pub fn playtime_in(prof: &Path) -> Option<u64> {
    let s = fs::read_to_string(prof.join("playtime.txt")).ok()?;
    let s = s.trim_start_matches('\u{feff}');
    s.split_whitespace().nth(1)?.parse().ok()
}

/// The played sessions of <profile>/playtime-sessions.txt (runtime/playtime.c): (start in Unix seconds, seconds
/// played), oldest first. Builds before it have no file: an empty list. Lines that do not read so are skipped.
pub fn sessions_in(prof: &Path) -> Vec<(i64, u64)> {
    let Ok(s) = fs::read_to_string(prof.join("playtime-sessions.txt")) else { return vec![] };
    s.lines()
        .filter_map(|l| {
            let mut w = l.split_whitespace();
            let start: i64 = w.next()?.parse().ok()?;
            let secs: u64 = w.next()?.parse().ok()?;
            (w.next().is_none() && start > 946_684_800 && secs < 7 * 24 * 3600).then_some((start, secs))
        })
        .collect()
}

/// NVIDIA Streamline's and NVIDIA's DLLs that frame_gen = dlssg loads from the install folder (runtime/vk_dlssg.cpp).
/// Horimist does not ship them: the player copies them from the Streamline SDK's bin/x64.
pub const DLSSG_FILES: [&str; 6] =
    ["sl.interposer.dll", "sl.common.dll", "sl.dlss_g.dll", "sl.reflex.dll", "sl.pcl.dll", "nvngx_dlssg.dll"];

/// The DLSS frame generation files missing from dir, in DLSSG_FILES order (empty: DLSS-G can load).
pub fn dlssg_missing(dir: &Path) -> Vec<&'static str> {
    DLSSG_FILES.iter().copied().filter(|f| !dir.join(f).is_file()).collect()
}

pub fn info(path: &str) -> Install {
    let p = Path::new(path);
    let st = state(p);
    let release = st.get("release").and_then(|v| v.as_str()).unwrap_or("unknown").to_string();
    let mut upscalers = vec![];
    if p.join("nvngx_dlss.dll").is_file() {
        upscalers.push("NVIDIA DLSS".to_string());
    }
    if p.join("amd_fidelityfx_upscaler_vk.dll").is_file() {
        upscalers.push("AMD FSR 4".to_string());
    }
    if dlssg_missing(p).is_empty() {
        upscalers.push("NVIDIA DLSS-G".to_string());
    }
    let built = fs::metadata(exe(p)).and_then(|m| m.modified()).ok().and_then(util::unix);
    Install {
        path: path.to_string(),
        shown: paths::display(p),
        track: track_of(&release).to_string(),
        release,
        game_version: st.get("version").and_then(|v| v.as_str()).map(String::from),
        lang: st.get("lang").and_then(|v| v.as_str()).map(String::from),
        built,
        playtime: playtime_in(&profiles::dir(p, Some(&profiles::selected(p).0)).unwrap_or_else(|_| p.join("profile"))),
        upscalers,
        ready: exe(p).is_file(),
    }
}

// ---- saves ------------------------------------------------------------------------------------------------------

#[derive(Serialize)]
pub struct Slot {
    pub index: usize,
    pub saved: Option<u64>,
    /// The picture the save holds (a JPEG inside caption.sav), as a data: URL.
    pub picture: Option<String>,
}

#[derive(Serialize)]
pub struct Backup {
    pub name: String,
    pub time: Option<u64>,
}

#[derive(Serialize)]
pub struct Saves {
    pub slots: Vec<Slot>,
    pub backups: Vec<Backup>,
    pub playtime: Option<u64>,
    /// The profile's sessions (sessions_in), for the statistics.
    pub sessions: Vec<(i64, u64)>,
    pub folder: Option<String>,
}

/// profile/save/<user id>: the one folder the game's account keeps its saves in (runtime/fs_host.c).
/// The account's save folder, profile/save/<uid>: the runtime names it with the 32 hex digits of the user id
/// (runtime/fs_host.c, the save root), so a folder a broken restore left beside it is never taken.
fn user_dir(prof: &Path) -> Option<PathBuf> {
    let uid = |d: &PathBuf| d.file_name().map(|n| n.len() == 32 && n.to_string_lossy().bytes().all(|b| b.is_ascii_hexdigit())).unwrap_or(false);
    let mut dirs: Vec<PathBuf> = fs::read_dir(prof.join("save")).ok()?.flatten().map(|e| e.path()).filter(|d| d.is_dir() && uid(d)).collect();
    dirs.sort();
    dirs.into_iter().next()
}

/// The JPEG inside a caption.sav: from its start marker to its last end marker.
fn picture(caption: &Path) -> Option<String> {
    let b = fs::read(caption).ok()?;
    let start = b.windows(3).position(|w| w == [0xff, 0xd8, 0xff])?;
    let end = b.windows(2).rposition(|w| w == [0xff, 0xd9])? + 2;
    if end <= start {
        return None;
    }
    Some(format!("data:image/jpeg;base64,{}", util::base64(&b[start..end])))
}

/// When a slot's progress.sav was last written in a profile folder.
pub fn last_save(prof: &Path) -> Option<u64> {
    let user = user_dir(prof)?;
    (0..6)
        .filter_map(|i| fs::metadata(user.join(format!("slot_{:02}", i)).join("progress.sav")).ok())
        .filter_map(|m| m.modified().ok().and_then(util::unix))
        .max()
}

/// The saves of a profile of a build (profiles.rs; None is the one Play uses).
pub fn saves(path: &str, profile: Option<&str>) -> Result<Saves, String> {
    let p = Path::new(path);
    let prof = profiles::dir(p, Some(profile.map(String::from).unwrap_or_else(|| profiles::selected(p).0).as_str()))?;
    let user = user_dir(&prof);
    let mut slots = vec![];
    for i in 0..6 {
        let dir = user.as_ref().map(|u| u.join(format!("slot_{:02}", i)));
        let progress = dir.as_ref().map(|d| d.join("progress.sav"));
        let saved = progress.as_ref().and_then(|f| fs::metadata(f).ok()).and_then(|m| m.modified().ok()).and_then(util::unix);
        let pic = if saved.is_some() { dir.as_ref().and_then(|d| picture(&d.join("caption.sav"))) } else { None };
        slots.push(Slot { index: i, saved, picture: pic });
    }
    let mut backups: Vec<Backup> = fs::read_dir(prof.join("save-backup"))
        .map(|rd| rd.flatten().filter(|e| e.path().is_dir()).map(|e| e.file_name().to_string_lossy().to_string()).collect::<Vec<_>>())
        .unwrap_or_default()
        .into_iter()
        .map(|name| Backup { time: util::parse_backup_time(&name), name })
        .collect();
    backups.sort_by(|a, b| b.name.cmp(&a.name));
    Ok(Saves { slots, backups, playtime: playtime_in(&prof), sessions: sessions_in(&prof), folder: user.map(|u| u.to_string_lossy().to_string()) })
}

/// A save commit the game has not finished swapping in (save-tx/new or ready-<n>, runtime/fs_host.c "save
/// transactions"). The game finishes it at its next start, so the launcher leaves the saves alone until then.
fn commit_pending(prof: &Path) -> bool {
    fs::read_dir(prof.join("save-tx"))
        .map(|rd| rd.flatten().any(|e| {
            let n = e.file_name().to_string_lossy().to_string();
            n == "new" || n == "old" || n.starts_with("ready-")
        }))
        .unwrap_or(false)
}

/// Puts the automatic backup `name` (profile/save-backup/<name>, a whole earlier save folder) back as the save
/// folder. The current saves are copied to <state dir>/save-safety/<time> first, so a restore can be undone.
pub fn restore(path: &str, profile: &str, name: &str) -> Result<String, String> {
    if util::game_running() {
        return Err("game_running".into());
    }
    restore_into(&profiles::dir(Path::new(path), Some(profile))?, name, &paths::state_dir().join("save-safety")).map(|safety| paths::display(&safety))
}

/// The restore itself, with the safety copy under safety_root/<time>/<uid>; returns that copy's folder.
fn restore_into(prof: &Path, name: &str, safety_root: &Path) -> Result<PathBuf, String> {
    if commit_pending(prof) {
        return Err("save_busy".into());
    }
    if name.contains(['/', '\\']) || name.contains("..") {
        return Err("bad_name".into());
    }
    let backup = prof.join("save-backup").join(name);
    let user = user_dir(prof).ok_or("no_saves")?;
    if !backup.join("slot_00").is_dir() && !backup.join("option.sav").is_file() {
        return Err("bad_backup".into());
    }
    let safety = safety_root.join(util::stamp()).join(user.file_name().unwrap());
    util::copy_dir(&user, &safety).map_err(|e| e.to_string())?;
    let incoming = user.with_extension("restore");
    let _ = fs::remove_dir_all(&incoming);
    util::copy_dir(&backup, &incoming).map_err(|e| e.to_string())?;
    let outgoing = user.with_extension("replaced");
    let _ = fs::remove_dir_all(&outgoing);
    fs::rename(&user, &outgoing).map_err(|e| e.to_string())?;
    if let Err(e) = fs::rename(&incoming, &user) {
        let _ = fs::rename(&outgoing, &user);
        return Err(e.to_string());
    }
    let _ = fs::remove_dir_all(&outgoing);
    Ok(safety)
}

/// Copies the save folder to Documents\Horimist\Saves\<install folder name> <time>.
pub fn backup_now(path: &str, profile: &str, profile_name: Option<&str>) -> Result<String, String> {
    let p = Path::new(path);
    let user = user_dir(&profiles::dir(p, Some(profile))?).ok_or("no_saves")?;
    let mut label = p.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_else(|| "TotK".into());
    // Another profile's copy says whose it is; the name is cut to what a folder name may hold.
    if let Some(n) = profile_name.filter(|_| profile != profiles::MAIN) {
        let n: String = n.chars().filter(|c| c.is_alphanumeric() || " -_".contains(*c)).collect();
        if !n.trim().is_empty() {
            label = format!("{label} - {}", n.trim());
        }
    }
    let dest = paths::backups_dir().join(format!("{} {}", label, util::stamp())).join(user.file_name().unwrap());
    util::copy_dir(&user, &dest).map_err(|e| e.to_string())?;
    Ok(paths::display(dest.parent().unwrap()))
}

// ---- storage ----------------------------------------------------------------------------------------------------

#[derive(Serialize)]
pub struct Storage {
    pub total: u64,
    /// shader-cache/ and the pipeline and shader files next to the game (docs/installer.md, step Prepare).
    pub shaders: u64,
    /// build-kit/: the tools a code mod rebuilds the game with.
    pub kit: u64,
    /// build-cache/: the generated C and objects that make a rebuild quick.
    pub mod_files: u64,
    pub free: Option<u64>,
}

fn is_shader_file(name: &str) -> bool {
    (name.starts_with("pipeline-") || name.starts_with("shader-") || name.starts_with("seed-")) && name.ends_with(".bin")
}

pub fn storage(path: &str) -> Storage {
    let p = Path::new(path);
    let total = util::dir_size(p);
    let mut shaders = util::dir_size(&p.join("shader-cache"));
    if let Ok(rd) = fs::read_dir(p) {
        for e in rd.flatten() {
            if is_shader_file(&e.file_name().to_string_lossy()) {
                shaders += e.metadata().map(|m| m.len()).unwrap_or(0);
            }
        }
    }
    Storage { total, shaders, kit: util::dir_size(&p.join("build-kit")), mod_files: util::dir_size(&p.join("build-cache")), free: util::disk_free(p) }
}

/// Deletes an install folder for good. Only a folder with totk-install.json, and only while the game is closed.
pub fn remove(path: &str) -> Result<(), String> {
    let p = Path::new(path);
    if !p.join("totk-install.json").is_file() {
        return Err("not_install".into());
    }
    if util::game_running() {
        return Err("game_running".into());
    }
    fs::remove_dir_all(p).map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    const UID: &str = "00000000000000010000000000000002";

    fn put(path: &Path, text: &str) {
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, text).unwrap();
    }

    fn read(path: &Path) -> String {
        fs::read_to_string(path).unwrap()
    }

    #[test]
    fn dlssg_needs_every_streamline_file() {
        let d = std::env::temp_dir().join(format!("horimist-test-dlssg-{}", std::process::id()));
        let _ = fs::remove_dir_all(&d);
        assert_eq!(dlssg_missing(&d).len(), DLSSG_FILES.len(), "an empty folder lacks every file");
        for f in DLSSG_FILES {
            put(&d.join(f), "x");
        }
        assert!(dlssg_missing(&d).is_empty());
        fs::remove_file(d.join("sl.pcl.dll")).unwrap();
        assert_eq!(dlssg_missing(&d), vec!["sl.pcl.dll"]);
        let _ = fs::remove_dir_all(&d);
    }

    #[test]
    fn sessions_read_like_the_game_writes_them() {
        let d = std::env::temp_dir().join("horimist-test-sessions");
        let _ = fs::remove_dir_all(&d);
        assert!(sessions_in(&d).is_empty(), "no file: no sessions");
        put(&d.join("playtime-sessions.txt"), "1800000000 60\nnot a line\n12 5\r\n1800000100 70\r\n1800000200 5 9\n");
        assert_eq!(sessions_in(&d), vec![(1800000000, 60), (1800000100, 70)]);
        let _ = fs::remove_dir_all(&d);
    }

    /// A throwaway install with a current save and one automatic backup, under the system temp folder.
    fn install(tag: &str) -> PathBuf {
        let root = std::env::temp_dir().join(format!("horimist-test-{}-{}", std::process::id(), tag));
        let _ = fs::remove_dir_all(&root);
        put(&root.join("totk-install.json"), "{}");
        put(&root.join("profile/save").join(UID).join("slot_00/progress.sav"), "current");
        put(&root.join("profile/save").join(UID).join("option.sav"), "current options");
        put(&root.join("profile/save-backup/20261201-100000-000/slot_00/progress.sav"), "older");
        root
    }

    #[test]
    fn restore_swaps_the_save_and_keeps_the_current_one() {
        let root = install("swap");
        let safety_root = root.join("safety");
        let safety = restore_into(&root.join("profile"), "20261201-100000-000", &safety_root).unwrap();
        let save = root.join("profile/save").join(UID);
        assert_eq!(read(&save.join("slot_00/progress.sav")), "older");
        assert!(!save.join("option.sav").exists(), "the backup had no option.sav, so the restored folder has none");
        assert_eq!(read(&safety.join("slot_00/progress.sav")), "current");
        assert_eq!(read(&safety.join("option.sav")), "current options");
        let left: Vec<_> = fs::read_dir(root.join("profile/save")).unwrap().flatten().map(|e| e.file_name()).collect();
        assert_eq!(left, vec![std::ffi::OsString::from(UID)], "no .restore or .replaced folder is left");
        assert_eq!(read(&root.join("profile/save-backup/20261201-100000-000/slot_00/progress.sav")), "older");
        fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn restore_refuses_what_it_should() {
        let root = install("refuse");
        let safety_root = root.join("safety");
        let prof = root.join("profile");
        assert_eq!(restore_into(&prof, "../save", &safety_root).unwrap_err(), "bad_name");
        assert_eq!(restore_into(&prof, "20990101-000000-000", &safety_root).unwrap_err(), "bad_backup");
        fs::create_dir_all(root.join("profile/save-tx/ready-1")).unwrap();
        assert_eq!(restore_into(&prof, "20261201-100000-000", &safety_root).unwrap_err(), "save_busy");
        assert_eq!(read(&root.join("profile/save").join(UID).join("slot_00/progress.sav")), "current");
        assert!(!safety_root.exists(), "nothing is copied when the restore is refused");
        fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn remove_deletes_only_an_install_folder() {
        let root = install("remove");
        let other = root.join("not-a-build");
        put(&other.join("keep.txt"), "mine");
        assert_eq!(remove(other.to_str().unwrap()).unwrap_err(), "not_install");
        assert_eq!(read(&other.join("keep.txt")), "mine");
        remove(root.to_str().unwrap()).unwrap();
        assert!(!root.exists());
    }

    #[test]
    fn user_dir_takes_only_the_uid_folder() {
        let root = install("uid");
        fs::create_dir_all(root.join("profile/save").join(format!("{UID}.replaced"))).unwrap();
        fs::create_dir_all(root.join("profile/save/0000")).unwrap();
        assert_eq!(user_dir(&root.join("profile")).unwrap(), root.join("profile/save").join(UID));
        fs::remove_dir_all(&root).unwrap();
    }
}
