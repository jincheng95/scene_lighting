"""Websocket API for the panel: catalogue, decision log, playlists, lights and their labels, light groups, preview and scene images.

Every command is admin-only except `images/subscribe`, which dashboards use.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, time
from functools import partial
import math
from pathlib import Path
from typing import Any

import probatio

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import floor_registry as fr
from homeassistant.helpers import label_registry as lr
from homeassistant.util import dt as dt_util

from . import calls
from .area_state import moment_now
from .art import DEFAULT_TYPE, MOOD_TYPES, TYPES
from .catalogue import CatalogueChanged, CatalogueError, CatalogueStore
from .catalogue.help import areas_help, defaults_help
from .catalogue.schema import SCENE_SOURCES, Catalogue, Playlist
from .catalogue.yaml_io import is_empty
from .const import COMPUTED_MOODS, DOMAIN, SECTION_SCENES, SECTIONS
from .decisions import decision_log
from .image_http import image_root, prerender
from .image_revisions import RevisionFeed, images_changed
from .images import NAMED, SIZES, VARIANTS, ImagePlan, art_svg, delete_photo, import_folder, list_images, plan_for, remove_photo, rename_photo
from .labels import LABEL_CLASS_BY_KEY, REASON_TEXT, bound_pairs, entity_labels, label_classes, label_groups, label_state, profile_from_hass, relabel
from .light_facts import ABILITIES, MAGIC_AREAS, area_of, is_group, light_facts
from .light_groups import STANDING_KEYS, GroupError, create_custom, delete_custom, read_groups, set_standing, update_custom
from .painters.area import tracker_parts
from .playlists import BUILTIN_TITLES, builtin_playlists
from .preview import preview
from .simulate import simulate
from .ready_sizes import ready_sizes
from .state import layer_of
from .state.jobs import remembered
from .state.slots import BOUND, BOUND_KEYS, KEEPS, LUX_THRESHOLD, NUMBER_RANGES, SEASON, Slot
from .state_services import inputs
from .steps import Run
from .sun_curve import SunCurve

PREFIX = f"{DOMAIN}/catalogue"
WLED_PLATFORM = "wled"
PRESENCE_CLASSES = ("occupancy", "presence")
LUX_CLASS = "illuminance"

ERR_NOT_LOADED = "not_loaded"
ERR_NOT_FOUND = "not_found"
ERR_INVALID = "invalid_format"
ERR_CHANGED = "catalogue_changed"

_SECTION = probatio.In(SECTIONS)


def _store(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> CatalogueStore | None:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        connection.send_error(msg["id"], ERR_NOT_LOADED, "Scene Lighting is not loaded")
        return None
    return entries[0].runtime_data


@callback
def async_setup_websocket(hass: HomeAssistant) -> None:
    """Register every panel command."""
    for handler in (
        ws_list,
        ws_get,
        ws_update,
        ws_delete,
        ws_rename,
        ws_export,
        ws_import,
        ws_decisions,
        ws_profiles,
        ws_lights,
        ws_lights_area,
        ws_groups_list,
        ws_groups_set,
        ws_groups_create,
        ws_groups_update,
        ws_groups_delete,
        ws_labels_set,
        ws_preview,
        ws_images_list,
        ws_images_subscribe,
        ws_images_delete,
        ws_images_import,
        ws_images_preview,
        ws_areas_state,
        ws_areas_set,
        ws_areas_pick,
        ws_areas_season,
        ws_areas_suggest,
        ws_playlists_simulate,
        ws_playlists_play,
    ):
        websocket_api.async_register_command(hass, handler)


@websocket_api.websocket_command({probatio.Required("type"): f"{PREFIX}/list", probatio.Optional("section"): _SECTION})
@websocket_api.require_admin
@callback
def ws_list(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Every record of one section, or of all sections, plus the moods the painters compute.

    The whole list also carries the defaults help and the scene sources, which the panel reads.
    """
    if (store := _store(hass, connection, msg)) is None:
        return
    sections = [msg["section"]] if "section" in msg else list(SECTIONS)
    result = {**{s: store.catalogue.section_dict(s) for s in sections}, "computed_moods": list(COMPUTED_MOODS)}
    if "section" not in msg:
        result |= {
            "defaults_help": defaults_help(),
            "areas_help": areas_help(),
            "scene_sources": [{"value": v, "title": t} for v, t in SCENE_SOURCES],
            "playlist_builtins": playlist_builtins(store.catalogue),
        }
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({probatio.Required("type"): f"{PREFIX}/get", probatio.Required("section"): _SECTION, probatio.Required("key"): str})
@websocket_api.require_admin
@callback
def ws_get(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """One record."""
    if (store := _store(hass, connection, msg)) is None:
        return
    record = store.get(msg["section"], msg["key"])
    if record is None:
        connection.send_error(msg["id"], ERR_NOT_FOUND, f"No {msg['section']} record {msg['key']!r}")
        return
    connection.send_result(msg["id"], {"key": msg["key"], "record": record})


@websocket_api.websocket_command(
    {
        probatio.Required("type"): f"{PREFIX}/update",
        probatio.Required("section"): _SECTION,
        probatio.Required("key"): str,
        probatio.Required("record"): dict,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_update(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Add or replace one record. The change is live at once. A scene whose image setting changed gets its photo sizes made anew."""
    if (store := _store(hass, connection, msg)) is None:
        return
    before = store.get(msg["section"], msg["key"])
    try:
        record = await store.async_set(msg["section"], msg["key"], msg["record"])
    except CatalogueError as err:
        connection.send_error(msg["id"], ERR_INVALID, str(err))
        return
    if msg["section"] == SECTION_SCENES and (before or {}).get("image") != record.get("image"):
        prerender(hass, store, msg["key"])
    connection.send_result(msg["id"], {"key": msg["key"], "record": record})


@websocket_api.websocket_command({probatio.Required("type"): f"{PREFIX}/delete", probatio.Required("section"): _SECTION, probatio.Required("key"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_delete(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Remove one record. A defaults record resets to its built-in value."""
    if (store := _store(hass, connection, msg)) is None:
        return
    try:
        deleted = await store.async_delete(msg["section"], msg["key"])
    except CatalogueError as err:
        connection.send_error(msg["id"], ERR_INVALID, str(err))
        return
    if not deleted:
        connection.send_error(msg["id"], ERR_NOT_FOUND, f"No {msg['section']} record {msg['key']!r}")
        return
    if msg["section"] == SECTION_SCENES:
        await hass.async_add_executor_job(delete_photo, image_root(hass), msg["key"])
        images_changed(hass)
    connection.send_result(msg["id"])


@websocket_api.websocket_command({probatio.Required("type"): f"{PREFIX}/rename", probatio.Required("key"): str, probatio.Required("new_key"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_rename(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Rename a scene in its record, moods, playlists, role keys and bounds rows. Its photo moves with it.

    A scene that an area holds now, in its scene, a tracker or its pre-sleep
    memory, keeps its name. The photo moves first and moves back when the
    catalogue refuses the change.
    """
    if (store := _store(hass, connection, msg)) is None:
        return
    old, new = msg["key"], msg["new_key"]
    try:
        store.check_rename(old, new)
        _check_unheld(hass, old)
    except CatalogueError as err:
        connection.send_error(msg["id"], ERR_INVALID, str(err))
        return
    root = image_root(hass)
    moved = await hass.async_add_executor_job(rename_photo, root, old, new)
    try:
        record = await store.async_rename_scene(old, new)
    except Exception as err:
        if moved:
            await hass.async_add_executor_job(rename_photo, root, new, old)
        if not isinstance(err, CatalogueError):
            raise
        connection.send_error(msg["id"], ERR_INVALID, str(err))
        return
    if moved:
        prerender(hass, store, new)
    connection.send_result(msg["id"], {"key": new, "record": record})


def _check_unheld(hass: HomeAssistant, scene: str) -> None:
    """Raise `CatalogueError` naming the first area whose state holds the scene."""
    layer = layer_of(hass)
    for key, area in layer.catalogue.areas.items():
        shown = inputs(hass, layer, key, list(area.ha_areas))
        held = [("scene", shown["scene"]), ("pre-sleep memory", remembered(shown["pre_sleep"]))]
        held += [(f"{zone} tracker", tracker_parts(z["tracker"])) for zone, z in shown["zones"].items()]
        for where, value in held:
            name = value[1] if isinstance(value, tuple) else value
            if name == scene:
                raise CatalogueError(f"{SECTION_SCENES}.{scene}", f"area {key} holds this scene in its {where}; pick another scene there first")


@websocket_api.websocket_command({probatio.Required("type"): f"{PREFIX}/export"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_export(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """The catalogue as YAML, one file per section, and its revision."""
    if (store := _store(hass, connection, msg)) is None:
        return
    files, rev = await store.async_export()
    connection.send_result(msg["id"], {"files": files, "revision": rev})


@websocket_api.websocket_command(
    {
        probatio.Required("type"): f"{PREFIX}/import",
        probatio.Required("files"): {str: str},
        probatio.Optional("dry_run", default=True): bool,
        probatio.Optional("revision"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_import(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Diff YAML files against the catalogue; apply them unless `dry_run` (the default).

    An apply that carries the dry run's `revision` refuses a catalogue that
    changed since.
    """
    if (store := _store(hass, connection, msg)) is None:
        return
    try:
        changes, rev = await store.async_import(msg["files"], dry_run=msg["dry_run"], expected=msg.get("revision"))
    except CatalogueChanged as err:
        connection.send_error(msg["id"], ERR_CHANGED, str(err))
        return
    except CatalogueError as err:
        connection.send_error(msg["id"], ERR_INVALID, str(err))
        return
    connection.send_result(msg["id"], {"diff": changes, "changed": not is_empty(changes), "applied": not msg["dry_run"], "revision": rev})


@websocket_api.websocket_command({probatio.Required("type"): f"{DOMAIN}/areas/state"})
@websocket_api.require_admin
@callback
def ws_areas_state(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Live state of every lighting area: the controller inputs plus override times and published entities."""
    if _store(hass, connection, msg) is None:
        return
    layer = layer_of(hass)
    areas = {}
    for key, area in layer.catalogue.areas.items():
        row = inputs(hass, layer, key, list(area.ha_areas))
        for zone, shown in row["zones"].items():
            shown["keeps"] = {kind: layer.meta.get(Slot(kind, key, zone).key, {}) for kind in KEEPS}
            shown["bounds"] = {b: layer.get(Slot(BOUND, key, zone, b)) for b in BOUND_KEYS}
        areas[key] = row
    entities = {slot.key: entity_id for slot, entity_id in layer.entity_of.items()}
    connection.send_result(
        msg["id"],
        {
            "areas": areas,
            "entities": entities,
            "slots": [_slot_row(layer, slot) for slot in layer.refs.slots],
            "keep_expiry_minutes": layer.settings.keep_expiry_minutes,
        },
    )


def _slot_row(layer: Any, slot: Slot) -> dict[str, Any]:
    """One slot as the panel lists it: its value, who last wrote it, and the entity that shows it."""
    meta = layer.meta.get(slot.key, {})
    return {
        "key": slot.key,
        "kind": slot.kind,
        "area": slot.area,
        "zone": slot.zone,
        "name": slot.name,
        "value": layer.get(slot),
        "changed": meta.get("changed"),
        "source": meta.get("source") or None,
        "entity_id": layer.entity_of.get(slot),
    }


@websocket_api.websocket_command(
    {
        probatio.Required("type"): f"{DOMAIN}/areas/set",
        probatio.Required("area"): str,
        probatio.Required("kind"): probatio.In((*KEEPS, BOUND, LUX_THRESHOLD)),
        probatio.Optional("zone", default=""): str,
        probatio.Optional("name", default=""): probatio.In(("", *BOUND_KEYS)),
        probatio.Required("value"): probatio.Any(str, int, float, bool),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_areas_set(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Write one keep override, bound or threshold through the state layer."""
    if (store := _store(hass, connection, msg)) is None:
        return
    layer = layer_of(hass)
    area = layer.catalogue.areas.get(msg["area"])
    zoned = msg["kind"] != LUX_THRESHOLD
    if area is None or (zoned and msg["zone"] not in area.ha_areas) or ((msg["kind"] == BOUND) != bool(msg["name"])):
        connection.send_error(msg["id"], ERR_INVALID, "Unknown area, zone or bound")
        return
    slot = Slot(msg["kind"], msg["area"], msg["zone"] if zoned else "", msg["name"])
    try:
        value = _area_value(slot, msg["value"])
    except ValueError as err:
        connection.send_error(msg["id"], ERR_INVALID, str(err))
        return
    if slot.kind in KEEPS:
        layer.set_keep(slot, value == "on", source="panel")
    else:
        layer.set(slot, value, source="panel")
    connection.send_result(msg["id"], {"key": slot.key, "value": layer.get(slot)})


def _area_value(slot: Slot, value: Any) -> Any:
    """A panel value as the slot takes it: `on`/`off` for a keep, a number inside the slot's range otherwise."""
    if slot.kind in KEEPS:
        if value in (True, "on"):
            return "on"
        if value in (False, "off"):
            return "off"
        raise ValueError(f"{slot.key} takes on or off")
    low, high, _step, _unit = NUMBER_RANGES[slot.name or slot.kind]
    try:
        number = float(value) if not isinstance(value, bool) else math.nan
    except ValueError:
        number = math.nan
    if not low <= number <= high:
        raise ValueError(f"{slot.key} takes a number from {low:g} to {high:g}")
    return int(number) if number.is_integer() else number


@websocket_api.websocket_command(
    {probatio.Required("type"): f"{DOMAIN}/areas/pick", probatio.Required("area"): str, probatio.Required("mood"): str, probatio.Required("scene"): str}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_areas_pick(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """A user pick of mood and scene for one lighting area, as `set_area_mood_scene` runs it."""
    if (store := _store(hass, connection, msg)) is None:
        return
    area = store.catalogue.areas.get(msg["area"])
    if area is None:
        connection.send_error(msg["id"], ERR_INVALID, "Unknown area")
        return
    data = {"area_name": area.ha_areas[0], "mood": msg["mood"], "scene": msg["scene"]}
    await calls.async_call(hass, DOMAIN, "set_area_mood_scene", data, parent=connection.context(msg))
    connection.send_result(msg["id"], {"mood": msg["mood"], "scene": msg["scene"]})


@websocket_api.websocket_command({probatio.Required("type"): f"{DOMAIN}/areas/season", probatio.Required("mood"): str, probatio.Required("on"): bool})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_areas_season(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Offer or withdraw a seasonal mood by hand."""
    if (store := _store(hass, connection, msg)) is None:
        return
    layer = layer_of(hass)
    slot = Slot(SEASON, name=msg["mood"])
    if slot not in layer.refs.slots:
        connection.send_error(msg["id"], ERR_INVALID, "Not a seasonal mood")
        return
    layer.set(slot, msg["on"], source="panel")
    connection.send_result(msg["id"], {"key": slot.key, "value": layer.get(slot)})


@websocket_api.websocket_command({probatio.Required("type"): f"{DOMAIN}/areas/suggest", probatio.Required("ha_areas"): [str]})
@websocket_api.require_admin
@callback
def ws_areas_suggest(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Presence and illuminance sensors found in each HA area, Magic Areas entities first."""
    wanted = set(msg["ha_areas"])
    found: dict[str, dict[str, list[tuple[bool, str]]]] = {zone: {"presence": [], "lux": []} for zone in msg["ha_areas"]}
    for entry in er.async_get(hass).entities.values():
        zone = area_of(hass, entry)
        if zone not in wanted or entry.disabled_by is not None:
            continue
        state = hass.states.get(entry.entity_id)
        device_class = entry.device_class or entry.original_device_class or (state.attributes.get("device_class") if state else None)
        rank = (entry.platform != MAGIC_AREAS, entry.entity_id)
        if entry.domain == "binary_sensor" and device_class in PRESENCE_CLASSES:
            found[zone]["presence"].append(rank)
        elif entry.domain == "sensor" and device_class == LUX_CLASS:
            found[zone]["lux"].append(rank)
    areas = ar.async_get(hass)
    connection.send_result(
        msg["id"],
        {
            "zones": {
                zone: {
                    "name": area.name if (area := areas.async_get_area(zone)) else zone,
                    "known": area is not None,
                    **{kind: [entity_id for _, entity_id in sorted(rows)] for kind, rows in lists.items()},
                }
                for zone, lists in found.items()
            }
        },
    )


@websocket_api.websocket_command(
    {
        probatio.Required("type"): f"{DOMAIN}/decisions/list",
        probatio.Optional("area"): str,
        probatio.Optional("limit"): probatio.All(int, probatio.Range(min=1)),
    }
)
@websocket_api.require_admin
@callback
def ws_decisions(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Recent painter decisions, newest first, for one area or all."""
    log = decision_log(hass)
    connection.send_result(msg["id"], {"areas": log.areas(), "decisions": log.records(msg.get("area"), msg.get("limit"))})


def _profile(hass: HomeAssistant, entity_id: str) -> dict[str, Any]:
    """Parsed profile plus the per-class label state."""
    return {**profile_from_hass(hass, entity_id).to_dict(), "classes": label_state(sorted(entity_labels(hass, entity_id)))}


@websocket_api.websocket_command({probatio.Required("type"): f"{DOMAIN}/profiles/list", probatio.Optional("entity_ids"): cv.entity_ids})
@websocket_api.require_admin
@callback
def ws_profiles(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Paint profile per light, with its invalid label configurations and the class metadata.

    Without `entity_ids` the answer covers every labelled light in the entity registry.
    """
    if "entity_ids" in msg:
        ids = list(msg["entity_ids"])
    else:
        ids = sorted(e.entity_id for e in er.async_get(hass).entities.values() if e.domain == "light" and e.labels)
    connection.send_result(
        msg["id"],
        {"profiles": {e: _profile(hass, e) for e in ids}, "classes": label_classes(), "groups": label_groups(), "reasons": REASON_TEXT},
    )


def _light(hass: HomeAssistant, entry: er.RegistryEntry) -> dict[str, Any]:
    state = hass.states.get(entry.entity_id)
    return {
        "entity_id": entry.entity_id,
        "name": state.name if state else (entry.name or entry.original_name or entry.entity_id),
        "icon": entry.icon or (state.attributes.get("icon") if state else None) or entry.original_icon,
        "area_id": area_of(hass, entry),
        "platform": entry.platform,
        "wled": entry.platform == WLED_PLATFORM,
        "disabled": entry.disabled_by is not None,
        "state": state.state if state else None,
        "labels": sorted(entry.labels),
        **light_facts(hass, entry),
        "profile": _profile(hass, entry.entity_id),
    }


@websocket_api.websocket_command({probatio.Required("type"): f"{DOMAIN}/lights/list"})
@websocket_api.require_admin
@callback
def ws_lights(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Every single light in the entity registry with its area, device facts and label state, plus the areas and label classes.

    Light groups are left out; `groups/list` has them.
    """
    entries = [e for e in er.async_get(hass).entities.values() if e.domain == "light" and not is_group(hass, e)]
    floors = {f.floor_id: f for f in fr.async_get(hass).async_list_floors()}
    areas = sorted(ar.async_get(hass).async_list_areas(), key=lambda a: a.name.casefold())
    connection.send_result(
        msg["id"],
        {
            "areas": [{"area_id": a.id, "name": a.name, "icon": a.icon, "floor_id": a.floor_id} for a in areas],
            "floors": [{"floor_id": f.floor_id, "name": f.name, "icon": f.icon, "level": f.level} for f in floors.values()],
            "lights": sorted((_light(hass, e) for e in entries), key=lambda x: (x["name"].casefold(), x["entity_id"])),
            "classes": label_classes(),
            "groups": label_groups(),
            "pairs": bound_pairs(),
            "abilities": [{"value": v, "title": t} for v, t in ABILITIES],
            "reasons": REASON_TEXT,
        },
    )


@websocket_api.websocket_command(
    {
        probatio.Required("type"): f"{DOMAIN}/lights/area",
        probatio.Required("entity_id"): cv.entity_id,
        probatio.Required("area_id"): probatio.Any(None, str),
    }
)
@websocket_api.require_admin
@callback
def ws_lights_area(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Put one light in an area. None lets it follow its device again."""
    registry = er.async_get(hass)
    entry = registry.async_get(msg["entity_id"])
    if entry is None or entry.domain != "light":
        connection.send_error(msg["id"], ERR_NOT_FOUND, f"No light {msg['entity_id']!r} in the entity registry")
        return
    if msg["area_id"] is not None and ar.async_get(hass).async_get_area(msg["area_id"]) is None:
        connection.send_error(msg["id"], ERR_NOT_FOUND, f"No area {msg['area_id']!r}")
        return
    entry = registry.async_update_entity(entry.entity_id, area_id=msg["area_id"])
    connection.send_result(msg["id"], {"light": _light(hass, entry)})


# --- Light groups --------------------------------------------------------------------


def _groups(hass: HomeAssistant, store: CatalogueStore) -> dict[str, Any]:
    return read_groups(hass, store.catalogue.areas)


@websocket_api.websocket_command({probatio.Required("type"): f"{DOMAIN}/groups/list"})
@websocket_api.require_admin
@callback
def ws_groups_list(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """The Magic Areas groups and the custom light groups of every area."""
    if (store := _store(hass, connection, msg)) is not None:
        connection.send_result(msg["id"], _groups(hass, store))


@websocket_api.websocket_command(
    {
        probatio.Required("type"): f"{DOMAIN}/groups/set",
        probatio.Required("area_id"): str,
        probatio.Required("group"): probatio.In(STANDING_KEYS),
        probatio.Required("members"): [cv.entity_id],
    }
)
@websocket_api.require_admin
@callback
def ws_groups_set(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Write the members of one Magic Areas group."""
    if (store := _store(hass, connection, msg)) is None:
        return
    try:
        set_standing(hass, msg["area_id"], msg["group"], msg["members"])
    except GroupError as err:
        connection.send_error(msg["id"], ERR_INVALID, str(err))
        return
    connection.send_result(msg["id"], _groups(hass, store))


@websocket_api.websocket_command(
    {
        probatio.Required("type"): f"{DOMAIN}/groups/create",
        probatio.Required("area_id"): str,
        probatio.Required("name"): str,
        probatio.Required("members"): [cv.entity_id],
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_groups_create(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Create a custom light group."""
    if (store := _store(hass, connection, msg)) is None:
        return
    try:
        group_id = await create_custom(hass, msg["area_id"], msg["name"], msg["members"])
    except GroupError as err:
        connection.send_error(msg["id"], ERR_INVALID, str(err))
        return
    connection.send_result(msg["id"], {**_groups(hass, store), "created": group_id})


@websocket_api.websocket_command(
    {
        probatio.Required("type"): f"{DOMAIN}/groups/update",
        probatio.Required("group_id"): str,
        probatio.Optional("name"): str,
        probatio.Optional("members"): [cv.entity_id],
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_groups_update(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Rename a custom light group or change its members."""
    if (store := _store(hass, connection, msg)) is None:
        return
    try:
        await update_custom(hass, msg["group_id"], name=msg.get("name"), members=msg.get("members"))
    except GroupError as err:
        connection.send_error(msg["id"], ERR_INVALID, str(err))
        return
    connection.send_result(msg["id"], _groups(hass, store))


@websocket_api.websocket_command({probatio.Required("type"): f"{DOMAIN}/groups/delete", probatio.Required("group_id"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_groups_delete(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Delete a custom light group. The Magic Areas groups have no such command."""
    if (store := _store(hass, connection, msg)) is None:
        return
    try:
        await delete_custom(hass, msg["group_id"])
    except GroupError as err:
        connection.send_error(msg["id"], ERR_INVALID, str(err))
        return
    connection.send_result(msg["id"], _groups(hass, store))


def _ensure_label(hass: HomeAssistant, label_id: str) -> bool:
    """Create the label when no label has this id. True when it was created.

    Raises ValueError when another label already uses the name.
    """
    labels = lr.async_get(hass)
    if labels.async_get_label(label_id) is not None:
        return False
    labels.async_create(label_id)
    return True


@websocket_api.websocket_command(
    {
        probatio.Required("type"): f"{DOMAIN}/labels/set",
        probatio.Required("entity_id"): cv.entity_id,
        probatio.Required("class"): probatio.In(LABEL_CLASS_BY_KEY),
        probatio.Required("value"): probatio.Any(None, bool, int, str),
    }
)
@websocket_api.require_admin
@callback
def ws_labels_set(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Set or clear one label class on one light.

    Every label of the class is replaced, which repairs a duplicate. A toggle
    turned on that already carries one of its labels stays as it is. Labels
    of other classes stay. A missing label is created; none is deleted.
    """
    registry = er.async_get(hass)
    entry = registry.async_get(msg["entity_id"])
    if entry is None:
        connection.send_error(msg["id"], ERR_NOT_FOUND, f"No entity {msg['entity_id']!r} in the entity registry")
        return
    if entry.domain != "light":
        connection.send_error(msg["id"], ERR_INVALID, "Only lights carry paint labels")
        return
    try:
        labels, added, removed = relabel(sorted(entry.labels), msg["class"], msg["value"])
        created = _ensure_label(hass, added) if added else False
    except ValueError as err:
        connection.send_error(msg["id"], ERR_INVALID, str(err))
        return
    registry.async_update_entity(entry.entity_id, labels=set(labels))
    connection.send_result(
        msg["id"],
        {"entity_id": entry.entity_id, "added": added, "removed": removed, "created": created, "light": _light(hass, registry.async_get(entry.entity_id))},
    )


@websocket_api.websocket_command(
    {
        probatio.Required("type"): f"{DOMAIN}/preview",
        probatio.Required("mood"): str,
        probatio.Required("scene"): str,
        probatio.Optional("area"): str,
        probatio.Optional("entity_ids"): cv.entity_ids,
    }
)
@websocket_api.require_admin
@callback
def ws_preview(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """What the resolvers and planners give for a mood and scene, over an area or a light list. Calls no service."""
    if (store := _store(hass, connection, msg)) is None:
        return
    connection.send_result(msg["id"], preview(hass, store.catalogue, msg["mood"], msg["scene"], msg.get("area"), msg.get("entity_ids")))


# --- Playlists -----------------------------------------------------------------------


def playlist_builtins(catalogue: Catalogue) -> dict[str, dict[str, Any]]:
    """What each randomizer mode plays while no playlist claims it, for the panel to show and copy."""
    return {mode: {"title": BUILTIN_TITLES[mode], "record": p.to_dict()} for mode, p in builtin_playlists(catalogue).items()}


@websocket_api.websocket_command(
    {
        probatio.Required("type"): f"{DOMAIN}/playlists/simulate",
        probatio.Required("record"): dict,
        probatio.Optional("date"): cv.date,
        probatio.Optional("minute"): probatio.All(int, probatio.Range(min=0, max=1439)),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_playlists_simulate(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """What a playlist record, saved or not, plays over a day and a year, and every scene's chance at one moment.

    Without a date and a minute the moment is now, with the live sun sensor
    and season switches. Either one alone takes the other from now.
    """
    if (store := _store(hass, connection, msg)) is None:
        return
    try:
        playlist = Playlist.from_dict(msg["record"], "playlist")
    except CatalogueError as err:
        connection.send_error(msg["id"], ERR_INVALID, str(err))
        return
    when, live = dt_util.now(), None
    if "date" not in msg and "minute" not in msg:
        if store.catalogue.defaults.sun_entity:
            live = moment_now(Run(hass, connection.context(msg), store.catalogue))
    else:
        minute = msg.get("minute", when.hour * 60 + when.minute)
        when = datetime.combine(msg.get("date", when.date()), time(minute // 60, minute % 60), when.tzinfo)
    curve = SunCurve(hass.config.latitude, hass.config.longitude, hass.config.elevation)
    result = await hass.async_add_executor_job(partial(simulate, store.catalogue, playlist, curve, dt_util.get_default_time_zone(), when, now=live))
    connection.send_result(msg["id"], {**result, "live": live is not None})


@websocket_api.websocket_command({probatio.Required("type"): f"{DOMAIN}/playlists/play", probatio.Required("playlist"): str, probatio.Required("area"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_playlists_play(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Shuffle one lighting area from a saved playlist, as `randomize_area_scene` does."""
    if (store := _store(hass, connection, msg)) is None:
        return
    area = store.catalogue.areas.get(msg["area"])
    if area is None:
        connection.send_error(msg["id"], ERR_INVALID, "Unknown area")
        return
    data = {"area_name": area.ha_areas[0], "playlist": msg["playlist"]}
    try:
        await calls.async_call(hass, DOMAIN, "randomize_area_scene", data, parent=connection.context(msg))
    except HomeAssistantError as err:
        connection.send_error(msg["id"], ERR_INVALID, str(err))
        return
    connection.send_result(msg["id"])


# --- Scene images --------------------------------------------------------------------


@websocket_api.websocket_command({probatio.Required("type"): f"{DOMAIN}/images/list"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_images_list(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Per scene: whether it has a photo, whether an older one is set aside, its art type and its revision. Also the sizes, variants, art types and the learned sizes kept ready."""
    if (store := _store(hass, connection, msg)) is None:
        return
    images = await hass.async_add_executor_job(list_images, image_root(hass), store.catalogue)
    ready = ready_sizes(hass)
    connection.send_result(
        msg["id"],
        {"images": images, "sizes": {k: list(v) for k, v in SIZES.items()}, "variants": list(VARIANTS), "types": list(TYPES), "mood_types": MOOD_TYPES, "default_type": DEFAULT_TYPE, "ready": sorted(ready.labels) if ready else []},
    )


@websocket_api.websocket_command({probatio.Required("type"): f"{DOMAIN}/images/subscribe"})
@callback
def ws_images_subscribe(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Every scene's image revision, now and after each change. Any signed-in user may ask; it holds scene names and hashes only."""
    feed = RevisionFeed(hass, connection, msg["id"])
    connection.subscriptions[msg["id"]] = feed.stop
    connection.send_result(msg["id"])
    feed.changed()


@websocket_api.websocket_command({probatio.Required("type"): f"{DOMAIN}/images/delete", probatio.Required("scene"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_images_delete(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Remove a scene's photo. The scene then serves the photo it replaced, or abstract art."""
    if (store := _store(hass, connection, msg)) is None:
        return
    removed = await hass.async_add_executor_job(remove_photo, image_root(hass), msg["scene"])
    if removed:
        prerender(hass, store, msg["scene"])
    connection.send_result(msg["id"], {"removed": removed})


@websocket_api.websocket_command(
    {
        probatio.Required("type"): f"{DOMAIN}/images/import_folder",
        probatio.Required("path"): str,
        probatio.Optional("dry_run", default=True): bool,
        probatio.Optional("overwrite", default=False): bool,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_images_import(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Copy a config-dir folder's images onto the scenes whose names they carry; a dry run (the default) only matches."""
    if (store := _store(hass, connection, msg)) is None:
        return
    try:
        result = await hass.async_add_executor_job(
            partial(import_folder, image_root(hass), Path(hass.config.config_dir), msg["path"], store.catalogue, dry_run=msg["dry_run"], overwrite=msg["overwrite"])
        )
    except ValueError as err:
        connection.send_error(msg["id"], ERR_INVALID, str(err))
        return
    finally:
        if not msg["dry_run"]:
            images_changed(hass)
    if not msg["dry_run"] and (ready := ready_sizes(hass)) is not None:
        ready.fill()
    connection.send_result(msg["id"], result)


_RGB = probatio.All([probatio.All(int, probatio.Range(min=0, max=255))], probatio.Length(min=3, max=3))


@websocket_api.websocket_command(
    {
        probatio.Required("type"): f"{DOMAIN}/images/preview",
        probatio.Required("scene"): str,
        probatio.Optional("rgb"): probatio.All([_RGB], probatio.Length(max=32)),
        probatio.Optional("size", default="thumb"): probatio.In(SIZES),
        probatio.Optional("types"): [probatio.In(TYPES)],
    }
)
@websocket_api.require_admin
@callback
def ws_images_preview(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Abstract art for a scene as SVG text: its mood's type, or each of `types`. `rgb` draws an unsaved palette."""
    if (store := _store(hass, connection, msg)) is None:
        return
    plan = plan_for(store.catalogue, msg["scene"]) or ImagePlan(msg["scene"], DEFAULT_TYPE, (0.5, 0.5), None, ())
    if msg.get("rgb"):
        plan = replace(plan, palette=tuple(tuple(c) for c in msg["rgb"]))
    connection.send_result(msg["id"], {"svg": {kind: art_svg(plan, NAMED[msg["size"]], kind) for kind in msg.get("types") or [plan.type]}})
