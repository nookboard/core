//! The installed versions of the core. Installing and switching is the work of `nookboard/updater.py`.

use std::fs::{self, File, TryLockError};
use std::path::{Path, PathBuf};
use std::time::{Duration, SystemTime};

use serde::{Deserialize, Serialize};
use serde_json::Value;
use tokio::process::Command;

use super::command::{Failure, run};
use crate::fetch::{FetchError, fetch};
use crate::util::is_version;

pub const RELEASES: &str = "https://github.com/nookboard/core/releases";
/// The updater has to work without the server, so it runs on the system's Python.
const PYTHON: &str = "/usr/bin/python3";
const MAX_INFO: u64 = 256 << 10;
const TIMEOUT: Duration = Duration::from_secs(60);
/// Until a launched updater must have taken the lock.
const LAUNCH_TIME: Duration = Duration::from_secs(15);

/// What to tell someone when an update does not work.
#[derive(Debug)]
pub struct UpdateError(pub String);

/// What is published about a version. The updater needs more of it than the server.
#[derive(Debug, Clone, Deserialize)]
pub struct Release {
    pub version: String,
    pub notes: Value,
    #[serde(rename = "sha256")]
    _sha256: String,
    #[serde(rename = "packages")]
    _packages: Vec<String>,
}

/// How the last update went, or how the one that runs now is going.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Progress {
    pub state: String,
    pub message: String,
}

impl Progress {
    fn new(state: &str, message: impl Into<String>) -> Self {
        Self { state: state.into(), message: message.into() }
    }
}

pub struct Core {
    /// Where every version has its own folder, and the `current` link says which one runs.
    root: PathBuf,
    /// The folder that this very program belongs to.
    folder: PathBuf,
    releases: String,
}

impl Core {
    pub fn new(root: PathBuf, folder: PathBuf, releases: String) -> Self {
        Self { root, folder, releases }
    }

    fn linked(&self, name: &str) -> Option<PathBuf> {
        self.root.join(name).canonicalize().ok().filter(|path| path.is_dir())
    }

    /// The version before this one.
    pub fn previous(&self) -> Option<String> {
        self.linked("previous")?.file_name()?.to_str().map(String::from)
    }

    /// Whether this very program is the installed version, and not a development folder.
    pub fn runs_here(&self) -> bool {
        self.linked("current").is_some_and(|current| self.folder.canonicalize().is_ok_and(|folder| folder == current))
    }

    pub async fn latest(&self) -> Result<Release, UpdateError> {
        let url = format!("{}/latest/download/release.json", self.releases);
        let data = fetch(url, MAX_INFO).await.map_err(|error| {
            UpdateError(match error {
                FetchError::Status(404) => "아직 배포된 버전이 없습니다".into(),
                FetchError::Status(status) => format!("배포 서버가 응답하지 않습니다 (HTTP {status})"),
                FetchError::Unreachable(_) => "배포 서버에 연결할 수 없습니다. Pi의 인터넷 연결을 확인하세요".into(),
                FetchError::TooLarge => "내려받을 파일이 너무 큽니다".into(),
            })
        })?;
        let release = serde_json::from_slice(&data).ok().filter(|release: &Release| is_version(&release.version));
        release.ok_or_else(|| UpdateError("배포 정보를 읽을 수 없습니다".into()))
    }

    fn tell(&self, progress: &Progress) -> std::io::Result<()> {
        let new = self.root.join(".status.json");
        fs::write(&new, serde_json::to_vec(progress)?)?;
        fs::rename(new, self.root.join("status.json"))
    }

    fn is_locked(&self) -> bool {
        // Released again when the file is closed.
        File::open(self.root.join(".lock"))
            .is_ok_and(|file| matches!(file.try_lock_shared(), Err(TryLockError::WouldBlock)))
    }

    pub fn progress(&self) -> Option<Progress> {
        let is_locked = self.is_locked(); // First: the result is written before the lock is released.
        let file = self.root.join("status.json");
        let progress: Progress = serde_json::from_slice(&fs::read(&file).ok()?).ok()?;
        let age = SystemTime::now().duration_since(fs::metadata(&file).ok()?.modified().ok()?);
        if progress.state == "running" && !is_locked && !age.is_ok_and(|age| age < LAUNCH_TIME) {
            return Some(Progress::new("failed", "업데이트가 중간에 끊겼습니다"));
        }
        Some(progress)
    }

    /// Starts the updater as a service of its own, which outlives the server that asks for it.
    pub async fn launch(&self, back: bool) -> Result<(), UpdateError> {
        if self.progress().is_some_and(|progress| progress.state == "running") {
            return Err(UpdateError("이미 업데이트하고 있습니다".into()));
        }
        let unwritable = |error: std::io::Error| UpdateError(format!("업데이트를 시작하지 못했습니다: {error}"));
        self.tell(&Progress::new("running", "준비하는 중…")).map_err(unwritable)?;
        let mut command = Command::new("systemd-run");
        command.args(["--user", "--quiet", "--collect", "--unit=nookboard-update"]);
        command.arg(format!("--working-directory={}", self.root.join("current").display()));
        command.args([PYTHON, "-m", "nookboard.updater", "--releases", &self.releases]);
        if back {
            command.arg("--back");
        }
        let Err(failure) = run(&mut command, TIMEOUT).await else { return Ok(()) };
        let reason = match failure {
            Failure::NotStarted(error) => format!("systemd-run를 실행하지 못했습니다: {error}"),
            Failure::Silent => "systemd-run를 실행하지 못했습니다: 응답이 없습니다".into(),
            Failure::Refused(reason) if reason.is_empty() => "systemd-run 실행에 실패했습니다".into(),
            Failure::Refused(reason) => reason,
        };
        self.tell(&Progress::new("failed", format!("업데이트를 시작하지 못했습니다: {reason}"))).map_err(unwritable)?;
        Err(UpdateError(reason))
    }
}

/// The folder of the core that a program belongs to: the closest one above it with the Python part.
pub fn core_folder(program: &Path) -> Option<PathBuf> {
    program.ancestors().find(|folder| folder.join("nookboard/__init__.py").is_file()).map(Path::to_path_buf)
}
