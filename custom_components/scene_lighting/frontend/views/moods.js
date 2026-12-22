// Moods: an icon and one abstract art type per mood.

import { sceneThumb } from "../lib/controls.js";
import { h, replace } from "../lib/dom.js";
import { icon, moodIconName } from "../lib/icons.js";
import { VARIANTS, builtinType, moodType, typeTitle } from "../lib/images.js";
import { MoodRecordsView } from "./mood-records.js";

export class MoodsView extends MoodRecordsView {
  constructor(ctx) {
    super(ctx);
    this.picking = "";
  }

  async load() {
    this.images = await this.ctx.images().catch(() => null);
  }

  // `mood` opens the art picker of one mood.

  render({ mood = "" } = {}) {
    if (mood) this.picking = mood;
    replace(
      this.el,
      h(
        "div",
        { class: "card" },
        h("h2", null, "Moods"),
        h("p", { class: "muted" }, "Each mood has an icon and one kind of abstract art. Every scene of the mood draws that art in its own colours. An empty icon field uses the built-in icon."),
        this.moods.map(([name, record]) => this.moodRow(name, record)),
      ),
    );
    if (mood) this.el.querySelector(".mood-row.picking")?.scrollIntoView({ block: "start" });
  }

  moodRow(name, record) {
    const save = (value) => {
      const next = { ...record };
      if (value) next.icon = value;
      else delete next.icon;
      if ((record.icon || "") !== (value || "")) this.saveMood(name, next, `${name} icon saved`);
    };
    let pick;
    if (customElements.get("ha-icon-picker")) {
      pick = h("ha-icon-picker", { "aria-label": `${name} icon` });
      pick.hass = this.ctx.hass();
      pick.value = record.icon || "";
      pick.placeholder = moodIconName(name);
      pick.addEventListener("value-changed", (ev) => (ev.stopPropagation(), save(ev.detail.value)));
    } else {
      pick = h("input", { type: "text", value: record.icon || "", placeholder: moodIconName(name), "aria-label": `${name} icon`, onchange: (ev) => save(ev.target.value.trim()) });
    }
    const open = this.picking === name;
    return h(
      "div",
      { class: open ? "mood-row picking" : "mood-row" },
      icon(moodIconName(name, record)),
      h("span", { class: "name" }, name),
      pick,
      this.images
        ? h(
            "button",
            { class: "art-pick", type: "button", "aria-expanded": String(open), "aria-label": `${name} abstract art`, onclick: () => ((this.picking = open ? "" : name), this.render()) },
            sceneThumb(this.artUrl(name, record, moodType(name, record, this.images))),
            h("span", null, typeTitle(moodType(name, record, this.images))),
          )
        : null,
      open && this.images ? this.artTiles(name, record) : null,
    );
  }

  // The mood's first scene, drawn as one type.

  artUrl(mood, record, type) {
    const scene = (record.scenes || []).find((s) => s in (this.images.images || {}));
    return scene ? this.ctx.api.imageUrl("thumb", scene, this.images.images[scene].revision, { variant: VARIANTS.ABSTRACT, type }) : "";
  }

  // Every type in the mood's own colours. The built-in type clears the mood's choice.

  artTiles(name, record) {
    const now = moodType(name, record, this.images);
    const builtin = builtinType(name, this.images);
    const save = (type) => {
      const next = { ...record, art: type };
      if (type === builtin) delete next.art;
      return this.saveMood(name, next, `${name} now draws ${typeTitle(type)}`);
    };
    return h(
      "div",
      { class: "style-tiles", role: "group", "aria-label": `${name} abstract art` },
      this.images.types.map((type) =>
        h(
          "button",
          { type: "button", class: "style-tile", "aria-pressed": String(type === now), onclick: () => type !== now && save(type) },
          sceneThumb(this.artUrl(name, record, type)),
          h("span", null, type === builtin ? `${typeTitle(type)} (built in)` : typeTitle(type)),
        ),
      ),
    );
  }
}
