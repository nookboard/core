//! The plugin store: a public GitHub repository where every top-level folder is one plugin.

use std::collections::{BTreeMap, BTreeSet};
use std::io::Cursor;
use std::path::Path;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde::Serialize;
use zip::ZipArchive;

use crate::fetch::{FetchError, fetch};
use crate::install::{InstallError, install, parts, unpack};
use crate::log;
use crate::plugins::{LoadError, Manifest, Unsupported, read_manifest};
use crate::util::lock;

/// The whole repository in one download. Unlike the GitHub API, it has no hourly request limit.
pub const STORE_URL: &str = "https://codeload.github.com/nookboard/plugins/zip/refs/heads/main";
const MAX_DOWNLOAD: u64 = 20 << 20;
const MAX_MANIFEST: u64 = 256 << 10;
const MAX_FILE: u64 = 1 << 20;
const MAX_AGE: Duration = Duration::from_secs(600);

/// What to tell someone when the store cannot be used.
#[derive(Debug)]
pub struct StoreError(pub String);

/// A plugin in the store.
#[derive(Clone, Serialize)]
#[serde(untagged)]
pub enum Offer {
    Ready(Arc<Manifest>),
    Blocked(Arc<Unsupported>),
}

impl Offer {
    pub fn id(&self) -> &str {
        match self {
            Self::Ready(manifest) => &manifest.id,
            Self::Blocked(plugin) => &plugin.about.id,
        }
    }

    pub fn name(&self) -> &str {
        match self {
            Self::Ready(manifest) => &manifest.name,
            Self::Blocked(plugin) => &plugin.about.name,
        }
    }

    pub fn version(&self) -> &str {
        match self {
            Self::Ready(manifest) => &manifest.version,
            Self::Blocked(plugin) => &plugin.about.version,
        }
    }
}

/// The archive, and each plugin in it with its folder.
struct Download {
    data: Arc<Vec<u8>>,
    catalog: BTreeMap<String, (Offer, Vec<String>)>,
    fetched: Instant,
}

/// Finds <repository>/<id>/manifest.json files. A broken plugin never hides the others.
fn read_catalog(data: &[u8]) -> Result<BTreeMap<String, (Offer, Vec<String>)>, StoreError> {
    let unreadable = |error: zip::result::ZipError| {
        log!("store archive is unreadable: {error}");
        StoreError("플러그인 저장소의 파일을 읽을 수 없습니다".into())
    };
    let mut archive = ZipArchive::new(Cursor::new(data)).map_err(unreadable)?;
    let names: BTreeSet<String> = archive.file_names().flatten().map(String::from).collect();
    let mut catalog = BTreeMap::new();
    for index in 0..archive.len() {
        let file = archive.by_index_raw(index).map_err(unreadable)?;
        let (size, Ok(name)) = (file.size(), file.name().map(String::from)) else { continue };
        drop(file);
        let Some([repository, folder, "manifest.json"]) =
            parts(&name).as_deref().map(|p| <[&str; 3]>::try_from(p).unwrap_or_default())
        else {
            continue;
        };
        if folder.starts_with('.') || name.ends_with('/') {
            continue;
        }
        let read = || -> Result<Offer, String> {
            if size > MAX_MANIFEST {
                return Err("manifest.json is too large".into());
            }
            let offer = match read_manifest(&unpack(&mut archive, index)?) {
                Ok(manifest) if !names.contains(&format!("{repository}/{folder}/{}", manifest.entry())) => {
                    return Err(format!("missing {}", manifest.entry()));
                }
                Ok(manifest) => Offer::Ready(Arc::new(manifest)),
                Err(LoadError::CoreTooOld(plugin)) => Offer::Blocked(Arc::from(plugin)),
                Err(error) => return Err(error.to_string()),
            };
            if offer.id() == folder { Ok(offer) } else { Err(format!("id '{}' must match folder name", offer.id())) }
        };
        let found = { read }();
        match found {
            Ok(offer) => {
                catalog.insert(folder.to_owned(), (offer, vec![repository.to_owned(), folder.to_owned()]));
            }
            Err(error) => log!("store plugin {folder} skipped: {error}"),
        }
    }
    Ok(catalog)
}

pub struct Store {
    pub url: String,
    held: Mutex<Option<Download>>,
    /// Only one download at a time. Others wait for it, and then use it as well.
    fetching: tokio::sync::Mutex<()>,
}

impl Store {
    pub fn new(url: String) -> Self {
        Self { url, held: Mutex::new(None), fetching: tokio::sync::Mutex::new(()) }
    }

    /// What the last download had, without asking again.
    pub fn listed(&self) -> Vec<Offer> {
        lock(&self.held).iter().flat_map(|held| held.catalog.values()).map(|(offer, _)| offer.clone()).collect()
    }

    pub async fn plugins(&self, refresh: bool) -> Result<Vec<Offer>, StoreError> {
        let _alone = self.fetching.lock().await;
        let is_fresh = lock(&self.held).as_ref().is_some_and(|held| held.fetched.elapsed() <= MAX_AGE);
        if refresh || !is_fresh {
            let data = fetch(self.url.clone(), MAX_DOWNLOAD).await.map_err(|error| {
                StoreError(match error {
                    FetchError::Status(404) => {
                        "플러그인 저장소를 찾을 수 없습니다. 비공개이거나 주소가 바뀌었습니다".into()
                    }
                    FetchError::Status(status) => format!("플러그인 저장소가 응답하지 않습니다 (HTTP {status})"),
                    FetchError::TooLarge => "플러그인 저장소가 너무 큽니다".into(),
                    FetchError::Unreachable(reason) => {
                        log!("store download failed: {reason}");
                        "플러그인 저장소에 연결할 수 없습니다. Pi의 인터넷 연결을 확인하세요".into()
                    }
                })
            })?;
            let catalog = read_catalog(&data)?;
            *lock(&self.held) = Some(Download { data: Arc::new(data), catalog, fetched: Instant::now() });
        }
        Ok(self.listed())
    }

    /// The last download, and the folder of a plugin in it.
    fn place(&self, id: &str) -> Option<(Arc<Vec<u8>>, Vec<String>)> {
        let held = lock(&self.held);
        let held = held.as_ref()?;
        Some((held.data.clone(), held.catalog.get(id)?.1.clone()))
    }

    /// A file next to the manifest of a listed plugin, from the last download.
    pub fn file(&self, id: &str, name: &str) -> Option<Vec<u8>> {
        let (data, folder) = self.place(id)?;
        let mut archive = ZipArchive::new(Cursor::new(data.as_slice())).ok()?;
        let index = archive.index_for_name(&format!("{}/{name}", folder.join("/")))?;
        let size = archive.by_index_raw(index).ok()?.size();
        if size <= MAX_FILE { unpack(&mut archive, index).ok() } else { None }
    }

    /// Installs from the same download the catalog came from, so it matches what was listed.
    pub async fn install(&self, id: &str, target: &Path, reserved: &BTreeSet<String>) -> Result<(), InstallProblem> {
        if lock(&self.held).is_none() {
            self.plugins(false).await.map_err(InstallProblem::Store)?;
        }
        let place = self.place(id).ok_or_else(|| InstallError("스토어에 없는 플러그인입니다".into()));
        let (data, folder) = place.map_err(InstallProblem::Plugin)?;
        install(&data, target, reserved, &folder).map_err(InstallProblem::Plugin)
    }
}

/// Whether the store or the plugin is why it was not installed.
pub enum InstallProblem {
    Store(StoreError),
    Plugin(InstallError),
}
