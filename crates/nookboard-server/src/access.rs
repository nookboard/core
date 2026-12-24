//! Who may talk to the dashboard: LAN filtering, pairing codes and paired devices.

use std::io;
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr, UdpSocket};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use serde::{Deserialize, Serialize};

use crate::config::read_file;
use crate::files::write_private;
use crate::log;
use crate::util::{random_code, random_id, random_token, same_secret, sha256};

pub const CODE_LIFETIME: Duration = Duration::from_secs(300);
const MAX_ATTEMPTS: u32 = 5;

/// Networks that no address on the internet belongs to, and the few exceptions inside them.
///
/// The same as Python's `is_private`, which decided this before.
const PRIVATE_V4: [([u8; 4], u32); 14] = [
    ([0, 0, 0, 0], 8),
    ([10, 0, 0, 0], 8),
    ([127, 0, 0, 0], 8),
    ([169, 254, 0, 0], 16),
    ([172, 16, 0, 0], 12),
    ([192, 0, 0, 0], 24),
    ([192, 0, 0, 170], 31),
    ([192, 0, 2, 0], 24),
    ([192, 168, 0, 0], 16),
    ([198, 18, 0, 0], 15),
    ([198, 51, 100, 0], 24),
    ([203, 0, 113, 0], 24),
    ([240, 0, 0, 0], 4),
    ([255, 255, 255, 255], 32),
];
const PUBLIC_V4: [([u8; 4], u32); 2] = [([192, 0, 0, 9], 32), ([192, 0, 0, 10], 32)];
const PRIVATE_V6: [(&str, u32); 10] = [
    ("::1", 128),
    ("::", 128),
    ("64:ff9b:1::", 48),
    ("100::", 64),
    ("2001::", 23),
    ("2001:db8::", 32),
    ("2002::", 16),
    ("3fff::", 20),
    ("fc00::", 7),
    ("fe80::", 10),
];
const PUBLIC_V6: [(&str, u32); 6] = [
    ("2001:1::1", 128),
    ("2001:1::2", 128),
    ("2001:3::", 32),
    ("2001:4:112::", 48),
    ("2001:20::", 28),
    ("2001:30::", 28),
];

fn is_private(address: IpAddr) -> bool {
    match address.to_canonical() {
        IpAddr::V4(address) => {
            let within = |(net, bits): &([u8; 4], u32)| {
                (u32::from(address) ^ u32::from(Ipv4Addr::from(*net))) >> (32 - bits) == 0
            };
            PRIVATE_V4.iter().any(within) && !PUBLIC_V4.iter().any(within)
        }
        IpAddr::V6(address) => {
            let within = |(net, bits): &(&str, u32)| {
                let net: Ipv6Addr = net.parse().expect("a network above");
                (u128::from(address) ^ u128::from(net)) >> (128 - bits) == 0
            };
            PRIVATE_V6.iter().any(within) && !PUBLIC_V6.iter().any(within)
        }
    }
}

pub fn is_loopback(address: IpAddr) -> bool {
    address.to_canonical().is_loopback()
}

pub fn is_lan(address: IpAddr) -> bool {
    is_private(address)
}

/// The name in a Host header, without the port.
fn name_of(host: &str) -> &str {
    match host.strip_prefix('[').and_then(|rest| rest.split_once(']')) {
        Some((address, _)) => address,
        None => host.split(':').next().unwrap_or_default(),
    }
}

/// Accepts only names that public DNS cannot point here, which stops DNS rebinding.
pub fn is_local_name(host: &str) -> bool {
    let name = name_of(host).to_lowercase();
    name == "localhost"
        || name == hostname().to_lowercase()
        || name.ends_with(".local")
        || name.parse().is_ok_and(is_lan)
}

pub fn hostname() -> String {
    rustix::system::uname().nodename().to_string_lossy().into_owned()
}

/// The secret that only programs with access to the home folder can know. Made once.
pub fn screen_token(path: &Path) -> io::Result<String> {
    match std::fs::read_to_string(path) {
        Ok(token) if !token.is_empty() => return Ok(token),
        Err(error) if error.kind() != io::ErrorKind::NotFound => return Err(error),
        _ => {}
    }
    let token = random_token();
    write_private(path, &token)?;
    Ok(token)
}

/// The address that phones in the same network can use.
pub fn lan_address() -> Option<IpAddr> {
    let socket = UdpSocket::bind("0.0.0.0:0").ok()?;
    socket.connect("10.255.255.255:1").ok()?; // This only picks a route; nothing is sent.
    Some(socket.local_addr().ok()?.ip()).filter(|address| !is_loopback(*address))
}

struct Code {
    id: String,
    digits: String,
    expires: Instant,
    attempts: u32,
}

/// At most one single-use code at a time. Wrong guesses close it.
#[derive(Default)]
pub struct Pairing(Option<Code>);

impl Pairing {
    pub fn id(&mut self, now: Instant) -> Option<&str> {
        self.0.take_if(|code| now >= code.expires);
        self.0.as_ref().map(|code| code.id.as_str())
    }

    /// Returns the id and the code itself.
    pub fn open(&mut self, now: Instant) -> (String, String) {
        let code = Code { id: random_id(), digits: random_code(), expires: now + CODE_LIFETIME, attempts: 0 };
        let shown = (code.id.clone(), code.digits.clone());
        self.0 = Some(code);
        shown
    }

    pub fn close(&mut self) {
        self.0 = None;
    }

    pub fn redeem(&mut self, digits: &str, now: Instant) -> bool {
        self.id(now);
        let Some(code) = &mut self.0 else { return false };
        let is_right = same_secret(digits, &code.digits);
        code.attempts += 1;
        if is_right || code.attempts >= MAX_ATTEMPTS {
            self.close();
        }
        is_right
    }
}

/// A paired phone or computer. Only the token's hash is stored.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Device {
    pub id: String,
    pub name: String,
    pub created: i64,
    token_hash: String,
}

pub struct Devices {
    path: PathBuf,
    pub items: Vec<Device>,
    pub error: Option<String>,
}

impl Devices {
    pub fn new(path: &Path) -> Self {
        let mut devices = Self { path: path.into(), items: Vec::new(), error: None };
        if path.exists() {
            match read_file(path) {
                Ok(items) => devices.items = items,
                Err(error) => {
                    log!("devices {} ignored: {error}", path.display());
                    devices.error = Some(error.to_string());
                }
            }
        }
        devices
    }

    fn save(&mut self, items: Vec<Device>) -> io::Result<()> {
        write_private(&self.path, &serde_json::to_string_pretty(&items)?)?;
        self.items = items;
        Ok(())
    }

    /// Registers a device and returns its token.
    pub fn add(&mut self, name: String) -> io::Result<String> {
        let token = random_token();
        let created = SystemTime::now().duration_since(UNIX_EPOCH).map_or(0, |time| time.as_secs() as i64);
        let mut items = self.items.clone();
        items.push(Device { id: random_id(), name, created, token_hash: sha256(&token) });
        self.save(items).map(|()| token)
    }

    pub fn remove(&mut self, id: &str) -> io::Result<bool> {
        let kept: Vec<Device> = self.items.iter().filter(|device| device.id != id).cloned().collect();
        if kept.len() == self.items.len() {
            return Ok(false);
        }
        self.save(kept).map(|()| true)
    }

    pub fn find(&self, token: &str) -> Option<&Device> {
        let hash = sha256(token);
        self.items.iter().find(|device| !token.is_empty() && same_secret(&device.token_hash, &hash))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn addresses() {
        for lan in [
            "192.168.0.5",
            "10.0.0.1",
            "172.31.0.1",
            "127.0.0.1",
            "169.254.1.1",
            "::1",
            "fe80::1",
            "fd00::1",
            "::ffff:192.168.0.5",
        ] {
            assert!(is_lan(lan.parse().unwrap()), "{lan}");
        }
        for public in
            ["8.8.8.8", "172.32.0.1", "192.0.0.9", "2606:4700::1", "::ffff:8.8.8.8", "100.64.0.1", "2001:4:112::1"]
        {
            assert!(!is_lan(public.parse().unwrap()), "{public}");
        }
    }

    #[test]
    fn names() {
        for local in
            ["localhost", "LOCALHOST:8080", "pi.local", "192.168.0.5:8080", "[::1]:8080", "[fe80::1]", &hostname()]
        {
            assert!(is_local_name(local), "{local}");
        }
        for other in ["", "evil.com", "192.168.0.5.evil.com", "8.8.8.8", "local", "[2606:4700::1]:80"] {
            assert!(!is_local_name(other), "{other}");
        }
    }

    #[test]
    fn a_code_works_once_and_not_for_ever() {
        let (mut pairing, now) = (Pairing::default(), Instant::now());
        assert!(!pairing.redeem("", now));
        let (id, code) = pairing.open(now);
        assert_eq!(pairing.id(now), Some(id.as_str()));
        assert!(pairing.redeem(&code, now) && !pairing.redeem(&code, now));

        let (_, code) = pairing.open(now);
        assert!(!pairing.redeem(&code, now + CODE_LIFETIME) && pairing.id(now).is_none());
    }

    #[test]
    fn guessing_closes_the_code() {
        let (mut pairing, now) = (Pairing::default(), Instant::now());
        let (_, code) = pairing.open(now);
        for _ in 0..MAX_ATTEMPTS {
            assert!(!pairing.redeem("wrong", now));
        }
        assert!(!pairing.redeem(&code, now));
    }
}
