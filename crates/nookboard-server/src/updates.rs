//! Knows which updates there are, for the admin page and the Pi's own screen.

use std::collections::{BTreeMap, BTreeSet};
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use serde::Serialize;
use serde_json::Value;
use tokio::time::sleep;

use crate::log;
use crate::platform::release::{Core, Progress, Release};
use crate::plugins::Registry;
use crate::store::{Offer, Store};
use crate::util::{VERSION, lock, numbers};

const CHECK_EVERY: Duration = Duration::from_secs(24 * 3600);
const RETRY_AFTER: Duration = Duration::from_secs(15 * 60);

fn is_newer(version: &str, than: &str) -> bool {
    let (Some(mut a), Some(mut b)) = (numbers(version), numbers(than)) else { return version != than };
    let size = a.len().max(b.len()); // 1.0 and 1.0.0 are the same.
    a.resize(size, 0);
    b.resize(size, 0);
    a > b
}

#[derive(Serialize)]
pub struct PluginUpdate {
    pub id: String,
    pub name: String,
    current: String,
    version: String,
    /// Someone went back from it.
    returned: bool,
    blocked: Option<String>,
    new_permissions: Vec<&'static str>,
}

impl PluginUpdate {
    /// Whether nobody has to decide anything. New permissions need that, and versions that someone went back from.
    pub fn is_simple(&self) -> bool {
        self.blocked.is_none() && self.new_permissions.is_empty() && !self.returned
    }
}

#[derive(Serialize)]
pub struct CoreUpdate {
    current: &'static str,
    /// Otherwise it is a development folder, which is never changed.
    managed: bool,
    pub version: Option<String>,
    notes: Option<Value>,
    previous: Option<String>,
    pub returned: bool,
    progress: Option<Progress>,
}

#[derive(Serialize)]
pub struct Overview {
    checked: Option<u64>,
    error: Option<String>,
    pub core: CoreUpdate,
    pub plugins: Vec<PluginUpdate>,
}

#[derive(Default)]
struct Known {
    checked: Option<u64>,
    error: Option<String>,
    release: Option<Release>,
}

pub struct Updates {
    store: Arc<Store>,
    core: Arc<Core>,
    known: Mutex<Known>,
}

impl Updates {
    pub fn new(store: Arc<Store>, core: Arc<Core>) -> Self {
        Self { store, core, known: Mutex::default() }
    }

    pub async fn check(&self) {
        let mut problems = Vec::new();
        if let Err(error) = self.store.plugins(true).await {
            problems.push(error.0);
        }
        if self.core.runs_here() {
            match self.core.latest().await {
                Ok(release) => lock(&self.known).release = Some(release),
                Err(error) => problems.push(error.0),
            }
        }
        let mut known = lock(&self.known);
        if problems.is_empty() {
            known.checked = SystemTime::now().duration_since(UNIX_EPOCH).ok().map(|time| time.as_secs());
        }
        known.error = Some(problems.join("\n")).filter(|error| !error.is_empty());
    }

    /// Checks again and again for ever.
    pub async fn keep_checking(&self) {
        loop {
            self.check().await;
            let error = lock(&self.known).error.clone();
            if let Some(error) = &error {
                log!("checking for updates failed: {error}");
            }
            sleep(if error.is_some() { RETRY_AFTER } else { CHECK_EVERY }).await;
        }
    }

    /// Newer versions of installed plugins, also those that cannot be installed yet.
    fn plugins(
        &self,
        registry: &Registry,
        installed: &BTreeSet<String>,
        previous: &BTreeMap<String, String>,
    ) -> Vec<PluginUpdate> {
        let update = |offer: Offer| {
            let (id, version) = (offer.id(), offer.version());
            let current = &registry.plugins.get(id).filter(|_| installed.contains(id))?.manifest;
            is_newer(version, &current.version).then(|| PluginUpdate {
                id: id.into(),
                name: offer.name().into(),
                current: current.version.clone(),
                version: version.into(),
                returned: previous.get(id).is_some_and(|before| before == version),
                blocked: match &offer {
                    Offer::Ready(_) => None,
                    Offer::Blocked(plugin) => Some(plugin.blocked.clone()),
                },
                new_permissions: match &offer {
                    Offer::Ready(manifest) => manifest.permissions.beyond(current.permissions),
                    Offer::Blocked(_) => Vec::new(),
                },
            })
        };
        self.store.listed().into_iter().filter_map(update).collect()
    }

    pub fn view(
        &self,
        registry: &Registry,
        installed: &BTreeSet<String>,
        previous_plugins: &BTreeMap<String, String>,
    ) -> Overview {
        let previous = self.core.previous();
        let plugins = self.plugins(registry, installed, previous_plugins);
        let known = lock(&self.known);
        let offered = known.release.as_ref().filter(|release| is_newer(&release.version, VERSION));
        Overview {
            checked: known.checked,
            error: known.error.clone(),
            core: CoreUpdate {
                current: VERSION,
                managed: self.core.runs_here(),
                version: offered.map(|release| release.version.clone()),
                notes: offered.map(|release| release.notes.clone()),
                returned: offered.is_some_and(|release| previous.as_ref() == Some(&release.version)),
                previous,
                progress: self.core.progress(),
            },
            plugins,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn newer() {
        for (version, than, expected) in [
            ("0.10.0", "0.9.0", true),
            ("1.0", "1.0.0", false),
            ("1.0.1", "1.0", true),
            ("0.9", "1.0", false),
            ("beta", "1.0", true),
            ("beta", "beta", false),
        ] {
            assert_eq!(is_newer(version, than), expected, "{version} {than}");
        }
    }
}
