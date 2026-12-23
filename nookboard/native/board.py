"""What the native display shows: the pages from the server, the page on the screen, and when to draw again."""

import json
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from ..night import Night
from ..notation import time_text

Node = dict[str, Any]

EMPTY = {"message": "표시할 위젯이 없습니다. 오른쪽 위 모서리를 두 번 터치해 설정하세요"}
WAITING = {"message": "서버에 연결하는 중"}


def text_of(node: Node, now: datetime) -> str:
    if "time" not in node:
        return node["value"]
    return time_text(node["time"], now.astimezone(ZoneInfo(node["zone"])) if "zone" in node else now)


def times(node: Node, now: datetime) -> list[str]:
    """Every text that depends on the time. While they stay the same, nothing has to be drawn again."""
    own = [text_of(node, now)] if "time" in node else []
    return own + [text for child in node.get("children", []) for text in times(child, now)]


class Board:
    def __init__(self):
        self.pages: list[list[dict[str, Any]]] | None = None
        self.loop = True
        self.night = Night(enabled=False)  # Until the server tells.
        self.page = 0
        self.offline = False
        self.boot: str | None = None  # Changes when the server restarts.
        self.paired = True
        self.pairing: str | None = None
        self._show: dict[str, Any] | None = None  # The last request from the admin page to turn to a page.
        self._raw: bytes | None = None
        self._changes = 0
        self._drawn: Any = None

    def receive(self, raw: bytes | None) -> None:
        """Take the server's answer, or None if there was none. The last pages stay on the screen."""
        if self.offline != (raw is None):
            self.offline = raw is None
            self._changes += 1
        if raw is None or raw == self._raw:
            return
        state = json.loads(raw)
        first = self.pages is None
        self._raw, self.pages, self.loop = raw, state["pages"], state["loop"]
        self.night = Night(**state["night"])
        self.boot, self.paired, self.pairing = state["boot"], state["paired"], state["pairing"]
        if state["show"] != self._show:
            self._show = state["show"]
            # What was there before this display started is an old request.
            if self._show and not first:
                self.page = self._show["page"]
        self.page = min(self.page, max(0, len(self.pages) - 1))
        self._changes += 1

    def turn(self, step: int) -> None:
        if count := len(self.pages or []):
            page = self.page + step
            self.page = page % count if self.loop else min(max(page, 0), count - 1)

    @property
    def items(self) -> list[dict[str, Any]]:
        if self.pages is None:
            return [WAITING]
        return self.pages[self.page] if self.pages else [EMPTY]

    def outdated(self, now: datetime) -> bool:
        """Whether the screen has to be drawn again. Assumes that this then happens."""
        wanted = self._changes, self.page, [times(item["view"], now) for item in self.items if "view" in item]
        changed, self._drawn = wanted != self._drawn, wanted
        return changed
