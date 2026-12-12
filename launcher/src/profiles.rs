//! Save profiles of a build: each one a game profile folder of its own (runtime/fs_host.c: the account id, the saves,
//! their automatic backups, the play time). The main profile is the folder the game uses by itself, `profile` next to
//! totk.exe, and is never moved. The others are `profiles/<id>/`, and Play starts the game with TOTK_PROFILE_DIR set
//! to one of them (runtime/main.c portable_paths; the environment wins over totk.ini). totk.ini and the mods stay
//! shared. The names and the chosen profile are kept in `profiles/profiles.json`; the game never reads it.
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};

use crate::{installs, util};

/// The main profile's id.
pub const MAIN: &str = "main";
const NAME_MAX: usize = 32;

#[derive(Serialize, Deserialize, Default)]
struct Meta {
    /// The main profile's name; None shows the launcher's own word for it.
    #[serde(default)]
    main_name: Option<String>,
    /// Folder id under profiles/ -> name.
    #[serde(default)]
    names: BTreeMap<String, String>,
    /// The profile Play uses; None or unknown is the main one.
    #[serde(default)]
    selected: Option<String>,
}

#[derive(Serialize)]
pub struct Profile {
    pub id: String,
    /// None for the main profile without a name of its own.
    pub name: Option<String>,
    pub main: bool,
    pub selected: bool,
    pub playtime: Option<u64>,
    /// When a save was last written (Unix seconds), if any.
    pub saved: Option<u64>,
}

fn meta_path(install: &Path) -> PathBuf {
    install.join("profiles").join("profiles.json")
}

fn load(install: &Path) -> Meta {
    fs::read_to_string(meta_path(install)).ok().and_then(|s| serde_json::from_str(&s).ok()).unwrap_or_default()
}

fn store(install: &Path, m: &Meta) -> Result<(), String> {
    let path = meta_path(install);
    fs::create_dir_all(path.parent().unwrap()).map_err(|e| e.to_string())?;
    let tmp = path.with_extension("json.tmp");
    fs::write(&tmp, serde_json::to_string_pretty(m).unwrap()).map_err(|e| e.to_string())?;
    fs::rename(&tmp, &path).map_err(|e| e.to_string())
}

fn valid_id(id: &str) -> bool {
    !id.is_empty() && id.len() <= 40 && id.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')
}

/// A profile's folder; an id the build does not have is refused.
pub fn dir(install: &Path, id: Option<&str>) -> Result<PathBuf, String> {
    match id {
        None | Some(MAIN) => Ok(install.join("profile")),
        Some(id) if valid_id(id) && load(install).names.contains_key(id) => Ok(install.join("profiles").join(id)),
        Some(_) => Err("no_profile".into()),
    }
}

/// The profile Play uses: its id, and the folder to pass the game when it is not the main one.
pub fn selected(install: &Path) -> (String, Option<PathBuf>) {
    match load(install).selected {
        Some(id) if id != MAIN && dir(install, Some(&id)).is_ok() => {
            let d = install.join("profiles").join(&id);
            (id, Some(d))
        }
        _ => (MAIN.into(), None),
    }
}

fn clean(name: &str) -> Result<String, String> {
    let n: String = name.trim().chars().filter(|c| !c.is_control()).take(NAME_MAX).collect();
    if n.is_empty() { Err("bad_name".into()) } else { Ok(n) }
}

pub fn list(install: &Path) -> Vec<Profile> {
    let m = load(install);
    let (sel, _) = selected(install);
    let one = |id: &str, name: Option<String>, main: bool| {
        let d = dir(install, Some(id)).unwrap();
        Profile { id: id.into(), name, main, selected: sel == id, playtime: installs::playtime_in(&d), saved: installs::last_save(&d) }
    };
    let mut out = vec![one(MAIN, m.main_name.clone(), true)];
    let mut others: Vec<_> = m.names.iter().collect();
    others.sort_by_key(|(_, n)| n.to_lowercase());
    out.extend(others.into_iter().map(|(id, n)| one(id, Some(n.clone()), false)));
    out
}

pub fn create(install: &Path, name: &str) -> Result<String, String> {
    let name = clean(name)?;
    let mut m = load(install);
    if m.names.values().chain(m.main_name.iter()).any(|n| n.eq_ignore_ascii_case(&name)) {
        return Err("profile_exists".into());
    }
    // p<date><time>, with a number after it when that one is taken (the clock counts seconds).
    let base = format!("p{}", util::stamp().replace(|c: char| !c.is_ascii_alphanumeric(), ""));
    let id = (0..)
        .map(|n| if n == 0 { base.clone() } else { format!("{base}-{n}") })
        .find(|id| !m.names.contains_key(id) && !install.join("profiles").join(id).exists())
        .unwrap();
    fs::create_dir_all(install.join("profiles").join(&id)).map_err(|e| e.to_string())?;
    m.names.insert(id.clone(), name);
    store(install, &m)?;
    Ok(id)
}

pub fn rename(install: &Path, id: &str, name: &str) -> Result<(), String> {
    let name = clean(name)?;
    dir(install, Some(id))?;
    let mut m = load(install);
    let taken = m.names.iter().filter(|(k, _)| k.as_str() != id).map(|(_, v)| v).chain(if id == MAIN { None } else { m.main_name.as_ref() });
    if taken.into_iter().any(|n| n.eq_ignore_ascii_case(&name)) {
        return Err("profile_exists".into());
    }
    if id == MAIN {
        m.main_name = Some(name);
    } else {
        m.names.insert(id.into(), name);
    }
    store(install, &m)
}

pub fn select(install: &Path, id: &str) -> Result<(), String> {
    dir(install, Some(id))?;
    let mut m = load(install);
    m.selected = (id != MAIN).then(|| id.to_string());
    store(install, &m)
}

/// Moves a profile's folder (its saves and their backups) to the Recycle Bin. The main profile stays.
pub fn remove(install: &Path, id: &str) -> Result<(), String> {
    if id == MAIN {
        return Err("profile_main".into());
    }
    if util::game_running() {
        return Err("game_running".into());
    }
    let d = dir(install, Some(id))?;
    if d.exists() {
        util::recycle(&d)?;
    }
    let mut m = load(install);
    m.names.remove(id);
    if m.selected.as_deref() == Some(id) {
        m.selected = None;
    }
    store(install, &m)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn create_select_rename_remove() {
        let root = std::env::temp_dir().join(format!("horimist-profiles-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(root.join("profile/save")).unwrap();
        fs::write(root.join("profile/playtime.txt"), "total_seconds 3600").unwrap();

        // A build without profiles.json: only the main profile, selected, and Play passes no folder.
        let l = list(&root);
        assert_eq!(l.len(), 1);
        assert!(l[0].main && l[0].selected && l[0].name.is_none());
        assert_eq!(l[0].playtime, Some(3600));
        assert_eq!(selected(&root), (MAIN.to_string(), None));

        let a = create(&root, "  Alice ").unwrap();
        let b = create(&root, "Bob").unwrap();
        assert_ne!(a, b);
        assert_eq!(create(&root, "alice").unwrap_err(), "profile_exists");
        assert_eq!(create(&root, " \t").unwrap_err(), "bad_name");
        assert!(root.join("profiles").join(&a).is_dir());

        select(&root, &b).unwrap();
        assert_eq!(selected(&root), (b.clone(), Some(root.join("profiles").join(&b))));
        assert_eq!(list(&root).iter().map(|p| p.name.clone().unwrap_or_default()).collect::<Vec<_>>(), ["", "Alice", "Bob"]);
        assert_eq!(select(&root, "../x").unwrap_err(), "no_profile");
        assert_eq!(dir(&root, Some("pnot-there")).unwrap_err(), "no_profile");

        rename(&root, MAIN, "Moi").unwrap();
        assert_eq!(rename(&root, &a, "moi").unwrap_err(), "profile_exists");
        rename(&root, &a, "Alice 2").unwrap();
        assert_eq!(list(&root)[0].name.as_deref(), Some("Moi"));

        assert_eq!(remove(&root, MAIN).unwrap_err(), "profile_main");
        remove(&root, &b).unwrap();
        assert!(!root.join("profiles").join(&b).exists());
        assert_eq!(selected(&root).0, MAIN, "removing the chosen profile goes back to the main one");
        assert!(root.join("profile/playtime.txt").exists(), "the main profile is never touched");
        fs::remove_dir_all(&root).unwrap();
    }
}
