//! The server of the dashboard. See README.md for its commands.

mod access;
mod api;
mod app;
mod backends;
mod config;
mod fetch;
mod files;
mod install;
mod pages;
mod platform;
mod plugins;
mod preview;
mod samples;
mod store;
mod updates;
mod util;
mod vault;
mod zones;

use std::ffi::OsString;
use std::io::{self, BufRead, Read, Write};
use std::net::SocketAddr;
use std::os::unix::process::CommandExt;
use std::path::PathBuf;
use std::process::{Command, ExitCode};
use std::sync::Arc;
use std::time::Duration;

use serde_json::{Value, json};
use tokio::net::TcpListener;
use tokio::signal::unix::{SignalKind, signal};

use crate::app::{App, Options};
use crate::platform::release::{RELEASES, core_folder};
use crate::store::STORE_URL;

/// Open connections may finish for this long when the server stops.
const FAREWELL: Duration = Duration::from_secs(3);

/// Also tells deploy/release.py which version a program is.
const HELP: &str = concat!(
    "nookboard ",
    env!("NOOKBOARD_VERSION"),
    "

usage: nookboard [run|pair|check] [options]
       nookboard check-view < views
       nookboard check-plugin <folder>...

  run              the server (default)
  pair             show a pairing code here, for when the display is not usable
  check            say which version this is, if it can read the settings
  check-view       check views, one per line
  check-plugin     check plugin folders

  --plugins DIR    development folder, loaded in place
  --installed DIR  where plugins are installed
  --store URL      ZIP of the plugin repository
  --releases URL   where releases of the core are published
  --config FILE    the settings
  --host ADDRESS   where to listen (0.0.0.0)
  --port PORT      where to listen (8080)"
);

struct Arguments {
    command: String,
    /// What follows the command.
    folders: Vec<PathBuf>,
    plugins: Option<PathBuf>,
    installed: PathBuf,
    store: String,
    releases: String,
    config: PathBuf,
    host: String,
    port: u16,
}

impl Arguments {
    fn read(mut from: impl Iterator<Item = OsString>) -> Result<Self, String> {
        let home = std::env::home_dir().ok_or("there is no home folder")?;
        let mut arguments = Self {
            command: "run".into(),
            folders: Vec::new(),
            plugins: None,
            installed: home.join(".local/share/nookboard/plugins"),
            store: STORE_URL.into(),
            releases: RELEASES.into(),
            config: home.join(".config/nookboard/config.json"),
            host: "0.0.0.0".into(),
            port: 8080,
        };
        let mut words = Vec::new();
        while let Some(word) = from.next() {
            let text = word.to_string_lossy().into_owned();
            if !text.starts_with("--") {
                words.push(word);
                continue;
            }
            let (name, value) = match text.split_once('=') {
                Some((name, value)) => (name.to_owned(), Some(value.into())),
                None => (text, None),
            };
            let value = value.or_else(|| from.next()).ok_or_else(|| format!("{name} needs a value"))?;
            let text = || value.to_string_lossy().into_owned();
            match name.as_str() {
                "--plugins" => arguments.plugins = Some(value.into()),
                "--installed" => arguments.installed = value.into(),
                "--store" => arguments.store = text(),
                "--releases" => arguments.releases = text(),
                "--config" => arguments.config = value.into(),
                "--host" => arguments.host = text(),
                "--port" => arguments.port = text().parse().map_err(|_| "--port needs a number")?,
                _ => return Err(format!("unknown option {name}")),
            }
        }
        let mut words = words.into_iter();
        if let Some(command) = words.next() {
            arguments.command = command.to_string_lossy().into();
        }
        arguments.folders = words.map(PathBuf::from).collect();
        if !arguments.folders.is_empty() && arguments.command != "check-plugin" {
            return Err(format!("{} takes no more words", arguments.command));
        }
        if let Some(missing) = arguments.plugins.as_ref().filter(|folder| !folder.is_dir()) {
            return Err(format!("plugins folder not found: {}", missing.display()));
        }
        Ok(arguments)
    }
}

/// Runs the server until it is asked to stop. Returns whether to start it again.
async fn serve(arguments: Arguments) -> Result<bool, String> {
    let program = std::env::current_exe().map_err(|error| error.to_string())?;
    let core = core_folder(&program).ok_or("this program is not inside a folder of the core")?;
    let home = std::env::home_dir().ok_or("there is no home folder")?;
    let address = format!("{}:{}", arguments.host, arguments.port);
    let listener = TcpListener::bind(&address).await.map_err(|error| format!("{address}: {error}"))?;
    let app = Arc::new(
        App::new(Options {
            core,
            plugins: arguments.plugins,
            installed: arguments.installed,
            config: arguments.config,
            store: arguments.store,
            releases: arguments.releases,
            versions: home.join(".local/share/nookboard/core"),
            port: arguments.port,
        })
        .map_err(|error| error.to_string())?,
    );

    let mut signals = [SignalKind::terminate(), SignalKind::interrupt()].into_iter().map(signal);
    let (Some(Ok(mut terminate)), Some(Ok(mut interrupt))) = (signals.next(), signals.next()) else {
        return Err("signals cannot be received".into());
    };
    let stop = app.stop.clone();
    tokio::spawn(async move {
        tokio::select! { _ = terminate.recv() => {}, _ = interrupt.recv() => {} }
        stop.cancel();
    });

    let tasks = app.open();
    let service = api::router(app.clone()).into_make_service_with_connect_info::<SocketAddr>();
    let server = axum::serve(listener, service).with_graceful_shutdown(app.stop.clone().cancelled_owned());
    log!("Nookboard {} on http://{address}", util::VERSION);
    let served = tokio::select! {
        served = server => served,
        () = async { app.stop.cancelled().await; tokio::time::sleep(FAREWELL).await } => Ok(()),
    };
    app.close(tasks).await;
    served.map_err(|error| error.to_string())?;
    Ok(app.restart.is_cancelled())
}

fn run(arguments: Arguments) -> Result<(), String> {
    // One thread is enough, and the plugins' sandboxes end with the thread that started them.
    let runtime = tokio::runtime::Builder::new_current_thread().enable_all().build();
    let runtime = runtime.map_err(|error| error.to_string())?;
    let starts_again = runtime.block_on(serve(arguments))?;
    runtime.shutdown_timeout(Duration::from_secs(1));
    if starts_again {
        let program = std::env::current_exe().map_err(|error| error.to_string())?;
        return Err(Command::new(program).args(std::env::args_os().skip(1)).exec().to_string());
    }
    Ok(())
}

/// Shows a pairing code in the terminal, for when the display is not usable.
fn pair(arguments: &Arguments) -> Result<(), String> {
    let missing = || format!("포트 {}에서 실행 중인 Nookboard가 없습니다", arguments.port);
    let token = std::fs::read_to_string(arguments.config.with_file_name("screen.token")).map_err(|_| missing())?;
    let agent = ureq::Agent::config_builder()
        .http_status_as_error(false)
        .proxy(None)
        .timeout_global(Some(Duration::from_secs(5)))
        .build()
        .new_agent();
    let url = format!("http://127.0.0.1:{}/api/display/pairing", arguments.port);
    let mut response = agent.post(url).header("X-Nookboard-Screen", token).send_empty().map_err(|_| missing())?;
    let mut data = Vec::new();
    response.body_mut().as_reader().read_to_end(&mut data).map_err(|_| missing())?;
    let info: Value = serde_json::from_slice(&data).map_err(|_| missing())?;
    let (Some(url), Some(code)) = (info["url"].as_str(), info["code"].as_str()) else {
        return Err(info["detail"].as_str().map_or_else(missing, String::from));
    };
    println!("{}", blocks(&api::qr_code(&format!("{url}#{code}"))));
    let minutes = info["expires_in"].as_u64().unwrap_or_default() / 60;
    println!("{url}\n코드: {code} ({minutes}분 동안 한 번만 사용 가능)");
    Ok(())
}

/// Draws a QR code with letters, two dots above each other in one. Light on dark, like most terminals.
fn blocks(code: &[Vec<bool>]) -> String {
    let (border, size) = (2, code.len() as isize);
    let is_light = |x: isize, y: isize| {
        let is_inside = (0..size).contains(&x) && (0..size).contains(&y);
        !(is_inside && code[y as usize][x as usize])
    };
    let line = |y: isize| {
        let letter = |x: isize| match (is_light(x, y), is_light(x, y + 1)) {
            (true, true) => '█',
            (true, false) => '▀',
            (false, true) => '▄',
            (false, false) => ' ',
        };
        (-border..size + border).map(letter).collect::<String>()
    };
    (-border..size + border).step_by(2).map(line).collect::<Vec<_>>().join("\n")
}

/// Says which version this is, if it can read the settings. The updater of any other version relies on this.
fn check(arguments: &Arguments) -> Result<(), String> {
    let beside = |name: &str| arguments.config.with_file_name(name);
    let errors = [
        ("config.json", config::ConfigStore::new(&beside("config.json")).error),
        ("devices.json", access::Devices::new(&beside("devices.json")).error),
        ("secrets.json", vault::Vault::new(&beside("secrets.json")).error.map(String::from)),
    ];
    if let Some((name, Some(error))) = errors.into_iter().find(|(_, error)| error.is_some()) {
        return Err(format!("{name}을 읽지 못합니다: {error}"));
    }
    println!("{}", util::VERSION);
    Ok(())
}

/// Reads one view per line, and says for each at once what the screen would get or what is wrong.
fn check_views() -> io::Result<()> {
    let mut out = io::stdout().lock();
    for line in io::stdin().lock().split(b'\n') {
        let answer = match serde_json::from_slice::<Value>(&line?) {
            Ok(view) => match nookboard_view::check_view(&view, &zones::is_known) {
                Ok(node) => json!({"view": node}),
                Err(problem) => json!({"error": problem.to_string()}),
            },
            Err(error) => json!({"error": format!("not JSON: {error}")}),
        };
        writeln!(out, "{answer}")?;
    }
    Ok(())
}

/// Says for each plugin folder, one per line, what the core makes of it. Fails if one cannot be used.
fn check_plugins(folders: &[PathBuf]) -> Result<(), String> {
    let mut broken = 0;
    for folder in folders {
        let answer = match plugins::load(folder) {
            Ok(manifest) => json!({"plugin": manifest}),
            Err(error) => {
                broken += 1;
                json!({"error": error.to_string()})
            }
        };
        println!("{answer}");
    }
    if broken == 0 { Ok(()) } else { Err(format!("{broken} of {} cannot be used", folders.len())) }
}

fn main() -> ExitCode {
    if std::env::args().any(|word| word == "--help" || word == "-h") {
        println!("{HELP}");
        return ExitCode::SUCCESS;
    }
    // It has no post-quantum algorithms, but builds for every Pi without a C++ toolchain.
    #[allow(deprecated)]
    let encryption = rustls::crypto::ring::default_provider();
    let _ = encryption.install_default(); // Fails only if there already is one, which would be just as good.
    let done = Arguments::read(std::env::args_os().skip(1)).and_then(|arguments| match arguments.command.as_str() {
        "run" => run(arguments),
        "pair" => pair(&arguments),
        "check" => check(&arguments),
        "check-view" => check_views().map_err(|error| error.to_string()),
        "check-plugin" => check_plugins(&arguments.folders),
        other => Err(format!("unknown command {other}\n{HELP}")),
    });
    match done {
        Ok(()) => ExitCode::SUCCESS,
        Err(reason) => {
            eprintln!("{reason}");
            ExitCode::FAILURE
        }
    }
}
