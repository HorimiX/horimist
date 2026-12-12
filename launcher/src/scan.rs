//! Finding the game the player dumped from their console on this PC, by layout only: nothing is opened, hashed or
//! decrypted here. A dump is an ExeFS folder (the code files `main`, `main.npdm`, `rtld`, `sdk`, `subsdk0`) and a
//! RomFS, as a folder or as one raw image file. The installer's check step identifies the version by the hash of
//! `main` and checks the RomFS by the digest of its files (installer/steps.py, Check and Extract), so a guess made
//! here is never trusted for the build.
use serde::Serialize;
use std::collections::HashSet;
use std::fs;
use std::path::{Path, PathBuf};

use crate::{config, paths};

/// The updates the installer builds from (installer/layout.py SUPPORTED).
pub const SUPPORTED_UPDATES: [&str; 3] = ["1.1.0", "1.2.1", "1.4.3"];

/// Subfolders every RomFS of the game has at its root; a folder with all of them is taken for one. Folder names only.
const ROMFS_MARKERS: [&str; 3] = ["pack", "mals", "banc"];
/// The smallest file taken for a raw RomFS image (the game's is about 17 GB).
const IMAGE_MIN: u64 = 1 << 30;

#[derive(Serialize, Clone, Debug, PartialEq)]
pub struct Dump {
    pub path: String,
    pub shown: String,
    /// "exefs", "romfs" (a folder) or "romfs_image".
    pub kind: String,
    /// Bytes of an image; 0 for a folder (not walked: a RomFS folder holds about 300,000 files).
    pub size: u64,
}

#[derive(Serialize)]
pub struct ScanResult {
    pub exefs: Vec<Dump>,
    pub romfs: Vec<Dump>,
}

fn dump(path: &Path, kind: &str, size: u64) -> Dump {
    Dump { path: path.to_string_lossy().to_string(), shown: paths::display(path), kind: kind.into(), size }
}

fn is_exefs(dir: &Path) -> bool {
    dir.join("main").is_file() && dir.join("main.npdm").is_file()
}

fn is_romfs(dir: &Path) -> bool {
    let Ok(rd) = fs::read_dir(dir) else { return false };
    let names: HashSet<String> = rd.flatten().filter(|e| e.file_type().map(|t| t.is_dir()).unwrap_or(false))
        .map(|e| e.file_name().to_string_lossy().to_ascii_lowercase()).collect();
    ROMFS_MARKERS.iter().all(|m| names.contains(*m))
}

fn is_image(path: &Path, size: u64) -> bool {
    let name = path.file_name().map(|n| n.to_string_lossy().to_ascii_lowercase()).unwrap_or_default();
    let ext = path.extension().map(|e| e.to_string_lossy().to_ascii_lowercase()).unwrap_or_default();
    size >= IMAGE_MIN && (ext == "romfs" || (ext == "bin" && name.contains("romfs")) || ext == "istorage")
}

/// What a path the player picked or dropped holds: an ExeFS folder, a RomFS folder or image, else None. A folder that
/// holds only one subfolder stands for that subfolder (a dump tool writes each dump into a folder of its own).
pub fn classify(path: &Path) -> Option<Dump> {
    let mut p = path.to_path_buf();
    for _ in 0..3 {
        if p.is_file() {
            let size = fs::metadata(&p).map(|m| m.len()).unwrap_or(0);
            return is_image(&p, size).then(|| dump(&p, "romfs_image", size));
        }
        if is_exefs(&p) {
            return Some(dump(&p, "exefs", 0));
        }
        if is_romfs(&p) {
            return Some(dump(&p, "romfs", 0));
        }
        let Ok(rd) = fs::read_dir(&p) else { return None };
        let entries: Vec<_> = rd.flatten().collect();
        if entries.len() != 1 {
            return None;
        }
        p = entries[0].path();
    }
    None
}

/// Folders a walk skips: system and tool folders that never hold a dump and are slow to list.
fn skipped(name: &str) -> bool {
    let n = name.to_ascii_lowercase();
    n.starts_with('.') || ["appdata", "node_modules", "windows", "program files", "program files (x86)", "$recycle.bin", "steamapps"].contains(&n.as_str())
}

fn walk(dir: &Path, depth: usize, out: &mut Vec<Dump>, seen: &mut HashSet<PathBuf>) {
    if !seen.insert(dir.to_path_buf()) {
        return;
    }
    // A Horimist install holds a copy of the code files and its own romfs.bin: neither is the player's dump.
    if config::is_install(dir) {
        return;
    }
    if is_exefs(dir) {
        out.push(dump(dir, "exefs", 0));
        return;
    }
    if is_romfs(dir) {
        out.push(dump(dir, "romfs", 0));
        return;   // never walk the game's 300,000 files
    }
    let Ok(rd) = fs::read_dir(dir) else { return };
    for e in rd.flatten() {
        let p = e.path();
        let Ok(ft) = e.file_type() else { continue };
        if ft.is_dir() {
            if depth > 0 && !skipped(&e.file_name().to_string_lossy()) {
                walk(&p, depth - 1, out, seen);
            }
        } else if ft.is_file() {
            let size = e.metadata().map(|m| m.len()).unwrap_or(0);
            if is_image(&p, size) {
                out.push(dump(&p, "romfs_image", size));
            }
        }
    }
}

/// The dumps under roots, each walked to its depth: ExeFS folders first, then RomFS folders and images.
pub fn scan_roots(roots: &[(PathBuf, usize)]) -> ScanResult {
    let (mut found, mut seen) = (vec![], HashSet::new());
    for (root, depth) in roots {
        walk(root, *depth, &mut found, &mut seen);
    }
    let mut unique = HashSet::new();
    found.retain(|d| unique.insert(d.path.to_ascii_lowercase()));
    let (exefs, romfs) = found.into_iter().partition(|d| d.kind == "exefs");
    ScanResult { exefs, romfs }
}

/// Removable and other drives' `switch` folders (an SD card in a reader), Windows only.
fn drive_roots() -> Vec<PathBuf> {
    if !cfg!(windows) {
        return vec![];
    }
    (b'D'..=b'Z').map(|l| PathBuf::from(format!("{}:\\switch", l as char))).filter(|p| p.is_dir()).collect()
}

pub fn scan() -> ScanResult {
    let home = paths::home();
    let recent = config::recent();
    let mut roots: Vec<(PathBuf, usize)> = vec![];
    for (sub, depth) in [("Downloads", 4), ("Desktop", 4), ("Documents", 3), ("Games", 4), ("", 2)] {
        roots.push((if sub.is_empty() { home.clone() } else { home.join(sub) }, depth));
    }
    for key in ["exefs", "romfs"] {
        if let Some(p) = recent.get(key).and_then(|v| v.as_str()) {
            roots.insert(0, (PathBuf::from(p), 1));
            if let Some(parent) = Path::new(p).parent() {
                roots.push((parent.to_path_buf(), 2));
            }
        }
    }
    for d in drive_roots() {
        roots.push((d, 4));
    }
    scan_roots(&roots)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tmp(name: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("horimist-scan-{}-{}", name, std::process::id()));
        let _ = fs::remove_dir_all(&d);
        fs::create_dir_all(&d).unwrap();
        d
    }

    #[test]
    fn scan_finds_dump_folders() {
        let root = tmp("dumps");
        let exefs = root.join("switch").join("nxdumptool").join("ExeFS").join("Title [0100F2C0115B6800]");
        fs::create_dir_all(&exefs).unwrap();
        for f in ["main", "main.npdm", "rtld", "sdk", "subsdk0"] {
            fs::write(exefs.join(f), b"x").unwrap();
        }
        let romfs = root.join("switch").join("nxdumptool").join("RomFS").join("Title");
        for d in ["Pack", "Mals", "Banc", "UI"] {
            fs::create_dir_all(romfs.join(d)).unwrap();
        }
        fs::create_dir_all(root.join("other").join("Pack")).unwrap();   // one marker is not a RomFS
        let found = scan_roots(&[(root.clone(), 5)]);
        assert_eq!(found.exefs.iter().map(|d| d.path.clone()).collect::<Vec<_>>(), vec![exefs.to_string_lossy().to_string()]);
        assert_eq!(found.romfs.iter().map(|d| (d.path.clone(), d.kind.clone())).collect::<Vec<_>>(),
                   vec![(romfs.to_string_lossy().to_string(), "romfs".to_string())]);
        // A picked parent folder with one dump inside stands for the dump.
        assert_eq!(classify(&exefs.parent().unwrap()).map(|d| d.kind), Some("exefs".into()));
        assert_eq!(classify(&root.join("other")), None);
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn install_folders_are_not_dumps() {
        let root = tmp("installs");
        let install = root.join("Games").join("TotK Recomp").join("rc");
        fs::create_dir_all(install.join("exefs")).unwrap();
        for f in ["main", "main.npdm"] {
            fs::write(install.join("exefs").join(f), b"x").unwrap();
        }
        fs::write(install.join("totk-install.json"), b"{}").unwrap();
        let found = scan_roots(&[(root.clone(), 5)]);
        assert!(found.exefs.is_empty() && found.romfs.is_empty());
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn small_files_are_not_images() {
        let root = tmp("image");
        let f = root.join("romfs.bin");
        fs::write(&f, b"tiny").unwrap();
        assert_eq!(classify(&f), None);
        assert!(is_image(Path::new("dump/romfs.bin"), 17 << 30));
        assert!(is_image(Path::new("TotK.romfs"), 17 << 30));
        assert!(!is_image(Path::new("movie.bin"), 17 << 30));
        let _ = fs::remove_dir_all(&root);
    }
}
