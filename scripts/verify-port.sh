#!/bin/bash
# Compare the Rust server with the last Python one, and rehearse updating from it. See docs/rust-port.md.
#
#   scripts/verify-port.sh [folder of the plugins repository] [last commit with the Python server]
#
# Needs Docker, and takes the last commit: changes that are not committed are not looked at.
set -euo pipefail
core=$(cd "$(dirname "$0")/.." && pwd)
plugins=$(cd "${1:-$core/../plugins}" && pwd)
python=${2:-9818986}
work=$(mktemp -d)
image=nookboard-verify
started=()
finish() {
  [ ${#started[@]} -eq 0 ] || docker rm -f "${started[@]}" > /dev/null 2>&1 || true
  rm -rf "$work"
}
trap finish EXIT

# Both cores as they were committed, beside each other.
mkdir -p "$work"/{setup,old,new,releases,logs}
git -C "$core" archive "$python" | tar -x -C "$work/old"
git clone -q "$core" "$work/new"
cp -r "$work/new/deploy" "$work/new/rust-toolchain.toml" "$work/new/nookboard/static/fonts" "$work/setup/"
cp "$work/old/requirements.txt" "$work/setup/requirements-old.txt"
cp -r "$plugins" "$work/plugins"
docker build -q -t $image -f "$work/new/scripts/port/Dockerfile" "$work/setup" > /dev/null

here=(-v "$work:/src" -v nookboard-verify-target:/target -v nookboard-verify-cargo:/root/.cargo/registry)
inside() { docker run --rm --privileged "${here[@]}" --tmpfs /tmp:exec -w /src/new $image bash -c "$1" < /dev/null; }

echo "Building"
inside "cargo fmt --all --check && cargo clippy -q --all-targets -- -D warnings && cargo test -q 2>&1 | grep 'test result' &&
  deploy/build.sh > /src/logs/build 2>&1 || { tail -30 /src/logs/build; exit 1; }
  HOME=/tmp qemu-arm bin/armv7l/nookboard check && HOME=/tmp qemu-x86_64 bin/x86_64/nookboard check
  # The release that would be published, and the last one with the Python server.
  git config --global --add safe.directory '*'
  python3 -B deploy/release.py > /src/logs/publish && mv dist/nookboard.tar.gz /src/releases/new.tar.gz && mv dist/release.json /src/releases/new.json
  ls -l /src/releases/new.tar.gz | cut -d' ' -f5-"
(cd "$work/old" && tar -czf "$work/releases/old.tar.gz" nookboard deploy requirements.txt)
python3 - "$work" <<'PY'
import json, pathlib, re, sys
work = pathlib.Path(sys.argv[1])
version = re.search('"(.+)"', (work / "old/nookboard/__init__.py").read_text())[1]
packages = (work / "old/deploy/packages.txt").read_text().split()
(work / "releases/old.json").write_text(json.dumps({"version": version, "packages": packages, "notes": ""}))
PY
chmod -R a+rX "$work"

# Each in a container of its own, so that they can run at the same time.
names=() ids=()
check() { inside "$2" > "$work/logs/$1" 2>&1 & names+=("$1") ids+=($!); }
# systemd needs a container that starts with it.
rehearse() {
  local id
  id=$(docker run -d --privileged -v "$work:/src:ro" --tmpfs /run --tmpfs /tmp:exec $image)
  started+=("$id")
  docker exec "$id" bash -c '
    until systemctl is-active -q user@$(id -u pi); do sleep 0.2; done
    exec runuser -u pi -- env XDG_RUNTIME_DIR=/run/user/$(id -u pi) HOME=/home/pi bash -c "
      cd; systemd-run --user -q --unit=desktop -E WLR_BACKENDS=headless -E WLR_RENDERER=pixman labwc
      exec /venv/bin/python /src/new/scripts/port/rehearse.py /src/releases \"\$0\"" "$0"' "$1" < /dev/null > "$work/logs/$2" 2>&1 &
  names+=("$2") ids+=($!)
}
echo "Testing"
copy='cp -r /src/new /src/plugins /tmp/; cp -r /src/old /tmp/old; cd /tmp/new'
check views "$copy; /venv/bin/python scripts/port/compare_views.py /tmp/old bin/\$(uname -m)/nookboard /tmp/plugins"
check manifests "$copy; /venv/bin/python scripts/port/compare_plugins.py /tmp/old bin/\$(uname -m)/nookboard /tmp/plugins"
check answers "$copy; /venv/bin/python scripts/port/compare_servers.py /tmp/old /tmp/plugins"
check tests-rust "$copy; export CONTRACT_LOG=/tmp/log; /venv/bin/python -m pytest -q -rs -n 6 --tb=short -p no:cacheprovider &&
  python3 scripts/untested_routes.py tests/contract/routes.txt /tmp/log"
# The same tests, but with the Python server.
check tests-python "$copy; rm -r /tmp/old/tests; cp -r tests /tmp/old/; cd /tmp/old;
  /venv/bin/python -m pytest tests/contract -q -rs -n 6 --tb=short -p no:cacheprovider"
rehearse "there and back" update-and-back
rehearse "old crashes" recover-from-crash
rehearse "old hangs" recover-from-hang
rehearse "old misses this processor" recover-from-processor
rehearse "new lies" recover-from-wrong-version

failed=0
for i in "${!ids[@]}"; do
  if wait "${ids[$i]}"; then mark=ok; lines=4; else mark=FAILED failed=1; lines=60; fi
  echo; echo "== ${names[$i]}: $mark"; tail -n $lines "$work/logs/${names[$i]}"
  [ $mark = FAILED ] || ! grep -H SKIPPED "$work/logs/${names[$i]}" || true
done
exit $failed
