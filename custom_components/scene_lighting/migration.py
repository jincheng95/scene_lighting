"""Migration from legacy helpers to the integration's entities.

`replacements` lists each legacy helper the catalogue's lighting areas name,
with the entity or service that takes its place. `rewrite_automation` turns
one automation that reads or writes those helpers into one that uses the
entities. Both are pure; the tools in `tools/` read and write the files.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
import copy
from dataclasses import dataclass
import re
from typing import Any

from homeassistant.util import slugify

from .catalogue.schema import BOUND_KEYS, Catalogue
from .state.slots import WLED_TEXTS

# Entity names, as `strings.json` gives them.

NAMES = {
    "tracker": ("sensor", "active_lighting", "Active lighting"),
    "keep_on": ("switch", "light_keep_on", "Light keep on"),
    "keep_off": ("switch", "light_keep_off", "Light keep off"),
    "mood": ("select", "lighting_mood", "Lighting mood"),
    "scene": ("select", "lighting_scene", "Lighting scene"),
    "lux_threshold": ("number", "illuminance_threshold", "Illuminance threshold"),
    **{f"bound.{b}": ("number", f"adaptive_{b}", f"Adaptive {b.replace('_', ' ').replace('kelvin', 'Kelvin')}") for b in BOUND_KEYS},
}

INTERNAL = "internal"
TRIGGERS_THE_INTEGRATION_RUNS = ("_expire", "_vacancy_clear")


@dataclass(frozen=True, slots=True)
class Replacement:
    """One legacy helper and what replaces it."""

    legacy: str
    replacement: str
    kind: str
    area: str
    zone: str = ""
    note: str = ""


def entity_id(domain: str, device: str, name: str) -> str:
    """The id Home Assistant gives an entity named `<device> <name>`."""
    return f"{domain}.{slugify(f'{device} {name}')}"


def replacements(catalogue: Catalogue, zone_names: Mapping[str, str] | None = None) -> list[Replacement]:
    """Every legacy helper of every lighting area, then the shared helpers, with their replacements."""
    zone_names = zone_names or {}
    out: list[Replacement] = []
    for key, area in catalogue.areas.items():
        zoned = len(area.ha_areas) > 1

        def named(kind: str, zone: str = "") -> str:
            domain, _, label = NAMES[kind]
            prefix = f"{zone_names.get(zone, zone.replace('_', ' ').capitalize())} " if zoned and zone else ""
            return entity_id(domain, area.name, prefix + (label[0].lower() + label[1:] if prefix else label))

        legacy = area.legacy
        for kind in ("mood", "scene", "lux_threshold"):
            if kind in legacy:
                out.append(Replacement(legacy[kind], named(kind), kind, key))
        if "pre_sleep" in legacy:
            out.append(Replacement(legacy["pre_sleep"], INTERNAL, "pre_sleep", key, note="kept by the integration; scene_lighting.restore_pre_sleep"))
        for zone in area.ha_areas:
            for kind, field in (("tracker", "trackers"), ("keep_on", "keep_on"), ("keep_off", "keep_off")):
                if zone in legacy.get(field, {}):
                    out.append(Replacement(legacy[field][zone], named(kind, zone), kind, key, zone))
            for bound, helper in legacy.get("bounds", {}).get(zone, {}).items():
                out.append(Replacement(helper, named(f"bound.{bound}", zone), f"bound.{bound}", key, zone))
    pipeline = catalogue.defaults.pipeline
    if pipeline is not None:
        for name in WLED_TEXTS:
            out.append(Replacement(pipeline.helpers[name], INTERNAL, f"wled.{name}", "", note="scene_lighting.get_wled_bookkeeping / set_wled_bookkeeping"))
    if catalogue.defaults.area_state is not None:
        for mood, toggle in catalogue.defaults.area_state.randomizer.get("seasonal", {}).items():
            out.append(Replacement(toggle, INTERNAL, "season", "", note=f"the {mood} mood's window"))
    return out


def references(text: str, ids: list[str]) -> dict[str, list[int]]:
    """Line numbers on which each id appears as a whole id."""
    found: dict[str, list[int]] = {}
    for n, line in enumerate(text.splitlines(), 1):
        for entity in ids:
            if re.search(rf"(?<![\w.]){re.escape(entity)}(?![\w])", line):
                found.setdefault(entity, []).append(n)
    return found


# --- Automation rewrite -----------------------------------------------------------

SERVICE_DOMAINS = {"input_boolean": "switch", "input_select": "select", "input_number": "number"}


def _walk(node: Any, visit: Callable[[Any], Any]) -> Any:
    node = visit(node)
    if isinstance(node, dict):
        return {k: _walk(v, visit) for k, v in node.items()}
    if isinstance(node, list):
        return [_walk(v, visit) for v in node]
    return node


def _ids_of(step: Mapping[str, Any]) -> list[str]:
    target = step.get("target") or {}
    ids = target.get("entity_id", step.get("entity_id", (step.get("data") or {}).get("entity_id")))
    return [ids] if isinstance(ids, str) else list(ids or [])


def _uses_runner_trigger(conditions: Any, dropped: set[str]) -> bool:
    for condition in conditions if isinstance(conditions, list) else [conditions]:
        if isinstance(condition, Mapping) and condition.get("condition") == "trigger":
            ids = condition.get("id")
            ids = [ids] if isinstance(ids, str) else list(ids or [])
            if ids and all(i in dropped for i in ids):
                return True
    return False


def rewrite_automation(automation: Mapping[str, Any], swaps: list[Replacement], *, today: str, blank: str = "—", entities: bool = False) -> dict[str, Any]:
    """One automation on the integration's entities.

    - A tracker write becomes `scene_lighting.set_area_state` with the raw value.
    - A tracker read in a template reads the sensor's `tracker` attribute.
    - Helper ids become entity ids, and helper services the matching entity services.
    - A trigger on a mood or scene select drops `unknown` from `not_from`,
      because the integration's select never passes through it.
    - A wait on the blank scene option waits on `unknown` instead.
    - With `entities`, the expiry and vacancy triggers and the branches that
      only they reach go, because the integration runs those timers under
      the `entities` backend. Without it they stay, for `mirror`.
    """
    trackers = {r.legacy: r for r in swaps if r.kind == "tracker"}
    selects = {r.legacy for r in swaps if r.kind in ("mood", "scene") and r.replacement != INTERNAL}
    replaced = {r.legacy: r.replacement for r in swaps if r.replacement != INTERNAL}
    order = sorted(replaced, key=len, reverse=True)
    out = copy.deepcopy(dict(automation))
    runs = [t.get("id") for t in out.get("triggers", []) if str(t.get("id", "")).endswith(TRIGGERS_THE_INTEGRATION_RUNS)]
    dropped = set(runs) if entities else set()
    out["triggers"] = [_select_trigger(t, selects) for t in out.get("triggers", []) if t.get("id") not in dropped]

    def prune(node: Any) -> Any:
        if isinstance(node, dict) and "choose" in node and isinstance(node["choose"], list):
            node = {**node, "choose": [b for b in node["choose"] if not _uses_runner_trigger(b.get("conditions", []), dropped)]}
        return node

    def step(node: Any) -> Any:
        if not isinstance(node, dict) or "action" not in node:
            return node
        domain, _, service = str(node["action"]).partition(".")
        ids = _ids_of(node)
        if domain == "input_text" and service == "set_value" and ids and all(i in trackers for i in ids):
            return {
                **{k: v for k, v in node.items() if k not in ("action", "target", "data", "entity_id")},
                "action": "scene_lighting.set_area_state",
                "data": {"area_name": trackers[ids[0]].zone, "value": (node.get("data") or {}).get("value")},
            }
        if domain in SERVICE_DOMAINS and ids and all(i in replaced for i in ids):
            return {**node, "action": f"{SERVICE_DOMAINS[domain]}.{service}"}
        return node

    def text(node: Any) -> Any:
        if not isinstance(node, str):
            return node
        for legacy, r in trackers.items():
            node = re.sub(rf"states\(\s*(['\"]){re.escape(legacy)}\1\s*\)", f"(state_attr('{r.replacement}', 'tracker') or 'unknown')", node)
        for legacy in order:
            node = re.sub(rf"(?<![\w.]){re.escape(legacy)}(?![\w])", replaced[legacy], node)
        return "unknown" if node == blank else node

    out = _walk(out, prune)
    out = _walk(out, step)
    out = _walk(out, text)
    timers = "expiry and vacancy timers removed, the integration runs them under the entities backend" if entities else "expiry and vacancy timers kept for the mirror backend"
    note = f"Scene Lighting migration ({today}): helpers replaced by the integration's entities; {timers}."
    out["description"] = f"{out.get('description', '')}\n\n{note}".strip()
    return out


def _select_trigger(trigger: Any, selects: set[str]) -> Any:
    """A state trigger on a mood or scene select, without `unknown` in `not_from`."""
    if not isinstance(trigger, dict) or "not_from" not in trigger:
        return trigger
    ids = trigger.get("entity_id")
    ids = [ids] if isinstance(ids, str) else list(ids or [])
    if not ids or not all(i in selects for i in ids):
        return trigger
    kept = [v for v in ([trigger["not_from"]] if isinstance(trigger["not_from"], str) else trigger["not_from"]) if v != "unknown"]
    return {k: (kept if k == "not_from" else v) for k, v in trigger.items() if k != "not_from" or kept}


def touches(automation: Mapping[str, Any], ids: list[str]) -> bool:
    """The automation names one of these ids anywhere."""
    found = False

    def look(node: Any) -> Any:
        nonlocal found
        if isinstance(node, str) and any(re.search(rf"(?<![\w.]){re.escape(i)}(?![\w])", node) for i in ids):
            found = True
        return node

    _walk(automation, look)
    return found
