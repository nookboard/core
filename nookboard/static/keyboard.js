// An on-screen keyboard for one input. It has every printable ASCII character, which is all a Wi-Fi password can use.
import { button, element } from "./dom.js";

const LAYOUTS = {
  abc: ["qwertyuiop", "asdfghjkl", "zxcvbnm"],
  ABC: ["QWERTYUIOP", "ASDFGHJKL", "ZXCVBNM"],
  123: ["1234567890", "-_.,!?@#$&", "%/:;()'"],
  "#+=": ["+=*\"<>[]{}", "\\|^~`"],
};
// Resistive touchscreens lose a light finger for a moment, which would type the letter twice.
const BOUNCE_MS = 120;

export function createKeyboard(input) {
  const board = element("div", "keyboard");
  let last = { key: null, at: -Infinity };

  function key(label, action, className) {
    return button(label, (event) => {
      const bounced = last.key === label && event.timeStamp - last.at < BOUNCE_MS;
      last = { key: label, at: event.timeStamp };
      if (!bounced) action();
    }, className);
  }

  function insert(text) {
    if (input.value.length >= input.maxLength) return;
    input.value += text;
    changed();
  }

  function changed() {
    input.scrollLeft = input.scrollWidth;
    input.dispatchEvent(new Event("input"));
  }

  function show(name) {
    const letters = name === "abc" || name === "ABC";
    const lines = LAYOUTS[name].map((characters) => {
      const line = element("div", "keys");
      line.append(...[...characters].map((c) => key(c, () => insert(c))));
      return line;
    });
    const shift = { abc: ["⇧", "ABC"], ABC: ["⬆", "abc"], 123: ["#+=", "#+="], "#+=": ["123", "123"] }[name];
    lines.at(-1).prepend(key(shift[0], () => show(shift[1]), "wide"));
    lines.at(-1).append(key("⌫", () => {
      input.value = input.value.slice(0, -1);
      changed();
    }, "wide"));
    const bottom = element("div", "keys");
    bottom.append(
      key(letters ? "123" : "abc", () => show(letters ? "123" : "abc"), "wide"),
      key("띄어쓰기", () => insert(" "), "space"),
    );
    board.replaceChildren(...lines, bottom);
  }

  // Keep the focus in the input, so a real keyboard works too.
  board.addEventListener("pointerdown", (event) => event.preventDefault());
  board.addEventListener("mousedown", (event) => event.preventDefault());
  show("abc");
  return board;
}
