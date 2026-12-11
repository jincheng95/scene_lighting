// The scene editor's Image section: the served hero, the image mode and wave
// style, photo upload and removal, and the focal point.
//
// The mode, style and focal point are part of the scene draft and save with
// it. Upload and removal act at once. Wave previews come from the
// `images/preview` command and follow unsaved palette edits.

import { button } from "../lib/controls.js";
import { debounce, field, h, replace } from "../lib/dom.js";
import {
  SCENE_MODE_CHOICES,
  STYLES,
  UPLOAD_TYPES,
  effectiveMode,
  effectiveStyle,
  focalFromPercent,
  focalFromPoint,
  focalLabel,
  focalOf,
  focalPercent,
  markerPosition,
  nudgeFocal,
  objectPosition,
  servesPhoto,
  styleTitle,
  svgDataUrl,
  uploadProblem,
} from "../lib/images.js";

const HOUSE_MODE_TEXT = { auto: "photo when there is one, else waves", photo: "photo when there is one, else waves", waves: "waves" };

export class ImageCard {
  // `host` is the scene editor: name, draft, isNew, data, images, ctx, changed() and reloadImages().

  constructor(host) {
    this.host = host;
    this.el = h("div", { class: "card image-card" });
    this.art = { key: null, thumb: {}, hero: {} };
    this.refreshArt = debounce(() => this.loadArt(), 250);
    this.uploading = false;
    this.error = "";
  }

  get draft() {
    return this.host.draft;
  }

  get panel() {
    return this.host.data.defaults?.panel;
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

  artKey() {
    return JSON.stringify([this.host.name || "New scene", this.draft.rgb || []]);
  }

  // Wave previews for the draft palette, fetched once per scene and palette.

  async loadArt() {
    const rgb = this.draft.rgb || [];
    const name = this.host.name || "New scene";
    const key = this.artKey();
    if (key === this.art.key) return;
    try {
      const [thumb, hero] = await Promise.all([this.host.ctx.api.previewArt(name, rgb, "thumb"), this.host.ctx.api.previewArt(name, rgb, "hero")]);
      const urls = (svg) => Object.fromEntries(Object.entries(svg).map(([style, text]) => [style, svgDataUrl(text)]));
      this.art = { key, thumb: urls(thumb.svg), hero: urls(hero.svg) };
    } catch {
      return;
    }
    this.paintArt();
  }

  // Set every wave image from the cache, without touching layout.

  paintArt() {
    if (this.art.key !== this.artKey()) return;
    for (const img of this.el.querySelectorAll("img[data-art]")) {
      const [size, which] = img.dataset.art.split(":");
      const style = which === "house" ? effectiveStyle({}, this.panel) : which === "effective" ? effectiveStyle(this.image(), this.panel) : which;
      const url = this.art[size][style];
      if (url && img.getAttribute("src") !== url) img.src = url;
    }
  }

  // The hero shows what the scene serves: the photo cropped at the draft
  // focal point, the same crop the server makes, or the wave art.

  preview(size) {
    const info = this.info;
    const box = h("span", { class: size === "hero" ? "hero-box" : "thumb crop", "aria-hidden": "true" });
    if (servesPhoto(this.image(), this.panel, info?.photo)) {
      const img = h("img", { src: this.host.ctx.api.imageUrl("full", this.host.name, info.revision), alt: "", decoding: "async", "data-crop": "" });
      img.style.objectPosition = objectPosition(focalOf(this.image()));
      box.append(img);
    } else {
      box.append(h("img", { alt: "", decoding: "async", "data-art": `${size}:effective` }));
    }
    return box;
  }

  render() {
    const img = this.image();
    const info = this.info;
    const house = this.panel || {};
    const mode = h(
      "select",
      {
        "aria-label": "Image",
        onchange: (ev) => {
          this.setImage({ mode: ev.target.value });
          this.render();
        },
      },
      SCENE_MODE_CHOICES.map((c) =>
        h("option", { value: c.value, selected: (img.mode || "auto") === c.value }, c.value === "auto" ? `${c.title} (${HOUSE_MODE_TEXT[house.image_mode || "auto"]})` : c.title),
      ),
    );
    const tiles = h(
      "div",
      { class: "style-tiles", role: "group", "aria-label": "Wave style" },
      ["", ...STYLES].map((style) =>
        h(
          "button",
          {
            type: "button",
            class: "style-tile",
            "aria-pressed": String((img.style || "") === style),
            onclick: () => {
              this.setImage({ style });
              this.render();
            },
          },
          h("span", { class: "thumb" }, h("img", { alt: "", decoding: "async", "data-art": `thumb:${style || "house"}` })),
          h("span", null, style ? styleTitle(style) : `House (${styleTitle(effectiveStyle({}, house))})`),
        ),
      ),
    );
    replace(
      this.el,
      h("h2", null, "Image"),
      h("div", { class: "row image-previews" }, this.preview("hero"), this.preview("thumb")),
      h(
        "p",
        { class: "muted" },
        servesPhoto(img, house, info?.photo) ? "Serves the photo, cropped at the focal point." : info?.photo ? "Serves wave art; the photo stays stored." : "Serves wave art drawn from the palette.",
      ),
      field("Image", mode, effectiveMode(img, house) === "waves" ? null : "A scene without a photo shows wave art in every mode."),
      h("div", { class: "field" }, h("span", { class: "field-label" }, "Wave style"), tiles, h("span", { class: "help" }, "Drawn from the palette above. Unsaved colours show here at once.")),
      this.photoSection(),
    );
    this.paintArt();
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
        info?.photo ? button("Remove photo", () => this.remove(), "danger", { disabled: this.uploading }) : null,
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
    if (!window.confirm(`Remove the photo of ${this.host.name}? The scene shows wave art instead.`)) return;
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
