// Areas & defaults: the catalogue's `defaults` records. Flat parts get form
// fields; lists of records and deep tables get a JSON box. The server
// validates every save against the schema.

import { button, checkbox } from "../lib/controls.js";
import { clone, deepEqual } from "../lib/diff.js";
import { errorBox, field, h, replace } from "../lib/dom.js";
import { parseServerError, validateDefaultRoles } from "../lib/scene.js";
import { roleEditor } from "./role-editor.js";

const RECORDS = [
  { key: "wled_roles", title: "Default WLED roles", help: "The role map the effects layer uses for every scene without one of its own, and for each role a scene's map leaves out. It needs all three roles and cannot be removed." },
  { key: "lut", title: "SK6812 LUT", help: "Calibration of the warm-white LUT that adaptive paint uses for lut_correction strips." },
  { key: "sleep", title: "Sleep", help: "How the integration treats an area whose active scene is Adaptive:Sleep." },
  { key: "adaptive", title: "Adaptive sources", help: "Where adaptive paint reads the sun position and its brightness and Kelvin bounds. {slug} stands for the area." },
  { key: "pipeline", title: "Pipeline wiring", help: "Helpers the painters read and write, the service each sub-step calls, the verify logger and the decision log size." },
  { key: "areas", title: "Areas", help: "Tracker and Magic Areas group templates, slug aliases, conditional excludes, the Muted rule, Sleep-as-scene areas and scene bounds." },
  { key: "area_state", title: "Area state", help: "Mood and scene helpers per area, the randomizer tables and the scene browser tables." },
];

const FIELD_HELP = {
  keep_dark_lights_dark_on_entry: "A paint that moves a lit area into Sleep lights no dark light (behaviour change A1).",
  enforce_baseline_on_turn_on: "A listed light turned on by hand under Sleep goes to the Sleep baseline (behaviour change A2).",
  lights: "One entity id per line.",
  green_gain: "Gain on the linear green residual, 0.01–10.",
  gamma: "Device gamma, 0.1–10.",
  sun_position_default: "Used when the sun sensor does not parse, from -1 to 1.",
  decision_log_size: "Decisions kept per area, 1–1000.",
  helper_slug_aliases: "Area id to the slug its helpers use.",
  tracker_slug_aliases: "Area id to the slug its tracker uses.",
  group_slug_aliases: "Area id to the slug its Magic Areas groups use.",
};

const isPrimitive = (v) => v === null || ["string", "number", "boolean"].includes(typeof v);
const isFlatMap = (v) => v && typeof v === "object" && !Array.isArray(v) && Object.values(v).every(isPrimitive);
const isPrimitiveList = (v) => Array.isArray(v) && v.every((x) => typeof x === "string");

export class DefaultsView {
  constructor(ctx) {
    this.ctx = ctx;
    this.el = h("div");
    this.key = "wled_roles";
    this.jsonMode = false;
    this.problems = new Map();
  }

  isDirty() {
    return this.draft !== undefined && !deepEqual(this.draft, this.original);
  }

  discard() {
    this.draft = clone(this.original);
  }

  async show(params = {}) {
    try {
      this.data = await this.ctx.catalogue();
    } catch (err) {
      replace(this.el, errorBox(this.ctx.errorText(err)));
      return;
    }
    if (!this.isDirty()) this.select(RECORDS.some((r) => r.key === params.key) ? params.key : this.key);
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
    const spec = RECORDS.find((r) => r.key === this.key);
    this.bannerEl = h("div");
    this.saveBtn = button("Save", () => this.save(), "primary");
    const picker = h(
      "div",
      { class: "row", role: "tablist" },
      RECORDS.map((r) =>
        h(
          "button",
          {
            class: r.key === this.key ? "btn small primary" : "btn small",
            type: "button",
            "aria-pressed": String(r.key === this.key),
            onclick: () => {
              if (r.key === this.key) return;
              if (this.isDirty() && !window.confirm("Discard unsaved changes?")) return;
              this.select(r.key);
              this.render();
            },
          },
          r.title,
        ),
      ),
    );
    let body;
    if (this.draft === null) {
      body = h(
        "div",
        null,
        h("p", { class: "muted" }, `defaults.${this.key} is not set. Paste a record as JSON to create it.`),
        this.jsonBox(null, (v) => (this.draft = v)),
      );
    } else if (this.jsonMode) {
      body = this.jsonBox(this.draft, (v) => (this.draft = v), "record");
    } else if (this.key === "wled_roles") {
      body = roleEditor({
        roles: this.draft,
        required: true,
        effects: [],
        palettes: [],
        onInput: () => this.refresh(),
        onStructure: () => this.render(),
        idPrefix: "default-roles",
        path: "defaults.wled_roles",
      });
    } else {
      body = this.form(this.draft, `defaults.${this.key}`, 0);
    }
    replace(
      this.el,
      h("div", { class: "card" }, picker),
      h(
        "div",
        { class: "card" },
        h("div", { class: "row spread" }, h("h2", null, spec.title), checkbox(this.jsonMode, (v) => ((this.jsonMode = v), this.render()), "Edit as JSON")),
        h("p", { class: "muted" }, spec.help),
        this.bannerEl,
        body,
        h(
          "div",
          { class: "row sticky-actions" },
          this.saveBtn,
          button("Revert", () => ((this.draft = clone(this.original)), (this.problems = new Map()), this.render())),
          this.key === "wled_roles" ? null : button("Reset to built-in", () => this.reset(), "danger"),
        ),
      ),
    );
    this.refresh();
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

  // A form for one object. Flat values get inputs, string lists a textarea,
  // flat maps editable rows, anything deeper a JSON box.

  form(obj, path, depth) {
    return h(
      "div",
      { class: depth ? "stack" : "" },
      Object.entries(obj).map(([k, v]) => {
        const at = `${path}.${k}`;
        const help = FIELD_HELP[k];
        const set = (next) => {
          obj[k] = next;
          this.changed();
        };
        if (typeof v === "boolean") return h("div", { class: "field" }, checkbox(v, set, k), help ? h("span", { class: "help" }, help) : null);
        if (typeof v === "number") {
          return field(
            k,
            h("input", {
              type: "number",
              step: "any",
              value: v,
              oninput: (ev) => {
                const n = Number(ev.target.value);
                if (ev.target.value === "" || Number.isNaN(n)) this.problems.set(at, `${at}: expected a number`);
                else (this.problems.delete(at), set(n));
                this.refresh();
              },
            }),
            help,
          );
        }
        if (typeof v === "string") return field(k, h("input", { type: "text", value: v, class: "grow", oninput: (ev) => set(ev.target.value) }), help);
        if (isPrimitiveList(v)) {
          return field(
            k,
            h("textarea", {
              rows: Math.min(12, Math.max(3, v.length + 1)),
              oninput: (ev) => set(ev.target.value.split("\n").map((s) => s.trim()).filter(Boolean)),
              value: v.join("\n"),
            }),
            help || "One item per line.",
          );
        }
        if (isFlatMap(v)) return this.mapEditor(k, v, at, help);
        if (v && typeof v === "object" && !Array.isArray(v) && depth < 1) {
          return h("fieldset", { class: "card" }, h("legend", null, k), help ? h("p", { class: "muted" }, help) : null, this.form(v, at, depth + 1));
        }
        return field(k, this.jsonBox(v, set, at), help);
      }),
    );
  }

  mapEditor(name, map, at, help) {
    const rows = Object.entries(map);
    const rebuild = (entries) => {
      for (const key of Object.keys(map)) delete map[key];
      for (const [k, v] of entries) map[k] = v;
      this.changed();
    };
    return h(
      "fieldset",
      { class: "card" },
      h("legend", null, name),
      help ? h("p", { class: "muted" }, help) : null,
      rows.map(([k, v], i) =>
        h(
          "div",
          { class: "row field" },
          h("input", {
            type: "text",
            value: k,
            "aria-label": `${name} key`,
            oninput: (ev) => rebuild(Object.entries(map).map(([kk, vv], j) => (j === i ? [ev.target.value, vv] : [kk, vv]))),
          }),
          typeof v === "number"
            ? h("input", { type: "number", step: "any", value: v, "aria-label": `${k} value`, oninput: (ev) => ((map[Object.keys(map)[i]] = Number(ev.target.value)), this.changed()) })
            : h("input", { type: "text", class: "grow", value: v ?? "", "aria-label": `${k} value`, oninput: (ev) => ((map[Object.keys(map)[i]] = ev.target.value), this.changed()) }),
          button("Remove", () => (rebuild(Object.entries(map).filter((_, j) => j !== i)), this.render()), "small"),
        ),
      ),
      button("Add entry", () => {
        let n = 1;
        while (`key_${n}` in map) n++;
        map[`key_${n}`] = "";
        this.changed();
        this.render();
      }, "small"),
      h("span", { class: "help" }, `Path ${at}`),
    );
  }

  jsonBox(value, set, at = "record") {
    const area = h("textarea", {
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
    return area;
  }

  async save() {
    try {
      const done = await this.ctx.api.setRecord("defaults", this.key, this.draft);
      this.ctx.invalidate();
      this.data = await this.ctx.catalogue(true);
      this.original = clone(done.record);
      this.draft = clone(done.record);
      this.serverError = null;
      this.ctx.toast(`Saved defaults.${this.key}`);
      this.render();
    } catch (err) {
      const e = parseServerError(this.ctx.errorText(err));
      this.serverError = e.path ? `${e.path}: ${e.message}` : e.message;
      this.refresh();
    }
  }

  async reset() {
    if (!window.confirm(`Reset defaults.${this.key} to its built-in value? The stored record goes; export first to keep a copy.`)) return;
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
    this.ctx.toast(`Reset defaults.${this.key}`);
    this.render();
  }
}
