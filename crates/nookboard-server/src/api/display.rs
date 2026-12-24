//! What the Pi's screen shows, and pairing new devices.

use std::time::Instant;

use axum::extract::State;
use axum::http::{StatusCode, header};
use axum::response::IntoResponse;
use base64::{Engine, engine::general_purpose::STANDARD};
use qrcodegen::{QrCode, QrCodeEcc};
use serde::Deserialize;
use serde_json::{Value, json};

use super::{Answer, Ask, Body, COOKIE, DONE, Done, Json, Refusal, Shared, flag, text};
use crate::access::{CODE_LIFETIME, lan_address};
use crate::app::App;
use crate::pages::{self, Item};
use crate::util::lock;

const COOKIE_LIFETIME: u32 = 365 * 86400;

#[derive(Deserialize)]
pub struct Question {
    page: Option<i64>,
    #[serde(default, deserialize_with = "flag")]
    dark: bool,
}

#[derive(serde::Serialize)]
struct Board<'a> {
    boot: &'a str,
    r#loop: bool,
    night: &'a crate::config::Night,
    pages: Vec<Vec<Item>>,
    paired: bool,
    pairing: Option<String>,
    show: Option<crate::app::Show>,
}

pub async fn state(State(app): Shared, Ask(question): Ask<Question>) -> impl IntoResponse {
    let state = &mut *lock(&app.state);
    state.is_displayed = true;
    if let Some(page) = question.page {
        state.report(page, question.dark);
    }
    let config = &state.store.config;
    let board = Board {
        boot: &app.boot,
        r#loop: config.looped,
        night: &config.night,
        pages: pages::shown(config, &state.registry, |id| app.backends.get(id)),
        paired: !state.devices.items.is_empty(),
        pairing: state.pairing.id(Instant::now()).map(String::from),
        show: state.show.clone(),
    };
    Json(board).into_response()
}

pub fn qr_code(text: &str) -> Vec<Vec<bool>> {
    let code = QrCode::encode_text(text, QrCodeEcc::Medium).expect("an address fits into a code");
    let dots = 0..code.size();
    dots.clone().map(|y| dots.clone().map(|x| code.get_module(x, y)).collect()).collect()
}

/// The code as a picture for a page in a browser.
fn svg(code: &[Vec<bool>]) -> String {
    const SCALE: usize = 4;
    const BORDER: usize = 3;
    let size = code.len() + 2 * BORDER;
    let dots = code.iter().enumerate().flat_map(|(y, line)| {
        let dark = line.iter().enumerate().filter(|(_, dark)| **dark);
        dark.map(move |(x, _)| format!("M{} {}h1v1h-1z", x + BORDER, y + BORDER))
    });
    let svg = format!(
        "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"{0}\" height=\"{0}\" viewBox=\"0 0 {size} {size}\" \
         shape-rendering=\"crispEdges\"><path fill=\"#fff\" d=\"M0 0h{size}v{size}H0z\"/><path d=\"{1}\"/></svg>",
        size * SCALE,
        dots.collect::<String>(),
    );
    format!("data:image/svg+xml;base64,{}", STANDARD.encode(svg))
}

pub async fn open_pairing(State(app): Shared) -> Answer<impl IntoResponse> {
    let address = lan_address().ok_or_else(|| Refusal::unavailable("네트워크에 연결되어 있지 않습니다"))?;
    let (id, code) = lock(&app.state).pairing.open(Instant::now());
    let url = format!("http://{address}:{}/admin", app.options.port);
    let dots = qr_code(&format!("{url}#{code}"));
    let line = |line: &Vec<bool>| line.iter().map(|dark| if *dark { '1' } else { '0' }).collect::<String>();
    Ok(Json(json!({
        "id": id,
        "code": code,
        "url": url,
        "qr": svg(&dots),
        "modules": dots.iter().map(line).collect::<Vec<_>>(),
        "expires_in": CODE_LIFETIME.as_secs(),
    })))
}

pub async fn close_pairing(State(app): Shared) -> Done {
    lock(&app.state).pairing.close();
    DONE
}

#[derive(Deserialize)]
pub struct PairRequest {
    #[serde(deserialize_with = "text::<_, 0, 16>")]
    code: String,
    #[serde(deserialize_with = "text::<_, 1, 60>")]
    name: String,
}

pub async fn pair(State(app): Shared, Body(body): Body<PairRequest>) -> Answer<impl IntoResponse> {
    let mut state = lock(&app.state);
    if !state.pairing.redeem(&body.code, Instant::now()) {
        return Err(Refusal::new(StatusCode::FORBIDDEN, "코드가 맞지 않거나 만료되었습니다"));
    }
    let token = state.devices.add(body.name)?;
    let cookie = format!("{COOKIE}={token}; HttpOnly; Max-Age={COOKIE_LIFETIME}; Path=/; SameSite=strict");
    Ok((StatusCode::NO_CONTENT, [(header::SET_COOKIE, cookie)]))
}

/// What the updater asks, also that of an older version.
pub fn health(app: &App) -> Value {
    json!({"version": crate::util::VERSION, "display": lock(&app.state).is_displayed})
}
