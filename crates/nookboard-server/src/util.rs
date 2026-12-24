//! Small things that several modules need.

use std::sync::{Mutex, MutexGuard, PoisonError};

use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use sha2::{Digest, Sha256};

/// This version, as in `nookboard/__init__.py`.
pub const VERSION: &str = env!("NOOKBOARD_VERSION");

/// Writes one line to the journal.
#[macro_export]
macro_rules! log {
    ($($text:tt)*) => { eprintln!($($text)*) };
}

/// Locks a value. One failed request must not end all later ones, so a poisoned lock is used as it is.
pub fn lock<T>(value: &Mutex<T>) -> MutexGuard<'_, T> {
    value.lock().unwrap_or_else(PoisonError::into_inner)
}

pub fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

pub fn sha256(data: impl AsRef<[u8]>) -> String {
    hex(&Sha256::digest(data))
}

fn random<const N: usize>() -> [u8; N] {
    let mut bytes = [0; N];
    getrandom::fill(&mut bytes).expect("the system has random numbers");
    bytes
}

/// A short id that nobody else uses.
pub fn random_id() -> String {
    hex(&random::<4>())
}

/// A secret that cannot be guessed.
pub fn random_token() -> String {
    URL_SAFE_NO_PAD.encode(random::<32>())
}

/// Six random digits, each number as likely as any other.
pub fn random_code() -> String {
    const CODES: u32 = 1_000_000;
    loop {
        let number = u32::from_ne_bytes(random());
        if number < u32::MAX / CODES * CODES {
            return format!("{:06}", number % CODES);
        }
    }
}

/// Compares secrets without telling by the time it takes how much of them was right.
pub fn same_secret(a: &str, b: &str) -> bool {
    let differences = a.bytes().zip(b.bytes()).fold(0, |found, (x, y)| std::hint::black_box(found | (x ^ y)));
    a.len() == b.len() && differences == 0
}

/// The parts of a version, for comparing: 0.10.0 is newer than 0.9.0.
pub fn numbers(version: &str) -> Option<Vec<u64>> {
    version.split('.').map(|part| part.parse().ok()).collect()
}

/// Whether this looks like 1.2.3.
pub fn is_version(text: &str) -> bool {
    let is_number = |part: &str| !part.is_empty() && part.bytes().all(|b| b.is_ascii_digit());
    text.split('.').count() == 3 && text.split('.').all(is_number)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn secrets() {
        assert!(same_secret("abc", "abc") && same_secret("", ""));
        assert!(!same_secret("abc", "abd") && !same_secret("abc", "ab") && !same_secret("", "a"));
        assert_eq!(random_token().len(), 43);
        assert!(random_code().len() == 6 && random_id().len() == 8);
    }

    #[test]
    fn versions() {
        assert!(numbers("0.10.0") > numbers("0.9.0"));
        assert!(is_version(VERSION) && !is_version("1.2") && !is_version("1.2.x") && !is_version("1..2"));
    }
}
