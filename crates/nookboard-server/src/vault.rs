//! Secret values for plugin backends, kept apart from the settings that browsers can read.

use std::collections::BTreeMap;
use std::io;
use std::path::{Path, PathBuf};

use indexmap::IndexMap;

use crate::config::read_file;
use crate::files::write_private;
use crate::log;

pub type Secrets = IndexMap<String, String>;

/// Not encrypted: the key would have to be on the same SD card.
pub struct Vault {
    path: PathBuf,
    items: IndexMap<String, Secrets>,
    pub error: Option<&'static str>,
}

impl Vault {
    pub fn new(path: &Path) -> Self {
        let mut vault = Self { path: path.into(), items: IndexMap::new(), error: None };
        if path.exists() {
            match read_file(path) {
                Ok(items) => vault.items = items,
                Err(_) => {
                    // The error's own text could quote a secret.
                    vault.error = Some("wrong format");
                    log!("secrets {} ignored: wrong format", path.display());
                }
            }
        }
        vault
    }

    pub fn values(&self, plugin: &str) -> Secrets {
        self.items.get(plugin).cloned().unwrap_or_default()
    }

    pub fn names(&self) -> BTreeMap<&str, Vec<&str>> {
        self.items
            .iter()
            .map(|(plugin, values)| {
                let mut names: Vec<&str> = values.keys().map(String::as_str).collect();
                names.sort_unstable();
                (plugin.as_str(), names)
            })
            .collect()
    }

    fn save(&mut self, items: IndexMap<String, Secrets>) -> io::Result<()> {
        write_private(&self.path, &serde_json::to_string_pretty(&items)?)?;
        self.items = items;
        Ok(())
    }

    pub fn set(&mut self, plugin: &str, name: &str, value: String) -> io::Result<()> {
        let mut items = self.items.clone();
        items.entry(plugin.into()).or_default().insert(name.into(), value);
        self.save(items)
    }

    pub fn remove(&mut self, plugin: &str, name: &str) -> io::Result<bool> {
        let mut items = self.items.clone();
        let Some(values) = items.get_mut(plugin) else { return Ok(false) };
        if values.shift_remove(name).is_none() {
            return Ok(false);
        }
        if values.is_empty() {
            items.shift_remove(plugin);
        }
        self.save(items).map(|()| true)
    }

    pub fn forget(&mut self, plugin: &str) -> io::Result<()> {
        let mut items = self.items.clone();
        if items.shift_remove(plugin).is_some() { self.save(items) } else { Ok(()) }
    }
}
