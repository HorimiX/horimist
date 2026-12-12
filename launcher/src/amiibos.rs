//! The Amiibos page: the amiibo dumps of a build's amiibo folder (the in-game Amiibo tab's: amiibo_dir of totk.ini,
//! else `amiibo` in the build folder, which is the game's working folder when the launcher starts it), named from
//! AmiiboAPI's database (data/amiibo.json, MIT, N3evin/AmiiboAPI; no images: they are Nintendo's). A dump is checked
//! as runtime/amiibo.c amiibo_validate_dump checks it. Dropped dumps are copied in under the amiibo's name, so the
//! in-game list, which shows file names, reads them too; existing files can be renamed the same way.
use serde::Serialize;
use serde_json::Value;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::OnceLock;

use crate::{ini, util};

const DUMP_SIZE: usize = 540;
const MAX_DEPTH: usize = 3;

fn db() -> &'static Value {
    static DB: OnceLock<Value> = OnceLock::new();
    DB.get_or_init(|| serde_json::from_str(include_str!("../data/amiibo.json")).unwrap_or(Value::Null))
}

#[derive(Serialize, Clone)]
pub struct Amiibo {
    /// The file, relative to the amiibo folder, with '/' between folders.
    pub file: String,
    /// The amiibo's name, None when the database does not know its id.
    pub name: Option<String>,
    /// Its amiibo series ("Super Smash Bros.", "The Legend of Zelda") and its game series ("The Legend of Zelda").
    pub series: Option<String>,
    pub game: Option<String>,
    /// Its id, 16 hex digits.
    pub id: Option<String>,
    /// Why the game would refuse the file; None for a good dump.
    pub problem: Option<String>,
}

#[derive(Serialize)]
pub struct Amiibos {
    pub folder: String,
    pub amiibos: Vec<Amiibo>,
}

/// runtime/amiibo.c amiibo_validate_dump: 540 bytes, the amiibo capability container, a UID that is not blank, both
/// UID check bytes.
fn problem(d: &[u8]) -> Option<&'static str> {
    if d.len() != DUMP_SIZE {
        return Some("amiibo_size");
    }
    if d[0x0C..0x10] != [0xF1, 0x10, 0xFF, 0xEE] {
        return Some("amiibo_not");
    }
    let uid = [d[0], d[1], d[2], d[4], d[5], d[6], d[7]];
    if uid.iter().all(|&b| b == 0) || uid.iter().all(|&b| b == 0xFF) {
        return Some("amiibo_not");
    }
    if d[3] != 0x88 ^ d[0] ^ d[1] ^ d[2] || d[8] != d[4] ^ d[5] ^ d[6] ^ d[7] {
        return Some("amiibo_not");
    }
    None
}

/// The id at 0x54 and what the database says of it: (id, name, amiibo series, game series).
fn identify(d: &[u8]) -> (Option<String>, Option<String>, Option<String>, Option<String>) {
    if d.len() < 0x5C {
        return (None, None, None, None);
    }
    let id: String = d[0x54..0x5C].iter().map(|b| format!("{b:02x}")).collect();
    let db = db();
    let name = db["amiibos"][format!("0x{id}")]["name"].as_str().map(String::from);
    let series = db["amiibo_series"][format!("0x{}", &id[12..14])].as_str().map(String::from);
    let game = db["game_series"][format!("0x{}", &id[0..3])].as_str().map(String::from);
    (Some(id), name, series, game)
}

fn read_one(folder: &Path, path: &Path) -> Amiibo {
    let file = path.strip_prefix(folder).unwrap_or(path).to_string_lossy().replace('\\', "/");
    match fs::read(path) {
        Ok(d) => {
            let bad = problem(&d);
            let (id, name, series, game) = if bad.is_none() { identify(&d) } else { (None, None, None, None) };
            Amiibo { file, name, series, game, id, problem: bad.map(String::from) }
        }
        Err(e) => Amiibo { file, name: None, series: None, game: None, id: None, problem: Some(e.to_string()) },
    }
}

/// The amiibo folder: amiibo_dir of totk.ini (relative to the build folder, the game's working folder), else amiibo.
pub fn folder(install: &Path) -> PathBuf {
    match ini::value(&ini::read(install), "amiibo_dir").filter(|v| !v.is_empty()) {
        Some(d) => install.join(d.trim_start_matches("./")),
        None => install.join("amiibo"),
    }
}

fn is_dump(p: &Path) -> bool {
    p.extension().is_some_and(|e| e.eq_ignore_ascii_case("bin") || e.eq_ignore_ascii_case("nfc"))
}

fn files(folder: &Path) -> Vec<PathBuf> {
    let mut out = vec![];
    let mut stack = vec![(folder.to_path_buf(), 0)];
    while let Some((d, depth)) = stack.pop() {
        let Ok(rd) = fs::read_dir(&d) else { continue };
        for e in rd.flatten() {
            let p = e.path();
            match e.file_type() {
                Ok(t) if t.is_dir() && depth < MAX_DEPTH => stack.push((p, depth + 1)),
                Ok(t) if t.is_file() && is_dump(&p) => out.push(p),
                _ => {}
            }
        }
    }
    out
}

pub fn list(install: &Path) -> Amiibos {
    let dir = folder(install);
    let mut amiibos: Vec<Amiibo> = files(&dir).iter().map(|p| read_one(&dir, p)).collect();
    amiibos.sort_by_key(|a| (a.problem.is_some(), a.name.clone().unwrap_or_else(|| a.file.clone()).to_lowercase(), a.file.len(), a.file.to_lowercase()));
    Amiibos { folder: dir.to_string_lossy().into_owned(), amiibos }
}

/// A file name for an amiibo: its name without what Windows refuses in a file name.
fn file_name(name: &str, ext: &str) -> String {
    let n: String = name.chars().map(|c| if "<>:\"/\\|?*".contains(c) || c.is_control() { '-' } else { c }).collect();
    let n = n.trim().trim_end_matches('.').to_string();
    format!("{}.{ext}", if n.is_empty() { "amiibo" } else { &n })
}

/// A free path in `dir` for `name`: "<stem> (2).<ext>" and so on when it is taken.
fn free_path(dir: &Path, name: &str) -> PathBuf {
    let p = Path::new(name);
    let stem = p.file_stem().unwrap().to_string_lossy().into_owned();
    let ext = p.extension().map(|e| e.to_string_lossy().into_owned()).unwrap_or_default();
    (1..).map(|n| if n == 1 { dir.join(name) } else { dir.join(format!("{stem} ({n}).{ext}")) }).find(|p| !p.exists()).unwrap()
}

#[derive(Serialize)]
pub struct Added {
    pub added: Vec<String>,
    /// (file name, reason id)
    pub refused: Vec<(String, String)>,
}

/// Copies dropped dumps into the amiibo folder under the amiibo's name (the file's own name when the database does
/// not know it). A dump the folder already holds, byte for byte, is not copied again.
pub fn add(install: &Path, paths: &[String]) -> Result<Added, String> {
    let dir = folder(install);
    fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    let mut have: Vec<Vec<u8>> = files(&dir).iter().filter_map(|p| fs::read(p).ok()).collect();
    let mut out = Added { added: vec![], refused: vec![] };
    for p in paths {
        let path = Path::new(p);
        let shown = path.file_name().map(|s| s.to_string_lossy().into_owned()).unwrap_or_else(|| p.clone());
        if !path.is_file() || !is_dump(path) {
            out.refused.push((shown, "amiibo_ext".into()));
            continue;
        }
        let d = match fs::read(path) {
            Ok(d) => d,
            Err(e) => {
                out.refused.push((shown, e.to_string()));
                continue;
            }
        };
        if let Some(why) = problem(&d) {
            out.refused.push((shown, why.into()));
            continue;
        }
        if have.iter().any(|h| *h == d) {
            out.refused.push((shown, "amiibo_there".into()));
            continue;
        }
        let ext = path.extension().unwrap().to_string_lossy().to_ascii_lowercase();
        let target = match identify(&d).1 {
            Some(name) => free_path(&dir, &file_name(&name, &ext)),
            None => free_path(&dir, &shown),
        };
        fs::write(&target, &d).map_err(|e| e.to_string())?;
        have.push(d);
        out.added.push(target.file_name().unwrap().to_string_lossy().into_owned());
    }
    Ok(out)
}

/// A file the page names: inside the amiibo folder, a dump, and there.
fn inside(install: &Path, file: &str) -> Result<PathBuf, String> {
    if file.split(['/', '\\']).any(|c| c == ".." || c.is_empty()) || Path::new(file).is_absolute() || file.contains(':') {
        return Err("bad_name".into());
    }
    let p = folder(install).join(file);
    if p.is_file() && is_dump(&p) { Ok(p) } else { Err("missing".into()) }
}

pub fn remove(install: &Path, file: &str) -> Result<(), String> {
    util::recycle(&inside(install, file)?)
}

/// Renames every known dump whose file name is not its amiibo's name; returns how many were renamed.
pub fn rename_all(install: &Path) -> Result<usize, String> {
    let dir = folder(install);
    let mut n = 0;
    for p in files(&dir) {
        let Ok(d) = fs::read(&p) else { continue };
        if problem(&d).is_some() {
            continue;
        }
        let Some(name) = identify(&d).1 else { continue };
        let ext = p.extension().unwrap().to_string_lossy().to_ascii_lowercase();
        let want = file_name(&name, &ext);
        let current = p.file_name().unwrap().to_string_lossy().into_owned();
        let stem = Path::new(&want).file_stem().unwrap().to_string_lossy().into_owned();
        // Already its name, or its name with a number after it.
        if current.eq_ignore_ascii_case(&want) || (current.starts_with(&format!("{stem} (")) && current.ends_with(&format!(").{ext}"))) {
            continue;
        }
        let target = free_path(p.parent().unwrap(), &want);
        fs::rename(&p, &target).map_err(|e| e.to_string())?;
        n += 1;
    }
    Ok(n)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A dump that passes the game's checks, with the given amiibo id at 0x54.
    fn dump(id: [u8; 8], uid0: u8) -> Vec<u8> {
        let mut d = vec![0u8; DUMP_SIZE];
        d[..3].copy_from_slice(&[0x04, uid0, 0x22]);
        d[3] = 0x88 ^ d[0] ^ d[1] ^ d[2];
        d[4..8].copy_from_slice(&[0x33, 0x44, 0x55, 0x66]);
        d[8] = d[4] ^ d[5] ^ d[6] ^ d[7];
        d[0x0C..0x10].copy_from_slice(&[0xF1, 0x10, 0xFF, 0xEE]);
        d[0x54..0x5C].copy_from_slice(&id);
        d
    }
    const LINK: [u8; 8] = [0x01, 0x00, 0x00, 0x00, 0x00, 0x04, 0x00, 0x02];

    #[test]
    fn database_names_an_id() {
        let (id, name, series, game) = identify(&dump(LINK, 1));
        assert_eq!(id.as_deref(), Some("0100000000040002"));
        assert_eq!(name.as_deref(), Some("Link"));
        assert_eq!(series.as_deref(), Some("Super Smash Bros."));
        assert_eq!(game.as_deref(), Some("The Legend of Zelda"));
    }

    #[test]
    fn checks_like_the_game() {
        assert_eq!(problem(&dump(LINK, 1)), None);
        assert_eq!(problem(&dump(LINK, 1)[..532]), Some("amiibo_size"));
        let mut bad = dump(LINK, 1);
        bad[3] ^= 1;
        assert_eq!(problem(&bad), Some("amiibo_not"));
        assert_eq!(file_name("Link: The Wind / Waker?", "bin"), "Link- The Wind - Waker-.bin");
    }

    #[test]
    fn add_rename_remove() {
        let root = std::env::temp_dir().join(format!("horimist-amiibo-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let src = root.join("drop");
        fs::create_dir_all(&src).unwrap();
        fs::write(src.join("0001.bin"), dump(LINK, 1)).unwrap();
        fs::write(src.join("0002.bin"), dump(LINK, 2)).unwrap();
        fs::write(src.join("odd.bin"), dump([0xff; 8], 3)).unwrap();
        fs::write(src.join("short.bin"), vec![0u8; 532]).unwrap();
        fs::write(src.join("notes.txt"), "x").unwrap();
        let p = |n: &str| src.join(n).to_string_lossy().into_owned();
        let inst = root.join("build");
        fs::create_dir_all(&inst).unwrap();
        let r = add(&inst, &[p("0001.bin"), p("0002.bin"), p("odd.bin"), p("short.bin"), p("notes.txt"), p("0001.bin")]).unwrap();
        assert_eq!(r.added, ["Link.bin", "Link (2).bin", "odd.bin"]);
        assert_eq!(r.refused.iter().map(|(_, w)| w.as_str()).collect::<Vec<_>>(), ["amiibo_size", "amiibo_ext", "amiibo_there"]);
        let l = list(&inst);
        assert_eq!(l.amiibos.iter().map(|a| a.file.as_str()).collect::<Vec<_>>(), ["Link.bin", "Link (2).bin", "odd.bin"]);
        assert_eq!(l.amiibos[2].name, None);

        // A file the player named by hand is renamed; a numbered one is left.
        fs::create_dir_all(inst.join("amiibo/zelda")).unwrap();
        fs::write(inst.join("amiibo/zelda/AB12.bin"), dump(LINK, 4)).unwrap();
        assert_eq!(rename_all(&inst).unwrap(), 1);
        assert!(inst.join("amiibo/zelda/Link.bin").is_file());

        assert_eq!(remove(&inst, "../build/amiibo/Link.bin").unwrap_err(), "bad_name");
        remove(&inst, "zelda/Link.bin").unwrap();
        assert!(!inst.join("amiibo/zelda/Link.bin").exists());
        fs::remove_dir_all(&root).unwrap();
    }
}
