// Reusable form controls built from native inputs.

import { h, select } from "./dom.js";
import { icon, svgPath } from "./icons.js";
import { DAYS, MONTHS } from "./areas.js";
import { parseNumber } from "./labels.js";
import { LIMITS, isSet, limitScale, limitText } from "./limits.js";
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

// One slider with a floor thumb and a ceiling thumb. The thumbs never cross.
// `highMin` is the lowest ceiling the class accepts. `onCommit` gets the side
// that moved, "low" or "high", and its value; `onInput` gets both values and the side.

export function dualRange({ low, high, min, max, step = 1, highMin = min, disabled, label, onInput, onCommit }) {
  const thumb = (side, value, text) => h("input", { type: "range", class: side, min, max, step, value, disabled, "aria-label": `${label} ${text}` });
  const lowEl = thumb("low", low, "floor");
  const highEl = thumb("high", high, "ceiling");
  const wrap = h("div", { class: "dual" }, h("span", { class: "dual-track" }), lowEl, highEl);
  const share = (value) => `${((value - min) / (max - min)) * 100}%`;
  const paint = () => {
    wrap.style.setProperty("--low", share(Number(lowEl.value)));
    wrap.style.setProperty("--high", share(Number(highEl.value)));

    // Two thumbs at the top end: the floor must stay reachable.

    lowEl.classList.toggle("front", Number(lowEl.value) > (min + max) / 2);
  };
  lowEl.addEventListener("input", () => {
    if (Number(lowEl.value) > Number(highEl.value)) lowEl.value = highEl.value;
    paint();
    onInput?.(Number(lowEl.value), Number(highEl.value), "low");
  });
  highEl.addEventListener("input", () => {
    const least = Math.max(highMin, Number(lowEl.value));
    if (Number(highEl.value) < least) highEl.value = String(least);
    paint();
    onInput?.(Number(lowEl.value), Number(highEl.value), "high");
  });
  lowEl.addEventListener("change", () => onCommit?.("low", Number(lowEl.value)));
  highEl.addEventListener("change", () => onCommit?.("high", Number(highEl.value)));
  paint();
  wrap.low = lowEl;
  wrap.high = highEl;
  wrap.paint = paint;
  return wrap;
}

// A brightness or colour temperature pair as one slider, with each end in words
// below it. `unset` names what an end without a limit falls back to: that end
// is stored as 0, its thumb rests at the end of the track, and Clear puts it
// there. `texts` replaces the words. Both callbacks get the side and its value.

export function limitRange({ kind, low, high, unset = "", label, texts, disabled, onInput, onCommit }) {
  const spec = LIMITS[kind];
  const scale = limitScale(kind, low, high);
  const values = { low: Number(low) || 0, high: Number(high) || 0 };
  const rest = { low: scale.min, high: scale.max };
  const open = (side) => Boolean(unset) && !isSet(values[side]);
  const at = (side) => (open(side) ? rest[side] : values[side]);
  const name = label ? `${label} ${spec.title.toLowerCase()}` : spec.title;
  const ends = {};
  const slider = dualRange({
    ...scale,
    low: at("low"),
    high: at("high"),
    highMin: spec.highMin,
    disabled,
    label: name,
    onInput: (a, b, side) => {
      values[side] = side === "low" ? a : b;
      draw();
      onInput?.(side, values[side]);
    },
    onCommit: (side, value) => onCommit?.(side, value),
  });
  const draw = () => {
    for (const side of ["low", "high"]) {
      const text = texts ? texts[side](values[side]) : limitText(kind, side, values[side], unset);
      slider[side].classList.toggle("unset", open(side));
      slider[side].setAttribute("aria-valuetext", text);
      ends[side].text.textContent = text;
      ends[side].el.classList.toggle("unset", open(side));
      if (ends[side].clear) ends[side].clear.hidden = open(side);
    }
  };
  for (const side of ["low", "high"]) {
    const text = h("span");
    const clear = unset && !disabled
      ? h("button", {
          class: "limit-clear",
          type: "button",
          "aria-label": `Clear ${name} ${spec.ends[side === "low" ? 0 : 1].toLowerCase()}`,
          onclick: () => {
            values[side] = 0;
            slider[side].value = String(rest[side]);
            slider.paint();
            draw();
            slider[side].focus();
            onInput?.(side, 0);
            onCommit?.(side, 0);
          },
        }, "Clear")
      : null;
    ends[side] = { text, clear, el: h("span", { class: "limit-end" }, text, clear) };
  }
  draw();
  return h("div", { class: "limit" }, slider, h("div", { class: "level-ends" }, ends.low.el, ends.high.el));
}

// A month and a day, for a date that comes back every year. `value` is MM-DD
// or empty; `onChange` gets the same. While one half is unset it gets that half
// alone, such as "10-", which no date check accepts.

export function monthDay(value, onChange, label) {
  let [month, day] = value ? value.split("-") : ["", ""];
  const wrap = h("span", { class: "month-day", role: "group", "aria-label": label });
  const changed = () => onChange(month || day ? `${month}-${day}` : "");
  const draw = () => {
    const last = DAYS[Number(month) - 1] || 31;
    if (day && Number(day) > last) day = String(last);
    wrap.replaceChildren(
      select([{ value: "", text: "Month" }, ...MONTHS.map((text, i) => ({ value: String(i + 1).padStart(2, "0"), text }))], month, (v) => ((month = v), draw(), changed()), { "aria-label": `${label} month` }),
      select([{ value: "", text: "Day" }, ...Array.from({ length: last }, (_, i) => ({ value: String(i + 1).padStart(2, "0"), text: String(i + 1) }))], day, (v) => ((day = v), changed()), { "aria-label": `${label} day` }),
    );
  };
  draw();
  return wrap;
}

// mdi:chevron-right
const CHEVRON_RIGHT = "M8.59,16.58L13.17,12L8.59,7.41L10,6L16,12L10,18L8.59,16.58Z";
const chevron = () => h("span", { class: "go" }, svgPath(CHEVRON_RIGHT));

// A chip that opens something, marked by a chevron. Inside a `summary` it does not toggle it.

export function linkChip(content, onclick, { kind = "", ...props } = {}) {
  return h("button", { class: `chip link ${kind}`.trim(), type: "button", ...props, onclick: (ev) => (ev.preventDefault(), ev.stopPropagation(), onclick()) }, content, chevron());
}

// A bare chevron beside the name of what it opens. `label` says where it goes.

export function goLink(label, onclick) {
  return h("button", { class: "go-link", type: "button", "aria-label": label, title: label, onclick: (ev) => (ev.preventDefault(), ev.stopPropagation(), onclick()) }, chevron());
}

// A small text button with an icon.

export function iconButton(name, text, onclick, kind = "", props = {}) {
  return button([icon(name), text], onclick, `small with-icon ${kind}`.trim(), props);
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
