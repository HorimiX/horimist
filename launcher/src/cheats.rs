//! The Cheats page: the cheats of a build's enabled mods, read as runtime/cheats.c reads them, and their switches in
//! totk.ini (`cheat_<hash> = 1` under [cheats], the hash FNV-1a 32 of "<mod folder>/<cheat name>", "#2", "#3" after a
//! repeated name). A cheat file is `<mod>/cheats/<build id>.txt`, the cheats folder found where runtime/mods.c
//! find_root looks. What the setup built is in build-cache/cheats.status; a cheat it has not seen is sorted by the
//! game at start, which rebuilds itself for new code cheats (docs/cheats.md). A dropped .txt becomes a mod of its own.
use serde::Serialize;
use std::fs;
use std::path::{Path, PathBuf};

use crate::{ini, mods, util};

const TITLE: &str = "0100F2C0115B6000";

/// The build id a cheat file is named after, by game update (docs/cheats.md).
fn build_id(version: &str) -> Option<&'static str> {
    match version {
        "1.4.3" => Some("277178B7DBA1B6D4"),
        "1.2.1" => Some("9B4E43650501A4D4"),
        _ => None,
    }
}

fn game_version(install: &Path) -> Option<String> {
    let v: serde_json::Value = serde_json::from_str(&fs::read_to_string(install.join("totk-install.json")).ok()?).ok()?;
    v.get("version")?.as_str().map(String::from)
}

#[derive(Serialize, Clone)]
pub struct Cheat {
    pub name: String,
    /// The totk.ini key, cheat_<hash>.
    pub key: String,
    /// heading, master, code, key, data, restore, unsupported, or new (not built or sorted yet: the game does it).
    pub kind: String,
    pub on: bool,
    /// The setup's note (why a cheat is not supported, the buttons it waits for).
    pub note: String,
}

#[derive(Serialize)]
pub struct ModCheats {
    pub r#mod: String,
    pub cheats: Vec<Cheat>,
}

#[derive(Serialize)]
pub struct Cheats {
    /// The cheat file's name for this build's game update; None when the update is unknown.
    pub file: Option<String>,
    pub mods: Vec<ModCheats>,
}

fn fnv(s: &[u8]) -> u32 {
    s.iter().fold(0x811C_9DC5u32, |h, &b| (h ^ b as u32).wrapping_mul(0x0100_0193))
}

/// One cheat as parse() in runtime/cheats.c reads it: its name between the brackets, the braces of a master cheat, the
/// 8-digit hex words after it.
struct Raw {
    name: String,
    master: bool,
    words: Vec<u32>,
}

fn parse(text: &str) -> Vec<Raw> {
    let text = text.strip_prefix('\u{feff}').unwrap_or(text);
    let mut out: Vec<Raw> = vec![];
    for line in text.split('\n') {
        let l = line.trim_start_matches([' ', '\t']).trim_end_matches(['\r', ' ', '\t']);
        let b = l.as_bytes();
        if b.len() >= 2 && (b[0] == b'[' || b[0] == b'{') && (b[b.len() - 1] == b']' || b[b.len() - 1] == b'}') {
            out.push(Raw { name: l[1..l.len() - 1].trim_matches([' ', '\t']).to_string(), master: b[0] == b'{', words: vec![] });
        } else if let Some(c) = out.last_mut() {
            for tok in l.split([' ', '\t']).filter(|t| t.len() == 8) {
                if let Ok(v) = u32::from_str_radix(tok, 16) {
                    c.words.push(v);
                }
            }
        }
    }
    out
}

/// The file `name` in a folder, its name in any case.
fn find_file(dir: &Path, name: &str) -> Option<PathBuf> {
    fs::read_dir(dir).ok()?.flatten().find(|e| e.file_name().to_string_lossy().eq_ignore_ascii_case(name)).map(|e| e.path())
}

/// A mod's cheats folder (runtime/mods.c find_root).
fn cheats_dir(mod_dir: &Path) -> Option<PathBuf> {
    [mod_dir.join("cheats"), mod_dir.join("atmosphere/contents").join(TITLE).join("cheats"), mod_dir.join("contents").join(TITLE).join("cheats"), mod_dir.join(TITLE).join("cheats")]
        .into_iter()
        .find(|p| p.is_dir())
}

/// The enabled mods in the game's order: mods_order first as listed, then the others by name (runtime/mods.c by_order).
fn ordered_mods(install: &Path) -> Vec<String> {
    let text = ini::read(install);
    let order = ini::names(&text, "mods_order");
    let mut names: Vec<String> = mods::list(install).mods.into_iter().filter(|m| m.enabled).map(|m| m.name).collect();
    names.sort_by(|a, b| {
        let (pa, pb) = (order.iter().position(|n| n == a), order.iter().position(|n| n == b));
        match (pa, pb) {
            (Some(x), Some(y)) => x.cmp(&y),
            (Some(_), None) => std::cmp::Ordering::Less,
            (None, Some(_)) => std::cmp::Ordering::Greater,
            (None, None) => a.as_bytes().cmp(b.as_bytes()),
        }
    });
    names
}

/// build-cache/cheats.status: key (8 upper hex), content hash, kind, buttons, note, tab-separated.
fn status_of<'a>(status: &'a str, key: &str) -> Option<Vec<&'a str>> {
    status.lines().find(|l| l.len() > 8 && l.starts_with(key) && l.as_bytes()[8] == b'\t').map(|l| l.trim_end_matches('\r').split('\t').collect())
}

pub fn list(install: &Path) -> Cheats {
    let Some(bid) = game_version(install).as_deref().and_then(build_id) else { return Cheats { file: None, mods: vec![] } };
    let file = format!("{bid}.txt");
    let text = ini::read(install);
    let status = fs::read_to_string(install.join("build-cache").join("cheats.status")).unwrap_or_default();
    let root = mods::folder(install);
    let mut out = vec![];
    for m in ordered_mods(install) {
        let Some(path) = cheats_dir(&root.join(&m)).and_then(|d| find_file(&d, &file)) else { continue };
        let Ok(bytes) = fs::read(&path) else { continue };
        let raw = parse(&String::from_utf8_lossy(&bytes));
        let mut cheats = vec![];
        for (i, c) in raw.iter().enumerate() {
            let dup = 1 + raw[..i].iter().filter(|r| r.name == c.name).count();
            let named = if dup > 1 { format!("{m}/{}#{dup}", c.name) } else { format!("{m}/{}", c.name) };
            let hash = fnv(named.as_bytes());
            let content = fnv(c.words.iter().map(|w| format!("{w:08X}")).collect::<Vec<_>>().join(" ").as_bytes());
            let key = format!("cheat_{hash:08x}");
            let (mut kind, mut note) = match status_of(&status, &format!("{hash:08X}")) {
                Some(f) if f.get(1) == Some(&format!("{content:08X}").as_str()) => {
                    (f.get(2).copied().unwrap_or("").to_string(), f.get(4).copied().unwrap_or("").to_string())
                }
                _ if c.words.is_empty() => ("heading".to_string(), String::new()),
                _ => ("new".to_string(), String::new()),
            };
            if c.master && !matches!(kind.as_str(), "heading" | "unsupported") {
                kind = "master".into();
            }
            if !["heading", "master", "code", "key", "data", "restore", "new"].contains(&kind.as_str()) {
                kind = "unsupported".into();
            }
            if kind == "heading" {
                note.clear();
                // The file's title line only names the game (runtime/ui/cheats_tab.cpp shows no row for it).
                if c.name.contains("TID=") {
                    continue;
                }
            }
            let on = kind == "master" || ini::value(&text, &key).is_some_and(|v| !v.is_empty() && v != "0");
            // The menu's font has no numero sign; the launcher's does, so the name stays as written.
            cheats.push(Cheat { name: c.name.clone(), key, kind, on, note });
        }
        if !cheats.is_empty() {
            out.push(ModCheats { r#mod: m, cheats });
        }
    }
    Cheats { file: Some(file), mods: out }
}

pub fn set(install: &Path, key: &str, on: bool) -> Result<(), String> {
    let ok = key.len() == 14 && key.starts_with("cheat_") && key[6..].bytes().all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase());
    if !ok {
        return Err("bad_name".into());
    }
    if util::game_running() {
        return Err("game_running".into());
    }
    let text = ini::read(install);
    ini::write(install, &ini::set(&text, "cheats", key, on.then_some("1")))
}

/// Adds dropped cheat files: each .txt becomes the mod `Cheats - <file name>` (just `Cheats` for a file named after
/// a build id), holding cheats/<this build's id>.txt. A taken name gets " 2", " 3" and so on.
pub fn import(install: &Path, paths: &[String]) -> Result<Vec<String>, String> {
    if util::game_running() {
        return Err("game_running".into());
    }
    let bid = game_version(install).as_deref().and_then(build_id).ok_or("cheats_unknown_version")?;
    let root = mods::folder(install);
    let mut added = vec![];
    for p in paths {
        let path = Path::new(p);
        if !path.extension().is_some_and(|e| e.eq_ignore_ascii_case("txt")) || !path.is_file() {
            return Err("cheats_not_txt".into());
        }
        let text = String::from_utf8_lossy(&fs::read(path).map_err(|e| e.to_string())?).into_owned();
        if parse(&text).iter().all(|c| c.words.is_empty()) {
            return Err("cheats_empty".into());
        }
        let stem = path.file_stem().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
        let base = if stem.len() == 16 && stem.bytes().all(|b| b.is_ascii_hexdigit()) {
            "Cheats".to_string()
        } else {
            format!("Cheats - {}", stem.replace('|', " "))
        };
        let name = (1..).map(|n| if n == 1 { base.clone() } else { format!("{base} {n}") }).find(|n| !root.join(n).exists()).unwrap();
        let dir = root.join(&name).join("cheats");
        fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
        fs::copy(path, dir.join(format!("{bid}.txt"))).map_err(|e| e.to_string())?;
        added.push(name);
    }
    Ok(added)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hash_matches_the_runtime() {
        // FNV-1a 32 reference values.
        assert_eq!(fnv(b""), 0x811C9DC5);
        assert_eq!(fnv(b"a"), 0xE40C292C);
    }

    #[test]
    fn list_toggle_import() {
        let root = std::env::temp_dir().join(format!("horimist-cheats-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(root.join("mods")).unwrap();
        fs::write(root.join("totk-install.json"), r#"{"version": "1.4.3"}"#).unwrap();
        fs::write(root.join("totk.ini"), "[mods]\nmods_order = B\n").unwrap();
        let file = "\u{feff}[Zelda TID=0100F2C0115B6000]\r\n\r\n[Player]\r\n[Inf hearts]\r\n04000000 01234567 00000000\r\n{Master}\r\n580F0000 00000001\r\n[Inf hearts]\r\n04000000 01234568 00000001\r\n";
        let a = root.join("mods/A/cheats");
        fs::create_dir_all(&a).unwrap();
        fs::write(a.join("277178b7dba1b6d4.txt"), file).unwrap();
        let b = root.join("mods/B/atmosphere/contents/0100F2C0115B6000/cheats");
        fs::create_dir_all(&b).unwrap();
        fs::write(b.join("277178B7DBA1B6D4.txt"), "[Speed]\n04000000 00000010 00000002\n").unwrap();

        let l = list(&root);
        assert_eq!(l.file.as_deref(), Some("277178B7DBA1B6D4.txt"));
        assert_eq!(l.mods.iter().map(|m| m.r#mod.as_str()).collect::<Vec<_>>(), ["B", "A"], "mods_order first");
        let a_cheats = &l.mods[1].cheats;
        assert_eq!(a_cheats.iter().map(|c| c.name.as_str()).collect::<Vec<_>>(), ["Player", "Inf hearts", "Master", "Inf hearts"], "no row for the title line");
        assert_eq!(a_cheats.iter().map(|c| c.kind.as_str()).collect::<Vec<_>>(), ["heading", "new", "master", "new"]);
        assert_eq!(a_cheats[1].key, format!("cheat_{:08x}", fnv(b"A/Inf hearts")));
        assert_eq!(a_cheats[3].key, format!("cheat_{:08x}", fnv(b"A/Inf hearts#2")));
        assert!(a_cheats[2].on, "a master cheat is always on");

        // The setup's status sorts a cheat when its words are the ones it saw.
        let content = fnv(b"04000000 01234567 00000000");
        fs::create_dir_all(root.join("build-cache")).unwrap();
        fs::write(root.join("build-cache/cheats.status"), format!("{:08X}\t{content:08X}\tunsupported\t0\topcode C4\r\n", fnv(b"A/Inf hearts"))).unwrap();
        let c = &list(&root).mods[1].cheats[1];
        assert_eq!((c.kind.as_str(), c.note.as_str()), ("unsupported", "opcode C4"));

        let key = list(&root).mods[0].cheats[0].key.clone();
        set(&root, &key, true).unwrap();
        assert!(list(&root).mods[0].cheats[0].on);
        assert!(ini::read(&root).contains(&format!("[cheats]\n{key} = 1")));
        set(&root, &key, false).unwrap();
        assert!(!ini::read(&root).contains(&key));
        assert_eq!(set(&root, "mods_order", true).unwrap_err(), "bad_name");

        // A disabled mod brings no cheats.
        fs::write(root.join("totk.ini"), "[mods]\nmods_disabled = A\n").unwrap();
        assert_eq!(list(&root).mods.len(), 1);

        let drop = root.join("My codes.txt");
        fs::write(&drop, "[Fly]\n04000000 00000020 00000003\n").unwrap();
        let bid_named = root.join("277178B7DBA1B6D4.txt");
        fs::write(&bid_named, "[Run]\n04000000 00000030 00000004\n").unwrap();
        let added = import(&root, &[drop.to_string_lossy().into(), bid_named.to_string_lossy().into(), drop.to_string_lossy().into()]).unwrap();
        assert_eq!(added, ["Cheats - My codes", "Cheats", "Cheats - My codes 2"]);
        assert!(root.join("mods/Cheats/cheats/277178B7DBA1B6D4.txt").is_file());
        let heading_only = root.join("empty.txt");
        fs::write(&heading_only, "[Only a title]\n").unwrap();
        assert_eq!(import(&root, &[heading_only.to_string_lossy().into()]).unwrap_err(), "cheats_empty");
        fs::remove_dir_all(&root).unwrap();
    }
}
