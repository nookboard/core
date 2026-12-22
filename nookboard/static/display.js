const root = document.getElementById("pages");

function message(text) {
  const el = document.createElement("p");
  el.className = "message";
  el.textContent = text;
  return el;
}

async function createWidget(item) {
  const label = `${item.plugin}/${item.widget}`;
  if (item.error) return message(`${label}: ${item.error}`);
  try {
    const tag = `nb-${item.plugin}--${item.widget}`;
    if (!customElements.get(tag)) {
      const module = await import(item.module);
      if (!customElements.get(tag)) customElements.define(tag, module.default);
    }
    const el = document.createElement(tag);
    el.settings = item.settings;
    return el;
  } catch (error) {
    console.error(label, error);
    return message(`${label}: failed to load`);
  }
}

async function loadLayout() {
  for (;;) {
    try {
      const response = await fetch("/api/layout");
      if (response.ok) return await response.json();
    } catch {}
    root.replaceChildren(message("서버에 연결하는 중…"));
    await new Promise((resolve) => setTimeout(resolve, 3000));
  }
}

const { pages } = await loadLayout();
const sections = [];
for (const page of pages) {
  const section = document.createElement("section");
  section.className = "page";
  for (const item of page) section.append(await createWidget(item));
  sections.push(section);
}
root.replaceChildren(...(sections.length ? sections : [message("설치된 플러그인이 없습니다")]));
