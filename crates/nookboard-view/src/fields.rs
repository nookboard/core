//! Reads the fields of one JSON object, and says exactly where something is wrong.

use serde_json::{Map, Value};

/// What is wrong, and where. The place is empty for the view itself.
#[derive(Debug, Clone, PartialEq)]
pub struct Problem {
    pub place: String,
    pub reason: String,
}

pub type Checked<T> = Result<T, Problem>;

impl Problem {
    pub fn new(place: &str, reason: impl Into<String>) -> Self {
        Self { place: place.into(), reason: reason.into() }
    }
}

impl std::fmt::Display for Problem {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        let place = if self.place.is_empty() { "view" } else { &self.place };
        write!(f, "{place}: {}", self.reason)
    }
}

/// The name of something inside a place, such as `children.1.size`.
pub fn inside(place: &str, name: impl std::fmt::Display) -> String {
    if place.is_empty() { name.to_string() } else { format!("{place}.{name}") }
}

/// The fields of an object. Each is taken once, and what is left over at the end is unknown.
pub struct Fields<'a> {
    pub place: &'a str,
    object: &'a Map<String, Value>,
    known: Vec<&'static str>,
}

impl<'a> Fields<'a> {
    pub fn of(value: &'a Value, place: &'a str) -> Checked<Self> {
        let object = value.as_object().ok_or_else(|| Problem::new(place, "must be an object"))?;
        Ok(Self { place, object, known: Vec::new() })
    }

    /// Reads a field that may be missing or null.
    pub fn maybe<T>(
        &mut self,
        name: &'static str,
        read: impl FnOnce(&'a Value, &str) -> Checked<T>,
    ) -> Checked<Option<T>> {
        self.known.push(name);
        match self.object.get(name) {
            None | Some(Value::Null) => Ok(None),
            Some(value) => read(value, &inside(self.place, name)).map(Some),
        }
    }

    /// Reads a field that has a default. Null is not the same as missing.
    pub fn or<T>(
        &mut self,
        name: &'static str,
        usual: T,
        read: impl FnOnce(&'a Value, &str) -> Checked<T>,
    ) -> Checked<T> {
        self.known.push(name);
        self.object.get(name).map_or(Ok(usual), |value| read(value, &inside(self.place, name)))
    }

    /// Reads a field that has to be there.
    pub fn need<T>(&mut self, name: &'static str, read: impl FnOnce(&'a Value, &str) -> Checked<T>) -> Checked<T> {
        self.known.push(name);
        let place = inside(self.place, name);
        self.object.get(name).map_or_else(|| Err(Problem::new(&place, "is required")), |value| read(value, &place))
    }

    /// Refuses fields that nobody asked for.
    pub fn end(self) -> Checked<()> {
        match self.object.keys().find(|key| !self.known.contains(&key.as_str())) {
            Some(key) => Err(Problem::new(&inside(self.place, key), "is not a known field")),
            None => Ok(()),
        }
    }
}

/// A number between two others, both included.
pub fn number(low: f64, high: f64) -> impl Fn(&Value, &str) -> Checked<f64> {
    move |value, place| match value.as_f64() {
        Some(n) if (low..=high).contains(&n) => Ok(n),
        Some(_) => Err(Problem::new(place, format!("must be from {low} to {high}"))),
        None => Err(Problem::new(place, "must be a number")),
    }
}

/// A number above zero, up to a limit.
pub fn positive(high: f64) -> impl Fn(&Value, &str) -> Checked<f64> {
    move |value, place| match number(0.0, high)(value, place)? {
        n if n > 0.0 => Ok(n),
        _ => Err(Problem::new(place, "must be more than 0")),
    }
}

/// A whole number between two others, both included.
pub fn whole(low: i64, high: i64) -> impl Fn(&Value, &str) -> Checked<i64> {
    move |value, place| match value.as_i64() {
        Some(n) if (low..=high).contains(&n) => Ok(n),
        _ => Err(Problem::new(place, format!("must be a whole number from {low} to {high}"))),
    }
}

/// Text with up to so many characters.
pub fn text(most: usize) -> impl Fn(&Value, &str) -> Checked<String> {
    move |value, place| match value.as_str() {
        Some(text) if text.chars().count() <= most => Ok(text.into()),
        Some(_) => Err(Problem::new(place, format!("can have up to {most} characters"))),
        None => Err(Problem::new(place, "must be text")),
    }
}

/// One of a few words.
pub fn one_of(words: &'static [&'static str]) -> impl Fn(&Value, &str) -> Checked<&'static str> {
    move |value, place| {
        let found = value.as_str().and_then(|text| words.iter().find(|word| **word == text));
        found.copied().ok_or_else(|| Problem::new(place, format!("must be one of {}", words.join(", "))))
    }
}

/// Yes or no, as true and false or in one of the other ways that plugins could always write it.
pub fn switch(value: &Value) -> Option<bool> {
    match value {
        Value::Bool(on) => Some(*on),
        Value::Number(n) => match n.as_f64() {
            Some(0.0) => Some(false),
            Some(1.0) => Some(true),
            _ => None,
        },
        Value::String(text) => match text.to_ascii_lowercase().as_str() {
            "0" | "off" | "f" | "false" | "n" | "no" => Some(false),
            "1" | "on" | "t" | "true" | "y" | "yes" => Some(true),
            _ => None,
        },
        _ => None,
    }
}

pub fn flag(value: &Value, place: &str) -> Checked<bool> {
    switch(value).ok_or_else(|| Problem::new(place, "must be true or false"))
}

/// A list with a limited number of entries, each read the same way.
pub fn list<'a, T>(
    low: usize,
    high: usize,
    read: impl Fn(&'a Value, &str) -> Checked<T>,
) -> impl Fn(&'a Value, &str) -> Checked<Vec<T>> {
    move |value, place| {
        let items = value.as_array().ok_or_else(|| Problem::new(place, "must be a list"))?;
        if !(low..=high).contains(&items.len()) {
            return Err(Problem::new(place, format!("must have {low} to {high} entries")));
        }
        items.iter().enumerate().map(|(i, item)| read(item, &inside(place, i))).collect()
    }
}
