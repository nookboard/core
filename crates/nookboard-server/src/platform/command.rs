//! Running a program of the system and waiting for what it says.

use std::io;
use std::process::Stdio;
use std::time::Duration;

use tokio::process::Command;
use tokio::time::timeout;

/// Why a program did not do its work.
#[derive(Debug)]
pub enum Failure {
    NotStarted(io::Error),
    Silent,
    /// It said no, and maybe why.
    Refused(String),
}

/// Runs a prepared program, and ends it if it takes too long.
pub async fn run(command: &mut Command, limit: Duration) -> Result<Vec<u8>, Failure> {
    let child = command.stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped()).kill_on_drop(true).spawn();
    let child = child.map_err(Failure::NotStarted)?;
    match timeout(limit, child.wait_with_output()).await {
        Err(_) => Err(Failure::Silent),
        Ok(Err(error)) => Err(Failure::NotStarted(error)),
        Ok(Ok(done)) if done.status.success() => Ok(done.stdout),
        Ok(Ok(done)) => Err(Failure::Refused(String::from_utf8_lossy(&done.stderr).trim().into())),
    }
}
