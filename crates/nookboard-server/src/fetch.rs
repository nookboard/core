//! Downloading a file.

use std::io::{self, Read};
use std::time::Duration;

use ureq::tls::{RootCerts, TlsConfig, TlsProvider};

const TIMEOUT: Duration = Duration::from_secs(20);
/// A slow connection may take a while, as long as it does not hang for ever.
const BODY_TIMEOUT: Duration = Duration::from_secs(300);

#[derive(Debug)]
pub enum FetchError {
    Status(u16),
    Unreachable(String),
    TooLarge,
}

impl From<io::Error> for FetchError {
    fn from(error: io::Error) -> Self {
        Self::Unreachable(error.to_string())
    }
}

fn read(source: impl Read, limit: u64) -> Result<Vec<u8>, FetchError> {
    let mut data = Vec::new();
    source.take(limit + 1).read_to_end(&mut data)?;
    if data.len() as u64 > limit { Err(FetchError::TooLarge) } else { Ok(data) }
}

fn download(url: &str, limit: u64) -> Result<Vec<u8>, FetchError> {
    if let Some(path) = url.strip_prefix("file://") {
        return read(std::fs::File::open(path)?, limit);
    }
    let tls = TlsConfig::builder().provider(TlsProvider::Rustls).root_certs(RootCerts::PlatformVerifier).build();
    let agent = ureq::Agent::config_builder()
        .tls_config(tls)
        .timeout_connect(Some(TIMEOUT))
        .timeout_recv_response(Some(TIMEOUT))
        .timeout_recv_body(Some(BODY_TIMEOUT))
        .build()
        .new_agent();
    match agent.get(url).call() {
        Ok(mut response) => read(response.body_mut().as_reader(), limit),
        Err(ureq::Error::StatusCode(status)) => Err(FetchError::Status(status)),
        Err(error) => Err(FetchError::Unreachable(error.to_string())),
    }
}

/// Downloads a file without keeping anything else waiting.
pub async fn fetch(url: String, limit: u64) -> Result<Vec<u8>, FetchError> {
    tokio::task::spawn_blocking(move || download(&url, limit)).await.map_err(io::Error::other)?
}
