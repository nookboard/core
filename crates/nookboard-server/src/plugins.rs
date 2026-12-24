//! Plugin manifests and discovery.

use std::collections::{BTreeMap, BTreeSet};
use std::fmt;
use std::fs;
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::sync::Arc;

use indexmap::IndexMap;
use serde::{Deserialize, Deserializer, Serialize};
use serde_json::{Map, Value, json};

use crate::config::Settings;
use crate::log;
use crate::util::{VERSION, is_version, numbers};

/// The themes of the official plugins, as in `nookboard/sdk/nookboard_themes`.
pub const THEMES: [(&str, &str); 7] = [
    ("plain", "여백"),
    ("poster", "포스터"),
    ("petal", "꽃잎"),
    ("wave", "물결"),
    ("pixel", "픽셀"),
    ("airport", "공항"),
    ("window", "창밖"),
];

/// Yes or no, also in the other ways that manifests could always write it.
fn flag<'de, D: Deserializer<'de>>(from: D) -> Result<bool, D::Error> {
    nookboard_view::switch(&Value::deserialize(from)?).ok_or_else(|| serde::de::Error::custom("must be true or false"))
}

/// Also used in URLs and folder names.
fn is_id(text: &str) -> bool {
    text.starts_with(|c: char| c.is_ascii_lowercase())
        && text.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
}

/// Whether this is a file name with one of these endings, and nothing that leads elsewhere.
fn is_file(name: &str, endings: &[&str]) -> bool {
    name.rsplit_once('.').is_some_and(|(stem, ending)| {
        endings.contains(&ending)
            && !stem.is_empty()
            && stem.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
    })
}

fn properties(schema: &Map<String, Value>) -> impl Iterator<Item = (&String, &Map<String, Value>)> {
    let found = schema.get("properties").and_then(Value::as_object);
    found.into_iter().flatten().filter_map(|(key, spec)| Some((key, spec.as_object()?)))
}

/// What the core offers for settings with this format: the names by id, and the usual choice.
fn offered(format: &str) -> Option<(&'static [(&'static str, &'static str)], &'static str)> {
    match format {
        "font" => Some((&nookboard_view::FONTS, "body")),
        "theme" => Some((&THEMES, "plain")),
        _ => None,
    }
}

/// Turns every {"format": "font"} or {"format": "theme"} setting into a choice between what the core has.
fn offer(schema: &mut Map<String, Value>) -> Result<(), String> {
    let Some(settings) = schema.get_mut("properties").and_then(Value::as_object_mut) else { return Ok(()) };
    for (key, spec) in settings {
        let Some(spec) = spec.as_object_mut() else { continue };
        let Some((format, (names, usual))) =
            spec.get("format").and_then(Value::as_str).and_then(|format| Some((format.to_owned(), offered(format)?)))
        else {
            continue;
        };
        let choices: Vec<Value> = names.iter().map(|(id, name)| json!({"const": id, "title": name})).collect();
        spec.entry("default").or_insert(usual.into());
        spec.insert("type".into(), "string".into());
        spec.insert("oneOf".into(), choices.into());
        if !names.iter().any(|(id, _)| spec["default"] == *id) {
            return Err(format!("unknown {format} {} in setting '{key}'", spec["default"]));
        }
    }
    Ok(())
}

/// A {"format": "search"} setting names the file with its choices, which would be too long for the manifest.
///
/// A .json file lists them. A .py file in the backend's folder finds them, for choices that differ in every home.
/// With "query" it gets what was typed, for choices that are too many to list.
fn check_choices(schema: &Map<String, Value>) -> Result<(), String> {
    for (key, spec) in properties(schema).filter(|(_, spec)| is_search(spec)) {
        let file = spec.get("choices").and_then(Value::as_str).unwrap_or_default();
        if spec.get("type") != Some(&"string".into()) || !is_file(file, &["json", "py"]) {
            return Err(format!("setting '{key}' needs the type string, and a .json or .py file as choices"));
        }
        let query = spec.get("query").map_or(Some(false), |query| match query {
            Value::Bool(on) => Some(*on),
            other => [false, true].into_iter().find(|on| other.as_f64() == Some(f64::from(u8::from(*on)))),
        });
        if query.is_none() || (query == Some(true) && !file.ends_with(".py")) {
            return Err(format!("setting '{key}' can have a query only with a .py file as choices"));
        }
    }
    Ok(())
}

fn is_search(spec: &Map<String, Value>) -> bool {
    spec.get("format").and_then(Value::as_str) == Some("search")
}

/// What settings can be, described by a JSON Schema.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct Schema(Map<String, Value>);

impl Schema {
    fn prepare(&mut self) -> Result<(), String> {
        let schema = Value::Object(std::mem::take(&mut self.0));
        jsonschema::draft202012::meta::validate(&schema)
            .map_err(|error| format!("invalid settings schema: {error}"))?;
        validator(&schema).map_err(|error| format!("invalid settings schema: {error}"))?;
        let Value::Object(mut schema) = schema else { unreachable!() };
        check_choices(&schema)?;
        offer(&mut schema)?;
        self.0 = schema;
        Ok(())
    }

    /// These values, and the defaults of those that are missing.
    pub fn complete(&self, values: &Settings) -> Settings {
        let defaults = properties(&self.0).filter_map(|(key, spec)| Some((key.clone(), spec.get("default")?.clone())));
        let mut complete: Settings = defaults.collect();
        complete.extend(values.clone());
        complete
    }

    /// What is wrong with these values.
    pub fn errors(&self, values: &Settings) -> Vec<String> {
        let schema = Value::Object(self.0.clone());
        let validator = validator(&schema).expect("checked when the manifest was read");
        let values = Value::Object(self.complete(values));
        let describe = |error: jsonschema::ValidationError| {
            let place = error.instance_path().as_str().trim_start_matches('/').replace('/', ".");
            format!("{place} {error}")
        };
        validator.iter_errors(&values).map(describe).collect()
    }
}

fn validator(schema: &Value) -> Result<jsonschema::Validator, String> {
    jsonschema::draft202012::options().should_validate_formats(false).build(schema).map_err(|error| error.to_string())
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SecretInfo {
    pub title: String,
    #[serde(default)]
    description: String,
    #[serde(default, deserialize_with = "flag")]
    pub required: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct WidgetInfo {
    pub id: String,
    pub name: String,
    #[serde(default)]
    pub settings: Schema,
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Permissions {
    #[serde(deserialize_with = "flag")]
    pub network: bool,
    /// May read /sys.
    #[serde(deserialize_with = "flag")]
    pub system: bool,
}

impl Permissions {
    /// The names of what is allowed here but not there, sorted.
    pub fn beyond(self, other: Self) -> Vec<&'static str> {
        let all = [("network", self.network, other.network), ("system", self.system, other.system)];
        all.iter().filter(|(_, here, there)| *here && !there).map(|(name, ..)| *name).collect()
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
enum Runtime {
    Python,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BackendInfo {
    runtime: Runtime,
    pub entry: String,
}

/// How the store presents a plugin.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
struct StoreInfo {
    headline: String,
    color: Option<String>,
    /// The one that is shown first.
    theme: String,
    /// Where the data comes from.
    credit: String,
}

impl Default for StoreInfo {
    fn default() -> Self {
        Self { headline: String::new(), color: None, theme: "plain".into(), credit: String::new() }
    }
}

/// Where the store lists it. A category that the admin page does not know counts as this one too.
fn other() -> String {
    "other".into()
}

/// The part of a manifest that every version of the core can read. Never change what these fields mean.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct About {
    pub id: String,
    pub name: String,
    pub version: String,
    #[serde(default)]
    description: String,
    #[serde(default = "other")]
    category: String,
    /// The oldest core it works with.
    core: Option<String>,
}

/// See docs/plugin-api.md.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Manifest {
    // The same as in About. Serde cannot refuse unknown fields if a part is flattened.
    pub id: String,
    pub name: String,
    pub version: String,
    #[serde(default)]
    description: String,
    #[serde(default = "other")]
    category: String,
    core: Option<String>,

    #[serde(default)]
    pub settings: Schema,
    api: u32,
    pub backend: BackendInfo,
    #[serde(default)]
    pub permissions: Permissions,
    #[serde(default)]
    store: StoreInfo,
    pub widgets: Vec<WidgetInfo>,
    #[serde(default)]
    pub secrets: IndexMap<String, SecretInfo>,
}

impl Manifest {
    /// Checks what the types do not say, and fills in what the core offers.
    fn prepare(mut self) -> Result<Self, String> {
        let wrong = |what: &str| Err(format!("{what} is not valid"));
        if !is_id(&self.id) {
            return wrong("id");
        }
        if self.core.as_ref().is_some_and(|core| !is_version(core)) {
            return wrong("core");
        }
        if self.api != 1 {
            return Err("api must be 1".into());
        }
        if !is_file(&self.backend.entry, &["py"]) {
            return wrong("backend.entry");
        }
        let is_color = |color: &String| {
            color.strip_prefix('#').is_some_and(|digits| {
                digits.len() == 6 && digits.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
            })
        };
        if self.store.headline.chars().count() > 60 {
            return Err("store.headline can have up to 60 characters".into());
        }
        if self.store.color.as_ref().is_some_and(|color| !is_color(color)) {
            return wrong("store.color");
        }
        if !THEMES.iter().any(|(id, _)| *id == self.store.theme) {
            return Err(format!("unknown theme '{}'", self.store.theme));
        }
        let is_name = |name: &String| {
            name.starts_with(|c: char| c.is_ascii_alphabetic())
                && name.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
        };
        if let Some(name) = self.secrets.keys().find(|name| !is_name(name)) {
            return Err(format!("the name of the secret '{name}' is not valid"));
        }
        if self.widgets.is_empty() {
            return Err("widgets must have at least one entry".into());
        }
        if self.widgets.iter().any(|widget| !is_id(&widget.id)) {
            return wrong("the id of a widget");
        }
        if self.widgets.iter().map(|widget| &widget.id).collect::<BTreeSet<_>>().len() != self.widgets.len() {
            return Err("widget ids must be unique".into());
        }
        for schema in std::iter::once(&mut self.settings).chain(self.widgets.iter_mut().map(|w| &mut w.settings)) {
            schema.prepare()?;
        }
        Ok(self)
    }

    /// The program that is run.
    pub fn entry(&self) -> String {
        format!("backend/{}", self.backend.entry)
    }

    /// The files that settings with a search take their choices from.
    pub fn choices(&self) -> BTreeSet<&str> {
        let schemas = std::iter::once(&self.settings).chain(self.widgets.iter().map(|w| &w.settings));
        let searches = schemas.flat_map(|schema| properties(&schema.0)).filter(|(_, spec)| is_search(spec));
        searches.filter_map(|(_, spec)| spec.get("choices")?.as_str()).collect()
    }
}

/// A plugin that needs a newer core.
#[derive(Debug, Clone, Serialize)]
pub struct Unsupported {
    #[serde(flatten)]
    pub about: About,
    /// Why it cannot be installed.
    pub blocked: String,
}

/// Why a plugin cannot be used.
#[derive(Debug)]
pub enum LoadError {
    CoreTooOld(Box<Unsupported>),
    Broken(String),
}

impl fmt::Display for LoadError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Self::CoreTooOld(plugin) => &plugin.blocked,
            Self::Broken(reason) => reason,
        })
    }
}

/// Finds a part that lists its values without naming them, which Serde would take as well.
fn list_instead_of_object(manifest: &Value) -> Option<&'static str> {
    let parts = ["backend", "permissions", "store"];
    let widgets = manifest.get("widgets").and_then(Value::as_array).into_iter().flatten();
    let secrets = manifest.get("secrets").and_then(Value::as_object).into_iter().flat_map(Map::values);
    parts
        .into_iter()
        .find(|name| manifest.get(name).is_some_and(Value::is_array))
        .or_else(|| manifest.is_array().then_some("the manifest"))
        .or_else(|| widgets.into_iter().any(Value::is_array).then_some("every widget"))
        .or_else(|| secrets.into_iter().any(Value::is_array).then_some("every secret"))
}

/// Checks the core version first: a plugin for a newer core may use fields that this one does not know.
pub fn read_manifest(data: &[u8]) -> Result<Manifest, LoadError> {
    let broken = |error: serde_json::Error| LoadError::Broken(format!("manifest.json: {error}"));
    let manifest: Value = serde_json::from_slice(data).map_err(broken)?;
    // If this does not work, the full check below says why.
    if let Ok(about) = About::deserialize(&manifest)
        && let Some(core) = about.core.as_ref().filter(|core| is_version(core))
        && is_id(&about.id)
        && numbers(core) > numbers(VERSION)
    {
        let blocked = format!("Nookboard {core} 이상이 필요합니다. 지금 버전은 {VERSION}입니다");
        return Err(LoadError::CoreTooOld(Box::new(Unsupported { about, blocked })));
    }
    if let Some(place) = list_instead_of_object(&manifest) {
        return Err(LoadError::Broken(format!("manifest.json: {place} must be an object")));
    }
    Manifest::deserialize(manifest).map_err(broken)?.prepare().map_err(LoadError::Broken)
}

pub fn load(folder: &Path) -> Result<Manifest, LoadError> {
    let data =
        fs::read(folder.join("manifest.json")).map_err(|error| LoadError::Broken(format!("manifest.json: {error}")))?;
    let manifest = read_manifest(&data)?;
    let place = |name: &str| if name.ends_with(".py") { format!("backend/{name}") } else { name.into() };
    let mut files = std::iter::once(manifest.entry()).chain(manifest.choices().into_iter().map(place));
    let missing = files.find(|name| !folder.join(name).is_file());
    drop(files);
    match missing {
        Some(missing) => Err(LoadError::Broken(format!("missing {missing}"))),
        None => Ok(manifest),
    }
}

pub struct Plugin {
    pub manifest: Manifest,
    pub path: PathBuf,
    /// Differs after every install, even of the same version.
    pub loaded: (i64, i64),
}

/// The plugins that can be used, and what is wrong with the others.
#[derive(Default)]
pub struct Registry {
    pub plugins: IndexMap<String, Arc<Plugin>>,
    pub errors: BTreeMap<String, String>,
}

impl Registry {
    pub fn widget(&self, plugin: &str, widget: &str) -> Option<&WidgetInfo> {
        self.plugins.get(plugin)?.manifest.widgets.iter().find(|info| info.id == widget)
    }

    /// Loads every <root>/*/manifest.json. A broken plugin never blocks the others.
    pub fn discover(roots: &[PathBuf]) -> Self {
        let mut registry = Self::default();
        for root in roots {
            let entries = fs::read_dir(root).into_iter().flatten().flatten();
            let mut names: Vec<String> = entries.filter_map(|entry| entry.file_name().into_string().ok()).collect();
            names.sort();
            for name in names.iter().filter(|name| !name.starts_with('.')) {
                let path = root.join(name);
                if path.join("manifest.json").exists()
                    && let Err(error) = registry.add(name, path)
                {
                    log!("plugin {name} skipped: {error}");
                    registry.errors.insert(name.clone(), error.to_string());
                }
            }
        }
        registry
    }

    fn add(&mut self, name: &str, path: PathBuf) -> Result<(), LoadError> {
        let info = fs::metadata(&path).map_err(|error| LoadError::Broken(error.to_string()))?;
        let manifest = load(&path)?;
        if manifest.id != name {
            return Err(LoadError::Broken(format!("id '{}' must match folder name '{name}'", manifest.id)));
        }
        if self.plugins.contains_key(name) {
            return Err(LoadError::Broken(format!("id '{name}' is already used by another plugin")));
        }
        let loaded = (info.ctime(), info.ctime_nsec());
        self.plugins.insert(name.into(), Arc::new(Plugin { manifest, path, loaded }));
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The display and the plugins read these lists from Python files.
    #[test]
    fn the_same_fonts_and_themes_as_in_python() {
        let core = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../nookboard");
        for (file, start, names) in [
            ("fonts.py", "\nFONTS = {", nookboard_view::FONTS.as_slice()),
            ("sdk/nookboard_themes/__init__.py", "\nTHEMES = {", THEMES.as_slice()),
        ] {
            let text = fs::read_to_string(core.join(file)).unwrap();
            let list = text.split_once(start).unwrap().1.split_once('}').unwrap().0;
            let words: Vec<&str> = list.split('"').skip(1).step_by(2).collect();
            let expected: Vec<&str> = names.iter().flat_map(|(id, name)| [*id, *name]).collect();
            assert_eq!(words, expected, "{file}");
        }
    }
}
