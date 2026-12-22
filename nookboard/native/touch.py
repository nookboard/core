"""Tells swipes, pulls and corner taps apart. Knows nothing about windows, so tests can feed it times and places."""

import math

SWIPE_PX = 40
PULL_PX = 90  # Down, to refresh. Longer than a swipe, so that a crooked one does not count.
# Resistive touchscreens lose a light finger for a moment, so a quick new press continues the same swipe.
REJOIN = 0.15
# Two taps in a top corner open a panel: the device settings on the left, pairing on the right.
CORNER_PX = 72
DOUBLE_TAP = 0.6
TAP_MOVE_PX = 20  # Moving further than this is a swipe, not a tap.

NEVER = -math.inf


class Touch:
    def __init__(self):
        self._from = 0.0, 0.0  # Where the swipe began, which may be before the last press.
        self._turned = False
        self._released = NEVER
        self._press = 0.0, 0.0
        self._corner: str | None = None
        self._tapped = NEVER

    def press(self, x: float, y: float, width: float, now: float) -> int:
        """Returns the page step, like move()."""
        corner = None
        if y <= CORNER_PX:
            corner = "left" if x <= CORNER_PX else "right" if x >= width - CORNER_PX else None
        if corner is None or corner != self._corner:
            self._tapped = NEVER
        self._corner, self._press = corner, (x, y)
        if now - self._released >= REJOIN:
            self._from, self._turned = (x, y), False
        return self.move(x, y)

    def move(self, x: float, y: float) -> int:
        """1 for the next page, -1 for the previous one, 0 for none. Only once per swipe."""
        dx, dy = x - self._from[0], y - self._from[1]
        if self._turned or abs(dx) < SWIPE_PX or abs(dx) <= abs(dy):
            return 0
        self._turned = True
        return -1 if dx > 0 else 1

    def release(self, x: float, y: float, now: float) -> str | None:
        """The corner that was tapped twice, "pull" after pulling down, or None."""
        self._released = now
        dx, dy = x - self._from[0], y - self._from[1]
        if not self._turned and dy >= PULL_PX and dy > 2 * abs(dx):
            self._turned = True  # The same finger must not do anything else.
            self._tapped = NEVER
            return "pull"
        if self._corner is None:
            return None
        if math.dist((x, y), self._press) > TAP_MOVE_PX:
            self._tapped = NEVER
        elif now - self._tapped > DOUBLE_TAP:
            self._tapped = now
        else:
            self._tapped = NEVER
            return self._corner
        return None
