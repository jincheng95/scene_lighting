// Lighting area dialog: add an area or edit one's record. Ticking a Home
// Assistant area makes it a zone and fills its presence and light sensors
// from `areas/suggest`, Magic Areas entities first. Saving writes the record
// to the catalogue; the integration then creates the area's entities.

import { button, iconButton, textInput, toggleSwitch } from "../lib/controls.js";
import { areaProblems, areaRecord, keyFromName, ownedZones } from "../lib/areas.js";
import { deepEqual } from "../lib/diff.js";
import { errorBox, field, h, replace } from "../lib/dom.js";
import { entityName, entityPicker } from "../lib/ha.js";
import { areaIcon } from "../lib/icons.js";

export class AreaDialog {
  constructor(ctx) {
    this.ctx = ctx;
    this.el = h("div");
    this.form = null;
  }

  isDirty() {
    return this.form !== null && !deepEqual(this.form, this.opened);
  }

  discard() {
    this.form = null;
  }

  async show(params = {}) {
    replace(this.el, h("div", { class: "loading" }, "Loading…"));
    try {
      [this.catalogue] = await Promise.all([this.ctx.catalogue(), this.ctx.pickers()]);
      this.haAreas = await this.loadHaAreas();
    } catch (err) {
      replace(this.el, errorBox(this.ctx.errorText(err)));
      return;
    }
    this.key = params.key || "";
    this.existing = this.key ? this.catalogue.areas?.[this.key] : null;
    this.isNew = !this.existing;
    this.keyTouched = false;
    this.suggested = {};
    const from = this.existing || { name: "", ha_areas: [], presence: {}, lux: {}, lux_threshold: 0, sleep: true };
    this.form = {
      key: this.key,
      name: from.name,
      zones: [...from.ha_areas],
      presence: Object.fromEntries(Object.entries(from.presence || {}).map(([zone, ids]) => [zone, ids.join(", ")])),
      lux: { ...(from.lux || {}) },
      lux_threshold: from.lux_threshold ?? 0,
      sleep: from.sleep !== false,
    };
    this.opened = structuredClone(this.form);
    if (this.form.zones.length) await this.suggest(this.form.zones, false);
    this.render();
  }

  // Home Assistant's areas: from `hass` on a real page, else from the lights list.

  async loadHaAreas() {
    const live = this.ctx.hass()?.areas;
    if (live && Object.keys(live).length) return Object.values(live).map((a) => ({ id: a.area_id, name: a.name, icon: a.icon }));
    const { areas } = await this.ctx.lights();
    return areas.map((a) => ({ id: a.area_id, name: a.name, icon: a.icon }));
  }

  // Candidates for the zones' sensor fields. `fill` writes the first one into an empty field.

  async suggest(zones, fill) {
    let found;
    try {
      found = (await this.ctx.api.suggestSensors(zones)).zones;
    } catch {
      return;
    }
    for (const zone of zones) {
      const row = found[zone];
      if (!row) continue;
      this.suggested[zone] = row;
      if (!fill) continue;
      if (!this.form.presence[zone] && row.presence[0]) this.form.presence[zone] = row.presence[0];
      if (!this.form.lux[zone] && row.lux[0]) this.form.lux[zone] = row.lux[0];
    }
  }

  async toggleZone(zone, on) {
    const zones = this.form.zones.filter((z) => z !== zone);
    this.form.zones = on ? [...zones, zone] : zones;
    if (on) await this.suggest([zone], true);
    this.render();
  }

  refresh() {
    const problems = areaProblems(this.form, this.catalogue.areas, this.isNew);
    replace(this.problemsEl, this.serverError ? errorBox(this.serverError) : null, this.isDirty() || this.isNew ? errorBox(problems) : null);
    this.saveBtn.disabled = problems.length > 0 || !this.isDirty();
  }

  render() {
    const form = this.form;
    const owned = ownedZones(this.catalogue.areas, this.key);
    const changed = () => ((this.serverError = ""), this.refresh());
    const keyInput = textInput(form.key, (v) => ((form.key = v), (this.keyTouched = true), changed()), { "aria-label": "Key" });
    const nameInput = textInput(form.name, (v) => {
      form.name = v;
      if (this.isNew && !this.keyTouched) keyInput.value = form.key = keyFromName(v);
      changed();
    });
    this.problemsEl = h("div");
    this.saveBtn = button(this.isNew ? "Add area" : "Save", () => this.save(), "primary");
    const known = new Set(this.haAreas.map((a) => a.id));
    const rows = [...this.haAreas, ...form.zones.filter((z) => !known.has(z)).map((z) => ({ id: z, name: z }))];
    replace(
      this.el,
      h(
        "div",
        { class: "card" },
        h(
          "div",
          { class: "row top" },
          field("Name", nameInput),
          this.isNew ? field("Key", keyInput, "Names the area in services. It cannot change later.") : field("Key", h("code", null, this.key)),
          field("Light threshold", h("input", { type: "number", min: 0, max: 100000, step: 1, value: form.lux_threshold, oninput: (ev) => ((form.lux_threshold = ev.target.value), changed()) }), "Starting value, in lx."),
        ),
        toggleSwitch(form.sleep, (on) => ((form.sleep = on), changed()), "Offer the Sleep scene under Adaptive"),
      ),
      h(
        "div",
        { class: "card" },
        h("h3", null, "Home Assistant areas"),
        h("p", { class: "muted" }, "Each ticked area is a zone with its own lighting state and overrides. The zones share one mood and scene."),
        h(
          "ul",
          { class: "list" },
          rows.map((area) => {
            const taken = owned[area.id];
            const on = form.zones.includes(area.id);
            return h(
              "li",
              { class: "zone-pick" },
              h(
                "div",
                { class: "row" },
                areaIcon({ area_id: area.id, icon: area.icon }, this.ctx.hass()),
                toggleSwitch(on, (next) => this.toggleZone(area.id, next), area.name, { disabled: Boolean(taken) }),
                taken ? h("span", { class: "muted" }, `in ${taken}`) : null,
              ),
              on ? this.sensorFields(area.id) : null,
            );
          }),
        ),
      ),
      this.problemsEl,
      h(
        "div",
        { class: "row sticky-actions" },
        this.saveBtn,
        button("Cancel", () => this.ctx.close()),
        h("span", { class: "muted grow" }, "The area's entities appear on save. A new area still needs its controller automation before presence turns its lights on."),
      ),
    );
    this.refresh();
  }

  // The sensors in use, and a button for each one found in the area that is not.

  sensorFields(zone) {
    const { presence, lux } = this.form;
    const found = this.suggested[zone] || { presence: [], lux: [] };
    const hass = this.ctx.hass();
    const changed = () => ((this.serverError = ""), this.refresh());
    const current = () => (presence[zone] || "").split(",").map((s) => s.trim()).filter(Boolean);
    const chosen = current();
    const offer = (ids, add) =>
      ids.length ? h("span", { class: "row" }, ids.map((id) => iconButton("mdi:plus", entityName(hass, id), () => (add(id), changed(), this.render()), "", { title: id }))) : null;
    const block = (label, picker, help, more) => h("div", { class: "field" }, h("span", { class: "field-label" }, label), picker, h("span", { class: "help" }, help), more);
    return h(
      "div",
      { class: "zone-sensors" },
      block(
        "Presence",
        entityPicker({ hass, value: chosen, domains: ["binary_sensor"], multiple: true, label: "Presence", onChange: (ids) => ((presence[zone] = ids.join(", ")), changed()) }),
        "The keep overrides end once all of these read off.",
        offer(found.presence.filter((id) => !chosen.includes(id)), (id) => (presence[zone] = [...new Set([...current(), id])].join(", "))),
      ),
      block(
        "Illuminance",
        entityPicker({ hass, value: lux[zone] || "", domains: ["sensor"], label: "Illuminance", onChange: (id) => ((lux[zone] = id), changed()) }),
        "Empty counts as always dark.",
        lux[zone] ? null : offer(found.lux, (id) => (lux[zone] = id)),
      ),
    );
  }

  async save() {
    const key = this.isNew ? this.form.key : this.key;
    const name = this.form.name.trim();
    try {
      await this.ctx.api.setRecord("areas", key, areaRecord(this.form, this.existing));
    } catch (err) {
      this.serverError = this.ctx.errorText(err);
      this.refresh();
      return;
    }
    this.ctx.invalidate();
    this.form = null;
    this.ctx.toast(this.isNew ? `Added ${name}` : `Saved ${name}`);
    this.ctx.close();
  }
}
