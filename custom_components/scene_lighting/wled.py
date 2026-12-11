"""WLED knowledge: preset sync, the `ps`-clear rules, wake order and the Solid release.

Device facts the painters must respect.

- A preset load fades for 0.7 s. Any state write inside the fade that
  carries a master brightness other than the pre-load one clears the
  device's preset marker (`ps: -1`), and a segment write clears it at any
  time. A plain on or off never clears it.
- Every device's slot 1 preset is named `Solid` and stores master
  brightness 255, so a 255 pin after a Solid load is a no-op. Presets whose
  name starts with the gear sign are utilities and never count as a scene.
- python-wled's segment write sends no top-level `on`, so segment paint
  into a dark device stays invisible until the master wakes.

Rules the painters follow (design rules 10, 11, 16 and 22).

- Order: bulbs, then segment paint, then the first master write, then the
  first effect. A dark master is pre-painted before it wakes.
- One writer per change: when the device made a change (an external stamp
  for this area, mood and scene younger than 30 s, or the select already
  showing the preset) HA sends it nothing.
- An HA-originated preset load is recorded first in the request ledger
  (`<preset>|<epoch>`, newest five), so the sync automation drops its echo.
- A master pin after a load waits out the fade unless every master already
  sat on at 255.
- The Solid release fires for a live preset or a stale non-Solid effect,
  never for a merely dark master.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .catalogue.schema import Catalogue
from .const import MOOD_ADAPTIVE, ROLES
from .decisions import note_branch, note_read
from .filters import jinja_str, to_float, to_int
from .hassview import area_entities, device_entities, device_id, expand, expanded_ids, is_state, label_entities, native, state_attr, states
from .labels import LIGHT_NO_ADAPTIVE, WLED_MASTER, WLED_ROLE_LABELS
from .resolvers import resolve_wled_scene_effect
from .state import layer as area_state
from .steps import Run

SOLID = "Solid"
UTILITY_PREFIX = "⚙"
PIN_BRIGHTNESS = 255
GLOW_MASTER_BRIGHTNESS = 51
FADE_WAIT = 0.8
EXTERNAL_WINDOW = 30
REQUEST_LEDGER_SIZE = 5
UNSET_TEXT = ("", "unknown", "unavailable")

# Three finders read a device's preset select, each as its own script does.
# `preset_select_of` (ASPB, the release script) takes the first match on the
# light's device. `area_preset_select` (AMAL) takes the first master's
# device. `resolvers.preset_select` (resolve_wled_preset) takes the last
# master in area order. Keep them apart; parity depends on the difference.

_PRESET_SELECT = re.compile(r"^select\..*_preset$")


# --- Reading the device ---------------------------------------------------------


def masters_in_area(hass: HomeAssistant, area: Any) -> list[str]:
    """Every `wled_master` in the area, in area order."""
    masters = label_entities(hass, WLED_MASTER)
    return [e for e in area_entities(hass, area) if e in masters]


def role_segments(hass: HomeAssistant, area: Any) -> list[str]:
    """Role-labelled segment lights in the area, in area order."""
    role_ids = [e for label in WLED_ROLE_LABELS for e in label_entities(hass, label)]
    return [e for e in area_entities(hass, area) if e.startswith("light.") and e in role_ids]


def has_role_labels(hass: HomeAssistant, area: Any) -> bool:
    """AMAL `area_has_wled`: any area entity carries a role label."""
    role_ids = [e for label in WLED_ROLE_LABELS for e in label_entities(hass, label)]
    return any(e in role_ids for e in area_entities(hass, area))


def is_wled(hass: HomeAssistant, entity_id: str) -> bool:
    """The WLED integration provides the entity."""
    entry = er.async_get(hass).async_get(entity_id)
    return entry is not None and entry.platform == "wled"


def preset_select_of(hass: HomeAssistant, entity_id: Any) -> str:
    """The first `select.*_preset` on the entity's device, or ''."""
    return next((e for e in device_entities(hass, device_id(hass, entity_id)) if _PRESET_SELECT.match(e)), "")


def area_preset_select(hass: HomeAssistant, masters: list[str]) -> str:
    """AMAL `wled_preset_select`: the preset select of the first master's device."""
    if not masters:
        return ""
    return next((e for e in device_entities(hass, device_id(hass, masters[0])) if e.startswith("select.") and e.endswith("_preset")), "")


def masters_dark(hass: HomeAssistant, masters: list[str]) -> bool:
    """Every master reads `off`. `unavailable` counts as not dark."""
    return len(masters) > 0 and len(expanded_ids(hass, masters, "off")) == len(masters)


def masters_pre_pinned(hass: HomeAssistant, masters: list[str]) -> bool:
    """Every master sits on at brightness 255, so a pin is a no-op."""
    pinned = [s for s in expand(hass, masters) if s.state == "on" and s.attributes.get("brightness") == PIN_BRIGHTNESS]
    return len(masters) > 0 and len(pinned) == len(masters)


def stale_effect(hass: HomeAssistant, masters: list[str]) -> bool:
    """A lit segment on a master's device runs a non-Solid effect."""
    for master in masters:
        for entity in device_entities(hass, device_id(hass, master)):
            if entity.startswith("light.") and entity not in masters and is_state(hass, entity, "on"):
                effect = state_attr(hass, entity, "effect")
                if effect is not None and effect != SOLID:
                    return True
    return False


def live_scene_preset(hass: HomeAssistant, select: str) -> bool:
    """The select shows a scene preset: listed, not Solid, not a utility."""
    shown = states(hass, select)
    return select != "" and shown in (state_attr(hass, select, "options") or []) and shown != SOLID and not shown.startswith(UTILITY_PREFIX)


def release_needed(hass: HomeAssistant, select: str, live_at_start: bool, stale_fx: bool) -> bool:
    """AMAL `wled_release`: load Solid for a live preset or a stale effect."""
    if select == "":
        return False
    options = state_attr(hass, select, "options") or []
    shown = states(hass, select)
    return SOLID in options and shown != SOLID and not shown.startswith(UTILITY_PREFIX) and (shown in options or live_at_start or stale_fx)


# --- Preset sync (rule 11) -------------------------------------------------------


def external_change(hass: HomeAssistant, stamp_helper: str, area: Any, mood: Any, preset: Any, now: float) -> bool:
    """The sync automation stamped this area, mood and scene within the window."""
    parts = area_state.read(hass, stamp_helper).split("|")
    return (
        len(parts) == 3
        and parts[0] == area
        and parts[1] == f"{jinja_str(mood)}:{jinja_str(preset)}"
        and (now - to_float(parts[2], 0)) < EXTERNAL_WINDOW
    )


def ledger_with_request(previous: str, name: Any, now: float) -> str:
    """The request ledger with `<preset>|<epoch>` added first, newest five kept."""
    entries = [] if previous in UNSET_TEXT else previous.split(";")
    return ";".join(([f"{jinja_str(name)}|{int(now)}"] + entries)[:REQUEST_LEDGER_SIZE])


def exact_active(hass: HomeAssistant, helper: str) -> list[str]:
    """Lights marked as showing their exact device preset."""
    return [x for x in area_state.read(hass, helper).split(",") if x not in UNSET_TEXT]


def with_exact_active(active: list[str], light: str) -> str:
    """The active list with `light` added once."""
    out: list[str] = []
    for item in [*active, light]:
        if item not in out:
            out.append(item)
    return ",".join(out)


def exact_hits(hass: HomeAssistant, lights: list[str], mood: Any, preset: Any) -> list[dict[str, str]]:
    """Exact-preset lights whose device lists `<Mood> / <Scene>`, ignoring case."""
    want = f"{jinja_str(mood)} / {jinja_str(preset)}".lower()
    hits = []
    for light in lights:
        select = preset_select_of(hass, light)
        for option in state_attr(hass, select, "options") or []:
            if jinja_str(option).lower() == want:
                hits.append({"e": light, "select": select, "name": option})
    return hits


async def exact_preset_release(run: Run, lights: list[str]) -> None:
    """`script.wled_exact_preset_release`: back to Solid, then clear the active mark."""
    hass = run.hass
    helper = run.helper("exact_preset_active")
    for light in lights:
        select = preset_select_of(hass, light)
        active = exact_active(hass, helper)
        options = state_attr(hass, select, "options") or []
        shown = states(hass, select)
        effect = state_attr(hass, light, "effect")
        need = (
            select != ""
            and SOLID in options
            and not shown.startswith(UTILITY_PREFIX)
            and (light in active or (shown in options and shown != SOLID) or (effect is not None and effect != SOLID))
        )
        note_read(**{light: {"select": select, "active": light in active, "release": need}})
        if need:
            await run.call("select", "select_option", {"option": SOLID}, entities=select, coe=True)
        if light in active:
            await area_state.write(run, helper, ",".join(a for a in active if a != light), coe=True)


# --- Effects layer ---------------------------------------------------------------


def _scene_data(cfg: dict[str, Any], mood: Any, functional: bool) -> dict[str, Any]:
    data: dict[str, Any] = {"effect": cfg["effect"]}
    if functional:
        data["transition"] = 1
    if mood != MOOD_ADAPTIVE:
        data["brightness"] = to_int(cfg["brightness"])
        if "color" in cfg:
            data["rgbw_color"] = cfg["color"]
    return data


def role_configs(catalogue: Catalogue, mood: Any, preset: Any) -> dict[str, dict[str, Any]]:
    """The config of each role the effects layer paints, in role order.

    A role the scene's map leaves out takes the default map's entry. A role
    absent from both is left out, and its segments are not painted.
    """
    config = resolve_wled_scene_effect(catalogue, native(mood), native(preset))
    fallback = catalogue.defaults.wled_roles.to_dict()
    out = {}
    for role in ROLES:
        cfg = config.get(role) or fallback.get(role)
        if cfg is not None:
            out[role] = cfg
    return out


async def apply_wled_area(run: Run, catalogue: Catalogue, area: Any, mood: Any, preset: Any, segment_preset: Any) -> None:
    """`script.apply_wled_area`: master on at 255, then per-role effect, palette and motion."""
    hass = run.hass
    config = role_configs(catalogue, mood, preset)
    masters = label_entities(hass, WLED_MASTER)
    master = next((e for e in area_entities(hass, area) if e in masters), "")
    segments = {
        role: [e for e in area_entities(hass, area) if e in label_entities(hass, label) and e.startswith("light.")]
        for label, role in WLED_ROLE_LABELS.items()
    }
    phase1 = []
    phase2 = []
    for role, cfg in config.items():
        data = _scene_data(cfg, mood, role == "functional")
        for seg in segments[role]:
            phase1.append({"seg": seg, "scene_data": data, "palette": cfg["palette"]})
            number = seg.replace("light.", "number.")
            phase2.append(
                {
                    "seg": seg,
                    "speed": to_int(cfg.get("speed", -1)),
                    "intensity": to_int(cfg.get("intensity", -1)),
                    "speed_entity": f"{number}_speed",
                    "intensity_entity": f"{number}_intensity",
                }
            )
    note_read(master=master, segments=segments)

    if segment_preset != "" and master != "":
        await run.call("light", "turn_on", {"effect": native(segment_preset)}, entities=master, coe=True)
    if master != "":
        await run.call("light", "turn_on", {"brightness": PIN_BRIGHTNESS}, entities=master, coe=True)

    for item in phase1:
        seg = item["seg"]
        if mood == MOOD_ADAPTIVE and seg in label_entities(hass, LIGHT_NO_ADAPTIVE):
            await run.call("light", "turn_off", entities=seg, coe=True)
            continue
        await asyncio.gather(
            run.call("light", "turn_on", dict(item["scene_data"]), entities=seg, coe=True),
            run.call("select", "select_option", {"option": native(item["palette"])}, entities=f"{seg.replace('light.', 'select.')}_color_palette", coe=True),
        )

    if not any(key in cfg for cfg in config.values() for key in ("speed", "intensity")):
        return
    note_branch("motion")
    for item in phase2:
        on_device = device_entities(hass, device_id(hass, item["seg"]))
        writes = []
        for key in ("speed", "intensity"):
            value, entity = item[key], item[f"{key}_entity"]
            if value >= 0 and entity in on_device and to_int(states(hass, entity), -1) != value:
                writes.append(run.call("number", "set_value", {"value": value}, entities=entity, coe=True))
        if writes:
            await asyncio.gather(*writes)
