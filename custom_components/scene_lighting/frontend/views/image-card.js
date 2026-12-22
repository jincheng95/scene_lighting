// The scene editor's Image section: the served photo and the abstract art,
// photo upload and removal, and the focal point.
//
// The focal point is part of the scene draft and saves with it. Upload and
// removal act at once. The art follows unsaved palette edits.

import { button, linkChip } from "../lib/controls.js";
import { debounce, field, h, replace } from "../lib/dom.js";
import {
  UPLOAD_TYPES,
  VARIANTS,
  focalFromPercent,
  focalFromPoint,
  focalLabel,
  focalOf,
  focalPercent,
  markerPosition,
  moodType,
  nudgeFocal,
  objectPosition,
  svgDataUrl,
  typeTitle,
  uploadProblem,
} from "../lib/images.js";

export class ImageCard {
  // `host` is the scene editor: name, draft, isNew, data, images, ctx, changed() and reloadImages().

  constructor(host) {
    this.host = host;
    this.el = h("div", { class: "card image-card" });
    this.art = { key: null, url: "" };
    this.refreshArt = debounce(() => this.loadArt(), 250);
    this.uploading = false;
    this.error = "";
  }

  get draft() {
    return this.host.draft;
  }

  get info() {
    return this.host.images?.images?.[this.host.name] || null;
  }

  image() {
    return this.draft.image || {};
  }

  setImage(patch) {
    const next = { ...this.image(), ...patch };
    this.draft.image = next;
    this.host.changed();
  }

  // The mood the scene is in decides the type.

  get mood() {
    const moods = this.host.data.moods || {};
    return Object.keys(moods).find((m) => (moods[m].scenes || []).includes(this.host.name)) || this.host.mood || "";
  }

  get type() {
    return moodType(this.mood, this.host.data.moods?.[this.mood], this.host.images);
  }

  // Art for the draft palette, fetched once per scene, type and palette.

  async loadArt() {
    const rgb = this.draft.rgb || [];
    const name = this.host.name || "New scene";
    const type = this.type;
    const key = JSON.stringify([name, type, rgb]);
    if (key === this.art.key || !type) return;
    try {
      this.art = { key, url: svgDataUrl(await this.host.ctx.api.previewArt(name, type, rgb, "hero")) };
    } catch {
      return;
    }
    for (const img of this.el.querySelectorAll("img[data-art]")) img.src = this.art.url;
  }

  // The photo cropped at the draft focal point, the same crop the server makes.

  crop(cls) {
    const img = h("img", { src: this.host.ctx.api.imageUrl("full", this.host.name, this.info.revision), alt: "", decoding: "async", "data-crop": "" });
    img.style.objectPosition = objectPosition(focalOf(this.image()));
    return h("span", { class: cls, "aria-hidden": "true" }, img);
  }

  // The photo the scene had first, as `?variant=preset` serves it.

  presetThumb() {
    const src = this.host.ctx.api.imageUrl("thumb", this.host.name, this.info.revision, { variant: VARIANTS.PRESET });
    return h("span", { class: "thumb crop", "aria-hidden": "true" }, h("img", { src, alt: "", decoding: "async" }));
  }

  render() {
    const photo = this.info?.photo;
    const art = h("span", { class: photo ? "thumb crop" : "hero-box", "aria-hidden": "true" }, h("img", { alt: "", decoding: "async", "data-art": "", src: this.art.url || null }));
    const labelled = (el, text) => h("span", { class: "image-preview" }, el, h("span", { class: "help" }, text));
    const type = this.type ? typeTitle(this.type) : "";
    replace(
      this.el,
      h("h2", null, "Image"),
      h(
        "div",
        { class: "row image-previews" },
        photo ? [labelled(this.crop("hero-box"), "Banner"), labelled(this.crop("thumb crop"), "Thumbnail")] : null,
        this.info?.preset ? labelled(this.presetThumb(), "Before it was replaced") : null,
        labelled(art, photo ? "Abstract" : "Abstract, shown until the scene has a photo"),
      ),
      h(
        "div",
        { class: "row" },
        h("span", { class: "muted" }, this.mood ? `The ${this.mood} mood draws its abstract art as ${type}.` : `A scene in no mood draws its abstract art as ${type}.`),
        this.mood ? linkChip("Moods", () => this.host.ctx.open("moods", { mood: this.mood })) : null,
      ),
      this.photoSection(),
    );
    this.refreshArt();
  }

  photoSection() {
    const info = this.info;
    if (this.host.isNew) return h("p", { class: "muted" }, "Save the scene to add a photo.");
    const input = h("input", { type: "file", accept: UPLOAD_TYPES.join(","), hidden: true, onchange: (ev) => this.upload(ev.target.files?.[0]) });
    this.progressEl = h("progress", { max: 1, value: 0, hidden: !this.uploading, "aria-label": "Upload progress" });
    this.errorEl = h("span", { class: "field-error", role: "alert" }, this.error);
    return h(
      "div",
      { class: "field" },
      h("span", { class: "field-label" }, "Photo"),
      info?.photo ? this.focalPicker() : null,
      h(
        "div",
        { class: "row" },
        input,
        button(info?.photo ? "Replace photo" : "Upload photo", () => input.click(), "", { disabled: this.uploading }),
        info?.photo ? button(info.preset ? "Bring back the old photo" : "Remove photo", () => this.remove(), "danger", { disabled: this.uploading }) : null,
        this.progressEl,
      ),
      this.errorEl,
      h("span", { class: "help" }, "JPEG, PNG or WebP up to 20 MB. The integration strips metadata and makes the thumb, hero and full sizes as the photo arrives."),
    );
  }

  // Click the photo, use the arrow keys on it, or type percents to set the
  // point every crop keeps in view.

  focalPicker() {
    const photo = h("img", { src: this.host.ctx.api.imageUrl("full", this.host.name, this.info.revision), alt: "", decoding: "async" });
    const mark = h("span", { class: "focal-mark", hidden: true });
    const box = h(
      "div",
      { class: "focal-box", role: "application", tabindex: 0, "aria-roledescription": "focal point picker", "aria-label": focalLabel(focalOf(this.image())), title: "Click to set the focal point" },
      photo,
      mark,
    );
    const [x, y] = focalPercent(focalOf(this.image()));
    const percent = (axis, value, label) =>
      field(label, h("input", { type: "number", min: 0, max: 100, step: 1, value, onchange: (ev) => apply(focalFromPercent(focalOf(this.image()), axis, ev.target.value)) }));
    const across = percent(0, x, "Across (%)");
    const down = percent(1, y, "Down (%)");
    const place = () => {
      if (!photo.naturalWidth) return;
      const pos = markerPosition(focalOf(this.image()), box.clientWidth, box.clientHeight, photo.naturalWidth, photo.naturalHeight);
      mark.style.left = `${pos.left}%`;
      mark.style.top = `${pos.top}%`;
      mark.hidden = false;
    };
    const apply = (focal) => {
      this.setImage({ focal });
      place();
      box.setAttribute("aria-label", focalLabel(focal));
      const [px, py] = focalPercent(focal);
      across.querySelector("input").value = px;
      down.querySelector("input").value = py;
      for (const crop of this.el.querySelectorAll("img[data-crop]")) crop.style.objectPosition = objectPosition(focal);
    };
    photo.addEventListener("load", place);
    box.addEventListener("click", (ev) => {
      const rect = box.getBoundingClientRect();
      const focal = focalFromPoint(ev.clientX - rect.left, ev.clientY - rect.top, rect.width, rect.height, photo.naturalWidth, photo.naturalHeight);
      if (focal) apply(focal);
    });
    box.addEventListener("keydown", (ev) => {
      const focal = nudgeFocal(focalOf(this.image()), ev.key, ev.shiftKey);
      if (!focal) return;
      ev.preventDefault();
      apply(focal);
    });
    return h(
      "div",
      null,
      box,
      h("div", { class: "row focal-inputs" }, across, down),
      h("span", { class: "help" }, "Click the photo, move the point with the arrow keys, or type percents. The thumb and hero crops keep this point in view. Saves with the scene."),
    );
  }

  async upload(file) {
    const problem = uploadProblem(file);
    if (problem) return this.fail(problem);
    this.uploading = true;
    this.error = "";
    this.render();
    try {
      await this.host.ctx.api.uploadImage(this.host.name, file, (share) => (this.progressEl.value = share));
      this.uploading = false;
      await this.host.reloadImages();
      this.host.ctx.toast(`Photo added to ${this.host.name}`);
    } catch (err) {
      this.uploading = false;
      this.fail(this.host.ctx.errorText(err));
    }
  }

  async remove() {
    const next = this.info?.preset ? "The old photo takes its place and keeps this focal point, so check its crop." : "The scene shows abstract art instead.";
    if (!window.confirm(`Remove the photo of ${this.host.name}? ${next}`)) return;
    try {
      await this.host.ctx.api.deleteImage(this.host.name);
    } catch (err) {
      return this.fail(this.host.ctx.errorText(err));
    }
    await this.host.reloadImages();
    this.host.ctx.toast(`Removed the photo of ${this.host.name}`);
  }

  fail(text) {
    this.error = text;
    this.render();
  }
}
