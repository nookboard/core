#!/usr/bin/env python3
"""Stands in for the system's programs, by the name it is called with, so that no test touches a real device.

The state is a JSON file named by FAKE_STATE. Every call is noted in it.
"""

import fcntl
import json
import os
import sys
from pathlib import Path

START = {
    "calls": [],
    "air": [["home", "WPA2"], ["cafe: 2층", "WPA2"], ["open", ""], ["office", "WPA2 802.1X"], ["new", "WPA3"]],
    "profiles": {"u-home": {"ssid": "home", "auto": "yes"}},
    "active": "u-home",
    "broken": [],
    "wlan": "connected",
    "radio": "enabled",
    "routes": [{"dev": "wlan0", "gateway": "192.168.0.1", "metric": 600}],
    "ping": True,
    "neighbor": "REACHABLE",
    "screen": {"mode": [480, 320], "transform": "normal", "scale": 1.0},
    "picture": "first",
    "fail": [],
}
MODES = [[480, 320], [320, 240]]


class Failure(Exception):
    pass


def nmcli(state, args):
    args = [a for a in args if a != "-t"]
    text, profiles = " ".join(args), state["profiles"]
    if args[:2] == ["radio", "wifi"]:
        if args[2:]:
            state["radio"] = {"on": "enabled", "off": "disabled"}[args[2]]
        return state["radio"] + "\n"
    if "device disconnect" in text:
        state["wlan"], state["active"] = "disconnected", None
        return ""
    if "device show" in text:
        return (
            "GENERAL.HWADDR:AA:BB:CC\nIP4.ADDRESS[1]:192.168.0.5/24\nIP4.GATEWAY:192.168.0.1\n"
            "IP4.DNS[1]:1.1.1.1\nIP4.DNS[2]:8.8.8.8\n"
        )
    if "DEVICE,TYPE,STATE" in args:
        return f"wlan0:wifi:{state['wlan']}\np2p-dev-wlan0:wifi-p2p:disconnected\neth0:ethernet:unavailable\n"
    if "connection.autoconnect" in args and "show" in args:
        return f"connection.autoconnect:{profiles[args[-1]]['auto']}\n"
    if "device wifi list" in text:
        current = profiles.get(state["active"], {}).get("ssid")
        return "".join(
            f"{'*' if ssid == current else ' '}:{70 - i}:{security}:{ssid.replace(':', chr(92) + ':')}\n"
            for i, (ssid, security) in enumerate(state["air"])
        )
    if "UUID,TYPE connection show" in text:
        shown = [state["active"]] if "--active" in args else profiles
        return "lo:loopback\n" + "".join(f"{uuid}:802-11-wireless\n" for uuid in shown if uuid)
    if "802-11-wireless.ssid" in args:
        return f"802-11-wireless.ssid:{profiles[args[-1]]['ssid']}\n"
    if "add" in args:
        uuid = f"{len(profiles):08}-0000-0000-0000-000000000000"
        pairs = dict(zip(args[2::2], args[3::2], strict=True))
        profiles[uuid] = {
            "ssid": pairs["ssid"], "auto": pairs["connection.autoconnect"],
            "psk": pairs.get("wifi-sec.psk"), "key": pairs.get("wifi-sec.key-mgmt"),
        }
        return f"Connection '{pairs['ssid']}' ({uuid}) successfully added.\n"
    uuid = args[args.index("uuid") + 1]
    if "up" in args:
        state["active"], state["wlan"] = None, "disconnected"
        if profiles[uuid]["ssid"] in state["broken"]:
            raise Failure("Error: Connection activation failed: Secrets were required, but not provided.")
        state["active"], state["wlan"] = uuid, "connected"
    elif "modify" in args:
        profiles[uuid]["auto"] = args[-1]
    elif "delete" in args:
        del profiles[uuid]
        if state["active"] == uuid:
            state["active"] = None
    return ""


def randr(state, args):
    screen = state["screen"]
    if args == ["--json"]:
        modes = [{"width": w, "height": h, "refresh": 60.0, "current": [w, h] == screen["mode"]} for w, h in MODES]
        return json.dumps([
            {"name": "HDMI-A-1", "enabled": True, "transform": "normal", "scale": 1.0,
             "modes": [{"width": 1920, "height": 1080, "current": True}]},
            {"name": "SPI-1", "enabled": True, "transform": screen["transform"], "scale": screen["scale"], "modes": modes},
        ])
    given = dict(zip(args[::2], args[1::2], strict=True))
    screen["transform"], screen["scale"] = given["--transform"], float(given["--scale"])
    if "--mode" in given:
        screen["mode"] = [int(part) for part in given["--mode"].split("x")]
    return ""


def answer(state, name, args):
    if name in state["fail"]:
        raise Failure(f"{name} is broken")
    if name == "nmcli":
        return nmcli(state, args)
    if name == "wlr-randr":
        return randr(state, args)
    if name == "grim":
        return state["picture"]
    if name == "ip":
        return json.dumps(state["routes"] if "route" in args else [{"state": [state["neighbor"]]}])
    if name == "ping" and not state["ping"]:
        raise Failure("no answer")
    return ""


def main():
    name, args = Path(sys.argv[0]).name, sys.argv[1:]
    with open(os.environ["FAKE_STATE"], "r+") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        state = json.load(file)
        state["calls"].append([name, *args])
        problem = None
        try:
            out = answer(state, name, args)
        except Failure as exc:
            problem = str(exc)
        file.seek(0)
        file.truncate()
        json.dump(state, file, ensure_ascii=False)
    if problem:
        sys.exit(problem)
    sys.stdout.write(out)


if __name__ == "__main__":
    main()
