#!/bin/sh
# Start Nookboard and its full-screen display at login. Safe to run again.
set -eu
core=$(cd "$(dirname "$0")/.." && pwd)
units="$HOME/.config/systemd/user"
mkdir -p "$units" "$HOME/.config/autostart"
for unit in nookboard.service nookboard-kiosk.service; do
  sed "s|@CORE@|$core|g" "$core/deploy/$unit" > "$units/$unit"
done
cp "$core/deploy/nookboard-kiosk.desktop" "$HOME/.config/autostart/"
systemctl --user daemon-reload
systemctl --user enable nookboard.service
