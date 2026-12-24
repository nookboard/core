//! The HTTP side: who may ask, how questions are read, and how a no is said.

mod admin;
mod device;
mod display;

pub use display::qr_code;

use std::net::SocketAddr;
use std::sync::Arc;

use axum::Router;
use axum::body::Bytes;
use axum::extract::{ConnectInfo, FromRequest, FromRequestParts, Query, Request, State};
use axum::handler::HandlerWithoutStateExt;
use axum::http::request::Parts;
use axum::http::{HeaderMap, HeaderName, HeaderValue, Method, StatusCode, header};
use axum::middleware::{Next, from_fn_with_state};
use axum::response::{IntoResponse, Redirect, Response};
use axum::routing::{delete, get, post, put};
use serde::de::{DeserializeOwned, Error};
use serde::{Deserialize, Deserializer, Serialize};
use serde_json::{Value, json};
use tower_http::services::ServeDir;

use crate::access::{Device, is_lan, is_local_name, is_loopback};
use crate::app::App;
use crate::log;
use crate::platform::device::DeviceError;
use crate::platform::release::UpdateError;
use crate::platform::screen::ScreenError;
use crate::util::{lock, same_secret};

type Shared = State<Arc<App>>;

const COOKIE: &str = "nookboard_device";
/// How the Pi's screen shows its token.
const SCREEN: &str = "x-nookboard-screen";
/// Larger than any settings, and small enough for the memory of a Pi.
const MAX_BODY: usize = 8 << 20;

/// A no: its status, and what to tell people or programs.
#[derive(Debug)]
pub struct Refusal(StatusCode, Value);

impl Refusal {
    fn new(status: StatusCode, reason: impl Into<String>) -> Self {
        Self(status, Value::String(reason.into()))
    }

    /// The request does not have the right form. Only programs get to see this.
    fn malformed(place: &str, reason: impl ToString) -> Self {
        let problem = json!([{"type": "value_error", "loc": [place], "msg": reason.to_string()}]);
        Self(StatusCode::UNPROCESSABLE_ENTITY, problem)
    }

    fn not_found(reason: &str) -> Self {
        Self::new(StatusCode::NOT_FOUND, reason)
    }

    fn conflict(reason: impl Into<String>) -> Self {
        Self::new(StatusCode::CONFLICT, reason)
    }

    fn wrong(reason: impl Into<String>) -> Self {
        Self::new(StatusCode::UNPROCESSABLE_ENTITY, reason)
    }

    fn unavailable(reason: impl Into<String>) -> Self {
        Self::new(StatusCode::SERVICE_UNAVAILABLE, reason)
    }

    fn bad_gateway(reason: impl Into<String>) -> Self {
        Self::new(StatusCode::BAD_GATEWAY, reason)
    }
}

impl IntoResponse for Refusal {
    fn into_response(self) -> Response {
        (self.0, Json(json!({"detail": self.1}))).into_response()
    }
}

impl From<std::io::Error> for Refusal {
    fn from(error: std::io::Error) -> Self {
        log!("a request failed: {error}");
        Self::new(StatusCode::INTERNAL_SERVER_ERROR, "Internal Server Error")
    }
}

impl From<ScreenError> for Refusal {
    fn from(error: ScreenError) -> Self {
        Self::unavailable(error.0)
    }
}

impl From<DeviceError> for Refusal {
    fn from(error: DeviceError) -> Self {
        Self::unavailable(error.0)
    }
}

impl From<UpdateError> for Refusal {
    fn from(error: UpdateError) -> Self {
        Self::conflict(error.0)
    }
}

type Answer<T> = Result<T, Refusal>;
/// The answer to something that was done and has nothing more to say.
type Done = Answer<StatusCode>;
const DONE: Done = Ok(StatusCode::NO_CONTENT);

/// An answer in JSON.
struct Json<T>(T);

impl<T: Serialize> IntoResponse for Json<T> {
    fn into_response(self) -> Response {
        match serde_json::to_vec(&self.0) {
            Ok(data) => ([(header::CONTENT_TYPE, "application/json")], data).into_response(),
            Err(error) => Refusal::from(std::io::Error::from(error)).into_response(),
        }
    }
}

/// A question in JSON.
struct Body<T>(T);

impl<S: Send + Sync, T: DeserializeOwned> FromRequest<S> for Body<T> {
    type Rejection = Refusal;

    async fn from_request(request: Request, _: &S) -> Answer<Self> {
        let kind = request.headers().get(header::CONTENT_TYPE).and_then(|kind| kind.to_str().ok()).unwrap_or_default();
        let kind = kind.split(';').next().unwrap_or_default().trim().to_ascii_lowercase();
        if kind != "application/json" && !(kind.starts_with("application/") && kind.ends_with("+json")) {
            return Err(Refusal::malformed("body", "must be application/json"));
        }
        let data = read_body(request, MAX_BODY).await?;
        let data = data.ok_or_else(|| Refusal::new(StatusCode::PAYLOAD_TOO_LARGE, "too large"))?;
        if !data.trim_ascii_start().starts_with(b"{") {
            return Err(Refusal::malformed("body", "must be an object"));
        }
        crate::config::read_json(&data).map(Self).map_err(|error| Refusal::malformed("body", error))
    }
}

/// Reads what was sent. None if it is more than the limit.
async fn read_body(request: Request, limit: usize) -> Answer<Option<Bytes>> {
    let claimed = request.headers().get(header::CONTENT_LENGTH).and_then(|size| size.to_str().ok()?.parse().ok());
    if claimed.is_some_and(|size: usize| size > limit) {
        return Ok(None);
    }
    match axum::body::to_bytes(request.into_body(), limit).await {
        Ok(data) => Ok(Some(data)),
        // The other reason would be a lost connection, where nobody reads the answer.
        Err(_) => Ok(None),
    }
}

/// The part of the address behind the question mark.
struct Ask<T>(T);

impl<S: Send + Sync, T: DeserializeOwned> FromRequestParts<S> for Ask<T> {
    type Rejection = Refusal;

    async fn from_request_parts(parts: &mut Parts, _: &S) -> Answer<Self> {
        Query::try_from_uri(&parts.uri).map(|Query(ask)| Self(ask)).map_err(|error| Refusal::malformed("query", error))
    }
}

/// Text with a limited number of characters.
fn text<'de, D: Deserializer<'de>, const LOW: usize, const HIGH: usize>(from: D) -> Result<String, D::Error> {
    let text = String::deserialize(from)?;
    match (LOW..=HIGH).contains(&text.chars().count()) {
        true => Ok(text),
        false => Err(D::Error::custom(format!("must have {LOW} to {HIGH} characters"))),
    }
}

fn maybe_text<'de, D: Deserializer<'de>, const HIGH: usize>(from: D) -> Result<Option<String>, D::Error> {
    match Option::<String>::deserialize(from)? {
        Some(text) if text.chars().count() > HIGH => Err(D::Error::custom(format!("can have up to {HIGH} characters"))),
        text => Ok(text),
    }
}

/// Yes or no in an address, where everything is text.
fn flag<'de, D: Deserializer<'de>>(from: D) -> Result<bool, D::Error> {
    nookboard_view::switch(&String::deserialize(from)?.into()).ok_or_else(|| D::Error::custom("must be true or false"))
}

#[derive(Deserialize)]
struct Refresh {
    #[serde(default, deserialize_with = "flag", alias = "rescan")]
    refresh: bool,
}

/// A picture that is not sent again if the other side still has it.
fn picture(headers: &HeaderMap, tag: &str, png: Vec<u8>) -> Response {
    if is_known(headers, tag) {
        return unchanged(tag);
    }
    ([(header::CONTENT_TYPE, "image/png".to_owned()), (header::ETAG, format!("\"{tag}\""))], png).into_response()
}

fn is_known(headers: &HeaderMap, tag: &str) -> bool {
    headers.get(header::IF_NONE_MATCH).is_some_and(|known| known.as_bytes() == format!("\"{tag}\"").as_bytes())
}

fn unchanged(tag: &str) -> Response {
    (StatusCode::NOT_MODIFIED, [(header::ETAG, format!("\"{tag}\""))]).into_response()
}

/// Who asks, as far as it is allowed to go on.
enum Caller {
    /// Someone who opens a page that everyone may see.
    Anyone,
    Screen,
    Paired(Device),
}

/// Decides whether a request is answered. Paths not listed here need a paired device.
fn admit(app: &App, client: SocketAddr, method: &Method, path: &str, headers: &HeaderMap) -> Answer<Caller> {
    let forbidden = |reason: &str| Err(Refusal::new(StatusCode::FORBIDDEN, reason));
    let value = |name: HeaderName| headers.get(name).and_then(|value| value.to_str().ok());
    let host = value(header::HOST).unwrap_or_default();
    if !is_lan(client.ip()) || !is_local_name(host) {
        return forbidden("local network only");
    }
    let is_reading = matches!(*method, Method::GET | Method::HEAD);
    if let Some(origin) = headers.get(header::ORIGIN).filter(|_| !is_reading) {
        let origin = origin.to_str().ok().and_then(|origin| origin.split_once("://"));
        if origin.and_then(|(_, rest)| rest.split('/').next()) != Some(host) {
            return forbidden("cross-origin request");
        }
    }

    // Plugins may reach this server from the same machine, so the address alone is not enough.
    let shown = value(HeaderName::from_static(SCREEN)).unwrap_or_default();
    let is_screen = is_loopback(client.ip()) && same_secret(shown, &app.token);
    if path.starts_with("/api/device/") {
        // Not even for paired devices: only the screen itself.
        return if is_screen { Ok(Caller::Screen) } else { forbidden("only on the device itself") };
    }
    if ["/", "/admin", "/api/pair"].contains(&path) || path.starts_with("/static/") {
        return Ok(Caller::Anyone);
    }
    if is_screen && path.starts_with("/api/display/") {
        return Ok(Caller::Screen);
    }
    let cookies = headers.get_all(header::COOKIE).iter().filter_map(|cookie| cookie.to_str().ok());
    let mut pairs = cookies.flat_map(|cookie| cookie.split(';')).filter_map(|pair| pair.trim().split_once('='));
    let token = pairs.find(|(name, _)| *name == COOKIE).map_or("", |(_, token)| token.trim_matches('"'));
    match lock(&app.state).devices.find(token) {
        Some(device) => Ok(Caller::Paired(device.clone())),
        None => Err(Refusal::new(StatusCode::UNAUTHORIZED, "device not paired")),
    }
}

async fn guard(
    State(app): Shared,
    ConnectInfo(client): ConnectInfo<SocketAddr>,
    mut request: Request,
    next: Next,
) -> Response {
    let mut response = match admit(&app, client, request.method(), request.uri().path(), request.headers()) {
        Err(refusal) => refusal.into_response(),
        Ok(caller) => {
            if let Caller::Paired(device) = caller {
                request.extensions_mut().insert(device);
            }
            // A task of its own finishes even if the other side goes away. Otherwise a change could stop halfway,
            // and leave the device without a network.
            let failed = |error| Refusal::from(std::io::Error::other(error)).into_response();
            tokio::spawn(next.run(request)).await.unwrap_or_else(failed)
        }
    };
    // Always revalidate, or an old admin page would keep running after an update.
    response.headers_mut().insert(header::CACHE_CONTROL, HeaderValue::from_static("no-cache"));
    response.headers_mut().insert(header::X_CONTENT_TYPE_OPTIONS, HeaderValue::from_static("nosniff"));
    response
}

async fn admin_page(State(app): Shared) -> Answer<Response> {
    let page = std::fs::read(app.options.core.join("nookboard/static/admin.html"))?;
    let policy = "default-src 'self'; img-src 'self' data: blob:; frame-ancestors 'none'; base-uri 'none'";
    let headers = [(header::CONTENT_TYPE, "text/html; charset=utf-8"), (header::CONTENT_SECURITY_POLICY, policy)];
    Ok((headers, page).into_response())
}

/// Every path. `tests/contract/routes.txt` lists the same ones, to see whether each has a test.
pub fn router(app: Arc<App>) -> Router {
    let missing = async || Refusal::not_found("Not Found");
    let files = ServeDir::new(app.options.core.join("nookboard/static")).fallback(missing.into_service());
    let plugins = "/api/admin/plugins/{plugin}";
    Router::new()
        .route("/", get(async || Redirect::temporary("/admin")))
        .route("/admin", get(admin_page))
        .nest_service("/static", files)
        // The Pi's screen
        .route("/api/display/state", get(display::state))
        .route("/api/display/pairing", post(display::open_pairing).delete(display::close_pairing))
        .route("/api/pair", post(display::pair))
        // Only the Pi's screen
        .route("/api/device/health", get(device::health))
        .route("/api/device/status", get(device::status))
        .route("/api/device/facts", get(device::facts))
        .route("/api/device/display", put(device::change_display))
        .route("/api/device/devices/{id}", delete(admin::remove_device))
        .route("/api/device/updates", get(admin::updates))
        .route("/api/device/update", post(device::update_everything))
        .route("/api/device/wifi", get(device::wifi).put(device::switch_wifi))
        .route("/api/device/networks", get(device::networks))
        .route("/api/device/connect", post(device::connect))
        .route("/api/device/forget", post(device::forget))
        .route("/api/device/automatic", put(device::set_automatic))
        .route("/api/device/diagnosis", get(device::diagnosis))
        .route("/api/device/reconnect", post(device::reconnect))
        .route("/api/device/disconnect", post(device::disconnect))
        .route("/api/device/refresh", post(device::refresh))
        .route("/api/device/restart", post(admin::restart))
        .route("/api/device/reboot", post(device::reboot))
        .route("/api/device/poweroff", post(device::power_off))
        // Paired devices
        .route("/api/admin/state", get(admin::state))
        .route("/api/admin/config", put(admin::save_config))
        .route("/api/admin/undo", get(admin::undo_target).post(admin::undo))
        .route("/api/admin/display", get(admin::display).post(admin::show_page))
        .route("/api/admin/screen.png", get(admin::screen_picture))
        .route("/api/admin/picture", post(admin::draft_picture))
        .route("/api/admin/samples/{plugin}/{widget}/{theme}", get(admin::sample_picture))
        .route("/api/admin/devices", get(admin::devices))
        .route("/api/admin/devices/{id}", delete(admin::remove_device))
        .route("/api/admin/backends", get(admin::backends))
        .route("/api/admin/plugins", post(admin::install_plugin))
        .route(plugins, delete(admin::remove_plugin))
        .route(&format!("{plugins}/back"), post(admin::return_to_previous_plugin))
        .route(&format!("{plugins}/choices/{{name}}"), get(admin::choices).post(admin::fresh_choices))
        .route(&format!("{plugins}/secrets/{{name}}"), put(admin::set_secret).delete(admin::remove_secret))
        .route("/api/admin/store", get(admin::store))
        .route("/api/admin/store/{plugin}", post(admin::install_from_store))
        .route("/api/admin/updates", get(admin::updates))
        .route("/api/admin/core/update", post(admin::update_core))
        .route("/api/admin/core/back", post(admin::return_to_previous_core))
        .route("/api/admin/calibration", get(admin::calibration))
        .route("/api/admin/calibration/{action}", post(admin::calibrate))
        .route("/api/admin/restart", post(admin::restart))
        .fallback(missing)
        .method_not_allowed_fallback(async || Refusal::new(StatusCode::METHOD_NOT_ALLOWED, "Method Not Allowed"))
        .layer(from_fn_with_state(app.clone(), guard))
        .with_state(app)
}
