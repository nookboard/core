const $ = (id) => document.getElementById(id);

let state; // Last state from the server.
let draft; // The parts of the state being edited; see draftOf.
let store = null; // Plugins in the store, once loaded.
let storeStatus = "";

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
const draftOf = ({ pages, loop, disabled, plugin_settings, screen }) =>
  structuredClone({ pages, loop, disabled, plugin_settings, screen });
const isDirty = () => JSON.stringify(draft) !== JSON.stringify(draftOf(state));

function accept(next) {
  state = next;
  for (const plugin of state.plugins) state.plugin_settings[plugin.id] ??= {};
  draft = draftOf(state);
  render();
}

async function load() {
  accept(await api("GET", "/api/admin/state"));
  $("pair").hidden = true;
  $("admin").hidden = false;
  $("menu").hidden = false;
  document.body.classList.add("ready");
  showView();
  loadPreview();
}

function changed() {
  $("save-bar").hidden = !isDirty();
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
  scrollTo(0, 0);
  fitPreview(); // It had no width to measure while it was hidden.
  watchScreen();
  watchBackends();
  if (view.dataset.view === "store" && !store) loadStore();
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
const frame = $("preview-frame");
let frameReady = false;
let previewTimer;
let previewRun = 0;
let sentDraft;
let previewError = "";

const LIVE_INTERVAL = 1000;
const picture = $("preview-screen");
let live = false; // Showing the physical screen instead of the draft.
let liveTimer;
let liveRun = 0;
let liveTag;
let liveError = "";

// The size the display page gets, in CSS pixels, after scaling and rotation.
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
  const fit = Math.min(zoom, (innerHeight * (beside ? 0.7 : 0.35)) / height);
  Object.assign(frame.style, { width: `${width}px`, height: `${height}px`, transform: `scale(${fit})` });
  Object.assign($("preview-stage").style, { width: `${width * fit}px`, height: `${height * fit}px` });
}

function loadPreview() {
  frameReady = false;
  // Setting src would add a history entry, and the back button would then only reload the preview.
  frame.contentWindow.location.replace(new URL(state.preview, location.href).href);
}

function updatePreview() {
  fitPreview();
  showPreviewStatus();
  clearTimeout(previewTimer);
  previewTimer = setTimeout(sendPreview, 250);
}

function showPreviewStatus() {
  if (live) {
    const unsaved = isDirty() ? ". 저장하지 않은 변경은 나오지 않습니다" : "";
    $("preview-status").textContent = liveError || `지금 Pi 화면입니다${unsaved}`;
    return;
  }
  $("preview-status").textContent = previewError || (isDirty() ? "아직 저장하지 않은 모습입니다" : "저장된 모습입니다");
}

async function sendPreview() {
  const { pages, loop, disabled, plugin_settings } = draft;
  const body = { pages, disabled, plugin_settings };
  const key = JSON.stringify({ loop, ...body });
  if (!frameReady || key === sentDraft) return;
  const run = ++previewRun;
  try {
    const resolved = await api("POST", "/api/admin/preview", body);
    if (run !== previewRun) return;
    // The sandboxed frame has no origin to name here.
    frame.contentWindow.postMessage({ pages: resolved, loop }, "*");
    sentDraft = key;
    previewError = "";
  } catch (error) {
    if (run !== previewRun) return;
    previewError = error.message;
    sentDraft = undefined; // Going back to the last good draft must clear the error.
  }
  showPreviewStatus();
}

// Empty pages and switched-off plugins are not displayed, so skip them when counting.
function showInPreview(page) {
  const shown = (items) => items.some((item) => !draft.disabled.includes(item.plugin));
  if (!frameReady || !shown(page)) return;
  const index = draft.pages.slice(0, draft.pages.indexOf(page)).filter(shown).length;
  frame.contentWindow.postMessage({ page: index }, "*");
}

window.addEventListener("message", (event) => {
  if (event.source !== frame.contentWindow || event.data !== "ready") return;
  frameReady = true;
  sentDraft = undefined;
  sendPreview();
});
window.addEventListener("resize", fitPreview);

$("preview-size").append(new Option("이 기기 크기", ""), ...PREVIEW_SIZES.map((size) => new Option(size.replace("x", "×"), size)));
$("preview-size").onchange = fitPreview;

// Asks for the physical screen again and again, but only while someone can see it.
async function watchScreen() {
  clearTimeout(liveTimer);
  const run = ++liveRun;
  if (!live || document.hidden || $("admin").hidden || $("preview").hidden) return;
  let error = "";
  try {
    // The browser sends the ETag along, so an unchanged screen costs almost no traffic.
    const response = await fetch("/api/admin/screen.png").catch(() => {
      throw new ApiError(0, "Pi에 연결할 수 없습니다");
    });
    if (!response.ok) {
      const detail = (await response.json().catch(() => null))?.detail;
      throw new ApiError(response.status, detail ?? `요청 실패 (${response.status})`);
    }
    const blob = await response.blob();
    if (run !== liveRun) return;
    const tag = response.headers.get("ETag");
    if (tag !== liveTag) {
      const old = picture.src;
      picture.src = URL.createObjectURL(blob);
      if (old) URL.revokeObjectURL(old);
      liveTag = tag;
    }
  } catch (failure) {
    if (run !== liveRun) return;
    if (failure.status === 401) return showPairing();
    error = failure.message;
  }
  picture.hidden = Boolean(error); // An old picture would pass for the current screen.
  if (error !== liveError) {
    liveError = error;
    showPreviewStatus();
  }
  liveTimer = setTimeout(watchScreen, LIVE_INTERVAL);
}

picture.onload = fitPreview;
document.addEventListener("visibilitychange", watchScreen);
$("preview-live").onclick = () => {
  live = !live;
  liveError = "";
  $("preview-live").setAttribute("aria-pressed", live);
  $("preview-size").hidden = live;
  frame.hidden = live;
  picture.hidden = true; // Until a fresh one arrives.
  fitPreview();
  showPreviewStatus();
  watchScreen();
};

// --- Screen --------------------------------------------------------------

function choice(label, options, value, onchange) {
  const input = h("select", {}, ...options.map(([option, text]) => new Option(text, option)));
  input.value = value;
  input.onchange = () => onchange(input.value);
  return h("label", { className: "field" }, h("span", { textContent: label }), input);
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

function move(list, index, step) {
  [list[index], list[index + step]] = [list[index + step], list[index]];
  render();
}

function orderButtons(list, index, name) {
  return [
    button("↑", () => move(list, index, -1), { disabled: index === 0, title: `${name} 위로` }),
    button("↓", () => move(list, index, 1), { disabled: index === list.length - 1, title: `${name} 아래로` }),
    button("삭제", () => (list.splice(index, 1), render()), { className: "danger", title: `${name} 삭제` }),
  ];
}

function field(key, spec, required, settings) {
  const value = settings[key] ?? spec.default;
  const label = spec.title ?? key;
  const set = (next) => {
    if (next === undefined) delete settings[key];
    else settings[key] = next;
    changed();
  };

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

function schemaFields(schema, settings) {
  const required = schema.required ?? [];
  return Object.entries(schema.properties ?? {}).map(([key, spec]) => field(key, spec, required.includes(key), settings));
}

function widgetCard(page, index) {
  const item = page[index];
  const widget = widgetOf(item);
  const name = widget?.name ?? `${item.plugin}/${item.widget}`;
  const card = h("div", { className: "widget" },
    h("div", { className: "row" }, h("span", { className: "grow", textContent: name }), ...orderButtons(page, index, name)));
  if (!widget) {
    card.append(h("p", { className: "hint warning", textContent: "설치되어 있지 않은 플러그인입니다" }));
    return card;
  }
  if (draft.disabled.includes(item.plugin)) {
    card.append(h("p", { className: "hint", textContent: "플러그인이 꺼져 있어 표시되지 않습니다" }));
  }
  card.append(...schemaFields(widget.settings, item.settings));
  return card;
}

function pageCard(page, index) {
  const name = `${index + 1}페이지`;
  const picker = h("select", { ariaLabel: `${name}에 위젯 추가` }, new Option("위젯 추가…", ""));
  for (const plugin of state.plugins) {
    for (const widget of plugin.widgets) {
      picker.append(new Option(`${plugin.name} · ${widget.name}`, `${plugin.id}/${widget.id}`));
    }
  }
  picker.onchange = () => {
    const [plugin, widget] = picker.value.split("/");
    page.push({ plugin, widget, settings: {} });
    render();
  };
  const card = h("div", { className: "page" },
    h("div", { className: "row" }, h("h3", { className: "grow", textContent: name }), ...orderButtons(draft.pages, index, name)),
    ...page.map((_, i) => widgetCard(page, i)),
    picker);
  card.addEventListener("click", () => showInPreview(page));
  card.addEventListener("focusin", () => showInPreview(page));
  return card;
}

function removeButton(id, name) {
  return button("제거", guarded(async () => {
    requireSaved();
    if (!confirm(`${name} 플러그인을 제거할까요? 파일과 설정이 지워집니다.`)) return;
    accept(await api("DELETE", `/api/admin/plugins/${encodeURIComponent(id)}`));
    loadPreview();
    toast(`${name} 플러그인을 제거했습니다`);
  }), { className: "danger", title: `${name} 제거` });
}

// Installing and removing replace the whole state, which would drop unsaved edits.
function requireSaved() {
  if (isDirty()) throw new Error("바꾼 설정을 먼저 저장하거나 취소하세요");
}

function newer(version, than) {
  const [a, b] = [version, than].map((text) => text.split(".").map(Number));
  if ([...a, ...b].some(Number.isNaN)) return version !== than;
  for (let i = 0; i < Math.max(a.length, b.length); i++) {
    if ((a[i] ?? 0) !== (b[i] ?? 0)) return (a[i] ?? 0) > (b[i] ?? 0);
  }
  return false;
}

// The store's newer version of an installed plugin, if there is one.
function updateFor(id) {
  const current = pluginById(id);
  const offered = store?.find((plugin) => plugin.id === id);
  return current && offered && state.installed.includes(id) && newer(offered.version, current.version) ? offered : null;
}

function installButton(plugin, text) {
  return button(text, guarded(async () => {
    requireSaved();
    toast(`${plugin.name} ${text} 중…`);
    accept(await api("POST", `/api/admin/store/${encodeURIComponent(plugin.id)}`));
    loadPreview();
    toast(`${plugin.name} ${text}를 마쳤습니다`);
  }), { className: "primary", title: `${plugin.name} ${text}` });
}

async function addToBoard(plugin) {
  const page = [{ plugin: plugin.id, widget: plugin.widgets[0].id, settings: {} }];
  draft.pages.push(page);
  render();
  go("pages");
  $("page-list").lastElementChild.scrollIntoView({ block: "center" });
  toast(`${plugin.name} 페이지를 추가했습니다. 저장하면 Pi 화면에 나타납니다`);
  await sendPreview();
  showInPreview(page);
}

async function loadStore(refresh = false) {
  storeStatus = "스토어를 불러오는 중…";
  renderStore();
  try {
    store = await api("GET", `/api/admin/store${refresh ? "?refresh=true" : ""}`);
    storeStatus = "";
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
  if (installed && !current) actions.push(installButton(plugin, "다시 설치"));
  else if (updateFor(plugin.id)) actions.push(installButton(plugin, "업데이트"));
  else if (!current) actions.push(installButton(plugin, "설치"));
  const placed = draft.pages.flat().some((item) => item.plugin === plugin.id);
  if (current && !placed) actions.push(button("화면에 추가", () => addToBoard(current), { title: `${plugin.name} 화면에 추가` }));
  if (installed) actions.push(removeButton(plugin.id, plugin.name));

  const version = current && current.version !== plugin.version ? `${current.version} → ${plugin.version}` : plugin.version;
  const status = installed ? " · 설치됨" : current ? " · 개발 폴더" : "";
  const tile = h("span", { className: "tile", textContent: [...plugin.name][0] });
  tile.setAttribute("aria-hidden", "true");
  return h("li", { className: "app" },
    h("div", { className: "row" }, tile,
      h("div", { className: "grow" }, h("h3", { textContent: plugin.name }), h("p", { className: "hint", textContent: version + status }))),
    ...(plugin.description ? [h("p", { textContent: plugin.description })] : []),
    h("p", { className: "hint", textContent: `위젯: ${plugin.widgets.map((widget) => widget.name).join(", ")}` }),
    ...backendNotice(plugin),
    h("div", { className: "actions" }, ...actions));
}

function renderStore() {
  const query = $("store-search").value.trim().toLowerCase();
  const found = (store ?? []).filter((plugin) =>
    [plugin.id, plugin.name, plugin.description, ...plugin.widgets.map((widget) => widget.name)]
      .some((text) => text.toLowerCase().includes(query)));
  $("store-list").replaceChildren(...found.map(storeCard));
  const empty = store && !found.length ? (query ? "검색 결과가 없습니다" : "아직 올라온 플러그인이 없습니다") : "";
  $("store-status").textContent = storeStatus || empty;
  const updates = state.installed.filter(updateFor).length;
  $("update-count").textContent = updates;
  $("update-count").ariaLabel = `업데이트 ${updates}개`;
  $("update-count").hidden = !updates;
}

const BACKEND_STATUS = {
  stopped: "실행 중이 아님", setup: "설정이 필요합니다", starting: "시작하는 중", running: "실행 중", error: "오류",
};
const BACKEND_INTERVAL = 3000;
let backendTimer;
let backendRun = 0;

function showBackendStatus() {
  for (const line of document.querySelectorAll("[data-backend]")) {
    const { status, error } = state.backends[line.dataset.backend] ?? { status: "stopped" };
    line.textContent = `백엔드: ${BACKEND_STATUS[status]}${error ? `\n${error}` : ""}`;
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
function secretField(plugin, name, spec) {
  const path = `/api/admin/plugins/${encodeURIComponent(plugin.id)}/secrets/${encodeURIComponent(name)}`;
  const box = h("div", { className: "secret" });
  const stored = () => state.secrets[plugin.id]?.includes(name) ?? false;

  const update = (saved) => {
    const others = (state.secrets[plugin.id] ?? []).filter((other) => other !== name);
    state.secrets[plugin.id] = saved ? [...others, name] : others;
    draw();
    watchBackends();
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
function backendNotice({ backend }) {
  if (!backend) return [];
  const text = backend.network ? "Pi에서 프로그램을 실행하고, 인터넷과 내부망에 연결합니다" : "Pi에서 프로그램을 실행합니다. 네트워크는 쓰지 않습니다";
  return [h("p", { className: "hint", textContent: text })];
}

function pluginRow(plugin) {
  const toggle = h("input", { type: "checkbox", checked: !draft.disabled.includes(plugin.id) });
  toggle.onchange = () => {
    draft.disabled = draft.disabled.filter((id) => id !== plugin.id);
    if (!toggle.checked) draft.disabled.push(plugin.id);
    render();
  };
  const removable = state.installed.includes(plugin.id);
  const update = updateFor(plugin.id);
  const row = h("li", {}, h("div", { className: "row" },
    h("label", { className: "row grow" },
      h("span", { className: "grow", textContent: `${plugin.name} ${plugin.version}` }), toggle),
    ...(update ? [installButton(update, "업데이트")] : []),
    ...(removable ? [removeButton(plugin.id, plugin.name)] : [])));
  if (plugin.backend) {
    const line = h("p", { className: "hint" });
    line.dataset.backend = plugin.id;
    row.append(line);
  }
  const fields = [
    ...schemaFields(plugin.settings, draft.plugin_settings[plugin.id]),
    ...Object.entries(plugin.secrets).map(([name, spec]) => secretField(plugin, name, spec)),
  ];
  if (fields.length) row.append(h("div", { className: "plugin-settings" }, ...fields));
  return row;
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
  $("config-error").hidden = !state.config_error;
  $("config-error").textContent = `설정 파일을 읽지 못해 기본 화면을 쓰고 있습니다.\n${state.config_error}`;
  $("screen-fields").replaceChildren(...screenFields());
  $("loop").checked = draft.loop;
  $("page-list").replaceChildren(...draft.pages.map(pageCard));
  $("plugin-list").replaceChildren(
    ...state.plugins.map(pluginRow),
    ...Object.entries(state.plugin_errors).map(([id, error]) =>
      h("li", {}, h("div", { className: "row" }, h("span", { className: "grow", textContent: id }),
        ...(state.installed.includes(id) ? [removeButton(id, id)] : [])),
      h("p", { className: "hint warning", textContent: error }))),
  );
  showBackendStatus();
  watchBackends();
  $("device-list").replaceChildren(...state.devices.map(deviceRow));
  renderStore();
  $("undo").disabled = !state.can_undo;
  changed();
}

// --- Actions -------------------------------------------------------------

$("loop").onchange = () => {
  draft.loop = $("loop").checked;
  changed();
};

$("add-page").onclick = () => {
  draft.pages.push([]);
  render();
};

$("discard").onclick = () => accept(state);

$("save").onclick = guarded(async () => {
  const invalid = $("admin").querySelector(":invalid");
  if (invalid) {
    go(invalid.closest("[data-view]").dataset.view); // The browser can only point at a visible field.
    return invalid.reportValidity();
  }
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
  loadPreview();
  const added = state.plugins.find((plugin) => !before.has(plugin.id));
  toast(added ? `${added.name} 플러그인을 추가했습니다. 페이지 구성에서 위젯을 넣어 보세요` : "플러그인을 업데이트했습니다");
});

$("reload").onclick = guarded(async () => {
  await api("POST", "/api/admin/reload");
  toast("Pi 화면을 새로고침합니다");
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
