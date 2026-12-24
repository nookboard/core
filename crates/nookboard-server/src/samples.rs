//! Example pages that a plugin brings along, so that its themes and a plugin in the store can be shown without
//! running it.

use jiff::civil::DateTime;
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};

use crate::config::read_json;
use crate::zones;

pub const FILE: &str = "samples.json";
const MAX_SIZE: usize = 1 << 20;

/// See docs/plugin-api.md.
#[derive(Deserialize)]
struct Samples {
    /// When the pages were made. Clocks in them show this time.
    now: String,
    /// By widget and theme.
    views: Map<String, Value>,
}

/// What the painter needs to draw one page.
#[derive(Serialize)]
pub struct Sample {
    pub items: [SampleItem; 1],
    pub now: String,
}

#[derive(Serialize)]
pub struct SampleItem {
    view: nookboard_view::Node,
}

/// Finds a page. A broken file only means that there is no picture.
pub fn find(data: &[u8], widget: &str, theme: &str) -> Option<Sample> {
    if data.len() > MAX_SIZE {
        return None;
    }
    let samples: Samples = read_json(data).ok()?;
    // The time where the plugin's author is, whatever zone is written behind it.
    let now: DateTime = samples.now.trim_end_matches(['Z', 'z']).parse().ok()?;
    let view = nookboard_view::check_view(samples.views.get(widget)?.get(theme)?, &zones::is_known).ok()?;
    Some(Sample { items: [SampleItem { view }], now: now.to_string() })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn times() {
        let sample = |now: &str| {
            let text = format!(r#"{{"now": "{now}", "views": {{"a": {{"b": {{"type": "row"}}}}}}}}"#);
            find(text.as_bytes(), "a", "b").map(|sample| sample.now)
        };
        for now in [
            "2026-12-24T09:41:00",
            "2026-12-24T09:41",
            "2026-12-24T09:41:00Z",
            "2026-12-24T09:41:00+09:00",
            "2026-12-24 09:41",
        ] {
            assert_eq!(sample(now).as_deref(), Some("2026-12-24T09:41:00"), "{now}");
        }
        assert!(sample("yesterday").is_none() && sample("2026-13-24T09:41:00").is_none());
    }
}
