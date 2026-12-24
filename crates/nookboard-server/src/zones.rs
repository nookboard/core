//! The time zones that this system knows.

use std::path::Path;

/// Where Python, which draws the views, looks for time zones.
const FOLDERS: [&str; 4] = ["/usr/share/zoneinfo", "/usr/lib/zoneinfo", "/usr/share/lib/zoneinfo", "/etc/zoneinfo"];

/// Whether the renderer can show the time of a zone. It uses the system's files, so a built-in list would not do.
pub fn is_known(zone: &str) -> bool {
    let is_plain =
        !zone.is_empty() && zone.split('/').all(|part| !matches!(part, "" | "." | "..")) && !zone.contains('\0');
    is_plain
        && FOLDERS
            .iter()
            .any(|folder| std::fs::read(Path::new(folder).join(zone)).is_ok_and(|data| data.starts_with(b"TZif")))
}
