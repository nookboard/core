const POLL_MS = 2000;
// The admin page shows this same page in a sandboxed frame and sends it the unsaved layout.
const preview = location.pathname.startsWith("/preview/");
const base = preview ? location.pathname.replace(/\/display$/, "") : "";
const root = document.getElementById("pages");
const offline = document.getElementById("offline");
const pairingPanel = document.getElementById("pairing");

function element(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text) el.textContent = text;
  return el;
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
  for (const page of pages) {
    const section = element("section", "page");
    for (const item of page) section.append(await createWidget(item));
    sections.push(section);
  }
  const position = root.scrollLeft;
  if (!sections.length) sections.push(emptyPage());
  root.replaceChildren(...sections);
  root.scrollTo({ left: position, behavior: "instant" });
}

// Some touchscreens are set up to act as a mouse, which cannot swipe-scroll.
// Jump a whole page at once: small SPI screens are too slow to animate it.
const SWIPE_PX = 40;
let dragStart = null;
let swiped = false;

root.addEventListener("pointerdown", (event) => {
  swiped = false;
  dragStart = event.pointerType === "mouse" ? event.clientX : null;
});
window.addEventListener("pointerup", (event) => {
  if (dragStart === null) return;
  const distance = event.clientX - dragStart;
  dragStart = null;
  if (Math.abs(distance) < SWIPE_PX) return;
  swiped = true;
  root.scrollBy({ left: -Math.sign(distance) * root.clientWidth, behavior: "instant" });
});
root.addEventListener("click", (event) => {
  if (swiped) event.stopPropagation();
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
  }
  const close = element("button", "", "닫기");
  close.addEventListener("click", () => {
    if (shownPairing) fetch("/api/display/pairing", { method: "DELETE" }).catch(() => {});
    hidePairing();
  });
  text.append(close);
  pairingPanel.hidden = false;
}

function hidePairing() {
  shownPairing = null;
  pairingPanel.hidden = true;
}

// Two taps in the top right corner open the panel from anywhere, whatever a widget does with them.
const CORNER_PX = 72;
const DOUBLE_TAP_MS = 600;
let lastTap = -Infinity;

window.addEventListener("pointerdown", (event) => {
  if (event.clientX < innerWidth - CORNER_PX || event.clientY > CORNER_PX) {
    lastTap = -Infinity;
  } else if (event.timeStamp - lastTap > DOUBLE_TAP_MS) {
    lastTap = event.timeStamp;
  } else {
    lastTap = -Infinity;
    if (pairingPanel.hidden) openPairing();
  }
}, true);

let boot = null;
let revision = null;

async function poll() {
  const response = await fetch("/api/display/state");
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const state = await response.json();
  // A new boot id means a server restart or a reload request, so fetch fresh code too.
  if (boot && boot !== state.boot) return location.reload();
  if (revision !== state.revision) {
    await render(state.pages);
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

function followAdminPage() {
  let rendering = Promise.resolve();
  window.addEventListener("message", (event) => {
    if (event.source !== parent) return;
    const { pages, page } = event.data;
    rendering = rendering.then(async () => {
      if (pages) await render(pages);
      if (page !== undefined) root.scrollTo({ left: page * root.clientWidth, behavior: "instant" });
    });
  });
  parent.postMessage("ready", "*");
}

if (preview) followAdminPage();
else pollForever();
