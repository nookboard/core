//! Keeps the Wi-Fi usable, and has the plugins fetch their data again when it is back or someone asks.
//!
//! NetworkManager joins again when it notices that a network is gone. It does not notice a connection
//! that only looks alive, and it gives up on a network after a few failures.

use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde_json::{Value, json};
use tokio::time::sleep;

use super::device::{self, DeviceControl, DeviceError, Link, is_reachable};
use crate::access::lan_address;
use crate::backends::Backends;
use crate::log;
use crate::util::lock;

const CHECK: Duration = Duration::from_secs(30);
/// A router that restarts or a short disturbance is no reason to do anything.
const MISSES: u32 = 3;
/// After each attempt that did not help. The last one repeats.
const WAITS: [Duration; 3] = [Duration::from_secs(60), Duration::from_secs(120), Duration::from_secs(300)];

/// Decides when a broken connection is worth an attempt.
#[derive(Default)]
struct Patience {
    misses: u32,
    attempts: usize,
    /// No attempt before this.
    next: Option<Instant>,
}

impl Patience {
    /// Counts one more look at a broken connection, and says whether to do something now.
    fn is_over(&mut self, now: Instant) -> bool {
        self.misses += 1;
        self.misses >= MISSES && self.next.is_none_or(|next| now >= next)
    }

    fn attempted(&mut self, now: Instant) {
        self.next = Some(now + WAITS[self.attempts.min(WAITS.len() - 1)]);
        self.attempts += 1;
    }
}

#[derive(Default)]
struct State {
    patience: Patience,
    /// The connection was gone, and the data was not fetched again yet.
    is_outdated: bool,
    /// Someone disconnected on purpose, so do not join again until they want to.
    has_left: bool,
}

pub struct Connection {
    pub device: DeviceControl,
    backends: Arc<Backends>,
    /// Where the plugins come from, which stands for the internet.
    host: Option<String>,
    state: Mutex<State>,
}

type Done<T> = Result<T, DeviceError>;

impl Connection {
    /// The backends get their data again when it is worth it. What they have is lost, so only when online.
    pub fn new(backends: Arc<Backends>, store_url: &str) -> Self {
        let host = store_url.split_once("://").and_then(|(_, rest)| rest.split(['/', ':']).next());
        let host = host.filter(|host| !host.is_empty()).map(String::from);
        Self { device: DeviceControl::default(), backends, host, state: Mutex::default() }
    }

    async fn is_online(&self) -> bool {
        match &self.host {
            Some(host) => lan_address().is_some() && is_reachable(host).await,
            None => false,
        }
    }

    async fn link(&self) -> Link {
        self.device.link().await.unwrap_or(Link::Fine) // Without NetworkManager there is nothing to repair.
    }

    async fn stays_away(&self) -> Done<bool> {
        // Someone may have joined a network since, here or on the desktop.
        if lock(&self.state).has_left && device::is_joined().await? {
            lock(&self.state).has_left = false;
        }
        Ok(lock(&self.state).has_left)
    }

    /// Leaves the Wi-Fi until someone joins one again.
    pub async fn disconnect(&self) -> Done<()> {
        self.device.disconnect().await?;
        lock(&self.state).has_left = true;
        Ok(())
    }

    /// Joins again, even if the connection seems fine.
    pub async fn reconnect(&self) -> Done<()> {
        lock(&self.state).has_left = false;
        self.device.reconnect().await?;
        let is_online = self.is_online().await;
        lock(&self.state).is_outdated = !is_online;
        if is_online {
            self.backends.fetch_again();
        }
        Ok(())
    }

    pub async fn switch_wifi(&self, on: bool) -> Done<()> {
        lock(&self.state).has_left = false;
        self.device.switch_wifi(on).await
    }

    /// How far the connection reaches, from the Wi-Fi to the internet.
    pub async fn diagnose(&self) -> Done<Value> {
        let wifi = device::wifi().await?;
        Ok(json!({
            "on": wifi.on,
            "ssid": wifi.current.filter(|current| current.connected).map(|current| current.ssid),
            "router": device::router_answers().await?,
            "internet": self.is_online().await,
        }))
    }

    /// Someone asked for new data.
    pub async fn refresh(&self) -> Done<()> {
        if matches!(self.link().await, Link::Lost | Link::Dead) {
            if self.stays_away().await? {
                return Err(DeviceError("와이파이 연결을 끊어 두었습니다. 기기 설정에서 다시 연결하세요".into()));
            }
            let again = self.device.reconnect().await;
            again.map_err(|error| DeviceError(format!("와이파이에 다시 연결하지 못했습니다: {}", error.0)))?;
        }
        if !self.is_online().await {
            return Err(DeviceError("인터넷에 연결되어 있지 않습니다".into()));
        }
        self.backends.fetch_again();
        lock(&self.state).is_outdated = false;
        Ok(())
    }

    async fn check(&self) -> Done<()> {
        let link = self.link().await;
        match link {
            Link::Busy => return Ok(()),
            Link::Fine => {
                lock(&self.state).patience = Patience::default();
                if lock(&self.state).is_outdated && self.is_online().await {
                    lock(&self.state).is_outdated = false;
                    self.backends.fetch_again();
                }
                return Ok(());
            }
            Link::Lost | Link::Dead => {}
        }
        lock(&self.state).is_outdated = true;
        if self.stays_away().await? || !lock(&self.state).patience.is_over(Instant::now()) {
            return Ok(());
        }
        let reason = if link == Link::Lost { "not connected" } else { "connected, but the router does not answer" };
        log!("wifi: {reason}, connecting again");
        match self.device.reconnect().await {
            Ok(()) => log!("wifi: connected again"),
            Err(error) => log!("wifi: {}", error.0),
        }
        lock(&self.state).patience.attempted(Instant::now());
        Ok(())
    }

    /// Looks after the connection for ever.
    pub async fn keep(&self) {
        loop {
            sleep(CHECK).await;
            if let Err(error) = self.check().await {
                log!("the connection could not be checked: {}", error.0);
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn patience() {
        let (mut patience, start) = (Patience::default(), Instant::now());
        let mut attempts = Vec::new();
        for look in 0..40 {
            let now = start + CHECK * look;
            if patience.is_over(now) {
                patience.attempted(now);
                attempts.push(look);
            }
        }
        // The third look, then after 1, 2 and 5 minutes, and every 5 from there on.
        assert_eq!(attempts, [2, 4, 8, 18, 28, 38]);
    }
}
