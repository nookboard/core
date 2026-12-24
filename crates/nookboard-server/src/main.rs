//! The server of the dashboard.

mod zones;

use std::io::{BufRead, BufWriter, Write};

use serde_json::{Value, json};

/// Reads one view per line, and says for each what the screen would get or what is wrong.
fn check_views() -> std::io::Result<()> {
    let mut out = BufWriter::new(std::io::stdout().lock());
    for line in std::io::stdin().lock().split(b'\n') {
        let answer = match serde_json::from_slice::<Value>(&line?) {
            Ok(view) => match nookboard_view::check_view(&view, &zones::is_known) {
                Ok(node) => json!({"view": node}),
                Err(problem) => json!({"error": problem.to_string()}),
            },
            Err(error) => json!({"error": format!("not JSON: {error}")}),
        };
        writeln!(out, "{answer}")?;
    }
    out.flush()
}

fn main() -> std::io::Result<()> {
    check_views()
}
