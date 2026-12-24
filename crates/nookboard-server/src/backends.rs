//! Plugin backends: one sandboxed process per plugin, kept running while a widget needs it.

use std::collections::{BTreeMap, BTreeSet};
use std::io;
use std::os::unix::process::ExitStatusExt;
use std::process::ExitStatus;
use std::sync::{Arc, Mutex};
use std::time::Duration;

use serde::{Deserialize, Serialize};
use serde_json::Value;
use serde_json::value::RawValue;
use tokio::io::{AsyncBufReadExt, AsyncRead, AsyncWriteExt, BufReader};
use tokio::process::{Child, ChildStderr, ChildStdin, ChildStdout};
use tokio::task::JoinHandle;
use tokio::time::{Instant, sleep, timeout};
use tokio_util::sync::CancellationToken;

use crate::log;
use crate::platform::sandbox::{Launch, spawn};
use crate::util::lock;
use crate::zones;

const MAX_LINE: usize = 64 << 10;
const MAX_LOGGED: usize = 500;
const STOP_TIMEOUT: Duration = Duration::from_secs(3);
const FIRST_RETRY: Duration = Duration::from_secs(1);
const LAST_RETRY: Duration = Duration::from_secs(300);
/// A backend that ran this long was working, so its next failure is treated as a new one.
const STABLE_AFTER: Duration = Duration::from_secs(60);
/// For programs that find the choices of a setting. Someone is waiting for these.
const CHOICES_TIMEOUT: Duration = Duration::from_secs(15);
const MAX_CHOICES: usize = 10_000;

/// How long to wait before the next attempt.
struct Retry(Duration);

impl Retry {
    fn after(&mut self, ran: Duration) -> Duration {
        if ran >= STABLE_AFTER {
            self.0 = FIRST_RETRY;
        }
        let wait = self.0;
        self.0 = (wait * 2).min(LAST_RETRY);
        wait
    }
}

#[derive(Debug, PartialEq)]
enum Line {
    Text(Vec<u8>),
    TooLong,
    End,
}

/// Reads lines, but never keeps one that is too long.
struct Lines<R> {
    reader: BufReader<R>,
    is_skipping: bool,
}

impl<R: AsyncRead + Unpin> Lines<R> {
    fn new(from: R) -> Self {
        Self { reader: BufReader::new(from), is_skipping: false }
    }

    /// The next line. Of one that is too long, the rest is left out the next time.
    async fn next(&mut self) -> Line {
        let mut line = Vec::new();
        loop {
            let found = match self.reader.fill_buf().await {
                Ok(found) if !found.is_empty() => found,
                _ if line.is_empty() => return Line::End,
                _ => return Line::Text(line),
            };
            let end = found.iter().position(|byte| *byte == b'\n').map(|index| index + 1);
            let size = end.unwrap_or(found.len());
            let is_too_long = !self.is_skipping && line.len() + size > MAX_LINE;
            if !self.is_skipping && !is_too_long {
                line.extend_from_slice(&found[..size]);
            }
            self.reader.consume(size);
            if is_too_long {
                self.is_skipping = end.is_none();
                return Line::TooLong;
            }
            match end {
                Some(_) if self.is_skipping => self.is_skipping = false,
                Some(_) => return Line::Text(line),
                None => {}
            }
        }
    }

    /// Reads to the end, so that the other side never waits for a full pipe.
    async fn discard(&mut self) {
        while let Ok(found) = self.reader.fill_buf().await {
            let size = found.len();
            if size == 0 {
                return;
            }
            self.reader.consume(size);
        }
    }
}

fn log_line(plugin: &str, line: &[u8]) {
    let text = String::from_utf8_lossy(line);
    log!("backend {plugin}: {}", text.trim_end().chars().take(MAX_LOGGED).collect::<String>());
}

async fn log_lines(plugin: String, from: ChildStderr) {
    let mut lines = Lines::new(from);
    loop {
        match lines.next().await {
            Line::Text(line) => log_line(&plugin, &line),
            Line::TooLong => {}
            Line::End => return,
        }
    }
}

/// A running process of a plugin.
struct Process {
    child: Child,
    input: ChildStdin,
    output: Lines<ChildStdout>,
    errors: JoinHandle<()>,
}

impl Process {
    fn new(plugin: &str, launch: &Launch) -> io::Result<Self> {
        let mut child = spawn(launch)?;
        let pipes = (child.stdin.take(), child.stdout.take(), child.stderr.take());
        let (Some(input), Some(output), Some(errors)) = pipes else { unreachable!("all three are piped") };
        let errors = tokio::spawn(log_lines(plugin.into(), errors));
        Ok(Self { child, input, output: Lines::new(output), errors })
    }

    /// Sends the first line, and never finishes, so that reading can go on at the same time.
    async fn feed(input: &mut ChildStdin, start: &str) -> std::convert::Infallible {
        // A backend that does not want to know simply ends.
        let _ = input.write_all(format!("{start}\n").as_bytes()).await;
        let _ = input.flush().await;
        std::future::pending().await
    }

    /// Closing its input asks the process to finish. Keep reading, or it could block on a full pipe.
    async fn stop(mut self) -> io::Result<ExitStatus> {
        drop(self.input);
        let (child, output) = (&mut self.child, &mut self.output);
        let ended = timeout(STOP_TIMEOUT, async { tokio::join!(child.wait(), output.discard()).0 }).await;
        let status = match ended {
            Ok(status) => status,
            Err(_) => {
                let _ = self.child.start_kill();
                tokio::join!(self.child.wait(), self.output.discard()).0
            }
        };
        let _ = self.errors.await;
        status
    }
}

/// What a widget shows: a checked view, ready to be sent on.
pub type View = Arc<RawValue>;

/// Takes a message apart. None if the core does not know it.
fn read_message(line: &[u8]) -> Option<(String, Value)> {
    let message: Value = serde_json::from_slice(line).ok()?;
    Some((message.get("type")?.as_str()?.to_owned(), message))
}

#[derive(Default)]
struct Shown {
    status: Status,
    error: Option<String>,
    /// By the widget's place in the start message.
    views: BTreeMap<usize, View>,
    launch: Option<Arc<Launch>>,
    /// Ends the current run. What a cancelled run still says is ignored.
    run: CancellationToken,
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Status {
    #[default]
    Stopped,
    Setup,
    Starting,
    Running,
    Error,
}

/// One plugin's backend: its process, and the last thing it said.
pub struct Backend {
    id: String,
    shown: Mutex<Shown>,
    /// Held as long as a process exists, so a replacement waits for the old one to end.
    alone: tokio::sync::Mutex<()>,
}

impl Backend {
    fn new(id: &str) -> Self {
        Self { id: id.into(), shown: Mutex::default(), alone: tokio::sync::Mutex::new(()) }
    }

    pub fn status(&self) -> (Status, Option<String>) {
        let shown = lock(&self.shown);
        (shown.status, shown.error.clone())
    }

    pub fn view(&self, index: usize) -> Option<View> {
        lock(&self.shown).views.get(&index).cloned()
    }

    pub fn launch(&self) -> Option<Arc<Launch>> {
        lock(&self.shown).launch.clone()
    }

    fn start(self: &Arc<Self>, launch: Arc<Launch>) -> JoinHandle<()> {
        let mut shown = lock(&self.shown);
        shown.run.cancel();
        shown.run = CancellationToken::new();
        if shown.launch.as_ref() != Some(&launch) {
            // The widgets may be others now, so their old views could end up in the wrong places.
            shown.launch = Some(launch.clone());
            shown.views.clear();
        }
        (shown.status, shown.error) = (Status::Starting, None);
        tokio::spawn(self.clone().keep_running(launch, shown.run.clone()))
    }

    /// Stops for good, or until the problem with its settings is solved.
    fn stop(&self, problem: Option<String>) {
        let mut shown = lock(&self.shown);
        shown.run.cancel();
        let status = if problem.is_some() { Status::Setup } else { Status::Stopped };
        *shown = Shown { status, error: problem, run: shown.run.clone(), ..Shown::default() };
    }

    /// Notes what a run says, unless it is over.
    fn change(&self, run: &CancellationToken, change: impl FnOnce(&mut Shown)) {
        let mut shown = lock(&self.shown);
        if !run.is_cancelled() {
            change(&mut shown);
        }
    }

    fn fail(&self, run: &CancellationToken, problem: String) {
        self.change(run, |shown| (shown.status, shown.error) = (Status::Error, Some(problem)));
    }

    async fn keep_running(self: Arc<Self>, launch: Arc<Launch>, run: CancellationToken) {
        let _alone = tokio::select! {
            biased;
            () = run.cancelled() => return,
            alone = self.alone.lock() => alone,
        };
        let mut retry = Retry(FIRST_RETRY);
        loop {
            let began = Instant::now();
            let Some(problem) = self.run_once(&launch, &run).await else { return };
            let wait = retry.after(began.elapsed());
            log!("backend {}: {problem}; next try in {} s", self.id, wait.as_secs());
            // Stays an error until the next attempt says something, so widgets do not flicker.
            self.fail(&run, problem);
            tokio::select! {
                biased;
                () = run.cancelled() => return,
                () = sleep(wait) => {}
            }
        }
    }

    /// Runs the process until it ends, and returns why it did. None if it was asked to end.
    async fn run_once(&self, launch: &Launch, run: &CancellationToken) -> Option<String> {
        let mut process = match Process::new(&self.id, launch) {
            Ok(process) => process,
            Err(error) if error.kind() == io::ErrorKind::NotFound => {
                return Some("bubblewrap이 필요합니다. Pi에서 sudo apt install bubblewrap을 실행하세요".into());
            }
            Err(error) => return Some(format!("백엔드를 실행할 수 없습니다: {error}")),
        };
        let problem = tokio::select! {
            biased;
            () = run.cancelled() => None,
            problem = self.listen(&mut process.output, launch, run) => problem,
            never = Process::feed(&mut process.input, &launch.start) => match never {},
        };
        let status = process.stop().await;
        if run.is_cancelled() {
            return None;
        }
        Some(problem.unwrap_or_else(|| {
            let code = status.map_or(-1, |status| status.code().unwrap_or_else(|| -status.signal().unwrap_or(1)));
            format!("백엔드가 종료되었습니다 (코드 {code})")
        }))
    }

    async fn listen(&self, from: &mut Lines<ChildStdout>, launch: &Launch, run: &CancellationToken) -> Option<String> {
        loop {
            match from.next().await {
                Line::Text(line) => self.receive(&line, launch, run),
                Line::TooLong => return Some(format!("백엔드가 {}KB보다 긴 메시지를 보냈습니다", MAX_LINE >> 10)),
                Line::End => return None,
            }
        }
    }

    fn receive(&self, line: &[u8], launch: &Launch, run: &CancellationToken) {
        let message = read_message(line);
        match message.as_ref().map(|(kind, message)| (kind.as_str(), message)) {
            Some(("view", message)) if message.get("view").is_some() && message["widget"].is_i64() => {
                match show(&message["widget"], &message["view"], launch) {
                    // Keep a view if it is valid. Otherwise the last valid one stays.
                    Ok((index, view)) => self.change(run, |shown| {
                        shown.views.insert(index, view);
                        (shown.status, shown.error) = (Status::Running, None);
                    }),
                    Err(problem) => self.fail(run, problem),
                }
            }
            Some(("error", message)) if message["message"].is_string() => {
                self.fail(run, message["message"].as_str().unwrap_or_default().into());
            }
            _ => log_line(&self.id, line),
        }
    }
}

/// Checks a view, and that there is a widget for it.
fn show(index: &Value, view: &Value, launch: &Launch) -> Result<(usize, View), String> {
    let place = index.as_u64().map(|index| index as usize).filter(|index| *index < launch.views);
    let place = place.ok_or_else(|| format!("{index}번 위젯은 화면에 없습니다"))?;
    let node = nookboard_view::check_view(view, &zones::is_known)
        .map_err(|problem| format!("화면 형식이 잘못되었습니다: {problem}"))?;
    let raw = serde_json::value::to_raw_value(&node).map_err(|error| error.to_string())?;
    Ok((place, Arc::from(raw)))
}

/// What to tell someone when the choices of a setting could not be found.
#[derive(Debug)]
pub struct ChoicesError(pub String);

/// One line of a program that finds choices, and the same as an entry of a .json file with choices.
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Choice {
    r#const: String,
    title: String,
    #[serde(default)]
    description: String,
}

/// Runs a program of a plugin once, in the same sandbox as its backend, and returns the choices it prints.
pub async fn find_choices(plugin: &str, launch: &Launch) -> Result<Vec<Choice>, ChoicesError> {
    let mut process = Process::new(plugin, launch).map_err(|error| {
        log!("choices of {plugin}: {error}");
        ChoicesError("선택지를 찾는 프로그램을 실행할 수 없습니다".into())
    })?;
    let (input, output, child) = (&mut process.input, &mut process.output, &mut process.child);
    let find = async {
        let found = read_choices(plugin, output).await?;
        let status = child.wait().await.map_err(|error| ChoicesError(error.to_string()))?;
        Ok((found, status))
    };
    let found = tokio::select! {
        found = timeout(CHOICES_TIMEOUT, find) => found,
        never = Process::feed(input, &launch.start) => match never {},
    };
    let _ = process.stop().await;
    let (found, status) = found.map_err(|_| ChoicesError("선택지를 찾는 데 너무 오래 걸립니다".into()))??;
    if !status.success() {
        // A part of the choices would look like all of them.
        return Err(ChoicesError("선택지를 찾지 못했습니다. 서버 로그를 확인하세요".into()));
    }
    Ok(found)
}

async fn read_choices(plugin: &str, from: &mut Lines<ChildStdout>) -> Result<Vec<Choice>, ChoicesError> {
    let mut found = Vec::new();
    loop {
        let line = match from.next().await {
            Line::Text(line) => line,
            Line::TooLong => return Err(ChoicesError(format!("선택지 하나가 {}KB보다 깁니다", MAX_LINE >> 10))),
            Line::End => return Ok(found),
        };
        match read_message(&line) {
            Some((kind, Value::Object(mut message))) if kind == "choice" => {
                message.shift_remove("type");
                let choice = serde_json::from_value(Value::Object(message));
                found.push(choice.map_err(|_| ChoicesError("선택지의 형식이 잘못되었습니다".into()))?);
                if found.len() > MAX_CHOICES {
                    return Err(ChoicesError(format!("선택지가 {MAX_CHOICES}개보다 많습니다")));
                }
            }
            Some((kind, message)) if kind == "error" && message["message"].is_string() => {
                return Err(ChoicesError(message["message"].as_str().unwrap_or_default().into()));
            }
            _ => log_line(plugin, &line),
        }
    }
}

/// How to run a backend, or what keeps it from running.
#[derive(Clone, PartialEq)]
pub enum Want {
    Run(Arc<Launch>),
    Problem(String),
}

pub type Wanted = BTreeMap<String, Want>;

#[derive(Default)]
struct Group {
    backends: BTreeMap<String, Arc<Backend>>,
    tasks: Vec<JoinHandle<()>>,
    is_open: bool,
}

/// All backends. Nothing runs before open() or after close().
#[derive(Default)]
pub struct Backends(Mutex<Group>);

impl Backends {
    pub fn get(&self, id: &str) -> Arc<Backend> {
        let mut group = lock(&self.0);
        group.backends.entry(id.into()).or_insert_with(|| Arc::new(Backend::new(id))).clone()
    }

    pub fn open(&self) {
        lock(&self.0).is_open = true;
    }

    /// Runs exactly the wanted backends. Returns at once: processes end and start in the background.
    pub fn reconcile(&self, wanted: &Wanted) {
        if !lock(&self.0).is_open {
            return;
        }
        let known: BTreeSet<String> = lock(&self.0).backends.keys().chain(wanted.keys()).cloned().collect();
        for id in known {
            let backend = self.get(&id);
            match wanted.get(&id) {
                Some(Want::Run(launch)) if backend.launch().as_ref() == Some(launch) => {}
                Some(Want::Run(launch)) => self.start(&backend, launch.clone()),
                Some(Want::Problem(problem)) => backend.stop(Some(problem.clone())),
                None => backend.stop(None),
            }
        }
    }

    fn start(&self, backend: &Arc<Backend>, launch: Arc<Launch>) {
        let task = backend.start(launch);
        let mut group = lock(&self.0);
        group.tasks.retain(|task| !task.is_finished());
        group.tasks.push(task);
    }

    /// Restarts the backends that use the network. Their last views stay until there are new ones.
    pub fn fetch_again(&self) {
        let backends: Vec<_> = lock(&self.0).backends.values().cloned().collect();
        for backend in backends {
            if let Some(launch) = backend.launch().filter(|launch| launch.permissions.network) {
                self.start(&backend, launch);
            }
        }
    }

    /// Stops everything and waits for it: a restart replaces this process without ending its children.
    pub async fn close(&self) {
        self.reconcile(&Wanted::new());
        let tasks = {
            let mut group = lock(&self.0);
            group.is_open = false;
            std::mem::take(&mut group.tasks)
        };
        for task in tasks {
            let _ = task.await;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn waits_longer_after_every_failure_but_not_after_a_good_run() {
        let mut retry = Retry(FIRST_RETRY);
        let mut waits: Vec<u64> = (0..10).map(|_| retry.after(Duration::ZERO).as_secs()).collect();
        waits.push(retry.after(STABLE_AFTER).as_secs());
        waits.push(retry.after(Duration::ZERO).as_secs());
        assert_eq!(waits, [1, 2, 4, 8, 16, 32, 64, 128, 256, 300, 1, 2]);
    }

    #[tokio::test]
    async fn long_lines_are_left_out() {
        let long = "x".repeat(MAX_LINE * 3);
        let fits = "y".repeat(MAX_LINE - 1);
        let text = format!("a\n{long}\nb\n\n{fits}\nend");
        let mut lines = Lines::new(text.as_bytes());
        let mut found = Vec::new();
        loop {
            match lines.next().await {
                Line::End => break,
                line => found.push(line),
            }
        }
        let text = |text: &str| Line::Text(text.into());
        assert_eq!(
            found,
            [text("a\n"), Line::TooLong, text("b\n"), text("\n"), text(&format!("{fits}\n")), text("end")]
        );
    }
}
