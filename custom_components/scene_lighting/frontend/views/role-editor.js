// WLED role map editor: one block per role with effect, palette, brightness,
// optional speed and intensity, and an optional RGBW colour.
//
// `roles` is edited in place. With `required`, every role stays on, as the
// default map needs. `onInput` fires on every value change,
// `onStructure` when a role or an optional field is added or removed, so the
// caller redraws.

import { checkbox, colourInput, datalist, rangeInput, textInput } from "../lib/controls.js";
import { field, h } from "../lib/dom.js";
import { ROLES } from "../lib/scene.js";

const ROLE_HELP = {
  featured: "The segment that carries the scene's look.",
  ambient: "Background segments.",
  functional: "Task segments. Fades take 1 s.",
};

const START = { effect: "Solid", palette: "Default", brightness: 128 };

export function roleEditor({ roles, fallback = {}, required = false, effects = [], palettes = [], slots, onInput, onStructure, idPrefix, path }) {
  const effectsId = `${idPrefix}-effects`;
  const palettesId = `${idPrefix}-palettes`;
  return h(
    "div",
    { class: "grid" },
    datalist(effectsId, effects),
    datalist(palettesId, palettes),
    ROLES.map((role) => roleBlock(role, roles, fallback, { required, effectsId, palettesId, slots, onInput, onStructure, path })),
  );
}

function roleBlock(role, roles, fallback, opts) {
  const cfg = roles[role];
  const on = cfg !== undefined;
  const head = h(
    "div",
    { class: "row spread" },
    h("h3", null, role[0].toUpperCase() + role.slice(1)),
    opts.required && on
      ? null
      : checkbox(on, (checked) => {
          if (checked) roles[role] = { ...START, ...(fallback[role] || {}) };
          else delete roles[role];
          opts.onStructure();
        }, "Own config"),
  );
  if (!on) return h("div", { class: "card" }, head, h("p", { class: "muted" }, ROLE_HELP[role], " This map leaves it out, so the role takes the entry in defaults.wled_roles."));
  const at = `${opts.path}.${role}`;
  const slot = (name) => opts.slots?.(`${at}.${name}`);
  const optionalRange = (key, title) => {
    const has = cfg[key] !== undefined && cfg[key] !== null;
    return h(
      "div",
      { class: "field" },
      checkbox(has, (checked) => {
        if (checked) cfg[key] = 128;
        else delete cfg[key];
        opts.onStructure();
      }, title),
      has ? rangeInput({ value: cfg[key], min: 0, max: 255, label: title, onInput: (v) => ((cfg[key] = v), opts.onInput()) }) : null,
      slot(key),
    );
  };
  const hasColour = Array.isArray(cfg.color);
  return h(
    "div",
    { class: "card" },
    head,
    h("p", { class: "muted" }, ROLE_HELP[role]),
    field("Effect", textInput(cfg.effect, (v) => ((cfg.effect = v), opts.onInput()), { list: opts.effectsId }), slot("effect")),
    field("Palette", textInput(cfg.palette, (v) => ((cfg.palette = v), opts.onInput()), { list: opts.palettesId }), slot("palette")),
    field(
      "Brightness (0–255)",
      rangeInput({ value: cfg.brightness, min: 0, max: 255, label: "Brightness", onInput: (v) => ((cfg.brightness = v), opts.onInput()) }),
      h("span", null, h("span", { class: "help" }, "Sent outside the Adaptive mood only."), slot("brightness")),
    ),
    optionalRange("speed", "Speed"),
    optionalRange("intensity", "Intensity"),
    h(
      "div",
      { class: "field" },
      checkbox(hasColour, (checked) => {
        if (checked) cfg.color = [255, 255, 255, 0];
        else delete cfg.color;
        opts.onStructure();
      }, "RGBW colour"),
      hasColour
        ? h(
            "div",
            { class: "stack" },
            colourInput(cfg.color, (rgb) => {
              cfg.color.splice(0, 3, ...rgb);
              opts.onInput();
            }, `${role} colour`),
            field("White channel", rangeInput({ value: cfg.color[3], min: 0, max: 255, label: "White", onInput: (v) => ((cfg.color[3] = v), opts.onInput()) })),
          )
        : null,
      h("span", { class: "help" }, "Sent as rgbw_color outside the Adaptive mood."),
      slot("color"),
    ),
  );
}
