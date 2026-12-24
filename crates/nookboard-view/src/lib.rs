//! What a plugin may put on the screen: a tree of boxes, texts, icons and bars, drawn by the core.
//!
//! Plugins are not trusted, so a view is checked completely before anything draws it. See docs/view-format.md.
//! This crate reads no files and opens no connections, so that a display can use it as well as the server.

mod fields;
pub mod notation;

use std::collections::BTreeMap;

use fields::{Checked, Fields, flag, list, number, one_of, positive, text, whole};
pub use fields::{Problem, switch};
use serde::Serialize;
use serde_json::Value;

pub const MAX_NODES: usize = 600;
pub const MAX_DEPTH: usize = 16;

/// The fonts plugins can use: the id, and the name that people see.
///
/// Plugins use the ids, never the family names, so a font can be replaced.
pub const FONTS: [(&str, &str); 8] = [
    ("body", "Pretendard (기본)"),
    ("sans", "Noto Sans KR"),
    ("square", "나눔스퀘어"),
    ("tech", "IBM Plex Sans KR"),
    ("soft", "고운돋움"),
    ("display", "검은고딕"),
    ("serif", "나눔명조"),
    ("mono", "D2Coding"),
];

const ALIGN: &[&str] = &["start", "center", "end", "stretch", "baseline"];
const JUSTIFY: &[&str] = &["start", "center", "end", "between", "evenly"];
const TEXT_ALIGN: &[&str] = &["left", "center", "right"];
const TYPES: &[&str] = &["text", "dots", "icon", "bar", "row", "column", "stack"];

/// One element, with all defaults filled in.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Node {
    #[serde(flatten)]
    pub place: Place,
    #[serde(flatten)]
    pub kind: Kind,
}

/// Where an element goes inside its parent.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Place {
    /// A bar has a height of its own.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub w: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub h: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub grow: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub cross: Option<&'static str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub at: Option<[Option<f64>; 2]>,
}

/// A fixed text, or the time, which the core keeps up to date by itself.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(untagged)]
pub enum Content {
    Fixed {
        value: String,
    },
    Time {
        time: String,
        #[serde(skip_serializing_if = "Option::is_none")]
        zone: Option<String>,
    },
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(tag = "type", rename_all = "lowercase")]
pub enum Kind {
    Text {
        #[serde(flatten)]
        content: Content,
        size: f64,
        color: String,
        font: String,
        weight: i64,
        line: f64,
        spacing: f64,
        align: &'static str,
        wrap: bool,
    },
    Dots {
        #[serde(flatten)]
        content: Content,
        glyphs: BTreeMap<char, String>,
        color: String,
        accent: String,
        accent_at: Vec<i64>,
        off: String,
    },
    Icon {
        size: f64,
        paths: Vec<IconPath>,
        color: String,
        accent: String,
        stroke: f64,
    },
    Bar {
        value: f64,
        color: String,
        track: String,
        radius: f64,
        #[serde(skip_serializing_if = "Option::is_none")]
        segment: Option<f64>,
    },
    Row(Group),
    Column(Group),
    Stack(Group),
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct IconPath {
    pub d: String,
    pub accent: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub width: Option<f64>,
}

/// An element that holds others.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Group {
    pub children: Vec<Node>,
    pub gap: f64,
    pub pad: Pad,
    pub align: &'static str,
    pub justify: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub bg: Option<Background>,
    pub radius: f64,
    pub shadow: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(untagged)]
pub enum Pad {
    All(f64),
    Sides([f64; 2]),
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(untagged)]
pub enum Background {
    Color(String),
    Gradient { stops: Vec<(f64, String)>, angle: f64 },
}

/// Checks a view and fills in all defaults.
///
/// `is_zone` tells whether the renderer knows a time zone.
pub fn check_view(view: &Value, is_zone: &dyn Fn(&str) -> bool) -> Checked<Node> {
    check_extent(view)?;
    Reader { is_zone }.node(view, "")
}

/// Makes sure that the tree is small enough before anything recursive runs.
fn check_extent(view: &Value) -> Checked<()> {
    let (mut count, mut level) = (0, vec![view]);
    for _ in 0..MAX_DEPTH {
        count += level.len();
        if count > MAX_NODES {
            return Err(Problem::new("", format!("a view can have up to {MAX_NODES} elements")));
        }
        level = level.iter().filter_map(|node| node.get("children")?.as_array()).flatten().collect();
        if level.is_empty() {
            return Ok(());
        }
    }
    Err(Problem::new("", format!("a view can be up to {MAX_DEPTH} levels deep")))
}

struct Reader<'z> {
    is_zone: &'z dyn Fn(&str) -> bool,
}

impl Reader<'_> {
    fn node(&self, value: &Value, place: &str) -> Checked<Node> {
        let mut fields = Fields::of(value, place)?;
        let kind = fields.need("type", one_of(TYPES)).map_err(|problem| Problem::new(place, problem.reason))?;
        let w = fields.maybe("w", number(0.0, 200.0))?;
        let h = if kind == "bar" {
            Some(fields.need("h", positive(100.0))?)
        } else {
            fields.maybe("h", number(0.0, 200.0))?
        };
        let at = |value: &Value, place: &str| {
            let share = |value: &Value, place: &str| match value {
                Value::Null => Ok(None),
                _ => number(0.0, 1.0)(value, place).map(Some),
            };
            list(2, 2, share)(value, place).map(|both| [both[0], both[1]])
        };
        let position = Place {
            w,
            h,
            grow: fields.maybe("grow", positive(100.0))?,
            cross: fields.maybe("cross", one_of(ALIGN))?,
            at: fields.maybe("at", at)?,
        };
        let kind = match kind {
            "text" => self.text(&mut fields)?,
            "dots" => self.dots(&mut fields)?,
            "icon" => icon(&mut fields)?,
            "bar" => bar(&mut fields)?,
            "row" => Kind::Row(self.group(&mut fields)?),
            "column" => Kind::Column(self.group(&mut fields)?),
            _ => Kind::Stack(self.group(&mut fields)?),
        };
        fields.end()?;
        Ok(Node { place: position, kind })
    }

    fn content(&self, fields: &mut Fields) -> Checked<Content> {
        let time = |value: &Value, place: &str| {
            let form = text(60)(value, place)?;
            notation::check_time(&form).map_err(|reason| Problem::new(place, reason))?;
            Ok(form)
        };
        let zone = |value: &Value, place: &str| {
            let zone = text(60)(value, place)?;
            if (self.is_zone)(&zone) {
                Ok(zone)
            } else {
                Err(Problem::new(place, format!("unknown time zone '{zone}'")))
            }
        };
        let (value, time, zone) =
            (fields.maybe("value", text(500))?, fields.maybe("time", time)?, fields.maybe("zone", zone)?);
        match (value, time, zone) {
            (Some(value), None, None) => Ok(Content::Fixed { value }),
            (None, Some(time), zone) => Ok(Content::Time { time, zone }),
            (Some(_), None, Some(_)) => Err(Problem::new(fields.place, "zone needs time")),
            _ => Err(Problem::new(fields.place, "needs either value or time")),
        }
    }

    fn text(&self, fields: &mut Fields) -> Checked<Kind> {
        Ok(Kind::Text {
            content: self.content(fields)?,
            size: fields.need("size", positive(100.0))?,
            color: fields.or("color", "fg".into(), color)?,
            font: fields.or("font", "body".into(), font)?,
            weight: fields.or("weight", 400, whole(100, 900))?,
            line: fields.or("line", 1.2, number(0.5, 3.0))?,
            spacing: fields.or("spacing", 0.0, number(-0.2, 1.0))?,
            align: fields.or("align", "left", one_of(TEXT_ALIGN))?,
            wrap: fields.or("wrap", false, flag)?,
        })
    }

    fn dots(&self, fields: &mut Fields) -> Checked<Kind> {
        let content = self.content(fields)?;
        let glyphs = fields.need("glyphs", glyphs)?;
        let (shown, needed) = match &content {
            Content::Fixed { value } => (value, value.chars().collect()),
            Content::Time { time, .. } => (time, notation::time_characters(time)),
        };
        if !(1..=32).contains(&shown.chars().count()) {
            return Err(Problem::new(fields.place, "dots show 1 to 32 characters"));
        }
        let missing: std::collections::BTreeSet<char> =
            needed.into_iter().filter(|c| !glyphs.contains_key(c)).collect();
        if !missing.is_empty() {
            return Err(Problem::new(fields.place, format!("no glyph for '{}'", String::from_iter(missing))));
        }
        Ok(Kind::Dots {
            content,
            glyphs,
            color: fields.or("color", "fg".into(), color)?,
            accent: fields.or("accent", "fg".into(), color)?,
            accent_at: fields.or("accent_at", Vec::new(), list(0, 32, whole(0, 31)))?,
            off: fields.or("off", "#262626".into(), color)?,
        })
    }

    fn group(&self, fields: &mut Fields) -> Checked<Group> {
        Ok(Group {
            children: fields.or("children", Vec::new(), list(0, MAX_NODES, |value, place| self.node(value, place)))?,
            gap: fields.or("gap", 0.0, number(0.0, 200.0))?,
            pad: fields.or("pad", Pad::All(0.0), pad)?,
            align: fields.or("align", "stretch", one_of(ALIGN))?,
            justify: fields.or("justify", "start", one_of(JUSTIFY))?,
            bg: fields.maybe("bg", background)?,
            radius: fields.or("radius", 0.0, number(0.0, 200.0))?,
            shadow: fields.or("shadow", false, flag)?,
        })
    }
}

fn icon(fields: &mut Fields) -> Checked<Kind> {
    let path = |value: &Value, place: &str| {
        let mut fields = Fields::of(value, place)?;
        let d = |value: &Value, place: &str| {
            let d = text(500)(value, place)?;
            notation::check_path(&d).map_err(|reason| Problem::new(place, reason))?;
            Ok(d)
        };
        let path = IconPath {
            d: fields.need("d", d)?,
            accent: fields.or("accent", false, flag)?,
            width: fields.maybe("width", positive(24.0))?,
        };
        fields.end()?;
        Ok(path)
    };
    Ok(Kind::Icon {
        size: fields.need("size", positive(100.0))?,
        paths: fields.need("paths", list(1, 32, path))?,
        color: fields.or("color", "fg".into(), color)?,
        accent: fields.or("accent", "fg".into(), color)?,
        stroke: fields.or("stroke", 1.6, positive(24.0))?,
    })
}

fn bar(fields: &mut Fields) -> Checked<Kind> {
    Ok(Kind::Bar {
        value: fields.need("value", number(0.0, 1.0))?,
        color: fields.or("color", "fg".into(), color)?,
        track: fields.or("track", "#7f7f7f4d".into(), color)?,
        radius: fields.or("radius", 0.0, number(0.0, 200.0))?,
        // Smaller ones only cost time.
        segment: fields.maybe("segment", number(0.5, 100.0))?,
    })
}

fn color(value: &Value, place: &str) -> Checked<String> {
    match value.as_str() {
        Some(text) if notation::is_color(text) => Ok(text.into()),
        _ => Err(Problem::new(place, "must be a color such as #fff, #ffffff, #ffffff80, fg, bg or muted")),
    }
}

fn font(value: &Value, place: &str) -> Checked<String> {
    match value.as_str() {
        Some(id) if FONTS.iter().any(|(known, _)| *known == id) => Ok(id.into()),
        _ => Err(Problem::new(place, format!("unknown font {value}"))),
    }
}

/// The dots of each character: seven equally long rows of 0 and 1.
fn glyphs(value: &Value, place: &str) -> Checked<BTreeMap<char, String>> {
    let object = value.as_object().ok_or_else(|| Problem::new(place, "must be an object"))?;
    if object.len() > 64 {
        return Err(Problem::new(place, "can have up to 64 characters"));
    }
    let glyph = |(name, value): (&String, &Value)| {
        let place = fields::inside(place, name);
        let mut characters = name.chars();
        let (Some(character), None) = (characters.next(), characters.next()) else {
            return Err(Problem::new(&place, "must be named by one character"));
        };
        let dots = value.as_str().ok_or_else(|| Problem::new(&place, "must be text"))?;
        let rows: Vec<&str> = dots.split(' ').collect();
        if rows.len() != 7
            || !rows.iter().all(|row| (1..=8).contains(&row.len()) && row.bytes().all(|b| b"01".contains(&b)))
        {
            return Err(Problem::new(&place, "must be 7 rows of up to eight 0 and 1"));
        }
        if rows.iter().any(|row| row.len() != rows[0].len()) {
            return Err(Problem::new(&place, "needs equally long rows"));
        }
        Ok((character, dots.to_owned()))
    };
    object.iter().map(glyph).collect()
}

fn pad(value: &Value, place: &str) -> Checked<Pad> {
    let length = number(0.0, 200.0);
    if value.is_array() {
        return list(2, 2, length)(value, place).map(|both| Pad::Sides([both[0], both[1]]));
    }
    length(value, place).map(Pad::All)
}

fn background(value: &Value, place: &str) -> Checked<Background> {
    if !value.is_object() {
        return color(value, place).map(Background::Color);
    }
    let stop = |value: &Value, place: &str| {
        let [at, shade] = value.as_array().map(Vec::as_slice).unwrap_or_default() else {
            return Err(Problem::new(place, "must be a position and a color"));
        };
        Ok((number(0.0, 1.0)(at, place)?, color(shade, place)?))
    };
    let mut fields = Fields::of(value, place)?;
    let gradient = Background::Gradient {
        stops: fields.need("stops", list(2, 8, stop))?,
        angle: fields.or("angle", 180.0, number(0.0, 360.0))?,
    };
    fields.end()?;
    Ok(gradient)
}
