//! The physical screen: its settings, controlled through wlr-randr, and its picture, taken with grim.

use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use tokio::process::Command;
use tokio::time::sleep;

use super::command::{Failure, run};
use crate::log;

const TIMEOUT: Duration = Duration::from_secs(5);
const CAPTURE_LIFETIME: Duration = Duration::from_millis(500);
/// The desktop starts after the server, so its settings are tried for a while.
const ATTEMPTS: u32 = 60;
const RETRY: Duration = Duration::from_secs(2);

/// How the screen is set up.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(try_from = "Setup")]
pub struct Screen {
    mode: String,
    pub rotation: u16,
    scale: f64,
}

#[derive(Deserialize)]
struct Setup {
    mode: String,
    #[serde(default)]
    rotation: u16,
    #[serde(default = "usual_scale")]
    scale: f64,
}

fn usual_scale() -> f64 {
    1.0
}

impl TryFrom<Setup> for Screen {
    type Error = &'static str;

    fn try_from(Setup { mode, rotation, scale }: Setup) -> Result<Self, Self::Error> {
        let is_length = |text: &str| {
            (2..=5).contains(&text.len()) && !text.starts_with('0') && text.bytes().all(|b| b.is_ascii_digit())
        };
        if !mode.split_once('x').is_some_and(|(width, height)| is_length(width) && is_length(height)) {
            return Err("mode must look like 480x320");
        }
        if ![0, 90, 180, 270].contains(&rotation) {
            return Err("rotation must be 0, 90, 180 or 270");
        }
        if !(0.5..=4.0).contains(&scale) {
            return Err("scale must be from 0.5 to 4");
        }
        Ok(Self { mode, rotation, scale })
    }
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct ScreenInfo {
    pub name: String,
    modes: Vec<String>,
    pub current: Screen,
}

/// What to tell someone when the screen does not do what it should.
#[derive(Debug)]
pub struct ScreenError(pub String);

/// What wlr-randr says about an output.
#[derive(Deserialize)]
struct Output {
    name: String,
    enabled: bool,
    #[serde(default)]
    modes: Vec<Mode>,
    #[serde(default)]
    transform: String,
    #[serde(default = "usual_scale")]
    scale: f64,
}

#[derive(Deserialize)]
struct Mode {
    width: u32,
    height: u32,
    #[serde(default)]
    current: bool,
}

async fn ask(program: &str, args: &[&str]) -> Result<Vec<u8>, ScreenError> {
    let mut command = Command::new(program);
    if std::env::var_os("WAYLAND_DISPLAY").is_none() {
        // The server starts before the desktop, so its environment may not name the display yet.
        command.env("WAYLAND_DISPLAY", "wayland-0");
    }
    run(command.args(args), TIMEOUT).await.map_err(|failure| {
        ScreenError(match failure {
            Failure::NotStarted(error) => format!("{program}를 실행할 수 없습니다: {error}"),
            Failure::Silent => "화면이 응답하지 않습니다".into(),
            Failure::Refused(reason) if reason.is_empty() => format!("{program} 실행에 실패했습니다"),
            Failure::Refused(reason) => reason,
        })
    })
}

/// Prefers the kiosk's SPI panel, otherwise takes the first enabled output. See `nookboard/outputs.py`.
fn parse(data: &[u8]) -> Result<ScreenInfo, ScreenError> {
    let refused = |reason: &str| ScreenError(reason.into());
    let outputs: Vec<Output> = serde_json::from_slice(data).map_err(|_| refused("화면 정보를 읽을 수 없습니다"))?;
    let active = || outputs.iter().filter(|output| output.enabled);
    let panel = active().filter(|output| output.name.starts_with("SPI-")).min_by_key(|output| &output.name);
    let output = panel.or_else(|| active().next()).ok_or_else(|| refused("켜져 있는 화면이 없습니다"))?;

    let size = |mode: &Mode| format!("{}x{}", mode.width, mode.height);
    let mut modes: Vec<String> = Vec::new();
    for mode in output.modes.iter().map(size) {
        if !modes.contains(&mode) {
            modes.push(mode);
        }
    }
    let mode = output.modes.iter().find(|mode| mode.current).map(size);
    let current = Screen {
        mode: mode.ok_or_else(|| refused("현재 해상도를 알 수 없습니다"))?,
        // Such as normal, 90 or flipped-90.
        rotation: output.transform.rsplit('-').next().and_then(|turn| turn.parse().ok()).unwrap_or(0),
        scale: output.scale,
    };
    Ok(ScreenInfo { name: output.name.clone(), modes, current })
}

#[derive(Default)]
pub struct ScreenControl {
    captured: tokio::sync::Mutex<Option<(Instant, Vec<u8>)>>,
}

impl ScreenControl {
    pub async fn read(&self) -> Result<ScreenInfo, ScreenError> {
        parse(&ask("wlr-randr", &["--json"]).await?)
    }

    pub async fn apply(&self, screen: &Screen) -> Result<(), ScreenError> {
        let info = self.read().await?;
        if !info.modes.contains(&screen.mode) {
            return Err(ScreenError(format!("이 화면은 {} 해상도를 지원하지 않습니다", screen.mode)));
        }
        if *screen == info.current {
            return Ok(());
        }
        let turn = if screen.rotation == 0 { "normal".into() } else { screen.rotation.to_string() };
        let scale = format!("{:?}", screen.scale);
        let mut args = vec!["--output", &info.name, "--scale", &scale, "--transform", &turn];
        if screen.mode != info.current.mode {
            args.extend(["--mode", &screen.mode]);
        }
        ask("wlr-randr", &args).await.map(drop)
    }

    /// Takes a PNG of the screen. Everyone watching at the same moment shares one.
    pub async fn capture(&self) -> Result<Vec<u8>, ScreenError> {
        let mut captured = self.captured.lock().await;
        if let Some((_, png)) = captured.as_ref().filter(|(taken, _)| taken.elapsed() <= CAPTURE_LIFETIME) {
            return Ok(png.clone());
        }
        let name = self.read().await?.name;
        let png = ask("grim", &["-t", "png", "-l", "1", "-o", &name, "-"]).await?;
        *captured = Some((Instant::now(), png.clone()));
        Ok(png)
    }

    /// Sets the screen up as soon as there is a desktop.
    pub async fn apply_at_startup(&self, screen: &Screen) {
        let mut problem = String::new();
        for _ in 0..ATTEMPTS {
            match self.apply(screen).await {
                Ok(()) => return,
                Err(ScreenError(reason)) => problem = reason,
            }
            sleep(RETRY).await;
        }
        log!("screen settings not applied: {problem}");
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_panel_comes_before_other_outputs() {
        let modes =
            r#"[{"width":480,"height":320,"current":true},{"width":480,"height":320},{"width":320,"height":240}]"#;
        let output = |name: &str, enabled: bool, transform: &str| {
            format!(r#"{{"name":"{name}","enabled":{enabled},"modes":{modes},"transform":"{transform}","scale":1.5}}"#)
        };
        let read = |outputs: &[String]| parse(format!("[{}]", outputs.join(",")).as_bytes());
        let info = read(&[output("HDMI-A-1", true, "normal"), output("SPI-1", true, "flipped-90")]).unwrap();
        assert_eq!((info.name.as_str(), info.current.rotation, info.current.scale), ("SPI-1", 90, 1.5));
        assert_eq!(info.modes, ["480x320", "320x240"]);
        let info = read(&[output("SPI-1", false, "normal"), output("HDMI-A-1", true, "normal")]).unwrap();
        assert_eq!((info.name.as_str(), info.current.rotation), ("HDMI-A-1", 0));
        assert!(read(&[output("SPI-1", false, "normal")]).is_err() && parse(b"oops").is_err());
    }
}
