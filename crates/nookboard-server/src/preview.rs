//! Pictures of unsaved settings for the admin page, drawn by the same code as the Pi's own screen.

use std::collections::BTreeSet;
use std::io;
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::{Arc, Mutex};
use std::time::Duration;

use serde_json::{Value, json};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::process::{Child, ChildStdin, ChildStdout, Command};
use tokio::task::JoinHandle;
use tokio::time::{Instant, sleep, timeout};

use crate::backends::{Backend, Backends, Want, Wanted};
use crate::pages::Item;
use crate::samples::Sample;
use crate::util::{lock, sha256};

const DRAW_TIMEOUT: Duration = Duration::from_secs(10);
/// Without requests for this long, nobody is looking any more.
const IDLE: Duration = Duration::from_secs(30);
/// While someone else is looking at other settings, their plugins would restart with every request.
const HELD: Duration = Duration::from_secs(5);
/// A plugin that just started may not have drawn yet. Until then the page keeps its last picture.
const SETTLE: Duration = Duration::from_secs(2);
/// Pictures of samples to remember. Each has about 20 KB.
const MAX_SAMPLES: usize = 200;

/// What to tell someone when there is no picture.
#[derive(Debug)]
pub struct PictureError(pub &'static str);

/// The program that draws: one line of JSON in, a size and a PNG out.
struct Painter {
    _child: Child, // Ends when this is dropped.
    input: ChildStdin,
    output: ChildStdout,
}

impl Painter {
    fn new(core: &Path) -> io::Result<Self> {
        let mut command = Command::new("/usr/bin/python3");
        command.args(["-B", "-m", "nookboard.native.picture"]).current_dir(core);
        if std::env::var_os("XDG_RUNTIME_DIR").is_none() {
            command.env("XDG_RUNTIME_DIR", format!("/run/user/{}", rustix::process::getuid().as_raw()));
        }
        let mut child = command.stdin(Stdio::piped()).stdout(Stdio::piped()).kill_on_drop(true).spawn()?;
        let (Some(input), Some(output)) = (child.stdin.take(), child.stdout.take()) else {
            unreachable!("both are piped")
        };
        Ok(Self { _child: child, input, output })
    }

    async fn draw(&mut self, request: &str) -> io::Result<Vec<u8>> {
        self.input.write_all(format!("{request}\n").as_bytes()).await?;
        self.input.flush().await?;
        let mut png = vec![0; self.output.read_u32().await? as usize];
        self.output.read_exact(&mut png).await?;
        Ok(png)
    }
}

#[derive(Default)]
struct Drafts {
    wanted: Wanted,
    changed: Option<Instant>,
    asked: Option<Instant>,
    user: Option<String>,
    rest: Option<JoinHandle<()>>,
    /// Oldest first, by what is on them.
    samples: Vec<(String, Arc<Vec<u8>>)>,
}

/// Runs plugins with unsaved settings, next to the ones on the screen, while someone is looking.
pub struct Preview {
    core: PathBuf,
    live: Arc<Backends>,
    backends: Backends,
    drafts: Mutex<Drafts>,
    painter: tokio::sync::Mutex<Option<Painter>>,
}

impl Preview {
    pub fn new(core: &Path, live: Arc<Backends>) -> Arc<Self> {
        Arc::new(Self {
            core: core.into(),
            live,
            backends: Backends::default(),
            drafts: Mutex::default(),
            painter: tokio::sync::Mutex::new(None),
        })
    }

    pub fn open(&self) {
        self.backends.open();
    }

    /// Runs what these settings need. Returns where to find each plugin's backend.
    pub fn follow(
        self: &Arc<Self>,
        user: &str,
        mut wanted: Wanted,
    ) -> Result<impl Fn(&str) -> Arc<Backend> + use<>, PictureError> {
        // A plugin with the same settings as on the screen does not have to run twice.
        wanted.retain(|id, want| match want {
            Want::Run(launch) => self.live.get(id).launch().as_ref() != Some(launch),
            Want::Problem(_) => true,
        });
        let (now, own) = (Instant::now(), wanted.keys().cloned().collect::<BTreeSet<_>>());
        let is_new = {
            let mut drafts = lock(&self.drafts);
            let is_new = wanted != drafts.wanted;
            let is_held = drafts.asked.is_some_and(|asked| now - asked < HELD);
            if is_new && drafts.user.as_deref() != Some(user) && is_held {
                return Err(PictureError("다른 기기에서 미리보기를 쓰고 있습니다"));
            }
            if is_new {
                drafts.wanted = wanted.clone();
                drafts.changed = Some(now);
            }
            (drafts.user, drafts.asked) = (Some(user.into()), Some(now));
            is_new
        };
        if is_new {
            self.backends.reconcile(&wanted);
        }
        self.stay_awake();
        let preview = self.clone();
        Ok(move |id: &str| if own.contains(id) { preview.backends.get(id) } else { preview.live.get(id) })
    }

    /// Whether plugins may have started just now.
    pub fn is_settling(&self) -> bool {
        lock(&self.drafts).changed.is_some_and(|changed| changed.elapsed() < SETTLE)
    }

    fn stay_awake(self: &Arc<Self>) {
        let preview = self.clone();
        let rest = tokio::spawn(async move {
            sleep(IDLE).await;
            lock(&preview.drafts).wanted.clear();
            preview.backends.reconcile(&Wanted::new());
            *preview.painter.lock().await = None;
        });
        if let Some(before) = lock(&self.drafts).rest.replace(rest) {
            before.abort();
        }
    }

    /// Draws a page that no plugin has to run for. The same one is drawn only once.
    pub async fn draw_sample(
        self: &Arc<Self>,
        sample: &Sample,
        width: u32,
        height: u32,
    ) -> Result<Arc<Vec<u8>>, PictureError> {
        let request = json!({"items": sample.items, "width": width, "height": height, "now": sample.now});
        let key = sha256(request.to_string());
        if let Some((_, png)) = lock(&self.drafts).samples.iter().find(|(known, _)| *known == key) {
            return Ok(png.clone());
        }
        self.stay_awake();
        let png = Arc::new(self.ask(&request).await?);
        let samples = &mut lock(&self.drafts).samples;
        if samples.len() >= MAX_SAMPLES {
            samples.remove(0);
        }
        samples.push((key, png.clone()));
        Ok(png)
    }

    pub async fn draw(&self, items: &[Item], width: u32, height: u32) -> Result<Vec<u8>, PictureError> {
        self.ask(&json!({"items": items, "width": width, "height": height})).await
    }

    async fn ask(&self, request: &Value) -> Result<Vec<u8>, PictureError> {
        let mut painter = self.painter.lock().await;
        // Out of its place while it draws: the rest of an interrupted answer must not become the next one.
        let draw = async {
            let mut busy = match painter.take() {
                Some(painter) => painter,
                None => Painter::new(&self.core)?,
            };
            let png = busy.draw(&request.to_string()).await?;
            *painter = Some(busy);
            Ok::<_, io::Error>(png)
        };
        let done = timeout(DRAW_TIMEOUT, draw).await.map_err(io::Error::from).flatten();
        done.map_err(|_| PictureError("미리보기를 그릴 수 없습니다. Pi에 화면용 패키지와 글꼴이 있는지 확인하세요"))
    }

    pub async fn close(&self) {
        if let Some(rest) = lock(&self.drafts).rest.take() {
            rest.abort();
        }
        *self.painter.lock().await = None;
        self.backends.close().await;
    }
}
