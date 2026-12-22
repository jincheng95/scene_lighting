// Defaults: the catalogue's `defaults` records, one at a time. Lighting
// areas and their live state have their own view.
//
// The forms come from `defaults_help`, which the server sends with the
// catalogue list: a title and summary per record, named sections, and per
// field a path, a control, a label and help text. This file holds no field
// prose. A field the help does not cover lands in an "Other fields" JSON box.
// The server validates every save against the schema.

import { button, toggleSwitch } from "../lib/controls.js";
import { clone, deepEqual } from "../lib/diff.js";
import { errorBox, h, replace } from "../lib/dom.js";
import { Folds } from "../lib/fold.js";
import { areaIcon } from "../lib/icons.js";
import { sampleScene, svgDataUrl } from "../lib/images.js";
import { parseServerError, validateDefaultRoles } from "../lib/scene.js";
import { roleEditor } from "./role-editor.js";

const BOUND_COLUMNS = [
  ["bri_min", "Lowest %"],
  ["bri_max", "Highest %"],
  ["k_min", "Warmest K"],
  ["k_max", "Coolest K"],
];

const getPath = (obj, path) => (path === "" ? obj : path.split(".").reduce((o, k) => (o == null ? undefined : o[k]), obj));

function setPath(obj, path, value) {
  const keys = path.split(".");
  const last = keys.pop();
  let o = obj;
  for (const k of keys) {
    if (o[k] === null || typeof o[k] !== "object") o[k] = {};
    o = o[k];
  }
  o[last] = value;
}

// Top-level keys of a record that no help field reaches.

function uncovered(record, sections) {
  const paths = sections.flatMap((s) => s.fields.map((f) => f.path));
  if (paths.includes("")) return [];
  const tops = new Set(paths.map((p) => p.split(".")[0]));
  return Object.keys(record || {}).filter((k) => !tops.has(k));
}

export class DefaultsView {
  constructor(ctx) {
    this.ctx = ctx;
    this.el = h("div");
    this.key = null;
    this.jsonMode = false;
    this.problems = new Map();
    this.folds = new Folds("defaults");
  }

  isDirty() {
    return this.draft !== undefined && !deepEqual(this.draft, this.original);
  }

  discard() {
    this.draft = clone(this.original);
  }

  get help() {
    return this.data.defaults_help || {};
  }

  async show(params = {}) {
    try {
      this.data = await this.ctx.catalogue();
    } catch (err) {
      replace(this.el, errorBox(this.ctx.errorText(err)));
      return;
    }
    const keys = Object.keys(this.help);
    if (!this.isDirty()) this.select(keys.includes(params.key) ? params.key : keys.includes(this.key) ? this.key : keys[0]);
    this.render();
  }

  select(key) {
    this.key = key;
    this.original = clone(this.data.defaults[key]) ?? null;
    this.draft = clone(this.original);
    this.problems = new Map();
    this.serverError = null;
  }

  render() {
    const spec = this.help[this.key] || { title: this.key, summary: "", sections: [] };
    this.bannerEl = h("div");
    this.saveBtn = button("Save", () => this.save(), "primary");
    const picker = h(
      "div",
      { class: "row" },
      Object.entries(this.help).map(([key, r]) =>
        h(
          "button",
          {
            class: key === this.key ? "btn small primary" : "btn small",
            type: "button",
            "aria-pressed": String(key === this.key),
            onclick: () => {
              if (key === this.key) return;
              if (this.isDirty() && !window.confirm("Discard unsaved changes?")) return;
              this.select(key);
              this.render();
            },
          },
          r.title,
        ),
      ),
    );
    this.folds.reset();
    let body;
    if (this.draft === null) {
      body = spec.blank
        ? h(
            "div",
            null,
            h("p", { class: "muted" }, "Not set yet."),
            button("Start from built-in values", () => ((this.draft = clone(spec.blank)), this.render()), "primary"),
          )
        : h("div", null, h("p", { class: "muted" }, "Not set yet. Paste the record as JSON to create it."), this.jsonBox(null, (v) => (this.draft = v), "record"));
    } else if (this.jsonMode) {
      body = this.jsonBox(this.draft, (v) => (this.draft = v), "record");
    } else {
      body = this.sections(spec);
    }
    replace(
      this.el,
      h("div", { class: "card" }, picker),
      h(
        "div",
        { class: "card" },
        h("div", { class: "row spread" }, h("h2", { class: "grow" }, spec.title), toggleSwitch(this.jsonMode, (v) => ((this.jsonMode = v), this.render()), "Edit as JSON")),
        h("p", null, spec.summary),
        this.draft !== null && !this.jsonMode ? h("div", { class: "row" }, this.folds.controls()) : null,
        this.bannerEl,
        body,
        h(
          "div",
          { class: "row sticky-actions" },
          this.saveBtn,
          button("Revert", () => ((this.draft = clone(this.original)), (this.problems = new Map()), this.render())),
          this.key === "wled_roles" ? null : button("Reset to built-in", () => this.reset(spec.title), "danger"),
        ),
      ),
    );
    this.refresh();
  }

  sections(spec) {
    const out = spec.sections.map((s) =>
      this.folds.section({
        id: `${this.key}:${s.title}`,
        tag: "h3",
        cls: s.advanced ? "advanced" : "",
        byDefault: Boolean(s.advanced),
        header: h("span", { class: "grow" }, s.title),
        body: [s.help ? h("p", { class: "muted" }, s.help) : null, s.fields.map((f) => this.fieldRow(f))],
      }),
    );
    const rest = uncovered(this.draft, spec.sections);
    if (rest.length) {
      out.push(
        this.folds.section({
          id: `${this.key}:other`,
          tag: "h3",
          cls: "advanced",
          byDefault: true,
          header: h("span", { class: "grow" }, "Other fields"),
          body: rest.map((k) => this.fieldRow({ path: k, control: "json", label: k, help: "" })),
        }),
      );
    }
    return out;
  }

  refresh() {
    const roleProblems = this.key === "wled_roles" && this.draft ? validateDefaultRoles(this.draft).map((e) => `${e.path}: ${e.message}`) : [];
    const problems = [...this.problems.values(), ...roleProblems];
    replace(this.bannerEl, errorBox([...problems, this.serverError].filter(Boolean)));
    this.saveBtn.disabled = !this.isDirty() || problems.length > 0 || this.draft === null;
  }

  changed() {
    this.serverError = null;
    this.refresh();
  }

  // One labelled field: its control, help and dotted path for reference.

  fieldRow(f) {
    const at = f.path ? `defaults.${this.key}.${f.path}` : `defaults.${this.key}`;
    const value = getPath(this.draft, f.path);
    const set = (next) => {
      if (f.path === "") this.draft = next;
      else setPath(this.draft, f.path, next);
      this.changed();
    };
    const help = [f.help ? h("span", { class: "help" }, f.help) : null, h("span", { class: "field-path" }, at)];
    if (f.control === "switch") return h("div", { class: "field" }, toggleSwitch(Boolean(value), set, f.label), help);
    return h("div", { class: "field" }, h("span", { class: "field-label" }, f.label), this.control(f, value, set, at), help);
  }

  control(f, value, set, at) {
    switch (f.control) {
      case "roles":
        return roleEditor({
          roles: this.draft,
          required: true,
          effects: [],
          palettes: [],
          onInput: () => this.refresh(),
          onStructure: () => this.render(),
          idPrefix: "default-roles",
          path: at,
        });
      case "number":
        return h("span", { class: "row" }, this.numberInput(value, set, at, f), f.unit ? h("span", { class: "unit" }, f.unit) : null);
      case "select":
        return h(
          "select",
          { "aria-label": f.label, onchange: (ev) => set(ev.target.value) },
          (f.options || []).map((o) => h("option", { value: o.value, selected: o.value === value }, o.title)),
        );
      case "wave_style":
        return this.styleTiles(f, value, set);
      case "text":
      case "entity":
      case "template":
        return h("input", {
          type: "text",
          class: "grow",
          value: value ?? "",
          "aria-label": f.label,
          placeholder: f.control === "entity" ? "domain.object_id" : "",
          oninput: (ev) => set(ev.target.value),
        });
      case "lines":
        return h("textarea", {
          rows: Math.min(12, Math.max(3, (value || []).length + 1)),
          value: (value || []).join("\n"),
          "aria-label": f.label,
          oninput: (ev) => set(ev.target.value.split("\n").map((s) => s.trim()).filter(Boolean)),
        });
      case "map":
        return this.mapEditor(value || (set({}), getPath(this.draft, f.path)), f, at);
      case "bounds":
        return this.boundsEditor(value || (set({}), getPath(this.draft, f.path)), at);
      case "area_bounds":
        return this.areaBoundsEditor(value || (set({}), getPath(this.draft, f.path)), f, at);
      default:
        return this.jsonBox(value ?? null, set, at);
    }
  }

  numberInput(value, set, at, f = {}) {
    return h("input", {
      type: "number",
      step: f.step ?? "any",
      min: f.min,
      max: f.max,
      value: value ?? "",
      "aria-label": f.label || at,
      oninput: (ev) => {
        const n = Number(ev.target.value);
        if (ev.target.value === "" || Number.isNaN(n)) this.problems.set(at, `${at}: expected a number`);
        else if ((f.min !== undefined && n < f.min) || (f.max !== undefined && n > f.max)) this.problems.set(at, `${at}: ${n} is outside ${f.min}-${f.max}`);
        else (this.problems.delete(at), set(n));
        this.refresh();
      },
    });
  }

  // Rebuild a map in place from entries, so key renames keep their order.

  rebuild(map, entries) {
    for (const key of Object.keys(map)) delete map[key];
    for (const [k, v] of entries) map[k] = v;
    this.changed();
  }

  mapEditor(map, f, at) {
    const numeric = f.value === "number";
    const rows = Object.entries(map);
    return h(
      "div",
      { class: "table-wrap" },
      h(
        "table",
        null,
        h("thead", null, h("tr", null, h("th", null, f.key_label || "Key"), h("th", null, f.value_label || "Value"), h("th", null, ""))),
        h(
          "tbody",
          null,
          rows.map(([k, v], i) =>
            h(
              "tr",
              null,
              h(
                "td",
                null,
                h("input", {
                  type: "text",
                  value: k,
                  "aria-label": `${f.key_label || "Key"} ${i + 1}`,
                  oninput: (ev) => this.rebuild(map, Object.entries(map).map(([kk, vv], j) => (j === i ? [ev.target.value, vv] : [kk, vv]))),
                }),
              ),
              h(
                "td",
                null,
                numeric
                  ? this.numberInput(v, (n) => ((map[Object.keys(map)[i]] = n), this.changed()), `${at}.${k}`, { min: f.min, max: f.max, step: 1, label: `${k} value` })
                  : h("input", { type: "text", class: "grow", value: v ?? "", "aria-label": `${k} value`, oninput: (ev) => ((map[Object.keys(map)[i]] = ev.target.value), this.changed()) }),
              ),
              h("td", null, button("Remove", () => (this.rebuild(map, Object.entries(map).filter((_, j) => j !== i)), this.render()), "small")),
            ),
          ),
        ),
      ),
      button("Add row", () => {
        let n = 1;
        while (`new_${n}` in map) n++;
        map[`new_${n}`] = numeric ? 0 : "";
        this.changed();
        this.render();
      }, "small"),
    );
  }

  // Scene to four limits, one table row per scene.

  boundsEditor(map, at) {
    return h(
      "div",
      { class: "table-wrap bounds" },
      h(
        "table",
        null,
        h("thead", null, h("tr", null, h("th", null, "Scene"), BOUND_COLUMNS.map(([, title]) => h("th", null, title)), h("th", null, ""))),
        h(
          "tbody",
          null,
          Object.entries(map).map(([scene, row], i) =>
            h(
              "tr",
              null,
              h(
                "td",
                null,
                h("input", {
                  type: "text",
                  value: scene,
                  "aria-label": `Scene ${i + 1}`,
                  oninput: (ev) => this.rebuild(map, Object.entries(map).map(([k, v], j) => (j === i ? [ev.target.value, v] : [k, v]))),
                }),
              ),
              BOUND_COLUMNS.map(([key, title]) =>
                h("td", null, this.numberInput(row[key], (n) => ((row[key] = n), this.changed()), `${at}.${scene}.${key}`, { min: 0, max: 10000, step: 1, label: `${scene} ${title}` })),
              ),
              h("td", null, button("Remove", () => (this.rebuild(map, Object.entries(map).filter((_, j) => j !== i)), this.render()), "small")),
            ),
          ),
        ),
      ),
      button("Add scene", () => {
        let n = 1;
        while (`Scene ${n}` in map) n++;
        map[`Scene ${n}`] = { bri_min: 0, bri_max: 0, k_min: 0, k_max: 0 };
        this.changed();
        this.render();
      }, "small"),
    );
  }

  // Area to a bounds table.

  areaBoundsEditor(map, f, at) {
    return h(
      "div",
      { class: "stack" },
      Object.entries(map).map(([area, rows], i) =>
        h(
          "div",
          { class: "card" },
          h(
            "div",
            { class: "row" },
            areaIcon({ area_id: area }, this.ctx.hass()),
            h("span", { class: "field-label" }, "Area id"),
            h("input", {
              type: "text",
              value: area,
              "aria-label": `Area ${i + 1}`,
              oninput: (ev) => this.rebuild(map, Object.entries(map).map(([k, v], j) => (j === i ? [ev.target.value, v] : [k, v]))),
            }),
            button("Remove area", () => (this.rebuild(map, Object.entries(map).filter((_, j) => j !== i)), this.render()), "small"),
          ),
          this.boundsEditor(rows, `${at}.${area}`),
        ),
      ),
      button("Add area", () => {
        let n = 1;
        while (`area_${n}` in map) n++;
        map[`area_${n}`] = {};
        this.changed();
        this.render();
      }, "small"),
    );
  }

  // Wave style tiles, each drawn for a sample scene's palette.

  styleTiles(f, value, set) {
    const tiles = (f.options || []).map((o) => {
      const img = h("img", { alt: "", decoding: "async", "data-style": o.value });
      return h(
        "button",
        {
          type: "button",
          class: "style-tile",
          "aria-pressed": String(o.value === value),
          onclick: (ev) => {
            set(o.value);
            for (const b of ev.currentTarget.parentElement.children) b.setAttribute("aria-pressed", String(b === ev.currentTarget));
          },
        },
        h("span", { class: "thumb" }, img),
        h("span", null, o.title),
      );
    });
    const group = h("div", { class: "style-tiles", role: "group", "aria-label": f.label }, tiles);
    this.loadStyleArt(group);
    return group;
  }

  async loadStyleArt(group) {
    if (!this.styleArt) {
      const scene = sampleScene(this.data.scenes);
      this.styleArt = this.ctx.api
        .previewArt(scene, null, "thumb")
        .then((r) => Object.fromEntries(Object.entries(r.svg).map(([s, svg]) => [s, svgDataUrl(svg)])))
        .catch(() => ((this.styleArt = null), {}));
    }
    const art = await this.styleArt;
    for (const img of group.querySelectorAll("img[data-style]")) if (art[img.dataset.style]) img.src = art[img.dataset.style];
  }

  jsonBox(value, set, at = "record") {
    return h("textarea", {
      rows: Math.min(24, Math.max(6, JSON.stringify(value, null, 2)?.split("\n").length ?? 6)),
      value: value === null ? "{}" : JSON.stringify(value, null, 2),
      "aria-label": `${at} as JSON`,
      oninput: (ev) => {
        try {
          set(JSON.parse(ev.target.value));
          this.problems.delete(at);
          this.changed();
        } catch (err) {
          this.problems.set(at, `${at}: ${err.message}`);
          this.refresh();
        }
      },
    });
  }

  async save() {
    const title = this.help[this.key]?.title || this.key;
    try {
      const done = await this.ctx.api.setRecord("defaults", this.key, this.draft);
      this.ctx.invalidate();
      this.data = await this.ctx.catalogue(true);
      this.original = clone(done.record);
      this.draft = clone(done.record);
      this.serverError = null;
      this.ctx.toast(`Saved ${title}`);
      this.render();
    } catch (err) {
      const e = parseServerError(this.ctx.errorText(err));
      this.serverError = e.path ? `${e.path}: ${e.message}` : e.message;
      this.refresh();
    }
  }

  async reset(title) {
    if (!window.confirm(`Reset ${title} to its built-in value? The stored record goes; export first to keep a copy.`)) return;
    try {
      await this.ctx.api.deleteRecord("defaults", this.key);
    } catch (err) {
      this.serverError = this.ctx.errorText(err);
      this.refresh();
      return;
    }
    this.ctx.invalidate();
    this.data = await this.ctx.catalogue(true);
    this.select(this.key);
    this.ctx.toast(`Reset ${title}`);
    this.render();
  }
}
