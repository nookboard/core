//! The admin page on phones and computers.

use std::collections::BTreeMap;
use std::io;

use axum::Extension;
use axum::extract::{Path, Request, State};
use axum::http::{HeaderMap, StatusCode, header};
use axum::response::{IntoResponse, Response};
use indexmap::IndexMap;
use serde::{Deserialize, Deserializer};
use serde_json::{Value, json};

use super::{Answer, Ask, Body, DONE, Done, Json, Refresh, Refusal, Shared, maybe_text, picture, read_body, text};
use super::{is_known, unchanged};
use crate::access::Device;
use crate::app::{App, Show};
use crate::backends::find_choices;
use crate::config::{Config, Night, Page, Settings};
use crate::install::{InstallError, MAX_UPLOAD, back, install, installed, previous_versions, remove};
use crate::pages::{self, Item};
use crate::platform::calibration::CalibrationError;
use crate::platform::screen::Screen;
use crate::plugins::Plugin;
use crate::preview::PictureError;
use crate::samples;
use crate::store::{InstallProblem, StoreError};
use crate::util::{VERSION, lock, random_id, sha256};

const SAMPLE_SIZE: (u32, u32) = (480, 320);
const OTHERS_WERE_FASTER: &str = "다른 기기에서 설정을 먼저 바꿨습니다";

impl From<PictureError> for Refusal {
    fn from(error: PictureError) -> Self {
        Self::unavailable(error.0)
    }
}

impl From<StoreError> for Refusal {
    fn from(error: StoreError) -> Self {
        Self::bad_gateway(error.0)
    }
}

impl From<InstallProblem> for Refusal {
    fn from(problem: InstallProblem) -> Self {
        match problem {
            InstallProblem::Store(error) => error.into(),
            InstallProblem::Plugin(InstallError(reason)) => Self::wrong(reason),
        }
    }
}

type Current = Extension<Device>;

fn paired_devices(app: &App, current: &Device) -> Vec<Value> {
    let entry = |device: &Device| {
        let is_current = device.id == current.id;
        json!({"id": device.id, "name": device.name, "created": device.created, "current": is_current})
    };
    lock(&app.state).devices.items.iter().map(entry).collect()
}

fn backend_status(app: &App) -> BTreeMap<String, Value> {
    let plugins: Vec<String> = lock(&app.state).registry.plugins.keys().cloned().collect();
    let status = |id: String| {
        let (status, error) = app.backends.get(&id).status();
        (id, json!({"status": status, "error": error}))
    };
    plugins.into_iter().map(status).collect()
}

/// Everything that the admin page shows.
async fn overview(app: &App, current: &Device) -> Answer<Response> {
    let (display, display_error) = match app.screen.read().await {
        Ok(info) => (Some(info), None),
        Err(error) => (None, Some(error.0)),
    };
    let (updates, devices, backends) = (app.updates_view(), paired_devices(app, current), backend_status(app));
    let state = lock(&app.state);
    let (config, registry) = (&state.store.config, &state.registry);
    Ok(Json(json!({
        "boot": app.boot,
        "updates": updates,
        "revision": config.revision(),
        "pages": pages::effective(config, registry),
        "loop": config.looped,
        "night": config.night,
        "disabled": config.disabled,
        "plugin_settings": config.plugin_settings,
        "screen": config.screen,
        "display": display,
        "display_error": display_error,
        "can_undo": state.store.can_undo(),
        "config_error": state.store.error,
        "plugins": registry.plugins.values().map(|plugin| &plugin.manifest).collect::<Vec<_>>(),
        "plugin_errors": registry.errors,
        "backends": backends,
        "secrets": state.vault.names(),
        "installed": installed(app.installed()),
        "previous": previous_versions(app.installed()),
        "devices": devices,
    }))
    .into_response())
}

pub async fn state(State(app): Shared, Extension(current): Current) -> Answer<Response> {
    overview(&app, &current).await
}

pub async fn backends(State(app): Shared) -> impl IntoResponse {
    Json(backend_status(&app))
}

/// For the page that shows a code, to notice when it was used.
pub async fn devices(State(app): Shared, Extension(current): Current) -> impl IntoResponse {
    Json(paired_devices(&app, &current))
}

pub async fn remove_device(State(app): Shared, Path(id): Path<String>) -> Done {
    match lock(&app.state).devices.remove(&id)? {
        true => DONE,
        false => Err(Refusal::not_found("이미 해제된 기기입니다")),
    }
}

// Settings

/// Reads a field that may be null, but not be missing.
fn needed<'de, D: Deserializer<'de>, T: Deserialize<'de>>(from: D) -> Result<Option<T>, D::Error> {
    Option::deserialize(from)
}

#[derive(Deserialize)]
pub struct ConfigUpdate {
    revision: String,
    pages: Vec<Page>,
    disabled: Vec<String>,
    plugin_settings: IndexMap<String, Settings>,
    r#loop: bool,
    #[serde(deserialize_with = "needed")]
    screen: Option<Screen>,
    night: Night,
}

/// Refuses settings that the plugins do not accept.
fn check_settings(app: &App, pages: &[Page], plugin_settings: &IndexMap<String, Settings>) -> Answer<()> {
    let errors = pages::errors(pages, plugin_settings, &lock(&app.state).registry);
    if errors.is_empty() { Ok(()) } else { Err(Refusal::wrong(errors.join("\n"))) }
}

pub async fn save_config(
    State(app): Shared,
    Extension(current): Current,
    Body(body): Body<ConfigUpdate>,
) -> Answer<Response> {
    {
        let _alone = app.changing.lock().await;
        if body.revision != lock(&app.state).store.config.revision() {
            return Err(Refusal::conflict(OTHERS_WERE_FASTER));
        }
        check_settings(&app, &body.pages, &body.plugin_settings)?;
        let config = Config {
            pages: Some(body.pages),
            looped: body.r#loop,
            disabled: body.disabled,
            plugin_settings: body.plugin_settings,
            screen: body.screen,
            night: body.night,
        };
        app.change_config(config).await?;
    }
    overview(&app, &current).await
}

fn previous_config(app: &App) -> Answer<Config> {
    lock(&app.state).store.previous().map_err(|_| Refusal::conflict("되돌릴 설정이 없습니다"))
}

/// What undoing leads to, to be shown before doing it.
pub async fn undo_target(State(app): Shared) -> Answer<impl IntoResponse> {
    let mut previous = previous_config(&app)?;
    let pages = pages::effective(&previous, &lock(&app.state).registry).into_owned();
    previous.pages = Some(pages);
    Ok(Json(previous))
}

pub async fn undo(State(app): Shared, Extension(current): Current) -> Answer<Response> {
    {
        let _alone = app.changing.lock().await;
        app.change_config(previous_config(&app)?).await?;
    }
    overview(&app, &current).await
}

// The Pi's screen

/// The page on the Pi's screen, as an index into the pages of the saved settings.
pub async fn display(State(app): Shared) -> impl IntoResponse {
    let state = lock(&app.state);
    let (config, on_screen) = (&state.store.config, state.on_screen());
    let shown = pages::displayed(config, &state.registry);
    let page = on_screen.and_then(|(page, _)| shown.get(usize::try_from(page).ok()?));
    Json(json!({
        "revision": config.revision(),
        "online": on_screen.is_some(),
        "page": page,
        "dark": on_screen.is_some_and(|(_, is_dark)| is_dark),
    }))
}

/// A page of the saved settings with this revision, to be put on the Pi's screen.
#[derive(Deserialize)]
pub struct ShowPage {
    revision: String,
    page: usize,
}

pub async fn show_page(State(app): Shared, Body(body): Body<ShowPage>) -> Done {
    let mut state = lock(&app.state);
    if body.revision != state.store.config.revision() {
        return Err(Refusal::conflict(OTHERS_WERE_FASTER));
    }
    let shown = pages::displayed(&state.store.config, &state.registry);
    let page = shown.iter().position(|page| *page == body.page);
    let page = page.ok_or_else(|| Refusal::wrong("이 페이지는 Pi 화면에 나오지 않습니다"))?;
    if state.on_screen().is_none() {
        return Err(Refusal::unavailable("Pi 화면이 응답하지 않습니다"));
    }
    state.show = Some(Show { id: random_id(), page });
    DONE
}

/// What the physical screen shows right now.
pub async fn screen_picture(State(app): Shared, headers: HeaderMap) -> Answer<Response> {
    let png = app.screen.capture().await?;
    Ok(picture(&headers, &sha256(&png), png))
}

/// One page of a draft, as a picture.
#[derive(Deserialize)]
pub struct Shot {
    pages: Vec<Page>,
    disabled: Vec<String>,
    plugin_settings: IndexMap<String, Settings>,
    page: usize,
    width: u32,
    height: u32,
}

/// One page of an unsaved draft, as the display would draw it.
pub async fn draft_picture(
    State(app): Shared,
    Extension(current): Current,
    Body(body): Body<Shot>,
) -> Answer<Response> {
    let is_size = |size: u32| (100..=1920).contains(&size);
    if !is_size(body.width) || !is_size(body.height) {
        return Err(Refusal::malformed("body", "width and height must be from 100 to 1920"));
    }
    check_settings(&app, &body.pages, &body.plugin_settings)?;
    let config = Config {
        pages: Some(body.pages),
        disabled: body.disabled,
        plugin_settings: body.plugin_settings,
        ..Config::default()
    };
    let wanted = {
        let state = lock(&app.state);
        pages::wanted(&config, &state.registry, &state.vault, &app.sdk())
    };
    let find = app.preview.follow(&current.id, wanted)?;
    let mut pages = pages::shown(&config, &lock(&app.state).registry, find);
    let items = if pages.is_empty() { vec![Item::empty()] } else { pages.swap_remove(body.page.min(pages.len() - 1)) };
    if app.preview.is_settling() && items.iter().any(Item::is_loading) {
        return Ok(StatusCode::NO_CONTENT.into_response());
    }
    let png = app.preview.draw(&items, body.width, body.height).await?;
    Ok(([(header::CONTENT_TYPE, "image/png")], png).into_response())
}

/// An example page of a plugin, installed or in the store, in one theme.
pub async fn sample_picture(
    State(app): Shared,
    Path((plugin, widget, theme)): Path<(String, String, String)>,
    headers: HeaderMap,
) -> Answer<Response> {
    let file = lock(&app.state).registry.plugins.get(&plugin).map(|plugin| plugin.path.join(samples::FILE));
    let data = match file.filter(|file| file.is_file()) {
        Some(file) => Some(std::fs::read(file)?),
        None => app.store.file(&plugin, samples::FILE),
    };
    let sample = data.and_then(|data| samples::find(&data, &widget, &theme));
    let sample = sample.ok_or_else(|| Refusal::not_found("예시 화면이 없습니다"))?;
    let tag = sha256(serde_json::to_vec(&(&sample, VERSION)).map_err(io::Error::from)?);
    if is_known(&headers, &tag) {
        return Ok(unchanged(&tag));
    }
    let png = app.preview.draw_sample(&sample, SAMPLE_SIZE.0, SAMPLE_SIZE.1).await?;
    Ok(picture(&headers, &tag, png.to_vec()))
}

// Touch calibration

pub async fn calibration(State(app): Shared) -> impl IntoResponse {
    Json(app.calibration.status())
}

#[derive(Clone, Copy, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Action {
    Start,
    Cancel,
    Apply,
    Reset,
}

pub async fn calibrate(State(app): Shared, Path(action): Path<String>) -> Answer<impl IntoResponse> {
    let action = serde_json::from_value(action.into()).map_err(|error| Refusal::malformed("path", error))?;
    let _alone = app.changing.lock().await;
    let done = match action {
        Action::Start => app.calibration.start().await,
        Action::Cancel => {
            app.calibration.cancel().await;
            Ok(())
        }
        Action::Apply => app.calibration.save(false).await,
        Action::Reset => app.calibration.save(true).await,
    };
    done.map_err(|CalibrationError(reason)| Refusal::conflict(reason))?;
    Ok(Json(app.calibration.status()))
}

// Plugins

pub async fn install_plugin(State(app): Shared, Extension(current): Current, request: Request) -> Answer<Response> {
    let data = read_body(request, MAX_UPLOAD).await?.ok_or_else(|| {
        let reason = format!("ZIP은 {}MB까지 올릴 수 있습니다", MAX_UPLOAD >> 20);
        Refusal::new(StatusCode::PAYLOAD_TOO_LARGE, reason)
    })?;
    install(&data, app.installed(), &app.reserved(), &[]).map_err(|error| Refusal::wrong(error.0))?;
    app.rescan();
    overview(&app, &current).await
}

pub async fn return_to_previous_plugin(
    State(app): Shared,
    Extension(current): Current,
    Path(plugin): Path<String>,
) -> Answer<Response> {
    back(app.installed(), &plugin).map_err(|error| Refusal::conflict(error.0))?;
    app.rescan();
    overview(&app, &current).await
}

pub async fn remove_plugin(
    State(app): Shared,
    Extension(current): Current,
    Path(plugin): Path<String>,
) -> Answer<Response> {
    {
        let _alone = app.changing.lock().await;
        if !remove(app.installed(), &plugin)? {
            return Err(Refusal::not_found("설치한 플러그인이 아닙니다"));
        }
        lock(&app.state).vault.forget(&plugin)?;
        app.rescan();
        let mut state = lock(&app.state);
        let mut config = state.store.config.clone();
        // Pages that showed nothing else go along with it.
        if let Some(pages) = &mut config.pages {
            pages.retain(|page| page.is_empty() || page.iter().any(|item| item.plugin != plugin));
            pages.iter_mut().for_each(|page| page.retain(|item| item.plugin != plugin));
        }
        config.disabled.retain(|id| *id != plugin);
        config.plugin_settings.shift_remove(&plugin);
        if config != state.store.config {
            state.store.save(config)?;
        }
    }
    overview(&app, &current).await
}

/// The plugin, if this is one of the files that its settings take their choices from.
fn plugin_with_choices(app: &App, id: &str, name: &str, is_program: bool) -> Answer<std::sync::Arc<Plugin>> {
    let plugin = lock(&app.state).registry.plugins.get(id).cloned();
    let plugin = plugin.filter(|p| p.manifest.choices().contains(name) && name.ends_with(".py") == is_program);
    plugin.ok_or_else(|| Refusal::not_found("선택지가 없습니다"))
}

/// What a setting with a search can be.
pub async fn choices(State(app): Shared, Path((plugin, name)): Path<(String, String)>) -> Answer<impl IntoResponse> {
    let plugin = plugin_with_choices(&app, &plugin, &name, false)?;
    Ok(([(header::CONTENT_TYPE, "application/json")], std::fs::read(plugin.path.join(name))?))
}

#[derive(Deserialize)]
pub struct ChoicesRequest {
    /// Those that all widgets of the plugin share, maybe not saved yet.
    settings: Settings,
    /// For programs that search by themselves.
    #[serde(default, deserialize_with = "maybe_text::<_, 100>")]
    query: Option<String>,
}

/// What a setting with a search can be right now, found by a program of the plugin.
pub async fn fresh_choices(
    State(app): Shared,
    Path((id, name)): Path<(String, String)>,
    Body(body): Body<ChoicesRequest>,
) -> Answer<impl IntoResponse> {
    let plugin = plugin_with_choices(&app, &id, &name, true)?;
    let (stored, missing) = pages::secrets(&plugin, &lock(&app.state).vault);
    let mut errors = plugin.manifest.settings.errors(&body.settings);
    errors.extend(missing);
    if !errors.is_empty() {
        return Err(Refusal::wrong(errors.join("\n")));
    }
    let settings = plugin.manifest.settings.complete(&body.settings);
    let mut start = json!({"type": "choices", "settings": settings, "secrets": stored});
    if let Some(query) = body.query {
        start["query"] = query.into();
    }
    let launch = pages::launch(&plugin, &name, &start, 0, &app.sdk());
    Ok(Json(find_choices(&id, &launch).await.map_err(|error| Refusal::bad_gateway(error.0))?))
}

// Secrets can be replaced or deleted, but no request ever returns one.

#[derive(Deserialize)]
pub struct SecretValue {
    #[serde(deserialize_with = "text::<_, 1, 8192>")]
    value: String,
}

pub async fn set_secret(
    State(app): Shared,
    Path((plugin, name)): Path<(String, String)>,
    Body(body): Body<SecretValue>,
) -> Done {
    {
        let mut state = lock(&app.state);
        if !state.registry.plugins.get(&plugin).is_some_and(|p| p.manifest.secrets.contains_key(&name)) {
            return Err(Refusal::not_found("플러그인에 없는 비밀값입니다"));
        }
        state.vault.set(&plugin, &name, body.value)?;
    }
    app.run_backends();
    DONE
}

pub async fn remove_secret(State(app): Shared, Path((plugin, name)): Path<(String, String)>) -> Done {
    if !lock(&app.state).vault.remove(&plugin, &name)? {
        return Err(Refusal::not_found("저장된 비밀값이 없습니다"));
    }
    app.run_backends();
    DONE
}

// The store and updates

pub async fn store(State(app): Shared, Ask(ask): Ask<Refresh>) -> Answer<impl IntoResponse> {
    Ok(Json(app.store.plugins(ask.refresh).await?))
}

pub async fn install_from_store(
    State(app): Shared,
    Extension(current): Current,
    Path(plugin): Path<String>,
) -> Answer<Response> {
    app.store.install(&plugin, app.installed(), &app.reserved()).await?;
    app.rescan();
    overview(&app, &current).await
}

pub async fn updates(State(app): Shared, Ask(ask): Ask<Refresh>) -> impl IntoResponse {
    if ask.refresh {
        app.updates.check().await;
    }
    Json(app.updates_view())
}

async fn launch(app: &App, back: bool) -> Done {
    if !app.core.runs_here() {
        return Err(Refusal::conflict("개발 폴더에서 실행 중이라 업데이트할 수 없습니다"));
    }
    app.core.launch(back).await?;
    DONE
}

pub async fn update_core(State(app): Shared) -> Done {
    launch(&app, false).await
}

pub async fn return_to_previous_core(State(app): Shared) -> Done {
    launch(&app, true).await
}

pub async fn restart(State(app): Shared) -> Done {
    app.restart.cancel();
    app.stop.cancel();
    DONE
}
