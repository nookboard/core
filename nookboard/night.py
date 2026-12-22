"""When the Pi's screen is dark, and switching its backlight. Knows nothing about windows, so tests can feed it times."""

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

log = logging.getLogger(__name__)

PEEK = 10  # Seconds that a touch lights the screen at night.
BACKLIGHTS = Path("/sys/class/backlight")
TIME = re.compile(r"([01]\d|2[0-3]):[0-5]\d")


@dataclass(frozen=True)
class Night:
    """The hours when the screen is dark. The same start and end mean never.

    Not a pydantic model: the display runs on the system's Python, which does not have pydantic.
    """

    enabled: bool = True
    start: str = "23:00"
    end: str = "07:00"

    def __post_init__(self) -> None:
        if not (TIME.fullmatch(self.start) and TIME.fullmatch(self.end)):
            raise ValueError("times must look like 23:00")

    def covers(self, now: datetime) -> bool:
        clock = now.strftime("%H:%M")
        if self.start <= self.end:
            within = self.start <= clock < self.end
        else:
            within = clock >= self.start or clock < self.end
        return self.enabled and within

    def morning(self, now: datetime) -> datetime:
        """The next time that the night ends, also if it is not enabled."""
        hour, minute = map(int, self.end.split(":"))
        end = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        return end if end > now else end + timedelta(days=1)


class Sleep:
    """Whether the screen is dark right now: at night, or because someone switched it off."""

    def __init__(self) -> None:
        self.night = Night(enabled=False)  # Until the server tells.
        self._off_until: datetime | None = None
        self._peek_until = 0.0

    def dark(self, now: datetime, clock: float) -> bool:
        """The clock must be monotonic: a Pi may correct its time at any moment."""
        if self._off_until and now >= self._off_until:
            self._off_until = None
        return clock >= self._peek_until and (self._off_until is not None or self.night.covers(now))

    def switch_off(self, now: datetime) -> None:
        """Until the morning, or until a touch outside the night."""
        self._off_until, self._peek_until = self.night.morning(now), 0.0

    def touch(self, now: datetime, clock: float) -> None:
        self._peek_until = clock + PEEK
        if not self.night.covers(now):
            self._off_until = None


def light(on: bool, root: Path = BACKLIGHTS) -> None:
    """Switch the backlight where the screen allows it. Elsewhere the black picture has to do."""
    for power in root.glob("*/bl_power"):
        try:
            power.write_text("0" if on else "4")  # FB_BLANK_UNBLANK and FB_BLANK_POWERDOWN.
        except OSError as exc:
            log.warning("backlight not switched: %s", exc)
