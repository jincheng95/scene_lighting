// What an area id stands for. Painters and logs name a lighting area by its
// key or by one of its Home Assistant areas, so a lookup accepts both.

// `key` is the lighting area, or empty when no lighting area holds the zone.

export function placeOf(id, lightingAreas = {}, haAreas = {}) {
  const record = lightingAreas[id];
  if (record) {
    const zone = haAreas[id] ? id : record.ha_areas?.[0] || "";
    return { id, key: id, zone, name: record.name, icon: haAreas[zone]?.icon || null };
  }
  const area = haAreas[id];
  if (!area) return null;
  return { id, key: lightingKey(id, lightingAreas), zone: id, name: area.name, icon: area.icon || null };
}

export function lightingKey(zone, lightingAreas = {}) {
  return Object.keys(lightingAreas).find((key) => (lightingAreas[key].ha_areas || []).includes(zone)) || "";
}

// Every light a decision names, in first-seen order. Service names are not lights.

export function lightsIn(decision) {
  const found = new Set();
  const walk = (value) => {
    if (typeof value === "string") for (const part of value.split(",")) /^light\.[a-z0-9_]+$/.test(part.trim()) && found.add(part.trim());
    else if (Array.isArray(value)) value.forEach(walk);
    else if (value && typeof value === "object") for (const [k, v] of Object.entries(value)) if (k !== "service") walk(k), walk(v);
  };
  walk([decision.inputs, decision.read, decision.calls]);
  return [...found];
}

// The areas a decision names: its own, then any in its inputs.

export function placesIn(decision, lightingAreas, haAreas) {
  const out = [];
  for (const id of [decision.area, decision.inputs?.area_name, decision.inputs?.area_id, decision.inputs?.area]) {
    const place = typeof id === "string" ? placeOf(id, lightingAreas, haAreas) : null;
    if (place && !out.some((p) => p.id === place.id)) out.push(place);
  }
  return out;
}

// Cards by floor, lowest first, with areas on no floor last. A lighting area
// sits on the floor of its first zone. `extras` are areas with no scenes.

export function byFloor(lightingAreas, haAreas, floors, extras) {
  const floorOf = Object.fromEntries(haAreas.map((a) => [a.area_id, a.floor_id || ""]));
  const known = [...floors].sort((a, b) => (a.level ?? 99) - (b.level ?? 99) || a.name.localeCompare(b.name));
  const groups = [...known, { floor_id: "", name: "", icon: null }].map((floor) => ({ floor, keys: [], areas: [] }));
  const group = (id) => groups.find((g) => g.floor.floor_id === id) || groups[groups.length - 1];
  for (const [key, record] of Object.entries(lightingAreas)) group(floorOf[record.ha_areas?.[0]] || "").keys.push(key);
  for (const area of haAreas) if (extras.includes(area.area_id)) group(area.floor_id || "").areas.push(area);
  return groups.filter((g) => g.keys.length || g.areas.length);
}
