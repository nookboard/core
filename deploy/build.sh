#!/bin/sh
# Build the server for every kind of processor into bin/, where nookboard/__main__.py looks for it.
# Requires rustup, and on Debian: crossbuild-essential-arm64 crossbuild-essential-armhf crossbuild-essential-amd64
set -eu
cd "$(dirname "$0")/.."
targets="aarch64-unknown-linux-musl armv7-unknown-linux-musleabihf x86_64-unknown-linux-musl"
for target in $targets; do
  rustup target add "$target"
  set -- "$@" --target "$target"
done
cargo build --release --locked "$@"
for target in $targets; do
  case $target in
    armv7-*) machine=armv7l ;;
    *) machine=${target%%-*} ;;
  esac
  install -D "${CARGO_TARGET_DIR:-target}/$target/release/nookboard" "bin/$machine/nookboard"
done
