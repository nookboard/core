//! What only the Pi's own screen may do: its Wi-Fi, its power and its own settings.

use std::path::Path;

use axum::extract::State;
use axum::http::StatusCode;
use axum::response::IntoResponse;
use serde::Deserialize;
use serde_json::json;

use super::{Answer, Ask, Body, DONE, Done, Json, Refresh, Shared, maybe_text, text};
use crate::access::{hostname, lan_address};
use crate::config::Night;
use crate::platform::device;
use crate::store::InstallProblem;
use crate::util::{VERSION, lock};

pub async fn health(State(app): Shared) -> impl IntoResponse {
    Json(super::display::health(&app))
}

pub async fn status(State(app): Shared) -> impl IntoResponse {
    let state = lock(&app.state);
    let devices = state.devices.items.iter();
    Json(json!({
        "name": hostname(),
        "address": lan_address().map(|address| format!("{address}:{}", app.options.port)),
        "version": VERSION,
        "display": {"loop": state.store.config.looped, "night": state.store.config.night},
        "devices": devices.map(|d| json!({"id": d.id, "name": d.name, "created": d.created})).collect::<Vec<_>>(),
    }))
}

pub async fn facts() -> impl IntoResponse {
    Json(device::facts(Path::new("/")))
}

/// What the Pi's screen can change about itself. The rest is on the admin page.
#[derive(Deserialize)]
pub struct DisplaySettings {
    r#loop: bool,
    night: Night,
}

pub async fn change_display(State(app): Shared, Body(body): Body<DisplaySettings>) -> Done {
    let _alone = app.changing.lock().await;
    let before = lock(&app.state).store.config.clone();
    let mut config = before.clone();
    (config.looped, config.night) = (body.r#loop, body.night);
    if config != before {
        // Saving the same again would leave nothing to undo.
        app.change_config(config).await?;
    }
    DONE
}

/// Installs all that needs no decision.
pub async fn update_everything(State(app): Shared) -> Answer<impl IntoResponse> {
    let mut problems = Vec::new();
    for plugin in app.updates_view().plugins.iter().filter(|plugin| plugin.is_simple()) {
        let done = app.store.install(&plugin.id, app.installed(), &app.reserved()).await;
        if let Err(InstallProblem::Store(crate::store::StoreError(reason)))
        | Err(InstallProblem::Plugin(crate::install::InstallError(reason))) = done
        {
            problems.push(format!("{}: {reason}", plugin.name));
        }
    }
    app.rescan();
    let offered = app.updates_view().core;
    if offered.version.is_some() && !offered.returned {
        app.core.launch(false).await?;
    }
    let mut view = serde_json::to_value(app.updates_view()).map_err(std::io::Error::from)?;
    view["problems"] = problems.into();
    Ok(Json(view))
}

#[derive(Deserialize)]
pub struct Switch {
    on: bool,
}

#[derive(Deserialize)]
pub struct NetworkName {
    #[serde(deserialize_with = "text::<_, 1, 32>")]
    ssid: String,
}

#[derive(Deserialize)]
pub struct NetworkLogin {
    #[serde(deserialize_with = "text::<_, 1, 32>")]
    ssid: String,
    #[serde(default, deserialize_with = "maybe_text::<_, 64>")]
    password: Option<String>,
}

#[derive(Deserialize)]
pub struct NetworkSwitch {
    #[serde(deserialize_with = "text::<_, 1, 32>")]
    ssid: String,
    on: bool,
}

pub async fn wifi() -> Answer<impl IntoResponse> {
    Ok(Json(device::wifi().await?))
}

pub async fn switch_wifi(State(app): Shared, Body(body): Body<Switch>) -> Done {
    app.connection.switch_wifi(body.on).await?;
    DONE
}

pub async fn networks(Ask(ask): Ask<Refresh>) -> Answer<impl IntoResponse> {
    Ok(Json(device::networks(ask.refresh).await?))
}

pub async fn connect(State(app): Shared, Body(body): Body<NetworkLogin>) -> Done {
    app.connection.device.connect(&body.ssid, body.password.as_deref()).await?;
    DONE
}

pub async fn forget(State(app): Shared, Body(body): Body<NetworkName>) -> Done {
    app.connection.device.forget(&body.ssid).await?;
    DONE
}

pub async fn set_automatic(State(app): Shared, Body(body): Body<NetworkSwitch>) -> Done {
    app.connection.device.set_automatic(&body.ssid, body.on).await?;
    DONE
}

pub async fn diagnosis(State(app): Shared) -> Answer<impl IntoResponse> {
    Ok(Json(app.connection.diagnose().await?))
}

pub async fn reconnect(State(app): Shared) -> Done {
    app.connection.reconnect().await?;
    DONE
}

pub async fn disconnect(State(app): Shared) -> Done {
    app.connection.disconnect().await?;
    DONE
}

pub async fn refresh(State(app): Shared) -> Done {
    app.connection.refresh().await?;
    DONE
}

pub async fn reboot() -> Done {
    device::reboot().await?;
    Ok(StatusCode::NO_CONTENT)
}

pub async fn power_off() -> Done {
    device::power_off().await?;
    DONE
}
