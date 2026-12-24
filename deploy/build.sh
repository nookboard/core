#!/bin/sh
# Build the server into bin/, where nookboard/__main__.py looks for it: for every kind of processor, as in a release,
# or with --here only for this machine.
# Requires rustup, and on Debian: crossbuild-essential-arm64 crossbuild-essential-armhf crossbuild-essential-amd64
set -eu
cd "$(dirname "$0")/.."

# Not in place, because a program that runs cannot be written to.
put() {
  mkdir -p "bin/$2"
  cp "$1/release/nookboard" "bin/$2/.nookboard"
  mv "bin/$2/.nookboard" "bin/$2/nookboard"
}

output=${CARGO_TARGET_DIR:-target}
if [ "${1:-}" = --here ]; then
  cargo build --release --locked
  put "$output" "$(uname -m)"
  exit
fi
targets="aarch64-unknown-linux-musl armv7-unknown-linux-musleabihf x86_64-unknown-linux-musl"
for target in $targets; do
  rustup target add "$target"
  set -- "$@" --target "$target"
done
cargo build --release --locked "$@"
for target in $targets; do
  case $target in
    armv7-*) put "$output/$target" armv7l ;;
    *) put "$output/$target" "${target%%-*}" ;;
  esac
done
