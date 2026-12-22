"""Who may talk to the dashboard: LAN filtering, pairing codes and paired devices."""

import hashlib
import ipaddress
import json
import logging
import secrets
import socket
import time
from pathlib import Path

from pydantic import BaseModel, TypeAdapter

from .config import write_private

log = logging.getLogger(__name__)

CODE_LIFETIME = 300
MAX_ATTEMPTS = 5


def is_loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def is_lan(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return False


def is_local_name(host: str) -> bool:
    """Accept only names that public DNS cannot point here, which stops DNS rebinding."""
    host = host.lower()
    return host in ("localhost", socket.gethostname().lower()) or host.endswith(".local") or is_lan(host)


def screen_token(path: Path) -> str:
    """The secret that only programs with access to the home folder can know. Made once."""
    try:
        if token := path.read_text():
            return token
    except FileNotFoundError:
        pass
    token = secrets.token_urlsafe(32)
    write_private(path, token)
    return token


def lan_address() -> str | None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            sock.connect(("10.255.255.255", 1))  # UDP connect only picks a route; nothing is sent.
        except OSError:
            return None
        address = sock.getsockname()[0]
    return None if is_loopback(address) else address


class Pairing:
    """At most one single-use code at a time. Wrong guesses close it."""

    def __init__(self):
        self._id: str | None = None
        self._code = ""
        self._expires = 0.0
        self._attempts = 0

    @property
    def id(self) -> str | None:
        if self._id and time.monotonic() >= self._expires:
            self.close()
        return self._id

    def open(self) -> str:
        self._id = secrets.token_hex(4)
        self._code = f"{secrets.randbelow(10**6):06}"
        self._expires = time.monotonic() + CODE_LIFETIME
        self._attempts = 0
        return self._code

    def close(self) -> None:
        self._id = None

    def redeem(self, code: str) -> bool:
        if self.id is None:
            return False
        if secrets.compare_digest(code.encode(), self._code.encode()):
            self.close()
            return True
        self._attempts += 1
        if self._attempts >= MAX_ATTEMPTS:
            self.close()
        return False


class Device(BaseModel):
    id: str
    name: str
    created: int
    token_hash: str


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Devices:
    _adapter = TypeAdapter(list[Device])

    def __init__(self, path: Path):
        self.path = path
        self.items: list[Device] = []
        self.error: str | None = None
        if path.exists():
            try:
                self.items = self._adapter.validate_json(path.read_bytes())
            except (OSError, ValueError) as exc:
                log.error("devices %s ignored: %s", path, exc)
                self.error = str(exc)

    def _save(self, items: list[Device]) -> None:
        write_private(self.path, json.dumps([d.model_dump() for d in items], ensure_ascii=False, indent=2))
        self.items = items

    def add(self, name: str) -> str:
        """Register a device and return its token. Only the token's hash is stored."""
        token = secrets.token_urlsafe(32)
        device = Device(id=secrets.token_hex(4), name=name, created=int(time.time()), token_hash=_hash(token))
        self._save([*self.items, device])
        return token

    def remove(self, device_id: str) -> bool:
        kept = [d for d in self.items if d.id != device_id]
        if len(kept) == len(self.items):
            return False
        self._save(kept)
        return True

    def find(self, token: str | None) -> Device | None:
        if not token:
            return None
        digest = _hash(token)
        return next((d for d in self.items if secrets.compare_digest(d.token_hash, digest)), None)
