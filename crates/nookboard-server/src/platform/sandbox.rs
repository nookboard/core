//! Runs programs of plugins with bubblewrap: without the home folder, other processes or, unless allowed, the network.

use std::io;
use std::path::PathBuf;
use std::process::Stdio;

use tokio::process::{Child, Command};

use crate::plugins::Permissions;

const TMP_SIZE: u32 = 16 << 20;
/// What Python needs to resolve names, check certificates and know the time zone.
const ETC: [&str; 6] = ["resolv.conf", "hosts", "nsswitch.conf", "ssl", "ca-certificates", "localtime"];

/// Everything that decides how a backend runs. If any of it changes, the backend is restarted.
#[derive(PartialEq)] // Not Debug: the first line contains secrets, which must not end up in logs.
pub struct Launch {
    pub folder: PathBuf,
    pub entry: String,
    pub permissions: Permissions,
    /// What every backend can import.
    pub sdk: PathBuf,
    /// The first line it receives.
    pub start: String,
    /// Changes when the plugin is installed again, even with the same version.
    pub loaded: (i64, i64),
    /// How many widgets it draws.
    pub views: usize,
}

/// Starts a program of a plugin.
///
/// Always call this on the main thread: the sandbox ends together with the thread that started it.
pub fn spawn(launch: &Launch) -> io::Result<Child> {
    let mut command = Command::new("bwrap");
    command.args(["--unshare-all", "--die-with-parent", "--new-session"]);
    if launch.permissions.network {
        command.arg("--share-net");
    }
    command.args(["--clearenv", "--setenv", "PATH", "/usr/bin", "--setenv", "LANG", "C.UTF-8"]);
    command.args(["--ro-bind", "/usr", "/usr", "--proc", "/proc", "--dev", "/dev"]);
    if launch.permissions.system {
        command.args(["--ro-bind", "/sys", "/sys"]);
    }
    for name in ["bin", "lib", "lib64"] {
        command.args(["--symlink", &format!("usr/{name}"), &format!("/{name}")]);
    }
    for name in ETC {
        let path = format!("/etc/{name}");
        command.args(["--ro-bind-try", &path, &path]);
    }
    command.args(["--size", &TMP_SIZE.to_string(), "--tmpfs", "/tmp"]);
    command.arg("--ro-bind").arg(&launch.folder).args(["/app", "--chdir", "/app"]);
    command.arg("--ro-bind").arg(&launch.sdk).args(["/sdk", "--setenv", "PYTHONPATH", "/sdk"]);
    // A plugin's own files come before the SDK.
    command.args(["/usr/bin/python3", "-s", "-B", "-u", &format!("/app/{}", launch.entry)]);
    command.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped()).kill_on_drop(true).spawn()
}
