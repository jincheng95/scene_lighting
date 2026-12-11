// Reusable form controls built from native inputs.

import { h } from "./dom.js";
import { parseNumber } from "./labels.js";
import { hexToRgb, rgbToHex } from "./scene.js";

// A slider and a number box kept in step. `onInput` fires while dragging or
// typing; `onCommit` fires on release or when the number box loses focus.
// `numberMax: null` leaves the number box open above the slider's reach.

export function rangeInput({ value, min, max, step = 1, numberMin, numberMax, disabled, onInput, onCommit, label }) {
  const num = h("input", {
    type: "number",
    min: numberMin ?? min,
    max: numberMax === undefined ? max : numberMax,
    step: 1,
    value: value ?? "",
    disabled,
    "aria-label": label ? `${label} value` : null,
  });
  const rng = h("input", { type: "range", min, max, step, value: value ?? min, disabled, "aria-label": label || null });
  rng.addEventListener("input", () => {
    num.value = rng.value;
    onInput?.(Number(rng.value));
  });
  rng.addEventListener("change", () => onCommit?.(Number(rng.value)));
  num.addEventListener("input", () => {
    const v = parseNumber(num.value);
    if (Number.isFinite(v)) {
      rng.value = String(v);
      onInput?.(v);
    }
  });
  num.addEventListener("change", () => onCommit?.(parseNumber(num.value)));
  const wrap = h("div", { class: "slider" }, rng, num);
  wrap.number = num;
  wrap.range = rng;
  return wrap;
}

// A colour picker with its hex value beside it.

export function colourInput(rgb, onInput, label) {
  const text = h("code", null, rgbToHex(rgb));
  const pick = h("input", {
    type: "color",
    value: rgbToHex(rgb),
    "aria-label": label || "Colour",
    oninput: (ev) => {
      const next = hexToRgb(ev.target.value);
      if (next) {
        text.textContent = ev.target.value;
        onInput(next);
      }
    },
  });
  return h("span", { class: "row" }, pick, text);
}

export function checkbox(checked, onChange, text, props = {}) {
  return h(
    "label",
    { class: "switch" },
    h("input", { type: "checkbox", checked: !!checked, ...props, onchange: (ev) => onChange(ev.target.checked) }),
    text ? h("span", null, text) : null,
  );
}

// An on/off switch: a native checkbox with the switch role, styled as a track and thumb.

export function toggleSwitch(checked, onChange, text, props = {}) {
  return h(
    "label",
    { class: "switch" },
    h("input", { type: "checkbox", role: "switch", class: "toggle", checked: !!checked, ...props, onchange: (ev) => onChange(ev.target.checked) }),
    text ? h("span", null, text) : null,
  );
}

// A scene image in a box of fixed size. It loads lazily; a missing image
// leaves the empty box, so the row never shifts.

export function sceneThumb(url, big = false) {
  const box = h("span", { class: big ? "thumb big" : "thumb", "aria-hidden": "true" });
  if (!url) {
    box.classList.add("missing");
    return box;
  }
  const img = h("img", { src: url, alt: "", loading: "lazy", decoding: "async" });
  img.addEventListener("error", () => {
    img.remove();
    box.classList.add("missing");
  });
  box.append(img);
  return box;
}

export function textInput(value, onInput, props = {}) {
  return h("input", { type: "text", value: value ?? "", ...props, oninput: (ev) => onInput(ev.target.value) });
}

export function button(text, onclick, kind = "", props = {}) {
  return h("button", { class: `btn ${kind}`.trim(), type: "button", onclick, ...props }, text);
}

export function swatch(rgb, big = false) {
  const el = h("span", { class: big ? "swatch big" : "swatch", title: rgbToHex(rgb) });
  el.style.background = rgbToHex(rgb);
  return el;
}

export function datalist(id, values) {
  return h("datalist", { id }, [...new Set(values)].sort().map((v) => h("option", { value: v })));
}
