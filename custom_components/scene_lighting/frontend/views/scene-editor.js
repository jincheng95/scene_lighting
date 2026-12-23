// Scene editor: one scene's preset (levels, warm paint, palette, dominant
// colour, native effects), its image and its WLED role map for one mood.
// It opens in the panel's dialog from the Scenes tab.

import { button, checkbox, colourInput, rangeInput, sceneThumb, swatch, textInput } from "../lib/controls.js";
import { clone, deepEqual } from "../lib/diff.js";
import { errorBox, field, h, replace } from "../lib/dom.js";
import {
  blankScene,
  errorsAt,
  missingRoles,
  moodsOfScene,
  normaliseRole,
  normaliseScene,
  parseServerError,
  rgbToHex,
  rgbToXy,
  roleKey,
  roleKeysForScene,
  sceneSource,
  validateRoleKey,
  validateRoleSet,
  validateScene,
  xyToRgb,
} from "../lib/scene.js";
import { entityPicker } from "../lib/ha.js";
import { ImageCard } from "./image-card.js";
import { roleEditor } from "./role-editor.js";

export class SceneEditorView {
  constructor(ctx) {
    this.ctx = ctx;
    this.el = h("div");
    this.name = null;
    this.slots = new Map();
    this.serverErrors = [];
    this.imageCard = new ImageCard(this);
  }

  // A new scene is dirty once its name, preset or role map moves off the
  // values it opened with.

  isDirty() {
    if (this.name === null) return false;
    if (this.isNew && (this.name !== this.newName || !deepEqual(normaliseScene(this.draft), normaliseScene(blankScene())))) return true;
    return !deepEqual(this.isNew ? null : normaliseScene(this.draft), this.original) || !deepEqual(this.roleDraftNormalised(), this.roleOriginal);
  }

  discard() {
    this.name = null;
  }

  async show(params = {}) {
    let data;
    try {
      data = await this.ctx.catalogue();
    } catch (err) {
      replace(this.el, errorBox(this.ctx.errorText(err)));
      return;
    }
    this.data = data;
    [this.images] = await Promise.all([this.ctx.images().catch(() => null), this.ctx.pickers()]);
    if (params.scene && data.scenes[params.scene]) this.load(params.scene, params.mood);
    else if (params.create) this.startNew(params.scene || "", params.mood || "");
    if (this.name === null) {
      replace(
        this.el,
        h("div", { class: "card" }, h("p", null, "That scene is gone."), button("New scene", () => (this.startNew("", ""), this.render()), "primary")),
      );
      return;
    }
    if (!this.vocabulary) await this.loadVocabulary();
    this.render();
  }

  load(name, mood) {
    const { scenes, wled_roles: roles, moods } = this.data;
    this.isNew = false;
    this.name = name;
    this.original = normaliseScene(scenes[name]);
    this.draft = clone(this.original);
    const inMoods = moodsOfScene(moods, name);
    const withMap = roleKeysForScene(Object.keys(roles), name).map((k) => k.slice(0, -(name.length + 3)));
    this.mood = mood || inMoods[0] || withMap[0] || Object.keys(moods)[0] || "";
    this.loadRoles();
    this.serverErrors = [];
  }

  startNew(name, mood) {
    this.isNew = true;
    this.name = name;
    this.newName = name;
    this.original = null;
    this.draft = blankScene();
    this.mood = mood || Object.keys(this.data.moods)[0] || "";
    this.addToMood = Boolean(mood);
    this.roleOriginal = null;
    this.roleDraft = null;
    this.serverErrors = [];
  }

  loadRoles() {
    const stored = this.data.wled_roles[roleKey(this.mood, this.name)];
    this.roleOriginal = stored ? clone(stored) : null;
    this.roleDraft = stored ? clone(stored) : null;
  }

  roleDraftNormalised() {
    if (!this.roleDraft) return null;
    return Object.fromEntries(Object.entries(this.roleDraft).map(([r, cfg]) => [r, normaliseRole(cfg)]));
  }

  // Effects and palettes for the role datalists: every value the catalogue
  // uses, plus the effect lists and palette options the WLED entities report.

  async loadVocabulary() {
    const effects = new Set();
    const palettes = new Set();
    const roleSets = [...Object.values(this.data.wled_roles), this.data.defaults.wled_roles || {}];
    for (const set of roleSets) for (const cfg of Object.values(set)) (effects.add(cfg.effect), palettes.add(cfg.palette));
    const hass = this.ctx.hass();
    try {
      const { lights } = await this.ctx.lights();
      for (const light of lights.filter((l) => l.wled)) {
        for (const fx of hass.states[light.entity_id]?.attributes?.effect_list || []) effects.add(fx);
      }
    } catch {
      // The datalists still offer the catalogue's own values.
    }
    for (const [id, st] of Object.entries(hass.states || {})) {
      if (id.endsWith("_color_palette")) for (const p of st.attributes?.options || []) palettes.add(p);
    }
    this.vocabulary = { effects: [...effects], palettes: [...palettes] };
  }

  slot(path) {
    const el = h("span", { class: "field-error", role: "alert" });
    this.slots.set(path, el);
    return el;
  }

  errors() {
    const key = roleKey(this.mood, this.name);
    const errors = validateScene(this.name, this.draft);
    if (this.roleDraft) errors.push(...validateRoleKey(key, this.data.computed_moods), ...validateRoleSet(`wled_roles.${key}`, this.roleDraft));
    if (this.isNew && this.name && this.data.scenes[this.name]) errors.push({ path: "name", message: `a scene named ${this.name} exists` });
    return errors;
  }

  // Refresh inline errors, the banner and the buttons without redrawing inputs.

  refreshStatus() {
    const all = [...this.errors(), ...this.serverErrors];
    const placed = new Set();
    for (const [path, el] of this.slots) {
      const msgs = errorsAt(all, path);
      el.textContent = msgs.join(" ");
      if (msgs.length) placed.add(path);
    }
    replace(this.bannerEl, errorBox(all.filter((e) => !placed.has(e.path)).map((e) => (e.path ? `${e.path}: ${e.message}` : e.message))));
    const dirty = this.isDirty();
    const blocked = !(dirty || this.isNew) || all.length - this.serverErrors.length > 0;
    this.saveBtn.disabled = blocked;
    this.saveBtn2.disabled = blocked;
    this.revertBtn.disabled = !dirty || this.isNew;
    this.dirtyChip.hidden = !dirty;
  }

  changed() {
    this.serverErrors = [];
    this.refreshStatus();
    this.imageCard.refreshArt();
  }

  // After an upload or a removal: fresh revisions for the header and the image card.

  async reloadImages() {
    this.images = await this.ctx.images(true).catch(() => null);
    replace(this.headerThumbEl, this.headerThumb());
    this.imageCard.render();
  }

  headerThumb() {
    const info = this.images?.images?.[this.name];
    return info && !this.isNew ? sceneThumb(this.ctx.api.imageUrl("thumb", this.name, info.revision), true) : sceneThumb("", true);
  }

  render() {
    this.slots = new Map();
    const d = this.draft;
    const onInput = () => this.changed();
    const redraw = () => this.render();

    this.bannerEl = h("div");
    this.saveBtn = button("Save", () => this.save(), "primary");
    this.saveBtn2 = button("Save", () => this.save(), "primary");
    this.revertBtn = button("Revert", () => this.revert());
    this.dirtyChip = h("span", { class: "chip warning", hidden: true }, "unsaved");
    const title = this.isNew
      ? field("Scene name", textInput(this.name, (v) => ((this.name = v), onInput()), { "aria-label": "Scene name" }), this.slot("name"))
      : h("h2", { class: "row" }, this.name);

    const sourcePick = h(
      "select",
      { "aria-label": "Scene source", onchange: (ev) => ((d.source = ev.target.value), onInput()) },
      (this.data.scene_sources || []).map((s) => h("option", { value: s.value, selected: sceneSource(d) === s.value }, s.title)),
    );
    const header = h(
      "div",
      { class: "card" },
      h("div", { class: "row spread" }, title, this.dirtyChip),
      h("div", { class: "row" }, (this.headerThumbEl = h("span", { class: "contents" }, this.headerThumb())), h("span", { class: "swatches" }, (d.rgb || []).map((c) => swatch(c, true)))),
      field("Source", sourcePick, h("span", { class: "help" }, "Hue · Scene Presets for a scene from the Scene Presets library, Custom for one defined in this house.")),
      h(
        "div",
        { class: "row" },
        this.saveBtn,
        this.revertBtn,
        this.isNew ? null : button("Duplicate", () => this.duplicate()),
        this.isNew ? null : button("Rename", () => this.rename()),
        this.isNew ? null : button("Delete", () => this.remove(), "danger"),
        this.isNew ? null : button("Preview", () => this.ctx.open("preview", { mood: this.mood, scene: this.name })),
      ),
      this.isNew
        ? checkbox(this.addToMood, (v) => (this.addToMood = v), `Add to the mood ${this.mood || "(none)"} on save`, { disabled: !this.mood })
        : null,
    );

    const at = `scenes.${this.name}`;
    const levels = h(
      "div",
      { class: "card" },
      h("h2", null, "Levels"),
      field(
        "Brightness (0–255)",
        rangeInput({ value: d.bri, min: 0, max: 255, label: "Brightness", onInput: (v) => ((d.bri = v), onInput()) }),
        h("span", null, h("span", { class: "help" }, "Scene preset brightness. Colour lights take it, boosted when brightness-only lights stay dark."), this.slot(`${at}.bri`)),
      ),
      field(
        "Warm paint for brightness-only lights (%)",
        rangeInput({ value: d.warm, min: 0, max: 100, label: "Warm", onInput: (v) => ((d.warm = v), onInput()) }),
        h(
          "span",
          null,
          h("span", { class: "help" }, "The level fixed-CT lights take in this scene, since they cannot show the palette. 0 leaves them dark unless a task floor holds them on. Off-white scenes usually want a level here."),
          this.slot(`${at}.warm`),
        ),
      ),
      checkbox((d.level ?? null) !== null, (on) => (on ? (d.level = 50) : delete d.level, redraw()), "Set how bright the scene looks"),
      (d.level ?? null) !== null ? field("Perceived brightness (0–100)", rangeInput({ value: d.level, min: 0, max: 100, label: "Perceived brightness", onInput: (v) => ((d.level = v), onInput()) }), this.slot(`${at}.level`)) : null,
      h("span", { class: "help" }, "Playlists that follow the sun match scenes on this. Without it they estimate it from the brightness and the palette."),
      field("Scene preset id", textInput(d.sp_preset_id, (v) => ((d.sp_preset_id = v), onInput()), { class: "grow" }), h("span", null, h("span", { class: "help" }, "The scene_presets preset that paints the colour lights."), this.slot(`${at}.sp_preset_id`))),
    );

    const palette = h(
      "div",
      { class: "card" },
      h("h2", null, "Palette"),
      h("p", { class: "muted" }, "scene_presets shuffles these colours over the colour lights. The catalogue keeps RGB and CIE xy side by side and the painters convert neither, so keep the two lists in step."),
      h("h3", null, "RGB colours"),
      (d.rgb || []).map((c, i) =>
        h(
          "div",
          { class: "field" },
          h("div", { class: "row" }, h("span", { class: "muted" }, `${i + 1}`), colourInput(c, (rgb) => (d.rgb.splice(i, 1, rgb), onInput()), `Colour ${i + 1}`), button("Remove", () => (d.rgb.splice(i, 1), redraw()), "small")),
          this.slot(`${at}.rgb[${i}]`),
        ),
      ),
      button("Add colour", () => ((d.rgb = d.rgb || []).push([255, 255, 255]), redraw()), "small"),
      h("h3", null, "CIE xy points"),
      (d.lights || []).map((xy, i) => this.xyRow(d, xy, i, at, onInput, redraw)),
      button("Add xy point", () => ((d.lights = d.lights || []).push(d.rgb?.[d.lights.length] ? rgbToXy(d.rgb[d.lights.length]) : { x: 0.3127, y: 0.329 }), redraw()), "small"),
      h("h3", null, "Dominant colour"),
      checkbox(Boolean(d.dominant?.length), (on) => (on ? (d.dominant = [...(d.rgb?.[0] || [255, 255, 255])]) : delete d.dominant, redraw()), "Scene has a dominant colour"),
      d.dominant?.length ? colourInput(d.dominant, (rgb) => ((d.dominant = rgb), onInput()), "Dominant colour") : null,
      h("span", { class: "help" }, "Lights labelled scene_dominant_colour_only take this one colour."),
      this.slot(`${at}.dominant`),
      h("h3", null, "Native effects"),
      h("p", { class: "muted" }, "A listed light runs this effect of its own instead of the palette, if its effect list has it."),
      Object.entries(d.effects || {}).map(([entity, effect]) => this.effectRow(d, entity, effect, at, onInput, redraw)),
      button("Add effect", () => {
        d.effects = d.effects || {};
        d.effects[""] ??= "";
        redraw();
      }, "small"),
      this.slot(`${at}.effects`),
    );

    this.imageCard.render();
    replace(this.el, header, this.bannerEl, this.imageCard.el, levels, palette, this.rolesCard(), h("div", { class: "sticky-actions row" }, this.saveBtn2, h("span", { class: "muted" }, "Saving applies at once; no restart.")));
    this.refreshStatus();
  }

  xyRow(d, xy, i, at, onInput, redraw) {
    const sw = swatch(xyToRgb(xy));
    const update = () => {
      sw.style.background = rgbToHex(xyToRgb(xy));
      onInput();
    };
    const num = (axis) =>
      h("input", {
        type: "number",
        min: 0,
        max: 1,
        step: 0.0001,
        value: xy[axis],
        "aria-label": `${axis} ${i + 1}`,
        oninput: (ev) => ((xy[axis] = ev.target.value === "" ? NaN : Number(ev.target.value)), update()),
      });
    return h(
      "div",
      { class: "field" },
      h(
        "div",
        { class: "row" },
        h("span", { class: "muted" }, `${i + 1}`),
        sw,
        h("span", null, "x"),
        num("x"),
        h("span", null, "y"),
        num("y"),
        d.rgb?.[i] ? button(`From RGB ${i + 1}`, () => (d.lights.splice(i, 1, rgbToXy(d.rgb[i])), redraw()), "small") : null,
        button("Remove", () => (d.lights.splice(i, 1), redraw()), "small"),
      ),
      this.slot(`${at}.lights[${i}].x`),
      this.slot(`${at}.lights[${i}].y`),
    );
  }

  effectRow(d, entity, effect, at, onInput, redraw) {
    let key = entity;
    const rename = (next) => {
      const entries = Object.entries(d.effects).map(([k, v]) => (k === key ? [next, v] : [k, v]));
      d.effects = Object.fromEntries(entries);
      key = next;
      redraw();
    };
    return h(
      "div",
      { class: "field row" },
      entityPicker({ hass: this.ctx.hass(), value: entity, domains: ["light"], exclude: Object.keys(d.effects).filter((e) => e && e !== entity), label: "Light", onChange: rename }),
      textInput(effect, (v) => ((d.effects[key] = v), onInput()), { "aria-label": "Effect name", placeholder: "Effect" }),
      button("Remove", () => (delete d.effects[key], redraw()), "small"),
      this.slot(`${at}.effects.${entity}`),
    );
  }

  rolesCard() {
    const { moods, wled_roles: roles, defaults } = this.data;
    const key = roleKey(this.mood, this.name);
    const computed = this.data.computed_moods || [];
    const moodNames = [...new Set([...Object.keys(moods), ...roleKeysForScene(Object.keys(roles), this.name).map((k) => k.slice(0, -(this.name.length + 3)))])].filter(
      (m) => !computed.includes(m),
    );
    const moodPick = h(
      "select",
      {
        "aria-label": "Mood for the role map",
        onchange: (ev) => {
          if (!deepEqual(this.roleDraftNormalised(), this.roleOriginal) && !window.confirm("Discard role map changes?")) {
            ev.target.value = this.mood;
            return;
          }
          this.mood = ev.target.value;
          if (!this.isNew) this.loadRoles();
          this.render();
        },
      },
      computed.includes(this.mood) ? h("option", { value: this.mood, selected: true, disabled: true }, `${this.mood} (computed)`) : null,
      moodNames.map((m) => h("option", { value: m, selected: m === this.mood }, `${m}${`${m} / ${this.name}` in roles ? " ●" : ""}`)),
    );
    const head = [
      h("h2", null, "WLED role map"),
      field("Mood", moodPick, h("span", { class: "help" }, "Role maps are per mood and scene; ● marks moods with a map of their own. Key ", h("code", null, key))),
    ];
    if (computed.includes(this.mood)) {
      return h("div", { class: "card" }, head, h("p", { class: "muted" }, `The ${this.mood} mood is computed from the sun and takes no role map. Pick another mood to edit its map.`));
    }
    if (!this.roleDraft) {
      return h(
        "div",
        { class: "card" },
        head,
        h("p", { class: "muted" }, "No role map for this key. The effects layer uses defaults.wled_roles."),
        button("Create role map from defaults", () => ((this.roleDraft = clone(defaults.wled_roles || {})), this.render()), "primary"),
      );
    }
    const missing = missingRoles(this.roleDraft);
    return h(
      "div",
      { class: "card" },
      head,
      missing.length ? h("p", { class: "muted" }, `This map leaves out ${missing.join(" and ")}, so the effects layer takes those roles from defaults.wled_roles.`) : null,
      h("p", { class: "muted" }, "Under the Adaptive mood only effect, palette, speed and intensity are sent."),
      roleEditor({
        roles: this.roleDraft,
        fallback: defaults.wled_roles || {},
        effects: this.vocabulary?.effects || [],
        palettes: this.vocabulary?.palettes || [],
        slots: (path) => this.slot(path),
        onInput: () => this.changed(),
        onStructure: () => this.render(),
        idPrefix: "scene-roles",
        path: `wled_roles.${key}`,
      }),
      button("Remove role map", () => ((this.roleDraft = null), this.render()), "danger small"),
    );
  }

  revert() {
    if (this.isNew) return;
    this.draft = clone(this.original);
    this.roleDraft = clone(this.roleOriginal);
    this.serverErrors = [];
    this.render();
  }

  async save() {
    if (this.errors().length) return this.refreshStatus();
    const { api } = this.ctx;
    const name = this.name;
    const key = roleKey(this.mood, name);
    const roleNow = this.roleDraftNormalised();
    this.saveBtn.disabled = true;
    try {
      if (this.isNew || !deepEqual(normaliseScene(this.draft), this.original)) await api.setRecord("scenes", name, normaliseScene(this.draft));
      if (!deepEqual(roleNow, this.roleOriginal)) {
        if (roleNow) await api.setRecord("wled_roles", key, roleNow);
        else if (this.roleOriginal) await api.deleteRecord("wled_roles", key);
      }
      if (this.isNew && this.addToMood && this.data.moods[this.mood] && !this.data.moods[this.mood].scenes.includes(name)) {
        const mood = clone(this.data.moods[this.mood]);
        mood.scenes.push(name);
        await api.setRecord("moods", this.mood, mood);
      }
    } catch (err) {
      this.serverErrors = [parseServerError(this.ctx.errorText(err))];
      this.refreshStatus();
      return;
    }
    this.ctx.invalidate();
    this.data = await this.ctx.catalogue(true);
    this.images = await this.ctx.images(true).catch(() => null);
    this.load(name, this.mood);
    this.render();
    this.ctx.toast(`Saved ${name}`);
  }

  async rename() {
    if (this.isDirty() && !window.confirm("Rename discards unsaved changes. Go on?")) return;
    const name = window.prompt("New name for the scene", this.name);
    if (!name || name === this.name) return;
    try {
      await this.ctx.api.renameScene(this.name, name);
    } catch (err) {
      this.serverErrors = [parseServerError(this.ctx.errorText(err))];
      this.refreshStatus();
      return;
    }
    this.ctx.invalidate();
    this.data = await this.ctx.catalogue(true);
    this.images = await this.ctx.images(true).catch(() => null);
    this.load(name, this.mood);
    this.render();
    this.ctx.toast(`Renamed to ${name}`);
  }

  duplicate() {
    const name = window.prompt("Name for the copy", `${this.name} copy`);
    if (!name) return;
    const draft = clone(this.draft);
    const roles = clone(this.roleDraft);
    this.startNew(name, this.mood);
    this.draft = draft;
    this.roleDraft = roles;
    this.render();
  }

  async remove() {
    const { moods, wled_roles: roles } = this.data;
    const name = this.name;
    const inMoods = moodsOfScene(moods, name);
    const keys = roleKeysForScene(Object.keys(roles), name);
    const lines = [`Delete the scene ${name}?`];
    if (inMoods.length) lines.push(`It leaves the moods ${inMoods.join(", ")}.`);
    if (keys.length) lines.push(`Its role maps go too: ${keys.join(", ")}.`);
    if (this.images?.images?.[name]?.photo) lines.push("Its photo goes too.");
    if (!window.confirm(lines.join("\n"))) return;
    const { api } = this.ctx;
    try {
      await api.deleteRecord("scenes", name);
      for (const mood of inMoods) {
        const record = clone(moods[mood]);
        record.scenes = record.scenes.filter((s) => s !== name);
        await api.setRecord("moods", mood, record);
      }
      for (const key of keys) await api.deleteRecord("wled_roles", key);
    } catch (err) {
      this.serverErrors = [parseServerError(this.ctx.errorText(err))];
      this.refreshStatus();
      return;
    }
    this.ctx.invalidate();
    this.name = null;
    this.ctx.toast(`Deleted ${name}`);
    this.ctx.open("scenes", {});
  }
}
