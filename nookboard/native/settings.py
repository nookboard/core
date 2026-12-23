"""The settings of the device itself: which screens there are and what they say.

Drawing them is up to the panels, so tests need no window.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

Action = Callable[[], None]

CONNECT_TIMEOUT = 150  # Joining a network can fail and then go back to the previous one.
UPDATE_TIMEOUT = 120  # For checking or installing plugins; the core reports how it goes.
WATCH = 3  # Seconds between two looks at something that is about to change.
JOINING = "연결하는 중… 1분 넘게 걸릴 수 있습니다"


@dataclass(frozen=True)
class Row:
    """One line of a menu. Without an action it only informs."""

    title: str
    value: str = ""
    action: Action | None = None
    on: bool | None = None  # A switch, unless None.
    signal: int | None = None


def updatable(found: dict[str, Any]) -> list[str]:
    """The names of what can be updated here, without a decision that needs the admin page."""
    core = ["Nookboard"] if found["core"]["version"] and not found["core"]["returned"] else []
    return core + [
        p["name"] for p in found["plugins"] if not (p["blocked"] or p["new_permissions"] or p["returned"])
    ]


def update_lines(found: dict[str, Any]) -> list[str]:
    core, returned = found["core"], " (되돌렸던 버전)"
    lines = [f"Nookboard {core['current']}" + (f" → {core['version']}" if core["version"] else "")]
    lines[0] += returned if core["returned"] else ""
    for plugin in found["plugins"]:
        why = " (새 코어 필요)" if plugin["blocked"] else " (웹에서 권한 확인)" if plugin["new_permissions"] else ""
        why = why or (returned if plugin["returned"] else "")
        lines.append(f"{plugin['name']} {plugin['current']} → {plugin['version']}{why}")
    lines += found.get("problems", [])
    if core["progress"] and core["progress"]["state"] == "failed":
        lines.append(core["progress"]["message"])
    if found["error"]:
        lines += found["error"].splitlines()
    elif not core["version"] and not found["plugins"]:
        lines.append("모두 최신 버전입니다" if found["checked"] else "아직 확인하지 않았습니다")
    return lines


def wifi_text(wifi: dict[str, Any] | None) -> str:
    if wifi is None:
        return "확인할 수 없음"
    if not wifi["on"]:
        return "꺼짐"
    if not (current := wifi["current"]):
        return "연결 안 됨"
    return current["ssid"] if current["connected"] else f"{current['ssid']} 연결 중"


def night_text(night: dict[str, Any]) -> str:
    return f"{night['start']}~{night['end']} 꺼짐" if night["enabled"] else "항상 켜짐"


def shifted(clock: str, minutes: int) -> str:
    hour, minute = map(int, clock.split(":"))
    total = (hour * 60 + minute + minutes) % (24 * 60)
    return f"{total // 60:02}:{total % 60:02}"


def uptime_text(seconds: int) -> str:
    days, hours, minutes = seconds // 86400, seconds // 3600 % 24, seconds // 60 % 60
    if days:
        return f"{days}일 {hours}시간"
    return f"{hours}시간 {minutes}분" if hours else f"{minutes}분"


def diagnosis_lines(found: dict[str, Any]) -> list[str]:
    """How far the connection reaches, and what to do about the first gap."""
    ssid, router, internet = found["ssid"], found["router"], found["internet"]
    wifi = ssid or ("연결 안 됨" if found["on"] else "꺼짐")
    lines = [
        f"와이파이: {wifi}", f"공유기: {'응답함' if router else '응답 없음'}",
        f"인터넷: {'연결됨' if internet else '연결 안 됨'}",
    ]
    if internet:
        advice = "문제가 없습니다" if ssid else "유선으로 연결되어 있습니다"
    elif router:
        advice = "공유기까지는 연결됩니다. 공유기의 인터넷 연결을 확인하세요"
    elif ssid:
        advice = "공유기가 응답하지 않습니다. 다시 연결하거나 공유기를 껐다가 켜세요"
    else:
        advice = "와이파이에 연결하세요" if found["on"] else "와이파이를 켜세요"
    return [*lines, advice]


class Settings:
    """Every method without an underscore draws one screen, and may do so again when someone comes back to it."""

    def __init__(self, panels: Any, switch_off: Action):
        self.panels, self.switch_off = panels, switch_off

    def root(self) -> None:
        def draw(status: Any, wifi: Any, updates: Any) -> None:
            count = len(updatable(updates)) if updates else 0
            self.panels.menu("기기 설정", [
                Row("와이파이", wifi_text(wifi), self._to(self.wifi)),
                Row("화면", night_text(status["display"]["night"]) if status else "", self._to(self.display)),
                Row("휴대폰 연결", f"{len(status['devices'])}대 등록됨" if status else "", self._to(self.phones)),
                Row("업데이트", f"새 버전 {count}개" if count else "", self._to(self.updates)),
                Row("시스템", f"Nookboard {status['version']}" if status else "", self._to(self.system)),
            ])

        # Each part has to work without the others: a broken Wi-Fi is why someone opens this.
        self.panels.load("기기 설정", draw, "device/status", "device/wifi", "device/updates", partial=True)

    def _to(self, screen: Action) -> Action:
        return lambda: self.panels.go(screen)

    def _confirm(self, title: str, question: str, name: str, action: Action) -> Action:
        return self._to(lambda: self.panels.message(title, question, ("취소", self.panels.back), (name, action)))

    # Wi-Fi

    def wifi(self) -> None:
        def draw(wifi: Any) -> None:
            rows = [Row("와이파이", action=lambda: self._switch_wifi(not wifi["on"]), on=wifi["on"])]
            if current := wifi["current"]:
                state = "연결됨" if current["connected"] else "연결 중"
                rows.append(Row(current["ssid"], state, self._network(current["ssid"]), signal=current["signal"]))
            elif wifi["on"]:
                rows.append(Row("연결 안 됨", "다시 연결", self._reconnect if wifi["saved"] else None))
            if wifi["on"]:
                rows.append(Row("주변 네트워크", action=self._to(self.nearby)))
            rows.append(Row("저장된 네트워크", f"{len(wifi['saved'])}개", self._to(self.saved)))
            rows.append(Row("연결 진단", action=self._to(self.diagnosis)))
            again = ("다시 연결", self._reconnect if wifi["on"] and wifi["saved"] else None)
            self.panels.menu("와이파이", rows, again)

        def changing(wifi: Any) -> bool:
            return wifi["on"] and not (wifi["current"] and wifi["current"]["connected"])

        self.panels.load("와이파이", draw, "device/wifi", watch=changing)

    def _switch_wifi(self, on: bool) -> None:
        self.panels.act("와이파이", "켜는 중…" if on else "끄는 중…", "device/wifi", {"on": on}, "PUT")

    def _reconnect(self) -> None:
        self.panels.act(
            "와이파이", JOINING, "device/reconnect", then=self._joined, timeout=CONNECT_TIMEOUT)

    def _joined(self) -> None:
        self.panels.back_to(self.wifi)

    def nearby(self) -> None:
        title, path = "주변 네트워크", "device/networks"

        def draw(networks: Any, scan: Action | None = None) -> None:
            rows = [self._nearby_row(network) for network in networks]
            self.panels.menu(title, rows, ("↻", scan), empty="주변에 와이파이가 없습니다")

        def scan() -> None:
            # What is already known stays on the screen, as a scan takes a few seconds.
            self.panels.refresh(title, lambda networks: draw(networks, scan), path, "?rescan=true")

        self.panels.load(title, draw, path, then=scan)

    def _nearby_row(self, network: dict[str, Any]) -> Row:
        state = "" if network["secured"] else "비밀번호 없음"
        state = "연결됨" if network["active"] else "저장됨" if network["saved"] else state
        return Row(network["ssid"], state, self._choose(network), signal=network["signal"])

    def _choose(self, network: dict[str, Any]) -> Action:
        ssid = network["ssid"]
        if network["saved"] or network["active"]:
            return self._network(ssid)
        if not network["supported"]:
            return self._to(lambda: self.panels.message(ssid, "이 와이파이의 보안 방식은 지원하지 않습니다"))
        if network["secured"]:
            return self._password(ssid)
        return self._confirm(
            ssid, "비밀번호가 없는 와이파이입니다. 연결할까요?", "연결", lambda: self._connect(ssid))

    def saved(self) -> None:
        def draw(wifi: Any) -> None:
            rows = [
                Row(one["ssid"], "" if one["automatic"] else "자동 연결 꺼짐", self._network(one["ssid"]))
                for one in wifi["saved"]
            ]
            self.panels.menu("저장된 네트워크", rows, empty="저장된 네트워크가 없습니다")

        self.panels.load("저장된 네트워크", draw, "device/wifi")

    def _network(self, ssid: str) -> Action:
        return self._to(lambda: self.network(ssid))

    def network(self, ssid: str) -> None:
        """A network that is saved."""
        def draw(wifi: Any, networks: Any) -> None:
            saved = next((one for one in wifi["saved"] if one["ssid"] == ssid), None)
            if saved is None:
                self.panels.message(ssid, "저장된 네트워크가 아닙니다")
                return
            near = next((one for one in networks or [] if one["ssid"] == ssid), None)
            current = wifi["current"] if wifi["current"] and wifi["current"]["ssid"] == ssid else None
            if current:
                rows = [
                    Row("다시 연결", action=self._reconnect),
                    Row("연결 끊기", action=self._confirm(
                        ssid, "연결을 끊을까요? 다시 연결할 때까지 자동으로 연결하지 않습니다.", "연결 끊기", self._disconnect)),
                ]
            elif near and near["supported"]:
                rows = [Row("연결", action=lambda: self._connect(ssid))]
            else:
                rows = [Row("연결", "신호가 닿지 않음" if wifi["on"] else "와이파이 꺼짐")]
            if near and near["secured"] and near["supported"]:
                rows.append(Row("비밀번호 변경", action=self._password(ssid)))
            automatic = saved["automatic"]
            rows.append(Row("자동 연결", on=automatic, action=lambda: self.panels.change(
                ssid, "device/automatic", {"ssid": ssid, "on": not automatic})))
            question = "저장된 비밀번호를 지울까요?" + (" 지금 쓰는 와이파이 연결도 끊깁니다." if current else "")
            rows.append(Row("저장 삭제", action=self._confirm(ssid, question, "삭제", lambda: self._forget(ssid))))
            if current:
                rows += [
                    Row("신호", f"{current['signal']}%" if current["signal"] is not None else "알 수 없음"),
                    Row("보안", current["security"] or "없음"),
                    Row("IP 주소", current["address"] or "없음"),
                    Row("공유기", current["gateway"] or "없음"),
                    Row("DNS", ", ".join(current["dns"]) or "없음"),
                    Row("MAC 주소", current["hardware"] or "알 수 없음"),
                ]
            self.panels.menu(ssid, rows)

        self.panels.load(ssid, draw, "device/wifi", "device/networks")

    def _disconnect(self) -> None:
        self.panels.act("와이파이", "연결을 끊는 중…", "device/disconnect", then=self._joined)

    def _forget(self, ssid: str) -> None:
        self.panels.act(ssid, "삭제하는 중…", "device/forget", {"ssid": ssid}, then=self._joined)

    def _password(self, ssid: str) -> Action:
        def ask(problem: str = "", typed: str = "") -> None:
            self.panels.password(ssid, lambda password: self._connect(
                ssid, password, lambda problem: ask(problem, password)), problem, typed)

        return self._to(ask)

    def _connect(self, ssid: str, password: str | None = None, failed: Callable[[str], None] | None = None) -> None:
        self.panels.act(
            ssid, JOINING, "device/connect", {"ssid": ssid, "password": password}, then=self._joined, failed=failed,
            timeout=CONNECT_TIMEOUT,
        )

    def diagnosis(self) -> None:
        self.panels.load("연결 진단", lambda found: self.panels.lines(
            "연결 진단", diagnosis_lines(found), ("다시 연결", self._reconnect), ("다시 검사", self.panels.redraw),
        ), "device/diagnosis", fresh=True)

    # The screen

    def display(self) -> None:
        def draw(status: Any) -> None:
            now = status["display"]
            night = now["night"]

            def change(**changes: Any) -> Action:
                return lambda: self.panels.change("화면", "device/display", now | changes)

            rows = [
                Row("지금 화면 끄기", action=self._screen_off),
                Row("밤에 화면 끄기", action=change(night=night | {"enabled": not night["enabled"]}), on=night["enabled"]),
            ]
            if night["enabled"]:
                rows += [
                    Row("끄는 시간", night["start"], self._to(lambda: self.time("끄는 시간", "start", now))),
                    Row("켜는 시간", night["end"], self._to(lambda: self.time("켜는 시간", "end", now))),
                ]
            rows.append(Row("무한 스와이프", action=change(loop=not now["loop"]), on=now["loop"]))
            self.panels.menu("화면", rows)

        self.panels.load("화면", draw, "device/status")

    def _screen_off(self) -> None:
        self.panels.close()
        self.switch_off()

    def time(self, title: str, key: str, now: dict[str, Any], clock: str | None = None) -> None:
        clock = clock or now["night"][key]

        def shift(minutes: int) -> Action:
            return lambda: self.time(title, key, now, shifted(clock, minutes))

        def save() -> None:
            body = now | {"night": now["night"] | {key: clock}}
            self.panels.act(title, "저장하는 중…", "device/display", body, "PUT", then=self.panels.back)

        self.panels.message(
            title, clock, ("−1시간", shift(-60)), ("+1시간", shift(60)), ("−10분", shift(-10)), ("+10분", shift(10)),
            tool=("저장", save), big=True,
        )

    # Phones

    def phones(self) -> None:
        def draw(status: Any) -> None:
            rows = [Row("새 기기 등록", "QR 코드", self._to(self.panels.pair))]
            for one in status["devices"]:
                since = f"{datetime.fromtimestamp(one['created']):%Y-%m-%d}"
                rows.append(Row(one["name"], since, self._confirm(
                    one["name"], "등록을 해제할까요? 이 기기로는 더 이상 설정을 바꿀 수 없습니다.", "등록 해제",
                    lambda one=one: self.panels.act(
                        one["name"], "해제하는 중…", f"device/devices/{one['id']}", None, "DELETE", self.panels.back))))
            self.panels.menu("휴대폰 연결", rows)

        self.panels.load("휴대폰 연결", draw, "device/status")

    # Updates

    def updates(self) -> None:
        self.panels.load("업데이트", self._list_updates, "device/updates")

    def _check_updates(self) -> None:
        self.panels.act(
            "업데이트", "새 버전을 확인하는 중…", "device/updates?refresh=true", None, "GET", self._list_updates,
            timeout=UPDATE_TIMEOUT)

    def _list_updates(self, found: Any) -> None:
        progress = found["core"]["progress"] or {}
        if progress.get("state") == "running":
            self._watch_update(progress["message"])
            return
        choices = [("모두 업데이트", self._update_everything)] if updatable(found) else []
        self.panels.lines("업데이트", update_lines(found), *choices, tool=("↻", self._check_updates))

    def _update_everything(self) -> None:
        self.panels.act(
            "업데이트", "업데이트하는 중…", "device/update", {}, "POST", self._list_updates, timeout=UPDATE_TIMEOUT)

    def _watch_update(self, message: str) -> None:
        """Until the update of the core restarts this display, or fails before that."""
        def look() -> None:
            self.panels.ask("device/updates", show)

        def show(found: Any, _) -> None:
            progress = found["core"]["progress"] if found else None  # The server may be stopped already.
            if progress and progress["state"] != "running":
                self.panels.message("업데이트", progress["message"])
            else:
                self._watch_update(progress["message"] if progress else message)

        self.panels.wait("업데이트", f"{message}\n전원을 끄지 마세요. 끝나면 화면이 다시 시작됩니다.")
        self.panels.later(WATCH, look)

    # System

    def system(self) -> None:
        def restart(title: str, question: str, path: str, progress: str = "다시 시작하는 중…") -> Row:
            return Row(title, action=self._confirm(
                title, question, title, lambda: self.panels.restart(title, f"device/{path}", progress)))

        self.panels.menu("시스템", [
            Row("기기 정보", action=self._to(self.about)),
            restart("앱 재시작", "Nookboard를 다시 시작할까요?", "restart"),
            restart("기기 재부팅", "기기를 재부팅할까요? 1분 정도 걸립니다.", "reboot"),
            restart(
                "전원 끄기", "기기의 전원을 끌까요? 다시 켜려면 전원 케이블을 뽑았다가 꽂으세요.", "poweroff",
                "전원을 끄는 중… 초록색 불이 더 깜빡이지 않으면 케이블을 뽑아도 됩니다."),
        ])

    def about(self) -> None:
        def draw(status: Any, facts: Any) -> None:
            heat, uptime = facts["temperature"], facts["uptime"]
            self.panels.menu("기기 정보", [
                Row("이름", status["name"]),
                Row("주소", status["address"] or "없음"),
                Row("버전", status["version"]),
                Row("모델", facts["model"] or "알 수 없음"),
                Row("온도", f"{heat:.0f}°C" if heat is not None else "알 수 없음"),
                Row("남은 공간", f"{facts['disk_free'] / 1e9:.1f}GB / {facts['disk_total'] / 1e9:.0f}GB"),
                Row("켜진 시간", uptime_text(uptime) if uptime is not None else "알 수 없음"),
            ])

        self.panels.load("기기 정보", draw, "device/status", "device/facts")
