// Lights: the label editor. One control per label class; every write goes
// through scene_lighting/labels/set, which replaces all labels of the class.
//
// An unset numeric class shows only an Add button. Add reveals the slider at
// the class's start value; nothing is written until the slider is released
// or Save is pressed.
//
// Busy flags, errors, add modes and pending slider writes are keyed per light
// and class. An immediate write cancels the pending slider write of its slot.
// While a slider or number box is in use, a landing write waits to redraw
// until the user lets go.

import { button, rangeInput, toggleSwitch } from "../lib/controls.js";
import { append, debounce, errorBox, h, replace } from "../lib/dom.js";
import { Folds } from "../lib/fold.js";
import { areaIcon, lightIcon } from "../lib/icons.js";
import { STATUS, classesFor, formatValue, groupLights, hasIssue, parseNumber, repairOptions, validateValue, writeSummary } from "../lib/labels.js";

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
    this.adding = new Set();
    this.errors = {};
    this.writers = {};
    this.dragging = null;
    this.redrawLater = false;
    this.areaFolds = new Folds("lights.areas");
    this.groupFolds = new Folds("lights.groups");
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
      h(
        "div",
        { class: "row" },
        toggleSwitch(this.onlyIssues, (v) => ((this.onlyIssues = v), this.renderList()), `Label problems only (${issues})`),
        this.areaFolds.controls(),
      ),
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
    const hass = this.ctx.hass();
    const groups = groupLights(this.data.lights, this.data.areas, this.query, { onlyIssues: this.onlyIssues });
    const filtering = Boolean(this.query.trim()) || this.onlyIssues;
    this.areaFolds.reset();
    replace(
      this.listEl,
      groups.length ? null : h("p", { class: "muted" }, "No light matches."),
      groups.map((g) =>
        this.areaFolds.section({
          id: g.area_id ?? "",
          tag: "h3",
          cls: "fold-group",
          open: filtering,
          header: [areaIcon(g, hass), h("span", { class: "grow" }, g.name), h("span", { class: "muted" }, `${g.lights.length}`)],
          body: h(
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
                  lightIcon(l, hass),
                  h("span", { class: "grow" }, l.name, h("span", { class: "sub" }, l.entity_id)),
                  l.wled ? h("span", { class: "chip primary" }, "WLED") : null,
                  hasIssue(l) ? h("span", { class: "chip warning" }, "labels") : null,
                ),
              ),
            ),
          ),
        }),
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
    const shown = classesFor(this.classes, light, classes);
    const groups = this.data.groups || [...new Set(this.classes.map((m) => m.group))].map((key) => ({ key, title: key }));
    this.groupFolds.reset();
    replace(
      this.detailEl,
      h(
        "div",
        { class: "card" },
        h(
          "div",
          { class: "row spread" },
          lightIcon(light, this.ctx.hass()),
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
          h("span", { class: "chip" }, light.state || "no state"),
        ),
        h("p", { class: "muted" }, "The integration reads these labels on every paint. A change here applies on the next paint, with no restart."),
        h("div", { class: "row" }, this.groupFolds.controls()),
      ),
      problems.length
        ? h(
            "div",
            { class: "banner warning", role: "alert" },
            h("strong", null, "Label problems"),
            h("ul", null, problems.map((m) => h("li", null, problemText(m, classes[m.key], this.data.reasons)))),
          )
        : null,
      groups.map((g) => {
        const items = shown.filter(({ meta }) => meta.group === g.key);
        if (!items.length) return null;
        return this.groupFolds.section({
          id: g.key,
          cls: "card",
          header: h("span", { class: "grow" }, g.title),
          body: items.map(({ meta, note }) => this.control(light, meta, classes[meta.key], note)),
        });
      }),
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
    const slot = slotOf(light, meta.key);
    const busy = this.busy.has(slot);
    const box = h("div", { class: busy ? "class-control busy" : "class-control" });
    const write = (value) => this.write(light, meta, value);
    const title = h("span", { class: "title" }, meta.title);
    const tag = state.status === STATUS.SET && state.labels.length ? h("span", { class: "label-tag" }, state.labels.join(", ")) : null;
    let head;
    let extra = null;

    if (meta.kind === "numeric") {
      const set = state.status === STATUS.SET;
      const adding = !set && state.status === STATUS.UNSET && this.adding.has(slot);
      if (set || adding) {
        const readout = h("span", { class: "readout" }, formatValue(meta, set ? state.value : meta.start));
        const slider = this.slider(light, meta, slot, set ? state.value : meta.start, readout, busy);
        const actions = set
          ? button("Remove", () => write(null), "small", { disabled: busy, "aria-label": `Remove ${meta.title}` })
          : [
              button("Save", () => this.commit(light, meta, slot, parseNumber(slider.number.value)), "small primary", { disabled: busy }),
              button("Cancel", () => (this.adding.delete(slot), this.renderDetail()), "small"),
            ];
        head = [title, readout, set ? tag : null, actions];
        extra = slider;
      } else if (state.status === STATUS.UNSET) {
        head = [title, button("Add", () => (this.adding.add(slot), this.renderDetail()), "small", { disabled: busy, "aria-label": `Add ${meta.title}` })];
      } else {
        head = [title, h("span", { class: "chip warning" }, "ignored")];
      }
    } else if (meta.kind === "toggle") {
      head = [title, tag, toggleSwitch(state.value, (on) => write(on), null, { disabled: busy, "aria-label": meta.title })];
    } else {
      const pick = h(
        "select",
        { disabled: busy, "aria-label": meta.title, onchange: (ev) => write(ev.target.value === "" ? null : ev.target.value) },
        state.status === STATUS.CONFLICT ? h("option", { value: "", selected: true, disabled: true }, "Several") : null,
        h("option", { value: "", selected: state.status === STATUS.UNSET }, "Not set"),
        meta.choices.map((c) => h("option", { value: c.value, selected: state.value === c.value }, c.title)),
      );
      head = [title, tag, pick];
    }

    const issue = state.status === STATUS.INVALID || state.status === STATUS.CONFLICT ? this.repair(light, meta, state) : null;
    return append(box, [
      h("div", { class: "head" }, head),
      h("div", { class: "help" }, meta.explanation, meta.absent ? ` ${meta.absent}` : ""),
      extra,
      note ? h("div", { class: "banner info" }, note) : null,
      issue,
      this.errors[slot] ? h("span", { class: "field-error" }, this.errors[slot]) : null,
    ]);
  }

  // The slider of a set or newly added numeric class. Release writes.

  slider(light, meta, slot, value, readout, busy) {
    const el = rangeInput({
      value,
      min: meta.slider_min,
      max: meta.slider_max,
      step: meta.slider_step,
      numberMin: meta.min,
      numberMax: meta.max,
      disabled: busy,
      label: meta.title,
      onInput: (v) => {
        this.dragging = slot;
        readout.textContent = formatValue(meta, v);
      },
      onCommit: (v) => {
        this.commit(light, meta, slot, v, { debounced: true });
        this.dragEnd();
      },
    });
    el.range.addEventListener("pointerdown", () => (this.dragging = slot));
    el.range.addEventListener("pointerup", () => this.dragging === slot && this.dragEnd());
    return el;
  }

  commit(light, meta, slot, value, { debounced = false } = {}) {
    const problem = validateValue(meta, value);
    if (problem || value === null || Number.isNaN(value)) {
      this.errors[slot] = problem || `${meta.title} takes ${meta.range_text}.`;
      this.dragEnd();
      this.renderDetail();
      return;
    }
    if (!debounced) return this.write(light, meta, value);
    const writer = (this.writers[slot] ||= debounce((v) => this.write(this.light(light.entity_id) || light, meta, v, { pending: true }), WRITE_DELAY));
    writer(value);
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
    );
  }

  // `pending` marks the debounced slider write; any other write first drops
  // the slider write still waiting for its slot.

  async write(light, meta, value, { pending = false } = {}) {
    const slot = slotOf(light, meta.key);
    if (!pending) this.writers[slot]?.cancel();
    delete this.errors[slot];
    this.busy.add(slot);
    this.redraw();
    try {
      const done = await this.ctx.api.setLabel(light.entity_id, meta.key, value);
      const i = this.data.lights.findIndex((l) => l.entity_id === light.entity_id);
      this.data.lights[i] = done.light;
      this.adding.delete(slot);
      this.ctx.toast(`${light.name}: ${writeSummary(done)}`);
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

function problemText(meta, state, reasons) {
  const why = state.status === STATUS.CONFLICT ? meta.conflict : reasons[state.reason] || state.reason;
  return [h("strong", null, meta.title), ` (${state.labels.join(", ")}). ${why}`];
}
