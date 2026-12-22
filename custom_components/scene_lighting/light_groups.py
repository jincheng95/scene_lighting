"""Light groups per Home Assistant area.

Every area that Magic Areas manages has four standing groups: overhead,
accent, task and sleep. Their members live in the Magic Areas config entry,
and a write here changes only the member list. A custom group is a light
group helper, one config entry of the `group` integration.

Magic Areas reloads the area after a member change, so the group entities
follow a moment later. Reads here come from the config entries and show a
change at once.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from copy import deepcopy
from typing import Any

from homeassistant.components.automation import automations_with_entity
from homeassistant.components.script import scripts_with_entity
from homeassistant.config_entries import SOURCE_USER, ConfigEntry
from homeassistant.const import CONF_ENTITIES, CONF_NAME, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import label_registry as lr

from .const import SCENE_SLEEP
from .labels import LIGHT_NO_AUTO
from .light_facts import GROUP, MAGIC_AREAS, area_of, is_group

LIGHT = "light"

FEATURES = "features"
LIGHT_GROUPS = "light_groups"
EXCLUDED = "exclude_entities"
AREA_TYPE = "type"
META = "meta"

GROUP_TYPE = "group_type"
HIDE_MEMBERS = "hide_members"
ALL_ON = "all"

# The Magic Areas groups in display order. `scene` tells what the painters do
# with the group in a lighting area, and `plain` what it is for elsewhere.

STANDING: tuple[dict[str, str], ...] = (
    {
        "key": "overhead",
        "name": "Overhead",
        "icon": "mdi:ceiling-light",
        "plain": "The area's main lights.",
        "scene": f"The area's main lights. Scenes and Adaptive paint them while the area is occupied and dark. They go off when it empties. In {SCENE_SLEEP}, most areas keep only the lights marked as sleep lights.",
    },
    {
        "key": "accent",
        "name": "Accent",
        "icon": "mdi:outdoor-lamp",
        "plain": "Decorative lights.",
        "scene": f"Decorative lights. Colour scenes paint them. A change to Adaptive or an empty area turns them off. {SCENE_SLEEP} does too, unless marked as a sleep light.",
    },
    {
        "key": "task",
        "name": "Task",
        "icon": "mdi:desk-lamp",
        "plain": "Lights for work, such as a desk or a counter.",
        "scene": "Lights for work, such as a desk. Scenes do not read this group, so they never change a light that is only here.",
    },
    {
        "key": "sleep",
        "name": "Sleep",
        "icon": "mdi:sleep",
        "plain": "Night lights.",
        "scene": f"Night lights. Scenes do not read this group. A light stays on in {SCENE_SLEEP} through its own Sleep light switch, on the Lights tab.",
    },
)
STANDING_KEYS = tuple(row["key"] for row in STANDING)


class GroupError(ValueError):
    """A group change that cannot be made."""


def _config(entry: ConfigEntry) -> dict[str, Any]:
    """An entry's settings as Magic Areas reads them: options over data."""
    return {**entry.data, **entry.options}


def _light_groups(entry: ConfigEntry) -> Mapping[str, Any] | None:
    """The light group settings, or None while the feature is off."""
    features = _config(entry).get(FEATURES)
    found = features.get(LIGHT_GROUPS) if isinstance(features, Mapping) else None
    return found if isinstance(found, Mapping) else None


def magic_entries(hass: HomeAssistant) -> dict[str, ConfigEntry]:
    """The Magic Areas entry of each Home Assistant area. Floors and other meta areas are left out."""
    areas = ar.async_get(hass)
    return {
        entry.unique_id: entry
        for entry in hass.config_entries.async_entries(MAGIC_AREAS, include_ignore=False, include_disabled=False)
        if entry.unique_id and _config(entry).get(AREA_TYPE) != META and areas.async_get_area(entry.unique_id) is not None
    }


def group_entries(hass: HomeAssistant) -> list[ConfigEntry]:
    """The light group helpers."""
    return [e for e in hass.config_entries.async_entries(GROUP) if e.options.get(GROUP_TYPE) == LIGHT]


def _entity_of(hass: HomeAssistant, entry: ConfigEntry) -> er.RegistryEntry | None:
    return next((e for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id) if e.domain == LIGHT), None)


def _members(hass: HomeAssistant, listed: Iterable[str]) -> list[str]:
    """Entity ids of a helper's members, which it may store as registry ids."""
    registry = er.async_get(hass)
    return [er.async_resolve_entity_id(registry, member) or member for member in listed]


def _member_area(hass: HomeAssistant, members: Iterable[str]) -> str | None:
    """The one area that holds every member, or None."""
    registry = er.async_get(hass)
    found = {area_of(hass, entry) if (entry := registry.async_get(m)) else None for m in members}
    return found.pop() if len(found) == 1 else None


def used_by(hass: HomeAssistant, entity_id: str) -> list[str]:
    """Automations and scripts that name the entity."""
    return sorted({*automations_with_entity(hass, entity_id), *scripts_with_entity(hass, entity_id)})


def _name(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    if state is not None:
        return state.name
    entry = er.async_get(hass).async_get(entity_id)
    return (entry.name or entry.original_name if entry else None) or entity_id


def _custom(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any]:
    entity = _entity_of(hass, entry)
    members = _members(hass, entry.options.get(CONF_ENTITIES, []))
    entity_id = entity.entity_id if entity else None
    state = hass.states.get(entity_id) if entity_id else None
    return {
        "id": entry.entry_id,
        "name": (entity.name if entity else None) or entry.title,
        "icon": (entity.icon if entity else None) or "mdi:lightbulb-group",
        "entity_id": entity_id,
        "area_id": (area_of(hass, entity) if entity else None) or _member_area(hass, members),
        "on": state is not None and state.state == STATE_ON,
        "members": members,
        "used_by": used_by(hass, entity_id) if entity_id else [],
    }


def _standing(hass: HomeAssistant, area_id: str, entry: ConfigEntry) -> dict[str, Any]:
    """One area's Magic Areas groups. `groups` is empty while its light group feature is off."""
    settings = _light_groups(entry)
    registry = er.async_get(hass)
    own = [e for e in er.async_entries_for_config_entry(registry, entry.entry_id) if LIGHT_GROUPS in (e.unique_id or "")]
    switch = next((e.entity_id for e in own if e.domain == "switch"), None)
    lights = {key: e.entity_id for e in own if e.domain == LIGHT for key in STANDING_KEYS if e.entity_id.endswith(f"_{key}_lights")}
    groups = []
    for row in STANDING if settings is not None else ():
        key = row["key"]
        entity_id = lights.get(key) if hass.states.get(lights.get(key, "")) else None
        groups.append(
            {
                "key": key,
                "entity_id": entity_id,
                "on": entity_id is not None and hass.states.is_state(entity_id, STATE_ON),
                "members": list(settings.get(f"{key}_lights") or []),
                "states": [str(s) for s in settings.get(f"{key}_lights_states") or []],
            }
        )
    return {
        "entry_id": entry.entry_id,
        "enabled": settings is not None,
        "control": switch is not None and hass.states.is_state(switch, STATE_ON),
        "control_entity": switch,
        "excluded": [e for e in _config(entry).get(EXCLUDED) or [] if str(e).startswith(f"{LIGHT}.")],
        "groups": groups,
    }


def read_groups(hass: HomeAssistant, lighting_areas: Mapping[str, Any]) -> dict[str, Any]:
    """Standing and custom groups by area, and the custom groups that span areas."""
    zones = {zone for area in lighting_areas.values() for zone in area.ha_areas}
    out: dict[str, dict[str, Any]] = {}

    def area(area_id: str) -> dict[str, Any]:
        return out.setdefault(area_id, {"scenes": area_id in zones, "magic": None, "custom": []})

    for area_id, entry in magic_entries(hass).items():
        area(area_id)["magic"] = _standing(hass, area_id, entry)
    spread = []
    for entry in group_entries(hass):
        row = _custom(hass, entry)
        (area(row["area_id"])["custom"] if row["area_id"] else spread).append(row)
    for row in (*out.values(), {"custom": spread}):
        row["custom"].sort(key=lambda g: g["name"].casefold())
    names = {m: _name(hass, m) for m in _all_members(out, spread)}
    return {"standing": [dict(row) for row in STANDING], "areas": out, "spread": spread, "names": names}


def _all_members(areas: Mapping[str, Any], spread: list[dict[str, Any]]) -> set[str]:
    groups = [*spread, *(g for a in areas.values() for g in [*a["custom"], *((a["magic"] or {}).get("groups") or [])])]
    return {m for g in groups for m in g["members"]}


def _check_members(hass: HomeAssistant, area_id: str, wanted: list[str], before: Iterable[str]) -> list[str]:
    """The wanted lights without repeats. A light new to the group must be a single light of the area."""
    registry = er.async_get(hass)
    kept = set(before)
    for entity_id in wanted:
        if entity_id in kept:
            continue
        entry = registry.async_get(entity_id)
        if entry is None or entry.domain != LIGHT or entry.disabled_by is not None:
            raise GroupError(f"{entity_id} is not a light in the entity registry")
        if is_group(hass, entry):
            raise GroupError(f"{entity_id} is a group, and a group holds single lights")
        if area_of(hass, entry) != area_id:
            raise GroupError(f"{entity_id} is not in this area")
    return list(dict.fromkeys(wanted))


def set_standing(hass: HomeAssistant, area_id: str, key: str, members: list[str]) -> None:
    """Write one Magic Areas group's members. Every other setting of the entry stays."""
    entry = magic_entries(hass).get(area_id)
    if entry is None:
        raise GroupError("Magic Areas does not manage this area")
    settings = _light_groups(entry)
    if settings is None:
        raise GroupError("Light groups are off for this area in Magic Areas")
    field = f"{key}_lights"
    checked = _check_members(hass, area_id, members, settings.get(field) or [])
    options = deepcopy(dict(entry.options))
    features = deepcopy(dict(_config(entry)[FEATURES]))
    features[LIGHT_GROUPS] = {**features[LIGHT_GROUPS], field: checked}
    options[FEATURES] = features
    hass.config_entries.async_update_entry(entry, options=options)


def _custom_entry(hass: HomeAssistant, group_id: str) -> ConfigEntry:
    entry = next((e for e in group_entries(hass) if e.entry_id == group_id), None)
    if entry is None:
        raise GroupError("No such light group")
    return entry


def _clean_name(name: str) -> str:
    if not (name := name.strip()):
        raise GroupError("Give the group a name")
    return name


async def create_custom(hass: HomeAssistant, area_id: str, name: str, members: list[str]) -> str:
    """Create a light group helper in the area. The painters leave it alone, because they paint its members."""
    name = _clean_name(name)
    if ar.async_get(hass).async_get_area(area_id) is None:
        raise GroupError("No such area")
    checked = _check_members(hass, area_id, members, ())
    if not checked:
        raise GroupError("Pick at least one light")
    flows = hass.config_entries.flow
    step = await flows.async_init(GROUP, context={"source": SOURCE_USER})
    step = await flows.async_configure(step["flow_id"], {"next_step_id": LIGHT})
    step = await flows.async_configure(step["flow_id"], {CONF_NAME: name, CONF_ENTITIES: checked, HIDE_MEMBERS: False, ALL_ON: False})
    if step["type"] is not FlowResultType.CREATE_ENTRY:
        raise GroupError("Home Assistant did not create the group")
    entry: ConfigEntry = step["result"]
    if (entity := _entity_of(hass, entry)) is not None:
        labels = lr.async_get(hass)
        if labels.async_get_label(LIGHT_NO_AUTO) is None:
            labels.async_create(LIGHT_NO_AUTO)
        er.async_get(hass).async_update_entity(entity.entity_id, area_id=area_id, labels={*entity.labels, LIGHT_NO_AUTO})
    return entry.entry_id


async def update_custom(hass: HomeAssistant, group_id: str, *, name: str | None = None, members: list[str] | None = None) -> None:
    """Rename a custom group or change its members. Its entity id stays."""
    entry = _custom_entry(hass, group_id)
    if name is not None:
        name = _clean_name(name)
    if members is not None:
        before = _members(hass, entry.options.get(CONF_ENTITIES, []))
        entity = _entity_of(hass, entry)
        area_id = (area_of(hass, entity) if entity else None) or _member_area(hass, before) or ""
        checked = _check_members(hass, area_id, members, before)
        if not checked:
            raise GroupError("A group needs a light. Delete the group instead")
        if checked != before:
            hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_ENTITIES: checked})
            if entry.options.get(HIDE_MEMBERS):
                _hide_changed(hass, before, checked)
            await hass.config_entries.async_reload(entry.entry_id)
    if name is not None:
        hass.config_entries.async_update_entry(entry, title=name)
        if (entity := _entity_of(hass, entry)) is not None:
            er.async_get(hass).async_update_entity(entity.entity_id, name=name)


def _hide_changed(hass: HomeAssistant, before: list[str], after: list[str]) -> None:
    """Keep a group's `hide members` choice true for lights that join or leave it."""
    registry = er.async_get(hass)
    for entity_id in {*before} ^ {*after}:
        entry = registry.async_get(entity_id)
        if entry is None:
            continue
        if entity_id in after and entry.hidden_by is None:
            registry.async_update_entity(entity_id, hidden_by=er.RegistryEntryHider.INTEGRATION)
        elif entity_id in before and entry.hidden_by is er.RegistryEntryHider.INTEGRATION:
            registry.async_update_entity(entity_id, hidden_by=None)


async def delete_custom(hass: HomeAssistant, group_id: str) -> None:
    """Remove a custom group helper. Its lights stay."""
    await hass.config_entries.async_remove(_custom_entry(hass, group_id).entry_id)
