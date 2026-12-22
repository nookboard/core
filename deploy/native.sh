#!/bin/sh
# Show the native display on the Pi's screen, also from SSH. Options go to nookboard.native.
# Requires: sudo apt install gir1.2-gtk-4.0 python3-gi-cairo woff2
set -eu
core=$(cd "$(dirname "$0")/.." && pwd)
fonts="$HOME/.local/share/nookboard/fonts"
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}" WAYLAND_DISPLAY="${WAYLAND_DISPLAY:-wayland-0}"

# Pango cannot read WOFF2, so keep an unpacked copy of the core's fonts.
mkdir -p "$fonts"
for source in "$core"/nookboard/static/fonts/*.woff2; do
  name=$(basename "$source" .woff2)
  [ "$fonts/$name.ttf" -nt "$source" ] && continue
  cp "$source" "$fonts/"
  woff2_decompress "$fonts/$name.woff2"
  rm "${fonts:?}/${name:?}.woff2"
done

cd "$core"
exec /usr/bin/python3 -B -m nookboard.native "$@"
