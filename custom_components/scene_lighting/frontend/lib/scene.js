// Scene and WLED role map logic with no DOM: validation that mirrors
// catalogue/schema.py, colour conversion, and role map keys.

export const ROLES = ["featured", "ambient", "functional"];
const ENTITY_ID = /^[a-z0-9_]+\.[a-z0-9_]+$/;

const isInt = (v) => typeof v === "number" && Number.isInteger(v);

function intIn(errors, path, value, lo, hi) {
  if (!isInt(value)) errors.push({ path, message: `expected a whole number, got ${JSON.stringify(value)}` });
  else if (value < lo || value > hi) errors.push({ path, message: `${value} is outside ${lo}-${hi}` });
}

function channels(errors, path, value, count) {
  if (!Array.isArray(value) || value.length !== count) {
    errors.push({ path, message: `expected a list of ${count} channels` });
    return;
  }
  value.forEach((c, i) => intIn(errors, `${path}[${i}]`, c, 0, 255));
}

// Errors as {path, message}, with paths spelled like the server's
// (`scenes.<name>.bri`), so server and client errors land on the same field.

export function validateScene(name, record) {
  const at = `scenes.${name}`;
  const errors = [];
  if (!name || !String(name).trim()) errors.push({ path: "name", message: "a scene needs a name" });
  if (typeof record.sp_preset_id !== "string") errors.push({ path: `${at}.sp_preset_id`, message: "expected text" });
  intIn(errors, `${at}.bri`, record.bri, 0, 255);
  intIn(errors, `${at}.warm`, record.warm, 0, 100);
  (record.lights || []).forEach((xy, i) => {
    for (const axis of ["x", "y"]) {
      const v = xy?.[axis];
      if (typeof v !== "number" || Number.isNaN(v) || v < 0 || v > 1) errors.push({ path: `${at}.lights[${i}].${axis}`, message: "expected a number from 0 to 1" });
    }
  });
  (record.rgb || []).forEach((c, i) => channels(errors, `${at}.rgb[${i}]`, c, 3));
  if (record.dominant && record.dominant.length) channels(errors, `${at}.dominant`, record.dominant, 3);
  for (const [entity, effect] of Object.entries(record.effects || {})) {
    if (!ENTITY_ID.test(entity)) errors.push({ path: `${at}.effects`, message: `${JSON.stringify(entity)} is not an entity id` });
    if (typeof effect !== "string" || !effect) errors.push({ path: `${at}.effects.${entity}`, message: "expected an effect name" });
  }
  return errors;
}

export function validateRole(path, cfg) {
  const errors = [];
  for (const key of ["effect", "palette"]) {
    if (typeof cfg[key] !== "string" || !cfg[key]) errors.push({ path: `${path}.${key}`, message: `missing ${key}` });
  }
  intIn(errors, `${path}.brightness`, cfg.brightness, 0, 255);
  for (const key of ["speed", "intensity"]) if (cfg[key] !== undefined && cfg[key] !== null) intIn(errors, `${path}.${key}`, cfg[key], 0, 255);
  if (cfg.color !== undefined && cfg.color !== null) channels(errors, `${path}.color`, cfg.color, 4);
  return errors;
}

export function validateRoleSet(path, roles) {
  const errors = [];
  for (const [role, cfg] of Object.entries(roles)) {
    if (!ROLES.includes(role)) errors.push({ path, message: `unknown field(s) ${role}` });
    else errors.push(...validateRole(`${path}.${role}`, cfg));
  }
  return errors;
}

// A role a scene's map leaves out takes the entry of defaults.wled_roles.
// The default map itself needs all three.

export function missingRoles(roles) {
  return ROLES.filter((r) => !(r in roles));
}

export function validateDefaultRoles(roles) {
  const missing = missingRoles(roles || {});
  const errors = missing.length ? [{ path: "defaults.wled_roles", message: `missing role(s) ${missing.join(", ")}; the default role map needs all of ${ROLES.join(", ")}` }] : [];
  return [...errors, ...validateRoleSet("defaults.wled_roles", roles || {})];
}

// A computed mood (the server lists them) takes no role map.

export function validateRoleKey(key, computedMoods = []) {
  const mood = String(key).split(" / ")[0];
  return computedMoods.includes(mood) ? [{ path: `wled_roles.${key}`, message: `the ${mood} mood is computed from the sun and takes no role map` }] : [];
}

// The stored form of a role config, in the schema's key order.

export function normaliseRole(cfg) {
  const out = { effect: cfg.effect, palette: cfg.palette };
  if (cfg.speed !== undefined && cfg.speed !== null) out.speed = cfg.speed;
  if (cfg.intensity !== undefined && cfg.intensity !== null) out.intensity = cfg.intensity;
  out.brightness = cfg.brightness;
  if (cfg.color !== undefined && cfg.color !== null) out.color = [...cfg.color];
  return out;
}

export function roleKey(mood, scene) {
  return `${mood} / ${scene}`;
}

export function roleKeysForScene(keys, scene) {
  const suffix = ` / ${scene}`;
  return keys.filter((k) => k.endsWith(suffix));
}

export function moodsOfScene(moods, scene) {
  return Object.entries(moods)
    .filter(([, m]) => (m.scenes || []).includes(scene))
    .map(([name]) => name);
}

// "scenes.Relax.bri: 999 is outside 0-255" -> {path, message}

export function parseServerError(text) {
  const s = String(text || "");
  const i = s.indexOf(": ");
  return i > 0 ? { path: s.slice(0, i), message: s.slice(i + 2) } : { path: "", message: s };
}

// Field errors for one path prefix, for inline display.

export function errorsAt(errors, path) {
  return errors.filter((e) => e.path === path).map((e) => e.message);
}

// --- Colour -------------------------------------------------------------------

export function rgbToHex(rgb) {
  return "#" + rgb.slice(0, 3).map((c) => Math.max(0, Math.min(255, Math.round(c))).toString(16).padStart(2, "0")).join("");
}

export function hexToRgb(hex) {
  const m = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hex);
  return m ? [parseInt(m[1], 16), parseInt(m[2], 16), parseInt(m[3], 16)] : null;
}

const toLinear = (c) => {
  const v = c / 255;
  return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
};
const toGamma = (v) => (v <= 0.0031308 ? 12.92 * v : 1.055 * v ** (1 / 2.4) - 0.055);

// sRGB to CIE 1931 xy, rounded to 4 places as the catalogue stores it.

export function rgbToXy(rgb) {
  const [r, g, b] = rgb.map(toLinear);
  const X = r * 0.4124 + g * 0.3576 + b * 0.1805;
  const Y = r * 0.2126 + g * 0.7152 + b * 0.0722;
  const Z = r * 0.0193 + g * 0.1192 + b * 0.9505;
  const sum = X + Y + Z;
  if (sum === 0) return { x: 0.3127, y: 0.329 };
  const round = (v) => Math.round(v * 10000) / 10000;
  return { x: round(X / sum), y: round(Y / sum) };
}

// CIE xy at full luminance to an sRGB swatch, for display only.

export function xyToRgb({ x, y }) {
  if (!y) return [0, 0, 0];
  const Y = 1;
  const X = (x * Y) / y;
  const Z = ((1 - x - y) * Y) / y;
  let r = X * 3.2406 - Y * 1.5372 - Z * 0.4986;
  let g = -X * 0.9689 + Y * 1.8758 + Z * 0.0415;
  let b = X * 0.0557 - Y * 0.204 + Z * 1.057;
  const peak = Math.max(r, g, b, 1e-9);
  [r, g, b] = [r, g, b].map((v) => Math.max(0, v / peak));
  return [r, g, b].map((v) => Math.round(255 * Math.max(0, Math.min(1, toGamma(v)))));
}

// The schema's default scene source. The catalogue stores only other sources.

export const DEFAULT_SOURCE = "scene_presets";

export function sceneSource(record) {
  return record?.source || DEFAULT_SOURCE;
}

// A scene made in the panel is custom.

export function blankScene() {
  return { sp_preset_id: "", bri: 128, warm: 0, lights: [], rgb: [], source: "custom" };
}

// The stored form of a scene, with optional fields left out when empty.

export function normaliseScene(record) {
  const out = {
    sp_preset_id: record.sp_preset_id ?? "",
    bri: record.bri,
    warm: record.warm,
    lights: (record.lights || []).map((xy) => ({ x: xy.x, y: xy.y })),
    rgb: (record.rgb || []).map((c) => [...c]),
  };
  if (record.dominant && record.dominant.length) out.dominant = [...record.dominant];
  if (record.effects && Object.keys(record.effects).length) out.effects = { ...record.effects };
  if (sceneSource(record) !== DEFAULT_SOURCE) out.source = record.source;
  return out;
}

// The image URL of a scene from defaults.panel: an override, else the
// template with the URL-encoded name, else none.

export function sceneImageUrl(panel, name) {
  const own = panel?.scene_image_overrides?.[name];
  if (own) return own;
  const template = panel?.scene_image_url || "";
  return template.includes("{scene}") ? template.split("{scene}").join(encodeURIComponent(name)) : "";
}

export function hasSceneImages(panel) {
  return Boolean(panel?.scene_image_url) || Object.keys(panel?.scene_image_overrides || {}).length > 0;
}
