//! A build's totk.ini as the game reads it (runtime/cfg.c): `key = value` lines, '#' or ';' comments, [sections] only
//! group, a key is the setting's name with or without TOTK_, in any case, and the last line of a key wins. Writes keep
//! every other line, comment and the file's line ends, and replace the file in one rename.
use std::collections::HashMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::SystemTime;

pub fn read(install: &Path) -> String {
    fs::read_to_string(install.join("totk.ini")).unwrap_or_default()
}

pub fn write(install: &Path, text: &str) -> Result<(), String> {
    let path = install.join("totk.ini");
    let tmp = path.with_extension("ini.horimist-tmp");
    fs::write(&tmp, text).map_err(|e| e.to_string())?;
    fs::rename(&tmp, &path).map_err(|e| e.to_string())
}

/// The key of an active line, lower case and without TOTK_.
pub fn key_of(line: &str) -> Option<String> {
    let t = line.trim_start();
    if t.starts_with('#') || t.starts_with(';') || t.starts_with('[') {
        return None;
    }
    let (k, _) = t.split_once('=')?;
    let k = k.trim().to_ascii_lowercase();
    Some(k.strip_prefix("totk_").map(String::from).unwrap_or(k))
}

/// The value of the last active line of `key`.
pub fn value(text: &str, key: &str) -> Option<String> {
    text.lines().filter(|l| key_of(l).as_deref() == Some(key)).last().and_then(|l| l.split_once('=')).map(|(_, v)| v.trim().to_string())
}

/// A '|' list (mods_order, mods_disabled, ...).
pub fn names(text: &str, key: &str) -> Vec<String> {
    value(text, key).map(|v| v.split('|').map(|s| s.trim().to_string()).filter(|s| !s.is_empty()).collect()).unwrap_or_default()
}

/// The text with `key` set to `val` (None: its active lines removed): the first active line is replaced and later ones
/// dropped; with none, the line goes under [section], or a new [section] at the end.
pub fn set(text: &str, section: &str, key: &str, val: Option<&str>) -> String {
    let nl = if text.contains("\r\n") { "\r\n" } else { "\n" };
    let mut out: Vec<String> = vec![];
    let mut done = false;
    for l in text.lines() {
        if key_of(l).as_deref() == Some(key) {
            if let (Some(v), false) = (val, done) {
                out.push(format!("{key} = {v}"));
                done = true;
            }
            continue;
        }
        out.push(l.to_string());
    }
    if let (Some(v), false) = (val, done) {
        let head = format!("[{section}]");
        match out.iter().position(|l| l.trim().eq_ignore_ascii_case(&head)) {
            Some(i) => out.insert(i + 1, format!("{key} = {v}")),
            None => {
                if out.last().is_some_and(|l| !l.trim().is_empty()) {
                    out.push(String::new());
                }
                out.push(head);
                out.push(format!("{key} = {v}"));
            }
        }
    }
    let mut s = out.join(nl);
    if text.ends_with('\n') || text.is_empty() {
        s.push_str(nl);
    }
    s
}

/// Whether a build's runtime knows a setting: its kit's totk.ini.example names `ini_word`, or, for a build without a
/// kit, its totk.exe holds `exe_word` (the upper-case name in cfg.c's list). The exe answer is kept per exe file.
pub fn knows(install: &Path, ini_word: &str, exe_word: &str) -> bool {
    type Seen = HashMap<(PathBuf, String, u64, Option<SystemTime>), bool>;
    static SEEN: Mutex<Option<Seen>> = Mutex::new(None);
    if let Ok(text) = fs::read_to_string(install.join("build-kit").join("totk.ini.example")) {
        return text.contains(ini_word);
    }
    let exe = install.join("totk.exe");
    let Ok(meta) = fs::metadata(&exe) else { return false };
    let key = (exe.clone(), exe_word.to_string(), meta.len(), meta.modified().ok());
    if let Some(&known) = SEEN.lock().unwrap().get_or_insert_with(HashMap::new).get(&key) {
        return known;
    }
    let found = fs::read(&exe).map(|b| contains(&b, exe_word.as_bytes())).unwrap_or(false);
    SEEN.lock().unwrap().get_or_insert_with(HashMap::new).insert(key, found);
    found
}

fn contains(hay: &[u8], needle: &[u8]) -> bool {
    let mut i = 0;
    while let Some(p) = hay[i..].iter().position(|&b| b == needle[0]) {
        let at = i + p;
        if hay[at..].starts_with(needle) {
            return true;
        }
        i = at + 1;
    }
    false
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn set_places_and_removes() {
        assert_eq!(set("[mods]\r\n# mods_disabled =\r\n", "mods", "mods_disabled", Some("A|B")), "[mods]\r\nmods_disabled = A|B\r\n# mods_disabled =\r\n");
        assert_eq!(set("[mods]\nmods_disabled = A\nx = 1\nTOTK_MODS_DISABLED = C\n", "mods", "mods_disabled", Some("B")), "[mods]\nmods_disabled = B\nx = 1\n");
        assert_eq!(set("[mods]\nmods_disabled = A\n", "mods", "mods_disabled", None), "[mods]\n");
        assert_eq!(set("fov = 90\n", "mods", "mods_disabled", Some("A")), "fov = 90\n\n[mods]\nmods_disabled = A\n");
        assert_eq!(set("[Display]\nfov = 90\n", "display", "aniso", Some("16")), "[Display]\naniso = 16\nfov = 90\n");
        assert_eq!(value("a = 1\n# a = 2\nTOTK_A = 3\n", "a").as_deref(), Some("3"));
    }
}
