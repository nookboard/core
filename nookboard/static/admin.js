const $ = (id) => document.getElementById(id);

let state; // Last state from the server.
let draft; // The parts of the state being edited; see draftOf.
let store = null; // Plugins in the store, once loaded.
let storeStatus = "";
let selected = 0; // The page being edited, as an index into draft.pages.

function h(tag, props = {}, ...children) {
  const el = Object.assign(document.createElement(tag), props);
  el.append(...children);
  return el;
}

function button(text, onclick, props = {}) {
  const el = h("button", { type: "button", textContent: text, onclick, ...props });
  if (props.title) el.setAttribute("aria-label", props.title);
  return el;
}

let toastTimer;
function toast(text) {
  $("toast").textContent = text;
  $("toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => ($("toast").hidden = true), 5000);
}

class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

async function api(method, path, body) {
  let response;
  try {
    response = await fetch(path, {
      method,
      headers: body && !(body instanceof Blob) ? { "Content-Type": "application/json" } : {},
      body: body instanceof Blob ? body : body && JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "Pi에 연결할 수 없습니다");
  }
  const data = response.status === 204 ? null : await response.json().catch(() => null);
  if (!response.ok) {
    const detail = typeof data?.detail === "string" ? data.detail : `요청 실패 (${response.status})`;
    throw new ApiError(response.status, detail);
  }
  return data;
}

// Runs an action from a click and reports any failure to the user.
const guarded = (action) => async (event) => {
  const el = event?.currentTarget;
  if (el instanceof HTMLButtonElement) el.disabled = true;
  try {
    await action();
  } catch (error) {
    if (error.status === 401) showPairing();
    toast(error.message);
  } finally {
    if (el instanceof HTMLButtonElement) el.disabled = false;
  }
};

// --- Pairing -------------------------------------------------------------

function deviceName() {
  const ua = navigator.userAgent;
  const names = ["iPhone", "iPad", "Android", "Windows", "Macintosh", "Linux"];
  const found = names.find((name) => ua.includes(name)) ?? "브라우저";
  return found === "Macintosh" ? "Mac" : found;
}

function showPairing() {
  toggleMenu(false);
  document.body.classList.remove("ready", "with-preview");
  $("menu").hidden = true;
  $("title").textContent = "Nookboard";
  $("admin").hidden = true;
  $("save-bar").hidden = true;
  $("pair").hidden = false;
}

async function pair(code) {
  await api("POST", "/api/pair", { code, name: deviceName() });
  await load();
  toast("이 기기를 등록했습니다");
}

$("pair-form").addEventListener("submit", (event) => {
  event.preventDefault();
  guarded(() => pair($("code").value))();
});

// --- Editing -------------------------------------------------------------

const pluginById = (id) => state.plugins.find((plugin) => plugin.id === id);
const widgetOf = (item) => pluginById(item.plugin)?.widgets.find((widget) => widget.id === item.widget);
const draftOf = ({ pages, loop, disabled, plugin_settings, screen, night }) =>
  structuredClone({ pages, loop, disabled, plugin_settings, screen, night });
const isDirty = () => JSON.stringify(draft) !== JSON.stringify(draftOf(state));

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
  selected = Math.min(selected, Math.max(0, draft.pages.length - 1));
  render();
}

async function load() {
  accept(await api("GET", "/api/admin/state"));
  $("pair").hidden = true;
  $("admin").hidden = false;
  $("menu").hidden = false;
  document.body.classList.add("ready");
  showView();
}

function changed() {
  $("save-bar").hidden = !isDirty();
  showDisplay();
  updatePreview();
}

// --- Sidebar -------------------------------------------------------------

const views = [...document.querySelectorAll("[data-view]")];
const links = [...document.querySelectorAll("#sidebar a")];

function toggleMenu(open) {
  document.body.classList.toggle("menu-open", open);
  $("backdrop").hidden = !open;
  $("menu").setAttribute("aria-expanded", open);
}

// The address holds the open view, so the back button and reloading work.
function showView() {
  const name = location.hash.slice(1);
  const view = views.find((other) => other.dataset.view === name) ?? views[0];
  const link = links.find((other) => other.hash === `#${view.dataset.view}`);
  for (const other of views) other.hidden = other !== view;
  for (const other of links) other.removeAttribute("aria-current");
  link.setAttribute("aria-current", "page");
  $("title").textContent = link.firstChild.textContent.trim();
  $("preview").hidden = !("preview" in view.dataset);
  document.body.classList.toggle("with-preview", !$("preview").hidden);
  toggleMenu(false);
  $("picker").close();
  scrollTo(0, 0);
  if (view.dataset.view !== "screen") {
    $("preview-size").value = "";
    showLive(false);
  }
  render(); // Settings shared by a plugin's widgets are in two views.
  watchScreen();
  watchDisplay();
  if (view.dataset.view === "store" && !store) loadStore();
  if (view.dataset.view === "screen") guarded(() => calibrate())();
}

function go(name) {
  // Unlike setting location.hash, this sends no hashchange event that would scroll back to the top later.
  if (location.hash !== `#${name}`) history.pushState(null, "", `#${name}`);
  showView();
}

$("menu").onclick = () => {
  toggleMenu(true);
  links.find((link) => link.hasAttribute("aria-current")).focus();
};
$("backdrop").onclick = () => toggleMenu(false);
$("sidebar").onclick = (event) => event.target.closest("a") && toggleMenu(false);
window.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || !document.body.classList.contains("menu-open")) return;
  toggleMenu(false);
  $("menu").focus();
});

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

// The size of the Pi's screen in logical pixels, after scaling and rotation.
function previewSize() {
  if (live && picture.naturalWidth) return [picture.naturalWidth, picture.naturalHeight];
  const screen = draft.screen ?? state.display?.current;
  const [width, height] = ($("preview-size").value || screen?.mode || PREVIEW_SIZES[0]).split("x").map(Number);
  const scale = screen?.scale ?? 1;
  const size = [Math.round(width / scale), Math.round(height / scale)];
  return screen?.rotation % 180 ? size.reverse() : size;
}

function fitPreview() {
  if (!state || !$("preview").clientWidth) return;
  const [width, height] = previewSize();
  const beside = matchMedia("(min-width: 1200px)").matches; // Next to the settings instead of above them.
  const zoom = Math.min($("preview").clientWidth - 32, beside ? 960 : 640) / width;
  const fit = Math.min(zoom, (innerHeight * (beside ? 0.7 : 0.25)) / height);
  Object.assign($("preview-stage").style, { width: `${width * fit}px`, height: `${height * fit}px` });
}

const isShown = (item) => !draft.disabled.includes(item.plugin);
const shownPages = () => draft.pages.filter((page) => page.some(isShown));

// Empty pages and switched-off plugins are not displayed, so the server does not count them.
function drawnPage() {
  const index = shownPages().indexOf(draft.pages[selected]);
  return $("page-strip").closest("[data-view]").hidden ? Math.max(0, index) : index;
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
  let text = previewError;
  if (live) text = liveError || (isDirty() ? "지금 Pi 화면입니다. 저장하지 않은 변경은 나오지 않습니다" : "");
  else if (drawnPage() < 0) text = "이 페이지는 Pi 화면에 나오지 않습니다";
  $("preview-status").textContent = text;
  $("preview-status").hidden = !text;
}

window.addEventListener("resize", fitPreview);

$("preview-size").append(new Option("이 기기 크기", ""), ...PREVIEW_SIZES.map((size) => new Option(size.replace("x", "×"), size)));
$("preview-size").onchange = updatePreview;

// The picture of one page of the draft, or null while a plugin is still starting.
async function askPicture(page, [width, height]) {
  const { pages, disabled, plugin_settings } = draft;
  const shrink = Math.min(1, MAX_PICTURE / Math.max(width, height));
  const size = { width: Math.round(width * shrink), height: Math.round(height * shrink) };
  const request = live
    ? fetch("/api/admin/screen.png") // The browser sends the ETag along, so an unchanged screen costs almost no traffic.
    : fetch("/api/admin/picture", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pages, disabled, plugin_settings, page, ...size }),
    });
  const response = await request.catch(() => {
    throw new ApiError(0, "Pi에 연결할 수 없습니다");
  });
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
    if (live || page >= 0) {
      const drawn = await askPicture(page, previewSize());
      if (run !== liveRun) return;
      if (!drawn) {
        liveTimer = setTimeout(watchScreen, SETTLE_INTERVAL);
        return;
      }
      if (!drawn.tag || drawn.tag !== liveTag) setPicture(picture, drawn.blob);
      liveTag = drawn.tag;
    }
    if (!live && !$("page-strip").closest("[data-view]").hidden && Date.now() >= thumbsDue) await drawThumbs(run);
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
  $("preview-size-field").hidden = live;
  liveTag = undefined;
  picture.hidden = true; // Until a fresh one arrives.
  updatePreview();
  watchScreen();
}
$("preview-live").onchange = () => showLive($("preview-live").checked);

// --- Screen --------------------------------------------------------------

function choice(label, options, value, onchange) {
  const input = h("select", {}, ...options.map(([option, text]) => new Option(text, option)));
  input.value = value;
  input.onchange = () => onchange(input.value);
  return h("label", { className: "field" }, h("span", { textContent: label }), input);
}

let touchTimer;
let touchRequest = 0;

async function calibrate(action) {
  if (action === "start" && isDirty()) return toast("변경한 설정을 먼저 저장하세요.");
  if (action === "reset" && !confirm("Nookboard에서 적용한 터치 보정을 제거할까요?")) return;
  clearTimeout(touchTimer);
  const id = ++touchRequest;
  const path = "/api/admin/calibration";
  const info = await (action ? api("POST", path + "/" + action) : api("GET", path));
  if (id !== touchRequest) return;
  $("touch-controls").hidden = !state.display?.name.startsWith("SPI-") && !info.saved && !info.running && !info.ready;
  $("touch-start").hidden = info.running || info.ready;
  $("touch-cancel").hidden = !info.running && !info.ready;
  $("touch-apply").hidden = !info.ready;
  $("touch-reset").hidden = info.running || info.ready || !info.saved;
  $("touch-status").textContent = info.running
    ? `LCD에서 ${Math.min(info.step + 1, 5)}번째 점을 누르세요. 2분이 지나면 자동 취소됩니다.`
    : info.ready ? "다섯 점을 확인했습니다. 보정을 적용할까요?"
    : info.message || (info.saved ? "보정값이 저장되어 있습니다." : "");
  if (action === "start" || info.ready) $("touch-controls").scrollIntoView({ block: "nearest" });
  if (info.running) touchTimer = setTimeout(guarded(() => calibrate()), 650);
}

for (const action of ["start", "apply", "cancel", "reset"]) {
  $("touch-" + action).onclick = guarded(() => calibrate(action));
}

function screenFields() {
  const display = state.display;
  if (!display) return [h("p", { className: "hint warning", textContent: `화면을 확인할 수 없습니다: ${state.display_error}` })];
  const screen = draft.screen ?? display.current;
  const set = (key, value) => {
    draft.screen = { ...screen, [key]: value };
    render();
  };
  const modes = [...new Set([...display.modes, screen.mode])];
  const scales = [...new Set([0.75, 1, 1.25, 1.5, 2, 3, screen.scale])].sort((a, b) => a - b);
  const fields = [
    choice("해상도", modes.map((mode) => [mode, mode.replace("x", "×")]), screen.mode, (value) => set("mode", value)),
    choice("화면 돌림", [[0, "돌리지 않음"], [90, "90°"], [180, "180°"], [270, "270°"]],
      screen.rotation, (value) => set("rotation", Number(value))),
    choice("확대", scales.map((scale) => [scale, `${Math.round(scale * 100)}%`]), screen.scale, (value) => set("scale", Number(value))),
  ];
  if (modes.length === 1) {
    fields[0].querySelector("select").disabled = true;
    fields[0].append(h("span", { className: "hint", textContent: "이 화면이 지원하는 해상도는 하나뿐입니다" }));
  }
  return fields;
}

// --- Pages and plugins ---------------------------------------------------

function moveButtons(list, index, name, moved = () => {}) {
  const move = (step) => {
    [list[index], list[index + step]] = [list[index + step], list[index]];
    moved(index + step);
    render();
  };
  return [
    button("←", () => move(-1), { disabled: index === 0, title: `${name} 앞으로` }),
    button("→", () => move(1), { disabled: index === list.length - 1, title: `${name} 뒤로` }),
  ];
}

const openFolds = new Set(); // Folds are built anew with every change, so remember which were open.

function fold(key, title, children, open = false) {
  const el = h("details", { open: open || openFolds.has(key) }, h("summary", { textContent: title }), ...children);
  el.ontoggle = () => (el.open ? openFolds.add(key) : openFolds.delete(key));
  return el;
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
  const chosen = h("p", { className: "hint", hidden: true });
  const status = h("p", { className: "hint", hidden: true });
  status.setAttribute("role", "status");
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

  const popup = h("div", { className: "popup" }, status, list); // Over the page, so that nothing moves away from a click.

  popup.onmousedown = (event) => event.preventDefault(); // Dragging its scrollbar would close it.

  const say = (el, text) => {
    el.textContent = text;
    el.hidden = !text;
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
    if (description) el.append(h("span", { className: "hint", textContent: description }));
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

  const wrapper = h("div", { className: "field" }, h("label", { htmlFor: id, textContent: label }),
    h("div", { className: "combo" }, input, popup), chosen);
  return spec.description ? h("div", {}, wrapper, h("p", { className: "hint", textContent: spec.description })) : wrapper;
}

function field(key, spec, required, settings, plugin) {
  const value = settings[key] ?? spec.default;
  const label = spec.title ?? key;
  const set = (next) => {
    if (next === undefined) delete settings[key];
    else settings[key] = next;
    changed();
  };
  if (spec.format === "search") return searchField(label, spec, value ?? "", plugin, set);

  let input;
  const options = spec.oneOf?.map((option) => [option.const, option.title ?? option.const])
    ?? spec.enum?.map((option) => [option, option]);
  if (options) {
    input = h("select", {}, ...options.map(([, text]) => new Option(text)));
    input.selectedIndex = options.findIndex(([option]) => option === value);
    input.onchange = () => set(options[input.selectedIndex][0]);
  } else if (spec.type === "boolean") {
    input = h("input", { type: "checkbox", checked: value === true });
    input.onchange = () => set(input.checked);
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
    return h("p", { className: "hint", textContent: `${label}: 이 화면에서 바꿀 수 없는 형식입니다` });
  }
  if (spec.type !== "boolean") input.required = required;

  const wrapper = h("label", { className: "field" }, h("span", { textContent: label }), input);
  if (spec.type === "boolean") wrapper.classList.add("toggle");
  if (!spec.description) return wrapper;
  return h("div", {}, wrapper, h("p", { className: "hint", textContent: spec.description }));
}

function schemaFields(schema, settings, plugin) {
  const required = schema.required ?? [];
  return Object.entries(schema.properties ?? {}).map(([key, spec]) => field(key, spec, required.includes(key), settings, plugin));
}

// Fonts are rarely changed and take much room, so they are folded away.
function widgetFields(widget, item, key) {
  const { properties = {}, required } = widget.settings;
  const pick = (fonts) => {
    const some = Object.entries(properties).filter(([, spec]) => (spec.format === "font") === fonts);
    return schemaFields({ properties: Object.fromEntries(some), required }, item.settings, pluginById(item.plugin));
  };
  const fonts = pick(true);
  return [...pick(false), ...(fonts.length ? [fold(`fonts ${key}`, "글꼴", fonts)] : [])];
}

/** The settings and secrets that all widgets of a plugin share. */
function sharedFields(plugin) {
  const connection = connectionCheck(plugin);
  const settings = h("div", {}, ...schemaFields(plugin.settings, draft.plugin_settings[plugin.id], plugin));
  settings.addEventListener("input", () => connection?.clear());
  return [
    ...(settings.children.length ? [settings] : []),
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
  const result = h("p", { className: "hint grow" });
  result.setAttribute("role", "status");
  let latest = 0; // The check whose answer counts.

  const say = (text, wrong = false) => {
    result.textContent = text;
    result.classList.toggle("warning", wrong);
  };
  const clear = () => {
    latest += 1;
    say("");
  };
  const check = async () => {
    const run = ++latest;
    say("연결하는 중…");
    let text, wrong = false;
    try {
      const found = await loadChoices(plugin, file);
      const same = (one) => JSON.stringify(one.plugin_settings[plugin.id] ?? {});
      const unsaved = same(draft) !== same(state) ? ". 저장을 눌러야 Pi 화면에 적용됩니다" : "";
      text = `연결됨 · ${found.length}개를 찾았습니다${unsaved}`;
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
  // What is known already is shown at once, but opening a page is no reason to connect.
  queueMicrotask(() => choiceFiles.has(choicesKey(plugin, file)) && check());
  const el = h("div", { className: "row check" }, result, button("연결 확인", guarded(again), { title: `${plugin.name} 연결 확인` }));
  return { el, clear, check };
}

const needsConnection = (plugin) => Object.keys(plugin.secrets).length > 0;

const nameOf = (item) => widgetOf(item)?.name ?? `${item.plugin}/${item.widget}`;
const pageName = (page) => page.map(nameOf).join(" + ") || "빈 페이지";

function widgetPart(page, index) {
  const item = page[index];
  const widget = widgetOf(item);
  const name = nameOf(item);
  const part = h("div", { className: "widget" });
  if (page.length > 1) {
    part.classList.add("split");
    part.append(h("div", { className: "row" }, h("h3", { className: "grow", textContent: name }),
      ...moveButtons(page, index, name),
      button("빼기", () => (page.splice(index, 1), render()), { className: "danger", title: `${name} 빼기` })));
  }
  if (!widget) {
    part.append(h("p", { className: "hint warning", textContent: "설치되어 있지 않은 플러그인입니다" }));
    return part;
  }
  if (draft.disabled.includes(item.plugin)) {
    part.append(h("div", { className: "row" },
      h("p", { className: "hint grow", textContent: "플러그인이 꺼져 있어 표시되지 않습니다" }),
      button("켜기", () => {
        draft.disabled = draft.disabled.filter((id) => id !== item.plugin);
        render();
      }, { title: `${name} 켜기` })));
  }
  part.append(...widgetFields(widget, item, `${selected} ${index}`));
  return part;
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
  if (!pagesSaved()) return "저장한 뒤 Pi 화면에 표시할 수 있습니다";
  if (display && !display.online) return "Pi 화면이 응답하지 않습니다";
  return "";
}

// Only the status and the button change, so that edits on the page are kept.
function showDisplay() {
  const current = pageOnPi();
  [...$("page-strip").querySelectorAll(".thumb:not(.add)")].forEach((el, i) => {
    el.classList.toggle("on-pi", i === current);
    el.querySelector(".on-pi-label").hidden = i !== current;
  });
  const show = $("show-page");
  if (!show) return;
  const reason = whyNotShown();
  const here = selected === current;
  show.disabled = !display || here || Boolean(reason);
  $("show-status").textContent = reason || (here ? "지금 Pi 화면에 표시 중입니다" : "")
    + (display?.dark ? `${here ? ". " : ""}Pi 화면은 꺼져 있습니다` : "");
}

async function watchDisplay() {
  clearTimeout(displayTimer);
  const run = ++displayRun;
  if (!state || document.hidden || $("admin").hidden || $("page-strip").closest("[data-view]").hidden) return;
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
  try {
    await api("POST", "/api/admin/display", { revision: state.revision, page: selected });
  } catch (error) {
    if (error.status === 401) showPairing();
    toast(error.message);
  }
  watchDisplay();
}

function pageEditor(page, index) {
  const name = pageName(page);
  const remove = () => {
    draft.pages.splice(index, 1);
    selected = Math.min(index, Math.max(0, draft.pages.length - 1));
    render();
  };
  const plugins = [...new Set(page.map((item) => item.plugin))].map(pluginById).filter(Boolean);
  const shared = (first) => plugins.filter((plugin) => needsConnection(plugin) === first)
    .map((plugin) => [plugin, sharedFields(plugin)]).filter(([, fields]) => fields.length)
    .map(([plugin, fields]) => fold(`shared ${plugin.id}`, `${plugin.name} 공통 설정`, fields,
      state.backends[plugin.id]?.status === "setup" || missingSecrets(plugin).length > 0));
  return h("div", { className: "page" },
    h("div", { className: "row" }, h("h2", { className: "grow", textContent: name }),
      ...(draft.pages.length > 1 ? moveButtons(draft.pages, index, "페이지", (next) => (selected = next)) : []),
      button("삭제", remove, { className: "danger", title: `${name} 페이지 삭제` })),
    h("div", { className: "row show" }, h("p", { id: "show-status", className: "hint grow", role: "status" }),
      button("Pi에 표시", showOnPi, { id: "show-page", disabled: true })),
    ...shared(true), // Without a connection, there is nothing to choose for the widgets.
    ...page.map((_, i) => widgetPart(page, i)),
    ...shared(false),
    button(page.length ? "옆에 위젯 나란히 놓기" : "위젯 넣기", () => pickWidget("이 페이지에 넣을 위젯", (item) => {
      page.push(item);
      render();
    }), { className: "beside" }));
}

function renderEditor() {
  const page = draft.pages[selected];
  $("page-editor").replaceChildren(page
    ? pageEditor(page, selected)
    : h("p", { className: "hint", textContent: "+를 눌러 Pi 화면에 보여 줄 첫 페이지를 추가하세요" }));
}

function selectPage(index) {
  selected = index;
  [...$("page-strip").querySelectorAll(".thumb")].forEach((el, i) => el.setAttribute("aria-pressed", i === selected));
  renderEditor();
  showDisplay();
  showPreviewStatus();
  watchScreen();
}

function thumb(page, index) {
  const name = pageName(page);
  const note = !page.length ? "비어 있음" : page.some(isShown) ? "" : "꺼짐";
  const frame = h("span", { className: "frame" }, ...(note ? [note] : [thumbOf(page)]));
  const [width, height] = previewSize();
  frame.style.aspectRatio = `${width} / ${height}`;
  const el = h("button", { type: "button", className: "thumb", onclick: () => selectPage(index) },
    frame, h("span", { className: "name", textContent: name }),
    h("span", { className: "on-pi-label", textContent: "표시 중", hidden: true }));
  el.setAttribute("aria-label", `${index + 1}페이지 ${name}${note ? `, ${note}` : ""}`);
  el.setAttribute("aria-pressed", index === selected);
  el.onpointerdown = (event) => startDrag(event, el, index);
  el.oncontextmenu = (event) => event.preventDefault(); // A long press starts dragging.
  return el;
}

function renderStrip() {
  const add = button("", () => pickWidget("새 페이지에 보여 줄 위젯", addPage), { className: "thumb add", title: "페이지 추가" });
  const frame = h("span", { className: "frame", textContent: "+" });
  const [width, height] = previewSize();
  frame.style.aspectRatio = `${width} / ${height}`;
  add.append(frame, h("span", { className: "name", textContent: "추가" }));
  add.removeAttribute("title");
  $("page-strip").replaceChildren(...draft.pages.map(thumb), add);
}

function addPage(item) {
  selected = draft.pages.push([item]) - 1;
  render();
}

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
    if (!moved) return;
    const current = draft.pages[selected];
    draft.pages.splice(to, 0, ...draft.pages.splice(from, 1));
    selected = draft.pages.indexOf(current);
    render();
  });
  on("pointercancel", end);
}
$("page-strip").addEventListener("touchmove", (event) => dragging && event.preventDefault(), { passive: false });

function pickWidget(title, onpick) {
  $("picker-title").textContent = title;
  const rows = state.plugins.flatMap((plugin) => plugin.widgets.map((widget) => {
    const el = button("", () => {
      $("picker").close();
      onpick({ plugin: plugin.id, widget: widget.id, settings: {} });
    }, { className: "choice" });
    el.append(h("strong", { textContent: widget.name }));
    if (plugin.name !== widget.name) el.append(h("span", { className: "hint", textContent: plugin.name }));
    return h("li", {}, el);
  }));
  $("picker-list").replaceChildren(...(rows.length ? rows : [h("li", { className: "hint", textContent: "설치된 플러그인이 없습니다" })]));
  $("picker").showModal();
}
$("picker-close").onclick = () => $("picker").close();
$("picker").onclick = (event) => event.target === $("picker") && $("picker").close(); // The area around it.

function removeButton(id, name) {
  return button("제거", guarded(async () => {
    requireSaved();
    if (!confirm(`${name} 플러그인을 제거할까요? 파일과 설정이 지워집니다.`)) return;
    accept(await api("DELETE", `/api/admin/plugins/${encodeURIComponent(id)}`));
    toast(`${name} 플러그인을 제거했습니다`);
  }), { className: "danger", title: `${name} 제거` });
}

function backButton(id, name) {
  const version = state.previous[id];
  return version ? [button(`${version} 버전으로 바꾸기`, guarded(async () => {
    requireSaved();
    if (!confirm(`${name} 플러그인을 바로 전에 쓰던 ${version} 버전으로 바꿀까요? 설정은 그대로 둡니다.`)) return;
    accept(await api("POST", `/api/admin/plugins/${encodeURIComponent(id)}/back`));
    toast(`${name} 플러그인을 ${version} 버전으로 바꿨습니다`);
  }), { title: `${name} ${version} 버전으로 바꾸기` })] : [];
}

// Installing and removing replace the whole state, which would drop unsaved edits.
function requireSaved() {
  if (isDirty()) throw new Error("바꾼 설정을 먼저 저장하거나 취소하세요");
}

// The newer version of an installed plugin, if there is one. It may need a newer core.
const newerInStore = (id) => state.updates.plugins.find((plugin) => plugin.id === id);

function updateFor(id) {
  const offered = newerInStore(id);
  return offered?.blocked ? null : offered;
}

function blockedNotice(plugin) {
  return h("p", { className: "hint warning", textContent: plugin.blocked });
}

function installButton(plugin, text) {
  return button(text, guarded(async () => {
    requireSaved();
    toast(`${plugin.name} ${text} 중…`);
    accept(await api("POST", `/api/admin/store/${encodeURIComponent(plugin.id)}`));
    toast(`${plugin.name} ${text}를 마쳤습니다`);
  }), { className: "primary", title: `${plugin.name} ${text}` });
}

function addToBoard(plugin) {
  addPage({ plugin: plugin.id, widget: plugin.widgets[0].id, settings: {} });
  go("pages");
  toast(`${plugin.name} 페이지를 추가했습니다. 저장하면 Pi 화면에 나타납니다`);
}

async function loadStore(refresh = false) {
  storeStatus = "스토어를 불러오는 중…";
  renderStore();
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

function storeCard(plugin) {
  const current = pluginById(plugin.id);
  const installed = state.installed.includes(plugin.id);
  const actions = [];
  if (!plugin.blocked) {
    if (installed && !current) actions.push(installButton(plugin, "다시 설치"));
    else if (updateFor(plugin.id)) actions.push(installButton(plugin, "업데이트"));
    else if (!current) actions.push(installButton(plugin, "설치"));
  }
  const placed = draft.pages.flat().some((item) => item.plugin === plugin.id);
  if (current && !placed) actions.push(button("화면에 추가", () => addToBoard(current), { title: `${plugin.name} 화면에 추가` }));

  const version = current && current.version !== plugin.version ? `${current.version} → ${plugin.version}` : plugin.version;
  const status = installed ? " · 설치됨" : current ? " · 개발 폴더" : "";
  const tile = h("span", { className: "tile", textContent: [...plugin.name][0] });
  tile.setAttribute("aria-hidden", "true");
  return h("li", { className: "app" },
    h("div", { className: "row" }, tile,
      h("div", { className: "grow" }, h("h3", { textContent: plugin.name }), h("p", { className: "hint", textContent: version + status }))),
    ...(plugin.description ? [h("p", { textContent: plugin.description })] : []),
    ...(plugin.widgets?.length > 1 ? [h("p", { className: "hint", textContent: `위젯: ${plugin.widgets.map((widget) => widget.name).join(", ")}` })] : []),
    ...(plugin.blocked ? [blockedNotice(plugin)] : current && !updateFor(plugin.id) ? [] : [backendNotice(plugin)]),
    ...(actions.length ? [h("div", { className: "actions" }, ...actions)] : []));
}

function renderStore() {
  const query = $("store-search").value.trim().toLowerCase();
  const found = (store ?? []).filter((plugin) =>
    [plugin.id, plugin.name, plugin.description, ...(plugin.widgets ?? []).map((widget) => widget.name)]
      .some((text) => text.toLowerCase().includes(query)));
  const rank = (plugin) => (updateFor(plugin.id) ? 0 : pluginById(plugin.id) ? 2 : 1); // What can be done comes first.
  $("store-list").replaceChildren(...found.sort((a, b) => rank(a) - rank(b)).map(storeCard));
  const empty = store && !found.length ? (query ? "검색 결과가 없습니다" : "아직 올라온 플러그인이 없습니다") : "";
  $("store-status").textContent = storeStatus || empty;
}

// --- Updates -------------------------------------------------------------

const PERMISSIONS = { network: "인터넷과 내부망에 연결", system: "Pi의 상태 정보(/sys) 읽기" };
const UPDATE_INTERVAL = 2000;
let watching = false;

const updating = () => state.updates.core.progress?.state === "running";

function coreCard({ current, managed, version, notes, previous, returned, progress }) {
  const start = (path, text, question) => button(text, guarded(async () => {
    requireSaved();
    if (!confirm(question)) return;
    await api("POST", `/api/admin/core/${path}`);
    state.updates = await api("GET", "/api/admin/updates");
    render();
  }), { className: path === "update" ? "primary" : "", disabled: updating() });
  const lines = [
    h("h3", { textContent: "Nookboard" }),
    h("p", { className: "hint", textContent: version ? `${current} → ${version}` : current }),
  ];
  if (!managed) lines.push(h("p", { className: "hint", textContent: "개발 폴더에서 실행 중이라 여기서 업데이트할 수 없습니다" }));
  if (notes) lines.push(h("p", { className: "notes", textContent: notes }));
  if (returned) lines.push(h("p", { className: "hint", textContent: RETURNED }));
  if (progress && progress.state !== "done") {
    lines.push(h("p", { className: progress.state === "failed" ? "hint warning" : "hint", textContent: progress.message }));
  }
  const actions = [];
  if (managed && version) actions.push(start("update", "업데이트", `Nookboard를 ${version} 버전으로 업데이트할까요? 몇 분 걸리고, 그동안 Pi 화면이 잠시 꺼집니다.`));
  if (managed && previous && previous !== version) actions.push(start("back", `${previous} 버전으로 바꾸기`, `Nookboard를 바로 전에 쓰던 ${previous} 버전으로 바꿀까요? 그 버전이 지금 설정을 읽지 못하면 업데이트하기 전의 설정을 씁니다.`));
  if (actions.length) lines.push(h("div", { className: "actions" }, ...actions));
  return h("li", { className: "app" }, ...lines);
}

const RETURNED = "이 버전에서 되돌렸습니다. 다시 설치하려면 업데이트를 누르세요";

function permissionNotice({ new_permissions: added }) {
  return added.length ? [h("p", { className: "hint warning", textContent: `새 권한: ${added.map((name) => PERMISSIONS[name] ?? name).join(", ")}` })] : [];
}

function pluginUpdateCard(plugin) {
  return h("li", { className: "app" },
    h("h3", { textContent: plugin.name }),
    h("p", { className: "hint", textContent: `${plugin.current} → ${plugin.version}` }),
    ...(plugin.blocked ? [blockedNotice(plugin)]
      : [...(plugin.returned ? [h("p", { className: "hint", textContent: RETURNED })] : []), ...permissionNotice(plugin), h("div", { className: "actions" }, installButton(plugin, "업데이트"))]));
}

function renderUpdates() {
  const { core, plugins, checked, error } = state.updates;
  const count = plugins.filter((plugin) => !plugin.blocked && !plugin.returned).length + (core.version && !core.returned ? 1 : 0);
  $("update-count").textContent = count;
  $("update-count").ariaLabel = `${count}개`;
  $("update-count").hidden = !count;
  $("update-list").replaceChildren(coreCard(core), ...plugins.map(pluginUpdateCard));
  const when = checked ? `${new Date(checked * 1000).toLocaleString("ko-KR", { dateStyle: "medium", timeStyle: "short" })}에 확인` : "아직 확인하지 않았습니다";
  $("update-status").textContent = error ?? (checked && !count && !plugins.length ? `모두 최신 버전입니다 · ${when}` : when);
  if (updating()) watchUpdate();
}

// The server stops for a moment in the middle of an update, so failed requests mean nothing.
async function watchUpdate() {
  if (watching) return;
  watching = true;
  const before = state.updates.core.current;
  while (updating()) {
    await new Promise((resolve) => setTimeout(resolve, UPDATE_INTERVAL));
    const next = await api("GET", "/api/admin/updates").catch(() => null);
    if (!next) continue;
    state.updates = next;
    if (!updating() && next.core.current !== before) return location.reload();
    renderUpdates();
  }
  watching = false;
  toast(state.updates.core.progress?.message ?? "업데이트가 끝났습니다");
}

$("update-check").onclick = guarded(async () => {
  $("update-status").textContent = "확인하는 중…";
  state.updates = await api("GET", "/api/admin/updates?refresh=true");
  store = null; // Older than what was just found.
  render();
});

const BACKEND_STATUS = {
  stopped: "화면에 없음", setup: "설정이 필요합니다", starting: "시작하는 중", running: "실행 중", error: "오류",
};
const BACKEND_INTERVAL = 3000;
let backendTimer;
let backendRun = 0;

function showBackendStatus() {
  for (const line of document.querySelectorAll("[data-backend]")) {
    const { status, error } = state.backends[line.dataset.backend] ?? { status: "stopped" };
    line.textContent = `${BACKEND_STATUS[status]}${error ? `\n${error}` : ""}`;
    line.classList.toggle("warning", status === "error" || status === "setup");
  }
}

// Only the status lines change, so that edits on the page are kept.
async function watchBackends() {
  clearTimeout(backendTimer);
  const run = ++backendRun;
  if (document.hidden || $("admin").hidden || $("plugin-list").closest("[data-view]").hidden) return;
  if (!Object.keys(state.backends).length) return;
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

// Saved at once and apart from the other settings, as the server never sends a secret back.
function secretField(plugin, name, spec, connection) {
  const path = `/api/admin/plugins/${encodeURIComponent(plugin.id)}/secrets/${encodeURIComponent(name)}`;
  const box = h("div", { className: "secret" });
  const stored = () => state.secrets[plugin.id]?.includes(name) ?? false;

  const update = (saved) => {
    const others = (state.secrets[plugin.id] ?? []).filter((other) => other !== name);
    state.secrets[plugin.id] = saved ? [...others, name] : others;
    forgetChoices(plugin);
    draw();
    watchBackends();
    if (saved) connection?.check();
    else connection?.clear();
  };

  const draw = (editing = !stored()) => {
    if (!editing) {
      box.replaceChildren(h("div", { className: "row" },
        h("span", { className: "grow", textContent: spec.title }),
        h("span", { className: "hint", textContent: "저장됨" }),
        button("변경", () => {
          draw(true);
          box.querySelector("input").focus();
        }, { title: `${spec.title} 변경` }),
        button("삭제", guarded(async () => {
          if (!confirm(`${spec.title}을(를) 삭제할까요?`)) return;
          await api("DELETE", path);
          update(false);
        }), { className: "danger", title: `${spec.title} 삭제` })));
      return;
    }
    const input = h("input", { type: "password", autocomplete: "off", maxLength: 8192, className: "grow" });
    input.setAttribute("aria-label", spec.title);
    const save = button("저장", guarded(async () => {
      if (!input.value) throw new Error(`${spec.title}을(를) 입력하세요`);
      await api("PUT", path, { value: input.value });
      update(true);
      toast(`${spec.title}을(를) 저장했습니다`);
    }), { title: `${spec.title} 저장` });
    input.onkeydown = (event) => event.key === "Enter" && !event.isComposing && save.click();
    box.replaceChildren(
      h("span", { textContent: spec.required ? spec.title : `${spec.title} (선택)` }),
      h("div", { className: "row" }, input, save, ...(stored() ? [button("취소", () => draw())] : [])),
      ...(spec.description ? [h("p", { className: "hint", textContent: spec.description })] : []),
      h("p", { className: "hint", textContent: "암호화되지 않은 채 Pi로 전송됩니다. 믿을 수 있는 내부망에서만 입력하세요." }));
  };
  draw();
  return box;
}

/** What a plugin does outside the browser, for deciding whether to install it. */
function backendNotice({ permissions }) {
  const text = permissions.network ? "Pi에서 프로그램을 실행하고, 인터넷과 내부망에 연결합니다" : "Pi에서 프로그램을 실행합니다. 네트워크는 쓰지 않습니다";
  return h("p", { className: "hint", textContent: text });
}

function pluginRow(plugin) {
  const toggle = h("input", { type: "checkbox", checked: !draft.disabled.includes(plugin.id) });
  toggle.onchange = () => {
    draft.disabled = draft.disabled.filter((id) => id !== plugin.id);
    if (!toggle.checked) draft.disabled.push(plugin.id);
    render();
  };
  toggle.setAttribute("aria-label", `${plugin.name} 켜기`);
  const update = newerInStore(plugin.id);
  const status = h("p", { className: "hint" });
  status.dataset.backend = plugin.id;
  const more = [
    ...sharedFields(plugin),
    h("div", { className: "row about" }, h("span", { className: "hint grow", textContent: `버전 ${plugin.version}` }),
      ...backButton(plugin.id, plugin.name),
      ...(state.installed.includes(plugin.id) ? [removeButton(plugin.id, plugin.name)] : [])),
  ];
  return h("li", { className: "app" },
    h("label", { className: "row" }, h("div", { className: "grow" }, h("h3", { textContent: plugin.name }), status), toggle),
    ...(update?.blocked ? [h("p", { className: "hint", textContent: `새 버전 ${update.version}` }), blockedNotice(update)] : []),
    ...(update && !update.blocked ? [...permissionNotice(update), installButton(update, "업데이트")] : []),
    fold(`plugin ${plugin.id}`, "설정", more, state.backends[plugin.id]?.status === "setup"));
}

function deviceRow(device) {
  const date = new Date(device.created * 1000).toLocaleDateString("ko-KR");
  const label = `${device.name}${device.current ? " (이 기기)" : ""}`;
  const remove = button("해제", guarded(async () => {
    if (!confirm(`${label} 등록을 해제할까요?`)) return;
    await api("DELETE", `/api/admin/devices/${device.id}`);
    if (device.current) return showPairing();
    state.devices = state.devices.filter((other) => other.id !== device.id);
    render();
  }), { className: "danger", title: `${label} 해제` });
  return h("li", { className: "row" },
    h("span", { className: "grow" }, label, h("span", { className: "hint", textContent: ` ${date} 등록` })), remove);
}

function render() {
  const focused = document.activeElement?.getAttribute("aria-label");
  $("config-error").hidden = !state.config_error;
  $("config-error").textContent = `설정 파일을 읽지 못해 기본 화면을 쓰고 있습니다.\n${state.config_error}`;
  $("screen-fields").replaceChildren(...screenFields());
  $("loop").checked = draft.loop;
  $("night-enabled").checked = draft.night.enabled;
  for (const key of ["start", "end"]) {
    $(`night-${key}`).value = draft.night[key];
    $(`night-${key}`).disabled = !draft.night.enabled;
  }
  renderStrip();
  renderEditor();
  $("plugin-list").replaceChildren(
    ...state.plugins.map(pluginRow),
    ...Object.entries(state.plugin_errors).map(([id, error]) =>
      h("li", { className: "app" }, h("div", { className: "row" }, h("h3", { className: "grow", textContent: id }),
        ...backButton(id, id),
        ...(state.installed.includes(id) ? [removeButton(id, id)] : [])),
      h("p", { className: "hint warning", textContent: error }))),
  );
  showBackendStatus();
  watchBackends();
  $("device-list").replaceChildren(...state.devices.map(deviceRow));
  renderStore();
  $("undo").disabled = !state.can_undo;
  renderUpdates();
  changed();
  // The focused button was replaced, which would send keyboard users back to the top.
  if (focused && document.activeElement === document.body) {
    [...$("content").querySelectorAll("[aria-label]")].find((el) => el.getAttribute("aria-label") === focused)?.focus({ preventScroll: true });
  }
}

// --- Actions -------------------------------------------------------------

$("loop").onchange = () => {
  draft.loop = $("loop").checked;
  changed();
};

$("night-enabled").onchange = () => {
  draft.night.enabled = $("night-enabled").checked;
  render();
};

for (const key of ["start", "end"]) {
  const input = $(`night-${key}`);
  input.onchange = () => {
    if (input.value) draft.night[key] = input.value;
    changed();
  };
  input.onblur = () => { input.value = draft.night[key]; }; // A time that was cleared comes back.
}

$("discard").onclick = () => accept(state);

// Only one page is in the document, so the others are built just to check them.
function showInvalid() {
  render(); // A value may have been corrected in the other view that shows it.
  const page = draft.pages.findIndex((other, index) => pageEditor(other, index).querySelector(":invalid"));
  if (page >= 0) selected = page;
  const list = $(page >= 0 ? "page-editor" : "plugin-list");
  if (page < 0 && !list.querySelector(":invalid")) return false;
  go(list.closest("[data-view]").dataset.view); // The browser can only point at a visible field.
  const invalid = list.querySelector(":invalid");
  for (let el = invalid.closest("details"); el; el = el.parentElement.closest("details")) el.open = true;
  invalid.reportValidity();
  return true;
}

$("save").onclick = guarded(async () => {
  if (showInvalid()) return;
  try {
    accept(await api("PUT", "/api/admin/config", { revision: state.revision, ...draft }));
    toast("저장했습니다");
  } catch (error) {
    if (error.status !== 409) throw error;
    if (confirm(`${error.message}. 내 변경을 버리고 최신 설정을 불러올까요?`)) await load();
  }
});

$("undo").onclick = guarded(async () => {
  if (!confirm("마지막으로 저장하기 전의 설정으로 되돌릴까요?")) return;
  accept(await api("POST", "/api/admin/undo"));
  $("undo").disabled = false;
  toast("되돌렸습니다");
});

$("store-search").oninput = renderStore;
$("store-refresh").onclick = guarded(() => loadStore(true));

$("install").onclick = guarded(async () => {
  requireSaved();
  $("install-file").click();
});

$("install-file").onchange = guarded(async () => {
  const input = $("install-file");
  const file = input.files[0];
  input.value = ""; // So picking the same file again still counts as a change.
  if (!file) return;
  const before = new Set(state.plugins.map((plugin) => plugin.id));
  accept(await api("POST", "/api/admin/plugins", file));
  const added = state.plugins.find((plugin) => !before.has(plugin.id));
  toast(added ? `${added.name} 플러그인을 추가했습니다. 페이지 구성에서 위젯을 넣어 보세요` : "플러그인을 업데이트했습니다");
});

$("restart").onclick = guarded(async () => {
  if (!confirm("Nookboard를 다시 시작할까요?")) return;
  const before = state.boot;
  await api("POST", "/api/admin/restart");
  toast("다시 시작하는 중입니다…");
  for (let tries = 0; tries < 20; tries++) {
    await new Promise((resolve) => setTimeout(resolve, 1000));
    const next = await api("GET", "/api/admin/state").catch(() => null);
    if (next && next.boot !== before) return location.reload();
  }
  throw new Error("다시 시작되지 않았습니다. Pi를 확인하세요");
});

$("add-device").onclick = guarded(async () => {
  const info = await api("POST", "/api/display/pairing");
  $("new-device").replaceChildren(
    h("img", { src: info.qr, alt: "기기 등록 QR 코드" }),
    h("p", { textContent: `새 기기로 찍거나 ${info.url} 에서 코드를 입력하세요. ${info.expires_in / 60}분 동안 한 번만 쓸 수 있습니다.` }),
    h("p", { className: "big-code", textContent: info.code }),
  );
  $("new-device").hidden = false;
});

window.addEventListener("beforeunload", (event) => {
  if (state && isDirty()) event.preventDefault();
});

// --- Start ---------------------------------------------------------------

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
