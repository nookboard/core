"""An on-screen keyboard for one entry. It has every printable ASCII character, all a Wi-Fi password can use."""

import time

from gi.repository import Gtk

LAYOUTS = {
    "abc": ["qwertyuiop", "asdfghjkl", "zxcvbnm"],
    "ABC": ["QWERTYUIOP", "ASDFGHJKL", "ZXCVBNM"],
    "123": ["1234567890", "-_.,!?@#$&", "%/:;()'"],
    "#+=": ["+=*\"<>[]{}", "\\|^~`"],
}
SHIFT = {"abc": ("⇧", "ABC"), "ABC": ("⬆", "abc"), "123": ("#+=", "#+="), "#+=": ("123", "123")}
COLUMNS = 20  # A key takes two of them and a wide one three.
# Resistive touchscreens lose a light finger for a moment, which would type the letter twice.
BOUNCE = 0.12


class Keyboard(Gtk.Grid):
    def __init__(self, entry: Gtk.Entry):
        super().__init__(
            column_homogeneous=True, row_homogeneous=True, column_spacing=3, row_spacing=3, vexpand=True
        )
        self.add_css_class("keyboard")
        self.entry = entry
        self.last: tuple[str | None, float] = None, 0.0
        self.show_layout("abc")

    def show_layout(self, name: str) -> None:
        while child := self.get_first_child():
            self.remove(child)
        *lines, last = LAYOUTS[name]
        for row, line in enumerate(lines):
            self.letters(line, COLUMNS // 2 - len(line), row)
        row, start = len(lines), COLUMNS // 2 - len(last) - 3
        label, other = SHIFT[name]
        self.key(label, lambda: self.show_layout(other), start, row, 3)
        self.letters(last, start + 3, row)
        self.key("⌫", self.erase, start + 3 + 2 * len(last), row, 3)
        other_set = "123" if name in ("abc", "ABC") else "abc"
        self.key(other_set, lambda: self.show_layout(other_set), 0, row + 1, 3)
        self.key("띄어쓰기", lambda: self.insert(" "), 3, row + 1, COLUMNS - 3)

    def letters(self, characters: str, column: int, row: int) -> None:
        for i, character in enumerate(characters):
            self.key(character, lambda c=character: self.insert(c), column + 2 * i, row, 2)

    def key(self, label: str, action, column: int, row: int, width: int) -> None:
        def press(_) -> None:
            now = time.monotonic()
            bounced = self.last[0] == label and now - self.last[1] < BOUNCE
            self.last = label, now
            if not bounced:
                action()

        # The focus stays in the entry, so a real keyboard works too.
        button = Gtk.Button(label=label, focusable=False, focus_on_click=False, vexpand=True)
        button.connect("clicked", press)
        self.attach(button, column, row, width, 1)

    def insert(self, text: str) -> None:
        self.change(self.entry.get_text() + text)

    def erase(self) -> None:
        self.change(self.entry.get_text()[:-1])

    def change(self, text: str) -> None:
        self.entry.set_text(text)  # Cuts it off at the entry's maximum length.
        self.entry.set_position(-1)
