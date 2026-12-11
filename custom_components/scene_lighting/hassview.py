"""Python twins of the template functions the painter scripts read state with.

Each function answers exactly as its template namesake does in Core
2026.12, including the quirks the scripts lean on. `native` restates what a
script does to a value it writes as `'{{ value }}'`: render it to text, then
parse the text back the way Home Assistant parses a template result.
"""

from __future__ import annotations

from collections.abc import Iterable
from itertools import chain
from typing import Any

from homeassistant.const import ATTR_ENTITY_ID, ATTR_PERSONS, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity as entity_helper
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.template import _parse_result
from homeassistant.util import dt as dt_util

from .labels import entity_labels
from .resolvers import area_entities, label_entities

__all__ = [
    "area_entities",
    "device_entities",
    "device_id",
    "entity_labels",
    "expand",
    "is_state",
    "label_entities",
    "native",
    "now_timestamp",
    "state_attr",
    "states",
]


def states(hass: HomeAssistant, entity_id: Any) -> str:
    """`states(entity_id)`: the state, or `unknown` when the entity has none."""
    state = hass.states.get(str(entity_id))
    return STATE_UNKNOWN if state is None else state.state


def is_state(hass: HomeAssistant, entity_id: Any, value: Any) -> bool:
    """`is_state(entity_id, value)`."""
    state = hass.states.get(str(entity_id))
    return state is not None and (state.state == value or (isinstance(value, list) and state.state in value))


def state_attr(hass: HomeAssistant, entity_id: Any, name: str) -> Any:
    """`state_attr(entity_id, name)`: the attribute, or None."""
    state = hass.states.get(str(entity_id))
    return None if state is None else state.attributes.get(name)


def expand(hass: HomeAssistant, *args: Any) -> list[State]:
    """`expand(...)`: states with `group` entities replaced by their members.

    Core walks a stack, so a flat list comes back in reverse order. Entities
    with no state drop out and each entity appears once.
    """
    search = list(args)
    found: dict[str, State] = {}
    sources = entity_helper.entity_sources(hass)
    while search:
        entity = search.pop()
        if isinstance(entity, str):
            entity_id = entity
            if (entity := hass.states.get(entity)) is None:
                continue
        elif isinstance(entity, State):
            entity_id = entity.entity_id
        elif isinstance(entity, Iterable):
            search += entity
            continue
        else:
            continue
        if entity_id in found:
            continue
        domain = entity.domain
        if domain == "group" or ((source := sources.get(entity_id)) and source["domain"] == "group"):
            if members := entity.attributes.get(ATTR_ENTITY_ID):
                search += members
        elif domain == "zone":
            if persons := entity.attributes.get(ATTR_PERSONS):
                search += persons
        else:
            found[entity_id] = entity
    return list(found.values())


def expanded_ids(hass: HomeAssistant, entities: Iterable[Any], state: str) -> list[str]:
    """`expand(entities) | selectattr('state', 'eq', state) | map(attribute='entity_id') | list`."""
    return [s.entity_id for s in expand(hass, list(entities)) if s.state == state]


def device_id(hass: HomeAssistant, entity_id_or_device_name: Any) -> str | None:
    """`device_id(...)`: the entity's device, else the device with that name."""
    entity = er.async_get(hass).async_get(entity_id_or_device_name)
    if entity is not None:
        return entity.device_id
    devices = dr.async_get(hass)
    return next(
        (
            device.id
            for device in chain(devices.devices, devices.child_devices)
            if (name := device.name_by_user or device.name) and str(entity_id_or_device_name) == name
        ),
        None,
    )


def device_entities(hass: HomeAssistant, device: Any) -> list[str]:
    """`device_entities(device_id)`: the device's enabled entities in registry order."""
    return [entry.entity_id for entry in er.async_entries_for_device(er.async_get(hass), device)]


def now_timestamp() -> float:
    """`as_timestamp(now())`."""
    return dt_util.utcnow().timestamp()


def jinja_text(value: Any) -> str:
    """The text `{{ value }}` prints."""
    return value if isinstance(value, str) else str(value)


def native(value: Any) -> Any:
    """What `'{{ value }}'` hands a service or a variable."""
    return _parse_result(jinja_text(value))
