//! Dashboard configuration and its on-disk storage.

use std::path::{Path, PathBuf};
use std::{fs, io};

use indexmap::IndexMap;
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};

use crate::files::{beside, write_private};
use crate::log;
use crate::platform::screen::Screen;
use crate::util::sha256;

/// The settings of a widget or a plugin, in the order they were saved.
pub type Settings = Map<String, Value>;

/// The hours when the screen is dark. The same start and end mean never.
///
/// The display does this by itself, see `nookboard/night.py`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(default, try_from = "Hours")]
pub struct Night {
    enabled: bool,
    start: String,
    end: String,
}

#[derive(Deserialize)]
#[serde(default)]
struct Hours {
    enabled: bool,
    start: String,
    end: String,
}

impl Default for Hours {
    fn default() -> Self {
        Self { enabled: true, start: "23:00".into(), end: "07:00".into() }
    }
}

impl TryFrom<Hours> for Night {
    type Error = &'static str;

    fn try_from(Hours { enabled, start, end }: Hours) -> Result<Self, Self::Error> {
        let is_time = |text: &str| match text.as_bytes() {
            [h @ b'0'..=b'2', o @ b'0'..=b'9', b':', b'0'..=b'5', b'0'..=b'9'] => *h < b'2' || *o < b'4',
            _ => false,
        };
        if is_time(&start) && is_time(&end) {
            Ok(Self { enabled, start, end })
        } else {
            Err("times must look like 23:00")
        }
    }
}

impl Default for Night {
    fn default() -> Self {
        let Hours { enabled, start, end } = Hours::default();
        Self { enabled, start, end }
    }
}

/// A widget on a page.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Placement {
    pub plugin: String,
    pub widget: String,
    #[serde(default)]
    pub settings: Settings,
}

pub type Page = Vec<Placement>;

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Config {
    /// None means "not arranged yet": every widget gets its own page.
    pub pages: Option<Vec<Page>>,
    /// Swiping past the last page leads to the first one, and the other way round.
    #[serde(rename = "loop")]
    pub looped: bool,
    pub disabled: Vec<String>,
    pub plugin_settings: IndexMap<String, Settings>,
    /// None means "never changed here": the system's own screen setup is left alone.
    pub screen: Option<Screen>,
    pub night: Night,
}

impl Default for Config {
    fn default() -> Self {
        Self {
            pages: None,
            looped: true,
            disabled: Vec::new(),
            plugin_settings: IndexMap::new(),
            screen: None,
            night: Night::default(),
        }
    }
}

impl Config {
    /// Tells whether two browsers are talking about the same settings.
    pub fn revision(&self) -> String {
        sha256(serde_json::to_vec(self).expect("settings are JSON"))[..16].into()
    }

    pub fn is_disabled(&self, plugin: &str) -> bool {
        self.disabled.iter().any(|id| id == plugin)
    }
}

/// Reads JSON the way it was always read here: of a repeated key, the last one counts.
pub fn read_json<T: serde::de::DeserializeOwned>(data: &[u8]) -> serde_json::Result<T> {
    serde_json::from_value(serde_json::from_slice(data)?)
}

pub fn read_file<T: serde::de::DeserializeOwned>(path: &Path) -> io::Result<T> {
    Ok(read_json(&fs::read(path)?)?)
}

/// The settings in use, and the ones before them.
pub struct ConfigStore {
    path: PathBuf,
    backup: PathBuf,
    pub error: Option<String>,
    pub config: Config,
}

impl ConfigStore {
    pub fn new(path: &Path) -> Self {
        let (config, error) = match path.exists().then(|| read_file(path)) {
            Some(Ok(config)) => (config, None),
            Some(Err(error)) => {
                log!("config {} ignored: {error}", path.display());
                (Config::default(), Some(error.to_string()))
            }
            None => (Config::default(), None),
        };
        Self { path: path.into(), backup: beside(path, ".bak"), error, config }
    }

    pub fn can_undo(&self) -> bool {
        self.backup.exists()
    }

    pub fn save(&mut self, config: Config) -> io::Result<()> {
        if self.error.is_some() && self.path.exists() {
            fs::rename(&self.path, beside(&self.path, ".broken"))?;
        }
        write_private(&self.backup, &serde_json::to_string_pretty(&self.config)?)?;
        write_private(&self.path, &serde_json::to_string_pretty(&config)?)?;
        self.config = config;
        self.error = None;
        Ok(())
    }

    /// The config before the last save. Saving it swaps the two, so undo can be undone.
    pub fn previous(&self) -> io::Result<Config> {
        read_file(&self.backup)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn nights() {
        let night = |start: &str| serde_json::from_value::<Night>(serde_json::json!({"start": start}));
        for good in ["00:00", "19:59", "23:00"] {
            assert_eq!(night(good).unwrap().end, "07:00");
        }
        for bad in ["24:00", "7:00", "07:60", "07:00 ", "", "0７:00"] {
            assert!(night(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn settings_keep_their_order_and_numbers() {
        let text = r#"{"pages":[[{"plugin":"a","widget":"b","settings":{"z":1.0,"a":1,"m":[0.1]}}]],"loop":false,"disabled":[],"plugin_settings":{"z":{},"b":{}},"screen":{"mode":"480x320","rotation":90,"scale":1.0},"night":{"enabled":true,"start":"23:00","end":"07:00"}}"#;
        let config: Config = read_json(text.as_bytes()).unwrap();
        assert_eq!(serde_json::to_string(&config).unwrap(), text);
    }
}
