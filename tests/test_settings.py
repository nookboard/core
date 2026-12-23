"""The device settings without a window: what they say, and what a touch does."""

import pytest

from nookboard.device import DeviceError, Link, Network
from nookboard.native.settings import Settings, diagnosis_lines, shifted, uptime_text


class FakePanels:
    """Notes what would be drawn, and asks the real server without waiting."""

    def __init__(self, board):
        self.server, self.places, self.off, self.closed = board.display, [], 0, False
        self.settings = Settings(self, self.switch_off)
        self.go(self.settings.root)

    def switch_off(self):
        self.off += 1

    # What the real ones offer

    def go(self, screen):
        self.places.append(screen)
        screen()

    def back(self):
        self.places.pop()
        self.redraw()

    def back_to(self, screen):
        while self.places[-1] != screen:
            self.places.pop()
        self.redraw()

    def redraw(self):
        self.places[-1]()

    def close(self):
        self.closed = True

    def pair(self):
        self.title, self.choices, self.text = "pair", {}, ""

    def menu(self, title, rows, tool=None, empty=""):
        self.title, self.rows, self.text = title, {row.title: row for row in rows}, "" if rows else empty
        self.choices = dict([tool] if tool else [])

    def message(self, title, text, *choices, tool=None, big=False, back=None):
        self.menu(title, [], tool)
        self.text, self.choices = text, self.choices | dict(choices)

    def lines(self, title, lines, *choices, tool=None):
        self.message(title, "\n".join(lines), *choices, tool=tool)

    def wait(self, title, text):
        self.message(title, text)

    def password(self, title, join, problem="", typed=""):
        self.message(title, problem)
        self.join, self.typed = join, typed

    def request(self, path, body=None, method="GET"):
        response = self.server.request(method, f"/api/{path}", json=body)
        answer = response.json() if response.content else None
        return (answer, None) if response.is_success else (None, answer["detail"])

    def load(self, title, draw, *paths, partial=False, fresh=False, watch=None, then=None):
        answers = [self.request(path) for path in paths]
        problem = next((problem for _, problem in answers if problem), None)
        if problem and not partial:
            return self.message(title, problem)
        draw(*(answer for answer, _ in answers))
        if then:
            then()

    def refresh(self, title, draw, path, query):
        draw(self.request(path + query)[0])

    def act(self, title, progress, path, body=None, method="POST", then=None, failed=None, timeout=0):
        answer, problem = self.request(path, body, method)
        if problem:
            (failed or (lambda text: self.message(title, text)))(problem)
        elif answer is None:
            (then or self.redraw)()
        else:
            then(answer)

    def change(self, title, path, body):
        self.act(title, "", path, body, "PUT")

    def restart(self, title, path, progress):
        self.act(title, progress, path, {}, then=lambda: None)

    # A finger

    def tap(self, *names):
        for name in names:
            action = self.choices[name] if name in self.choices else self.rows[name].action
            assert action, f"{name} does nothing"
            action()
        return self


def network(ssid, **more):
    known = {"signal": 60, "secured": True, "supported": True, "saved": False, "active": False}
    return Network(ssid=ssid, **known | more)


@pytest.fixture
def panels(board):
    async def networks(rescan):
        joined = board.device.on and board.device.state is Link.FINE
        return [
            network("home", saved=True, active=joined), network("new"), network("open", secured=False),
            network("office", supported=False),
        ]

    board.device.networks = networks
    return FakePanels(board)


def values(panels):
    return {title: row.value for title, row in panels.rows.items()}


def test_the_first_screen_sums_up_the_others(board, panels):
    shown = values(panels)
    assert list(shown) == ["와이파이", "화면", "휴대폰 연결", "업데이트", "시스템"]  # As many as fit without turning.
    assert (shown["와이파이"], shown["화면"], shown["휴대폰 연결"]) == ("home", "23:00~07:00 꺼짐", "0대 등록됨")

    async def broken():
        raise DeviceError("no NetworkManager")

    board.device.wifi = broken
    panels.redraw()
    assert values(panels)["와이파이"] == "확인할 수 없음" and values(panels)["시스템"]
    assert panels.tap("와이파이").text == "no NetworkManager"


def test_wifi_joins_again_with_one_touch(board, panels):
    panels.tap("와이파이", "다시 연결")
    assert board.device.calls == [("reconnect",)]
    assert panels.title == "와이파이" and values(panels)["home"] == "연결됨"


def test_leaving_the_wifi_and_coming_back(board, panels):
    panels.tap("와이파이", "home", "연결 끊기")
    assert board.device.calls == []  # Asks first.
    panels.tap("연결 끊기")
    assert panels.title == "와이파이" and "home" not in panels.rows
    panels.tap("다시 연결")
    assert values(panels)["home"] == "연결됨"


def test_wifi_that_is_off_offers_only_what_works(panels):
    panels.tap("와이파이", "와이파이")
    assert panels.rows["와이파이"].on is False
    assert "주변 네트워크" not in panels.rows and panels.choices["다시 연결"] is None
    panels.tap("와이파이")
    assert panels.rows["home"].value == "연결됨"


def test_a_wrong_password_can_be_corrected(board, panels):
    async def connect(ssid, password):
        if password != "correct horse":
            raise DeviceError("비밀번호가 맞지 않습니다")
        board.device.calls.append((ssid, password))

    board.device.connect = connect
    panels.tap("와이파이", "주변 네트워크", "new").join("wrong horse")
    assert (panels.text, panels.typed) == ("비밀번호가 맞지 않습니다", "wrong horse")
    panels.join("correct horse")
    assert board.device.calls == [("new", "correct horse")] and panels.title == "와이파이"


def test_networks_nearby(board, panels):
    panels.tap("와이파이", "주변 네트워크")
    assert values(panels) == {"home": "연결됨", "new": "", "open": "비밀번호 없음", "office": ""}
    assert "지원하지 않습니다" in panels.tap("office").text
    panels.back()
    panels.tap("open", "연결")
    assert board.device.calls == [("connect", "open", None)]


def test_a_saved_network(board, panels):
    board.device.state = Link.LOST
    panels.tap("와이파이", "저장된 네트워크", "home", "자동 연결")
    assert "IP 주소" not in panels.rows
    panels.tap("연결")
    assert board.device.calls == [("automatic", "home", False), ("connect", "home", None)]


def test_the_screen_settings(board, panels):
    panels.tap("화면", "무한 스와이프")
    assert panels.rows["무한 스와이프"].on is False
    panels.tap("끄는 시간", "−1시간", "−10분")
    assert panels.text == "21:50" and values_of(board)["start"] == "23:00"
    panels.tap("저장")
    assert panels.title == "화면" and values(panels)["끄는 시간"] == "21:50"
    panels.tap("밤에 화면 끄기")
    assert "끄는 시간" not in panels.rows and values_of(board) == {"enabled": False, "start": "21:50", "end": "07:00"}
    panels.tap("지금 화면 끄기")
    assert panels.closed and panels.off == 1


def values_of(board):
    return board.display.get("/api/device/status").json()["display"]["night"]


def test_phones_can_be_removed(board, panels):
    phone = board.phone("old phone")
    panels.tap("휴대폰 연결", "old phone", "등록 해제")
    assert panels.title == "휴대폰 연결" and list(panels.rows) == ["새 기기 등록"]
    assert phone.get("/api/admin/state").status_code == 401


def test_the_power_needs_a_second_touch(board, panels):
    panels.tap("시스템", "전원 끄기")
    assert board.device.calls == []
    panels.tap("취소", "전원 끄기", "전원 끄기")
    assert board.device.calls == [("poweroff",)]


def test_about_this_device(panels):
    shown = values(panels.tap("시스템", "기기 정보"))
    assert shown["주소"] == "192.168.0.2:8080" and "GB" in shown["남은 공간"]


def test_updates_say_what_is_known(panels):
    assert "아직 확인하지 않았습니다" in panels.tap("업데이트").text


@pytest.mark.parametrize(("found", "advice"), [
    ((True, "home", True, True), "문제가 없습니다"), ((True, None, True, True), "유선"),
    ((True, "home", True, False), "공유기의 인터넷"), ((True, "home", False, False), "껐다가"),
    ((True, None, False, False), "연결하세요"), ((False, None, False, False), "켜세요"),
])
def test_diagnosis_names_the_first_gap(found, advice):
    assert advice in diagnosis_lines(dict(zip(("on", "ssid", "router", "internet"), found, strict=True)))[-1]


def test_texts():
    assert [shifted("23:55", 10), shifted("00:00", -60)] == ["00:05", "23:00"]
    assert [uptime_text(s) for s in (59, 3700, 90000)] == ["0분", "1시간 1분", "1일 1시간"]
