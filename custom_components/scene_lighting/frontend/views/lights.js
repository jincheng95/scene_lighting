// Lights: find a light by what it can do, who makes it and how it is reached,
// then set its area and its paint labels. Groups are edited under Areas.
//
// One control per label class; every write goes through
// scene_lighting/labels/set, which replaces all labels of the class. A floor
// and a ceiling of one level share a slider. A slider at its neutral end
// clears the label. A class with no neutral value shows an Add button, which
// reveals the slider at the class's start value.
//
// Busy flags, errors, add modes and pending slider writes are keyed per light
// and class. An immediate write cancels the pending slider write of its slot.
// While a slider or number box is in use, a landing write waits to redraw
// until the user lets go.

import { button, dualRange, goLink, linkChip, rangeInput, toggleSwitch } from "../lib/controls.js";
import { append, debounce, errorBox, field, h, replace, select } from "../lib/dom.js";
import { Folds } from "../lib/fold.js";
import { areaIcon, icon, lightIcon } from "../lib/icons.js";
import {
  STATUS,
  abilityOptions,
  anyFacet,
  classesFor,
  facetOptions,
  formatValue,
  groupLights,
  hasIssue,
  labelFor,
  noFacets,
  parseNumber,
  repairOptions,
  validateValue,
  whiteLimits,
  whiteRange,
  writeSummary,
} from "../lib/labels.js";

const WRITE_DELAY = 300;

// The single-choice filters: key, title and the text for no choice.

const FILTERS = [
  ["maker", "Maker", "Any maker"],
  ["protocol", "Connection", "Any connection"],
];

// The white sliders: key, title, what a value asks of a light, and the end that asks nothing.

const WHITES = [
  ["warm", "Warmest white", (k) => `${k} K or warmer`, "max"],
  ["cool", "Coolest white", (k) => `${k} K or cooler`, "min"],
];

const slotOf = (light, key) => `${light.entity_id}|${key}`;

export class LightsView {
  constructor(ctx) {
    this.ctx = ctx;
    this.el = h("div");
    this.query = "";
    this.onlyIssues = false;
    this.facets = noFacets();
    this.selected = null;
    this.busy = new Set();
    this.adding = new Set();
    this.errors = {};
    this.writers = {};
    this.dragging = null;
    this.redrawLater = false;
    this.refocus = null;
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
    this.filtersEl = h("div", { class: "filters" });
    this.whitesEl = h("div");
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
      h("div", null, this.filtersEl, this.whitesEl),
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
    this.renderFilters();
    this.renderWhites();
    this.renderList();
    this.renderDetail();
  }

  // Ability chips, maker and connection. A light must have every ability chosen.

  renderFilters() {
    const active = this.el.getRootNode()?.activeElement?.dataset.focus;
    const { lights, abilities = [] } = this.data;
    const set = (patch) => ((this.facets = { ...this.facets, ...patch }), this.renderFilters(), this.renderList());
    const flip = (value) => (this.facets.abilities.includes(value) ? this.facets.abilities.filter((a) => a !== value) : [...this.facets.abilities, value]);
    replace(
      this.filtersEl,
      h(
        "div",
        { class: "filter-chips", role: "group", "aria-label": "Can do all of" },
        abilityOptions(lights, this.facets, abilities).map((o) =>
          h(
            "button",
            {
              class: "chip pick",
              type: "button",
              "aria-pressed": String(o.on),
              "data-focus": `ability|${o.value}`,
              disabled: !o.on && !o.count,
              onclick: () => set({ abilities: flip(o.value) }),
            },
            `${o.title} (${o.count})`,
          ),
        ),
      ),
      FILTERS.map(([key, title, any]) =>
        select([{ value: "", text: any }, ...facetOptions(lights, key, this.facets)], this.facets[key], (value) => set({ [key]: value }), { "aria-label": title }),
      ),
      anyFacet(this.facets) ? button("Clear filters", () => ((this.facets = noFacets()), this.renderFilters(), this.renderWhites(), this.renderList()), "small") : null,
    );
    if (active?.startsWith("ability|")) this.filtersEl.querySelector(`[data-focus="${CSS.escape(active)}"]`)?.focus();
  }

  // The two white sliders. They stay in place while the other filters redraw,
  // so a drag or an arrow key is never cut short.

  renderWhites() {
    const limits = whiteLimits(this.data.lights);
    replace(
      this.whitesEl,
      WHITES.filter(([key]) => limits[key]).map(([key, title, text, rest]) => {
        const { min, max } = limits[key];
        const neutral = limits[key][rest];
        const readout = h("span", { class: "readout" });
        const apply = (value) => {
          const next = value === null || !Number.isFinite(value) || value === neutral ? null : value;
          this.facets[key] = next;
          readout.textContent = next ? text(next) : "Any";
        };
        const slider = rangeInput({
          value: this.facets[key] ?? neutral,
          min,
          max,
          step: 100,
          label: title,
          onInput: (v) => (apply(v), this.renderList()),
          onCommit: (v) => (apply(v), this.renderList(), this.renderFilters()),
        });
        apply(this.facets[key] ?? neutral);
        return h("div", { class: "white-filter" }, h("div", { class: "level-ends" }, h("span", null, title), readout), slider);
      }),
    );
  }

  renderList() {
    const hass = this.ctx.hass();
    const groups = groupLights(this.data.lights, this.data.areas, this.query, { onlyIssues: this.onlyIssues, ...this.facets });
    const filtering = Boolean(this.query.trim()) || this.onlyIssues || anyFacet(this.facets);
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
          aside: g.area_id ? goLink(`Open ${g.name} in Areas`, () => this.ctx.open("areas", { area: g.area_id })) : h("span"),
          tail: h("span", { class: "muted fold-tail" }, `${g.lights.length}`),
          header: [areaIcon(g, hass), h("span", null, g.name)],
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

  // A redraw puts the focus back on the slider it came from, so arrow keys keep
  // working. A busy slider takes no focus, so it waits for the next redraw.

  renderDetail() {
    const active = this.el.getRootNode()?.activeElement;
    const focus = active ? active.dataset.focus : this.refocus;
    this.refocus = null;
    this.drawDetail();
    const el = focus && [...this.detailEl.querySelectorAll("[data-focus]")].find((e) => e.dataset.focus === focus);
    if (el?.disabled) this.refocus = focus;
    else el?.focus();
  }

  drawDetail() {
    const light = this.selected && this.light(this.selected);
    if (!light) {
      replace(this.detailEl, h("div", { class: "card muted" }, "Pick a light to set its area and how scenes paint it."));
      return;
    }
    const classes = light.profile.classes;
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
          [light.maker, light.model, light.protocol, ...this.abilityTitles(light)].filter(Boolean).map((text) => h("span", { class: "chip" }, text)),
          whiteRange(light) ? h("span", { class: "chip" }, whiteRange(light)) : null,
          light.disabled ? h("span", { class: "chip" }, "disabled") : null,
          h("span", { class: "chip" }, light.state || "no state"),
        ),
        this.placeRow(light),
        h("p", { class: "muted" }, "The settings below are stored as labels on the light. A change applies on the next paint, with no restart."),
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
          body: this.controls(light, items, classes),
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

  abilityTitles(light) {
    return (this.data.abilities || []).filter((a) => light.abilities.includes(a.value)).map((a) => a.title);
  }

  // The light's area, and the ways out to its Home Assistant settings.

  placeRow(light) {
    const { areas } = this.data;
    const name = (id) => areas.find((a) => a.area_id === id)?.name;
    const device = light.device_id ? `Same as its device (${name(light.device_area_id) || "no area"})` : "No area";
    const here = areas.find((a) => a.area_id === light.area_id);
    return h(
      "div",
      { class: "row top" },
      field(
        "Area",
        select([{ value: "", text: device }, ...areas.map((a) => ({ value: a.area_id, text: a.name }))], light.own_area_id || "", (id) => this.setArea(light, id || null), { disabled: this.busy.has(slotOf(light, "area")) }),
        "Moves this light only. Its device stays where it is.",
      ),
      h(
        "div",
        { class: "row place-links" },
        here ? linkChip([areaIcon(here, this.ctx.hass()), here.name], () => this.ctx.open("areas", { area: here.area_id })) : null,
        linkChip([icon("mdi:cog"), "Entity settings"], () => this.ctx.entity(light.entity_id, "settings")),
        light.device_id ? linkChip([icon("mdi:devices"), light.device_name || "Device"], () => this.ctx.ha(`/config/devices/device/${light.device_id}`)) : null,
      ),
    );
  }

  async setArea(light, areaId) {
    const slot = slotOf(light, "area");
    this.busy.add(slot);
    try {
      const done = await this.ctx.api.setLightArea(light.entity_id, areaId);
      this.data.lights[this.data.lights.findIndex((l) => l.entity_id === light.entity_id)] = done.light;
      this.ctx.toast(`${light.name} is now in ${this.data.areas.find((a) => a.area_id === done.light.area_id)?.name || "no area"}`);
    } catch (err) {
      this.ctx.toast(this.ctx.errorText(err));
    } finally {
      this.busy.delete(slot);
    }
    this.ctx.lights(true).catch(() => {});
    this.renderList();
    this.redraw();
  }

  // The controls of one section. Two classes that bound one level share a row.

  controls(light, items, classes) {
    const byKey = Object.fromEntries(items.map((item) => [item.meta.key, item]));
    const pairs = (this.data.pairs || []).filter((p) => byKey[p.floor] || byKey[p.ceiling]);
    const paired = new Set(pairs.flatMap((p) => [p.floor, p.ceiling]));
    return [
      pairs.map((p) => this.levels(light, p, byKey, classes)),
      items.filter(({ meta }) => !paired.has(meta.key)).map(({ meta, note }) => this.control(light, meta, classes[meta.key], note)),
    ];
  }

  // One level's row: a slider with a floor thumb and a ceiling thumb. A thumb
  // at its end stop means no label.

  levels(light, pair, byKey, classes) {
    const metaOf = (key) => this.classes.find((m) => m.key === key);
    const sides = { low: metaOf(pair.floor), high: metaOf(pair.ceiling) };
    const valueOf = (meta) => (classes[meta.key].status === STATUS.SET ? classes[meta.key].value : meta.neutral);
    const slots = { low: slotOf(light, pair.floor), high: slotOf(light, pair.ceiling) };
    const busy = this.busy.has(slots.low) || this.busy.has(slots.high);
    const ends = h("div", { class: "level-ends" });
    const readout = (low, high) =>
      replace(
        ends,
        h("span", { class: low === sides.low.neutral ? "unset" : "" }, low === sides.low.neutral ? "No floor" : `Floor ${formatValue(sides.low, low)}`),
        h("span", { class: high === sides.high.neutral ? "unset" : "" }, high === sides.high.neutral ? "No ceiling" : `Ceiling ${formatValue(sides.high, high)}`),
      );
    const [low, high] = [valueOf(sides.low), valueOf(sides.high)];
    readout(low, high);
    const slider = dualRange({
      low,
      high,
      min: sides.low.neutral,
      max: sides.high.neutral,
      highMin: sides.high.min,
      disabled: busy,
      label: pair.title,
      onInput: (a, b) => ((this.dragging = slots.low), readout(a, b)),
      onCommit: (side, value) => (this.commitNeutral(light, sides[side], slots[side], value), this.dragEnd()),
    });
    for (const side of ["low", "high"]) {
      slider[side].dataset.focus = slots[side];
      slider[side].addEventListener("pointerdown", () => (this.dragging = slots.low));
      slider[side].addEventListener("pointerup", () => this.dragging === slots.low && this.dragEnd());
    }
    const notes = [pair.floor, pair.ceiling].map((key) => byKey[key]?.note).filter(Boolean);
    const issues = Object.values(sides).filter((m) => [STATUS.INVALID, STATUS.CONFLICT].includes(classes[m.key].status));
    return h(
      "div",
      { class: busy ? "levels busy" : "levels" },
      icon(pair.icon),
      h("div", { class: "title" }, pair.title),
      h(
        "div",
        { class: "detail" },
        h("div", { class: "help" }, pair.explanation),
        slider,
        ends,
        notes.length ? h("div", { class: "banner info" }, notes[0]) : null,
        issues.map((m) => this.repair(light, m, classes[m.key])),
        Object.values(slots).map((slot) => (this.errors[slot] ? h("span", { class: "field-error" }, this.errors[slot]) : null)),
      ),
    );
  }

  // A slider write, where the neutral value clears the label. A value the
  // light already carries writes nothing.

  commitNeutral(light, meta, slot, value) {
    const next = value === meta.neutral ? null : Math.max(value, meta.min);
    const now = (this.light(light.entity_id) || light).profile.classes[meta.key];
    const label = labelFor(meta, next);
    if (now.labels.length === (label ? 1 : 0) && (!label || now.labels[0] === label)) return this.writers[slot]?.cancel();
    return this.later(light, meta, slot, next);
  }

  later(light, meta, slot, value) {
    const writer = (this.writers[slot] ||= debounce((v) => this.write(this.light(light.entity_id) || light, meta, v, { pending: true }), WRITE_DELAY));
    writer(value);
  }

  control(light, meta, state, note = "") {
    const slot = slotOf(light, meta.key);
    const busy = this.busy.has(slot);
    const box = h("div", { class: busy ? "class-control busy" : "class-control" });
    const write = (value) => this.write(light, meta, value);
    const title = [icon(meta.icon), h("span", { class: "title" }, meta.title)];
    const neutral = meta.neutral !== null && meta.neutral !== undefined;
    const tag = state.status === STATUS.SET && state.labels.length ? h("span", { class: "label-tag" }, state.labels.join(", ")) : null;
    let head;
    let extra = null;

    if (meta.kind === "numeric") {
      const set = state.status === STATUS.SET;
      const adding = !set && state.status === STATUS.UNSET && this.adding.has(slot);
      if (neutral && (set || state.status === STATUS.UNSET)) {
        const value = set ? state.value : meta.neutral;
        const text = (v) => (v === meta.neutral ? "Not set" : formatValue(meta, v));
        const readout = h("span", { class: "readout" }, text(value));
        head = [title, readout, set ? tag : null];
        extra = this.slider(light, meta, slot, value, readout, busy, text);
      } else if (set || adding) {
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

  slider(light, meta, slot, value, readout, busy, text = (v) => formatValue(meta, v)) {
    const neutral = meta.neutral ?? null;
    const ends = [meta.slider_min, meta.slider_max, ...(neutral === null ? [] : [neutral])];
    const el = rangeInput({
      value,
      min: Math.min(...ends),
      max: Math.max(...ends),
      step: meta.slider_step,
      numberMin: neutral === null ? meta.min : Math.min(meta.min, neutral),
      numberMax: meta.max,
      disabled: busy,
      label: meta.title,
      onInput: (v) => {
        this.dragging = slot;
        readout.textContent = text(v);
      },
      onCommit: (v) => {
        this.commit(light, meta, slot, v, { debounced: true });
        this.dragEnd();
      },
    });
    el.range.dataset.focus = slot;
    el.range.addEventListener("pointerdown", () => (this.dragging = slot));
    el.range.addEventListener("pointerup", () => this.dragging === slot && this.dragEnd());
    return el;
  }

  commit(light, meta, slot, value, { debounced = false } = {}) {
    if (meta.neutral !== null && meta.neutral !== undefined && (value === null || value === meta.neutral)) return this.commitNeutral(light, meta, slot, meta.neutral);
    const problem = validateValue(meta, value);
    if (problem || value === null || Number.isNaN(value)) {
      this.errors[slot] = problem || `${meta.title} takes ${meta.range_text}.`;
      this.dragEnd();
      this.renderDetail();
      return;
    }
    if (!debounced) return this.write(light, meta, value);
    return this.later(light, meta, slot, value);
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
