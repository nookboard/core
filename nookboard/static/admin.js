const $ = (id) => document.getElementById(id);

let state; // Last state from the server.
let draft; // { pages, disabled } being edited.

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
      headers: body ? { "Content-Type": "application/json" } : {},
      body: body && JSON.stringify(body),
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
const isDirty = () =>
  JSON.stringify(draft) !== JSON.stringify({ pages: state.pages, disabled: state.disabled });

function accept(next) {
  state = next;
  draft = structuredClone({ pages: state.pages, disabled: state.disabled });
  render();
}

async function load() {
  accept(await api("GET", "/api/admin/state"));
  $("pair").hidden = true;
  $("admin").hidden = false;
}

function changed() {
  $("save-bar").hidden = !isDirty();
}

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
  if (spec.enum) {
    input = h("select", {}, ...spec.enum.map((option) => new Option(option)));
    input.selectedIndex = spec.enum.indexOf(value);
    input.onchange = () => set(spec.enum[input.selectedIndex]);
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
  const required = widget.settings.required ?? [];
  for (const [key, spec] of Object.entries(widget.settings.properties ?? {})) {
    card.append(field(key, spec, required.includes(key), item.settings));
  }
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
  return h("div", { className: "page" },
    h("div", { className: "row" }, h("h3", { className: "grow", textContent: name }), ...orderButtons(draft.pages, index, name)),
    ...page.map((_, i) => widgetCard(page, i)),
    picker);
}

function pluginRow(plugin) {
  const toggle = h("input", { type: "checkbox", checked: !draft.disabled.includes(plugin.id) });
  toggle.onchange = () => {
    draft.disabled = draft.disabled.filter((id) => id !== plugin.id);
    if (!toggle.checked) draft.disabled.push(plugin.id);
    render();
  };
  return h("li", {}, h("label", { className: "row" },
    h("span", { className: "grow", textContent: `${plugin.name} ${plugin.version}` }), toggle));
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
  $("pages").replaceChildren(...draft.pages.map(pageCard));
  $("plugins").replaceChildren(
    ...state.plugins.map(pluginRow),
    ...Object.entries(state.plugin_errors).map(([id, error]) =>
      h("li", {}, id, h("p", { className: "hint warning", textContent: error }))),
  );
  $("devices").replaceChildren(...state.devices.map(deviceRow));
  $("undo").disabled = !state.can_undo;
  changed();
}

// --- Actions -------------------------------------------------------------

$("add-page").onclick = () => {
  draft.pages.push([]);
  render();
};

$("discard").onclick = () => accept(state);

$("save").onclick = guarded(async () => {
  const invalid = $("pages").querySelector(":invalid");
  if (invalid) return invalid.reportValidity();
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

async function start() {
  const code = location.hash.slice(1);
  history.replaceState(null, "", location.pathname); // Keep the code out of the history.
  try {
    await load();
  } catch (error) {
    if (error.status !== 401) return toast(error.message);
    showPairing();
    if (/^\d{6}$/.test(code)) await guarded(() => pair(code))();
  }
}

window.addEventListener("hashchange", start);
start();
