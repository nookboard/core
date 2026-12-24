//! Five-point calibration for the resistive SPI panel, in normalized coordinates.

use std::fs;
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::{Arc, Mutex};
use std::time::Duration;

use serde::Serialize;
use serde_json::Value;
use tokio::io::{AsyncBufReadExt, BufReader};
use tokio::process::Command;
use tokio::task::JoinHandle;
use tokio::time::timeout;

use super::command::run;
use super::screen::{ScreenControl, ScreenInfo};
use crate::files::write_private;
use crate::util::lock;

/// The same as in `nookboard/native/calibrate.py`, which shows these targets.
const DEVICE: &str = "ADS7846 Touchscreen";
const TARGETS: [Point; 5] = [[0.12, 0.15], [0.88, 0.15], [0.88, 0.85], [0.12, 0.85], [0.5, 0.5]];
const BEGIN: &str = "<!-- Nookboard ADS7846 -->";
const END: &str = "<!-- /Nookboard ADS7846 -->";
const EMPTY: &str = "<labwc_config>\n</labwc_config>\n";
const TIMEOUT: Duration = Duration::from_secs(120);

type Point = [f64; 2];
/// Turns (x, y) into (ax + by + c, dx + ey + f).
type Matrix = [f64; 6];

/// What to tell someone whose panel was not calibrated.
#[derive(Debug)]
pub struct CalibrationError(pub String);

type Done<T> = Result<T, CalibrationError>;

fn refused<T>(reason: &str) -> Done<T> {
    Err(CalibrationError(reason.into()))
}

/// Least-squares affine map. Subtracts the means to solve two 2x2 systems.
fn fit(points: &[Point]) -> Done<Matrix> {
    let bad = || refused("누른 위치가 불규칙합니다. 표시한 점의 가운데를 다시 눌러 주세요.");
    if points.len() != TARGETS.len() || points.iter().flatten().any(|v| !(0.0..=1.0).contains(v)) {
        return bad();
    }
    let mean = |axis: usize| points.iter().map(|point| point[axis]).sum::<f64>() / points.len() as f64;
    let (mx, my) = (mean(0), mean(1));
    let sum = |term: &dyn Fn(f64, f64, usize) -> f64| -> f64 {
        points.iter().enumerate().map(|(index, [x, y])| term(x - mx, y - my, index)).sum()
    };
    let (xx, yy, xy) = (sum(&|x, _, _| x * x), sum(&|_, y, _| y * y), sum(&|x, y, _| x * y));
    let det = xx * yy - xy * xy;
    if det < 0.02 {
        return bad();
    }
    let solve = |axis: usize| {
        let (vx, vy) = (sum(&|x, _, i| x * TARGETS[i][axis]), sum(&|_, y, i| y * TARGETS[i][axis]));
        let (a, b) = ((yy * vx - xy * vy) / det, (xx * vy - xy * vx) / det);
        let size = a.hypot(b);
        (size > 0.65 && size < 1.7).then_some([a, b, 0.5 - a * mx - b * my])
    };
    let (Some([a, b, c]), Some([d, e, f])) = (solve(0), solve(1)) else { return bad() };
    let is_off = |([u, v], [x, y]): (&Point, &Point)| (a * u + b * v + c - x).hypot(d * u + e * v + f - y) > 0.055;
    if points.iter().zip(&TARGETS).any(is_off) { bad() } else { Ok([a, b, c, d, e, f]) }
}

/// Undoes the desktop rotation of our targets. wlroots rotates mapped touches itself.
fn panel_matrix(matrix: Matrix, rotation: u16) -> Matrix {
    // Each time the inverse of wlroots' (x, y) -> (1-y, x).
    (0..rotation / 90).fold(matrix, |[a, b, c, d, e, f], _| [d, e, f, -a, -b, 1.0 - c])
}

/// The process of the desktop, which may have been started before anyone could be told its id.
fn compositor() -> Done<String> {
    let me = rustix::process::getuid().as_raw();
    let entries = fs::read_dir("/proc").into_iter().flatten().flatten();
    let labwc = entries.filter_map(|entry| {
        let pid = entry.file_name().into_string().ok().filter(|name| name.bytes().all(|b| b.is_ascii_digit()))?;
        let is_mine = entry.metadata().ok()?.uid() == me;
        let is_labwc = fs::read_to_string(entry.path().join("comm")).ok()?.trim() == "labwc";
        let args = fs::read(entry.path().join("cmdline")).ok()?;
        (is_mine && is_labwc).then(|| (pid, args.split(|b| *b == 0).map(<[u8]>::to_vec).collect::<Vec<_>>()))
    });
    let found: Vec<_> = labwc.collect();
    let has = |args: &[Vec<u8>], options: &[&str]| args.iter().any(|arg| options.iter().any(|o| o.as_bytes() == arg));
    match found.as_slice() {
        [(pid, args)] if has(args, &["-m", "--merge-config"]) => {
            if has(args, &["-c", "-C", "--config", "--config-dir"]) {
                return refused("사용자 지정 labwc 설정 경로는 지원하지 않습니다.");
            }
            Ok(pid.clone())
        }
        _ => refused("기본 Raspberry Pi OS 데스크톱(labwc -m)에서 사용할 수 있습니다."),
    }
}

/// Where labwc keeps its settings.
fn settings() -> PathBuf {
    let config = std::env::var_os("XDG_CONFIG_HOME").filter(|path| !path.is_empty()).map(PathBuf::from);
    config.unwrap_or_else(|| std::env::home_dir().unwrap_or_default().join(".config")).join("labwc/rc.xml")
}

fn is_panel(output: &str) -> bool {
    output.strip_prefix("SPI-").is_some_and(|n| !n.is_empty() && n.bytes().all(|b| b.is_ascii_digit()))
}

/// The name of the outermost element, if this is XML.
fn root_of(text: &str) -> Option<String> {
    let options = roxmltree::ParsingOptions { allow_dtd: true, ..Default::default() };
    let document = roxmltree::Document::parse_with_options(text, options).ok()?;
    Some(document.root_element().tag_name().name().to_owned())
}

/// Preserves other settings, whitespace and comments byte for byte. None means that no file is needed.
fn edited(original: Option<&str>, change: Option<(&str, Matrix)>) -> Done<Option<String>> {
    let invalid = || refused("기존 labwc 터치 설정과 충돌합니다. rc.xml을 확인하세요.");
    let mut text = original.unwrap_or(EMPTY).to_owned();
    if text.contains(BEGIN) || text.contains(END) {
        if text.matches(BEGIN).count() != 1 || text.matches(END).count() != 1 {
            return invalid();
        }
        let (Some(start), Some(end)) = (text.find(BEGIN), text.find(END)) else { return invalid() };
        if start > end {
            return invalid();
        }
        let rest = &text[end + END.len()..];
        text = format!("{}{}", &text[..start], rest.strip_prefix('\n').unwrap_or(rest));
    }
    let Some(tag) = root_of(&text).filter(|tag| ["labwc_config", "openbox_config"].contains(&tag.as_str())) else {
        return invalid();
    };
    let Some(end) = text.rfind(&format!("</{tag}>")) else { return invalid() };
    let Some((output, matrix)) = change else { return Ok((text != EMPTY).then_some(text)) };
    if text.contains(DEVICE) || !is_panel(output) {
        return invalid();
    }
    let values = matrix.map(|value| format!("{value:.7}")).join(" ");
    let block = format!(
        "{BEGIN}\n<touch deviceName=\"{DEVICE}\" mapToOutput=\"{output}\" mouseEmulation=\"no\" />\n\
         <libinput><device category=\"{DEVICE}\"><calibrationMatrix>{values}</calibrationMatrix>\
         </device></libinput>\n{END}\n"
    );
    text.insert_str(end, &block);
    if root_of(&text).is_none() { invalid() } else { Ok(Some(text)) }
}

fn write(path: &Path, text: Option<&str>) -> Done<()> {
    let done = match text {
        Some(text) => write_private(path, text),
        None if path.exists() => fs::remove_file(path),
        None => Ok(()),
    };
    done.or_else(|_| refused("labwc 설정을 저장할 수 없습니다."))
}

/// Writes the settings and has the desktop read them, or puts back the ones before.
async fn apply(path: &Path, change: Option<(&str, Matrix)>, pid: &str) -> Done<()> {
    if path.is_symlink() {
        return refused("연결된 rc.xml은 자동으로 변경하지 않습니다.");
    }
    let original = if path.exists() {
        Some(fs::read_to_string(path).or_else(|_| refused("labwc 설정을 저장할 수 없습니다."))?)
    } else {
        None
    };
    let has_ours = original.as_ref().is_some_and(|text| text.contains(BEGIN));
    if change.is_none() && !has_ours {
        return Ok(());
    }
    let result = edited(original.as_deref(), change)?;
    let backup = path.with_file_name("rc.xml.before-nookboard");
    if original.is_some() && !has_ours && !backup.exists() {
        write(&backup, original.as_deref())?;
    }
    write(path, result.as_deref())?;
    if run(Command::new("labwc").arg("-r").env("LABWC_PID", pid), Duration::from_secs(5)).await.is_err() {
        write(path, original.as_deref())?;
        return refused("화면 설정을 다시 불러오지 못해 이전 설정으로 되돌렸습니다.");
    }
    Ok(())
}

#[derive(Default)]
struct Session {
    /// Shows the targets and collects the taps.
    task: Option<JoinHandle<()>>,
    screen: Option<ScreenInfo>,
    matrix: Option<Matrix>,
    step: usize,
    message: String,
}

#[derive(Debug, Serialize)]
pub struct CalibrationStatus {
    running: bool,
    step: usize,
    ready: bool,
    message: String,
    saved: bool,
}

/// One bounded screen session. Only the local helper can provide samples.
pub struct Calibration {
    core: PathBuf,
    screen: Arc<ScreenControl>,
    session: Arc<Mutex<Session>>,
}

impl Calibration {
    pub fn new(core: &Path, screen: Arc<ScreenControl>) -> Self {
        Self { core: core.into(), screen, session: Arc::default() }
    }

    pub fn status(&self) -> CalibrationStatus {
        let path = settings();
        let is_saved = !path.is_symlink()
            && fs::read(&path).is_ok_and(|data| data.windows(BEGIN.len()).any(|part| part == BEGIN.as_bytes()));
        let session = lock(&self.session);
        CalibrationStatus {
            running: session.task.is_some(),
            step: session.step,
            ready: session.matrix.is_some(),
            message: session.message.clone(),
            saved: is_saved,
        }
    }

    pub async fn cancel(&self) {
        let session = std::mem::take(&mut *lock(&self.session));
        if let Some(task) = session.task {
            task.abort();
            let _ = task.await;
        }
    }

    pub async fn start(&self) -> Done<()> {
        {
            let session = lock(&self.session);
            if session.task.is_some() || session.matrix.is_some() {
                return refused("진행 중인 보정을 먼저 완료하거나 취소하세요.");
            }
        }
        let screen = self.screen.read().await.map_err(|error| CalibrationError(error.0))?;
        if !is_panel(&screen.name) {
            return refused("SPI LCD가 켜져 있는지 확인하세요.");
        }
        compositor()?;
        let mut session = lock(&self.session);
        *session = Session { screen: Some(screen.clone()), ..Session::default() };
        let (core, shared) = (self.core.clone(), self.session.clone());
        session.task = Some(tokio::spawn(async move {
            let measured = timeout(TIMEOUT, measure(&core, &screen, &shared)).await;
            let mut session = lock(&shared);
            session.task = None;
            match measured {
                Ok(Ok(matrix)) => session.matrix = Some(matrix),
                Ok(Err(error)) => session.message = error.0,
                Err(_) => session.message = "시간이 지나 보정을 취소했습니다.".into(),
            }
        }));
        Ok(())
    }

    /// Applies what was measured, or removes what was applied before.
    pub async fn save(&self, reset: bool) -> Done<()> {
        let (matrix, screen) = {
            let session = lock(&self.session);
            if session.task.is_some() || (!reset && session.matrix.is_none()) {
                return refused("먼저 다섯 점을 눌러 보정을 마치세요.");
            }
            (session.matrix, session.screen.clone())
        };
        let change = match (matrix, screen.as_ref()) {
            (Some(matrix), Some(screen)) if !reset => {
                let now = self.screen.read().await.map_err(|error| CalibrationError(error.0))?;
                if now != *screen {
                    return refused("화면 설정이 바뀌었습니다. 다시 보정하세요.");
                }
                Some((screen.name.as_str(), matrix))
            }
            _ => None,
        };
        apply(&settings(), change, &compositor()?).await?;
        let mut session = lock(&self.session);
        session.matrix = None;
        let message = if reset {
            "보정 설정을 제거했습니다."
        } else {
            "보정을 적용했습니다. Pi에서 터치를 확인하세요."
        };
        session.message = message.into();
        Ok(())
    }
}

/// Shows the targets on the panel and calculates the correction from the taps.
async fn measure(core: &Path, screen: &ScreenInfo, session: &Mutex<Session>) -> Done<Matrix> {
    let unreadable = "터치 입력을 읽지 못했습니다.";
    let mut command = Command::new("/usr/bin/python3");
    command.args(["-u", "-B", "-m", "nookboard.native.calibrate", &screen.name]).current_dir(core);
    for (name, usual) in [
        ("WAYLAND_DISPLAY", "wayland-0".into()),
        ("XDG_RUNTIME_DIR", format!("/run/user/{}", rustix::process::getuid().as_raw())),
    ] {
        if std::env::var_os(name).is_none() {
            command.env(name, usual);
        }
    }
    let child = command.stdin(Stdio::null()).stdout(Stdio::piped()).kill_on_drop(true).spawn();
    let mut child = child.or_else(|_| refused(unreadable))?;
    let mut lines = BufReader::new(child.stdout.take().expect("it is piped")).lines();
    let mut points: Vec<Point> = Vec::new();
    while let Some(line) = lines.next_line().await.or_else(|_| refused(unreadable))? {
        match serde_json::from_str(&line) {
            Ok(Value::String(problem)) => return Err(CalibrationError(problem)),
            Ok(sample) => points.push(serde_json::from_value(sample).or_else(|_| refused(unreadable))?),
            Err(_) => return refused(unreadable),
        }
        lock(session).step = points.len();
    }
    if !child.wait().await.is_ok_and(|status| status.success()) {
        return refused("보정 화면을 열지 못했습니다. Pi 데스크톱을 확인하세요.");
    }
    Ok(panel_matrix(fit(&points)?, screen.current.rotation))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn turned(matrix: Matrix, [x, y]: Point) -> Point {
        let [a, b, c, d, e, f] = matrix;
        [a * x + b * y + c, d * x + e * y + f]
    }

    fn is_close(a: Point, b: Point) -> bool {
        a.iter().zip(b).all(|(a, b)| (a - b).abs() < 1e-9)
    }

    #[test]
    fn finds_turned_and_shifted_panels() {
        // What the panel reports when its axes are swapped and one is reversed, with an offset.
        for raw in [|[x, y]: Point| [x * 0.9 + 0.04, y * 0.8 + 0.1], |[x, y]: Point| [0.95 - y * 0.9, x * 0.9 + 0.03]] {
            let matrix = fit(&TARGETS.map(raw)).unwrap();
            assert!(TARGETS.iter().all(|target| is_close(turned(matrix, raw(*target)), *target)));
        }
    }

    #[test]
    fn refuses_careless_taps() {
        let mut careless = TARGETS;
        careless[4] = [0.7, 0.3];
        for points in [vec![], TARGETS[..4].to_vec(), vec![[0.5, 0.5]; 5], careless.to_vec(), vec![[2.0, 0.0]; 5]] {
            assert!(fit(&points).is_err(), "{points:?}");
        }
    }

    #[test]
    fn the_desktop_adds_its_rotation_once() {
        let same: Matrix = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0];
        for rotation in [0, 90, 180, 270] {
            let matrix = panel_matrix(same, rotation);
            for point in TARGETS {
                // wlroots turns every touch by (x, y) -> (1-y, x) for each quarter.
                let shown = (0..rotation / 90).fold(turned(matrix, point), |[x, y], _| [1.0 - y, x]);
                assert!(is_close(shown, point), "{rotation}");
            }
        }
    }

    #[test]
    fn keeps_everything_else_in_the_file() {
        let own =
            "<?xml version=\"1.0\"?>\n<labwc_config>\n  <!-- mine -->\n  <core><gap>3</gap></core>\n</labwc_config>\n";
        let change = Some(("SPI-1", [1.0, 0.0, 0.0, 0.0, 1.0, 0.5]));
        let first = edited(Some(own), change).unwrap().unwrap();
        assert!(first.contains("<calibrationMatrix>1.0000000 0.0000000 0.0000000 0.0000000 1.0000000 0.5000000<"));
        let second = edited(Some(&first), Some(("SPI-2", [0.9; 6]))).unwrap().unwrap();
        assert!(second.contains("SPI-2") && !second.contains("SPI-1") && second.matches(BEGIN).count() == 1);
        assert_eq!(edited(Some(&second), None).unwrap().as_deref(), Some(own));
        let made = edited(None, change).unwrap().unwrap();
        assert_eq!(edited(Some(&made), None).unwrap(), None);
    }

    #[test]
    fn leaves_strange_files_alone() {
        let change = Some(("SPI-1", [1.0; 6]));
        let foreign = format!("<labwc_config><touch deviceName=\"{DEVICE}\"/></labwc_config>");
        let half = format!("<labwc_config>{BEGIN}</labwc_config>");
        for text in
            ["", "oops", "<other></other>", "<labwc_config/>", "<labwc_config><a></labwc_config>", &foreign, &half]
        {
            assert!(edited(Some(text), change).is_err(), "{text}");
        }
        assert!(edited(None, Some(("HDMI-A-1", [1.0; 6]))).is_err());
    }

    /// The program that shows the targets has a list of its own.
    #[test]
    fn the_same_targets_as_in_python() {
        let file = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../nookboard/native/calibrate.py");
        let text = fs::read_to_string(file).unwrap();
        let points = TARGETS.map(|[x, y]| {
            format!("({}, {})", x.to_string().trim_start_matches('0'), y.to_string().trim_start_matches('0'))
        });
        assert!(text.contains(&format!("TARGETS = ({})", points.join(", "))));
        assert!(text.contains(&format!("DEVICE = \"{DEVICE}\"")));
    }
}
