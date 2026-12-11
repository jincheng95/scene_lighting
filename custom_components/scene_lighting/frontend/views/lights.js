// Lights: the label editor. One control per label class; every write goes
// through scene_lighting/labels/set, which replaces all labels of the class.
//
// Busy flags, errors and pending slider writes are keyed per light and class.
// An immediate write cancels the pending slider write of its slot. While a
// slider or number box is in use, a landing write waits to redraw until the
// user lets go.

import { button, checkbox, rangeInput } from "../lib/controls.js";
import { append, debounce, errorBox, h, replace } from "../lib/dom.js";
import { STATUS, classesFor, describeWrite, formatValue, groupLights, hasIssue, labelFor, repairOptions, validateValue } from "../lib/labels.js";

const KIND_ORDER = [
  { kind: "numeric", title: "Paint levels", help: "Value labels. A light carries at most one label of each class; two or more make the class ineffective." },
  { kind: "enum", title: "Kind", help: "One label from each set." },
  { kind: "toggle", title: "Flags", help: "Labels that are either present or absent." },
];

const WRITE_DELAY = 300;

const slotOf = (light, key) => `${light.entity_id}|${key}`;

export class LightsView {
  constructor(ctx) {
    this.ctx = ctx;
    this.el = h("div");
    this.query = "";
    this.onlyIssues = false;
    this.selected = null;
    this.busy = new Set();
    this.errors = {};
    this.writers = {};
    this.dragging = null;
    this.redrawLater = false;
  }

  // Redraw the detail pane now, or once the active slider lets go.

  redraw() {
    if (this.dragging) this.redrawLater = true;
    else this.renderDetail();
  }

  dragEnd() {
    this.dragging = null;
    if (this.redrawLater) {
      this.redrawLater = false;
      this.renderDetail();
    }
  }

  async show(params = {}) {
    if (params.entity_id) this.selected = params.entity_id;
    if (!this.data) replace(this.el, h("div", { class: "loading" }, "Loading lights…"));
    try {
      this.data = await this.ctx.lights(true);
    } catch (err) {
      replace(this.el, errorBox(this.ctx.errorText(err)));
      return;
    }
    this.classes = this.data.classes;
    this.render();
  }

  narrowChanged() {
    if (this.data) this.render();
  }

  narrow() {
    return Boolean(this.el.getRootNode()?.host?.hasAttribute?.("narrow"));
  }

  light(entityId) {
    return this.data.lights.find((l) => l.entity_id === entityId);
  }

  render() {
    this.listEl = h("div");
    this.detailEl = h("div");
    const search = h("input", {
      type: "search",
      placeholder: "Search name, entity id or label",
      value: this.query,
      class: "grow",
      "aria-label": "Search lights",
      oninput: (ev) => ((this.query = ev.target.value), this.renderList()),
    });
    const issues = this.data.lights.filter(hasIssue).length;
    const listCard = h(
      "div",
      { class: "card" },
      h("div", { class: "row" }, search),
      h("div", { class: "row" }, checkbox(this.onlyIssues, (v) => ((this.onlyIssues = v), this.renderList()), `Only lights with label problems (${issues})`)),
      this.listEl,
    );
    const narrow = this.narrow();
    if (narrow && this.selected) replace(this.el, this.detailEl);
    else if (narrow) replace(this.el, listCard);
    else replace(this.el, h("div", { class: "split" }, listCard, this.detailEl));
    this.renderList();
    this.renderDetail();
  }

  renderList() {
    const groups = groupLights(this.data.lights, this.data.areas, this.query, { onlyIssues: this.onlyIssues });
    replace(
      this.listEl,
      groups.length ? null : h("p", { class: "muted" }, "No light matches."),
      groups.map((g) =>
        h(
          "div",
          null,
          h("div", { class: "group-title" }, g.name),
          h(
            "ul",
            { class: "list" },
            g.lights.map((l) =>
              h(
                "li",
                null,
                h(
                  "button",
                  {
                    class: "list-item",
                    type: "button",
                    "aria-current": String(l.entity_id === this.selected),
                    onclick: () => ((this.selected = l.entity_id), this.render()),
                  },
                  h("span", { class: "grow" }, l.name, h("span", { class: "sub" }, l.entity_id)),
                  l.wled ? h("span", { class: "chip primary" }, "WLED") : null,
                  hasIssue(l) ? h("span", { class: "chip warning" }, "labels") : null,
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }

  renderDetail() {
    const light = this.selected && this.light(this.selected);
    if (!light) {
      replace(this.detailEl, h("div", { class: "card muted" }, "Pick a light to edit its labels."));
      return;
    }
    const classes = light.profile.classes;
    const area = this.data.areas.find((a) => a.area_id === light.area_id);
    const problems = this.classes.filter((m) => [STATUS.INVALID, STATUS.CONFLICT].includes(classes[m.key]?.status));
    const known = new Set(this.classes.flatMap((m) => classes[m.key]?.labels || []));
    const other = light.labels.filter((l) => !known.has(l));
    replace(
      this.detailEl,
      h(
        "div",
        { class: "card" },
        h(
          "div",
          { class: "row spread" },
          h("h2", { class: "grow" }, light.name),
          this.narrow() ? button("Back", () => ((this.selected = null), this.render()), "small") : null,
        ),
        h(
          "div",
          { class: "row" },
          h("code", null, light.entity_id),
          h("span", { class: "chip" }, area ? area.name : "No area"),
          h("span", { class: light.wled ? "chip primary" : "chip" }, light.platform),
          light.group ? h("span", { class: "chip" }, "group") : null,
          light.disabled ? h("span", { class: "chip" }, "disabled") : null,
          light.state ? h("span", { class: "chip" }, light.state) : h("span", { class: "chip" }, "no state"),
          light.profile.supported_color_modes.length ? h("span", { class: "muted" }, `modes ${light.profile.supported_color_modes.join(", ")}`) : null,
        ),
        h("p", { class: "muted" }, "The integration reads these labels on every paint. A change here applies on the next paint, with no restart."),
      ),
      problems.length
        ? h(
            "div",
            { class: "banner warning", role: "alert" },
            h("strong", null, "Label problems on this light"),
            h("ul", null, problems.map((m) => h("li", null, problemText(m, classes[m.key], this.data.reasons)))),
            h("span", null, "Each class below offers a one-click repair."),
          )
        : null,
      KIND_ORDER.map(({ kind, title, help }) =>
        h(
          "div",
          { class: "card" },
          h("h2", null, title),
          h("p", { class: "muted" }, help),
          classesFor(this.classes, light, classes)
            .filter(({ meta }) => meta.kind === kind)
            .map(({ meta, note }) => this.control(light, meta, classes[meta.key], note)),
        ),
      ),
      h(
        "div",
        { class: "card" },
        h("h2", null, "Other labels"),
        other.length ? h("div", { class: "row" }, other.map((l) => h("span", { class: "chip" }, l))) : h("p", { class: "muted" }, "None."),
        h("p", { class: "muted" }, "Writes here never touch these."),
      ),
    );
  }

  control(light, meta, state, note = "") {
    const key = meta.key;
    const slot = slotOf(light, key);
    const busy = this.busy.has(slot);
    const box = h("div", { class: busy ? "class-control busy" : "class-control" });
    const readout = h("span", { class: "readout" }, formatValue(meta, state.value));
    const mechanism = h("div", { class: "mechanism muted" });
    const set = state.status === STATUS.SET;
    const start = meta.kind === "numeric" && set ? state.value : midpoint(meta);

    // The mechanism line keeps the label visible: what the light carries now,
    // and what the pending setting writes.

    const setMechanism = (value) => {
      let next = "";
      if (value !== undefined) next = `On release this ${describeWrite(meta, state, value)}.`;
      else if (meta.kind === "numeric" && !set) next = `Ticking Set writes label ${labelFor(meta, start)}.`;
      else if (meta.kind === "toggle") next = state.value ? `Turning it off removes ${meta.label}.` : `Turning it on writes label ${meta.label}.`;
      replace(mechanism, labelsLine(state), next ? ` ${next}` : "");
    };
    setMechanism(undefined);

    const write = (value) => this.write(light, meta, value);
    let input;
    if (meta.kind === "numeric") {
      const writer = (this.writers[slot] ||= debounce((v) => this.write(this.light(light.entity_id) || light, meta, v, { pending: true }), WRITE_DELAY));
      const slider = rangeInput({
        value: start,
        min: meta.slider_min,
        max: meta.slider_max,
        step: meta.slider_step,
        numberMin: meta.min,
        numberMax: meta.max,
        disabled: !set || busy,
        label: meta.title,
        onInput: (v) => {
          this.dragging = slot;
          readout.textContent = formatValue(meta, v);
          setMechanism(v);
        },
        onCommit: (v) => {
          const problem = validateValue(meta, v);
          if (problem || v === null || Number.isNaN(v)) {
            this.errors[slot] = problem || `${meta.title} takes ${meta.range_text}.`;
            this.dragEnd();
            this.renderDetail();
            return;
          }
          writer(v);
          this.dragEnd();
        },
      });
      slider.range.addEventListener("pointerdown", () => (this.dragging = slot));
      slider.range.addEventListener("pointerup", () => this.dragging === slot && this.dragEnd());
      const toggle = checkbox(set, (on) => (on ? write(start) : write(null)), "Set", { disabled: busy, "aria-label": `Set ${meta.title}` });
      input = [h("div", { class: "head" }, h("span", { class: "title" }, meta.title), readout, toggle), slider];
    } else if (meta.kind === "toggle") {
      input = [h("div", { class: "head" }, h("span", { class: "title" }, meta.title), checkbox(state.value, (checked) => write(checked), onOff(state.value), { disabled: busy, "aria-label": meta.title }))];
    } else {
      const pick = h(
        "select",
        { disabled: busy, "aria-label": meta.title, onchange: (ev) => write(ev.target.value === "" ? null : ev.target.value) },
        state.status === STATUS.CONFLICT ? h("option", { value: "", selected: true, disabled: true }, "Several (conflict)") : null,
        h("option", { value: "", selected: state.status === STATUS.UNSET }, "Not set"),
        meta.choices.map((c) => h("option", { value: c.value, selected: state.value === c.value }, `${c.title} (${c.value})`)),
      );
      input = [h("div", { class: "head" }, h("span", { class: "title" }, meta.title), pick)];
    }

    const issue = state.status === STATUS.INVALID || state.status === STATUS.CONFLICT ? this.repair(light, meta, state) : null;
    return append(box, [
      input,
      h("div", { class: "help" }, meta.explanation, " ", h("em", null, `Without a label: ${meta.absent}`)),
      note ? h("div", { class: "banner info" }, note) : null,
      mechanism,
      issue,
      this.errors[slot] ? h("span", { class: "field-error" }, this.errors[slot]) : null,
    ]);
  }

  repair(light, meta, state) {
    const choices = repairOptions(meta, state);
    const pick = h(
      "select",
      { "aria-label": `Repair ${meta.title}` },
      choices.map((c, i) => h("option", { value: String(i), selected: i === 0 }, c.text)),
    );
    const text = state.status === STATUS.CONFLICT ? meta.conflict : this.data.reasons[state.reason] || state.reason;
    return h(
      "div",
      { class: "banner warning" },
      h("div", null, text),
      h("div", { class: "row" }, pick, button("Repair", () => this.write(light, meta, choices[Number(pick.value) || 0].value), "small primary")),
      h("span", { class: "help" }, "Repair replaces every label of this class on the light with the one you keep."),
    );
  }

  // `pending` marks the debounced slider write; any other write first drops
  // the slider write still waiting for its slot.

  async write(light, meta, value, { pending = false } = {}) {
    const key = meta.key;
    const slot = slotOf(light, key);
    if (!pending) this.writers[slot]?.cancel();
    delete this.errors[slot];
    this.busy.add(slot);
    this.redraw();
    try {
      const done = await this.ctx.api.setLabel(light.entity_id, key, value);
      const i = this.data.lights.findIndex((l) => l.entity_id === light.entity_id);
      this.data.lights[i] = done.light;
      const what = done.added ? `wrote ${done.added}` : "cleared";
      const removed = done.removed.length ? `, removed ${done.removed.join(", ")}` : "";
      const created = done.created ? " (new label)" : "";
      this.ctx.toast(`${light.name}: ${what}${created}${removed}`);
    } catch (err) {
      this.errors[slot] = this.ctx.errorText(err);
    } finally {
      this.busy.delete(slot);
    }
    this.ctx.lights(true).catch(() => {});
    this.renderList();
    this.redraw();
  }
}

function onOff(value) {
  return value ? "On" : "Off";
}

function midpoint(meta) {
  if (meta.kind !== "numeric") return null;
  const step = meta.slider_step || 1;
  return Math.round((meta.slider_min + meta.slider_max) / 2 / step) * step;
}

function labelsLine(state) {
  if (!state.labels.length) return h("span", null, "No label on the light.");
  return h("span", null, "Labels on the light: ", state.labels.map((l, i) => [i ? ", " : "", h("code", null, l)]));
}

function problemText(meta, state, reasons) {
  if (state.status === STATUS.CONFLICT) return [h("strong", null, meta.title), `: ${state.labels.join(", ")}. ${meta.conflict}`];
  return [h("strong", null, meta.title), `: ${state.labels.join(", ")}. ${reasons[state.reason] || state.reason}`];
}
