//! Everything that is running, and the changes that more than one part of the API makes.

use std::collections::BTreeSet;
use std::io;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde::Serialize;
use tokio::task::JoinHandle;
use tokio_util::sync::CancellationToken;

use crate::access::{Devices, Pairing, screen_token};
use crate::api::Refusal;
use crate::backends::Backends;
use crate::config::{Config, ConfigStore};
use crate::install::{folders, installed, previous_versions};
use crate::pages;
use crate::platform::calibration::Calibration;
use crate::platform::connection::Connection;
use crate::platform::release::Core;
use crate::platform::screen::ScreenControl;
use crate::plugins::Registry;
use crate::preview::Preview;
use crate::store::Store;
use crate::updates::{Overview, Updates};
use crate::util::{lock, random_id};
use crate::vault::Vault;

/// Without a question from the Pi's screen for this long, it counts as gone. It asks every two seconds.
const SILENT: Duration = Duration::from_secs(10);

pub struct Options {
    /// The folder with the Python part, the static files and the SDK.
    pub core: PathBuf,
    /// A development folder: its plugins are loaded in place and never changed.
    pub plugins: Option<PathBuf>,
    pub installed: PathBuf,
    pub config: PathBuf,
    pub store: String,
    pub releases: String,
    /// Where all versions of the core are installed.
    pub versions: PathBuf,
    pub port: u16,
}

/// What the Pi's screen said last.
pub struct Report {
    at: Instant,
    /// Counts only the pages that reach the display.
    page: i64,
    is_dark: bool,
}

/// A request to turn to a page. Its id tells it from older ones.
#[derive(Clone, Serialize)]
pub struct Show {
    pub id: String,
    pub page: usize,
}

/// What requests read and change. Never locked while waiting for anything.
pub struct State {
    pub registry: Registry,
    pub store: ConfigStore,
    pub devices: Devices,
    pub vault: Vault,
    pub pairing: Pairing,
    /// Whether the Pi's screen has asked for its pages.
    pub is_displayed: bool,
    pub report: Option<Report>,
    pub show: Option<Show>,
}

impl State {
    pub fn report(&mut self, page: i64, is_dark: bool) {
        self.report = Some(Report { at: Instant::now(), page, is_dark });
    }

    /// The page on the Pi's screen and whether it is dark, if it is there at all.
    pub fn on_screen(&self) -> Option<(i64, bool)> {
        self.report.as_ref().filter(|report| report.at.elapsed() < SILENT).map(|report| (report.page, report.is_dark))
    }
}

pub struct App {
    pub options: Options,
    pub token: String,
    /// Differs after every start.
    pub boot: String,
    pub state: Mutex<State>,
    /// Changing the screen takes a moment, and no other change may slip in meanwhile.
    pub changing: tokio::sync::Mutex<()>,
    pub backends: Arc<Backends>,
    pub preview: Arc<Preview>,
    pub screen: Arc<ScreenControl>,
    pub calibration: Calibration,
    pub connection: Connection,
    pub store: Arc<Store>,
    pub updates: Updates,
    pub core: Arc<Core>,
    /// Ends the server.
    pub stop: CancellationToken,
    /// Ends the server, to be started again.
    pub restart: CancellationToken,
}

impl App {
    pub fn new(options: Options) -> io::Result<Self> {
        let beside = |name: &str| options.config.with_file_name(name);
        let state = State {
            registry: Registry::discover(&roots(&options)),
            store: ConfigStore::new(&options.config),
            devices: Devices::new(&beside("devices.json")),
            vault: Vault::new(&beside("secrets.json")),
            pairing: Pairing::default(),
            is_displayed: false,
            report: None,
            show: None,
        };
        let (backends, screen) = (Arc::new(Backends::default()), Arc::new(ScreenControl::default()));
        let store = Arc::new(Store::new(options.store.clone()));
        let core = Core::new(options.versions.clone(), options.core.clone(), options.releases.clone());
        let core = Arc::new(core);
        Ok(Self {
            token: screen_token(&beside("screen.token"))?,
            boot: random_id(),
            state: Mutex::new(state),
            changing: tokio::sync::Mutex::new(()),
            preview: Preview::new(&options.core, backends.clone()),
            calibration: Calibration::new(&options.core, screen.clone()),
            connection: Connection::new(backends.clone(), &options.store),
            updates: Updates::new(store.clone(), core.clone()),
            backends,
            screen,
            store,
            core,
            stop: CancellationToken::new(),
            restart: CancellationToken::new(),
            options,
        })
    }

    /// Starts everything that runs besides the requests.
    pub fn open(self: &Arc<Self>) -> Vec<JoinHandle<()>> {
        self.backends.open();
        self.preview.open();
        self.run_backends();
        let (applying, checking, keeping) = (self.clone(), self.clone(), self.clone());
        vec![
            tokio::spawn(async move {
                let screen = lock(&applying.state).store.config.screen.clone();
                if let Some(screen) = screen {
                    applying.screen.apply_at_startup(&screen).await;
                }
            }),
            tokio::spawn(async move { checking.updates.keep_checking().await }),
            tokio::spawn(async move { keeping.connection.keep().await }),
        ]
    }

    pub async fn close(&self, tasks: Vec<JoinHandle<()>>) {
        for task in tasks {
            task.abort();
        }
        self.calibration.cancel().await;
        self.preview.close().await;
        self.backends.close().await;
    }

    pub fn sdk(&self) -> PathBuf {
        self.options.core.join("nookboard/sdk")
    }

    pub fn installed(&self) -> &Path {
        &self.options.installed
    }

    /// Every folder in the development folder, including one that is broken right now.
    pub fn reserved(&self) -> BTreeSet<String> {
        self.options.plugins.as_deref().map(folders).unwrap_or_default()
    }

    pub fn updates_view(&self) -> Overview {
        let (installed, previous) = (installed(self.installed()), previous_versions(self.installed()));
        self.updates.view(&lock(&self.state).registry, &installed, &previous)
    }

    /// Runs the plugins that the saved settings need.
    pub fn run_backends(&self) {
        let wanted = {
            let state = lock(&self.state);
            pages::wanted(&state.store.config, &state.registry, &state.vault, &self.sdk())
        };
        self.backends.reconcile(&wanted);
    }

    /// Loads the plugins again after one was added, changed or removed.
    pub fn rescan(&self) {
        let registry = Registry::discover(&roots(&self.options));
        lock(&self.state).registry = registry;
        self.run_backends();
    }

    /// Saves settings, once the screen has accepted its part of them. Only call this while holding `changing`.
    pub async fn change_config(&self, config: Config) -> Result<(), Refusal> {
        let before = lock(&self.state).store.config.screen.clone();
        if let Some(screen) = config.screen.as_ref().filter(|screen| before.as_ref() != Some(screen)) {
            let current = self.screen.read().await?.current;
            self.screen.apply(screen).await?;
            // Undo needs to know what the system had before the first change.
            lock(&self.state).store.config.screen.get_or_insert(current);
        }
        lock(&self.state).store.save(config)?;
        self.run_backends();
        Ok(())
    }
}

fn roots(options: &Options) -> Vec<PathBuf> {
    options.plugins.iter().chain([&options.installed]).cloned().collect()
}
