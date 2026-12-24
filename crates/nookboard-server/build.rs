//! Takes the version from the one place that has it, which the updater of every release reads too.

use std::{env, fs, path::Path};

fn main() {
    let file = Path::new(&env::var("CARGO_MANIFEST_DIR").unwrap()).join("../../nookboard/__init__.py");
    let text = fs::read_to_string(&file).expect("nookboard/__init__.py");
    let version = text.lines().find_map(|line| line.strip_prefix("__version__ = \"")?.strip_suffix('"'));
    println!("cargo::rustc-env=NOOKBOARD_VERSION={}", version.expect("a line with __version__"));
    println!("cargo::rerun-if-changed={}", file.display());
}
