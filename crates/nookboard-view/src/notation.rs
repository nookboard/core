//! The small notations inside a view: colors, time formats and icon paths.

/// Colors that are named instead of written out.
const COLORS: [&str; 3] = ["bg", "fg", "muted"];

/// Longer tokens come first, so that `HH` is never read as two `H`.
const TOKENS: [&str; 14] = ["YYYY", "dddd", "ddd", "HH", "hh", "mm", "ss", "MM", "DD", "H", "h", "M", "D", "A"];
/// The tokens that produce words, and every character of those words.
const WORDS: [&str; 3] = ["dddd", "ddd", "A"];
const WORD_CHARACTERS: &str = "월화수목금토일요일오전오후";

/// An icon is drawn on a 24 by 24 grid, so larger numbers are mistakes.
const MAX_NUMBER: f64 = 100.0;

/// Whether this is `#rgb`, `#rrggbb`, `#rrggbbaa` or a known name.
pub fn is_color(text: &str) -> bool {
    COLORS.contains(&text)
        || text
            .strip_prefix('#')
            .is_some_and(|digits| matches!(digits.len(), 3 | 6 | 8) && digits.bytes().all(|b| b.is_ascii_hexdigit()))
}

/// Splits a time format into the tokens it uses and everything else.
fn split_time(form: &str) -> (Vec<&'static str>, String) {
    let (mut tokens, mut others, mut rest) = (Vec::new(), String::new(), form);
    while let Some(first) = rest.chars().next() {
        if let Some(token) = TOKENS.iter().find(|token| rest.starts_with(**token)) {
            tokens.push(*token);
            rest = &rest[token.len()..];
        } else {
            others.push(first);
            rest = &rest[first.len_utf8()..];
        }
    }
    (tokens, others)
}

/// Checks a time format.
///
/// Latin letters are kept for tokens, so that new ones never change the meaning of an old format.
pub fn check_time(form: &str) -> Result<(), String> {
    let (tokens, others) = split_time(form);
    if tokens.is_empty() {
        return Err("a time format needs at least one token, such as HH".into());
    }
    let unknown: String =
        others.chars().skip_while(|c| !c.is_ascii_alphabetic()).take_while(char::is_ascii_alphabetic).collect();
    if unknown.is_empty() { Ok(()) } else { Err(format!("unknown time token '{unknown}'")) }
}

/// Every character that a time format can produce.
pub fn time_characters(form: &str) -> Vec<char> {
    let (tokens, others) = split_time(form);
    let words = if tokens.iter().any(|token| WORDS.contains(token)) { WORD_CHARACTERS } else { "" };
    "0123456789".chars().chain(words.chars()).chain(others.chars()).collect()
}

/// White space as Python understands it, which the renderer uses to read the same path.
fn is_space(c: char) -> bool {
    c.is_whitespace() || ('\x1c'..='\x1f').contains(&c)
}

/// The numbers in the arguments of a command. Like in SVG, `1.5.5` is two of them, and separators are optional.
fn numbers(text: &str) -> Vec<f64> {
    let bytes = text.as_bytes();
    let digits = |from: usize| bytes[from.min(bytes.len())..].iter().take_while(|b| b.is_ascii_digit()).count();
    let (mut found, mut at) = (Vec::new(), 0);
    while at < bytes.len() {
        let start = at + usize::from(matches!(bytes[at], b'+' | b'-'));
        let whole = digits(start);
        let dot = start + whole;
        let fraction = if bytes.get(dot) == Some(&b'.') { digits(dot + 1) } else { 0 };
        let end = if fraction > 0 { dot + 1 + fraction } else { dot };
        if whole + fraction == 0 {
            at += 1;
            continue;
        }
        found.push(text[at..end].parse().unwrap_or(f64::INFINITY));
        at = end;
    }
    found
}

/// Checks an icon path. Curves are limited to circular arcs, which line icons need.
pub fn check_path(d: &str) -> Result<(), String> {
    let allowed = |c: char| "MmLlHhVvAaZz0123456789,.+-".contains(c) || is_space(c);
    if !d.trim_start_matches(is_space).starts_with(['M', 'm']) || !d.chars().all(allowed) {
        return Err("a path starts with M and uses only M, L, H, V, A and Z".into());
    }
    let mut rest = d.trim_start_matches(is_space);
    while let Some(command) = rest.chars().next() {
        let after = &rest[1..];
        let end = after.find(|c: char| c.is_ascii_alphabetic()).unwrap_or(after.len());
        let values = numbers(&after[..end]);
        rest = &after[end..];

        let count = match command.to_ascii_lowercase() {
            'm' | 'l' => 2,
            'h' | 'v' => 1,
            'a' => 7,
            _ => 0,
        };
        let is_wrong = if count == 0 { !values.is_empty() } else { !values.len().is_multiple_of(count) };
        if is_wrong {
            return Err(format!("wrong number of values after '{command}' in a path"));
        }
        if count > 0 && values.is_empty() {
            return Err(format!("no values after '{command}' in a path"));
        }
        if values.iter().any(|n| n.abs() > MAX_NUMBER) {
            return Err("a path is drawn on a 24 by 24 grid".into());
        }
        let is_flag = |n: &f64| *n == 0.0 || *n == 1.0;
        let is_circular = |arc: &[f64]| arc[0] == arc[1] && arc[0] > 0.0 && arc[3..5].iter().all(is_flag);
        if count == 7 && !values.chunks(7).all(is_circular) {
            return Err("an arc needs two equal radii and flags of 0 or 1".into());
        }
    }
    Ok(())
}
