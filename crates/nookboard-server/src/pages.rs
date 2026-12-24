//! From the settings to what the display shows, and to the plugins that have to run for it.

use std::borrow::Cow;
use std::collections::HashMap;
use std::path::Path;
use std::sync::Arc;

use indexmap::IndexMap;
use serde::Serialize;
use serde_json::{Value, json};

use crate::backends::{Backend, Status, View, Want, Wanted};
use crate::config::{Config, Page, Placement, Settings};
use crate::platform::sandbox::Launch;
use crate::plugins::{Plugin, Registry};
use crate::vault::{Secrets, Vault};

/// What the display draws in one place: a view, or a message instead of one.
#[derive(Serialize)]
#[serde(untagged)]
pub enum Item {
    View {
        view: View,
        stale: bool,
    },
    Message {
        message: String,
        #[serde(skip_serializing_if = "std::ops::Not::not")]
        loading: bool,
    },
}

impl Item {
    fn message(message: String) -> Self {
        Self::Message { message, loading: false }
    }

    /// What a page without widgets says, as in `nookboard/native/board.py`.
    pub fn empty() -> Self {
        Self::message("표시할 위젯이 없습니다. 오른쪽 위 모서리를 두 번 터치해 설정하세요".into())
    }

    pub fn is_loading(&self) -> bool {
        matches!(self, Self::Message { loading: true, .. })
    }
}

/// The arranged pages, or one for every widget if nobody arranged them yet.
pub fn effective<'a>(config: &'a Config, registry: &Registry) -> Cow<'a, [Page]> {
    if let Some(pages) = &config.pages {
        return pages.into();
    }
    let plugins = registry.plugins.values().map(|plugin| &plugin.manifest);
    let page = |plugin: &str, widget: &str| {
        vec![Placement { plugin: plugin.into(), widget: widget.into(), settings: Settings::new() }]
    };
    plugins.flat_map(|p| p.widgets.iter().map(|w| page(&p.id, &w.id))).collect()
}

/// Which pages reach the display. Empty ones and those of switched-off plugins do not.
pub fn displayed(config: &Config, registry: &Registry) -> Vec<usize> {
    let is_shown = |page: &Page| page.iter().any(|item| !config.is_disabled(&item.plugin));
    let pages = effective(config, registry);
    pages.iter().enumerate().filter(|(_, page)| is_shown(page)).map(|(index, _)| index).collect()
}

/// The widgets on the display, page by page. Everything that counts them has to do it in this order.
fn shown_widgets<'a>(config: &'a Config, pages: &'a [Page]) -> impl Iterator<Item = Vec<&'a Placement>> {
    let is_on = |item: &&Placement| !config.is_disabled(&item.plugin);
    pages.iter().map(move |page| page.iter().filter(is_on).collect::<Vec<_>>()).filter(|page| !page.is_empty())
}

/// What the display draws: for every widget its view, or a message instead of one.
pub fn shown(config: &Config, registry: &Registry, find: impl Fn(&str) -> Arc<Backend>) -> Vec<Vec<Item>> {
    let mut seen: HashMap<&str, usize> = HashMap::new();
    let pages = effective(config, registry);
    let mut show = |item: &Placement| {
        let (Some((id, _)), Some(widget)) =
            (registry.plugins.get_key_value(&item.plugin), registry.widget(&item.plugin, &item.widget))
        else {
            return Item::message(format!("{}/{}: 설치되어 있지 않습니다", item.plugin, item.widget));
        };
        let (backend, count) = (find(id), seen.entry(id).or_default());
        let index = *count;
        *count += 1;
        let (status, error) = backend.status();
        match (backend.view(index), error) {
            (Some(view), _) => Item::View { view, stale: status != Status::Running },
            (None, Some(error)) => Item::message(error),
            (None, None) => Item::Message { message: format!("{}: 불러오는 중", widget.name), loading: true },
        }
    };
    shown_widgets(config, &pages).map(|page| page.into_iter().map(&mut show).collect()).collect()
}

/// What is wrong with these settings.
pub fn errors(pages: &[Page], plugin_settings: &IndexMap<String, Settings>, registry: &Registry) -> Vec<String> {
    // A missing plugin may come back later, so its settings are kept as they are.
    let mut errors = Vec::new();
    for (index, page) in pages.iter().enumerate() {
        for item in page {
            if let Some(widget) = registry.widget(&item.plugin, &item.widget) {
                let found = widget.settings.errors(&item.settings);
                errors.extend(found.iter().map(|error| format!("{}페이지 {}: {error}", index + 1, widget.name)));
            }
        }
    }
    for (id, values) in plugin_settings {
        if let Some(plugin) = registry.plugins.get(id) {
            let found = plugin.manifest.settings.errors(values);
            errors.extend(found.iter().map(|error| format!("{}: {error}", plugin.manifest.name)));
        }
    }
    errors
}

/// The stored secrets that a plugin asks for now, and what to say about those that are missing.
pub fn secrets(plugin: &Plugin, vault: &Vault) -> (Secrets, Vec<String>) {
    let wanted = &plugin.manifest.secrets; // An older version may have used others.
    let mut stored = vault.values(&plugin.manifest.id);
    stored.retain(|name, _| wanted.contains_key(name));
    let missing = wanted.iter().filter(|(name, info)| info.required && !stored.contains_key(*name));
    let missing = missing.map(|(_, info)| format!("비밀값이 필요합니다: {}", info.title)).collect();
    (stored, missing)
}

/// How to run a program of a plugin.
pub fn launch(plugin: &Plugin, entry: &str, start: &Value, views: usize, sdk: &Path) -> Arc<Launch> {
    let folder = plugin.path.canonicalize().unwrap_or_else(|_| plugin.path.clone());
    Arc::new(Launch {
        folder: folder.join("backend"),
        entry: entry.into(),
        permissions: plugin.manifest.permissions,
        sdk: sdk.into(),
        start: start.to_string(),
        loaded: plugin.loaded,
        views,
    })
}

/// The backends of all widgets on the display: how to run each, or what is wrong with its settings.
pub fn wanted(config: &Config, registry: &Registry, vault: &Vault, sdk: &Path) -> Wanted {
    let pages = effective(config, registry);
    // Each widget with the number of those that share its page.
    let mut placed: IndexMap<&str, Vec<(&Placement, usize)>> = IndexMap::new();
    for page in shown_widgets(config, &pages) {
        for item in page.iter().filter(|item| registry.widget(&item.plugin, &item.widget).is_some()) {
            placed.entry(&item.plugin).or_default().push((item, page.len()));
        }
    }

    let want = |(id, items): (&str, Vec<(&Placement, usize)>)| {
        let plugin = &registry.plugins[id];
        // Saved settings were valid, but an update may have changed what the plugin expects.
        let values = config.plugin_settings.get(id).cloned().unwrap_or_default();
        let page: Page = items.iter().map(|(item, _)| (*item).clone()).collect();
        let mut problems = errors(&[page], &IndexMap::from([(id.to_owned(), values.clone())]), registry);
        let (stored, missing) = secrets(plugin, vault);
        problems.extend(missing);
        if !problems.is_empty() {
            return (id.to_owned(), Want::Problem(problems.join("\n")));
        }
        let widget = |(item, columns): &(&Placement, usize)| {
            let info = registry.widget(id, &item.widget).expect("filtered above");
            json!({"widget": item.widget, "columns": columns, "settings": info.settings.complete(&item.settings)})
        };
        let start = json!({
            "type": "start",
            "settings": plugin.manifest.settings.complete(&values),
            "secrets": stored,
            "widgets": items.iter().map(widget).collect::<Vec<_>>(),
        });
        (id.to_owned(), Want::Run(launch(plugin, &plugin.manifest.backend.entry, &start, items.len(), sdk)))
    };
    placed.into_iter().map(want).collect()
}
