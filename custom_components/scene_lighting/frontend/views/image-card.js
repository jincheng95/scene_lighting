// The scene editor's Image section: the served photo and the abstract art,
// photo upload and removal, and the crops.
//
// The crops are part of the scene draft and save with it. Upload and
// removal act at once. The art follows unsaved palette edits.

import { button, linkChip } from "../lib/controls.js";
import { debounce, field, h, replace } from "../lib/dom.js";
import {
  MAX_ZOOM,
  UPLOAD_TYPES,
  VARIANTS,
  boxStyle,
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
  thumbBox,
  thumbLabel,
  thumbOf,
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

  // The photo in its draft crop, the same crop the server makes.

  crop(cls, kind) {
    const img = h("img", { src: this.host.ctx.api.imageUrl("full", this.host.name, this.info.revision), alt: "", decoding: "async", "data-crop": kind });
    img.addEventListener("load", () => this.placeCrop(img));
    this.placeCrop(img);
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
        photo ? [labelled(this.crop("hero-box", "banner"), "Banner"), labelled(this.crop("thumb crop close", "thumb"), "Thumbnail")] : null,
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

  // Click the photo, use the arrow keys on it, or type percents. The banner
  // tab sets the point every crop keeps in view. The thumbnail tab sets the
  // middle and the zoom of the thumbnail's own closer frame.

  focalPicker() {
    const close = this.framing === "thumb";
    const photo = h("img", { src: this.host.ctx.api.imageUrl("full", this.host.name, this.info.revision), alt: "", decoding: "async" });
    const mark = h("span", { class: close ? "thumb-mark" : "focal-mark", hidden: true });
    const box = h("div", { class: "focal-box", role: "application", tabindex: 0, "aria-roledescription": close ? "thumbnail frame picker" : "focal point picker", title: close ? "Click to centre the thumbnail" : "Click to set the focal point" }, photo, mark);
    const thumb = () => thumbOf(this.image(), photo.naturalWidth, photo.naturalHeight);
    const point = () => (close ? thumb().slice(0, 2) : focalOf(this.image()));
    const number = (attrs) => h("input", { type: "number", ...attrs });
    const percent = (axis) => number({ min: 0, max: 100, step: 1, onchange: (ev) => move(focalFromPercent(point(), axis, ev.target.value)) });
    const across = percent(0);
    const down = percent(1);
    const zoom = h("input", { type: "range", min: 1, max: MAX_ZOOM, step: 0.05, oninput: (ev) => apply({ thumb: [...point(), Number(ev.target.value)] }) });
    const zoomText = h("output", { class: "muted" });
    const reset = button("Use the banner's point", () => apply({ thumb: undefined }));
    const show = () => {
      const [px, py] = focalPercent(point());
      across.value = px;
      down.value = py;
      box.setAttribute("aria-label", close ? thumbLabel(thumb()) : focalLabel(point()));
      zoom.value = thumb()[2];
      zoomText.textContent = `${thumb()[2].toFixed(2)}×`;
      reset.disabled = !this.image().thumb;
      this.showCrops();
      if (!photo.naturalWidth) return;
      const place = (p) => markerPosition(p, box.clientWidth, box.clientHeight, photo.naturalWidth, photo.naturalHeight);
      const frame = thumbBox(this.image(), photo.naturalWidth, photo.naturalHeight);
      const from = place(close ? [frame.x, frame.y] : point());
      mark.style.left = `${from.left}%`;
      mark.style.top = `${from.top}%`;
      if (close) {
        const to = place([frame.x + frame.w, frame.y + frame.h]);
        mark.style.width = `${to.left - from.left}%`;
        mark.style.height = `${to.top - from.top}%`;
      }
      mark.hidden = false;
    };
    const apply = (patch) => {
      this.setImage(patch);
      show();
    };
    const move = (at) => apply(close ? { thumb: [...at, thumb()[2]] } : { focal: at });
    photo.addEventListener("load", show);
    box.addEventListener("click", (ev) => {
      const rect = box.getBoundingClientRect();
      const at = focalFromPoint(ev.clientX - rect.left, ev.clientY - rect.top, rect.width, rect.height, photo.naturalWidth, photo.naturalHeight);
      if (at) move(at);
    });
    box.addEventListener("keydown", (ev) => {
      const at = nudgeFocal(point(), ev.key, ev.shiftKey);
      if (!at) return;
      ev.preventDefault();
      move(at);
    });
    show();
    const tab = (id, text) => h("button", { type: "button", class: "chip pick", "aria-pressed": String((this.framing || "banner") === id), onclick: () => this.frame(id) }, text);
    return h(
      "div",
      null,
      h("div", { class: "row framing", role: "group", "aria-label": "Crop to edit" }, tab("banner", "Banner"), tab("thumb", "Thumbnail")),
      box,
      h("div", { class: "row focal-inputs" }, field("Across (%)", across), field("Down (%)", down), close ? field("Zoom", h("span", { class: "row zoom" }, zoom, zoomText)) : null),
      close ? h("div", { class: "row" }, reset) : null,
      h(
        "span",
        { class: "help" },
        close
          ? "Zoom in until the subject reads at a glance in a small tile. The banner keeps its own crop. Saves with the scene."
          : "Click the photo, move the point with the arrow keys, or type percents. The banner keeps this point in view, and so does a thumbnail with no frame of its own. Saves with the scene.",
      ),
    );
  }

  frame(id) {
    this.framing = id;
    this.render();
    this.el.querySelector(`.framing [aria-pressed="true"]`)?.focus();
  }

  // The previews follow the draft crop.

  showCrops() {
    for (const img of this.el.querySelectorAll("img[data-crop]")) this.placeCrop(img);
  }

  placeCrop(img) {
    if (img.dataset.crop !== "thumb") {
      img.style.objectPosition = objectPosition(focalOf(this.image()));
    } else if (img.naturalWidth) {
      Object.assign(img.style, boxStyle(thumbBox(this.image(), img.naturalWidth, img.naturalHeight)));
    }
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
    const next = this.info?.preset ? "The old photo takes its place and keeps these crops, so check its crop." : "The scene shows abstract art instead.";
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
