// Defaults: the catalogue's `defaults` records, one at a time. `only` lists
// the entries a page shows, and `except` leaves out those with a page of their own.
// Lighting areas and their live state have their own view.
//
// The forms come from `defaults_help`, which the server sends with the
// catalogue list: a title and summary per record, named sections, and per
// field a path, a control, a label and help text. This file holds no field
// prose. A field the help does not cover lands in an "Other fields" JSON box.
// The server validates every save against the schema.

import { button, toggleSwitch } from "../lib/controls.js";
import { backendOf, helpEntries, liveValue, recordOf, uncovered, visibleSections } from "../lib/defaults.js";
import { clone, deepEqual } from "../lib/diff.js";
import { errorBox, h, replace } from "../lib/dom.js";
import { Folds } from "../lib/fold.js";
import { entityPicker } from "../lib/ha.js";
import { areaIcon } from "../lib/icons.js";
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

export class DefaultsView {
  constructor(ctx, { only = [], except = [] } = {}) {
    this.ctx = ctx;
    this.only = only;
    this.except = except;
    this.el = h("div");
    this.key = null;
    this.jsonMode = false;
    this.problems = new Map();
    this.folds = new Folds(only.length ? `defaults.${only[0]}` : "defaults");
  }

  isDirty() {
    return this.draft !== undefined && !deepEqual(this.draft, this.original);
  }

  discard() {
    this.draft = clone(this.original);
  }

  get help() {
    return helpEntries(this.data.defaults_help || {}, { only: this.only, except: this.except });
  }

  // The `defaults` record the open entry edits.

  get record() {
    return recordOf(this.help, this.key);
  }

  async show(params = {}) {
    try {
      [this.data] = await Promise.all([this.ctx.catalogue(), this.ctx.pickers()]);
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
    this.original = clone(this.data.defaults[this.record]) ?? null;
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
    const whole = !spec.partial;
    const json = whole && this.jsonMode;
    let body;
    if (this.draft === null && !whole) {
      body = h("p", { class: "muted" }, `Not set yet. Fill in ${this.data.defaults_help[this.record].title} under Defaults first.`);
    } else if (this.draft === null) {
      body = spec.blank
        ? h(
            "div",
            null,
            h("p", { class: "muted" }, "Not set yet."),
            button("Start from built-in values", () => ((this.draft = clone(spec.blank)), this.render()), "primary"),
          )
        : h("div", null, h("p", { class: "muted" }, "Not set yet. Paste the record as JSON to create it."), this.jsonBox(null, (v) => (this.draft = v), "record"));
    } else if (json) {
      body = this.jsonBox(this.draft, (v) => (this.draft = v), "record");
    } else {
      body = this.sections(spec);
    }
    replace(
      this.el,
      Object.keys(this.help).length > 1 ? h("div", { class: "card" }, picker) : null,
      h(
        "div",
        { class: "card" },
        h("div", { class: "row spread" }, h("h2", { class: "grow" }, spec.title), whole ? toggleSwitch(this.jsonMode, (v) => ((this.jsonMode = v), this.render()), "Edit as JSON") : null),
        h("p", null, spec.summary),
        this.draft !== null && !json ? h("div", { class: "row" }, this.folds.controls()) : null,
        this.bannerEl,
        body,
        h(
          "div",
          { class: "row sticky-actions" },
          this.saveBtn,
          button("Revert", () => ((this.draft = clone(this.original)), (this.problems = new Map()), this.render())),
          this.key === "wled_roles" || !whole ? null : button("Reset to built-in", () => this.reset(spec.title), "danger"),
        ),
      ),
    );
    this.refresh();
  }

  sections(spec) {
    const out = visibleSections(spec, backendOf(this.data.defaults)).map((s) =>
      this.folds.section({
        id: `${this.key}:${s.title}`,
        tag: "h3",
        cls: s.advanced ? "advanced" : "",
        byDefault: Boolean(s.advanced),
        header: h("span", { class: "grow" }, s.title),
        body: [s.help ? h("p", { class: "muted" }, s.help) : null, s.fields.map((f) => this.fieldRow(f))],
      }),
    );
    const rest = spec.partial ? [] : uncovered(this.draft, this.data.defaults_help, this.record);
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
    const at = f.path ? `defaults.${this.record}.${f.path}` : `defaults.${this.record}`;
    const value = getPath(this.draft, f.path);
    const live = h("div", { class: "live" });
    const showLive = (id) => {
      const now = f.live && liveValue(this.ctx.hass()?.states, id, f.live);
      replace(live, now ? h(now.ok ? "span" : "div", { class: now.ok ? "chip" : "banner warning" }, now.text) : null);
    };
    const set = (next) => {
      if (f.path === "") this.draft = next;
      else setPath(this.draft, f.path, next);
      showLive(next);
      this.changed();
    };
    showLive(value);
    const help = [f.help ? h("span", { class: "help" }, f.help) : null, h("span", { class: "field-path" }, at)];
    if (f.control === "switch") return h("div", { class: "field" }, toggleSwitch(Boolean(value), set, f.label), help);
    return h("div", { class: "field" }, h("span", { class: "field-label" }, f.label), this.control(f, value, set, at), f.live ? live : null, help);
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
      case "entity":
        return entityPicker({ hass: this.ctx.hass(), value, domains: f.domain, label: f.label, onChange: set });
      case "text":
      case "service":
      case "template":
        return h("input", {
          type: "text",
          class: "wide",
          value: value ?? "",
          "aria-label": f.label,
          placeholder: f.control === "service" ? "domain.service" : "",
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

  // A name another row holds is not stored, and the field returns to the stored name on leaving.

  keyEvents(map, i) {
    return {
      oninput: (ev) => {
        const name = ev.target.value;
        const taken = Object.keys(map).some((k, j) => j !== i && k === name);
        ev.target.setCustomValidity(taken ? "Another row has this name" : "");
        if (taken) return void ev.target.reportValidity();
        this.rebuild(map, Object.entries(map).map(([k, v], j) => [j === i ? name : k, v]));
      },
      onblur: (ev) => {
        ev.target.value = Object.keys(map)[i] ?? "";
        ev.target.setCustomValidity("");
      },
    };
  }

  mapEditor(map, f, at) {
    if (f.value === "entity") return this.entityMap(map, f);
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
                  ...this.keyEvents(map, i),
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

  // Name to entity. Each row wraps, so the picker keeps the full width on a phone.

  entityMap(map, f) {
    const rows = Object.entries(map);
    return h(
      "div",
      null,
      rows.map(([k, v], i) =>
        h(
          "div",
          { class: "row entity-row" },
          h("input", {
            type: "text",
            value: k,
            "aria-label": `${f.key_label} ${i + 1}`,
            ...this.keyEvents(map, i),
          }),
          entityPicker({ hass: this.ctx.hass(), value: v, domains: f.domain, label: `${k} ${f.value_label}`, onChange: (id) => ((map[Object.keys(map)[i]] = id), this.changed()) }),
          button("Remove", () => (this.rebuild(map, Object.entries(map).filter((_, j) => j !== i)), this.render()), "small"),
        ),
      ),
      button("Add row", () => {
        let n = 1;
        while (`new_${n}` in map) n++;
        map[`new_${n}`] = "";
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
                  ...this.keyEvents(map, i),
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
              ...this.keyEvents(map, i),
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
      const done = await this.ctx.api.setRecord("defaults", this.record, this.draft);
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
    const all = this.data.defaults_help;
    const shared = Object.keys(all).filter((k) => k !== this.key && recordOf(all, k) === this.record).map((k) => all[k].title);
    const also = shared.length ? ` ${shared.join(" and ")} ${shared.length > 1 ? "go" : "goes"} with it.` : "";
    if (!window.confirm(`Reset ${title} to its built-in value? The stored record goes; export first to keep a copy.${also}`)) return;
    try {
      await this.ctx.api.deleteRecord("defaults", this.record);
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
