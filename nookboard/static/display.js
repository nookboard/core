import { button, element } from "./dom.js";
import { openSettings, settingsOpen } from "./settings.js";

const POLL_MS = 2000;
// The admin page shows this same page in a sandboxed frame and sends it the unsaved layout.
const preview = location.pathname.startsWith("/preview/");
const base = preview ? location.pathname.replace(/\/display$/, "") : "";
const root = document.getElementById("pages");
const offline = document.getElementById("offline");
const pairingPanel = document.getElementById("pairing");

// What each plugin's backend said last, and the widgets now on the page.
const backends = new Map();
let shown = [];

/** A plugin without a backend leaves the property undefined. */
function giveBackend({ plugin, el }) {
  try {
    el.backend = backends.get(plugin)?.value;
  } catch (error) {
    console.error(plugin, error); // One broken widget must not stop the others.
  }
}

function updateBackends(views) {
  for (const [plugin, { version, age, status, state, error }] of Object.entries(views)) {
    if (backends.get(plugin)?.version === version) continue;
    const updatedAt = age === null ? null : Date.now() - age * 1000;
    backends.set(plugin, { version, value: { status, state, error, updatedAt } });
    for (const widget of shown.filter((other) => other.plugin === plugin)) {
      giveBackend(widget);
      widget.el.dispatchEvent(new Event("nb-backend"));
    }
  }
}

async function createWidget(item) {
  const label = `${item.plugin}/${item.widget}`;
  if (item.error) return element("p", "message", `${label}: ${item.error}`);
  try {
    const tag = `nb-${item.plugin}--${item.widget}`;
    if (!customElements.get(tag)) {
      const module = await import(base + item.module);
      if (!customElements.get(tag)) customElements.define(tag, module.default);
    }
    const el = document.createElement(tag);
    el.settings = item.settings;
    el.pluginSettings = item.plugin_settings;
    return el;
  } catch (error) {
    console.error(label, error);
    return element("p", "message", `${label}: failed to load`);
  }
}

// Without this, a board with nothing on it would look broken.
function emptyPage() {
  const page = element("section", "page");
  page.append(element("p", "message", "표시할 위젯이 없습니다. 오른쪽 위 모서리를 두 번 터치해 설정하세요"));
  return page;
}

async function render(pages) {
  const sections = [];
  const created = [];
  for (const page of pages) {
    const section = element("section", "page");
    for (const item of page) {
      const el = await createWidget(item);
      created.push({ plugin: item.plugin, el });
      section.append(el);
    }
    sections.push(section);
  }
  const position = root.scrollLeft;
  if (!sections.length) sections.push(emptyPage());
  // Only now, as a backend may have reported while the widgets were loading.
  created.forEach(giveBackend);
  shown = created;
  root.replaceChildren(...sections);
  root.scrollTo({ left: position, behavior: "instant" });
}

// Some touchscreens are set up to act as a mouse, which cannot swipe-scroll.
// Jump a whole page at once: small SPI screens are too slow to animate it.
const SWIPE_PX = 40;
// Resistive touchscreens lose a light finger for a moment, so a quick new press continues the same swipe.
const REJOIN_MS = 150;
let swipe = null;
let loop = false;

function setLoop(on) {
  loop = Boolean(on);
  root.classList.toggle("loop", loop);
}

function turnPage(step) {
  const count = root.children.length;
  let page = Math.round(root.scrollLeft / root.clientWidth) + step;
  if (loop) page = (page + count) % count;
  root.scrollTo({ left: page * root.clientWidth, behavior: "instant" });
}

function followSwipe(event) {
  if (!swipe?.pressed) return;
  const dx = event.clientX - swipe.x;
  const dy = event.clientY - swipe.y;
  if (swipe.turned || Math.abs(dx) < SWIPE_PX || Math.abs(dx) <= Math.abs(dy)) return;
  swipe.turned = true;
  turnPage(-Math.sign(dx));
}

function endSwipe(event) {
  if (!swipe?.pressed) return;
  swipe.pressed = false;
  swipe.releasedAt = event.timeStamp;
}

root.addEventListener("pointerdown", (event) => {
  if (event.pointerType !== "mouse" && !loop) {
    swipe = null; // The browser scrolls by itself.
  } else if (swipe && event.timeStamp - swipe.releasedAt < REJOIN_MS) {
    swipe.pressed = true;
    followSwipe(event);
  } else {
    swipe = { x: event.clientX, y: event.clientY, pressed: true, turned: false, releasedAt: -Infinity };
  }
});
window.addEventListener("pointermove", followSwipe);
window.addEventListener("pointerup", (event) => {
  followSwipe(event);
  endSwipe(event);
});
window.addEventListener("pointercancel", endSwipe);
root.addEventListener("click", (event) => {
  if (swipe?.turned) event.stopPropagation();
}, true);

if (!preview && location.hostname === "127.0.0.1") document.documentElement.classList.add("kiosk");

let shownPairing = null;

async function openPairing() {
  if (preview) return;
  const response = await fetch("/api/display/pairing", { method: "POST" }).catch(() => null);
  const body = await response?.json().catch(() => null);
  const text = element("div", "pairing-text");
  if (response?.ok) {
    shownPairing = body.id;
    const qr = element("img");
    qr.src = body.qr;
    qr.alt = "";
    text.append(
      element("p", "", "폰 카메라로 찍거나 주소를 여세요"),
      element("p", "address", body.url.replace("http://", "")),
      element("p", "code", body.code),
    );
    pairingPanel.replaceChildren(qr, text);
  } else {
    text.append(element("p", "", body?.detail ?? "서버에 연결할 수 없습니다"));
    pairingPanel.replaceChildren(text);
    // Without a network there is nothing to pair with, so offer the way to get one.
    text.append(button("기기 설정", () => {
      hidePairing();
      openSettings();
    }), " ");
  }
  text.append(button("닫기", () => {
    if (shownPairing) fetch("/api/display/pairing", { method: "DELETE" }).catch(() => {});
    hidePairing();
  }));
  pairingPanel.hidden = false;
}

function hidePairing() {
  shownPairing = null;
  pairingPanel.hidden = true;
}

// Two taps in a top corner open a panel from anywhere, whatever a widget does with them:
// the device settings on the left, pairing on the right.
const CORNER_PX = 72;
const DOUBLE_TAP_MS = 600;
const TAP_MOVE_PX = 20; // Moving further than this is a swipe, not a tap.
let cornerPress = null;
let lastTap = -Infinity;
let lastCorner = null;

function cornerAt(event) {
  if (preview || event.clientY > CORNER_PX || !pairingPanel.hidden || settingsOpen()) return null;
  if (event.clientX <= CORNER_PX) return "left";
  return event.clientX >= innerWidth - CORNER_PX ? "right" : null;
}

window.addEventListener("pointerdown", (event) => {
  const corner = cornerAt(event);
  cornerPress = corner && event;
  if (!corner || corner !== lastCorner) lastTap = -Infinity;
  lastCorner = corner;
}, true);
window.addEventListener("pointerup", (event) => {
  const press = cornerPress;
  cornerPress = null;
  if (!press) return;
  if (Math.hypot(event.clientX - press.clientX, event.clientY - press.clientY) > TAP_MOVE_PX) {
    lastTap = -Infinity;
  } else if (press.timeStamp - lastTap > DOUBLE_TAP_MS) {
    lastTap = press.timeStamp;
  } else {
    lastTap = -Infinity;
    if (lastCorner === "left") openSettings();
    else openPairing();
  }
}, true);
window.addEventListener("pointercancel", () => {
  cornerPress = null;
}, true);

let boot = null;
let revision = null;

async function poll() {
  const response = await fetch("/api/display/state");
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const state = await response.json();
  // A new boot id means a server restart or a reload request, so fetch fresh code too.
  if (boot && boot !== state.boot) return location.reload();
  updateBackends(state.backends);
  if (revision !== state.revision) {
    await render(state.pages);
    setLoop(state.loop);
    revision = state.revision;
  }
  if (!boot && !state.paired) await openPairing();
  else if (shownPairing && shownPairing !== state.pairing) hidePairing();
  boot = state.boot;
}

async function pollForever() {
  for (;;) {
    try {
      await poll();
      offline.hidden = true;
    } catch (error) {
      console.error(error);
      offline.hidden = false;
    }
    await new Promise((resolve) => setTimeout(resolve, POLL_MS));
  }
}

async function pollPreviewBackends() {
  try {
    const response = await fetch(`${base}/backends`);
    if (response.ok) updateBackends(await response.json());
  } catch (error) {
    console.error(error); // The admin page itself reports a lost connection.
  }
  setTimeout(pollPreviewBackends, POLL_MS);
}

async function followAdminPage() {
  let rendering = Promise.resolve();
  window.addEventListener("message", (event) => {
    if (event.source !== parent) return;
    const { pages, page, loop: looping } = event.data;
    rendering = rendering.then(async () => {
      if (pages) await render(pages);
      if (looping !== undefined) setLoop(looping);
      if (page !== undefined) root.scrollTo({ left: page * root.clientWidth, behavior: "instant" });
    });
  });
  await pollPreviewBackends();
  parent.postMessage("ready", "*");
}

if (preview) followAdminPage();
else pollForever();
