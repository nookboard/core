# The same system as on a Pi, with what builds and tests both servers. For verify-port.sh.
FROM debian:trixie
COPY deploy/packages.txt requirements-old.txt rust-toolchain.toml /setup/
RUN apt-get update && apt-get install -y --no-install-recommends $(cat /setup/packages.txt) ca-certificates iproute2 procps git \
    rustup gcc libc6-dev qemu-user crossbuild-essential-arm64 crossbuild-essential-armhf crossbuild-essential-amd64 \
    systemd systemd-sysv dbus-user-session labwc sudo
RUN cd /setup && rustc --version
RUN python3 -m venv /venv && /venv/bin/pip install -q -r /setup/requirements-old.txt pytest pytest-xdist httpx
COPY fonts /root/.local/share/nookboard/fonts
RUN cd /root/.local/share/nookboard/fonts && ls *.woff2 | xargs -P 8 -n 1 woff2_decompress && rm *.woff2
RUN useradd -m pi && mkdir -p /var/lib/systemd/linger && touch /var/lib/systemd/linger/pi && mkdir -p -m 700 /run/user/0
ENV CARGO_TARGET_DIR=/target PYTHONDONTWRITEBYTECODE=1
WORKDIR /src
CMD ["/sbin/init"]
