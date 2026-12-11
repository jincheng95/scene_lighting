"""The three resolvers, returning exactly what their scripts return.

- `resolve_scene_preset`: catalogue scene → SP preset fields.
- `resolve_wled_scene_effect`: `<Mood> / <Scene>` → per-role WLED config,
  or the default roles.
- `resolve_wled_preset`: the area's WLED preset select and the best matching
  device preset, read from the registries and the select's options.
"""

from __future__ import annotations

import copy
import re
from typing import Any

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import label_registry as lr

from .catalogue.schema import Catalogue
from .filters import jinja_str
from .labels import WLED_MASTER


def resolve_scene_preset(catalogue: Catalogue, preset_name: Any) -> dict[str, Any]:
    """Preset fields for a scene name. An unknown name gives id '' and zeros.

    The lookup is an exact dict lookup, as the script's `presets.get()` is, so a
    non-string name never matches.
    """
    scene = catalogue.scenes.get(preset_name)
    if scene is None:
        return {"preset_id": "", "preset_bri": 0, "warm": 0, "lights": [], "rgb": [], "dominant": [], "effects": {}}
    return {
        "preset_id": scene.sp_preset_id,
        "preset_bri": scene.bri,
        "warm": scene.warm,
        "lights": copy.deepcopy(scene.lights),
        "rgb": copy.deepcopy(scene.rgb),
        "dominant": list(scene.dominant),
        "effects": dict(scene.effects),
    }


def wled_role_key(mood: Any, scene: Any) -> str:
    """The role map key, `<Mood> / <Scene>`, built as the script's `~` builds it."""
    return f"{jinja_str(mood)} / {jinja_str(scene)}"


def resolve_wled_scene_effect(catalogue: Catalogue, mood: Any, scene: Any) -> dict[str, Any]:
    """Role configs for a mood and scene, or the default roles when the key is absent."""
    roles = catalogue.wled_roles.get(wled_role_key(mood, scene), catalogue.defaults.wled_roles)
    return roles.to_dict()


# --- resolve_wled_preset -----------------------------------------------------

_PRESET_SELECT = re.compile(r"select\..*_preset$")


def _is_entity_id(value: str) -> bool:
    try:
        cv.entity_id(value)
    except probatio.Invalid:
        return False
    return True


def _has_area_name(hass: HomeAssistant, value: str) -> bool:
    """True when template `area_name(value)` is not None.

    That holds for an area id, an entity with an area of its own or through its
    device, and a device with an effective area.
    """
    if ar.async_get(hass).async_get_area(value):
        return True
    devices = dr.async_get(hass)
    if _is_entity_id(value) and (entity := er.async_get(hass).async_get(value)):
        if entity.area_id:
            return True
        if entity.device_id and (device := devices.async_get(entity.device_id)) and dr.async_get_effective_area_id(hass, device):
            return True
    device = devices.async_get(value)
    return bool(device and dr.async_get_effective_area_id(hass, device))


def _area_id_by_name(hass: HomeAssistant, value: str) -> str | None:
    """Template `area_id(value)` for a value that `area_name()` rejected: an area name or alias.

    Its entity and device branches can only find what `area_name()` already
    rejected, so they always answer None here.
    """
    areas = ar.async_get(hass)
    if area := areas.async_get_area_by_name(value):
        return area.id
    if by_alias := areas.async_get_areas_by_alias(value):
        return by_alias[0].id
    return None


def area_entities(hass: HomeAssistant, area_id_or_name: Any) -> list[str]:
    """Template `area_entities()`: the area's own entities, then its devices' area-less entities.

    A value that `area_name()` accepts is used as the area id as it stands, as
    the template function does. An entity or device id therefore yields no
    entities, because no area carries that id.
    """
    value = str(area_id_or_name)
    area_id = value if _has_area_name(hass, value) else _area_id_by_name(hass, value)
    if area_id is None:
        return []
    entities = er.async_get(hass)
    out = [entry.entity_id for entry in er.async_entries_for_area(entities, area_id)]
    out.extend(
        entry.entity_id
        for device in dr.async_entries_for_area(dr.async_get(hass), area_id)
        for entry in er.async_entries_for_device(entities, device.id)
        if entry.area_id is None
    )
    return out


def label_entities(hass: HomeAssistant, label_id_or_name: str) -> list[str]:
    """Template `label_entities()`: a label id, or failing that a label name."""
    labels = lr.async_get(hass)
    if labels.async_get_label(label_id_or_name) is not None:
        label_id: str | None = label_id_or_name
    else:
        label = labels.async_get_label_by_name(label_id_or_name)
        label_id = label.label_id if label else None
    if label_id is None:
        return []
    return [entry.entity_id for entry in er.async_entries_for_label(er.async_get(hass), label_id)]


def preset_select(hass: HomeAssistant, area: Any) -> str:
    """The preset select of the area's WLED master, or ''.

    The last `wled_master` in area order wins, and the first `select.*_preset`
    of its device is the select. `wled.py` holds the two other finders and
    says how the three differ.
    """
    masters = label_entities(hass, WLED_MASTER)
    master = ""
    for entity_id in area_entities(hass, area):
        if entity_id in masters:
            master = entity_id
    if master == "":
        return ""
    entities = er.async_get(hass)
    entry = entities.async_get(master)
    device_id = entry.device_id if entry else None

    # A master without a device passes None on, as the template's device_entities() does.

    selects = [e.entity_id for e in er.async_entries_for_device(entities, device_id) if _PRESET_SELECT.search(e.entity_id)]  # type: ignore[arg-type]
    return selects[0] if selects else ""


def match_preset(options: Any, mood: Any, preset: Any) -> tuple[str, Any]:
    """(mode, option) for the 3-tier match: exact scene, mood wildcard, `Solid`, none.

    Matching ignores case. Within a tier the last matching option wins.
    """
    if isinstance(options, str):
        options = []
    try:
        options = list(options)
    except TypeError:
        options = []
    exact = f"{jinja_str(mood)} / {jinja_str(preset)}".lower()
    wildcard = f"{jinja_str(mood)} / *".lower()
    for mode, wanted in (("scene", exact), ("mood", wildcard), ("solid", "solid")):
        hits = [option for option in options if jinja_str(option).lower() == wanted]
        if hits:
            return mode, hits[-1]
    return "none", ""


def resolve_wled_preset(hass: HomeAssistant, area_name: Any, mood: Any, preset: Any) -> dict[str, Any]:
    """`{mode, name, select}` for the area's WLED preset select."""
    select = preset_select(hass, area_name)
    options: Any = []
    if select != "" and (state := hass.states.get(select)) is not None:
        options = state.attributes.get("options")
    mode, name = match_preset(options, mood, preset)
    return {"mode": mode, "name": name, "select": select}
