//! Update check: the launcher's page fetches the repository's release list from GitHub's API
//! (https://api.github.com/repos/<REPO>/releases) and this module picks the newest release that is newer than the one
//! installed, on the same channel: a release candidate sees release candidates and full releases, a full release sees
//! only full releases. Horimist.exe and the builder ship together in one release, so one version covers both.
use serde::Serialize;
use serde_json::Value;
use std::cmp::Ordering;

/// The GitHub repository Horimist is published from (owner/name).
pub const REPO: &str = "HorimiX/horimist";

/// A release newer than the installed one.
#[derive(Serialize, Debug, PartialEq)]
pub struct Update {
    pub version: String,
    pub url: String,
    pub prerelease: bool,
}

/// A version as Horimist writes it: 1.0.0, 1.0.0-rc1, an optional leading v and an optional +commit, which is ignored.
#[derive(Debug, PartialEq, Eq)]
struct Version {
    core: Vec<u64>,
    pre: Option<String>,
}

fn parse(text: &str) -> Option<Version> {
    let text = text.trim().trim_start_matches(['v', 'V']);
    let text = text.split('+').next()?;
    let (core, pre) = match text.split_once('-') {
        Some((core, pre)) if !pre.is_empty() => (core, Some(pre.to_ascii_lowercase())),
        Some(_) => return None,
        None => (text, None),
    };
    let core: Option<Vec<u64>> = core.split('.').map(|n| n.parse().ok()).collect();
    let core = core.filter(|c| !c.is_empty() && c.len() <= 4)?;
    Some(Version { core, pre })
}

/// Splits a pre-release label into its letter and number runs ("rc12" -> rc, 12) so rc10 sorts after rc9.
fn pre_parts(pre: &str) -> Vec<Result<u64, String>> {
    let mut parts = vec![];
    let mut run = String::new();
    for c in pre.chars() {
        if !run.is_empty() && run.chars().next().unwrap().is_ascii_digit() != c.is_ascii_digit() {
            parts.push(run.parse().map_err(|_| run.clone()));
            run.clear();
        }
        if c.is_ascii_alphanumeric() {
            run.push(c);
        }
    }
    if !run.is_empty() {
        parts.push(run.parse().map_err(|_| run.clone()));
    }
    parts
}

fn compare(a: &Version, b: &Version) -> Ordering {
    let len = a.core.len().max(b.core.len());
    for i in 0..len {
        let (x, y) = (a.core.get(i).copied().unwrap_or(0), b.core.get(i).copied().unwrap_or(0));
        if x != y {
            return x.cmp(&y);
        }
    }
    match (&a.pre, &b.pre) {
        (None, None) => Ordering::Equal,
        (None, Some(_)) => Ordering::Greater, // 1.0.0 is after 1.0.0-rc1
        (Some(_), None) => Ordering::Less,
        (Some(x), Some(y)) => {
            let (x, y) = (pre_parts(x), pre_parts(y));
            for (p, q) in x.iter().zip(y.iter()) {
                let o = match (p, q) {
                    (Ok(m), Ok(n)) => m.cmp(n),
                    (Err(m), Err(n)) => m.cmp(n),
                    (Ok(_), Err(_)) => Ordering::Less,
                    (Err(_), Ok(_)) => Ordering::Greater,
                };
                if o != Ordering::Equal {
                    return o;
                }
            }
            x.len().cmp(&y.len())
        }
    }
}

/// The newest release of `releases` (GitHub's list, newest first or not) that is newer than `installed` on its
/// channel. Drafts, unreadable tags and pages outside the repository's releases are skipped.
pub fn newer(releases: &Value, installed: &str) -> Option<Update> {
    let current = parse(installed)?;
    let prefix = format!("https://github.com/{REPO}/releases/");
    let mut best: Option<(Version, Update)> = None;
    for r in releases.as_array()? {
        if r.get("draft").and_then(Value::as_bool).unwrap_or(false) {
            continue;
        }
        let (Some(tag), Some(url)) = (r.get("tag_name").and_then(Value::as_str), r.get("html_url").and_then(Value::as_str)) else {
            continue;
        };
        let Some(v) = parse(tag) else { continue };
        if !url.starts_with(&prefix) || (v.pre.is_some() && current.pre.is_none()) {
            continue;
        }
        if compare(&v, &current) != Ordering::Greater || best.as_ref().is_some_and(|(b, _)| compare(&v, b) != Ordering::Greater) {
            continue;
        }
        let version = tag.trim_start_matches(['v', 'V']).to_string();
        best = Some((v, Update { version, url: url.to_string(), prerelease: r.get("prerelease").and_then(Value::as_bool).unwrap_or(false) }));
    }
    best.map(|(_, u)| u)
}

/// Opens a release page of the repository in the browser, and nothing else.
pub fn open(url: &str) -> Result<(), String> {
    if !url.starts_with(&format!("https://github.com/{REPO}/releases/")) {
        return Err("not_a_release".into());
    }
    crate::util::open_url(url)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn rel(tag: &str, pre: bool) -> Value {
        json!({"tag_name": tag, "html_url": format!("https://github.com/{REPO}/releases/tag/{tag}"), "prerelease": pre, "draft": false})
    }

    #[test]
    fn orders_versions() {
        let v = |s| parse(s).unwrap();
        assert_eq!(compare(&v("1.0.0-rc2"), &v("1.0.0-rc1")), Ordering::Greater);
        assert_eq!(compare(&v("1.0.0-rc10"), &v("1.0.0-rc9")), Ordering::Greater);
        assert_eq!(compare(&v("1.0.0"), &v("1.0.0-rc9")), Ordering::Greater);
        assert_eq!(compare(&v("1.0.1"), &v("1.0.0")), Ordering::Greater);
        assert_eq!(compare(&v("v1.0.0-rc1+1e219fd"), &v("1.0.0-rc1")), Ordering::Equal);
        assert_eq!(compare(&v("1.1"), &v("1.0.9")), Ordering::Greater);
        assert!(parse("latest").is_none() && parse("1.0.0-").is_none() && parse("").is_none());
    }

    #[test]
    fn picks_the_newest_on_the_channel() {
        let list = json!([rel("v1.0.0-rc3", true), rel("v1.0.0-rc2", true), rel("v1.0.0-rc1", true), rel("v0.9.0", false)]);
        let u = newer(&list, "1.0.0-rc1+1e219fd").unwrap();
        assert_eq!((u.version.as_str(), u.prerelease), ("1.0.0-rc3", true));
        assert!(newer(&list, "1.0.0-rc3").is_none());
        // a full release sees no release candidate, but a release candidate sees the full release
        assert!(newer(&json!([rel("v1.1.0-rc1", true)]), "1.0.0").is_none());
        assert_eq!(newer(&json!([rel("v1.0.0", false), rel("v1.0.0-rc2", true)]), "1.0.0-rc1").unwrap().version, "1.0.0");
    }

    #[test]
    fn skips_drafts_bad_tags_and_foreign_pages() {
        let mut draft = rel("v2.0.0", false);
        draft["draft"] = json!(true);
        let foreign = json!({"tag_name": "v3.0.0", "html_url": "https://example.com/x", "prerelease": false, "draft": false});
        let list = json!([draft, foreign, rel("nightly", false), rel("v1.0.0-rc2", true)]);
        assert_eq!(newer(&list, "1.0.0-rc1").unwrap().version, "1.0.0-rc2");
        assert!(newer(&json!({"message": "API rate limit exceeded"}), "1.0.0-rc1").is_none());
        assert!(newer(&list, "unknown").is_none());
    }

    #[test]
    fn opens_only_release_pages() {
        assert_eq!(open("https://example.com/").unwrap_err(), "not_a_release");
        assert_eq!(open(&format!("https://github.com/{REPO}/issues")).unwrap_err(), "not_a_release");
    }
}
