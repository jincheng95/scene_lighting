// The light groups of one Home Assistant area. Overhead, accent, task and sleep
// belong to Magic Areas: their members change here, but the groups stay. A
// custom group is a Home Assistant light group, made, renamed and deleted here.
//
// One group is edited at a time. The edit lives in this object, so a redraw of
// the Areas view keeps it.

import { button, iconButton, linkChip, textInput } from "../lib/controls.js";
import { errorBox, field, h, replace } from "../lib/dom.js";
import { icon, lightIcon } from "../lib/icons.js";
import { groupChoices } from "../lib/places.js";

const SPREAD = "";
const NEW = "\u0000new";
const MAGIC_PATH = "/config/integrations/integration/magic_areas";

export class LightGroups {
  constructor(ctx) {
    this.ctx = ctx;
    this.edit = null;
    this.busy = false;
    this.hosts = new Map();
  }

  async load() {
    [this.data, this.lights] = await Promise.all([this.ctx.api.groups(), this.ctx.lights(true)]);
    this.byId = new Map(this.lights.lights.map((l) => [l.entity_id, l]));
  }

  isDirty() {
    if (!this.edit) return false;
    const { name, before, members } = this.edit;
    return name !== before.name || members.size !== before.members.length || before.members.some((m) => !members.has(m));
  }

  discard() {
    this.edit = null;
  }

  lightsIn(zone) {
    return this.lights.lights.filter((l) => l.area_id === zone && !l.disabled);
  }

  // Areas that have a light or a group.

  used() {
    const areas = this.lights.areas.map((a) => a.area_id);
    return areas.filter((id) => this.lightsIn(id).length || this.data.areas[id]?.custom.length);
  }

  hasSpread() {
    return this.data.spread.length > 0;
  }

  // The groups of one area, or the groups that span areas for an empty id.

  block(zone) {
    const host = h("div");
    this.hosts.set(zone, host);
    this.draw(zone);
    return host;
  }

  draw(zone) {
    const host = this.hosts.get(zone);
    if (!host) return;
    if (zone === SPREAD) {
      replace(host, this.data.spread.map((g) => this.custom(zone, g)));
      return;
    }
    const area = this.data.areas[zone] || { magic: null, custom: [], scenes: false };
    const magic = area.magic;
    replace(
      host,
      magic?.enabled
        ? [h("p", { class: "muted" }, this.controlText(magic)), magic.groups.map((g) => this.standing(zone, area, g))]
        : h("p", { class: "muted" }, magic ? "Light groups are off for this area in Magic Areas." : "Magic Areas does not manage this area, so it has no standard groups."),
      area.custom.map((g) => this.custom(zone, g)),
      this.isEditing(zone, NEW) ? this.editor(zone, { title: "New group", named: true }) : null,
      h(
        "div",
        { class: "row" },
        this.isEditing(zone, NEW) ? null : iconButton("mdi:plus", "New group", () => this.start(zone, NEW, "", [])),
        linkChip([icon("mdi:magic-staff"), "Magic Areas settings"], () => this.ctx.ha(MAGIC_PATH)),
        linkChip([icon("mdi:texture-box"), "Area settings"], () => this.ctx.ha(`/config/areas/area/${zone}`)),
      ),
    );
  }

  controlText(magic) {
    return magic.control ? "Magic Areas turns these groups on and off by itself, as each group says." : "Magic Areas does not switch these groups. It only keeps the lists.";
  }

  statesText(magic, group) {
    if (!magic.control) return "";
    const on = group.states.length ? `turns it on when the area is ${group.states.join(" or ")}, and` : "never turns it on, but";
    return ` Magic Areas ${on} turns it off when the area empties or becomes bright.`;
  }

  standing(zone, area, group) {
    const row = this.data.standing.find((s) => s.key === group.key);
    return this.group(zone, {
      id: group.key,
      name: row.name,
      icon: row.icon,
      entity_id: group.entity_id,
      on: group.on,
      members: group.members,
      text: `${area.scenes ? row.scene : row.plain}${this.statesText(area.magic, group)}`,
      tag: "Magic Areas",
      excluded: area.magic.excluded,
    });
  }

  custom(zone, group) {
    const used = group.used_by.length ? ` Used by ${group.used_by.length} ${group.used_by.length === 1 ? "automation or script" : "automations or scripts"}.` : "";
    return this.group(zone, { ...group, text: `Your own group. Scenes paint its lights one by one, never the group.${used}`, tag: "Custom", named: true, row: group });
  }

  group(zone, g) {
    if (this.isEditing(zone, g.id)) return this.editor(zone, { title: g.name, named: Boolean(g.named), excluded: g.excluded });
    return h(
      "div",
      { class: "light-group" },
      h(
        "div",
        { class: "row" },
        icon(g.icon),
        h("span", { class: "name" }, g.name),
        h("span", { class: "chip" }, g.tag),
        h("span", { class: "chip" }, `${g.members.length} light${g.members.length === 1 ? "" : "s"}`),
        g.on ? h("span", { class: "chip primary" }, "On") : null,
        h("span", { class: "grow" }),
        iconButton("mdi:pencil", "Edit", () => this.start(zone, g.id, g.name, g.members), "", { "aria-label": `Edit ${g.name}` }),
        g.entity_id ? iconButton("mdi:cog", "Entity", () => this.ctx.entity(g.entity_id), "", { "aria-label": `Open the ${g.name} entity` }) : null,
        g.row ? iconButton("mdi:delete", "Delete", () => this.remove(zone, g.row), "danger", { "aria-label": `Delete ${g.name}` }) : null,
      ),
      h("p", { class: "muted" }, g.text),
      h("div", { class: "row" }, g.members.length ? g.members.map((id) => this.memberChip(id)) : h("span", { class: "muted" }, "No lights yet.")),
    );
  }

  nameOf(id) {
    return this.byId.get(id)?.name || this.data.names[id] || id;
  }

  memberChip(id) {
    const light = this.byId.get(id);
    if (!light) return h("span", { class: "chip warning", title: id }, `${this.nameOf(id)} (not a single light)`);
    return linkChip([lightIcon(light, this.ctx.hass()), light.name], () => this.ctx.open("lights", { entity_id: id }), { title: id });
  }

  // --- Editing ---

  isEditing(zone, id) {
    return this.edit?.zone === zone && this.edit.id === id;
  }

  start(zone, id, name, members) {
    if (this.busy) return;
    if (this.isDirty() && !window.confirm("Discard unsaved changes?")) return;
    const last = this.edit?.zone;
    this.edit = { zone, id, name, members: new Set(members), before: { name, members: [...members] }, query: "", error: "" };
    if (last !== undefined && last !== zone) this.draw(last);
    this.draw(zone);
  }

  // The order holds while the editor is open, so a ticked light does not jump.

  choices(zone) {
    const here = zone === SPREAD ? [] : this.lightsIn(zone).map((l) => l.entity_id);
    return groupChoices(here, [...this.edit.before.members].sort((a, b) => this.nameOf(a).localeCompare(this.nameOf(b))));
  }

  editor(zone, { title, named, excluded = [] }) {
    const { edit } = this;
    const rows = this.choices(zone).map(({ id, here, member }) => {
      const light = this.byId.get(id);
      const note = excluded.includes(id) ? "Excluded in Magic Areas, so it has no effect" : here || zone === SPREAD ? "" : "Not in this area";
      const box = h("input", { type: "checkbox", checked: edit.members.has(id), onchange: (ev) => (ev.target.checked ? edit.members.add(id) : edit.members.delete(id), refresh()) });
      const el = h(
        "label",
        null,
        box,
        lightIcon(light || { entity_id: id }, this.ctx.hass()),
        h("span", { class: "grow" }, this.nameOf(id), h("span", { class: "sub" }, id)),
        note ? h("span", { class: "chip warning" }, note) : null,
      );
      return { id, box, el, member, text: `${this.nameOf(id)} ${id}`.toLowerCase() };
    });
    const count = h("span", { class: "muted grow" });
    const save = button("Save", () => this.save(), "primary", { disabled: true });
    const none = h("p", { class: "muted", hidden: true }, "No light matches.");
    const parts = [["In this group", rows.filter((r) => r.member)], ["Other lights", rows.filter((r) => !r.member)]]
      .filter(([, list]) => list.length)
      .map(([text, list]) => ({ list, head: h("div", { class: "pick-head" }, text) }));
    const filter = () => {
      const q = edit.query.trim().toLowerCase();
      for (const row of rows) row.el.hidden = Boolean(q) && !row.text.includes(q);
      for (const { head, list } of parts) head.hidden = parts.length < 2 || list.every((row) => row.el.hidden);
      none.hidden = rows.some((row) => !row.el.hidden);
    };
    const refresh = () => {
      count.textContent = `${edit.members.size} selected`;
      save.disabled = this.busy || !this.isDirty() || (named && (!edit.name.trim() || !edit.members.size));
    };

    // "All" and "None" act on the lights the search shows.

    const setAll = (on) => {
      for (const row of rows) {
        if (row.el.hidden) continue;
        row.box.checked = on;
        if (on) edit.members.add(row.id);
        else edit.members.delete(row.id);
      }
      refresh();
    };
    filter();
    refresh();
    return h(
      "div",
      { class: "light-group" },
      h("div", { class: "row" }, h("span", { class: "name" }, title)),
      named ? field("Name", textInput(edit.name, (v) => ((edit.name = v), refresh()), { class: "wide" })) : null,
      h(
        "div",
        { class: "row" },
        h("input", { type: "search", class: "grow", placeholder: "Search lights", value: edit.query, "aria-label": "Search lights", oninput: (ev) => ((edit.query = ev.target.value), filter()) }),
        button("All", () => setAll(true), "small"),
        button("None", () => setAll(false), "small"),
      ),
      h("div", { class: "pick-list" }, parts.map(({ head, list }) => [head, list.map((row) => row.el)]), none),
      edit.error ? errorBox(edit.error) : null,
      h("div", { class: "row" }, count, button("Cancel", () => ((this.edit = null), this.draw(zone))), save),
    );
  }

  async save() {
    const { edit } = this;
    const members = [...edit.members];
    const name = edit.name.trim();
    const standing = this.data.standing.some((s) => s.key === edit.id);
    const { api } = this.ctx;
    await this.write(edit.zone, edit, () => {
      if (edit.id === NEW) return api.createGroup(edit.zone, name, members);
      if (standing) return api.setGroup(edit.zone, edit.id, members);
      return api.updateGroup(edit.id, { ...(name !== edit.before.name ? { name } : {}), members });
    }, standing ? "Saved. Magic Areas reloads the area." : `Saved ${name}`);
  }

  async remove(zone, group) {
    const used = group.used_by.length ? `\n\nThese use it and will stop working:\n${group.used_by.join("\n")}` : "";
    if (!window.confirm(`Delete the group ${group.name}? Its lights stay.${used}`)) return;
    const own = this.isEditing(zone, group.id) ? this.edit : null;
    await this.write(zone, own, () => this.ctx.api.deleteGroup(group.id), `Deleted ${group.name}`);
  }

  // `edit` is the edit this write settles, or null. Any other open edit stays.

  async write(zone, edit, action, done) {
    if (this.busy) return;
    this.busy = true;
    try {
      this.data = await action();
      if (edit && this.edit === edit) this.edit = null;
      this.ctx.toast(done);
    } catch (err) {
      if (edit) edit.error = this.ctx.errorText(err);
      else this.ctx.toast(this.ctx.errorText(err));
    } finally {
      this.busy = false;
    }
    this.draw(zone);
  }
}
