//! The Mods page: the folders in a build's mods folder (runtime/mods.c mods_folder: mods_dir of totk.ini, else `mods`
//! next to totk.exe), one per mod. A mod is added by dropping its folder or its .zip on the page, switched on and off
//! through `mods_disabled` of totk.ini (names separated by '|', as the in-game Mods tab writes it), and removed to the
//! Recycle Bin. The game reads all of it at start; the load order stays the in-game menu's.
use serde::Serialize;
use std::fs;
use std::io;
use std::path::{Path, PathBuf};

use crate::{ini, util};

/// The folders a mod's files sit in (docs/mods.md, "Install a mod"), found at most four levels down, as in
/// atmosphere/contents/<title>/romfs.
const PARTS: [&str; 5] = ["romfs", "romfslite", "exefs", "cheats", "exefs_patches"];

#[derive(Serialize)]
pub struct Mod {
    pub name: String,
    pub enabled: bool,
    pub size: u64,
    /// Which of romfs (game files), exefs (code) and cheats it holds.
    pub parts: Vec<String>,
}

#[derive(Serialize)]
pub struct Mods {
    pub folder: String,
    pub mods: Vec<Mod>,
}

#[derive(Serialize)]
pub struct Added {
    pub added: Vec<String>,
    /// Dropped items that were not added: (file name, reason id).
    pub refused: Vec<(String, String)>,
}

/// The build's mods folder: mods_dir of totk.ini (a relative one from the build folder), else `mods` next to totk.exe.
pub fn folder(install: &Path) -> PathBuf {
    match ini::value(&ini::read(install), "mods_dir").filter(|v| !v.is_empty()) {
        Some(d) => install.join(d),
        None => install.join("mods"),
    }
}

/// The mod folders found under a folder, at most four levels down.
fn parts(dir: &Path) -> Vec<String> {
    let mut found: Vec<String> = vec![];
    let mut stack = vec![(dir.to_path_buf(), 0)];
    while let Some((d, depth)) = stack.pop() {
        let Ok(rd) = fs::read_dir(&d) else { continue };
        for e in rd.flatten() {
            if !e.file_type().is_ok_and(|t| t.is_dir()) {
                continue;
            }
            let n = e.file_name().to_string_lossy().to_ascii_lowercase();
            if let Some(p) = PARTS.iter().find(|&&p| p == n) {
                let p = match *p {
                    "romfslite" => "romfs",
                    "exefs_patches" => "exefs",
                    p => p,
                };
                if !found.iter().any(|f| f == p) {
                    found.push(p.to_string());
                }
            } else if depth < 3 {
                stack.push((e.path(), depth + 1));
            }
        }
    }
    found.sort_by_key(|p| PARTS.iter().position(|q| q == p));
    found
}

pub fn list(install: &Path) -> Mods {
    let dir = folder(install);
    let off = ini::names(&ini::read(install), "mods_disabled");
    let mut mods: Vec<Mod> = fs::read_dir(&dir)
        .map(|rd| {
            rd.flatten()
                .filter(|e| e.file_type().is_ok_and(|t| t.is_dir()))
                .filter_map(|e| {
                    let name = e.file_name().into_string().ok()?;
                    (!name.starts_with(".horimist-")).then(|| Mod {
                        enabled: !off.contains(&name),
                        size: util::dir_size(&e.path()),
                        parts: parts(&e.path()),
                        name,
                    })
                })
                .collect()
        })
        .unwrap_or_default();
    mods.sort_by_key(|m| m.name.to_lowercase());
    Mods { folder: dir.to_string_lossy().into_owned(), mods }
}

/// A mod name the page passes back: one folder of the mods folder, nothing else.
fn mod_dir(install: &Path, name: &str) -> Result<PathBuf, String> {
    if name.is_empty() || name.contains(['/', '\\', '|']) || name == "." || name == ".." || name.starts_with(".horimist-") {
        return Err("bad_name".into());
    }
    let p = folder(install).join(name);
    if p.is_dir() { Ok(p) } else { Err("missing".into()) }
}

fn closed() -> Result<(), String> {
    if util::game_running() { Err("game_running".into()) } else { Ok(()) }
}

pub fn set_enabled(install: &Path, name: &str, on: bool) -> Result<(), String> {
    closed()?;
    mod_dir(install, name)?;
    let text = ini::read(install);
    let mut off = ini::names(&text, "mods_disabled");
    off.retain(|n| n != name);
    if !on {
        off.push(name.to_string());
    }
    let joined = off.join("|");
    ini::write(install, &ini::set(&text, "mods", "mods_disabled", (!off.is_empty()).then_some(joined.as_str())))
}

/// Moves a mod's folder to the Recycle Bin and drops its name from the order and the switches of totk.ini.
pub fn remove(install: &Path, name: &str) -> Result<(), String> {
    closed()?;
    let dir = mod_dir(install, name)?;
    util::recycle(&dir)?;
    let mut text = ini::read(install);
    for key in ["mods_order", "mods_disabled", "mods_no_code"] {
        let mut v = ini::names(&text, key);
        if v.iter().any(|n| n == name) {
            v.retain(|n| n != name);
            let joined = v.join("|");
            text = ini::set(&text, "mods", key, (!v.is_empty()).then_some(joined.as_str()));
        }
    }
    ini::write(install, &text)
}

/// Extracts a .zip into a folder; entries whose path would leave it are refused.
fn unzip(file: &Path, to: &Path) -> io::Result<()> {
    let mut z = zip::ZipArchive::new(fs::File::open(file)?).map_err(io::Error::other)?;
    for i in 0..z.len() {
        let mut e = z.by_index(i).map_err(io::Error::other)?;
        let Some(rel) = e.enclosed_name() else { return Err(io::Error::other("unsafe path in the archive")) };
        let out = to.join(rel);
        if e.is_dir() {
            fs::create_dir_all(&out)?;
        } else {
            if let Some(parent) = out.parent() {
                fs::create_dir_all(parent)?;
            }
            io::copy(&mut e, &mut fs::File::create(&out)?)?;
        }
    }
    Ok(())
}

/// The mods inside a dropped folder: the folder itself when it holds a mod's folders, else each subfolder that does
/// (a dropped folder of several mods, or an archive with one folder at its top). Named after `name` or the subfolder.
fn mods_in(dir: &Path, name: &str) -> Vec<(String, PathBuf)> {
    if !parts(dir).is_empty() && PARTS.iter().chain(["atmosphere", "contents", "0100f2c0115b6000"].iter()).any(|p| {
        fs::read_dir(dir).map(|rd| rd.flatten().any(|e| e.file_name().to_string_lossy().eq_ignore_ascii_case(p))).unwrap_or(false)
    }) {
        return vec![(name.to_string(), dir.to_path_buf())];
    }
    let mut out = vec![];
    if let Ok(rd) = fs::read_dir(dir) {
        for e in rd.flatten() {
            if e.file_type().is_ok_and(|t| t.is_dir()) && !parts(&e.path()).is_empty() {
                out.extend(mods_in(&e.path(), &e.file_name().to_string_lossy()));
            }
        }
    }
    out
}

fn add_one(dest: &Path, path: &Path, added: &mut Vec<String>) -> Result<(), String> {
    let stem = path.file_stem().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
    let ext = path.extension().map(|e| e.to_string_lossy().to_ascii_lowercase()).unwrap_or_default();
    let tmp = dest.join(format!(".horimist-{}", util::stamp()));
    let (src, name) = if path.is_dir() {
        (path.to_path_buf(), path.file_name().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default())
    } else if ext == "zip" {
        unzip(path, &tmp).map_err(|e| {
            let _ = fs::remove_dir_all(&tmp);
            format!("bad_archive:{e}")
        })?;
        (tmp.clone(), stem)
    } else if ["7z", "rar", "tar", "gz", "xz", "zst"].contains(&ext.as_str()) {
        return Err("archive_unsupported".into());
    } else {
        return Err("not_mod".into());
    };
    let found = mods_in(&src, &name);
    let r = (|| {
        if found.is_empty() {
            return Err("not_mod".to_string());
        }
        for (n, _) in &found {
            if n.contains('|') || n.starts_with(".horimist-") {
                return Err("bad_name".into());
            }
            if dest.join(n).exists() {
                return Err(format!("exists:{n}"));
            }
        }
        for (n, from) in &found {
            let to = dest.join(n);
            // A folder extracted here moves in place; a dropped folder is copied, the original stays.
            if from.starts_with(&tmp) && fs::rename(from, &to).is_ok() {
            } else {
                util::copy_dir(from, &to).map_err(|e| {
                    let _ = fs::remove_dir_all(&to);
                    e.to_string()
                })?;
            }
            added.push(n.clone());
        }
        Ok(())
    })();
    let _ = fs::remove_dir_all(&tmp);
    r
}

pub fn add(install: &Path, paths: &[String]) -> Result<Added, String> {
    closed()?;
    let dest = folder(install);
    fs::create_dir_all(&dest).map_err(|e| e.to_string())?;
    let mut out = Added { added: vec![], refused: vec![] };
    for p in paths {
        let path = Path::new(p);
        let shown = path.file_name().map(|s| s.to_string_lossy().into_owned()).unwrap_or_else(|| p.clone());
        // A drop of a folder already in the mods folder adds nothing.
        if path.parent() == Some(dest.as_path()) {
            out.refused.push((shown, "already_there".into()));
            continue;
        }
        if let Err(e) = add_one(&dest, path, &mut out.added) {
            out.refused.push((shown, e));
        }
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tree(root: &Path, files: &[&str]) {
        for f in files {
            let p = root.join(f);
            fs::create_dir_all(p.parent().unwrap()).unwrap();
            fs::write(p, b"x").unwrap();
        }
    }

    #[test]
    fn add_toggle_remove() {
        let root = std::env::temp_dir().join(format!("horimist-mods-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let inst = root.join("build");
        fs::create_dir_all(&inst).unwrap();
        fs::write(inst.join("totk.ini"), "[mods]\n").unwrap();
        // A mod folder, a folder of two mods, an SD-card layout, a zip with one folder at its top, and things refused.
        tree(&root.join("drop/Better Grass"), &["romfs/a.bin"]);
        tree(&root.join("drop/pack"), &["One/exefs/p.pchtxt", "Two/cheats/x.txt", "readme.txt"]);
        tree(&root.join("drop/SD"), &["atmosphere/contents/0100F2C0115B6000/romfs/b.bin"]);
        tree(&root.join("drop/nothing"), &["a.txt"]);
        tree(&root.join("zipsrc"), &["Zipped/romfs/c.bin"]);
        let zpath = root.join("drop/Zipped mod.zip");
        {
            let mut w = zip::ZipWriter::new(fs::File::create(&zpath).unwrap());
            w.start_file("Zipped/romfs/c.bin", zip::write::SimpleFileOptions::default()).unwrap();
            io::Write::write_all(&mut w, b"x").unwrap();
            w.finish().unwrap();
        }
        fs::write(root.join("drop/mod.7z"), b"x").unwrap();
        let drop = |n: &str| root.join("drop").join(n).to_string_lossy().into_owned();
        let r = add(&inst, &[drop("Better Grass"), drop("pack"), drop("SD"), drop("nothing"), drop("Zipped mod.zip"), drop("mod.7z")]).unwrap();
        assert_eq!(r.added, ["Better Grass", "One", "Two", "SD", "Zipped"]);
        assert_eq!(r.refused, [("nothing".to_string(), "not_mod".to_string()), ("mod.7z".to_string(), "archive_unsupported".to_string())]);
        assert!(root.join("drop/Better Grass/romfs/a.bin").exists(), "a dropped folder stays");
        let again = add(&inst, &[drop("Better Grass")]).unwrap();
        assert_eq!(again.refused[0].1, "exists:Better Grass");
        let l = list(&inst);
        assert_eq!(l.mods.iter().map(|m| m.name.as_str()).collect::<Vec<_>>(), ["Better Grass", "One", "SD", "Two", "Zipped"]);
        assert_eq!(l.mods[1].parts, ["exefs"]);
        assert!(fs::read_dir(inst.join("mods")).unwrap().flatten().all(|e| !e.file_name().to_string_lossy().starts_with(".horimist")));

        set_enabled(&inst, "One", false).unwrap();
        set_enabled(&inst, "SD", false).unwrap();
        assert_eq!(ini::value(&ini::read(&inst), "mods_disabled").as_deref(), Some("One|SD"));
        assert!(!list(&inst).mods[1].enabled);
        set_enabled(&inst, "One", true).unwrap();
        assert_eq!(ini::value(&ini::read(&inst), "mods_disabled").as_deref(), Some("SD"));
        assert_eq!(set_enabled(&inst, "../build", true).unwrap_err(), "bad_name");

        fs::write(inst.join("totk.ini"), "[mods]\nmods_order = Two|SD\nmods_disabled = SD\n").unwrap();
        remove(&inst, "SD").unwrap();
        assert!(!inst.join("mods/SD").exists());
        assert_eq!(ini::read(&inst), "[mods]\nmods_order = Two\n");
        fs::remove_dir_all(&root).unwrap();
    }
}
