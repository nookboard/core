//! The device itself: its Wi-Fi, controlled through NetworkManager's nmcli, rebooting and powering off.

use std::cmp::Reverse;
use std::collections::BTreeSet;
use std::path::Path;
use std::time::Duration;

use indexmap::IndexMap;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use tokio::process::Command;
use tokio::sync::Mutex;
use tokio::time::timeout;

use super::command::{self, Failure};

const TIMEOUT: Duration = Duration::from_secs(10);
const SCAN_TIMEOUT: Duration = Duration::from_secs(25);
const CONNECT_WAIT: Duration = Duration::from_secs(40);
const REACH_TIMEOUT: Duration = Duration::from_secs(4);
const PING_WAIT: &str = "2";
const WIFI: &str = "802-11-wireless";

/// What to tell someone when the device does not do what it should.
#[derive(Debug, Clone)]
pub struct DeviceError(pub String);

type Done<T> = Result<T, DeviceError>;

fn refused<T>(reason: impl Into<String>) -> Done<T> {
    Err(DeviceError(reason.into()))
}

/// How the connection is.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Link {
    /// Or not our business: a cable, Wi-Fi that is switched off, a network without a router.
    Fine,
    /// It is connecting.
    Busy,
    /// It is not connected.
    Lost,
    /// It is connected, but the router does not answer.
    Dead,
}

#[derive(Debug, Serialize)]
pub struct Network {
    ssid: String,
    signal: u32,
    secured: bool,
    supported: bool,
    saved: bool,
    active: bool,
}

/// The Wi-Fi in use, or the one that is being joined.
#[derive(Debug, Serialize)]
pub struct Current {
    pub ssid: String,
    pub connected: bool,
    automatic: bool,
    signal: Option<u32>,
    security: String,
    address: Option<String>,
    gateway: Option<String>,
    dns: Vec<String>,
    hardware: Option<String>,
}

#[derive(Debug, Serialize)]
struct Saved {
    ssid: String,
    automatic: bool,
}

#[derive(Debug, Serialize)]
pub struct Wifi {
    pub on: bool,
    pub current: Option<Current>,
    saved: Vec<Saved>,
}

/// A network in range.
struct Found {
    signal: u32,
    active: bool,
    security: BTreeSet<String>,
}

impl Found {
    /// The NetworkManager key type, "" for an open network or None if a password is not enough.
    fn key_type(&self) -> Option<&'static str> {
        let has = |kind: &str| self.security.contains(kind);
        match () {
            () if self.security.is_empty() => Some(""),
            () if has("802.1X") => None,
            () if has("WPA1") || has("WPA2") => Some("wpa-psk"),
            () if has("WPA3") => Some("sae"),
            () => None,
        }
    }
}

#[derive(Deserialize)]
struct Route {
    dev: String,
    gateway: Option<String>,
    #[serde(default)]
    metric: i64,
}

async fn run_for(limit: Duration, program: &str, args: &[&str]) -> Done<String> {
    // Messages are matched below, so keep them in English.
    let done = command::run(Command::new(program).args(args).env("LC_ALL", "C.UTF-8"), limit).await;
    done.map(|out| String::from_utf8_lossy(&out).into_owned()).map_err(|failure| {
        DeviceError(match failure {
            Failure::NotStarted(_) => format!("{program}를 실행할 수 없습니다"),
            Failure::Silent => "기기가 응답하지 않습니다".into(),
            Failure::Refused(reason) if reason.is_empty() => format!("{program} 실행에 실패했습니다"),
            Failure::Refused(reason) => reason,
        })
    })
}

async fn run(program: &str, args: &[&str]) -> Done<String> {
    run_for(TIMEOUT, program, args).await
}

/// Runs a program, and says something else if it fails.
async fn run_or(problem: &str, program: &str, args: &[&str]) -> Done<String> {
    run(program, args).await.map_err(|_| DeviceError(problem.into()))
}

/// Splits nmcli's terse output, which escapes colons and backslashes inside a value.
fn rows(text: &str) -> Vec<Vec<String>> {
    let split = |line: &str| {
        let (mut fields, mut letters) = (vec![String::new()], line.chars());
        while let Some(letter) = letters.next() {
            match letter {
                ':' => fields.push(String::new()),
                _ => {
                    let letter = if letter == '\\' { letters.next() } else { Some(letter) };
                    fields.last_mut().expect("never empty").extend(letter);
                }
            }
        }
        fields
    };
    text.lines().filter(|line| !line.is_empty()).map(split).collect()
}

/// The rows of the output that have exactly these fields.
fn columns<const N: usize>(text: &str) -> impl Iterator<Item = [String; N]> {
    rows(text).into_iter().filter_map(|row| row.try_into().ok())
}

fn explain(DeviceError(reason): &DeviceError) -> &'static str {
    match reason {
        text if text.contains("Secrets were required") => "비밀번호가 맞지 않습니다",
        text if text.contains("could not be found") => "네트워크를 찾을 수 없습니다",
        text if text.contains("IP configuration could not be reserved") => "공유기에서 IP 주소를 받지 못했습니다",
        _ => "연결하지 못했습니다",
    }
}

fn is_password(text: &str) -> bool {
    match text.len() {
        8..=63 => text.bytes().all(|byte| (b' '..=b'~').contains(&byte)),
        64 => text.bytes().all(|byte| byte.is_ascii_hexdigit()),
        _ => false,
    }
}

/// The id of the profile that nmcli just made, which it says in brackets.
fn added_profile(text: &str) -> Option<&str> {
    let is_uuid = |id: &&str| id.len() == 36 && id.bytes().all(|b| b.is_ascii_hexdigit() || b == b'-');
    text.rsplit('(').filter_map(|part| part.split(')').next()).find(is_uuid)
}

fn read_json<T: serde::de::DeserializeOwned>(text: &str) -> Done<Vec<T>> {
    if text.trim().is_empty() {
        return Ok(Vec::new());
    }
    serde_json::from_str(text).map_err(|_| DeviceError("기기의 네트워크 정보를 읽을 수 없습니다".into()))
}

async fn answers(gateway: &str, interface: &str) -> Done<bool> {
    if run("ping", &["-c", "1", "-W", PING_WAIT, "-I", interface, gateway]).await.is_ok() {
        return Ok(true);
    }
    // Some routers ignore pings, but none can work without telling its hardware address.
    let known: Vec<Value> = read_json(&run("ip", &["-j", "neigh", "show", gateway, "dev", interface]).await?)?;
    let is_bad = |state: &Value| matches!(state.as_str(), Some("FAILED" | "INCOMPLETE"));
    let is_known = |entry: &Value| !entry["state"].as_array().is_some_and(|states| states.iter().any(is_bad));
    Ok(known.iter().any(is_known))
}

/// Networks in range by name. Access points sharing a name count as one.
async fn scan(again: bool) -> Done<IndexMap<String, Found>> {
    let rescan = if again { "yes" } else { "no" };
    let args = ["-t", "-f", "IN-USE,SIGNAL,SECURITY,SSID", "device", "wifi", "list", "--rescan", rescan];
    let out = run_for(SCAN_TIMEOUT, "nmcli", &args).await?;
    let mut found: IndexMap<String, Found> = IndexMap::new();
    for [in_use, signal, security, ssid] in columns(&out).filter(|row| !row[3].is_empty()) {
        let kinds = security.split_whitespace().filter(|kind| *kind != "--").map(String::from).collect();
        let network = found.entry(ssid).or_insert(Found { signal: 0, active: false, security: kinds });
        network.signal = network.signal.max(signal.parse().unwrap_or(0));
        network.active |= in_use == "*";
    }
    Ok(found)
}

/// UUIDs of the saved profiles, by network name.
async fn profiles() -> Done<IndexMap<String, Vec<String>>> {
    let mut saved: IndexMap<String, Vec<String>> = IndexMap::new();
    let out = run("nmcli", &["-t", "-f", "UUID,TYPE", "connection", "show"]).await?;
    for [uuid, _] in columns(&out).filter(|[_, kind]| kind == WIFI) {
        // Showing one profile prints "field:value", and only -e no is sure to leave the value alone.
        let args = ["-t", "-e", "no", "-f", "802-11-wireless.ssid", "connection", "show", "uuid", &uuid];
        let profile = run("nmcli", &args).await?;
        let ssid = profile.strip_suffix('\n').unwrap_or(&profile).split_once(':').map_or("", |(_, name)| name);
        saved.entry(ssid.into()).or_default().push(uuid);
    }
    Ok(saved)
}

/// The profile in use.
async fn active() -> Done<Option<String>> {
    let out = run("nmcli", &["-t", "-f", "UUID,TYPE", "connection", "show", "--active"]).await?;
    Ok(columns(&out).find(|[_, kind]| kind == WIFI).map(|[uuid, _]| uuid))
}

/// The state of every Wi-Fi interface.
async fn interfaces() -> Done<IndexMap<String, String>> {
    let out = run("nmcli", &["-t", "-f", "DEVICE,TYPE,STATE", "device"]).await?;
    Ok(columns(&out).filter(|[_, kind, _]| kind == "wifi").map(|[name, _, state]| (name, state)).collect())
}

async fn is_automatic(uuid: &str) -> Done<bool> {
    let out = run("nmcli", &["-t", "-f", "connection.autoconnect", "connection", "show", "uuid", uuid]).await?;
    Ok(out.trim().ends_with(":yes"))
}

async fn set_automatic(uuid: &str, on: bool) -> Done<()> {
    let on = if on { "yes" } else { "no" };
    run("nmcli", &["connection", "modify", "uuid", uuid, "connection.autoconnect", on]).await.map(drop)
}

async fn up(uuid: &str) -> Done<()> {
    let wait = CONNECT_WAIT.as_secs().to_string();
    let args = ["--wait", &wait, "connection", "up", "uuid", uuid];
    run_for(CONNECT_WAIT + Duration::from_secs(5), "nmcli", &args).await.map(drop)
}

async fn add(ssid: &str, key_type: &str, password: &str) -> Done<String> {
    // It must not connect by itself until it has worked once. If the power goes out before that,
    // the device comes back on the previous network.
    let mut args = vec!["connection", "add", "type", "wifi", "con-name", ssid, "ifname", "*", "ssid", ssid];
    args.extend(["connection.autoconnect", "no"]);
    if !key_type.is_empty() {
        args.extend(["wifi-sec.key-mgmt", key_type, "wifi-sec.psk", password]);
    }
    let problem = "네트워크를 저장하지 못했습니다";
    let out = run_or(problem, "nmcli", &args).await?;
    added_profile(&out).map(String::from).ok_or_else(|| DeviceError(problem.into()))
}

async fn delete(uuid: &str) -> Done<()> {
    run("nmcli", &["connection", "delete", "uuid", uuid]).await.map(drop)
}

/// How the traffic leaves this device.
async fn route() -> Done<Option<Route>> {
    let routes = read_json::<Route>(&run("ip", &["-j", "-4", "route", "show", "default"]).await?)?;
    Ok(routes.into_iter().min_by_key(|route| route.metric))
}

/// Whether a Wi-Fi is connected, even if a cable carries the traffic.
pub async fn is_joined() -> Done<bool> {
    Ok(interfaces().await?.values().any(|state| state == "connected"))
}

pub async fn router_answers() -> Done<bool> {
    match route().await? {
        Some(Route { dev, gateway: Some(gateway), .. }) => answers(&gateway, &dev).await,
        _ => Ok(false),
    }
}

pub async fn networks(rescan: bool) -> Done<Vec<Network>> {
    let (found, saved) = (scan(rescan).await?, profiles().await?);
    let network = |(ssid, found): (String, Found)| Network {
        signal: found.signal,
        secured: !found.security.is_empty(),
        supported: found.key_type().is_some(),
        saved: saved.contains_key(&ssid),
        active: found.active,
        ssid,
    };
    let mut networks: Vec<Network> = found.into_iter().map(network).collect();
    networks.sort_by_key(|network| (!network.active, !network.saved, Reverse(network.signal)));
    Ok(networks)
}

pub async fn wifi() -> Done<Wifi> {
    let on = run("nmcli", &["radio", "wifi"]).await?.trim() == "enabled";
    let mut profiles = profiles().await?;
    profiles.sort_unstable_keys();
    let mut saved = Vec::new();
    for (ssid, uuids) in &profiles {
        let mut automatic = false;
        for uuid in uuids {
            automatic |= is_automatic(uuid).await?;
        }
        saved.push(Saved { ssid: ssid.clone(), automatic });
    }
    let uuid = if on { active().await? } else { None };
    let current = match uuid
        .and_then(|uuid| profiles.iter().find(|(_, uuids)| uuids.contains(&uuid)).map(|(ssid, _)| (ssid, uuid.clone())))
    {
        Some((ssid, uuid)) => Some(current(ssid, &uuid).await?),
        None => None,
    };
    Ok(Wifi { on, current, saved })
}

async fn current(ssid: &str, uuid: &str) -> Done<Current> {
    let interface = interfaces().await?.into_iter().find(|(_, state)| state.starts_with("connect"));
    let mut details: IndexMap<String, Vec<String>> = IndexMap::new();
    if let Some((name, _)) = &interface {
        let fields = "GENERAL.HWADDR,IP4.ADDRESS,IP4.GATEWAY,IP4.DNS";
        let out = run("nmcli", &["-t", "-e", "no", "-f", fields, "device", "show", name]).await?;
        for (name, value) in out.lines().filter_map(|line| line.split_once(':')) {
            // Several values are numbered, as in IP4.DNS[1].
            if !value.is_empty() && value != "--" {
                let name = name.split('[').next().unwrap_or(name);
                details.entry(name.into()).or_default().push(value.into());
            }
        }
    }
    let found = scan(false).await?.swap_remove(ssid);
    let first = |name: &str| details.get(name).and_then(|values| values.first()).cloned();
    Ok(Current {
        ssid: ssid.into(),
        connected: interface.is_some_and(|(_, state)| state == "connected"),
        automatic: is_automatic(uuid).await?,
        signal: found.as_ref().map(|found| found.signal),
        security: found.map(|found| Vec::from_iter(found.security).join(" ")).unwrap_or_default(),
        address: first("IP4.ADDRESS").map(|address| address.split('/').next().unwrap_or_default().into()),
        gateway: first("IP4.GATEWAY"),
        dns: details.get("IP4.DNS").cloned().unwrap_or_default(),
        hardware: first("GENERAL.HWADDR"),
    })
}

/// Changes the Wi-Fi, one change at a time.
#[derive(Default)]
pub struct DeviceControl {
    changing: Mutex<()>,
}

impl DeviceControl {
    pub async fn switch_wifi(&self, on: bool) -> Done<()> {
        let _alone = self.changing.lock().await;
        let (word, problem) = if on {
            ("on", "와이파이를 켜지 못했습니다")
        } else {
            ("off", "와이파이를 끄지 못했습니다")
        };
        run_or(problem, "nmcli", &["radio", "wifi", word]).await.map(drop)
    }

    /// Leaves the Wi-Fi. NetworkManager then joins none by itself.
    pub async fn disconnect(&self) -> Done<()> {
        let _alone = self.changing.lock().await;
        for (name, _) in interfaces().await?.iter().filter(|(_, state)| state.starts_with("connect")) {
            run_or("연결을 끊지 못했습니다", "nmcli", &["device", "disconnect", name]).await?;
        }
        Ok(())
    }

    pub async fn set_automatic(&self, ssid: &str, on: bool) -> Done<()> {
        let _alone = self.changing.lock().await;
        let Some(uuids) = profiles().await?.swap_remove(ssid) else {
            return refused("저장된 네트워크가 아닙니다");
        };
        for uuid in uuids {
            set_automatic(&uuid, on).await.or_else(|_| refused("자동 연결을 바꾸지 못했습니다"))?;
        }
        Ok(())
    }

    /// Joins a network, or goes back to the previous one if that fails.
    pub async fn connect(&self, ssid: &str, password: Option<&str>) -> Done<()> {
        let _alone = self.changing.lock().await;
        let Some(network) = scan(false).await?.swap_remove(ssid) else {
            return refused("네트워크를 찾을 수 없습니다");
        };
        if network.active && password.is_none() {
            return Ok(());
        }
        let Some(key_type) = network.key_type() else {
            return refused("이 보안 방식은 지원하지 않습니다");
        };
        let old = profiles().await?.swap_remove(ssid).unwrap_or_default();
        let previous = active().await?;
        let (uuid, is_new) = match old.first().filter(|_| password.is_none()) {
            Some(uuid) => (uuid.clone(), false),
            None => {
                let password = password.unwrap_or_default();
                if !key_type.is_empty() && !is_password(password) {
                    return refused("비밀번호는 영문, 숫자, 기호로 8자 이상이어야 합니다");
                }
                (add(ssid, key_type, password).await?, true)
            }
        };
        let mut joined = up(&uuid).await;
        if joined.is_ok() && is_new {
            joined = set_automatic(&uuid, true).await;
        }
        if let Err(error) = joined {
            let mut message = explain(&error).to_owned();
            if is_new {
                let _ = delete(&uuid).await; // A leftover profile does no harm.
            }
            if let Some(previous) = previous
                && up(&previous).await.is_err()
            {
                message += ". 이전 네트워크로도 돌아가지 못했습니다";
            }
            return refused(message);
        }
        if is_new {
            for replaced in old {
                let _ = delete(&replaced).await;
            }
        }
        Ok(())
    }

    pub async fn link(&self) -> Done<Link> {
        if self.changing.try_lock().is_err() {
            return Ok(Link::Busy);
        }
        let wifi = interfaces().await?;
        let has = |state: &str| wifi.values().any(|other| other == state);
        if let Some(route) = route().await? {
            let is_wifi = wifi.get(&route.dev).is_some_and(|state| state == "connected");
            return match route.gateway.filter(|_| is_wifi) {
                Some(gateway) if !answers(&gateway, &route.dev).await? => Ok(Link::Dead),
                _ => Ok(Link::Fine),
            };
        }
        if wifi.values().any(|state| state.starts_with("connecting")) {
            return Ok(Link::Busy);
        }
        Ok(if has("disconnected") && !has("connected") { Link::Lost } else { Link::Fine })
    }

    /// Joins the current network again. Without one, the strongest saved network that can be joined.
    pub async fn reconnect(&self) -> Done<()> {
        let _alone = self.changing.lock().await;
        let mut choices = Vec::new();
        if let Some(current) = active().await? {
            choices.push(current);
        } else {
            let (mut found, saved) = (scan(true).await?, profiles().await?);
            found.sort_by_key(|_, network| Reverse(network.signal));
            let near: Vec<String> = found.keys().filter_map(|ssid| saved.get(ssid)).flatten().cloned().collect();
            for uuid in near {
                if is_automatic(&uuid).await? {
                    choices.push(uuid);
                }
            }
        }
        let mut problem = "저장된 네트워크를 찾을 수 없습니다";
        for uuid in choices {
            match up(&uuid).await {
                Ok(()) => return Ok(()),
                Err(error) => problem = explain(&error),
            }
        }
        refused(problem)
    }

    pub async fn forget(&self, ssid: &str) -> Done<()> {
        let _alone = self.changing.lock().await;
        for uuid in profiles().await?.swap_remove(ssid).unwrap_or_default() {
            delete(&uuid).await.or_else(|_| refused("네트워크를 삭제하지 못했습니다"))?;
        }
        Ok(())
    }
}

pub async fn reboot() -> Done<()> {
    run_or("기기를 재부팅하지 못했습니다", "systemctl", &["reboot"]).await.map(drop)
}

pub async fn power_off() -> Done<()> {
    run_or("전원을 끄지 못했습니다", "systemctl", &["poweroff"]).await.map(drop)
}

/// About the machine. What it does not tell is null.
pub fn facts(root: &Path) -> Value {
    let read = |path: &str| {
        let text = std::fs::read(root.join(path)).ok()?;
        let text = String::from_utf8_lossy(&text).trim_matches(['\0', '\n', ' ']).to_owned();
        Some(text).filter(|text| !text.is_empty())
    };
    let heat = read("sys/class/thermal/thermal_zone0/temp").and_then(|text| text.parse::<f64>().ok());
    let uptime = read("proc/uptime").and_then(|text| text.split_whitespace().next()?.parse::<f64>().ok());
    let disk = rustix::fs::statvfs(root).ok();
    json!({
        "model": read("proc/device-tree/model"),
        "temperature": heat.map(|heat| heat / 1000.0),
        "uptime": uptime.map(|seconds| seconds as u64),
        "disk_free": disk.as_ref().map(|disk| disk.f_bavail * disk.f_frsize),
        "disk_total": disk.as_ref().map(|disk| disk.f_blocks * disk.f_frsize),
    })
}

pub async fn is_reachable(host: &str) -> bool {
    let connect = tokio::net::TcpStream::connect((host, 443));
    timeout(REACH_TIMEOUT, connect).await.is_ok_and(|connected| connected.is_ok())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn terse_output() {
        assert_eq!(
            rows("*:70:WPA2:cafe\\: 2\\\\\n\n:5::\n"),
            [vec!["*", "70", "WPA2", "cafe: 2\\"], vec!["", "5", "", ""]]
        );
        let added = "Connection 'a (b)' (0f8fad5b-d9cb-469f-a165-70867728950e) successfully added.\n";
        assert_eq!(added_profile(added), Some("0f8fad5b-d9cb-469f-a165-70867728950e"));
        assert_eq!(added_profile("Connection 'a (b)' added."), None);
    }

    #[test]
    fn passwords() {
        for good in ["password", "with space ~", &"f".repeat(64), &"x".repeat(63)] {
            assert!(is_password(good), "{good}");
        }
        for bad in ["", "short", "한글비밀번호입니다", &"x".repeat(64), &"f".repeat(65), "tab\tinside"] {
            assert!(!is_password(bad), "{bad}");
        }
    }

    #[test]
    fn facts_of_a_machine_that_tells_little() {
        let root = std::env::temp_dir().join(format!("nookboard-facts-{}", crate::util::random_id()));
        std::fs::create_dir_all(root.join("sys/class/thermal/thermal_zone0")).unwrap();
        std::fs::create_dir_all(root.join("proc/device-tree")).unwrap();
        std::fs::write(root.join("sys/class/thermal/thermal_zone0/temp"), "48312\n").unwrap();
        std::fs::write(root.join("proc/device-tree/model"), "Raspberry Pi 5\0").unwrap();
        let facts = facts(&root);
        assert_eq!(
            (&facts["model"], &facts["temperature"], &facts["uptime"]),
            (&json!("Raspberry Pi 5"), &json!(48.312), &Value::Null)
        );
        std::fs::remove_dir_all(root).unwrap();
    }
}
