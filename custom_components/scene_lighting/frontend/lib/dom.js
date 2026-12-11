// Small DOM helpers. Views build plain elements with `h` and redraw by
// replacing their own children.

const PROPS = new Set(["value", "checked", "disabled", "selected", "min", "max", "step", "open", "indeterminate", "multiple", "readOnly", "hidden"]);

export function h(tag, props, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") el.className = value;
    else if (key.startsWith("on") && typeof value === "function") el.addEventListener(key.slice(2), value);
    else if (PROPS.has(key)) el[key] = value;
    else el.setAttribute(key, value === true ? "" : String(value));
  }
  append(el, children);
  return el;
}

export function append(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : String(child));
  }
  return el;
}

export function replace(el, ...children) {
  el.replaceChildren();
  return append(el, children);
}

export function debounce(fn, ms) {
  let timer = null;
  const run = (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
  run.cancel = () => clearTimeout(timer);
  return run;
}

export function fire(el, type, detail) {
  el.dispatchEvent(new CustomEvent(type, { detail, bubbles: true, composed: true }));
}

export function option(value, text, selected) {
  return h("option", { value, selected: selected === true }, text ?? value);
}

export function select(values, current, onchange, props = {}) {
  return h(
    "select",
    { ...props, onchange: (ev) => onchange(ev.target.value) },
    values.map((v) => (typeof v === "object" ? option(v.value, v.text, v.value === current) : option(v, v, v === current))),
  );
}

export function field(label, control, help) {
  return h("label", { class: "field" }, h("span", { class: "field-label" }, label), control, help ? h("span", { class: "help" }, help) : null);
}

export function code(text) {
  return h("code", null, text);
}

export function errorBox(messages) {
  const list = (Array.isArray(messages) ? messages : [messages]).filter(Boolean);
  if (!list.length) return null;
  return h("div", { class: "banner error", role: "alert" }, list.length === 1 ? list[0] : h("ul", null, list.map((m) => h("li", null, m))));
}

export function download(name, text) {
  const url = URL.createObjectURL(new Blob([text], { type: "text/yaml" }));
  const a = h("a", { href: url, download: name });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
