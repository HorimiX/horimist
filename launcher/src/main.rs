//! Horimist, the launcher. The page (ui/) draws everything; these commands read the player's builds,
//! saves and files, run the installer and start the game. The build itself is the installer's work
//! (docs/installer.md): the launcher is a front end over its command line, as its own window is.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod amiibos;
mod autoconf;
mod cheats;
mod config;
mod graphics;
mod ini;
mod installs;
mod memory;
mod mods;
mod paths;
mod profiles;
mod scan;
mod setup;
mod updates;
mod util;

use serde::Serialize;
use serde_json::Value;
use std::path::{Path, PathBuf};
use tauri::{AppHandle, Manager};

fn root() -> Result<PathBuf, String> {
    paths::root().ok_or_else(|| "no_root".to_string())
}

/// Blocking work (folder walks, copies, dialogs) off the page's thread.
async fn blocking<T: Send + 'static>(f: impl FnOnce() -> T + Send + 'static) -> Result<T, String> {
    tauri::async_runtime::spawn_blocking(f).await.map_err(|e| e.to_string())
}

#[derive(Serialize)]
struct AppInfo {
    version: &'static str,
    /// The release the launcher builds, from VERSION in its folder.
    release: Option<String>,
    root: Option<String>,
    python: bool,
    /// The Windows display language as a launcher language (installer/guilogic.py, ui_language_for_langid).
    system_lang: String,
    config: config::Config,
    gpus: Vec<String>,
    builds_dir: String,
    supported_updates: [&'static str; 3],
    /// The GitHub repository releases are published from (updates.rs).
    repo: &'static str,
    /// Debug builds only: the page to open first (HORIMIST_PAGE), for screenshots of each page.
    start_page: Option<String>,
}

#[cfg(windows)]
fn system_lang() -> String {
    use windows_sys::Win32::Globalization::GetUserDefaultUILanguage;
    let id = unsafe { GetUserDefaultUILanguage() } as u32;
    if id == 0x0416 {
        return "pt-BR".into();
    }
    match id & 0x3ff {
        0x04 => "zh-Hans",
        0x19 => "ru",
        0x07 => "de",
        0x0c => "fr",
        0x0a => "es",
        0x10 => "it",
        0x13 => "nl",
        0x11 => "ja",
        0x12 => "ko",
        0x2a => "vi",
        _ => "en",
    }
    .into()
}

#[cfg(not(windows))]
fn system_lang() -> String {
    let l = std::env::var("LANG").unwrap_or_default().to_ascii_lowercase();
    let pick = [("pt_br", "pt-BR"), ("zh", "zh-Hans"), ("ru", "ru"), ("de", "de"), ("fr", "fr"), ("es", "es"), ("it", "it"), ("nl", "nl"), ("ja", "ja"), ("ko", "ko"), ("vi", "vi")];
    pick.iter().find(|(p, _)| l.starts_with(p)).map(|(_, v)| v.to_string()).unwrap_or_else(|| "en".into())
}

/// The display adapters Windows lists, as installer/screens.py windows_adapter_names reads them.
#[cfg(windows)]
fn gpus() -> Vec<String> {
    use windows_sys::Win32::Graphics::Gdi::{EnumDisplayDevicesW, DISPLAY_DEVICEW};
    let mut out: Vec<String> = vec![];
    for i in 0..64 {
        let mut dev: DISPLAY_DEVICEW = unsafe { std::mem::zeroed() };
        dev.cb = std::mem::size_of::<DISPLAY_DEVICEW>() as u32;
        if unsafe { EnumDisplayDevicesW(std::ptr::null(), i, &mut dev, 0) } == 0 {
            break;
        }
        let len = dev.DeviceString.iter().position(|&c| c == 0).unwrap_or(dev.DeviceString.len());
        let name = String::from_utf16_lossy(&dev.DeviceString[..len]);
        if !name.is_empty() && !out.contains(&name) {
            out.push(name);
        }
    }
    out
}

#[cfg(not(windows))]
fn gpus() -> Vec<String> {
    vec![]
}

#[tauri::command]
fn app_info() -> AppInfo {
    let root = paths::root();
    let config = config::load();
    let builds_dir = config.builds_dir.clone().map(PathBuf::from).unwrap_or_else(paths::default_builds_dir);
    AppInfo {
        version: env!("CARGO_PKG_VERSION"),
        release: root.as_deref().and_then(paths::release),
        python: root.as_deref().map(|r| paths::python(r).is_file()).unwrap_or(false),
        root: root.map(|r| r.to_string_lossy().to_string()),
        system_lang: system_lang(),
        gpus: gpus(),
        builds_dir: builds_dir.to_string_lossy().to_string(),
        config,
        supported_updates: scan::SUPPORTED_UPDATES,
        repo: updates::REPO,
        start_page: if cfg!(debug_assertions) { std::env::var("HORIMIST_PAGE").ok() } else { None },
    }
}

/// The installer's text catalog for a language (installer/text/<lang>.json), English when it has none. The launcher's
/// own text is in ui/text; the installer's step, phase and message ids come from here.
#[tauri::command]
fn catalog(lang: String) -> Value {
    let Some(root) = paths::root() else { return Value::Null };
    let dir = root.join("installer").join("text");
    let safe = lang.chars().all(|c| c.is_ascii_alphanumeric() || c == '-');
    let file = if safe && dir.join(format!("{}.json", lang)).is_file() { dir.join(format!("{}.json", lang)) } else { dir.join("en.json") };
    std::fs::read_to_string(file).ok().and_then(|s| serde_json::from_str(&s).ok()).unwrap_or(Value::Null)
}

#[tauri::command]
fn set_config(config: config::Config) -> Result<(), String> {
    config::save(&config)
}

#[tauri::command]
fn installs() -> Vec<installs::Install> {
    config::load().installs.iter().map(|p| installs::info(p)).collect()
}

/// Adds a folder the player built before ("I already built it"). Only a folder with totk-install.json.
#[tauri::command]
fn add_install(path: String) -> Result<(), String> {
    if !config::is_install(Path::new(&path)) {
        return Err("not_install".into());
    }
    let mut c = config::load();
    if !c.installs.contains(&path) {
        c.installs.push(path.clone());
    }
    if c.default.is_none() {
        c.default = Some(path);
    }
    config::save(&c)
}

#[tauri::command]
async fn saves(path: String, profile: Option<String>) -> Result<installs::Saves, String> {
    blocking(move || installs::saves(&path, profile.as_deref())).await?
}

#[tauri::command]
async fn restore_backup(path: String, profile: String, name: String) -> Result<String, String> {
    blocking(move || installs::restore(&path, &profile, &name)).await?
}

#[tauri::command]
async fn backup_now(path: String, profile: String, name: Option<String>) -> Result<String, String> {
    blocking(move || installs::backup_now(&path, &profile, name.as_deref())).await?
}

#[tauri::command]
async fn storage(path: String) -> Result<installs::Storage, String> {
    blocking(move || installs::storage(&path)).await
}

#[tauri::command]
async fn remove_install(path: String) -> Result<(), String> {
    // Only a build the launcher lists (one it built or the player added) can be deleted.
    if !config::load().installs.contains(&path) {
        return Err("not_install".into());
    }
    let p = path.clone();
    blocking(move || installs::remove(&p)).await??;
    let mut c = config::load();
    c.installs.retain(|x| x != &path);
    if c.default.as_deref() == Some(path.as_str()) {
        c.default = c.installs.first().cloned();
    }
    config::save(&c)
}

#[tauri::command]
async fn scan_files() -> Result<scan::ScanResult, String> {
    blocking(scan::scan).await
}

/// A file the player picked with the dialog, classified the same way as the found ones.
/// A RomFS image the player picks (a dump tool's raw RomFS file), or None; what it holds is read by layout only.
#[tauri::command]
async fn pick_file() -> Result<Option<scan::Dump>, String> {
    blocking(move || {
        rfd::FileDialog::new().add_filter("RomFS image", &["romfs", "bin", "istorage"]).add_filter("*", &["*"]).pick_file()
            .and_then(|p| scan::classify(&p))
    })
    .await
}

/// A folder or file the player picked or dropped, as the scan names it: "exefs", "romfs" or "romfs_image".
#[tauri::command]
fn classify(path: String) -> Result<scan::Dump, String> {
    scan::classify(Path::new(&path)).ok_or_else(|| "not_dump".into())
}

/// Opens nxdumptool's page in the browser: the one link the files page shows (how to dump the game).
/// The newest release in GitHub's release list (fetched by the page) that is newer than the release in the launcher's
/// folder, on its channel; None when there is none or the folder has no VERSION.
#[tauri::command]
fn update_from(releases: Value) -> Option<updates::Update> {
    let installed = paths::root().as_deref().and_then(paths::release)?;
    updates::newer(&releases, &installed)
}

#[tauri::command]
fn open_release(url: String) -> Result<(), String> {
    updates::open(&url)
}

#[tauri::command]
fn open_nxdumptool() -> Result<(), String> {
    util::open_url("https://github.com/DarkMatterCore/nxdumptool")
}

#[tauri::command]
async fn pick_folder() -> Result<Option<String>, String> {
    blocking(|| rfd::FileDialog::new().pick_folder().map(|p| p.to_string_lossy().to_string())).await
}

#[derive(Serialize)]
struct DestInfo {
    shown: String,
    free: Option<u64>,
    is_install: bool,
    /// The folder exists and holds something other than an install.
    occupied: bool,
}

#[tauri::command]
fn dest_info(path: String) -> DestInfo {
    let p = Path::new(&path);
    let is_install = config::is_install(p);
    let occupied = !is_install && std::fs::read_dir(p).map(|mut rd| rd.next().is_some()).unwrap_or(false);
    DestInfo { shown: paths::display(p), free: util::disk_free(p), is_install, occupied }
}

#[tauri::command]
fn shown(path: String) -> String {
    paths::display(Path::new(&path))
}

#[tauri::command]
fn start_build(app: AppHandle, options: setup::Options) -> Result<(), String> {
    let dest = options.dest.clone();
    setup::start(app, root()?, options)?;
    // Remember the folder at once, so a build stopped half-way is found again and can resume.
    let mut c = config::load();
    if !c.installs.contains(&dest) {
        c.installs.push(dest.clone());
    }
    if c.default.is_none() {
        c.default = Some(dest);
    }
    config::save(&c)
}

#[tauri::command]
fn cancel_build() -> Result<(), String> {
    setup::cancel(&root()?)
}

#[tauri::command]
fn build_running() -> bool {
    setup::running()
}

#[tauri::command]
fn play(app: AppHandle, path: String) -> Result<(), String> {
    setup::play(Path::new(&path))?;
    let on_play = config::load().on_play;
    if let Some(w) = app.get_webview_window("main") {
        match on_play.as_str() {
            "minimize" => {
                let _ = w.minimize();
            }
            "stay" => {}
            _ => {
                // A moment for the page's own "Starting" state, then the launcher leaves.
                std::thread::spawn(move || {
                    std::thread::sleep(std::time::Duration::from_millis(1200));
                    app.exit(0);
                });
            }
        }
    }
    Ok(())
}

#[tauri::command]
fn open_folder(path: String) -> Result<(), String> {
    util::open_folder(Path::new(&path))
}

/// The game memory setting of a build (Settings): its totk.ini's heap room, the PC's RAM and the slider's ends.
#[tauri::command]
fn game_memory(path: String) -> memory::GameMemory {
    memory::get(Path::new(&path))
}

/// Sets the game memory of a build, in MiB; None goes back to the automatic sizing. Only with the game closed.
#[tauri::command]
fn set_game_memory(path: String, total: Option<u64>) -> Result<(), String> {
    if !config::is_install(Path::new(&path)) {
        return Err("not_install".into());
    }
    memory::set(Path::new(&path), total)
}

fn install_path(path: &str) -> Result<&Path, String> {
    let p = Path::new(path);
    if config::is_install(p) { Ok(p) } else { Err("not_install".into()) }
}

/// The mods of a build (the Mods page).
#[tauri::command]
async fn mods_list(path: String) -> Result<mods::Mods, String> {
    blocking(move || mods::list(Path::new(&path))).await
}

/// Adds dropped mod folders and .zip files to a build's mods folder.
#[tauri::command]
async fn mods_add(path: String, paths: Vec<String>) -> Result<mods::Added, String> {
    blocking(move || mods::add(install_path(&path)?, &paths)).await?
}

#[tauri::command]
fn mods_enable(path: String, name: String, on: bool) -> Result<(), String> {
    mods::set_enabled(install_path(&path)?, &name, on)
}

/// Moves a mod to the Recycle Bin.
#[tauri::command]
async fn mods_remove(path: String, name: String) -> Result<(), String> {
    blocking(move || mods::remove(install_path(&path)?, &name)).await?
}

/// The settings recommended for this PC (autoconf.rs).
#[tauri::command]
async fn autoconf_recommend(path: String) -> Result<autoconf::Recommendation, String> {
    blocking(move || install_path(&path).map(autoconf::recommend)).await?
}

#[tauri::command]
async fn autoconf_apply(path: String) -> Result<autoconf::Recommendation, String> {
    blocking(move || autoconf::apply(install_path(&path)?)).await?
}

/// The amiibo dumps of a build's amiibo folder (amiibos.rs).
#[tauri::command]
async fn amiibos_list(path: String) -> Result<amiibos::Amiibos, String> {
    blocking(move || install_path(&path).map(amiibos::list)).await?
}

#[tauri::command]
async fn amiibos_add(path: String, paths: Vec<String>) -> Result<amiibos::Added, String> {
    blocking(move || amiibos::add(install_path(&path)?, &paths)).await?
}

/// Moves a dump to the Recycle Bin.
#[tauri::command]
async fn amiibos_remove(path: String, file: String) -> Result<(), String> {
    blocking(move || amiibos::remove(install_path(&path)?, &file)).await?
}

#[tauri::command]
async fn amiibos_rename(path: String) -> Result<usize, String> {
    blocking(move || amiibos::rename_all(install_path(&path)?)).await?
}

/// The cheats of a build's enabled mods (cheats.rs).
#[tauri::command]
async fn cheats_list(path: String) -> Result<cheats::Cheats, String> {
    blocking(move || install_path(&path).map(cheats::list)).await?
}

#[tauri::command]
fn cheats_set(path: String, key: String, on: bool) -> Result<(), String> {
    cheats::set(install_path(&path)?, &key, on)
}

/// Adds dropped cheat files as mods of their own.
#[tauri::command]
async fn cheats_import(path: String, paths: Vec<String>) -> Result<Vec<String>, String> {
    blocking(move || cheats::import(install_path(&path)?, &paths)).await?
}

/// The quality preset of a build (graphics.rs).
#[tauri::command]
fn graphics_get(path: String) -> Result<graphics::Graphics, String> {
    install_path(&path).map(graphics::get)
}

#[tauri::command]
fn graphics_set(path: String, preset: String) -> Result<(), String> {
    graphics::set(install_path(&path)?, &preset)
}

/// The save profiles of a build (profiles.rs).
#[tauri::command]
async fn profiles_list(path: String) -> Result<Vec<profiles::Profile>, String> {
    blocking(move || install_path(&path).map(profiles::list)).await?
}

#[tauri::command]
fn profile_create(path: String, name: String) -> Result<String, String> {
    profiles::create(install_path(&path)?, &name)
}

#[tauri::command]
fn profile_rename(path: String, id: String, name: String) -> Result<(), String> {
    profiles::rename(install_path(&path)?, &id, &name)
}

#[tauri::command]
fn profile_select(path: String, id: String) -> Result<(), String> {
    profiles::select(install_path(&path)?, &id)
}

/// Moves a profile's folder to the Recycle Bin.
#[tauri::command]
async fn profile_remove(path: String, id: String) -> Result<(), String> {
    blocking(move || profiles::remove(install_path(&path)?, &id)).await?
}

#[tauri::command]
fn game_running() -> bool {
    util::game_running()
}

fn main() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![
            app_info, catalog, set_config, installs, add_install, saves, restore_backup, backup_now, storage,
            remove_install, scan_files, pick_file, classify, open_nxdumptool, pick_folder, dest_info, shown, start_build, cancel_build,
            build_running, play, open_folder, game_running, game_memory, set_game_memory,
            mods_list, mods_add, mods_enable, mods_remove, profiles_list, profile_create, profile_rename,
            profile_select, profile_remove, graphics_get, graphics_set, cheats_list,
            cheats_set, cheats_import, amiibos_list, amiibos_add, amiibos_remove, amiibos_rename,
            autoconf_recommend, autoconf_apply, update_from, open_release
        ])
        .run(tauri::generate_context!())
        .expect("error while running Horimist");
}
