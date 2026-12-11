"""Build catalogue sections from the live lighting scripts.

The importer reads plain dicts, as parsed from `scripts.yaml` and
`automations.yaml`, and never writes anywhere. It extracts:

- scenes from the `presets` table of `script.resolve_scene_preset`;
- the WLED role map and default roles from `script.resolve_wled_scene_effect`;
- PAL's sun sensor, bound helpers, hard defaults and LUT constants from the
  templates of `script.paint_adaptive_lighting`;
- moods, their order and scene order from the options manager automation's
  `presets_map` and `mood_options`;
- area helpers, keep maps, the randomizer tables and the scene browser
  tables from the mood, scene and scene browser scripts;
- lighting areas from the area helpers, the Sleep scene orchestrator's
  `area_map` and the controllers' illuminance triggers.

`script.resolve_wled_preset` holds no table; it reads the device's preset
list at run time, so it contributes nothing here.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator, Mapping
import re
from typing import Any

from .adaptive import BOUND_KEYS
from .catalogue.schema import Catalogue
from .const import SECTION_AREAS, SECTION_DEFAULTS, SECTION_MOODS, SECTION_SCENES, SECTION_WLED_ROLES
from .filters import to_int


class ImportFailed(ValueError):
    """The script text no longer has the shape the importer expects."""


def _strings(node: Any) -> Iterator[str]:
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from _strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from _strings(value)


def _variables_with(steps: list[Any], *names: str) -> dict[str, Any]:
    """The first `variables` block in a sequence that defines every name."""
    for step in steps or []:
        block = step.get("variables") if isinstance(step, dict) else None
        if isinstance(block, dict) and all(n in block for n in names):
            return block
    raise ImportFailed(f"no variables block defines {', '.join(names)}")


def import_scenes(resolve_scene_preset: Mapping[str, Any]) -> dict[str, Any]:
    """Scenes section from the `presets` table."""
    presets = _variables_with(resolve_scene_preset.get("sequence"), "presets")["presets"]
    scenes: dict[str, Any] = {}
    for name, row in presets.items():
        if not isinstance(name, str):
            raise ImportFailed(f"preset key {name!r} is not a string")
        record: dict[str, Any] = {
            "sp_preset_id": row.get("id", ""),
            "bri": to_int(row.get("bri", 0)),
            "warm": to_int(row.get("warm", 0)),
            "lights": row.get("lights", []),
            "rgb": row.get("rgb", []),
        }
        if row.get("dominant"):
            record["dominant"] = row["dominant"]
        if row.get("effects"):
            record["effects"] = row["effects"]
        extra = set(row) - {"id", "bri", "warm", "lights", "rgb", "dominant", "effects"}
        if extra:
            raise ImportFailed(f"preset {name!r} has unknown keys {sorted(extra)}")
        scenes[name] = record
    return scenes


def import_wled_roles(resolve_wled_scene_effect: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """(role map, default roles) from `scene_map` and `default_config`."""
    block = _variables_with(resolve_wled_scene_effect.get("sequence"), "scene_map", "default_config")
    for key in block["scene_map"]:
        if not isinstance(key, str):
            raise ImportFailed(f"scene_map key {key!r} is not a string")
    return dict(block["scene_map"]), dict(block["default_config"])


_SLUG_MAP = re.compile(r"\{%\s*set m = (\{.*?\})\s*%\}")
_AREA_HELPER = re.compile(r"set h = '([^']*)' ~ al_slug ~ '([^']*)'")
_GLOBAL_HELPER = re.compile(r"states\('([^']+)'\)\s*\|\s*int\((-?\d+)\)")
_SUN = re.compile(r"states\('([^']+)'\)\s*\|\s*float\((-?[\d.]+)\)")
_GREEN_GAIN = re.compile(r"set GG = ([\d.]+)")
_GAMMA = re.compile(r"set GAMMA = ([\d.]+)")

_BOUND_VARIABLES = dict(zip(BOUND_KEYS, ("bri_min", "bri_max", "k_min", "k_max"), strict=True))


def _one(pattern: re.Pattern[str], text: str, what: str) -> re.Match[str]:
    match = pattern.search(text)
    if match is None:
        raise ImportFailed(f"cannot find {what}")
    return match


def _number(text: str) -> int | float:
    value = float(text)
    return int(value) if value.is_integer() and "." not in text else value


def import_adaptive(paint_adaptive_lighting: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """(adaptive settings, LUT constants) from PAL's templates."""
    block = _variables_with(paint_adaptive_lighting.get("sequence"), "al_slug", "sp", *_BOUND_VARIABLES.values())
    aliases = ast.literal_eval(_one(_SLUG_MAP, block["al_slug"], "the al_slug map").group(1))
    area_helpers, global_helpers, fallback = {}, {}, {}
    for bound, variable in _BOUND_VARIABLES.items():
        text = block[variable]
        prefix, suffix = _one(_AREA_HELPER, text, f"the {variable} per-area helper").groups()
        area_helpers[bound] = f"{prefix}{{slug}}{suffix}"
        entity, default = _one(_GLOBAL_HELPER, text, f"the {variable} global helper").groups()
        global_helpers[bound] = entity
        fallback[bound] = int(default)
    sun_entity, sun_default = _one(_SUN, block["sp"], "the sun position sensor").groups()
    text = "\n".join(_strings(paint_adaptive_lighting.get("sequence")))
    lut = {
        "green_gain": float(_one(_GREEN_GAIN, text, "the LUT green gain").group(1)),
        "gamma": float(_one(_GAMMA, text, "the LUT gamma").group(1)),
    }
    adaptive = {
        "sun_position_entity": sun_entity,
        "sun_position_default": _number(sun_default),
        "area_helpers": area_helpers,
        "global_helpers": global_helpers,
        "fallback": fallback,
        "helper_slug_aliases": dict(aliases),
    }
    return adaptive, lut


_EXPRESSION = re.compile(r"\{\{(.*)\}\}", re.S)
_SEASONAL = re.compile(r"set seasonal = (.*?)%\}", re.S)


def import_moods(options_manager: Mapping[str, Any]) -> dict[str, Any]:
    """Moods section: `mood_options` order, seasonal flags and `presets_map` scene order.

    Moods in `presets_map` but not in `mood_options` follow in map order.
    """
    block = _variables_with(options_manager.get("actions"), "presets_map", "mood_options")
    template = block["mood_options"]
    seasonal_part = _one(_SEASONAL, template, "the seasonal mood list").group(1)
    seasonal = re.findall(r"\['([^']+)'\]", seasonal_part)
    expression = _one(_EXPRESSION, template.split("%}")[-1], "the mood list").group(1)
    order: list[str] = []
    for part in expression.split("+"):
        part = part.strip()
        order.extend(seasonal if part == "seasonal" else ast.literal_eval(part))
    presets_map = block["presets_map"]
    order.extend(m for m in presets_map if m not in order)
    moods: dict[str, Any] = {}
    for mood in order:
        record: dict[str, Any] = {"scenes": list(presets_map.get(mood, []))}
        if mood in seasonal:
            record["seasonal"] = True
        moods[mood] = record
    return moods


# --- House facts from the painter scripts ---------------------------------------

_MAP = r"set m = (\{.*?\})\s*%\}"
_TRACKER = re.compile(_MAP + r"(\S*?)\{\{\s*m\.get\(area_name, area_name\)\s*\}\}(\S*)")
_GROUP = re.compile(r"state_attr\('([^']+)' ~ slug ~ '([^']+)'")
_GROUP_PREFIX = re.compile(r"not e\.startswith\('([^']+)'\)")
_EXCLUDE = re.compile(r"area_name == '([^']+)' and not is_state\('([^']+)',\s*'([^']+)'\)\s*%\}\{\{\s*base \+ \['([^']+)'\]")
_MUTED = re.compile(
    r"area_name == '([^']+)' and effective_mood == '([^']+)' and effective_preset == '([^']+)'"
    r" and not is_state\('([^']+)',\s*'on'\).*?reject\('in',\s*(\[[^\]]*\])\)",
    re.S,
)
_SLEEP_CASE = re.compile(r"effective_preset == 'Sleep' and area_name != '([^']+)'")
_BOUND_ROW = re.compile(r"(?:if|elif) p == '([^']+)' %\}(?:\{% if area_name == '([^']+)' %\}(\d+)\{% else %\}(\d+)\{% endif %\}|(\d+))")
_STATES_SPLIT = re.compile(r"states\('([^']+)'\)\.split\('(.)'\)")
_IS_ON = re.compile(r"is_state\('([^']+)', 'on'\)")
_STATES_INT = re.compile(r"states\('([^']+)'\)\s*\|\s*int\(")

_OVERRIDE_VARIABLES = {"bri_min": "al_bri_min_ov", "bri_max": "al_bri_max_ov", "k_min": "al_k_min_ov", "k_max": "al_k_max_ov"}

# Pipeline steps the painters hand off, by live script key.

PIPELINE_SCRIPTS = (
    "paint_adaptive_lighting",
    "paint_area_matter_adaptive",
    "apply_scene_preset_body",
    "apply_wled_area",
    "wled_exact_preset_release",
    "start_dynamic_scene_async",
)


def _all_steps(node: Any) -> Iterator[Mapping[str, Any]]:
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _all_steps(value)
    elif isinstance(node, list):
        for value in node:
            yield from _all_steps(value)


def _preset_bounds(block: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """(scene rows, per-area rows) from AMAL's four `al_*_ov` templates."""
    rows: dict[str, dict[str, int]] = {}
    area_rows: dict[str, dict[str, dict[str, int]]] = {}
    for bound, variable in _OVERRIDE_VARIABLES.items():
        found = _BOUND_ROW.findall(block[variable])
        if not found:
            raise ImportFailed(f"cannot find the {variable} rows")
        for scene, area, area_value, other, plain in found:
            rows.setdefault(scene, dict.fromkeys(_OVERRIDE_VARIABLES, 0))[bound] = int(other or plain)
            if area:
                area_rows.setdefault(area, {}).setdefault(scene, {})[bound] = int(area_value)
    for area, scenes in area_rows.items():
        for scene, values in scenes.items():
            scenes[scene] = {**rows[scene], **values}
    return rows, area_rows


def import_areas(apply_magic_area_lighting: Mapping[str, Any]) -> dict[str, Any]:
    """The `areas` defaults record from AMAL's [0], [1] and [2] templates."""
    steps = apply_magic_area_lighting.get("sequence")
    scalars = _variables_with(steps, "exclude_list", "tracking_entity")
    atoms = _variables_with(steps, "area_light_entities", "al_candidates", "standalone_lights")
    resume = _variables_with(steps, "muted_suppress", *_OVERRIDE_VARIABLES.values())
    tracker = _one(_TRACKER, scalars["tracking_entity"], "the tracker template")
    groups = {}
    for name, variable in (("all_lights", "area_light_entities"), ("overhead_lights", "al_candidates"), ("accent_lights", "standalone_lights")):
        prefix, suffix = _one(_GROUP, atoms[variable], f"the {name} group").groups()
        groups[name] = f"{prefix}{{slug}}{suffix}"
    excludes = [
        {"area": area, "entity": entity, "unless_entity": sensor, "unless_state": state}
        for area, sensor, state, entity in _EXCLUDE.findall(scalars["exclude_list"])
    ]
    muted = [
        {"area": area, "mood": mood, "preset": preset, "keep": ast.literal_eval(keep), "bypass": bypass}
        for area, mood, preset, bypass, keep in _MUTED.findall(resume["muted_suppress"])
    ]
    text = "\n".join(_strings(steps))
    rows, area_rows = _preset_bounds(resume)
    return {
        "tracker": f"{tracker.group(2)}{{slug}}{tracker.group(3)}",
        "tracker_slug_aliases": ast.literal_eval(tracker.group(1)),
        "groups": groups,
        "group_slug_aliases": ast.literal_eval(_one(re.compile(_MAP), atoms["area_light_entities"], "the group slug map").group(1)),
        "group_prefix": _one(_GROUP_PREFIX, atoms["area_light_entities"], "the group prefix guard").group(1),
        "extra_excludes": excludes,
        "muted_suppress": muted,
        "sleep_scene_areas": sorted(set(_SLEEP_CASE.findall(text))),
        "preset_bounds": rows,
        "area_preset_bounds": area_rows,
    }


def import_pipeline(
    apply_scene_preset_body: Mapping[str, Any],
    wled_exact_preset_release: Mapping[str, Any],
    verify_area_lights_off: Mapping[str, Any],
    callers: tuple[Mapping[str, Any], ...] = (),
) -> dict[str, Any]:
    """The `pipeline` defaults record: helper ids, sub-step routes and the verify logger."""
    aspb = _variables_with(apply_scene_preset_body.get("sequence"), "external_change")
    dynamic = _variables_with(apply_scene_preset_body.get("sequence"), "dynamic_on", "dynamic_interval")
    release = _variables_with(wled_exact_preset_release.get("sequence")[0]["repeat"]["sequence"], "active")
    external = _one(_STATES_SPLIT, aspb["external_change"], "the external-change stamp").group(1)
    requests = [
        step["target"]["entity_id"]
        for step in _all_steps(apply_scene_preset_body.get("sequence"))
        if tuple(str(step.get("action")).split(".")) == ("input_text", "set_value") and "wled_preset.name" in str(step.get("data"))
    ]
    if len(requests) != 1:
        raise ImportFailed("cannot find the HA preset-request ledger")
    loggers = [
        step["data"]["logger"]
        for step in _all_steps(verify_area_lights_off.get("sequence"))
        if step.get("action") == "system_log.write"
    ]
    if len(loggers) != 1:
        raise ImportFailed("cannot find the verify logger")
    called = {
        step.get("action") or "" for source in (apply_scene_preset_body, *callers) for step in _all_steps(source.get("sequence"))
    } | {
        str(step.get("target", {}).get("entity_id"))
        for source in (apply_scene_preset_body, *callers)
        for step in _all_steps(source.get("sequence"))
        if tuple(str(step.get("action")).split(".")) == ("script", "turn_on")
    }
    routes = {key: f"script.{key}" for key in PIPELINE_SCRIPTS}
    unused = [key for key, route in routes.items() if route not in called]
    if callers and unused:
        raise ImportFailed(f"no painter calls {', '.join(unused)}")
    return {
        "helpers": {
            "external_preset_change": external,
            "ha_preset_requests": requests[0],
            "exact_preset_active": _one(_STATES_SPLIT, release["active"], "the exact-preset active list").group(1),
            "dynamic_scenes": _one(_IS_ON, dynamic["dynamic_on"], "the dynamic-scene switch").group(1),
            "dynamic_interval": _one(_STATES_INT, dynamic["dynamic_interval"], "the dynamic-scene interval").group(1),
        },
        "scripts": routes,
        "verify_logger": loggers[0],
    }


_HELPER_SLUG = re.compile(r"\{\{\s*helper_slug\s*\}\}")


def import_sleep(level_enforcer: Mapping[str, Any]) -> dict[str, Any]:
    """The `sleep` defaults record from the Sleep manual-toggle level enforcer.

    The helper templates and their slug map come from its variables step; the
    covered lights are its trigger list.
    """
    block = _variables_with(level_enforcer.get("actions"), "helper_slug", "scene_helper", "mood_helper")
    slugs = ast.literal_eval(_one(re.compile(_MAP), block["helper_slug"], "the helper slug map").group(1))
    helpers = {}
    for name in ("mood_helper", "scene_helper"):
        if not _HELPER_SLUG.search(block[name]):
            raise ImportFailed(f"cannot find the slug in {name}")
        helpers[name] = _HELPER_SLUG.sub("{slug}", block[name])
    lights = [
        entity
        for trigger in level_enforcer.get("triggers") or []
        if trigger.get("from") == "off" and trigger.get("to") == "on"
        for entity in ([trigger["entity_id"]] if isinstance(trigger.get("entity_id"), str) else trigger.get("entity_id") or [])
    ]
    if not lights:
        raise ImportFailed("cannot find the enforcer's light list")
    return {
        "keep_dark_lights_dark_on_entry": True,
        "enforce_baseline_on_turn_on": True,
        **helpers,
        "helper_slug_aliases": slugs,
        "lights": lights,
    }


AREA_STATE_SCRIPTS = (
    "set_area_mood_scene",
    "toggle_light_with_override_booleans",
    "randomize_area_scene",
    "scene_browser_apply",
    "scene_browser_randomize",
    "scene_browser_randomize_favourites",
    "scene_browser_select_occupied",
)

_BLANK_WAIT = re.compile(r"states\(scene_entity\) == '([^']+)'")
_KEEP_ON_SLUG = re.compile(r"keep_on_entity \| replace\('([^']+)', ''\) \| replace\('([^']+)', ''\)")
_TRACKER_FROM_SLUG = re.compile(r"%\}(\S*?)\{\{ p \}\}(\S*)$")
_FRESH = re.compile(r"total_seconds\(\)\s*<\s*(\d+)")
_SUFFIX_DEFAULT = re.compile(r"\{% else %\}(\w+:\w+)\{% endif %\}")
_SEASON_FLAG = re.compile(r"\{% if (\w+) %\}\{% set ns\.moods = ns\.moods \+ \['([^']+)'\] %\}")
_IS_STATE_ON = re.compile(r"is_state\('([^']+)', 'on'\)")
_DEFAULT_NUMBER = re.compile(r"default\((\d+)\)")
_VIEW_TEMPLATE = re.compile(r"'([^']+)' ~ v")
_SUN_STATES = re.compile(r"states\('([^']+)'\)")


def _area_state_route(script: Mapping[str, Any], name: str) -> str:
    """The route a script uses to reach `script.<name>`, as written."""
    route = f"script.{name}"
    if route not in set(_strings(script.get("sequence"))):
        raise ImportFailed(f"cannot find the call to {route}")
    return route


def import_area_state(scripts: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """The `area_state` defaults record from the mood, scene and scene browser scripts."""
    sams = _variables_with(scripts["set_area_mood_scene"].get("sequence"), "area_map", "keep_off_map", "keep_on_map")
    areas = {
        name: {
            "mood": row["mood"],
            "scene": row["scene"],
            "keep_off": list(sams["keep_off_map"].get(name, [])),
            "keep_on": list(sams["keep_on_map"].get(name, [])),
        }
        for name, row in sams["area_map"].items()
    }
    waits = [s for s in _all_steps(scripts["set_area_mood_scene"].get("sequence")) if "wait_template" in s]
    if not waits:
        raise ImportFailed("cannot find the repopulator waits")
    blank = _one(_BLANK_WAIT, waits[0]["wait_template"], "the blank scene option").group(1)

    toggle = _variables_with(scripts["toggle_light_with_override_booleans"].get("sequence"), "tracking_entity", "suffix", "tracker_fresh")
    strip = _one(_KEEP_ON_SLUG, toggle["tracking_entity"], "the keep_on slug").groups()
    around = _one(_TRACKER_FROM_SLUG, toggle["tracking_entity"].strip(), "the tracker template").groups()

    rand = _variables_with(scripts["randomize_area_scene"].get("sequence"), "base_moods", "pn_map", "fit")
    seasonal = {
        mood: _one(_IS_STATE_ON, rand[flag], f"the {mood} toggle").group(1) for flag, mood in _SEASON_FLAG.findall(rand["available_moods"])
    }
    apply = _variables_with(scripts["scene_browser_apply"].get("sequence"), "area_table", "sb_popup", "sb_sel")
    browse = _variables_with(scripts["scene_browser_randomize"].get("sequence"), "vmap", "area_table")
    occupied = [
        {"toggle": step["target"]["entity_id"], "presence": _IS_STATE_ON.findall(step["action"])}
        for step in _all_steps(scripts["scene_browser_select_occupied"].get("sequence"))
        if isinstance(step.get("action"), str) and "target" in step and ".turn_" in step["action"]
    ]
    if not occupied:
        raise ImportFailed("cannot find the occupied-room toggles")
    view_default = scripts["scene_browser_apply"]["fields"]["view"]["default"]
    return {
        "areas": areas,
        "blank_option": blank,
        "handshake_timeout": int(waits[0]["timeout"]["seconds"]),
        "keep_on_pattern": f"{strip[0]}{{slug}}{strip[1]}",
        "tracker": f"{around[0]}{{slug}}{around[1]}",
        "tracker_fresh_seconds": int(_one(_FRESH, toggle["tracker_fresh"], "the tracker freshness").group(1)),
        "default_suffix": _one(_SUFFIX_DEFAULT, toggle["suffix"], "the default tracker suffix").group(1),
        "routes": {
            "set_area_mood_scene": _area_state_route(scripts["randomize_area_scene"], "set_area_mood_scene"),
            "randomize_area_scene": _area_state_route(scripts["scene_browser_randomize"], "randomize_area_scene"),
            "scene_browser_apply": _area_state_route(scripts["scene_browser_randomize_favourites"], "scene_browser_apply"),
        },
        "randomizer": {
            "base_moods": list(rand["base_moods"]),
            "seasonal": seasonal,
            "neutral_moods": list(rand["neutral_moods"]),
            "pn": dict(rand["pn_map"]),
            "fit": dict(rand["fit"]),
            "sun_sensor": _one(_SUN_STATES, rand["fit_t"], "the sun sensor").group(1),
            "tolerance": int(_one(_DEFAULT_NUMBER, rand["fit_tol"], "the default tolerance").group(1)),
            "min_pool": int(_one(_DEFAULT_NUMBER, rand["fit_min"], "the default pool").group(1)),
        },
        "browser": {
            "areas": [dict(row) for row in apply["area_table"]],
            "popup": _one(_VIEW_TEMPLATE, apply["sb_popup"], "the popup helper").group(1) + "{view}",
            "target": _one(_VIEW_TEMPLATE, apply["sb_sel"], "the target select").group(1) + "{view}",
            "default_view": view_default,
            "randomize_targets": dict(browse["vmap"]),
            "occupied": occupied,
        },
    }


def _slug_of(template: str, entity_id: str) -> str | None:
    """The `{slug}` a template gives `entity_id`, or None."""
    head, _, tail = template.partition("{slug}")
    if entity_id.startswith(head) and entity_id.endswith(tail) and len(entity_id) > len(head) + len(tail):
        return entity_id[len(head) : len(entity_id) - len(tail)]
    return None


def _zone_in(zones: list[str], entity_id: str) -> str | None:
    """The zone an entity id names, longest match first."""
    return next((z for z in sorted(zones, key=len, reverse=True) if f"_{z}_" in f"_{entity_id.split('.', 1)[-1]}_"), None)


def _lux_triggers(automations: list[Mapping[str, Any]]) -> list[tuple[str, str]]:
    """(sensor, threshold helper) for each numeric trigger that fires below a helper."""
    out = []
    for automation in automations:
        for trigger in automation.get("triggers") or automation.get("trigger") or []:
            below = trigger.get("below") if isinstance(trigger, Mapping) else None
            if isinstance(below, str) and below.startswith("input_number."):
                ids = trigger.get("entity_id")
                out += [(sensor, below) for sensor in ([ids] if isinstance(ids, str) else ids or []) if "illuminance" in sensor]
    return out


def import_lighting_areas(
    catalogue: Catalogue,
    *,
    orchestrator: Mapping[str, Any] | None = None,
    automations: list[Mapping[str, Any]] | None = None,
    known: set[str] | None = None,
    names: Mapping[str, str] | None = None,
    threshold_template: str | None = None,
) -> dict[str, Any]:
    """Lighting areas, one per mood helper, with every legacy helper that holds their state.

    - The `area_state` rows group HA areas by mood helper; the sleep record's
      mood template names the area key.
    - The orchestrator's `area_map` gives presence and the pre-sleep memory.
    - Controllers' `below:` illuminance triggers give each zone's lux sensor
      and the area's threshold helper. An area without one takes
      `threshold_template` with `{slug}` as its key, when `known` lists it.
    - `known` drops bound helpers the house does not have; `names` gives
      display names by area key.
    """
    defaults = catalogue.defaults
    if defaults.area_state is None or defaults.sleep is None or not defaults.sleep.mood_helper:
        return {}
    areas: dict[str, dict[str, Any]] = {}
    for zone, row in defaults.area_state.areas.items():
        key = _slug_of(defaults.sleep.mood_helper, row["mood"])
        if key is None:
            raise ImportFailed(f"area_state.{zone}.mood does not fit the sleep mood template")
        area = areas.setdefault(key, {"ha_areas": [], "legacy": {"mood": row["mood"], "scene": row["scene"]}, "row": row})
        area["ha_areas"].append(zone)
    stash: dict[str, Mapping[str, Any]] = {}
    for item in ((orchestrator or {}).get("variables") or {}).get("area_map") or []:
        stash[item.get("mood")] = item
    lux = _lux_triggers(automations or [])
    out: dict[str, Any] = {}
    for key, area in areas.items():
        zones, legacy, row = area["ha_areas"], area["legacy"], area["row"]
        record: dict[str, Any] = {"name": (names or {}).get(key) or key.replace("_", " ").capitalize(), "ha_areas": zones}
        item = stash.get(legacy["mood"])
        if item is not None:
            presence: dict[str, list[str]] = {}
            for entity in item.get("presence") or []:
                presence.setdefault(_zone_in(zones, entity) or zones[0], []).append(entity)
            record["presence"] = presence
            if item.get("stash"):
                legacy["pre_sleep"] = item["stash"]
        sensors = {zone: sensor for sensor, _ in lux if (zone := _zone_in(zones, sensor)) is not None}
        thresholds = [helper for sensor, helper in lux if _zone_in(zones, sensor) is not None]
        if sensors:
            record["lux"] = {z: sensors[z] for z in zones if z in sensors}
        if thresholds:
            legacy["lux_threshold"] = thresholds[0]
        elif threshold_template and known is not None and threshold_template.format(slug=key) in known:
            legacy["lux_threshold"] = threshold_template.format(slug=key)
        if defaults.areas is not None:
            legacy["trackers"] = {z: defaults.areas.tracker.format(slug=defaults.areas.tracker_slug_aliases.get(z, z)) for z in zones}
        for kind in ("keep_on", "keep_off"):
            legacy[kind] = {z: e for e in row[kind] if (z := _zone_in(zones, e)) is not None}
        if defaults.adaptive is not None:
            bounds = {}
            for zone in zones:
                slug = defaults.adaptive.helper_slug_aliases.get(zone, zone)
                ids = {b: defaults.adaptive.area_helpers[b].format(slug=slug) for b in BOUND_KEYS}
                ids = {b: e for b, e in ids.items() if known is None or e in known}
                if ids:
                    bounds[zone] = ids
            if bounds:
                legacy["bounds"] = bounds
        record["legacy"] = legacy
        out[key] = record
    return out


def import_catalogue(
    *,
    resolve_scene_preset: Mapping[str, Any],
    resolve_wled_scene_effect: Mapping[str, Any],
    paint_adaptive_lighting: Mapping[str, Any],
    options_manager: Mapping[str, Any],
    apply_magic_area_lighting: Mapping[str, Any] | None = None,
    apply_scene_preset_body: Mapping[str, Any] | None = None,
    wled_exact_preset_release: Mapping[str, Any] | None = None,
    verify_area_lights_off: Mapping[str, Any] | None = None,
    sleep_level_enforcer: Mapping[str, Any] | None = None,
    area_state_scripts: Mapping[str, Mapping[str, Any]] | None = None,
    scene_orchestrator: Mapping[str, Any] | None = None,
    automations: list[Mapping[str, Any]] | None = None,
    known: set[str] | None = None,
    names: Mapping[str, str] | None = None,
    threshold_template: str | None = None,
) -> Catalogue:
    """The full catalogue from the live sources, validated.

    The house records `areas` and `pipeline` need the four painter scripts,
    `sleep` needs the level enforcer and `area_state` needs the scripts in
    `AREA_STATE_SCRIPTS`; without them those records stay unset. Lighting
    areas need `sleep` and `area_state`; the orchestrator, the automations,
    `known` and `names` fill in what they can.
    """
    roles, default_roles = import_wled_roles(resolve_wled_scene_effect)
    adaptive, lut = import_adaptive(paint_adaptive_lighting)
    defaults: dict[str, Any] = {"wled_roles": default_roles, "adaptive": adaptive, "lut": lut}
    painters = (apply_magic_area_lighting, apply_scene_preset_body, wled_exact_preset_release, verify_area_lights_off)
    if all(p is not None for p in painters):
        defaults["areas"] = import_areas(apply_magic_area_lighting)
        defaults["pipeline"] = import_pipeline(
            apply_scene_preset_body, wled_exact_preset_release, verify_area_lights_off, (apply_magic_area_lighting,)
        )
    if sleep_level_enforcer is not None:
        defaults["sleep"] = import_sleep(sleep_level_enforcer)
    if area_state_scripts is not None:
        defaults["area_state"] = import_area_state(area_state_scripts)
    catalogue = Catalogue.from_dict(
        {
            SECTION_MOODS: import_moods(options_manager),
            SECTION_SCENES: import_scenes(resolve_scene_preset),
            SECTION_WLED_ROLES: roles,
            SECTION_DEFAULTS: defaults,
        }
    )
    areas = import_lighting_areas(catalogue, orchestrator=scene_orchestrator, automations=automations, known=known, names=names, threshold_template=threshold_template)
    return Catalogue.from_dict({**catalogue.to_dict(), SECTION_AREAS: areas})
