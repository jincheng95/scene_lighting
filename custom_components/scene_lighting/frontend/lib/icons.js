// Entity, area, floor and mood icons. On a Home Assistant page `ha-icon` draws any mdi
// name. Elsewhere, as in the dev harness, a fixed inline path stands in.
// Both sit in a box of fixed size, so the swap never moves the layout.

const NS = "http://www.w3.org/2000/svg";

// Stand-ins: a bulb (mdi:lightbulb) and a dashed square for an area.

const BULB = "M12,2A7,7 0 0,0 5,9C5,11.38 6.19,13.47 8,14.74V17A1,1 0 0,0 9,18H15A1,1 0 0,0 16,17V14.74C17.81,13.47 19,11.38 19,9A7,7 0 0,0 12,2M9,21A1,1 0 0,0 10,22H14A1,1 0 0,0 15,21V20H9V21Z";
const AREA = "M9,3V5H7V3H9M13,3V5H11V3H13M17,3V5H15V3H17M5,3V5H3V3H5M21,3V5H19V3H21M21,7V9H19V7H21M21,11V13H19V11H21M21,15V17H19V15H21M21,19V21H19V19H21M17,19V21H15V19H17M13,19V21H11V19H13M9,19V21H7V19H9M5,19V21H3V19H5M5,15V17H3V15H5M5,11V13H3V11H5M5,7V9H3V7H5M17,7H7V17H17V7Z";

export function svgPath(d) {
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const p = document.createElementNS(NS, "path");
  p.setAttribute("d", d);
  svg.append(p);
  return svg;
}

// A mood's icon when its record sets none.

const MOOD_ICONS = {
  Adaptive: "mdi:sun-angle",
  Halloween: "mdi:halloween",
  Christmas: "mdi:pine-tree",
  Cozy: "mdi:fireplace",
  Lush: "mdi:forest",
  Dreamy: "mdi:cloud",
  Luxurious: "mdi:diamond",
  Romantic: "mdi:heart",
  Sunrise: "mdi:weather-sunset-up",
  Refreshing: "mdi:flower",
  Peaceful: "mdi:waves",
  Pure: "mdi:water",
  Wanderlust: "mdi:compass",
  Rustic: "mdi:leaf",
  Winter: "mdi:snowflake",
  Party: "mdi:party-popper",
  Sports: "mdi:stadium",
  Occasions: "mdi:calendar-star",
  Serenity: "mdi:moon-waning-crescent",
  Vibrant: "mdi:lightning-bolt",
  Futuristic: "mdi:atom",
};

const MOOD_FALLBACK = "mdi:layers";

function iconBox(name, fallback) {
  const box = document.createElement("span");
  box.className = "icon-box";
  box.setAttribute("aria-hidden", "true");
  if (name && customElements.get("ha-icon")) {
    const el = document.createElement("ha-icon");
    el.setAttribute("icon", name);
    box.append(el);
  } else {
    box.append(svgPath(fallback));
  }
  return box;
}

// The icon a light shows: its own when set, else one for its kind.

export function lightIconName(light, hass) {
  const own = hass?.states?.[light.entity_id]?.attributes?.icon || light.icon;
  if (own) return own;
  if (light.group) return "mdi:lightbulb-group";
  if (light.wled) return "mdi:led-strip-variant";
  return "mdi:lightbulb";
}

export function areaIconName(area, hass) {
  return (area.area_id && hass?.areas?.[area.area_id]?.icon) || area.icon || "mdi:texture-box";
}

export function moodIconName(mood, record) {
  return record?.icon || MOOD_ICONS[mood] || MOOD_FALLBACK;
}

export function floorIconName(floor) {
  if (floor?.icon) return floor.icon;
  const level = floor?.level;
  if (level === null || level === undefined) return "mdi:home-floor-a";
  if (level < 0) return "mdi:home-floor-negative-1";
  return level > 3 ? "mdi:home-floor-a" : `mdi:home-floor-${level}`;
}

export function icon(name) {
  return iconBox(name, AREA);
}

export function moodIcon(mood, record) {
  return iconBox(moodIconName(mood, record), AREA);
}

export function floorIcon(floor) {
  return iconBox(floorIconName(floor), AREA);
}

export function lightIcon(light, hass) {
  return iconBox(lightIconName(light, hass), BULB);
}

export function areaIcon(area, hass) {
  return iconBox(areaIconName(area, hass), AREA);
}
