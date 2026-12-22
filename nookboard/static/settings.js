// Settings of the device itself. They work without a network, which is when they are needed most.
import { button, element } from "./dom.js";
import { createKeyboard } from "./keyboard.js";

const IDLE_MS = 120_000;
const ROW_PX = 52; // Same as in display.css.
const HEADER_PX = 56;
const panel = document.getElementById("settings");
let screen = 0; // Grows with every screen, so a late answer cannot replace a newer one.
let busy = false;
let idle = null;

async function api(path, body) {
  const options = body && {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  };
  const response = await fetch(`/api/device/${path}`, options).catch(() => null);
  if (!response) throw new Error("서버에 연결할 수 없습니다");
  if (response.status === 204) return null;
  const answer = await response.json().catch(() => null);
  if (!response.ok) throw new Error(typeof answer?.detail === "string" ? answer.detail : "요청을 처리하지 못했습니다");
  return answer;
}

function stayOpen() {
  clearTimeout(idle);
  idle = setTimeout(() => (busy ? stayOpen() : closeSettings()), IDLE_MS);
}

function show(title, back, tools, ...content) {
  const header = element("header");
  if (back) header.append(button(back === closeSettings ? "닫기" : "뒤로", back));
  header.append(element("h1", "", title), ...tools);
  panel.replaceChildren(header, ...content);
  panel.hidden = false;
  stayOpen();
  return ++screen;
}

function message(text) {
  return element("p", "note", text);
}

export function settingsOpen() {
  return !panel.hidden;
}

function closeSettings() {
  screen++;
  clearTimeout(idle);
  panel.hidden = true;
  panel.replaceChildren(); // Leaves no typed password behind.
}

export function openSettings() {
  const status = element("dl");
  const fill = (rows) => status.replaceChildren(
    ...rows.flatMap(([name, value]) => [element("dt", "", name), element("dd", "", value)]),
  );
  fill([["상태", "확인 중…"]]);
  const actions = element("div", "actions");
  actions.append(
    button("와이파이", () => showNetworks()),
    button("앱 재시작", () => confirmAction("앱 재시작", "Nookboard를 다시 시작할까요?", "restart")),
    button("기기 재부팅", () => confirmAction("기기 재부팅", "기기를 재부팅할까요? 1분 정도 걸립니다.", "reboot")),
  );
  const shown = show("기기 설정", closeSettings, [], status, actions);
  Promise.all([api("status"), api("networks").catch(() => [])]).then(([device, networks]) => {
    if (shown !== screen) return;
    fill([
      ["와이파이", networks.find((n) => n.active)?.ssid ?? "연결 안 됨"],
      ["인터넷", device.internet ? "연결됨" : "연결 안 됨"],
      ["주소", device.address ?? "없음"],
      ["기기 이름", device.name],
    ]);
  }).catch((error) => shown === screen && fill([["상태", error.message]]));
}

function confirmAction(title, question, path) {
  const actions = element("div", "actions");
  actions.append(button("취소", openSettings), button(title, async () => {
    busy = true;
    const shown = show(title, null, [], message("다시 시작하는 중…"));
    try {
      await api(path, {});
      // The page reloads by itself once the server is back.
      setTimeout(() => {
        busy = false;
        if (shown === screen) closeSettings();
      }, 60_000);
    } catch (error) {
      busy = false;
      show(title, openSettings, [], message(error.message));
    }
  }));
  show(title, openSettings, [], message(question), actions);
}

function signalBars(signal) {
  const bars = element("span", "bars");
  for (let i = 0; i < 4; i++) bars.append(element("i", signal > i * 25 ? "on" : ""));
  return bars;
}

// The touchscreen may act as a mouse, which cannot drag a list, so the list has pages.
async function showNetworks() {
  const list = element("div", "networks");
  const previous = button("▲", () => turn(-1));
  const next = button("▼", () => turn(1));
  const refresh = button("↻", () => load(true));
  const shown = show("와이파이", openSettings, [refresh, previous, next], list);
  let networks = null;
  let page = 0;

  function turn(step) {
    const size = Math.max(1, Math.floor((panel.clientHeight - HEADER_PX) / ROW_PX));
    const last = Math.max(0, Math.ceil(networks.length / size) - 1);
    page = Math.min(Math.max(page + step, 0), last);
    previous.disabled = page === 0;
    next.disabled = page === last;
    list.replaceChildren(...networks.slice(page * size, (page + 1) * size).map((network) => {
      const row = button("", () => showNetwork(network));
      const state = network.active ? "연결됨" : network.saved ? "저장됨" : network.secured ? "" : "비밀번호 없음";
      row.append(element("span", "ssid", network.ssid), element("small", "", state), signalBars(network.signal));
      return row;
    }));
    if (!networks.length) list.append(message("주변에 와이파이가 없습니다"));
  }

  async function load(rescan) {
    refresh.disabled = true;
    try {
      const found = await api(`networks?rescan=${rescan}`);
      if (shown !== screen) return;
      networks = found;
      turn(0);
    } catch (error) {
      if (shown === screen && !networks) list.replaceChildren(message(error.message));
    }
    refresh.disabled = false;
  }

  previous.disabled = next.disabled = true;
  list.append(message("찾는 중…"));
  await load(false); // What is already known shows at once; a scan takes a few seconds.
  if (shown === screen) await load(true);
}

function showNetwork(network) {
  if (!network.supported) {
    show(network.ssid, showNetworks, [], message("이 와이파이의 보안 방식은 지원하지 않습니다"));
    return;
  }
  if (network.secured && !network.saved) return showPassword(network);
  const actions = element("div", "actions");
  if (!network.active) actions.append(button("연결", () => connect(network)));
  if (network.secured) actions.append(button("비밀번호 변경", () => showPassword(network)));
  if (network.saved && !network.active) {
    actions.append(button("저장 삭제", async () => {
      try {
        await api("forget", { ssid: network.ssid });
        showNetworks();
      } catch (error) {
        show(network.ssid, showNetworks, [], message(error.message));
      }
    }));
  }
  const state = network.active ? "연결되어 있습니다" : network.saved ? "저장된 와이파이입니다" : "비밀번호가 없는 와이파이입니다";
  show(network.ssid, showNetworks, [], message(state), actions);
}

function showPassword(network, error, typed = "") {
  const input = element("input");
  input.type = "password";
  input.maxLength = 64;
  input.placeholder = "비밀번호 (8자 이상)";
  input.autocomplete = "off";
  input.value = typed;
  const join = button("연결", () => connect(network, input.value));
  const reveal = button("보기", () => {
    input.type = input.type === "password" ? "text" : "password";
    reveal.textContent = input.type === "password" ? "보기" : "숨김";
  });
  join.disabled = typed.length < 8;
  input.addEventListener("input", () => {
    join.disabled = input.value.length < 8;
    stayOpen();
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !join.disabled) join.click();
  });
  const line = element("div", "password");
  line.append(input, reveal);
  show(network.ssid, showNetworks, [join], line, element("p", "error", error), createKeyboard(input));
  input.focus();
}

async function connect(network, password) {
  busy = true;
  const shown = show(network.ssid, null, [], message("연결하는 중… 1분 넘게 걸릴 수 있습니다"));
  let failure = null;
  try {
    await api("connect", { ssid: network.ssid, password });
  } catch (error) {
    failure = error.message;
  }
  busy = false;
  if (shown !== screen) return;
  if (!failure) openSettings();
  else if (network.secured) showPassword(network, failure, password);
  else show(network.ssid, showNetworks, [], message(failure));
}

panel.addEventListener("pointerdown", stayOpen);
