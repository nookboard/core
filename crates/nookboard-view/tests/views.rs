//! What plugins may draw, and what they are told when it is wrong.

use nookboard_view::{MAX_DEPTH, MAX_NODES, check_view};
use serde_json::{Value, json};

fn check(view: &Value) -> Result<Value, String> {
    let is_zone = |name: &str| name == "Asia/Seoul";
    check_view(view, &is_zone).map(|node| serde_json::to_value(node).unwrap()).map_err(|problem| problem.to_string())
}

/// A text with these fields added or replaced.
fn text(more: Value) -> Value {
    let mut view = json!({"type": "text", "value": "a", "size": 5});
    view.as_object_mut().unwrap().extend(more.as_object().unwrap().clone());
    view
}

fn column(children: Vec<Value>) -> Value {
    json!({"type": "column", "children": children})
}

fn digits(more: Value) -> Value {
    let mut glyphs: Value = (0..10).map(|digit| (digit.to_string(), json!("1 0 1 0 1 0 1"))).collect();
    glyphs.as_object_mut().unwrap().extend(more.as_object().unwrap().clone());
    glyphs
}

#[test]
fn defaults_are_filled_in() {
    let view = check(&column(vec![text(json!({}))])).unwrap();
    assert_eq!(view["align"], "stretch");
    assert_eq!(view["children"][0]["color"], "fg");
}

#[test]
fn valid() {
    for view in [
        text(json!({"time": "HH:mm", "value": null})),
        json!({"type": "text", "time": "HH:mm", "zone": "Asia/Seoul", "size": 5}),
        json!({"type": "dots", "time": "HH:mm", "glyphs": digits(json!({":": "0 0 1 0 1 0 0"})), "accent_at": [2]}),
        json!({"type": "dots", "value": "42", "glyphs": digits(json!({}))}),
        json!({"type": "icon", "size": 9, "paths": [{"d": "M12 2.5v2M7 19h10a4 4 0 0 0 .6-7.95Z", "accent": true}]}),
        json!({"type": "bar", "value": 0.4, "h": 2.6, "segment": 2}),
        json!({"type": "column", "children": [], "shadow": true, "pad": [4, 2],
               "bg": {"stops": [[0, "#b4d6fa"], [1, "#d9d2f3"]], "angle": 135}}),
        json!({"type": "stack", "children": [text(json!({"at": [0.5, null]}))]}),
        text(json!({"value": "가".repeat(500)})),
    ] {
        let checked = check(&view).unwrap_or_else(|problem| panic!("{view}: {problem}"));
        assert_eq!(check(&checked), Ok(checked.clone()), "what was checked once stays valid");
    }
}

#[test]
fn invalid() {
    let dots = |more: Value| {
        let mut view = json!({"type": "dots", "glyphs": digits(json!({}))});
        view.as_object_mut().unwrap().extend(more.as_object().unwrap().clone());
        view
    };
    let icon = |path: &str| json!({"type": "icon", "size": 5, "paths": [{"d": path}]});
    let time = |form: &str| json!({"type": "text", "size": 5, "time": form});
    let zone = |name: &str| json!({"type": "text", "size": 5, "time": "HH", "zone": name});
    for (view, expected) in [
        (Value::Null, "view"),
        (json!([]), "view"),
        (json!({"type": "script"}), "view"),
        (column(vec![text(json!({})), text(json!({"size": 0}))]), "children.1.size"),
        (text(json!({"size": true})), "size"),
        (text(json!({"size": 1e9})), "size"),
        (text(json!({"onclick": "x"})), "onclick"),
        (text(json!({"color": "red"})), "color"),
        (text(json!({"color": "#12345"})), "color"),
        (text(json!({"font": "Comic Sans"})), "unknown font"),
        (text(json!({"time": "HH"})), "either value or time"),
        (text(json!({"zone": "Asia/Seoul"})), "zone needs time"),
        (text(json!({"value": "가".repeat(501)})), "value"),
        (zone("../../etc/passwd"), "unknown time zone"),
        (zone("Mars/Base"), "unknown time zone"),
        (time("HH x"), "unknown time token 'x'"),
        (time("now"), "at least one token"),
        (dots(json!({"value": ""})), "1 to 32"),
        (dots(json!({"value": "1x"})), "no glyph for 'x'"),
        (dots(json!({"time": "HH:mm"})), "no glyph for ':'"),
        (dots(json!({"time": "dddd"})), "no glyph"),
        (dots(json!({"value": "1", "glyphs": {"1": "11 1 1 1 1 1 1"}})), "equally long rows"),
        (dots(json!({"value": "1", "glyphs": {"1": "1 1 1"}})), "glyphs.1"),
        (icon("M1"), "wrong number"),
        (icon("L1 1"), "starts with M"),
        (icon("M1 1C1 1 1 1 1 1"), "uses only"),
        (icon("M1 1a3 4 0 0 1 2 2"), "equal radii"),
        (icon("M1 1h999999"), "24 by 24"),
        (json!({"type": "bar", "value": 1.2, "h": 2}), "value"),
        (json!({"type": "bar", "value": 0.5, "h": 2, "segment": 1e-9}), "segment"),
    ] {
        let problem = check(&view).expect_err(&view.to_string());
        assert!(problem.contains(expected), "{view}: {problem}");
    }
}

#[test]
fn size_limits() {
    let texts = |count| column(vec![text(json!({})); count]);
    assert!(check(&texts(MAX_NODES - 1)).is_ok());
    assert!(check(&texts(MAX_NODES)).unwrap_err().contains("elements"));

    let nested = |depth| (1..depth).fold(text(json!({})), |view, _| column(vec![view]));
    assert!(check(&nested(MAX_DEPTH)).is_ok());
    assert!(check(&nested(MAX_DEPTH + 1)).unwrap_err().contains("levels deep"));
}
