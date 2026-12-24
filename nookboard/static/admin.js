const $ = (id) => document.getElementById(id);
const root = document.documentElement;

let state; // Last state from the server.
let draft; // The parts of the state being edited; see draftOf.
let store = null; // Plugins in the store, once loaded.
let storeStatus = "";
let selected = 0; // The page being edited, as an index into draft.pages.
let part = 0; // The widget being edited, as an index into that page.
const route = { view: "", id: "" }; // The open view, and which plugin it is about.

/** Creates an element. What is no property of it, such as aria-label or data-key, becomes an attribute. */
function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (name in el) el[name] = value;
    else if (value !== undefined) el.setAttribute(name, value);
  }
  el.append(...children.flat().filter((child) => child !== null && child !== undefined && child !== false));
  return el;
}

/** The text can also be a list with icons. Without a visible text, props needs an aria-label. */
function button(content, onclick, props = {}) {
  return h("button", { type: "button", className: "b", onclick, ...props }, content);
}

const ICONS = {
  left: "M14.5 6 8.5 12l6 6", right: "M9.5 6l6 6-6 6", down: "M6 9.5l6 6 6-6", plus: "M12 5v14M5 12h14",
  trash: "M5 7h14M10 7V4.5h4V7M7 7l.8 12.5h8.4L17 7", split: "M4 5h16v14H4zM12 5v14", close: "M6 6l12 12M18 6 6 18",
  grip: "M5 9h14M5 15h14", swap: "M4 9h14l-3-3M20 15H6l3 3",
};
function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  for (const [key, value] of [["class", "ic"], ["viewBox", "0 0 24 24"], ["aria-hidden", "true"]]) svg.setAttribute(key, value);
  path.setAttribute("d", ICONS[name]);
  svg.append(path);
  return svg;
}

const small = matchMedia("(max-width: 860px)"); // As in admin.css.
const hint = (text) => h("small", { textContent: text });
const segment = (label, buttons) => h("div", { className: "seg", role: "group", "aria-label": label }, buttons);

/** A version or a word with the particle that its last sound asks for. */
const ro = (version) => version + (/[036]$/.test(version) ? "으로" : "로");
function eul(word) {
  const code = word.charCodeAt(word.length - 1) - 0xac00;
  return word + (code < 0 || code >= 11172 ? "을(를)" : code % 28 ? "을" : "를");
}

let toastTimer;
function toast(text) {
  $("toast").textContent = text;
  $("toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => ($("toast").hidden = true), 5000);
}

const wait = (time) => new Promise((resolve) => setTimeout(resolve, time));

class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

/** Every request goes through here, so that the page knows whether the Pi can be reached. */
async function send(path, options) {
  try {
    const response = await fetch(path, options);
    setOnline(true);
    return response;
  } catch {
    setOnline(false);
    throw new ApiError(0, "Pi에 연결할 수 없습니다");
  }
}

async function api(method, path, body) {
  const response = await send(path, {
    method,
    headers: body && !(body instanceof Blob) ? { "Content-Type": "application/json" } : {},
    body: body instanceof Blob ? body : body && JSON.stringify(body),
  });
  const data = response.status === 204 ? null : await response.json().catch(() => null);
  if (!response.ok) {
    const detail = typeof data?.detail === "string" ? data.detail : `요청 실패 (${response.status})`;
    throw new ApiError(response.status, detail);
  }
  return data;
}

const byKey = (key) => [...document.querySelectorAll(`[data-key="${CSS.escape(key)}"]`)].find((el) => el.offsetParent);

/** Builds a part of the page anew. The focused control was replaced, which would send keyboard users back to the top. */
function keepFocus(build) {
  const key = document.activeElement?.dataset?.key;
  build();
  if (key && document.activeElement === document.body) byKey(key)?.focus({ preventScroll: true });
}

/** Runs an action from a click and reports any failure to the user. */
const guarded = (action) => async (event) => {
  const el = event?.currentTarget;
  const isButton = el instanceof HTMLButtonElement;
  if (isButton) el.disabled = true;
  try {
    await action(event);
  } catch (error) {
    if (error.status === 401) showPairing();
    toast(error.message);
  } finally {
    if (isButton) {
      el.disabled = false;
      if (document.activeElement === document.body) (el.isConnected ? el : byKey(el.dataset.key ?? ""))?.focus({ preventScroll: true });
    }
  }
};

// --- Dialogs -------------------------------------------------------------

/** Asks before something that cannot be taken back. Cancel has the focus, so Enter alone does nothing. */
function ask({ title, body = [], action, danger = false }) {
  const dialog = $("ask");
  const cancel = button("취소", () => dialog.close(""));
  dialog.replaceChildren(
    h("h2", { id: "ask-title", textContent: title }),
    h("div", { className: "why" }, body.map((one) => (typeof one === "string" ? h("p", { textContent: one }) : one))),
    h("footer", {}, cancel, button(action, () => dialog.close("yes"), { className: danger ? "b bad" : "b go" })),
  );
  dialog.returnValue = "";
  dialog.showModal();
  cancel.focus();
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "yes"), { once: true });
  });
}

const pairs = (rows) => h("ul", {}, rows.map((row) => h("li", {}, row.map((text) => h("span", { textContent: text })))));

/** The dialog for what takes several steps. Only one of them is open at a time. */
const job = { run: 0, stop: null, locked: false };

/** Returns a function that says whether this job is still the open one. */
function openJob({ stop = null, locked = false } = {}) {
  const run = ++job.run;
  Object.assign(job, { stop, locked });
  if (!$("job").open) $("job").showModal();
  return () => run === job.run;
}

function drawJob(title, body, buttons = []) {
  $("job").replaceChildren(h("h2", { id: "job-title", textContent: title }), ...body, ...(buttons.length ? [h("footer", {}, buttons)] : []));
  $("job").querySelector("footer .b")?.focus();
}

function closeJob() {
  const { stop } = job;
  job.run++;
  Object.assign(job, { stop: null, locked: false });
  $("job").close();
  stop?.();
}

$("job").addEventListener("cancel", (event) => {
  event.preventDefault();
  if (!job.locked) closeJob();
});
for (const dialog of document.querySelectorAll("dialog")) {
  dialog.addEventListener("click", (event) => { // The area around it.
    if (event.target !== dialog) return;
    if (dialog !== $("job")) dialog.close("");
    else if (!job.locked) closeJob();
  });
}

// --- The connection to the Pi --------------------------------------------

let online = true;

const expectsSilence = () => job.locked || (state && updating()); // The server stops for a moment in the middle of these.

function setOnline(on) {
  if (online === on || (!on && expectsSilence())) return;
  online = on;
  renderBanner();
  if (!on) retry();
}

/** Not every view asks the Pi for something, so this finds out when it is back. */
async function retry() {
  while (!online) {
    await wait(5000);
    if (!document.hidden && !online) await api("GET", "/api/admin/display").catch(() => {});
  }
}

function renderBanner() {
  const el = $("banner");
  const [title, text, action] = !online
    ? ["Pi에 연결할 수 없습니다", "바꾼 내용은 이 화면에 그대로 남아 있습니다", button("다시 연결", guarded(reconnect))]
    : state?.config_error
      ? ["설정 파일을 읽지 못해 기본 화면을 쓰고 있습니다", "저장하면 새 설정으로 바뀝니다", state.can_undo && button("이전 설정으로 되돌리기", guarded(undo))]
      : [];
  el.hidden = !title;
  if (!title) return;
  el.replaceChildren(h("span", {}, h("strong", { textContent: title }), text, online && hint(state.config_error)), ...(action ? [action] : []));
}

async function reconnect() {
  await api("GET", "/api/admin/display");
  toast("다시 연결했습니다");
}

// --- Pairing -------------------------------------------------------------

function deviceName() {
  const ua = navigator.userAgent;
  const names = ["iPhone", "iPad", "Android", "Windows", "Macintosh", "Linux"];
  const found = names.find((name) => ua.includes(name)) ?? "브라우저";
  return found === "Macintosh" ? "Mac" : found;
}

function showPairing() {
  for (const dialog of document.querySelectorAll("dialog[open]")) dialog.close("");
  $("admin").hidden = true;
  $("pair").hidden = false;
}

async function pair(code) {
  await api("POST", "/api/pair", { code, name: deviceName() });
  $("code").value = "";
  await load();
  toast("이 기기를 등록했습니다");
}

const showCodeError = (text) => {
  $("pair-error").textContent = text;
  $("code").setAttribute("aria-invalid", Boolean(text));
};

$("pair-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  showCodeError("");
  try {
    await pair($("code").value);
  } catch (error) {
    showCodeError(error.message);
    $("code").select();
  }
});

// --- Editing -------------------------------------------------------------

const pluginById = (id) => state.plugins.find((plugin) => plugin.id === id);
const widgetOf = (item) => pluginById(item.plugin)?.widgets.find((widget) => widget.id === item.widget);
const draftOf = ({ pages, loop, disabled, plugin_settings, screen, night }) =>
  structuredClone({ pages, loop, disabled, plugin_settings, screen, night });
const isDirty = () => JSON.stringify(draft) !== JSON.stringify(draftOf(state));

const nameOf = (item) => widgetOf(item)?.name ?? `${item.plugin}/${item.widget}`;
const pageName = (page) => page.map(nameOf).join(" + ") || "빈 페이지";
const isShown = (item) => !draft.disabled.includes(item.plugin);
const pagesWith = (id) => draft.pages.filter((page) => page.some((item) => item.plugin === id));

function accept(next) {
  state = next;
  for (const plugin of state.plugins) state.plugin_settings[plugin.id] ??= {};
  const before = draft?.pages ?? [];
  draft = draftOf(state);
  for (const page of draft.pages) {
    const same = before.find((old) => thumbs.has(old) && JSON.stringify(old) === JSON.stringify(page));
    if (!same) continue;
    thumbs.set(page, thumbs.get(same)); // Until it is drawn again.
    thumbs.delete(same);
  }
  render();
}

/** Takes over what an installation changed. It leaves the settings alone, so edits made meanwhile are kept. */
function acceptPlugins(next) {
  if (!isDirty()) return accept(next);
  state = next;
  for (const plugin of state.plugins) {
    state.plugin_settings[plugin.id] ??= {};
    draft.plugin_settings[plugin.id] ??= {};
  }
  render();
}

async function load() {
  accept(await api("GET", "/api/admin/state"));
  $("pair").hidden = true;
  $("admin").hidden = false;
  showView();
}

function changed() {
  const dirty = isDirty();
  root.classList.toggle("dirty", dirty);
  $("save-state").textContent = dirty ? "저장하지 않은 변경이 있습니다" : "모두 저장됨";
  $("save").disabled = $("discard").disabled = !dirty;
  showDisplay();
  updatePreview();
}

// Installing and removing replace the whole state, which would drop unsaved edits.
function requireSaved() {
  if (isDirty()) throw new Error("바꾼 설정을 먼저 저장하거나 취소하세요");
}

function switchPlugin(id, on) {
  draft.disabled = draft.disabled.filter((other) => other !== id);
  if (!on) draft.disabled.push(id);
  render();
}

// --- Views ---------------------------------------------------------------

const views = [...document.querySelectorAll("[data-view]")];
const links = [...document.querySelectorAll(".top nav a")];
const VIEWS = {
  pages: renderPages, screen: renderScreen, plugins: renderPlugins, plugin: renderPlugin, store: renderStore, system: renderSystem,
};

let listPlace = 0; // Where the list of the store was scrolled to when a plugin was opened on a phone.

/** The address holds the open view, so the back button and reloading work: #pages, #plugin/clock. */
function showView() {
  let [view, id = ""] = location.hash.slice(1).split("/");
  if (view === "plugin" && !pluginById(id)) [view, id] = ["plugins", ""];
  if (!(view in VIEWS)) [view, id] = ["pages", ""];
  const inStore = view === "store" && route.view === "store";
  if (inStore && id && !route.id) listPlace = scrollY;
  const moved = view !== route.view || id !== route.id;
  Object.assign(route, { view, id });

  for (const el of views) el.hidden = el.dataset.view !== view;
  for (const link of links) {
    if (link.hash === `#${view === "plugin" ? "plugins" : view}`) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  for (const id of ["picker", "sheet"]) $(id).close();
  if (view !== "screen") {
    $("preview-size").value = "";
    showLive(false);
  }
  const place = document.querySelector(`[data-preview="${view}"]`);
  (place ?? document.body).append($("preview"));
  $("preview").hidden = !place;
  render();
  // Beside the list, choosing a plugin moves nothing.
  if (moved && !(inStore && !small.matches)) scrollTo(0, inStore && !id ? listPlace : 0);
  watchScreen();
  watchDisplay();
  watchBackends();
  if (!store && (view === "store" || (view === "pages" && !draft.pages.length))) loadStore();
  if (view === "screen") guarded(() => calibrate())();
}

function go(name) {
  // Unlike setting location.hash, this sends no hashchange event that would scroll back to the top later.
  if (location.hash !== `#${name}`) history.pushState(null, "", `#${name}`);
  showView();
}

function render() {
  selected = Math.max(0, Math.min(selected, draft.pages.length - 1));
  root.classList.toggle("nopages", !draft.pages.length);
  renderBanner();
  renderBadge();
  if (route.view) keepFocus(VIEWS[route.view]);
  if (updating()) watchUpdate();
  changed();
}

// --- Preview -------------------------------------------------------------

const PREVIEW_SIZES = ["480x320", "800x480", "1024x600", "1280x720", "1920x1080"];
let previewTimer;
let previewError = "";

const LIVE_INTERVAL = 1000;
const SETTLE_INTERVAL = 200; // While a plugin is starting with new settings.
const MAX_PICTURE = 1920;
const picture = $("preview-screen");
let live = false; // Showing the physical screen instead of the draft.
let liveTimer;
let liveRun = 0;
let liveTag;
let liveError = "";

/** The size of a screen in logical pixels, after scaling and rotation. Without a mode, that of the Pi's own one. */
function screenSize(mode) {
  const screen = draft.screen ?? state.display?.current;
  const [width, height] = (mode || screen?.mode || PREVIEW_SIZES[0]).split("x").map(Number);
  const scale = screen?.scale ?? 1;
  const size = [Math.round(width / scale), Math.round(height / scale)];
  return screen?.rotation % 180 ? size.reverse() : size;
}

function previewSize() {
  if (live && picture.naturalWidth) return [picture.naturalWidth, picture.naturalHeight];
  return screenSize($("preview-size").value);
}

function fitPreview() {
  if (!state) return;
  for (const [name, [width, height]] of [["--page", screenSize()], ["--shown", previewSize()]]) {
    root.style.setProperty(name, width / height);
  }
}

const shownPages = () => draft.pages.filter((page) => page.some(isShown));

// Empty pages and switched-off plugins are not displayed, so the server does not count them.
function drawnPage() {
  const index = shownPages().indexOf(draft.pages[selected]);
  return route.view === "pages" ? index : Math.max(0, index);
}

function updatePreview() {
  fitPreview();
  showPreviewStatus();
  clearTimeout(previewTimer);
  if (live) return;
  clearTimeout(liveTimer); // Do not restart plugins in the middle of typing.
  liveRun++;
  thumbsDue = 0;
  previewTimer = setTimeout(watchScreen, 250);
}

function showPreviewStatus() {
  const [width, height] = previewSize();
  let text = previewError;
  if (live) text = liveError || `지금 Pi 화면입니다${isDirty() ? ". 저장하지 않은 변경은 나오지 않습니다" : ""}`;
  else if (drawnPage() < 0) text = "";
  $("preview-status").textContent = text;
  $("preview-status").hidden = !text;
  $("look-text").textContent = text || (draft.pages.length ? `${selected + 1}번째 페이지, ${width}×${height}` : "보여 줄 페이지가 없습니다");
}

$("preview-size").append(new Option("이 기기 크기", ""), ...PREVIEW_SIZES.map((size) => new Option(size.replace("x", "×"), size)));
$("preview-size").onchange = updatePreview;

// The picture of one page of the draft, or null while a plugin is still starting.
async function askPicture(page, [width, height]) {
  const { pages, disabled, plugin_settings } = draft;
  const shrink = Math.min(1, MAX_PICTURE / Math.max(width, height));
  const size = { width: Math.round(width * shrink), height: Math.round(height * shrink) };
  const response = await (live
    ? send("/api/admin/screen.png") // The browser sends the ETag along, so an unchanged screen costs almost no traffic.
    : send("/api/admin/picture", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pages, disabled, plugin_settings, page, ...size }),
    }));
  if (!response.ok) {
    const detail = (await response.json().catch(() => null))?.detail;
    throw new ApiError(response.status, detail ?? `요청 실패 (${response.status})`);
  }
  return response.status === 204 ? null : { blob: await response.blob(), tag: response.headers.get("ETag") };
}

function setPicture(img, blob) {
  const old = img.src;
  img.src = URL.createObjectURL(blob);
  img.hidden = false;
  if (old) URL.revokeObjectURL(old);
}

const THUMB_INTERVAL = 15000;
let thumbsDue = 0; // When to draw the small pictures again.
const thumbs = new WeakMap(); // The small picture of each page in the draft.

function thumbOf(page) {
  if (!thumbs.has(page)) thumbs.set(page, h("img", { alt: "", draggable: false, hidden: true }));
  return thumbs.get(page);
}

async function drawThumbs(run) {
  const [width, height] = previewSize();
  const zoom = Math.max(240 / width, 100 / height); // The server draws nothing smaller than 100 pixels.
  let complete = true;
  for (const [index, page] of shownPages().entries()) {
    const drawn = await askPicture(index, [width * zoom, height * zoom]);
    if (run !== liveRun) return;
    if (drawn) setPicture(thumbOf(page), drawn.blob);
    else complete = false;
  }
  if (complete) thumbsDue = Date.now() + THUMB_INTERVAL;
}

// Asks for the physical screen or the drawn draft again and again, but only while someone can see it.
async function watchScreen() {
  clearTimeout(liveTimer);
  const run = ++liveRun;
  if (!state || document.hidden || $("admin").hidden || $("preview").hidden) return;
  const page = drawnPage();
  let error = "";
  try {
    if (live || (page >= 0 && draft.pages.length)) {
      const drawn = await askPicture(page, previewSize());
      if (run !== liveRun) return;
      if (!drawn) {
        liveTimer = setTimeout(watchScreen, SETTLE_INTERVAL);
        return;
      }
      if (!drawn.tag || drawn.tag !== liveTag) setPicture(picture, drawn.blob);
      liveTag = drawn.tag;
    }
    if (!live && route.view === "pages" && Date.now() >= thumbsDue) await drawThumbs(run);
    if (run !== liveRun) return;
  } catch (failure) {
    if (run !== liveRun) return;
    if (failure.status === 401) return showPairing();
    error = failure.message;
  }
  // An old picture would pass for the current screen. For a draft, the message explains it.
  picture.hidden = live ? Boolean(error) : page < 0 || (picture.hidden && Boolean(error));
  if (live) liveError = error;
  else previewError = error;
  showPreviewStatus();
  liveTimer = setTimeout(watchScreen, LIVE_INTERVAL);
}

picture.onload = fitPreview;
document.addEventListener("visibilitychange", watchScreen);
function showLive(on) {
  $("preview-live").checked = on;
  if (live === on) return;
  live = on;
  liveError = previewError = "";
  $("preview-size-field").hidden = $("look-turn").hidden = live;
  liveTag = undefined;
  picture.hidden = true; // Until a fresh one arrives.
  updatePreview();
  watchScreen();
}
$("preview-live").onchange = () => showLive($("preview-live").checked);

// --- Pictures that need no running plugin --------------------------------

const sampleFiles = new Map(); // The address of each picture that was loaded, or the request for it.

async function loadSample(path) {
  const response = await send(path);
  if (response.status === 404) return null; // The plugin has none.
  if (!response.ok) throw new ApiError(response.status, "");
  return URL.createObjectURL(await response.blob());
}

/** An example of a widget in one theme, as the plugin brings it along. It appears once it is loaded. */
function sample(plugin, widget, theme) {
  const img = h("img", { alt: "", draggable: false, hidden: true, decoding: "sync" });
  const path = `/api/admin/samples/${plugin.id}/${widget.id}/${theme}`;
  const key = `${path} ${plugin.version}`;
  const show = (url) => url && Object.assign(img, { src: url, hidden: false });
  if (!sampleFiles.has(key)) {
    const loading = loadSample(path);
    sampleFiles.set(key, loading);
    loading.then((url) => sampleFiles.set(key, url), () => sampleFiles.delete(key));
  }
  const known = sampleFiles.get(key);
  if (known instanceof Promise) known.then(show, () => {});
  else show(known);
  return img;
}

const themeSetting = (widget) => Object.entries(widget?.settings.properties ?? {}).find(([, spec]) => spec.format === "theme");
const themesOf = (widget) => themeSetting(widget)?.[1].oneOf ?? [];

function themeOf(item) {
  const [key, spec] = themeSetting(widgetOf(item)) ?? [];
  return key ? item.settings[key] ?? spec.default : "plain";
}

const withTheme = (widget, theme) => {
  const [key] = themeSetting(widget) ?? [];
  return key ? { [key]: theme } : {};
};

const board = (name, img, className = "board") => h("span", { className, "aria-hidden": true }, h("span", { className: "blank", textContent: name }), img);
const cover = (plugin, widget = plugin.widgets?.[0]) => board(plugin.name, widget && sample(plugin, widget, plugin.store?.theme ?? "plain"));

/** A small picture of a page for lists: the drawn one if there is one, or else the examples of its widgets. */
function pageBoard(page) {
  const drawn = thumbs.get(page);
  if (drawn && !drawn.hidden) return board("", h("img", { alt: "", src: drawn.src }), "board page");
  return h("span", { className: "board page halves", "aria-hidden": true }, page.map((item) => {
    const widget = widgetOf(item);
    return h("span", {}, h("span", { className: "blank", textContent: nameOf(item) }), widget && sample(pluginById(item.plugin), widget, themeOf(item)));
  }));
}

// --- Settings with a search ----------------------------------------------

const MAX_FOUND = 200;
const FRESH = 60_000;
const FAILED = 5 * 60_000; // A service may block the Pi after some wrong logins, so do not repeat one at every click.
const TYPING = 500; // Every search is a request to a service on the internet, so wait for the end of the word.
const choiceFiles = new Map(); // Long lists, loaded once for each version of a plugin.

/** Whether a program of the plugin finds the choices. They depend on its settings and secrets, and can change. */
const isProgram = (file) => file.endsWith(".py");

function choicesKey(plugin, file, query) {
  const key = `${plugin.id} ${plugin.version} ${file}`;
  return isProgram(file) ? `${key} ${JSON.stringify([draft.plugin_settings[plugin.id] ?? {}, query])}` : key;
}

/** The titles of the secrets that a plugin cannot work without and does not have yet. */
const missingSecrets = (plugin) => Object.entries(plugin.secrets)
  .filter(([name, spec]) => spec.required && !state.secrets[plugin.id]?.includes(name))
  .map(([, spec]) => spec.title);

/** With a query, the program itself searches for it. An empty one asks what the current value is called. */
async function loadChoices(plugin, file, query) {
  const missing = isProgram(file) ? missingSecrets(plugin) : [];
  if (missing.length) throw new Error(`공통 설정에 먼저 입력하세요: ${missing.join(", ")}`);
  const key = choicesKey(plugin, file, query);
  const settings = draft.plugin_settings[plugin.id] ?? {};
  if (!choiceFiles.has(key)) {
    const path = `/api/admin/plugins/${encodeURIComponent(plugin.id)}/choices/${encodeURIComponent(file)}`;
    const request = isProgram(file) ? api("POST", path, { settings, query }) : api("GET", path);
    const loading = request.then((all) => all.map((one) => ({ ...one, text: searchable(Object.values(one).join(" ")) })));
    const forget = () => choiceFiles.get(key) === loading && choiceFiles.delete(key);
    choiceFiles.set(key, loading);
    // Only programs without a query have a button to try again, see connectionCheck().
    const again = isProgram(file) && query === undefined ? FAILED : 0;
    loading.then(() => isProgram(file) && setTimeout(forget, FRESH), () => (again ? setTimeout(forget, again) : forget()));
  }
  return choiceFiles.get(key);
}

/** After a secret changed, a program may find other choices. */
function forgetChoices(plugin) {
  for (const key of choiceFiles.keys()) if (key.startsWith(`${plugin.id} `)) choiceFiles.delete(key);
}

const searchable = (text) => text.toLowerCase().replace(/\s+/g, "");

function findChoices(all, query) {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const start = searchable(query);
  const found = all.filter((one) => words.every((word) => one.text.includes(word)));
  const first = (one) => searchable(one.title).startsWith(start);
  return [...found.filter(first), ...found.filter((one) => !first(one))];
}

const howMany = (found) => (found.length > MAX_FOUND
  ? `${found.length}개 중 ${MAX_FOUND}개만 보입니다. 더 자세히 입력하세요` : `${found.length}개`);

let searchCount = 0;

/** A text field that suggests choices. Only picking one changes the setting, not every typed letter. */
function searchField(label, spec, value, plugin, set) {
  const id = `search-${++searchCount}`;
  const input = h("input", { type: "text", id, autocomplete: "off", placeholder: "이름으로 검색" });
  const list = h("ul", { id: `${id}-list`, className: "found", hidden: true });
  const chosen = h("small", { hidden: true });
  const status = h("small", { hidden: true, role: "status" });
  list.setAttribute("role", "listbox");
  list.setAttribute("aria-label", label);
  for (const [name, text] of [["role", "combobox"], ["aria-autocomplete", "list"], ["aria-controls", list.id]]) {
    input.setAttribute(name, text);
  }
  if (spec.maxLength !== undefined) input.maxLength = Math.max(spec.maxLength, 40); // Names may be longer than values.
  let all = [];
  let active = -1;
  let shown = ""; // What the field says without a search.
  let latest; // The request whose answer counts.
  let typing; // The timer until the program searches.

  const popup = h("div", { className: "popup", hidden: true }, status, list); // Over the page, so that nothing moves away from a click.

  popup.onmousedown = (event) => event.preventDefault(); // Dragging its scrollbar would close it.

  const say = (el, text) => {
    el.textContent = text;
    el.hidden = !text;
    popup.hidden = list.hidden && status.hidden;
  };
  const mark = (index) => {
    active = index;
    [...list.children].forEach((el, i) => el.setAttribute("aria-selected", i === index));
    if (index < 0) return input.removeAttribute("aria-activedescendant");
    input.setAttribute("aria-activedescendant", list.children[index].id);
    list.children[index].scrollIntoView({ block: "nearest" });
  };
  const close = () => {
    clearTimeout(typing);
    list.hidden = true;
    say(status, "");
    mark(-1);
    input.setAttribute("aria-expanded", false);
  };
  const showChosen = () => {
    const one = all.find((other) => other.const === value);
    input.value = shown = one?.title ?? value;
    say(chosen, one?.description ?? "");
  };
  const pick = (next) => {
    const same = next === value;
    value = next;
    showChosen();
    close();
    if (!same) set(value);
  };
  const option = (title, description, next, index, one) => {
    const choose = () => {
      if (one) all = [one]; // Its name is not in a list that was loaded before.
      pick(next);
    };
    const el = h("li", { id: `${list.id}-${index}`, onclick: choose }, h("span", { textContent: title }));
    if (description) el.append(hint(description));
    el.setAttribute("role", "option");
    el.onpointerdown = (event) => event.preventDefault(); // Keep the focus, or the list would close before the click.
    return el;
  };
  /** Lets the program search, once nothing was typed for a moment. */
  const ask = () => {
    const query = input.value.trim();
    say(chosen, "");
    close();
    if (query.length < 2) return say(status, query && "두 글자 이상 입력하세요");
    say(status, "찾는 중…");
    typing = setTimeout(async () => {
      let found = [];
      let problem = "검색 결과가 없습니다";
      try {
        found = await loadChoices(plugin, spec.choices, query);
      } catch (error) {
        problem = error.message;
      }
      if (document.activeElement !== input || input.value.trim() !== query) return;
      show(found, problem);
    }, TYPING);
  };
  const show = (found, problem) => {
    list.replaceChildren(...found.slice(0, MAX_FOUND).map((one, i) => option(one.title, one.description, one.const, i, one)));
    list.hidden = !found.length;
    input.setAttribute("aria-expanded", !list.hidden);
    mark(-1);
    list.scrollTop = 0;
    say(status, found.length ? howMany(found) : problem);
  };
  const search = (event) => {
    if (spec.query) return ask();
    const query = input.value.trim();
    say(chosen, ""); // It describes the old choice.
    if (!query) return browse();
    const found = findChoices(all, query);
    // Halfway through a Korean syllable nothing may match, although the finished one will.
    if (!found.length && event?.isComposing) return;
    const allowed = query.length <= (spec.maxLength ?? Infinity);
    list.replaceChildren(...(found.length
      ? found.slice(0, MAX_FOUND).map((one, i) => option(one.title, one.description, one.const, i))
      : allowed ? [option(`"${query}" 그대로 쓰기`, "", query, 0)] : []));
    list.hidden = !list.children.length;
    input.setAttribute("aria-expanded", !list.hidden);
    mark(-1);
    list.scrollTop = 0;
    if (!found.length) say(status, "검색 결과가 없습니다");
    else say(status, howMany(found));
  };

  /** Everything there is, for people who do not know what to type. */
  const browse = () => (all.length ? show(all, "") : close());

  const load = async () => {
    const loading = latest = loadChoices(plugin, spec.choices, spec.query ? "" : undefined);
    let problem = "";
    try {
      const loaded = await loading;
      if (loading !== latest) return;
      all = loaded;
    } catch (error) {
      if (loading !== latest) return;
      problem = isProgram(spec.choices) ? error.message : "검색 목록을 불러오지 못했습니다. 값을 직접 입력할 수 있습니다";
    }
    const focused = document.activeElement === input;
    if (focused && input.value !== shown) search();
    else {
      showChosen();
      if (focused) input.select();
      if (focused && !spec.query && !problem) browse();
    }
    if (problem) say(chosen, problem);
  };

  close();
  input.value = shown = value;
  input.oninput = search;
  input.onfocus = () => {
    input.select();
    if (!spec.query) load(); // The address or the token may be another one by now.
  };
  input.onclick = () => {
    if (!spec.query && list.hidden && input.value === shown) browse(); // It may have been closed with Escape.
  };
  input.dataset.choices = plugin.id;
  input.addEventListener("refresh", load);
  input.onblur = () => {
    if (!input.value.trim() && value) pick("");
    else showChosen();
    close();
  };
  input.onkeydown = (event) => {
    if (event.isComposing) return;
    const count = list.hidden ? 0 : list.children.length;
    if (event.key === "Escape" && count) {
      showChosen();
      close();
    } else if (event.key === "Enter" && count) {
      if (active >= 0 || input.value !== shown) list.children[Math.max(active, 0)].click();
      else close(); // Nothing was typed, so the first of all choices is not what is meant.
    } else if ((event.key === "ArrowDown" || event.key === "ArrowUp") && count) {
      const step = event.key === "ArrowDown" ? 1 : -1;
      mark(active < 0 && step < 0 ? count - 1 : (active + step + count) % count);
    } else return;
    event.preventDefault();
  };
  load();

  return h("div", { className: "f" }, h("label", { htmlFor: id, textContent: label }),
    h("div", { className: "combo" }, input, popup), chosen, spec.description && hint(spec.description));
}

/** One setting. Its label belongs to the control, so a click on the name works too. */
function field(key, spec, required, settings, plugin, scope) {
  const value = settings[key] ?? spec.default;
  const label = spec.title ?? key;
  const set = (next) => {
    if (next === undefined) delete settings[key];
    else settings[key] = next;
    changed();
  };
  if (spec.format === "search") return searchField(label, spec, value ?? "", plugin, set);

  const more = spec.description && hint(spec.description);
  if (spec.type === "boolean") {
    const input = h("input", { type: "checkbox", role: "switch", checked: value === true, "data-key": `${scope} ${key}` });
    input.onchange = () => set(input.checked);
    return h("label", { className: "f sw" }, h("span", { textContent: label }, more), input);
  }

  let input;
  const options = spec.oneOf?.map((option) => [option.const, option.title ?? option.const])
    ?? spec.enum?.map((option) => [option, option]);
  if (options) {
    input = h("select", {}, options.map(([, text]) => new Option(text)));
    input.selectedIndex = options.findIndex(([option]) => option === value);
    input.onchange = () => set(options[input.selectedIndex][0]);
  } else if (spec.type === "integer" || spec.type === "number") {
    input = h("input", { type: "number", value: value ?? "", step: spec.type === "integer" ? 1 : "any" });
    if (spec.minimum !== undefined) input.min = spec.minimum;
    if (spec.maximum !== undefined) input.max = spec.maximum;
    input.oninput = () => set(input.value === "" ? undefined : input.valueAsNumber);
  } else if (spec.type === "string") {
    input = h("input", { type: "text", value: value ?? "" });
    if (spec.maxLength !== undefined) input.maxLength = spec.maxLength;
    input.oninput = () => set(input.value);
  } else {
    return hint(`${label}: 이 화면에서 바꿀 수 없는 형식입니다`);
  }
  input.required = required;
  input.dataset.key = `${scope} ${key}`;
  return h("label", { className: "f" }, h("span", { textContent: label }), input, more);
}

function schemaFields(schema, settings, plugin, scope) {
  const required = schema.required ?? [];
  return Object.entries(schema.properties ?? {}).map(([key, spec]) => field(key, spec, required.includes(key), settings, plugin, scope));
}

/** The settings of one widget. The theme is chosen from pictures instead, and fonts, which are rarely changed, come last. */
function widgetFields(item) {
  const { properties = {}, required } = widgetOf(item).settings;
  const own = Object.entries(properties).filter(([, spec]) => spec.format !== "theme");
  const isFont = ([, spec]) => spec.format === "font";
  const sorted = [...own.filter((one) => !isFont(one)), ...own.filter(isFont)];
  return schemaFields({ properties: Object.fromEntries(sorted), required }, item.settings, pluginById(item.plugin), "widget");
}

const hasShared = (plugin) => Object.keys(plugin.settings.properties ?? {}).length + Object.keys(plugin.secrets).length > 0;

/** The settings and secrets that all widgets of a plugin share. */
function sharedFields(plugin) {
  const connection = connectionCheck(plugin);
  const settings = schemaFields(plugin.settings, draft.plugin_settings[plugin.id], plugin, "shared");
  for (const el of settings) el.addEventListener("input", () => connection?.clear());
  return [
    ...settings,
    ...Object.entries(plugin.secrets).map(([name, spec]) => secretField(plugin, name, spec, connection)),
    ...(connection ? [connection.el] : []),
  ];
}

/** The program that lists all choices of a plugin. It needs the shared settings, so it also shows whether they work. */
const listingProgram = (plugin) => plugin.widgets.flatMap((widget) => Object.values(widget.settings.properties ?? {}))
  .find((spec) => spec.format === "search" && isProgram(spec.choices) && !spec.query)?.choices;

/** Tries the shared settings as they are typed, before they are saved. Null if there is nothing to try them with. */
function connectionCheck(plugin) {
  const file = listingProgram(plugin);
  if (!file) return null;
  const result = h("span", { role: "status" });
  let latest = 0; // The check whose answer counts.

  const say = (text, wrong = false) => {
    result.textContent = text || "설정을 넣은 뒤 연결을 확인하세요";
    result.classList.toggle("wrong", wrong);
  };
  const clear = () => {
    latest += 1;
    say("");
  };
  const check = async () => {
    const run = ++latest;
    say("연결하는 중");
    let text, wrong = false;
    try {
      const found = await loadChoices(plugin, file);
      const same = (one) => JSON.stringify(one.plugin_settings[plugin.id] ?? {});
      const unsaved = same(draft) !== same(state) ? ". 저장을 눌러야 Pi 화면에 적용됩니다" : "";
      text = `연결됨, ${found.length}개를 찾았습니다${unsaved}`;
    } catch (error) {
      [text, wrong] = [error.message, true];
    }
    if (run !== latest) return;
    say(text, wrong);
    for (const input of document.querySelectorAll("[data-choices]")) {
      if (input.dataset.choices === plugin.id) input.dispatchEvent(new Event("refresh"));
    }
  };
  const again = () => {
    forgetChoices(plugin);
    return check();
  };
  say("");
  // What is known already is shown at once, but opening a page is no reason to connect.
  queueMicrotask(() => choiceFiles.has(choicesKey(plugin, file)) && check());
  return { el: h("div", { className: "line test" }, result, button("연결 확인", guarded(again))), clear, check };
}

/** Saved at once and apart from the other settings, as the server never sends a secret back. */
function secretField(plugin, name, spec, connection) {
  const path = `/api/admin/plugins/${encodeURIComponent(plugin.id)}/secrets/${encodeURIComponent(name)}`;
  const box = h("div", { className: "f" });
  const id = `secret-${plugin.id}-${name}`;
  const stored = () => state.secrets[plugin.id]?.includes(name) ?? false;

  const update = (saved) => {
    const others = (state.secrets[plugin.id] ?? []).filter((other) => other !== name);
    state.secrets[plugin.id] = saved ? [...others, name] : others;
    forgetChoices(plugin);
    draw();
    showBackendStatus();
    watchBackends();
    if (saved) connection?.check();
    else connection?.clear();
  };

  const draw = (editing = !stored()) => {
    if (!editing) {
      const change = button("변경", () => {
        draw(true);
        box.querySelector("input").focus();
      }, { "aria-label": `${spec.title} 변경` });
      const remove = button("삭제", guarded(async () => {
        const body = [`다시 넣을 때까지 ${plugin.name} 위젯에 값이 나오지 않을 수 있습니다.`];
        if (!(await ask({ title: `${eul(spec.title)} 삭제할까요?`, body, action: "삭제", danger: true }))) return;
        await api("DELETE", path);
        update(false);
      }), { className: "b del", "aria-label": `${spec.title} 삭제` });
      box.replaceChildren(h("span", { textContent: spec.title }),
        h("div", { className: "line kept" }, h("span", { textContent: "저장됨" }), h("span", { className: "r" }, change, remove)));
      return;
    }
    const input = h("input", { type: "password", id, autocomplete: "off", maxLength: 8192 });
    const save = button("저장", guarded(async () => {
      if (!input.value) throw new Error(`${eul(spec.title)} 입력하세요`);
      await api("PUT", path, { value: input.value });
      update(true);
      toast(`${eul(spec.title)} 저장했습니다`);
    }), { "aria-label": `${spec.title} 저장` });
    input.onkeydown = (event) => event.key === "Enter" && !event.isComposing && save.click();
    box.replaceChildren(
      h("label", { htmlFor: id, textContent: spec.required ? spec.title : `${spec.title} (선택)` }),
      h("div", { className: "put" }, input, save, stored() && button("취소", () => draw())),
      ...(spec.description ? [hint(spec.description)] : []),
      hint("암호화되지 않은 채 Pi로 전송됩니다. 믿을 수 있는 내부망에서만 입력하세요"));
  };
  draw();
  return box;
}

// --- The page on the Pi --------------------------------------------------

const DISPLAY_INTERVAL = 1000;
let display = null; // What the Pi's screen shows, once known.
let displayTimer;
let displayRun = 0;

// The Pi only knows the saved pages, so their numbers mean nothing for a draft with others.
const pagesSaved = () => JSON.stringify([draft.pages, draft.disabled]) === JSON.stringify([state.pages, state.disabled]);
const pageOnPi = () => (display?.online && display.revision === state.revision && pagesSaved() ? display.page : null);

function whyNotShown() {
  if (!draft.pages[selected]?.some(isShown)) return "Pi 화면에 나오지 않는 페이지입니다";
  if (!pagesSaved()) return "저장하면 Pi에 표시할 수 있습니다";
  if (display && !display.online) return "Pi 화면이 응답하지 않습니다";
  return "";
}

/** Only the status and the button change, so that edits on the page are kept. */
function showDisplay() {
  if (route.view !== "pages") return;
  const current = pageOnPi();
  [...$("page-strip").querySelectorAll(".live")].forEach((el, i) => (el.hidden = i !== current));
  const here = selected === current;
  const text = whyNotShown() || (here ? `지금 Pi에 표시 중${display.dark ? ", 화면은 꺼져 있습니다" : ""}` : "");
  const next = text || (display ? "button" : "");
  if ($("show").dataset.shown === next) return;
  $("show").dataset.shown = next;
  $("show").className = here ? "note" : text ? "calm" : "";
  keepFocus(() => $("show").replaceChildren(next === "button" ? button("Pi에 표시", guarded(showOnPi), { "data-key": "show" }) : text));
}

async function watchDisplay() {
  clearTimeout(displayTimer);
  const run = ++displayRun;
  if (!state || document.hidden || $("admin").hidden || route.view !== "pages") return;
  try {
    const next = await api("GET", "/api/admin/display");
    if (run !== displayRun) return;
    display = next;
  } catch (error) {
    if (run !== displayRun) return;
    if (error.status === 401) return showPairing();
    display = null;
  }
  showDisplay();
  displayTimer = setTimeout(watchDisplay, DISPLAY_INTERVAL);
}

document.addEventListener("visibilitychange", watchDisplay);

async function showOnPi() {
  await api("POST", "/api/admin/display", { revision: state.revision, page: selected });
  watchDisplay();
}

// --- Pages ---------------------------------------------------------------

function selectPage(index) {
  selected = index;
  part = 0;
  keepFocus(renderPages);
  showDisplay();
  showPreviewStatus();
  watchScreen();
}

function movePage(from, to) {
  const current = draft.pages[selected];
  draft.pages.splice(to, 0, ...draft.pages.splice(from, 1));
  selected = draft.pages.indexOf(current);
  render();
}

function removePage() {
  draft.pages.splice(selected, 1);
  part = 0;
  render();
}

function addPage(item) {
  selected = draft.pages.push([item]) - 1;
  part = 0;
  render();
}

function thumb(page, index) {
  const name = pageName(page);
  const note = !page.length ? "비어 있음" : page.some(isShown) ? "" : "꺼짐";
  const el = h("button", {
    type: "button", className: "thumb", onclick: () => selectPage(index), "data-key": `page ${index}`,
    "aria-label": `${index + 1}페이지 ${name}${note ? `, ${note}` : ""}`, "aria-pressed": index === selected,
  }, board(note || name, !note && thumbOf(page), "board page"),
  h("span", { className: "cap" }, h("span", { className: "no", textContent: index + 1 }), h("span", { className: "nm", textContent: name }),
    h("span", { className: "live", textContent: "표시 중", hidden: true })));
  el.onpointerdown = (event) => startDrag(event, el, index);
  el.oncontextmenu = (event) => event.preventDefault(); // A long press starts dragging.
  return el;
}

const newPage = () => pickWidget("새 페이지에 보여 줄 위젯", addPage);

/** All pages share one row as long as they are wide enough to tell apart, then they wrap. */
function fitStrip() {
  const most = Math.max(1, Math.floor(($("page-strip").clientWidth + 14) / 146));
  $("page-strip").style.setProperty("--cols", Math.min(most, Math.max(5, draft.pages.length + 1)));
}

function renderStrip() {
  const add = h("button", { type: "button", className: "thumb add", onclick: newPage, "data-key": "add" },
    h("span", { className: "board page empty" }, icon("plus")),
    h("span", { className: "cap" }, h("span", { className: "nm", textContent: "페이지 추가" })));
  $("page-strip").replaceChildren(...draft.pages.map(thumb), add);
  fitStrip();
}

/** On a phone, this stands for the strip. */
function renderChooser() {
  const count = draft.pages.length;
  const step = (by, label, key) => button([icon(key)], () => selectPage((selected + by + count) % count), {
    className: "b sq", "aria-label": label, "data-key": key, disabled: draft.loop ? count < 2 : !draft.pages[selected + by],
  });
  $("chooser").replaceChildren(step(-1, "이전 페이지", "left"),
    button([h("span", {}, h("strong", { textContent: pageName(draft.pages[selected]) }), hint(`${count}개 중 ${selected + 1}번째`)), icon("down")],
      openSheet, { className: "b which", "aria-haspopup": "dialog", "data-key": "chooser" }),
    step(1, "다음 페이지", "right"));
}

function renderOrder() {
  const act = (name, label, action, disabled) => button([icon(name)], action, {
    className: "b sq", "aria-label": label, title: label, "data-key": `order ${name}`, disabled,
  });
  $("order").replaceChildren(h("span", { textContent: "순서" }),
    act("left", "앞으로 옮기기", () => movePage(selected, selected - 1), selected === 0),
    act("right", "뒤로 옮기기", () => movePage(selected, selected + 1), selected === draft.pages.length - 1),
    act("trash", "페이지 삭제", removePage));
}

function renderThemes(item, widget) {
  const themes = item ? themesOf(widget) : [];
  $("open").classList.toggle("plain", !themes.length);
  if (!themes.length) return $("themes").replaceChildren();
  const [key] = themeSetting(widget);
  const current = themeOf(item);
  const plugin = pluginById(item.plugin);
  $("themes").replaceChildren(h("div", { className: "themes" }, themes.map(({ const: id, title }) => h("button", {
    type: "button", className: "theme", "aria-pressed": id === current, "data-key": `theme ${id}`,
    onclick: () => {
      item.settings[key] = id;
      render();
    },
  }, board("", sample(plugin, widget, id)), h("span", { className: "nm", textContent: title ?? id })))),
  hint("테마 그림은 예시입니다. 실제 내용은 미리보기에 나옵니다"));
}

/** What keeps a widget from being shown, with the way out. */
function widgetNotice(item) {
  const plugin = pluginById(item.plugin);
  if (!plugin || !widgetOf(item)) {
    return h("div", { className: "warn2" }, h("span", { textContent: `${plugin?.name ?? item.plugin}: 설치되어 있지 않은 위젯입니다` }),
      h("a", { className: "b", href: `#store/${item.plugin}`, textContent: "스토어에서 보기" }));
  }
  if (!isShown(item)) {
    return h("div", { className: "warn2" }, h("span", { textContent: "플러그인이 꺼져 있어 표시되지 않습니다" }),
      button("켜기", () => switchPlugin(item.plugin, true), { "aria-label": `${plugin.name} 켜기` }));
  }
  if (missingSecrets(plugin).length) {
    return h("div", { className: "warn2" }, h("span", { textContent: `먼저 입력하세요: ${missingSecrets(plugin).join(", ")}` }),
      h("a", { className: "b", href: `#plugin/${plugin.id}`, textContent: "공통 설정" }));
  }
  return null;
}

function renderBeside(page) {
  const item = page[part];
  const name = item && nameOf(item);
  const swap = (from, to) => {
    [page[from], page[to]] = [page[to], page[from]];
    part = part === from ? to : part === to ? from : part;
    render();
  };
  const buttons = [];
  if (page.length === 2) buttons.push(button([icon("swap"), "좌우 자리 바꾸기"], () => swap(0, 1), { "data-key": "swap" }));
  if (page.length > 2) {
    buttons.push(h("div", { className: "put" },
      button([icon("left"), "왼쪽으로"], () => swap(part, part - 1), { disabled: part === 0, "data-key": "to left" }),
      button(["오른쪽으로", icon("right")], () => swap(part, part + 1), { disabled: part === page.length - 1, "data-key": "to right" })));
  }
  buttons.push(button([icon("split"), page.length ? "옆에 위젯 나란히 놓기" : "위젯 넣기"], () => pickWidget("이 페이지에 넣을 위젯", (added) => {
    part = page.push(added) - 1;
    render();
  }), { "data-key": "beside" }));
  if (page.length > 1) {
    buttons.push(button(`${name} 빼기`, () => {
      page.splice(part, 1);
      part = 0;
      render();
    }, { className: "b del", "data-key": "take out" }));
  }
  $("beside").replaceChildren(...buttons);
}

let tall = 0; // Widgets have different settings. The editor only grows, so that the page does not jump between them.

function renderPages() {
  if (!draft.pages.length) return renderFirst();
  const page = draft.pages[selected];
  part = Math.max(0, Math.min(part, page.length - 1));
  const item = page[part];
  const widget = item && widgetOf(item);
  const plugin = item && pluginById(item.plugin);

  renderStrip();
  renderChooser();
  renderOrder();
  if ($("sheet").open) renderSheet();
  $("page-title").textContent = pageName(page);
  renderThemes(item, widget);
  const tabs = page.length > 1 && segment("편집할 위젯", page.map((one, i) => h("button", {
    type: "button", textContent: nameOf(one), "aria-pressed": i === part, "data-key": `part ${i}`,
    onclick: () => {
      part = i;
      keepFocus(renderPages);
      showDisplay();
    },
  })));
  $("parts").replaceChildren(...[tabs, item && widgetNotice(item)].filter(Boolean));
  $("fields").replaceChildren(...(widget ? widgetFields(item) : []), ...(widget && hasShared(plugin)
    ? [h("a", { className: "tocommon", href: `#plugin/${plugin.id}` }, `${plugin.name} 공통 설정`, icon("right"))] : []));
  renderBeside(page);

  if (small.matches) return;
  tall = Math.max(tall, $("open").offsetHeight);
  $("open").style.setProperty("--tall", `${tall}px`);
}

let lastWidth = innerWidth;
window.addEventListener("resize", () => {
  if (!state || lastWidth === innerWidth) return;
  lastWidth = innerWidth;
  tall = 0;
  $("open").style.removeProperty("--tall");
  if (route.view === "pages") fitStrip();
  if (route.view === "screen") spreadHours();
});

/** What the page shows before there is anything on the Pi. */
function renderFirst() {
  const has = state.plugins.length > 0;
  const offered = (store ?? []).filter((plugin) => !plugin.blocked && !pluginById(plugin.id)).slice(0, 4);
  $("first").replaceChildren(h("h2", { textContent: "첫 페이지를 만들어 보세요" }),
    h("p", { textContent: `Pi 화면은 페이지를 한 장씩 넘겨 가며 봅니다. ${has ? "첫 페이지에 넣을 위젯을 고르세요" : "먼저 보고 싶은 플러그인을 설치하세요"}` }),
    ...(has ? [button("첫 페이지 만들기", newPage, { className: "b go", "data-key": "first" })] : []),
    h("div", { className: "starts" }, offered.map((plugin) => h("a", { href: `#store/${plugin.id}` },
      cover(plugin), h("strong", { textContent: plugin.name }), hint(plugin.store.headline || plugin.description)))),
    ...(!has && !offered.length ? [h("a", { className: "b", href: "#store", textContent: "스토어 열기" })] : []));
}

document.addEventListener("keydown", (event) => {
  const step = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
  if (!step || route.view !== "pages" || event.defaultPrevented || event.metaKey || event.altKey || event.ctrlKey) return;
  if ($("admin").hidden || event.target.closest("input, select, dialog") || document.querySelector("dialog[open]")) return;
  if (draft.pages[selected + step]) selectPage(selected + step);
});

// Dragging a page onto another one gives it that place. A mouse drags at once, a finger after a
// long press, because a short one scrolls.
const LONG_PRESS = 350;
let dragging = false;

function startDrag(event, el, from) {
  if (event.button !== 0 || !event.isPrimary) return;
  const watch = new AbortController();
  const others = [...$("page-strip").querySelectorAll(".thumb:not(.add)")];
  let to = from;
  const begin = () => {
    dragging = true;
    el.classList.add("dragged");
  };
  const press = event.pointerType === "mouse" ? null : setTimeout(begin, LONG_PRESS);
  const end = () => {
    clearTimeout(press);
    watch.abort();
    dragging = false;
    for (const other of others) other.classList.remove("dragged", "target");
  };
  const on = (type, action) => window.addEventListener(type, (next) => next.pointerId === event.pointerId && action(next), { signal: watch.signal });
  on("pointermove", (next) => {
    if (!dragging) {
      if (Math.hypot(next.clientX - event.clientX, next.clientY - event.clientY) < 8) return;
      if (press !== null) return end();
      begin();
    }
    const over = others.indexOf(document.elementFromPoint(next.clientX, next.clientY)?.closest(".thumb"));
    if (over >= 0) to = over;
    others.forEach((other, i) => other.classList.toggle("target", i === to && i !== from));
  });
  on("pointerup", () => {
    const moved = dragging && to !== from;
    end();
    if (moved) movePage(from, to);
  });
  on("pointercancel", end);
}
$("page-strip").addEventListener("touchmove", (event) => dragging && event.preventDefault(), { passive: false });

// --- The list of pages on a phone ----------------------------------------

function renderSheet() {
  const current = pageOnPi();
  $("sheet-list").replaceChildren(...draft.pages.map((page, index) => {
    const name = pageName(page);
    const row = h("li", { "aria-current": index === selected ? "true" : undefined },
      h("button", {
        type: "button", className: "pick", "data-key": `pick ${index}`,
        onclick: () => {
          $("sheet").close();
          selectPage(index);
        },
      }, pageBoard(page), h("span", {}, h("span", { className: "nm", textContent: name }),
        h("small", { className: index === current ? "live" : "", textContent: `${index + 1}번째${index === current ? ", 표시 중" : ""}` }))),
      h("button", { type: "button", className: "grip", "data-key": `grip ${index}`, "aria-label": `${name} 순서 바꾸기, 위아래 화살표 키로 이동` }, icon("grip")));
    const grip = row.lastChild;
    grip.onpointerdown = (event) => sortRow(event, grip, index);
    grip.onkeydown = (event) => {
      const to = index + ({ ArrowUp: -1, ArrowDown: 1 }[event.key] ?? 0);
      if (to === index || !draft.pages[to]) return;
      event.preventDefault();
      movePage(index, to);
      byKey(`grip ${to}`)?.focus();
    };
    return row;
  }));
}

function openSheet() {
  renderSheet();
  $("sheet").showModal();
  const current = $("sheet-list").querySelector("[aria-current]");
  current.querySelector(".pick").focus();
  current.scrollIntoView({ block: "nearest" });
}

/** Only the handle moves a page, so that the rest of the list scrolls as usual. */
function sortRow(event, grip, from) {
  if (event.button !== 0) return;
  const list = $("sheet-list");
  const rows = [...list.children];
  const height = rows[from].offsetHeight;
  const start = event.clientY + list.scrollTop;
  let pointer = event.clientY;
  let to = from;
  let frame;
  const place = () => {
    const by = Math.max(-from * height, Math.min((rows.length - 1 - from) * height, pointer + list.scrollTop - start));
    to = from + Math.round(by / height);
    rows.forEach((row, i) => {
      const shift = i === from ? by : i > from && i <= to ? -height : i < from && i >= to ? height : 0;
      row.style.transform = shift ? `translateY(${shift}px)` : "";
    });
  };
  const roll = () => { // Near its ends, the list scrolls along.
    const box = list.getBoundingClientRect();
    const speed = pointer < box.top + 40 ? -6 : pointer > box.bottom - 40 ? 6 : 0;
    if (speed) {
      list.scrollTop += speed;
      place();
    }
    frame = requestAnimationFrame(roll);
  };
  const end = (next) => {
    cancelAnimationFrame(frame);
    grip.onpointermove = grip.onpointerup = grip.onpointercancel = null;
    list.classList.remove("sorting");
    rows[from].classList.remove("lift");
    for (const row of rows) row.style.transform = "";
    if (next.type === "pointerup" && to !== from) movePage(from, to);
  };
  grip.setPointerCapture(event.pointerId);
  rows[from].classList.add("lift");
  list.classList.add("sorting");
  grip.onpointermove = (next) => {
    pointer = next.clientY;
    place();
  };
  grip.onpointerup = grip.onpointercancel = end;
  frame = requestAnimationFrame(roll);
}

$("sheet-add").onclick = () => {
  $("sheet").close();
  newPage();
};
small.addEventListener("change", () => $("sheet").close());

// --- Choosing a widget ---------------------------------------------------

/** Shows all widgets in the theme of the open page, as pages mostly look alike. */
function pickWidget(title, onpick) {
  if (!state.plugins.length) return go("store");
  const near = draft.pages[selected]?.[part];
  $("picker-title").textContent = title;
  $("picker-list").replaceChildren(...state.plugins.flatMap((plugin) => plugin.widgets.map((widget) => {
    const wanted = near && widgetOf(near) ? themeOf(near) : plugin.store.theme;
    const theme = themesOf(widget).some((one) => one.const === wanted) ? wanted : "plain";
    return h("button", {
      type: "button", className: "theme",
      onclick: () => {
        $("picker").close();
        onpick({ plugin: plugin.id, widget: widget.id, settings: withTheme(widget, theme) });
      },
    }, board("", sample(plugin, widget, theme)), h("span", { className: "nm", textContent: widget.name }),
    plugin.name !== widget.name && hint(plugin.name));
  })));
  $("picker").showModal();
}

// --- Screen --------------------------------------------------------------

let touch = null; // The state of the calibration, once known.
let touchOpen = false; // Whether its dialog is open.
let touchTimer;
let touchRequest = 0;

const minutesOf = (time) => Number(time.slice(0, 2)) * 60 + Number(time.slice(3));
const timeOf = (minutes) => [Math.floor(minutes / 60), minutes % 60].map((part) => String(part).padStart(2, "0")).join(":");

/** A setting with a few choices that are all visible. */
function choices(label, options, value, onpick, className = "") {
  const el = segment(label, options.map(([option, ...content]) => h("button", {
    type: "button", "aria-pressed": option === value, "data-key": `${label} ${option}`, onclick: () => onpick(option),
  }, content)));
  if (className) el.classList.add(className);
  return h("div", { className: "f" }, h("span", { textContent: label }), el);
}

function touchField() {
  if (!touch || !(state.display?.name.startsWith("SPI-") || touch.saved || touch.running || touch.ready)) return null;
  return h("div", { className: "f line" },
    h("span", { textContent: "터치 보정" }, hint(touch.saved ? "보정값이 저장되어 있습니다" : "LCD에 나타나는 점 다섯 개를 차례로 누릅니다")),
    h("span", { className: "r" },
      touch.saved && button("보정 제거", guarded(async () => {
        const body = ["Nookboard에서 적용한 보정만 지우고, 보정하기 전으로 돌아갑니다."];
        if (await ask({ title: "터치 보정을 제거할까요?", body, action: "보정 제거", danger: true })) await calibrate("reset");
      }), { "data-key": "untouch" }),
      button(touch.saved ? "다시 보정" : "보정 시작", guarded(async () => {
        requireSaved();
        await calibrate("start");
      }), { "data-key": "touch" })));
}

function screenFields() {
  const screen = draft.screen ?? state.display?.current;
  const fields = [];
  if (!state.display) {
    fields.push(h("div", { className: "warn2" }, h("span", { textContent: `화면을 확인할 수 없습니다: ${state.display_error}` })));
  } else {
    const set = (key, value) => {
      draft.screen = { ...screen, [key]: value };
      render();
    };
    const modes = [...new Set([...state.display.modes, screen.mode])];
    if (modes.length === 1) {
      fields.push(h("div", { className: "f" }, h("span", { textContent: "해상도" }),
        h("output", { textContent: screen.mode.replace("x", "×") }), hint("이 화면이 지원하는 해상도는 하나뿐입니다")));
    } else {
      const select = h("select", { "data-key": "mode" }, modes.map((mode) => new Option(mode.replace("x", "×"), mode)));
      select.value = screen.mode;
      select.onchange = () => set("mode", select.value);
      fields.push(h("label", { className: "f" }, h("span", { textContent: "해상도" }), select));
    }
    const turned = [0, 90, 180, 270].map((angle) => {
      const sign = h("i");
      sign.style.rotate = `${angle}deg`;
      return [angle, sign, angle ? `${angle}°` : "그대로"];
    });
    const scales = [...new Set([0.75, 1, 1.25, 1.5, 2, 3, screen.scale])].sort((a, b) => a - b);
    fields.push(
      choices("화면 돌림", turned, screen.rotation, (angle) => set("rotation", angle), "rot"),
      choices("확대", scales.map((scale) => [scale, `${Math.round(scale * 100)}%`]), screen.scale, (scale) => set("scale", scale)));
  }
  const loop = h("input", { type: "checkbox", role: "switch", checked: draft.loop, "data-key": "loop" });
  loop.onchange = () => {
    draft.loop = loop.checked;
    changed();
  };
  fields.push(h("label", { className: "f sw" }, h("span", { textContent: "무한 스와이프" }, hint("마지막 페이지에서 더 밀면 첫 페이지로 이어집니다")), loop));
  const calibration = touchField();
  return calibration ? [...fields, calibration] : fields;
}

function renderScreen() {
  renderNight();
  $("screen-fields").replaceChildren(...screenFields());
  const count = draft.pages.length;
  const turn = (by, label, key) => button([icon(key)], () => {
    selected = (selected + by + count) % count;
    part = 0;
    updatePreview();
  }, { className: "b sq", "aria-label": label, disabled: count < 2, "data-key": `look ${key}` });
  $("look-turn").replaceChildren(turn(-1, "이전 페이지", "left"), turn(1, "다음 페이지", "right"));
}

const DAY = 1440;
const knobs = [...document.querySelectorAll(".knob")];

function renderNight() {
  const { enabled, start, end } = draft.night;
  const [from, to] = [minutesOf(start), minutesOf(end)];
  const length = (to - from + DAY) % DAY;
  const words = [Math.floor(length / 60) && `${Math.floor(length / 60)}시간`, length % 60 && `${length % 60}분`].filter(Boolean).join(" ");
  $("night-enabled").checked = enabled;
  $("night-text").textContent = !enabled ? "하루 종일 켜져 있습니다"
    : length ? `${start}부터 ${end}까지 ${words} 동안 꺼집니다` : "끄는 시간과 켜는 시간이 같아서 꺼지지 않습니다";
  $("night").classList.toggle("idle", !enabled);

  const spans = from <= to ? [[from, to], [0, 0]] : [[from, DAY], [0, to]];
  const share = (minutes) => `${(minutes / DAY) * 100}%`;
  [...$("night").querySelectorAll(".bar i")].forEach((el, i) => {
    const [a, b] = spans[i];
    const [left, right] = [a ? "0" : "8px", b < DAY ? "0" : "8px"];
    Object.assign(el.style, { left: share(a), width: share(b - a), borderRadius: `${left} ${right} ${right} ${left}` });
  });
  for (const knob of knobs) {
    const time = draft.night[knob.dataset.night];
    knob.style.left = share(minutesOf(time));
    knob.disabled = !enabled;
    knob.firstElementChild.textContent = time;
    knob.setAttribute("aria-valuenow", minutesOf(time));
    knob.setAttribute("aria-valuetext", time);
  }
  spreadHours();
}

/** Keeps the two times apart and inside the box, however close the ends of the night are. */
function spreadHours() {
  const width = knobs[0].parentElement.clientWidth;
  if (!width) return;
  const room = parseFloat(getComputedStyle($("night")).paddingLeft);
  const [a, b] = knobs.map((knob) => ({ label: knob.firstElementChild, x: (minutesOf(draft.night[knob.dataset.night]) / DAY) * width, half: knob.firstElementChild.offsetWidth / 2 }))
    .sort((one, other) => one.x - other.x);
  const apart = a.half + b.half + 10;
  let [left, right] = [a.x, b.x];
  const lack = apart - (right - left);
  if (lack > 0) [left, right] = [left - lack / 2, right + lack / 2];
  const low = a.half - room - left;
  if (low > 0) [left, right] = [left + low, Math.max(right, left + low + apart)];
  const high = right + b.half - width - room;
  if (high > 0) [left, right] = [Math.min(left, right - high - apart), right - high];
  a.label.style.translate = `calc(-50% + ${left - a.x}px) 0`;
  b.label.style.translate = `calc(-50% + ${right - b.x}px) 0`;
}
document.fonts.ready.then(() => state && route.view === "screen" && spreadHours());

const SHORTEST = 60; // Closer ends would read as the same time.

/** Sets one end of the night. Too close to the other end, it lands beside it: on the side of `dir`, or else the nearer one. */
function setNight(key, minutes, dir = 0) {
  const other = minutesOf(draft.night[key === "start" ? "end" : "start"]);
  const away = ((minutes - other + DAY * 1.5) % DAY) - DAY / 2;
  const next = Math.abs(away) < SHORTEST ? other + (dir || (away < 0 ? -1 : 1)) * SHORTEST : minutes;
  draft.night[key] = timeOf((next + DAY) % DAY);
  renderNight();
  changed();
}

for (const hit of knobs) {
  hit.onpointerdown = (event) => {
    if (hit.disabled || event.button !== 0) return;
    event.preventDefault();
    const box = hit.parentElement.getBoundingClientRect();
    const minutes = (x) => ((x - box.left) / box.width) * DAY;
    // Where the two overlap, the nearer one is meant.
    const far = (knob) => Math.abs(minutes(event.clientX) - minutesOf(draft.night[knob.dataset.night]));
    const knob = [...knobs].sort((a, b) => far(a) - far(b))[0];
    const key = knob.dataset.night;
    knob.focus();
    hit.setPointerCapture(event.pointerId);
    hit.onpointermove = (next) => {
      const raw = minutes(next.clientX);
      const other = minutesOf(draft.night[key === "start" ? "end" : "start"]);
      const rounded = Math.min(DAY - 30, Math.max(0, Math.round(raw / 30) * 30));
      setNight(key, rounded, rounded === other ? (raw < other ? -1 : 1) : 0);
    };
    hit.onpointerup = hit.onpointercancel = () => (hit.onpointermove = null);
  };
  hit.onkeydown = (event) => {
    const step = { ArrowLeft: -5, ArrowDown: -5, ArrowRight: 5, ArrowUp: 5, PageDown: -60, PageUp: 60 }[event.key];
    if (!step) return;
    event.preventDefault();
    const key = hit.dataset.night;
    setNight(key, (minutesOf(draft.night[key]) + step + DAY) % DAY, Math.sign(step));
  };
}
$("night-enabled").onchange = () => {
  draft.night.enabled = $("night-enabled").checked;
  renderNight();
  changed();
};

const TARGETS = [[12, 15], [88, 15], [88, 85], [12, 85], [50, 50]]; // As in calibration.py, in percent.

/** Reads the state of the calibration, or changes it. The dialog follows what happens on the LCD. */
async function calibrate(action) {
  clearTimeout(touchTimer);
  const id = ++touchRequest;
  const path = "/api/admin/calibration";
  const info = await (action ? api("POST", `${path}/${action}`) : api("GET", path));
  if (id !== touchRequest) return;
  const before = touch;
  touch = info;
  if (info.running || info.ready) {
    if (!touchOpen) {
      openJob({
        stop: () => {
          touchOpen = false;
          guarded(() => calibrate("cancel"))();
        },
      });
    }
    if (!touchOpen || before?.step !== info.step || before?.ready !== info.ready) drawTouch(info);
    touchOpen = true;
    if (info.running) touchTimer = setTimeout(guarded(() => calibrate()), 650);
  } else {
    if ((action || touchOpen) && info.message) toast(info.message);
    if (touchOpen) {
      touchOpen = false;
      job.stop = null; // It is over already.
      closeJob();
    }
  }
  if (route.view === "screen") keepFocus(renderScreen);
}

function drawTouch({ step, ready }) {
  const dots = TARGETS.map(([x, y], i) => {
    const dot = h("i", { className: ready || i < step ? "hit" : i === step ? "due" : "" });
    Object.assign(dot.style, { left: `${x}%`, top: `${y}%` });
    return dot;
  });
  const cancel = button("취소", closeJob);
  drawJob("터치 보정", [
    h("div", { className: "lcd", "aria-hidden": true }, dots),
    h("p", { role: "status" }, h("strong", { textContent: ready ? "다섯 점을 확인했습니다" : `LCD에서 ${Math.min(step + 1, 5)}번째 점을 누르세요` })),
    h("p", { className: "calm", textContent: ready ? "적용한 뒤 Pi 화면에서 터치를 확인하세요"
      : "이 그림이 아니라 Pi 화면에 나타난 점을 누릅니다. 2분이 지나면 자동으로 취소됩니다" }),
  ], ready ? [cancel, button("보정 적용", guarded(() => calibrate("apply")), { className: "b go" })] : [cancel]);
}

// --- Installed plugins ---------------------------------------------------

const BACKEND_INTERVAL = 3000;
let backendTimer;
let backendRun = 0;

/** What a plugin is doing, and whether that needs someone. */
function backendText(plugin) {
  const { status = "stopped", error } = state.backends[plugin.id] ?? {};
  const used = draft.pages.flat().filter((item) => item.plugin === plugin.id).length;
  const missing = missingSecrets(plugin);
  if (missing.length) return [`설정이 필요합니다: ${missing.join(", ")}`, true];
  if (draft.disabled.includes(plugin.id)) return ["꺼짐", false];
  if (status === "setup") return [`설정이 필요합니다${error ? `: ${error}` : ""}`, true];
  if (status === "error") return [`오류: ${error ?? "알 수 없음"}`, true];
  if (!used) return ["화면에 없음", false];
  return [`${{ starting: "시작하는 중, ", running: "실행 중, " }[status] ?? ""}위젯 ${used}개`, false];
}

function showBackendStatus() {
  for (const line of document.querySelectorAll("[data-backend]")) {
    const plugin = pluginById(line.dataset.backend);
    if (!plugin) continue;
    const [text, bad] = backendText(plugin);
    line.textContent = text;
    line.classList.toggle("need", bad);
    if (line.dataset.only) line.hidden = !bad;
  }
}

/** Only the status lines change, so that edits on the page are kept. */
async function watchBackends() {
  clearTimeout(backendTimer);
  const run = ++backendRun;
  if (!state || document.hidden || $("admin").hidden || !["plugins", "plugin"].includes(route.view)) return;
  try {
    const next = await api("GET", "/api/admin/backends");
    if (run !== backendRun) return;
    state.backends = next;
    showBackendStatus();
  } catch (error) {
    if (run !== backendRun) return;
    if (error.status === 401) return showPairing();
  }
  backendTimer = setTimeout(watchBackends, BACKEND_INTERVAL);
}

document.addEventListener("visibilitychange", watchBackends);

const powerSwitch = (plugin) => {
  const input = h("input", { type: "checkbox", role: "switch", checked: !draft.disabled.includes(plugin.id), "aria-label": `${plugin.name} 켜기`, "data-key": `power ${plugin.id}` });
  input.onchange = () => switchPlugin(plugin.id, input.checked);
  return input;
};

/** Removing works at once, without the save button, so it says what goes along. */
function removeButton(id, name) {
  return button([icon("trash"), "삭제"], guarded(async () => {
    requireSaved();
    const hit = pagesWith(id);
    const gone = hit.filter((page) => page.every((item) => item.plugin === id));
    const less = hit.filter((page) => !gone.includes(page));
    const show = (text, pages) => (pages.length ? [`${text} ${pages.length}개`, h("div", { className: "lose" }, pages.map(pageBoard))] : []);
    const yes = await ask({
      title: `${name} 플러그인을 삭제할까요?`, action: "삭제", danger: true,
      body: ["파일과 설정, 저장한 비밀값이 지워집니다. 되돌릴 수 없습니다.", ...show("함께 없어지는 페이지", gone), ...show("위젯이 빠지는 페이지", less)],
    });
    if (!yes) return;
    accept(await api("DELETE", `/api/admin/plugins/${encodeURIComponent(id)}`));
    if (route.view === "plugin") go("plugins");
    toast(`${name} 플러그인을 삭제했습니다`);
  }), { className: "b del", "aria-label": `${name} 삭제`, "data-key": `remove ${id}` });
}

function backButton(id, name) {
  const version = state.previous[id];
  return version && button(`${ro(version)} 되돌리기`, guarded(async () => {
    requireSaved();
    const body = ["바로 전에 쓰던 버전으로 바꿉니다. 설정은 그대로 둡니다."];
    if (!(await ask({ title: `${name} 플러그인을 ${version} 버전으로 되돌릴까요?`, body, action: "되돌리기" }))) return;
    accept(await api("POST", `/api/admin/plugins/${encodeURIComponent(id)}/back`));
    batch.delete(id);
    render();
    toast(`${name} 플러그인을 ${version} 버전으로 되돌렸습니다`);
  }), { "aria-label": `${name} ${ro(version)} 되돌리기`, "data-key": `back ${id}` });
}

const isInstalled = (id) => state.installed.includes(id);

function pluginCard(plugin) {
  const status = h("small", { "data-backend": plugin.id });
  return h("li", { className: `plug${draft.disabled.includes(plugin.id) ? " off" : ""}` }, cover(plugin),
    h("div", { className: "title" }, h("strong", { textContent: plugin.name }), powerSwitch(plugin)),
    h("p", { textContent: plugin.description }), status,
    h("div", { className: "acts" },
      h("a", { className: "b", href: `#plugin/${plugin.id}`, textContent: "설정", "aria-label": `${plugin.name} 설정` }),
      isInstalled(plugin.id) && removeButton(plugin.id, plugin.name)));
}

function brokenCard([id, error]) {
  return h("li", { className: "plug broken" }, board("읽을 수 없음", null), h("div", { className: "title" }, h("strong", { textContent: id })),
    h("p", { textContent: "파일에 문제가 있어 쓸 수 없습니다" }), h("small", { className: "need", textContent: error }),
    h("div", { className: "acts" }, backButton(id, id), isInstalled(id) && removeButton(id, id)));
}

function renderPlugins() {
  const cards = [...Object.entries(state.plugin_errors).map(brokenCard), ...state.plugins.map(pluginCard)];
  $("plugin-list").replaceChildren(...(cards.length ? cards
    : [h("li", { className: "none", textContent: "설치된 플러그인이 없습니다. 스토어에서 첫 플러그인을 추가하세요" })]));
  showBackendStatus();
}

/** What a plugin may do outside the browser. */
function permissionText({ permissions: { network, system } }) {
  if (network) return system ? "인터넷과 내부망에 연결하고, Pi의 상태 정보를 읽습니다" : "인터넷과 내부망에 연결합니다";
  return system ? "Pi의 상태 정보를 읽습니다" : "네트워크를 쓰지 않습니다";
}

function renderPlugin() {
  const plugin = pluginById(route.id);
  if (!plugin) return go("plugins");
  const on = !draft.disabled.includes(plugin.id);
  $("plugin-head").replaceChildren(
    h("a", { className: "back", href: "#plugins" }, icon("left"), "플러그인"),
    h("div", { className: "ctitle" }, h("h2", { textContent: plugin.name }),
      h("label", { className: "sw" }, h("span", { textContent: on ? "켜짐" : "꺼짐" }), powerSwitch(plugin)),
      isInstalled(plugin.id) && removeButton(plugin.id, plugin.name)),
    h("p", { "data-backend": plugin.id, "data-only": "problems", hidden: true }));
  showBackendStatus();

  $("plugin-form").replaceChildren(h("h3", { textContent: "공통 설정" }), ...(hasShared(plugin)
    ? [h("p", { className: "calm", textContent: "이 플러그인의 모든 위젯이 함께 씁니다" }), ...sharedFields(plugin)]
    : [h("p", { className: "calm", textContent: "이 플러그인에는 공통 설정이 없습니다. 테마와 글꼴, 표시 내용은 페이지마다 정합니다" })]));

  const uses = pagesWith(plugin.id);
  const edit = (page) => {
    selected = draft.pages.indexOf(page);
    part = page.findIndex((item) => item.plugin === plugin.id);
    go("pages");
  };
  const add = () => placeWidget(plugin, plugin.widgets[0], plugin.store.theme);
  $("plugin-uses").replaceChildren(h("h3", { textContent: "쓰는 페이지" }),
    h("p", { className: "calm", textContent: uses.length ? "누르면 그 페이지의 테마와 표시 내용을 고칩니다" : "아직 이 플러그인을 쓰는 페이지가 없습니다" }),
    h("div", { className: "uses" },
      uses.map((page) => h("button", { type: "button", onclick: () => edit(page) }, pageBoard(page),
        h("span", { textContent: `${draft.pages.indexOf(page) + 1}번째, ${pageName(page)}` }))),
      h("button", { type: "button", onclick: add, "data-key": "use" }, h("span", { className: "board page empty" }, icon("plus")),
        h("span", { textContent: "새 페이지에 추가" }))));

  const offer = newerInStore(plugin.id);
  const row = (term, text, ...more) => h("div", {}, h("dt", { textContent: term }), h("dd", { textContent: text }), ...more);
  $("plugin-about").replaceChildren(h("dl", {},
    row("버전", plugin.version, offer?.blocked && h("span", { className: "need", textContent: `${offer.version}: ${offer.blocked}` }),
      offer && !offer.blocked && updateButton(offer, `${ro(offer.version)} 업데이트`), backButton(plugin.id, plugin.name)),
    row("권한", permissionText(plugin)),
    ...(plugin.store.credit ? [row("출처", plugin.store.credit)] : []),
    ...(isInstalled(plugin.id) ? [] : [row("위치", "개발 폴더")])));
}

function placeWidget(plugin, widget, theme) {
  addPage({ plugin: plugin.id, widget: widget.id, settings: withTheme(widget, theme) });
  toast(`${draft.pages.length}번째 페이지로 추가했습니다. 저장하면 Pi 화면에 나타납니다`);
}

// --- Store ---------------------------------------------------------------

// In the order of the list. One without plugins is not shown, and an unknown one counts as "other".
const CATEGORIES = [
  ["time", "시간과 날짜"], ["weather", "날씨"], ["transit", "교통"], ["home", "스마트홈"], ["system", "기기 상태"],
  ["news", "소식"], ["life", "생활"], ["media", "미디어"], ["other", "기타"],
];
const categoryOf = ({ category }) => (CATEGORIES.some(([id]) => id === category) ? category : "other");
const shop = { id: "", widget: 0, theme: "plain", category: "", busy: "" };

/** The newer version of an installed plugin, if there is one. It may need a newer core. */
const newerInStore = (id) => state.updates.plugins.find((plugin) => plugin.id === id);

function updateFor(id) {
  const offered = newerInStore(id);
  return offered?.blocked ? null : offered;
}

async function loadStore(refresh = false) {
  storeStatus = "불러오는 중";
  render();
  try {
    store = await api("GET", `/api/admin/store${refresh ? "?refresh=true" : ""}`);
    storeStatus = "";
    state.updates = await api("GET", "/api/admin/updates");
  } catch (error) {
    if (error.status === 401) return showPairing();
    storeStatus = error.message;
  }
  render();
}

function foundInStore() {
  const query = searchable($("store-search").value);
  const words = (plugin) => [plugin.id, plugin.name, plugin.description, plugin.store?.headline ?? "",
    CATEGORIES.find(([id]) => id === categoryOf(plugin))[1], ...(plugin.widgets ?? []).map((widget) => widget.name)];
  return (store ?? []).filter((plugin) => !($("store-fresh").checked && pluginById(plugin.id)) && searchable(words(plugin).join(" ")).includes(query));
}

function storeRow(plugin) {
  const state = updateFor(plugin.id) ? "업데이트 있음" : pluginById(plugin.id) ? "설치됨" : plugin.blocked ? "코어 업데이트 필요" : "";
  return h("li", {}, h("a", {
    href: `#store/${plugin.id}`, "aria-current": plugin.id === shop.id ? "true" : undefined, "data-key": `store ${plugin.id}`,
    onclick: (event) => {
      // Beside the list, choosing is no step in the history. On a phone it opens the plugin, and going back returns to the list.
      if (small.matches || event.metaKey || event.ctrlKey || event.shiftKey) return;
      event.preventDefault();
      history.replaceState(null, "", `#store/${plugin.id}`);
      showView();
    },
  }, cover(plugin), h("span", { className: "says" }, h("strong", { textContent: plugin.name }), h("span", { textContent: plugin.description })),
  h("span", { className: `state${updateFor(plugin.id) ? " new" : ""}`, textContent: state })));
}

function renderStoreList() {
  const found = foundInStore();
  const inCategory = (id) => found.filter((plugin) => categoryOf(plugin) === id);
  const chip = (id, name, count) => h("button", {
    type: "button", "aria-pressed": shop.category === id, "data-key": `category ${id}`,
    onclick: () => {
      shop.category = id;
      keepFocus(renderStoreList);
    },
  }, name, h("span", { textContent: count }));
  const filled = CATEGORIES.filter(([id]) => (store ?? []).some((plugin) => categoryOf(plugin) === id));
  $("store-categories").replaceChildren(...(store ? [chip("", "전체", found.length), ...filled.map(([id, name]) => chip(id, name, inCategory(id).length))] : []));
  $("store-count").textContent = store ? `${store.length}개 중 ${store.filter((plugin) => pluginById(plugin.id)).length}개를 설치했습니다` : "";

  const sections = CATEGORIES.filter(([id]) => (!shop.category || shop.category === id) && inCategory(id).length);
  $("store-list").replaceChildren(...sections.map(([id, name]) => h("section", {}, h("h3", { textContent: name }), h("ul", {}, inCategory(id).map(storeRow)))));

  const query = $("store-search").value.trim();
  const nothing = !store || sections.length ? "" : query ? `‘${query}’에 맞는 플러그인이 없습니다`
    : store.length ? "여기 있는 플러그인은 모두 설치했습니다" : "아직 올라온 플러그인이 없습니다";
  const failed = storeStatus && storeStatus !== "불러오는 중";
  $("store-status").replaceChildren(...(failed
    ? [h("strong", { textContent: "스토어를 불러오지 못했습니다" }), h("p", { textContent: storeStatus }), button("다시 시도", guarded(() => loadStore(true)))]
    : [storeStatus || nothing].filter(Boolean)));
}

/** Black or white, whichever is easier to read on a color. */
function needsLight(color) {
  const [r, g, b] = [1, 3, 5].map((at) => parseInt(color.slice(at, at + 2), 16) / 255).map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
  const light = 0.2126 * r + 0.7152 * g + 0.0722 * b;
  return 1.05 / (light + 0.05) > (light + 0.05) / 0.059; // Against white, and against #16181b.
}

function storeActions(plugin) {
  const current = pluginById(plugin.id);
  const update = updateFor(plugin.id);
  if (shop.busy === plugin.id) return [h("button", { type: "button", className: "buy", disabled: true, textContent: "설치하는 중" })];
  if (!current) {
    return plugin.blocked ? [] : [button(isInstalled(plugin.id) ? "다시 설치" : "설치", guarded(() => installFromStore(plugin)), { className: "buy", "data-key": "buy" })];
  }
  return [
    button("페이지에 추가", () => placeWidget(current, current.widgets[shop.widget] ?? current.widgets[0], shop.theme), { className: "buy", "data-key": "buy" }),
    missingSecrets(current).length > 0 && h("a", { className: "alt", href: `#plugin/${plugin.id}`, textContent: `${missingSecrets(current)[0]} 넣기` }),
    update && updateButton(update, `${ro(update.version)} 업데이트`, "alt"),
  ];
}

function renderShop() {
  const plugin = store?.find((one) => one.id === shop.id);
  $("market").classList.toggle("opened", Boolean(plugin && route.id));
  $("shop").hidden = !plugin;
  if (!plugin) return;
  const color = plugin.store?.color ?? "#3f6f73";
  $("shop").style.setProperty("--tone", color);
  $("shop").classList.toggle("dark", needsLight(color));

  const widgets = plugin.widgets ?? [];
  const widget = widgets[shop.widget];
  const themes = themesOf(widget);
  const current = pluginById(plugin.id);
  const secrets = Object.values(plugin.secrets ?? {}).filter((spec) => spec.required).map((spec) => spec.title);
  const wear = (change) => () => {
    Object.assign(shop, change);
    keepFocus(renderShop);
  };
  $("shop").replaceChildren(h("div", { className: "booth" },
    h("a", { className: "tolist", href: "#store" }, icon("left"), "스토어"),
    h("div", {}, h("div", { className: "frame" }, board(plugin.name, widget && sample(plugin, widget, shop.theme))),
      themes.length > 1 && h("div", { className: "under" },
        h("div", { className: "coats", role: "group", "aria-label": "테마" }, themes.map(({ const: id, title }) => h("button", {
          type: "button", "aria-pressed": id === shop.theme, "aria-label": `${title ?? id} 테마`, title: title ?? id, "data-key": `coat ${id}`, onclick: wear({ theme: id }),
        }, board("", sample(plugin, widget, id))))),
        h("span", { textContent: `${themes.find((one) => one.const === shop.theme)?.title ?? shop.theme} 테마` }))),
    h("h2", { textContent: plugin.name }),
    plugin.store?.headline && h("p", { className: "headline", textContent: plugin.store.headline }),
    h("p", { className: "text", textContent: plugin.description }),
    widgets.length > 1 && h("div", { className: "wtabs", role: "group", "aria-label": "위젯" }, widgets.map((one, i) => h("button", {
      type: "button", textContent: one.name, "aria-pressed": i === shop.widget, "data-key": `wear ${i}`, onclick: wear({ widget: i }),
    }))),
    plugin.blocked && h("p", { className: "stop", textContent: plugin.blocked }),
    h("div", { className: "buys" }, storeActions(plugin)),
    plugin.permissions && h("p", { className: "fine" },
      `버전 ${plugin.version}. Pi에서 프로그램으로 실행되고, ${permissionText(plugin)}.`,
      !current && secrets.length > 0 && ` 설치한 뒤 ${eul(secrets.join(", "))} 넣어야 합니다.`,
      plugin.store.credit && h("br"), plugin.store.credit)));
}

/** Without a chosen plugin, the stage shows the first one that is not installed yet. */
function renderStore() {
  const known = store?.some((plugin) => plugin.id === route.id);
  const next = known ? route.id : store?.some((plugin) => plugin.id === shop.id) ? shop.id
    : (store?.find((plugin) => !pluginById(plugin.id) && !plugin.blocked) ?? store?.[0])?.id ?? "";
  if (next !== shop.id) Object.assign(shop, { id: next, widget: 0, theme: store.find((plugin) => plugin.id === next).store?.theme ?? "plain" });
  renderStoreList();
  renderShop();
}

async function installFromStore(plugin) {
  requireSaved();
  shop.busy = plugin.id;
  render();
  try {
    acceptPlugins(await api("POST", `/api/admin/store/${encodeURIComponent(plugin.id)}`));
    toast(`${plugin.name} 플러그인을 설치했습니다`);
  } finally {
    shop.busy = "";
    render();
  }
}

$("store-search").oninput = () => {
  shop.category = "";
  renderStoreList();
};
$("store-fresh").onchange = renderStoreList;
$("store-refresh").onclick = guarded(async () => {
  await loadStore(true);
  if (!storeStatus) toast("스토어를 새로 불러왔습니다");
});

// --- Updates -------------------------------------------------------------

const PERMISSIONS = { network: "인터넷과 내부망에 연결", system: "Pi의 상태 정보(/sys) 읽기" };
const CORE_NOTE = "몇 분 걸리고, 그동안 Pi 화면이 잠시 꺼집니다";
const UPDATE_INTERVAL = 2000;
const batch = new Map(); // What happened to each plugin that was updated from this page: { name, from, to, step, error }.
let watching = false;
let checking = false;
let notesOpen = false;

const updating = () => state.updates.core.progress?.state === "running";
const inBatch = () => [...batch.values()].some(({ step }) => step === "wait" || step === "run");
const permissionNames = (added) => added.map((name) => PERMISSIONS[name] ?? name).join(", ");
const coreReady = () => state.updates.core.managed && state.updates.core.version && !state.updates.core.returned;
const openUpdates = () => state.updates.plugins.filter((plugin) => !plugin.blocked && !plugin.returned);
const updateCount = () => openUpdates().length + (coreReady() ? 1 : 0);
/** What can be updated without a decision, which new permissions ask for. */
const together = () => openUpdates().filter((plugin) => !plugin.new_permissions.length);

function renderBadge() {
  const count = updateCount();
  $("update-count").textContent = count;
  $("update-count").setAttribute("aria-label", `업데이트 ${count}개`);
  $("update-count").hidden = !count;
}

/** Installs one after another, so that every row can tell how far it is. The core goes last, as it restarts the server. */
async function runUpdates(plugins, core = false) {
  for (const { id, name, current, version } of plugins) batch.set(id, { name, from: current, to: version, step: "wait" });
  render();
  const failed = [];
  for (const { id, name } of plugins) {
    const entry = batch.get(id);
    entry.step = "run";
    render();
    try {
      acceptPlugins(await api("POST", `/api/admin/store/${encodeURIComponent(id)}`));
      entry.step = "done";
    } catch (error) {
      if (error.status === 401) {
        batch.clear();
        throw error;
      }
      Object.assign(entry, { step: "failed", error: error.message });
      failed.push(name);
    }
    render();
  }
  if (failed.length) throw new Error(`업데이트하지 못했습니다: ${failed.join(", ")}`);
  if (core) return startCore("update");
  toast(plugins.length > 1 ? `${plugins.length}개를 업데이트했습니다` : `${plugins[0].name} 업데이트를 마쳤습니다`);
}

function updateButton(plugin, text, className = "b") {
  const added = plugin.new_permissions;
  return button(text, guarded(async () => {
    requireSaved();
    const body = [`새 권한이 추가됩니다: ${permissionNames(added)}`];
    if (added.length && !(await ask({ title: `${eul(plugin.name)} ${plugin.version} 버전으로 업데이트할까요?`, body, action: "업데이트" }))) return;
    await runUpdates([plugin]);
  }), { className, disabled: inBatch() || updating(), "aria-label": `${plugin.name} ${text}`, "data-key": `update ${plugin.id}` });
}

async function startCore(path) {
  await api("POST", `/api/admin/core/${path}`);
  state.updates = await api("GET", "/api/admin/updates");
  render();
}

function coreButton(path, version) {
  const back = path === "back";
  return button(back ? `${ro(version)} 되돌리기` : "업데이트", guarded(async () => {
    requireSaved();
    const body = [`${CORE_NOTE}.${back ? " 그 버전이 지금 설정을 읽지 못하면 업데이트하기 전의 설정을 씁니다." : ""}`];
    if (await ask({ title: `Nookboard를 ${version} 버전으로 ${back ? "되돌릴까요" : "업데이트할까요"}?`, body, action: back ? "되돌리기" : "업데이트" })) await startCore(path);
  }), { disabled: inBatch() || updating(), "aria-label": `Nookboard ${back ? `${ro(version)} 되돌리기` : "업데이트"}`, "data-key": `core ${path}` });
}

function updateRow({ name, from, to, text, bad, extra = [], action }) {
  return h("li", {}, h("span", { className: "who" }, h("strong", { textContent: name }), text && h("small", { className: bad ? "note" : "", textContent: text }), extra),
    h("span", { className: "vers" }, to && to !== from ? [from, h("i", { "aria-label": "에서", textContent: "→" }), h("b", { textContent: to })] : from),
    h("span", { className: "do" }, action));
}

const RETURNED = "이 버전에서 되돌렸습니다. 다시 설치하려면 업데이트를 누르세요";

function coreRow({ current, managed, version, notes, previous, returned, progress }) {
  const failed = progress?.state === "failed";
  const text = progress && progress.state !== "done" ? progress.message
    : !managed ? "개발 폴더에서 실행 중이라 여기서 업데이트할 수 없습니다" : returned ? RETURNED : version ? CORE_NOTE : "최신 버전입니다";
  const extra = [];
  if (version && notes) {
    extra.push(h("button", {
      type: "button", className: "more2", "aria-expanded": notesOpen, "data-key": "notes",
      onclick: () => {
        notesOpen = !notesOpen;
        render();
      },
    }, `${version}에서 바뀐 점`, icon("down")));
    const lines = notes.split("\n").map((line) => line.replace(/^\s*[-*]\s+/, "").trim()).filter(Boolean);
    if (notesOpen) extra.push(h("div", { className: "notes" }, h("ul", {}, lines.map((line) => h("li", { textContent: line })))));
  }
  const action = !managed || updating() ? null : version ? coreButton("update", version) : previous && previous !== version ? coreButton("back", previous) : null;
  return updateRow({ name: "Nookboard 코어", from: current, to: version, text, bad: failed, extra, action });
}

function pluginRow(plugin) {
  const added = permissionNames(plugin.new_permissions);
  const text = plugin.blocked || (plugin.returned ? RETURNED : added && `새 권한이 필요해 따로 확인합니다: ${added}`);
  return updateRow({ name: plugin.name, from: plugin.current, to: plugin.version, text, bad: plugin.blocked || (added && !plugin.returned),
    action: !plugin.blocked && updateButton(plugin, added ? "확인 후 업데이트" : "업데이트") });
}

function batchRow([id, { name, from, to, step, error }]) {
  const text = { wait: "차례를 기다리는 중", run: "설치하는 중", done: "최신 버전입니다", failed: error }[step];
  const offer = step === "failed" && updateFor(id);
  return updateRow({ name, from: step === "done" ? to : from, to, text, bad: step === "failed",
    action: step === "done" ? !inBatch() && pluginById(id) && backButton(id, name) : offer && updateButton(offer, "다시 시도") });
}

function renderSystem() {
  const { core, plugins, checked, error } = state.updates;
  const ready = together();
  const count = ready.length + (coreReady() ? 1 : 0);
  const busy = inBatch() || updating();
  const when = checked ? `${new Date(checked * 1000).toLocaleString("ko-KR", { dateStyle: "medium", timeStyle: "short" })}에 확인` : "아직 확인하지 않았습니다";
  $("update-status").textContent = checking ? "확인하는 중" : error ?? (checked && !core.version && !plugins.length ? `모두 최신 버전입니다. ${when}` : when);
  $("update-status").classList.toggle("need", Boolean(error) && !checking);
  $("update-check").disabled = busy || checking;
  $("update-all").hidden = !count && !busy;
  $("update-all").disabled = busy || checking;
  $("update-all").textContent = busy ? "업데이트하는 중" : `모두 업데이트 (${count})`;
  $("update-list").replaceChildren(coreRow(core), ...[...batch].map(batchRow), ...plugins.filter((plugin) => !batch.has(plugin.id)).map(pluginRow));

  $("device-list").replaceChildren(...state.devices.map(deviceRow));
  $("undo").disabled = !state.can_undo;
  $("undo-text").textContent = state.can_undo ? "마지막으로 저장하기 전으로 돌아갑니다" : "아직 되돌릴 설정이 없습니다";
}

/** The server stops for a moment in the middle of an update, so failed requests mean nothing. */
async function watchUpdate() {
  if (watching) return;
  watching = true;
  const before = state.updates.core.current;
  while (updating()) {
    await wait(UPDATE_INTERVAL);
    const next = await api("GET", "/api/admin/updates").catch(() => null);
    if (!next) continue;
    state.updates = next;
    if (!updating() && next.core.current !== before) return location.reload();
    if (route.view === "system") keepFocus(renderSystem);
  }
  watching = false;
  render();
  toast(state.updates.core.progress?.message ?? "업데이트가 끝났습니다");
}

$("update-check").onclick = guarded(async () => {
  checking = true;
  render();
  try {
    state.updates = await api("GET", "/api/admin/updates?refresh=true");
    store = null; // Older than what was just found.
    batch.clear();
    if (!state.updates.error) toast(updateCount() ? `새 버전 ${updateCount()}개가 있습니다` : "새로 나온 버전이 없습니다");
  } finally {
    checking = false;
    render();
  }
});

$("update-all").onclick = guarded(async () => {
  requireSaved();
  const plugins = together();
  const core = coreReady();
  const left = openUpdates().filter((plugin) => !plugins.includes(plugin));
  const rows = [...plugins.map((plugin) => [plugin.name, `${plugin.current} → ${plugin.version}`]),
    ...(core ? [["Nookboard 코어", `${state.updates.core.current} → ${state.updates.core.version}`]] : [])];
  const yes = await ask({
    title: rows.length > 1 ? `${rows.length}개를 모두 업데이트할까요?` : `${eul(rows[0][0])} 업데이트할까요?`, action: "모두 업데이트",
    body: [pairs(rows), ...(core ? [`코어는 마지막에 설치합니다. ${CORE_NOTE}.`] : []),
      ...(left.length ? [`새 권한이 필요해 이번에 빠지는 것: ${left.map((plugin) => plugin.name).join(", ")}`] : [])],
  });
  if (!yes) return;
  await runUpdates(plugins, core);
  render();
});

// --- Devices -------------------------------------------------------------

function deviceRow(device) {
  const date = new Date(device.created * 1000).toLocaleDateString("ko-KR", { month: "long", day: "numeric" });
  const remove = button("해제", guarded(async () => {
    const yes = await ask({
      title: `${device.name}${device.current ? " (이 기기)" : ""} 등록을 해제할까요?`, action: "해제", danger: true,
      body: [device.current ? "이 브라우저에서 바로 나가집니다. 다시 들어오려면 Pi 화면에 나오는 코드가 필요합니다."
        : "그 기기에서는 더 이상 설정을 볼 수 없습니다. 언제든 다시 등록할 수 있습니다."],
    });
    if (!yes) return;
    await api("DELETE", `/api/admin/devices/${device.id}`);
    if (device.current) return showPairing();
    state.devices = state.devices.filter((other) => other.id !== device.id);
    render();
    toast(`${device.name} 등록을 해제했습니다`);
  }), { "aria-label": `${device.name} 등록 해제`, "data-key": `device ${device.id}` });
  return h("li", { className: "line" }, h("span", {}, h("strong", { textContent: device.name }), hint(`${device.current ? "이 기기, " : ""}${date} 등록`)), remove);
}

/** Shows a code and waits until a new device used it. Closing the dialog makes the code useless. */
async function openPairing() {
  const known = new Set(state.devices.map((device) => device.id));
  const info = await api("POST", "/api/display/pairing");
  const isOpen = openJob({ stop: () => api("DELETE", "/api/display/pairing").catch(() => {}) });
  const left = h("p", { className: "calm" });
  const join = h("div", { className: "join" }, h("img", { src: info.qr, alt: "기기 등록 QR 코드" }),
    h("div", {}, h("p", { textContent: "새 기기의 카메라로 찍거나, 아래 주소에서 코드를 입력하세요" }),
      h("p", { className: "address", textContent: info.url.replace(/^https?:\/\//, "") }),
      h("p", { className: "digits", textContent: `${info.code.slice(0, 3)} ${info.code.slice(3)}`, "aria-label": `코드 ${info.code}` }), left));
  drawJob("다른 기기 등록", [join], [button("닫기", closeJob)]);

  const end = Date.now() + info.expires_in * 1000;
  for (let ticks = 0; isOpen(); ticks++) {
    const seconds = Math.ceil((end - Date.now()) / 1000);
    if (seconds <= 0) {
      join.classList.add("gone");
      left.textContent = "코드가 만료되었습니다";
      $("job").querySelector("footer").append(button("새 코드 만들기", guarded(openPairing), { className: "b go" }));
      return;
    }
    left.textContent = `한 번만 쓸 수 있습니다. ${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")} 남음`;
    if (ticks % 2) {
      const devices = await api("GET", "/api/admin/devices").catch(() => null);
      const added = devices?.find((device) => !known.has(device.id));
      if (added && isOpen()) {
        job.stop = null; // The code was used up.
        closeJob();
        state.devices = devices;
        render();
        toast(`새 기기를 등록했습니다: ${added.name}`);
        return;
      }
    }
    await wait(1000);
  }
}
$("add-device").onclick = guarded(async () => {
  openPairing().catch((error) => (error.status === 401 ? showPairing() : toast(error.message)));
});

// --- A plugin from a file ------------------------------------------------

const MAX_ZIP = 5 * 2 ** 20;

function openZip(file = null, problem = "") {
  const title = "ZIP으로 플러그인 추가";
  if (file && !problem) {
    const size = file.size > 1e6 ? `${(file.size / 1e6).toFixed(1)}MB` : `${Math.max(1, Math.round(file.size / 1000))}KB`;
    const cancel = button("취소", closeJob);
    const add = button("추가", async () => {
      job.locked = cancel.disabled = add.disabled = true;
      add.textContent = "추가하는 중";
      try {
        await addZip(file);
      } catch (error) {
        job.locked = false;
        if (error.status === 401) return showPairing();
        openZip(file, error.message);
      }
    }, { className: "b go" });
    return drawJob(title, [
      h("div", { className: "file" }, h("strong", { textContent: file.name }), hint(size)),
      h("p", { textContent: "이 플러그인은 Pi에서 프로그램을 실행하고 네트워크에 연결할 수 있습니다. 믿을 수 있는 것만 추가하세요." }),
    ], [cancel, add]);
  }
  const input = h("input", { type: "file", accept: ".zip,application/zip" });
  input.onchange = () => input.files[0] && takeZip(input.files[0]);
  const drop = h("label", { className: "drop" }, input, h("strong", { textContent: "ZIP 파일 고르기" }), h("span", { textContent: "여기로 끌어다 놓아도 됩니다. 5MB까지" }));
  drop.ondragover = (event) => {
    event.preventDefault();
    drop.classList.add("over");
  };
  drop.ondragleave = () => drop.classList.remove("over");
  drop.ondrop = (event) => {
    event.preventDefault();
    drop.classList.remove("over");
    if (event.dataTransfer.files[0]) takeZip(event.dataTransfer.files[0]);
  };
  drawJob(title, [drop, ...(problem ? [h("p", { className: "wrong", role: "alert", textContent: problem })] : [])], [button("취소", closeJob)]);
}

function takeZip(file) {
  if (!/\.zip$/i.test(file.name)) return openZip(file, `${file.name}: ZIP 파일이 아닙니다`);
  openZip(file, file.size > MAX_ZIP ? "ZIP은 5MB까지 올릴 수 있습니다" : "");
}

async function addZip(file) {
  const before = new Set(state.plugins.map((plugin) => plugin.id));
  acceptPlugins(await api("POST", "/api/admin/plugins", file));
  job.locked = false;
  const added = state.plugins.find((plugin) => !before.has(plugin.id));
  if (!added) {
    closeJob();
    return toast("플러그인을 업데이트했습니다");
  }
  drawJob("플러그인을 추가했습니다", [h("div", { className: "done" }, cover(added), h("strong", { textContent: `${added.name} ${added.version}` }), h("p", { textContent: added.description }))], [
    button("닫기", closeJob),
    button("페이지에 추가", () => {
      closeJob();
      placeWidget(added, added.widgets[0], added.store.theme);
      go("pages");
    }, { className: "b go" }),
  ]);
}

$("install").onclick = guarded(async () => {
  requireSaved();
  openJob();
  openZip();
});

// --- Actions -------------------------------------------------------------

$("discard").onclick = () => accept(state);

/** Only one widget is in the document, so the fields of the others are built just to check them. */
function showInvalid() {
  const wrong = (fields) => h("div", {}, fields).querySelector(":invalid");
  for (const [index, page] of draft.pages.entries()) {
    const at = page.findIndex((item) => widgetOf(item) && wrong(widgetFields(item)));
    if (at < 0) continue;
    [selected, part] = [index, at];
    go("pages");
    $("fields").querySelector(":invalid").reportValidity();
    return true;
  }
  const plugin = state.plugins.find((one) => wrong(schemaFields(one.settings, draft.plugin_settings[one.id], one, "shared")));
  if (!plugin) return false;
  go(`plugin/${plugin.id}`); // The browser can only point at a visible field.
  $("plugin-form").querySelector(":invalid").reportValidity();
  return true;
}

$("save").onclick = guarded(async () => {
  if (showInvalid()) return;
  try {
    accept(await api("PUT", "/api/admin/config", { revision: state.revision, ...draft }));
    toast("저장했습니다");
  } catch (error) {
    if (error.status !== 409) throw error;
    const body = ["내 변경을 버리고 최신 설정을 불러올까요? 취소하면 지금 화면을 그대로 두고, 저장하지 않습니다."];
    if (!(await ask({ title: "다른 기기에서 설정을 먼저 바꿨습니다", body, action: "최신 설정 불러오기" }))) return;
    await load();
    toast("최신 설정을 불러왔습니다");
  }
});

/** What changes when the settings go from one version to another, in the words of this page. */
function differences(from, to) {
  const same = (key) => JSON.stringify(from[key]) === JSON.stringify(to[key]);
  const hours = ({ enabled, start, end }) => (enabled ? `${start}~${end}` : "끄지 않음");
  return [
    !same("pages") && ["페이지", from.pages.length === to.pages.length ? "내용이나 순서가 바뀝니다" : `${from.pages.length}개 → ${to.pages.length}개`],
    !same("night") && ["밤에 화면 끄기", `${hours(from.night)} → ${hours(to.night)}`],
    !(same("screen") && same("loop")) && ["화면 설정", "바뀝니다"],
    !same("disabled") && ["켜진 플러그인", "바뀝니다"],
    !same("plugin_settings") && ["공통 설정", "바뀝니다"],
  ].filter(Boolean);
}

async function undo() {
  requireSaved();
  const previous = await api("GET", "/api/admin/undo");
  // The page fills in empty settings, which are no difference.
  previous.plugin_settings = { ...Object.fromEntries(state.plugins.map((plugin) => [plugin.id, {}])), ...previous.plugin_settings };
  const order = (one) => ({ ...one, plugin_settings: Object.entries(one.plugin_settings).sort(([a], [b]) => a.localeCompare(b)) });
  const rows = differences(order(state), order(previous));
  const yes = await ask({
    title: "마지막으로 저장하기 전의 설정으로 되돌릴까요?", action: "되돌리기",
    body: [rows.length ? pairs(rows) : "지금 설정과 같습니다.",
      ...(previous.pages.length ? ["되돌린 뒤의 페이지", h("div", { className: "lose" }, previous.pages.map(pageBoard))] : [])],
  });
  if (!yes) return;
  accept(await api("POST", "/api/admin/undo"));
  toast("되돌렸습니다. 다시 누르면 방금 설정으로 돌아옵니다");
}
$("undo").onclick = guarded(async () => {
  await undo();
  $("undo").disabled = false;
});

$("restart").onclick = guarded(async () => {
  requireSaved();
  const body = ["Pi 화면이 잠시 꺼졌다가 다시 나옵니다. 설정은 그대로입니다."];
  if (!(await ask({ title: "Nookboard를 다시 시작할까요?", body, action: "다시 시작" }))) return;
  const before = state.boot;
  openJob({ locked: true });
  drawJob("다시 시작하는 중입니다", [h("div", { className: "load" }),
    h("p", { className: "calm", role: "status", textContent: "Pi 화면이 잠시 꺼집니다. 돌아오면 이 화면도 이어집니다" })]);
  try {
    await api("POST", "/api/admin/restart");
  } catch (error) {
    if (error.status) { // Without one, the server was gone before it could answer.
      closeJob();
      throw error;
    }
  }
  for (let tries = 0; tries < 20; tries++) {
    await wait(1000);
    const next = await api("GET", "/api/admin/state").catch(() => null);
    if (next && next.boot !== before) return location.reload();
  }
  closeJob();
  throw new Error("다시 시작되지 않았습니다. Pi를 확인하세요");
});

window.addEventListener("beforeunload", (event) => {
  if (state && isDirty()) event.preventDefault();
});

// --- Start ---------------------------------------------------------------

for (const id of ["picker-close", "sheet-close"]) {
  $(id).append(icon("close"));
  $(id).onclick = () => $(id.replace("-close", "")).close();
}

// A pairing link carries its code where the other links carry the view.
const isCode = () => /^#\d{6}$/.test(location.hash);

async function start() {
  const code = isCode() ? location.hash.slice(1) : null;
  if (code) history.replaceState(null, "", location.pathname); // Keep the code out of the history.
  try {
    await load();
  } catch (error) {
    if (error.status !== 401) return toast(error.message);
    showPairing();
    if (code) await guarded(() => pair(code))();
  }
}

window.addEventListener("hashchange", () => {
  if (isCode()) start();
  else if (!$("admin").hidden) showView();
});
start();
