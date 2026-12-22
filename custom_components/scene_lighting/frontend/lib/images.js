// Scene image logic with no DOM: URLs, the image setting, focal maths and
// upload error text. Mirrors catalogue/schema.py ImageSetting.

export const IMAGE_URL = "/api/scene_lighting/image";
export const UPLOAD_PATH = `${IMAGE_URL}/upload`;
export const MAX_UPLOAD_BYTES = 20 * 1024 * 1024;
export const UPLOAD_TYPES = ["image/jpeg", "image/png", "image/webp"];
export const DEFAULT_FOCAL = [0.5, 0.5];

export const VARIANTS = { PHOTO: "photo", PRESET: "preset", ABSTRACT: "abstract" };

// `/api/scene_lighting/image/<size>/<scene>`. The revision busts the browser
// cache after an upload or an edit. `query` takes `variant` and `type`.

export function imagePath(size, scene, revision, query = {}) {
  const params = new URLSearchParams(Object.entries({ ...query, v: revision }).filter(([, value]) => value));
  const path = `${IMAGE_URL}/${size}/${encodeURIComponent(scene)}`;
  return params.size ? `${path}?${params}` : path;
}

export const typeTitle = (type) => type.charAt(0).toUpperCase() + type.slice(1).replaceAll("_", " ");

// The abstract type a mood draws: its own, else the built-in one for its
// name. `images` is the answer of `images/list`.

export function builtinType(mood, images) {
  return images?.mood_types?.[mood] || images?.default_type || "";
}

export function moodType(mood, record, images) {
  return record?.art || builtinType(mood, images);
}

export function svgDataUrl(svg) {
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}

const sameFocal = (a, b) => a[0] === b[0] && a[1] === b[1];

// The stored form: only fields off their default.

export function normaliseImage(image) {
  const out = {};
  if (!image) return out;
  if (Array.isArray(image.focal) && !sameFocal(image.focal, DEFAULT_FOCAL)) out.focal = [image.focal[0], image.focal[1]];
  return out;
}

export function validateImage(path, image) {
  const errors = [];
  if (!image) return errors;
  if (image.focal !== undefined) {
    const ok = Array.isArray(image.focal) && image.focal.length === 2 && image.focal.every((v) => typeof v === "number" && v >= 0 && v <= 1);
    if (!ok) errors.push({ path: `${path}.focal`, message: "expected [x, y], each from 0 to 1" });
  }
  return errors;
}

export function focalOf(image) {
  return Array.isArray(image?.focal) ? image.focal : DEFAULT_FOCAL;
}

// CSS `object-position` for a focal point. The server crops the same way.

export function objectPosition(focal) {
  return `${+(focal[0] * 100).toFixed(1)}% ${+(focal[1] * 100).toFixed(1)}%`;
}

// A click in a box that shows the whole image with `object-fit: contain`, as
// a focal point. Null when the click lands on the letterbox.

export function focalFromPoint(x, y, boxW, boxH, natW, natH) {
  if (!boxW || !boxH || !natW || !natH) return null;
  const scale = Math.min(boxW / natW, boxH / natH);
  const w = natW * scale;
  const h = natH * scale;
  const fx = (x - (boxW - w) / 2) / w;
  const fy = (y - (boxH - h) / 2) / h;
  if (fx < 0 || fx > 1 || fy < 0 || fy > 1) return null;
  const round = (v) => Math.round(v * 1000) / 1000;
  return [round(fx), round(fy)];
}

// Arrow keys move the focal point by 5 % of the image, or 1 % with Shift.
// Null for any other key.

export const FOCAL_STEP = 0.05;
export const FOCAL_FINE_STEP = 0.01;
const FOCAL_KEYS = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
const clampFocal = (v) => Math.round(Math.min(1, Math.max(0, v)) * 1000) / 1000;

export function nudgeFocal(focal, key, fine) {
  const move = FOCAL_KEYS[key];
  if (!move) return null;
  const step = fine ? FOCAL_FINE_STEP : FOCAL_STEP;
  return [clampFocal(focal[0] + move[0] * step), clampFocal(focal[1] + move[1] * step)];
}

// The focal point as whole percents for the number inputs, and back.
// An empty or non-numeric field keeps the current value.

export function focalPercent(focal) {
  return [Math.round(focal[0] * 100), Math.round(focal[1] * 100)];
}

export function focalFromPercent(focal, axis, text) {
  const value = Number.parseFloat(text);
  if (!Number.isFinite(value)) return focal;
  const next = [...focal];
  next[axis] = clampFocal(value / 100);
  return next;
}

export function focalLabel(focal) {
  const [x, y] = focalPercent(focal);
  return `Focal point ${x} % across, ${y} % down. Arrow keys move it; Shift moves it in small steps.`;
}

// Where the focal marker sits in that box, in percent of the box.

export function markerPosition(focal, boxW, boxH, natW, natH) {
  if (!boxW || !boxH || !natW || !natH) return { left: 50, top: 50 };
  const scale = Math.min(boxW / natW, boxH / natH);
  const w = natW * scale;
  const h = natH * scale;
  return { left: (((boxW - w) / 2 + focal[0] * w) / boxW) * 100, top: (((boxH - h) / 2 + focal[1] * h) / boxH) * 100 };
}

// A file the server would refuse, as a message, or null.

export function uploadProblem(file) {
  if (!file) return "Pick a file.";
  if (!UPLOAD_TYPES.includes(file.type)) return "Pick a JPEG, PNG or WebP image.";
  if (file.size > MAX_UPLOAD_BYTES) return `The file is larger than ${MAX_UPLOAD_BYTES / (1024 * 1024)} MB.`;
  return null;
}

export function uploadErrorText(status, body) {
  if (body?.message) return body.message;
  if (status === 401) return "Only an administrator can upload images.";
  if (status === 413) return "The file is too large.";
  return `The upload failed (HTTP ${status}).`;
}
