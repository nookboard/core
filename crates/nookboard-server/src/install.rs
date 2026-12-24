//! Installing plugins from ZIP files, uploaded or from the store, and removing them.

use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::io::{Cursor, Read};
use std::path::{Path, PathBuf};

use zip::ZipArchive;

use crate::files::TemporaryFolder;
use crate::plugins::{Manifest, load};

pub const MAX_UPLOAD: usize = 5 << 20;
const MAX_UNPACKED: u64 = 20 << 20;
const MAX_FILES: usize = 500;
/// Next to the plugins: the version before, for each one that was updated.
const PREVIOUS: &str = ".previous";
/// Dot folders are never loaded as plugins, so an interrupted install stays invisible.
const UNFINISHED: &str = ".install-";

/// What to tell someone whose plugin cannot be installed.
#[derive(Debug)]
pub struct InstallError(pub String);

type Installed<T> = Result<T, InstallError>;

fn refused<T>(reason: impl Into<String>) -> Installed<T> {
    Err(InstallError(reason.into()))
}

fn unusable(error: impl std::fmt::Display) -> InstallError {
    InstallError(format!("설치할 수 없는 플러그인입니다: {error}"))
}

/// The parts of a path inside a ZIP file. None for an absolute one, which is never inside the plugin's folder.
pub fn parts(name: &str) -> Option<Vec<&str>> {
    (!name.starts_with('/')).then(|| name.split('/').filter(|part| !matches!(*part, "" | ".")).collect())
}

/// The plugin's files by their place in the archive, relative to the folder that holds manifest.json.
fn members(archive: &mut ZipArchive<Cursor<&[u8]>>, within: &[String]) -> Installed<Vec<(usize, PathBuf)>> {
    let mut files: Vec<(usize, Vec<String>)> = Vec::new();
    let mut size = 0;
    for index in 0..archive.len() {
        let file = archive.by_index_raw(index).map_err(unusable)?;
        let name = file.name().map_err(unusable)?;
        if name.ends_with('/') || name.starts_with("__MACOSX/") {
            continue;
        }
        let Some(path) = parts(&name) else { continue };
        let path: Vec<String> = path.into_iter().map(String::from).collect();
        if path.starts_with(within) {
            size += file.size();
            files.push((index, path));
        }
    }
    if files.len() > MAX_FILES || size > MAX_UNPACKED {
        return refused("플러그인이 너무 큽니다");
    }
    if files.iter().any(|(_, path)| path.iter().any(|part| part == ".." || part.contains('\0'))) {
        return refused("ZIP 안에 잘못된 경로가 있습니다");
    }
    let mut roots = files.iter().filter_map(|(_, path)| match path.split_last() {
        Some((name, folder)) if name == "manifest.json" => Some(folder.to_vec()),
        _ => None,
    });
    let (Some(root), None) = (roots.next(), roots.next()) else {
        return refused("ZIP에는 manifest.json이 하나만 있어야 합니다");
    };
    let inside = files.into_iter().filter(|(_, path)| path.starts_with(&root));
    Ok(inside.map(|(index, path)| (index, path[root.len()..].iter().collect())).collect())
}

/// Unpacks a file. Its size was only a claim until now.
pub fn unpack(archive: &mut ZipArchive<Cursor<&[u8]>>, index: usize) -> Result<Vec<u8>, String> {
    let mut file = archive.by_index(index).map_err(|error| error.to_string())?;
    let (size, mut data) = (file.size(), Vec::new());
    file.by_ref().take(size + 1).read_to_end(&mut data).map_err(|error| error.to_string())?;
    if data.len() as u64 == size { Ok(data) } else { Err("a file has another size than announced".into()) }
}

/// Unpacks into target/<id>, replacing an older version only once the new one is valid.
///
/// Only the files under `within` are used, for a ZIP that holds more than one plugin.
pub fn install(data: &[u8], target: &Path, reserved: &BTreeSet<String>, within: &[String]) -> Installed<()> {
    fs::create_dir_all(target).map_err(unusable)?;
    let temporary = TemporaryFolder::new(target, UNFINISHED).map_err(unusable)?;
    let new = temporary.join("new");
    let mut archive = ZipArchive::new(Cursor::new(data)).map_err(unusable)?;
    for (index, path) in members(&mut archive, within)? {
        let file = new.join(path);
        fs::create_dir_all(file.parent().unwrap_or(&new)).map_err(unusable)?;
        fs::write(file, unpack(&mut archive, index).map_err(unusable)?).map_err(unusable)?;
    }
    let manifest = load(&new).map_err(unusable)?;
    if reserved.contains(&manifest.id) {
        return refused(format!("{}는 개발 폴더의 플러그인이라 바꿀 수 없습니다", manifest.id));
    }
    replace(target, &manifest, &new, &temporary).map_err(unusable)
}

/// None also for a plugin that this core cannot run.
fn version(folder: &Path) -> Option<String> {
    load(folder).ok().map(|manifest| manifest.version)
}

/// Puts a version in place, and keeps the one it replaces.
fn replace(target: &Path, manifest: &Manifest, new: &Path, temporary: &TemporaryFolder) -> std::io::Result<()> {
    let (folder, previous) = (target.join(&manifest.id), target.join(PREVIOUS).join(&manifest.id));
    if folder.exists() {
        // Installing the same version again must not push out the one before.
        if version(&folder).is_none_or(|version| version == manifest.version) {
            fs::rename(&folder, temporary.join("old"))?;
        } else {
            fs::create_dir_all(target.join(PREVIOUS))?;
            if previous.exists() {
                fs::rename(&previous, temporary.join("older"))?;
            }
            fs::rename(&folder, previous)?;
        }
    }
    fs::rename(new, folder)
}

/// The versions that installed plugins can go back to.
pub fn previous_versions(target: &Path) -> BTreeMap<String, String> {
    let before = |id: String| version(&target.join(PREVIOUS).join(&id)).map(|version| (id, version));
    installed(target).into_iter().filter_map(before).collect()
}

/// Swaps a plugin with the version before, so that this can be undone the same way.
pub fn back(target: &Path, id: &str) -> Installed<()> {
    if !previous_versions(target).contains_key(id) {
        return refused("되돌릴 이전 버전이 없습니다");
    }
    let temporary = TemporaryFolder::new(target, UNFINISHED).map_err(unusable)?;
    let new = temporary.join("new");
    fs::rename(target.join(PREVIOUS).join(id), &new).map_err(unusable)?;
    replace(target, &load(&new).map_err(unusable)?, &new, &temporary).map_err(unusable)
}

/// The names of all folders in here, sorted.
pub fn folders(root: &Path) -> BTreeSet<String> {
    let entries = fs::read_dir(root).into_iter().flatten().flatten();
    entries.filter(|entry| entry.path().is_dir()).filter_map(|entry| entry.file_name().into_string().ok()).collect()
}

pub fn installed(target: &Path) -> BTreeSet<String> {
    folders(target).into_iter().filter(|name| !name.starts_with('.')).collect()
}

pub fn remove(target: &Path, id: &str) -> std::io::Result<bool> {
    if !installed(target).contains(id) {
        return Ok(false);
    }
    fs::remove_dir_all(target.join(id))?;
    let _ = fs::remove_dir_all(target.join(PREVIOUS).join(id)); // There is none if it was never updated.
    Ok(true)
}
