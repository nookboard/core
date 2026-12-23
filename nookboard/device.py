"""The device itself: its Wi-Fi, controlled through NetworkManager's nmcli, rebooting and powering off."""

import asyncio
import json
import os
import re
import shutil
from enum import Enum
from pathlib import Path
from typing import Any

from pydantic import BaseModel

TIMEOUT = 10
SCAN_TIMEOUT = 25
CONNECT_WAIT = 40
PING_WAIT = 2


class DeviceError(Exception):
    pass


class Link(Enum):
    FINE = "fine"  # Or not our business: a cable, Wi-Fi that is switched off, a network without a router.
    BUSY = "connecting"
    LOST = "not connected"
    DEAD = "connected, but the router does not answer"


class Network(BaseModel):
    ssid: str
    signal: int
    secured: bool
    supported: bool
    saved: bool
    active: bool


class Current(BaseModel):
    """The Wi-Fi in use, or the one that is being joined."""

    ssid: str
    connected: bool
    automatic: bool
    signal: int | None
    security: str
    address: str | None
    gateway: str | None
    dns: list[str]
    hardware: str | None


class Saved(BaseModel):
    ssid: str
    automatic: bool


class Wifi(BaseModel):
    on: bool
    current: Current | None
    saved: list[Saved]


class _Found(BaseModel):
    signal: int
    active: bool
    security: set[str]

    @property
    def key_mgmt(self) -> str | None:
        """The NetworkManager key type, "" for an open network or None if a password is not enough."""
        if not self.security:
            return ""
        if "802.1X" in self.security:
            return None
        if self.security & {"WPA1", "WPA2"}:
            return "wpa-psk"
        return "sae" if "WPA3" in self.security else None


async def run(command: str, *args: str, timeout: float = TIMEOUT) -> str:
    # Messages are matched below, so keep them in English.
    env = os.environ | {"LC_ALL": "C.UTF-8"}
    try:
        process = await asyncio.create_subprocess_exec(
            command, *args, env=env, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
    except OSError:
        raise DeviceError(f"{command}를 실행할 수 없습니다") from None
    try:
        out, err = await asyncio.wait_for(process.communicate(), timeout)
    except TimeoutError:
        process.kill()
        await process.wait()
        raise DeviceError("기기가 응답하지 않습니다") from None
    if process.returncode:
        raise DeviceError(err.decode(errors="replace").strip() or f"{command} 실행에 실패했습니다")
    return out.decode(errors="replace")


def rows(text: str) -> list[list[str]]:
    """Split nmcli's terse output, which escapes colons and backslashes inside a value."""
    return [
        [re.sub(r"\\(.)", r"\1", field) for field in re.findall(r"(?:^|:)((?:\\.|[^:\\])*)", line)]
        for line in text.splitlines() if line
    ]


def explain(error: str) -> str:
    if "Secrets were required" in error:
        return "비밀번호가 맞지 않습니다"
    if "could not be found" in error:
        return "네트워크를 찾을 수 없습니다"
    if "IP configuration could not be reserved" in error:
        return "공유기에서 IP 주소를 받지 못했습니다"
    return "연결하지 못했습니다"


def valid_password(password: str) -> bool:
    return bool(re.fullmatch(r"[ -~]{8,63}|[0-9a-fA-F]{64}", password))


async def answers(gateway: str, interface: str) -> bool:
    try:
        await run("ping", "-c", "1", "-W", str(PING_WAIT), "-I", interface, gateway)
        return True
    except DeviceError:
        pass
    # Some routers ignore pings, but none can work without telling its hardware address.
    known = json.loads(await run("ip", "-j", "neigh", "show", gateway, "dev", interface) or "[]")
    return any(not {"FAILED", "INCOMPLETE"} & set(entry.get("state", [])) for entry in known)


class DeviceControl:
    def __init__(self) -> None:
        self._changing = asyncio.Lock()

    async def _scan(self, rescan: bool) -> dict[str, _Found]:
        """Networks in range by name. Access points sharing a name count as one."""
        out = await run(
            "nmcli", "-t", "-f", "IN-USE,SIGNAL,SECURITY,SSID", "device", "wifi", "list",
            "--rescan", "yes" if rescan else "no", timeout=SCAN_TIMEOUT,
        )
        found: dict[str, _Found] = {}
        for in_use, signal, security, ssid in rows(out):
            if not ssid:
                continue
            kinds = set(security.split()) - {"--"}
            network = found.setdefault(ssid, _Found(signal=0, active=False, security=kinds))
            network.signal = max(network.signal, int(signal))
            network.active |= in_use == "*"
        return found

    async def _saved(self) -> dict[str, list[str]]:
        """UUIDs of the saved profiles, by network name."""
        saved: dict[str, list[str]] = {}
        for uuid, kind in rows(await run("nmcli", "-t", "-f", "UUID,TYPE", "connection", "show")):
            if kind == "802-11-wireless":
                # Showing one profile prints "field:value", and only -e no is sure to leave the value alone.
                profile = await run(
                    "nmcli", "-t", "-e", "no", "-f", "802-11-wireless.ssid", "connection", "show", "uuid", uuid
                )
                ssid = profile.removesuffix("\n").partition(":")[2]
                saved.setdefault(ssid, []).append(uuid)
        return saved

    async def _active(self) -> str | None:
        out = await run("nmcli", "-t", "-f", "UUID,TYPE", "connection", "show", "--active")
        return next((uuid for uuid, kind in rows(out) if kind == "802-11-wireless"), None)

    async def networks(self, rescan: bool = False) -> list[Network]:
        found, saved = await self._scan(rescan), await self._saved()
        networks = [
            Network(
                ssid=ssid, signal=f.signal, secured=bool(f.security), supported=f.key_mgmt is not None,
                saved=ssid in saved, active=f.active,
            )
            for ssid, f in found.items()
        ]
        return sorted(networks, key=lambda n: (not n.active, not n.saved, -n.signal))

    async def _wifi_devices(self) -> dict[str, str]:
        """The state of every Wi-Fi interface."""
        out = await run("nmcli", "-t", "-f", "DEVICE,TYPE,STATE", "device")
        return {name: state for name, kind, state in rows(out) if kind == "wifi"}

    async def joined(self) -> bool:
        """Whether a Wi-Fi is connected, even if a cable carries the traffic."""
        return "connected" in (await self._wifi_devices()).values()

    async def wifi(self) -> Wifi:
        on = (await run("nmcli", "radio", "wifi")).strip() == "enabled"
        profiles = await self._saved()
        saved = [
            Saved(ssid=ssid, automatic=any([await self._automatic(uuid) for uuid in uuids]))
            for ssid, uuids in sorted(profiles.items())
        ]
        uuid = await self._active() if on else None
        ssid = next((name for name, uuids in profiles.items() if uuid in uuids), None)
        if ssid is None:
            return Wifi(on=on, current=None, saved=saved)
        return Wifi(on=on, current=await self._current(ssid, uuid), saved=saved)

    async def _current(self, ssid: str, uuid: str) -> Current:
        devices = await self._wifi_devices()
        interface = next((name for name, state in devices.items() if state.startswith("connect")), None)
        details: dict[str, list[str]] = {}
        if interface:
            out = await run(
                "nmcli", "-t", "-e", "no", "-f", "GENERAL.HWADDR,IP4.ADDRESS,IP4.GATEWAY,IP4.DNS",
                "device", "show", interface,
            )
            for line in out.splitlines():
                name, _, value = line.partition(":")  # Several values are numbered, as in IP4.DNS[1].
                if value and value != "--":
                    details.setdefault(name.partition("[")[0], []).append(value)
        found = (await self._scan(False)).get(ssid)

        def first(name: str) -> str | None:
            return next(iter(details.get(name, [])), None)

        address = first("IP4.ADDRESS")
        return Current(
            ssid=ssid, connected=devices.get(interface) == "connected", automatic=await self._automatic(uuid),
            signal=found and found.signal, security=" ".join(sorted(found.security)) if found else "",
            address=address and address.partition("/")[0], gateway=first("IP4.GATEWAY"),
            dns=details.get("IP4.DNS", []), hardware=first("GENERAL.HWADDR"),
        )

    async def switch_wifi(self, on: bool) -> None:
        async with self._changing:
            try:
                await run("nmcli", "radio", "wifi", "on" if on else "off")
            except DeviceError:
                raise DeviceError(f"와이파이를 {'켜지' if on else '끄지'} 못했습니다") from None

    async def disconnect(self) -> None:
        """Leave the Wi-Fi. NetworkManager then joins none by itself."""
        async with self._changing:
            for name, state in (await self._wifi_devices()).items():
                if state.startswith("connect"):
                    try:
                        await run("nmcli", "device", "disconnect", name)
                    except DeviceError:
                        raise DeviceError("연결을 끊지 못했습니다") from None

    async def set_automatic(self, ssid: str, on: bool) -> None:
        async with self._changing:
            uuids = (await self._saved()).get(ssid, [])
            if not uuids:
                raise DeviceError("저장된 네트워크가 아닙니다")
            for uuid in uuids:
                try:
                    await run(
                        "nmcli", "connection", "modify", "uuid", uuid, "connection.autoconnect", "yes" if on else "no"
                    )
                except DeviceError:
                    raise DeviceError("자동 연결을 바꾸지 못했습니다") from None

    async def _up(self, uuid: str) -> None:
        await run("nmcli", "--wait", str(CONNECT_WAIT), "connection", "up", "uuid", uuid, timeout=CONNECT_WAIT + 5)

    async def _add(self, ssid: str, key_mgmt: str, password: str) -> str:
        # It must not connect by itself until it has worked once. If the power goes out before that,
        # the device comes back on the previous network.
        args = ["type", "wifi", "con-name", ssid, "ifname", "*", "ssid", ssid, "connection.autoconnect", "no"]
        if key_mgmt:
            args += ["wifi-sec.key-mgmt", key_mgmt, "wifi-sec.psk", password]
        try:
            out = await run("nmcli", "connection", "add", *args)
        except DeviceError:
            raise DeviceError("네트워크를 저장하지 못했습니다") from None
        return re.findall(r"\(([0-9a-f-]{36})\)", out)[-1]

    async def connect(self, ssid: str, password: str | None = None) -> None:
        """Join a network, or go back to the previous one if that fails."""
        async with self._changing:
            network = (await self._scan(False)).get(ssid)
            if network is None:
                raise DeviceError("네트워크를 찾을 수 없습니다")
            if network.active and password is None:
                return
            if network.key_mgmt is None:
                raise DeviceError("이 보안 방식은 지원하지 않습니다")
            old = (await self._saved()).get(ssid, [])
            previous = await self._active()
            created = password is not None or not old
            if created:
                if network.key_mgmt and not valid_password(password or ""):
                    raise DeviceError("비밀번호는 영문, 숫자, 기호로 8자 이상이어야 합니다")
                uuid = await self._add(ssid, network.key_mgmt, password or "")
            else:
                uuid = old[0]
            try:
                await self._up(uuid)
                if created:
                    await run("nmcli", "connection", "modify", "uuid", uuid, "connection.autoconnect", "yes")
            except DeviceError as exc:
                message = explain(str(exc))
                if created:
                    await self._delete(uuid)
                if previous:
                    try:
                        await self._up(previous)
                    except DeviceError:
                        message += ". 이전 네트워크로도 돌아가지 못했습니다"
                raise DeviceError(message) from None
            if created:
                for replaced in old:
                    await self._delete(replaced)

    async def _delete(self, uuid: str) -> None:
        try:
            await run("nmcli", "connection", "delete", "uuid", uuid)
        except DeviceError:
            pass  # A leftover profile does no harm.

    async def _route(self) -> dict[str, Any] | None:
        """How the traffic leaves this device."""
        routes = json.loads(await run("ip", "-j", "-4", "route", "show", "default") or "[]")
        return min(routes, key=lambda r: r.get("metric", 0), default=None)

    async def router_answers(self) -> bool:
        route = await self._route()
        return bool(route and "gateway" in route and await answers(route["gateway"], route["dev"]))

    async def link(self) -> Link:
        if self._changing.locked():
            return Link.BUSY
        wifi = await self._wifi_devices()
        if route := await self._route():
            if wifi.get(route["dev"]) != "connected" or "gateway" not in route:
                return Link.FINE
            return Link.FINE if await answers(route["gateway"], route["dev"]) else Link.DEAD
        if any(state.startswith("connecting") for state in wifi.values()):
            return Link.BUSY
        if "disconnected" in wifi.values() and "connected" not in wifi.values():
            return Link.LOST
        return Link.FINE

    async def reconnect(self) -> None:
        """Join the current network again. Without one, the strongest saved network that can be joined."""
        async with self._changing:
            if current := await self._active():
                choices = [current]
            else:
                found, saved = await self._scan(True), await self._saved()
                near = sorted(found.keys() & saved.keys(), key=lambda ssid: -found[ssid].signal)
                choices = [uuid for ssid in near for uuid in saved[ssid] if await self._automatic(uuid)]
            problem = "저장된 네트워크를 찾을 수 없습니다"
            for uuid in choices:
                try:
                    return await self._up(uuid)
                except DeviceError as exc:
                    problem = explain(str(exc))
            raise DeviceError(problem)

    async def _automatic(self, uuid: str) -> bool:
        out = await run("nmcli", "-t", "-f", "connection.autoconnect", "connection", "show", "uuid", uuid)
        return out.strip().endswith(":yes")

    async def forget(self, ssid: str) -> None:
        async with self._changing:
            for uuid in (await self._saved()).get(ssid, []):
                try:
                    await run("nmcli", "connection", "delete", "uuid", uuid)
                except DeviceError:
                    raise DeviceError("네트워크를 삭제하지 못했습니다") from None

    async def reboot(self) -> None:
        try:
            await run("systemctl", "reboot")
        except DeviceError:
            raise DeviceError("기기를 재부팅하지 못했습니다") from None

    async def power_off(self) -> None:
        try:
            await run("systemctl", "poweroff")
        except DeviceError:
            raise DeviceError("전원을 끄지 못했습니다") from None


def facts(root: Path = Path("/")) -> dict[str, Any]:
    """About the machine. What it does not tell is None."""

    def read(path: str) -> str | None:
        try:
            return (root / path).read_text().strip("\0\n ") or None
        except OSError:
            return None

    heat, uptime, disk = read("sys/class/thermal/thermal_zone0/temp"), read("proc/uptime"), shutil.disk_usage(root)
    return {
        "model": read("proc/device-tree/model"),
        "temperature": heat and int(heat) / 1000,
        "uptime": uptime and int(float(uptime.split()[0])),
        "disk_free": disk.free,
        "disk_total": disk.total,
    }


async def reachable(host: str, port: int = 443) -> bool:
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), 4)
    except (OSError, TimeoutError):
        return False
    writer.close()
    return True
