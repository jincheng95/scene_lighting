"""Area state services: mood and scene picks, override toggles, the randomizer and the scene browser.

Each service replaces one script and takes its fields. Area state (the mood
and scene, the keep overrides and the trackers) goes through the state layer.
A step that sets another area's lights calls this integration's own service,
so each step files its own decision.

`area_name` is a HA area of a lighting area, or a lighting area's key.

Random picks use `rng(hass)`. It is the `random` module unless a caller
stores a seeded generator under `DATA_RNG`.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
import dataclasses
import random
from typing import Any

from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util import dt as dt_util

from .catalogue.schema import AreaStateSettings, Catalogue, Playlist
from .const import DOMAIN, MOOD_ADAPTIVE, SCENE_SLEEP
from .decisions import note_branch, note_read
from .filters import to_int
from .hassview import is_state, states
from .playlists import Moment, builtin_playlists, draw, in_window, number, playlist_for_mode
from .playlists import pick as pick_scene
from .state import StateLayer, layer_of
from .state import layer as area_state
from .state.slots import KEEP_OFF, KEEP_ON, MOOD, SCENE, SEASON, TRACKER, Slot
from .steps import Run

DATA_RNG = f"{DOMAIN}_rng"

MISSING = ("unknown", "unavailable")
ON_PREFIXES = ("on/", "glow/")
INVERT = "invert"
TIME_FIT = "time_fit"
COLORFUL = "colorful"
BOOLEAN = "input_boolean"


def rng(hass: HomeAssistant) -> Any:
    return hass.data.get(DATA_RNG, random)


def settings(run: Run) -> AreaStateSettings:
    return run.catalogue.defaults.area_state_or_default


def flag(value: Any) -> bool:
    """Jinja's `| default(false) | bool`."""
    if isinstance(value, str):
        return value.strip().lower() in ("true", "on", "yes", "1", "enable")
    return bool(value)


def declared(run: Run, area: Any) -> tuple[StateLayer, str]:
    """The layer and the lighting area a name means, or a validation error naming the area."""
    layer = layer_of(run.hass)
    key = layer.area_key(area) if layer is not None else None
    if layer is None or key is None:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="unknown_area", translation_placeholders={"area": repr(area)})
    return layer, key


# --- set_area_mood_scene -------------------------------------------------------


async def set_area_mood_scene(run: Run, data: Mapping[str, Any]) -> None:
    """Set an area's mood and scene at once. A user pick clears keep_off first, and keep_on for Sleep."""
    layer, key = declared(run, data.get("area_name"))
    mood, scene = data.get("mood"), data.get("scene")
    user_pick = not flag(data.get("keep_overrides", False))
    note_read(lighting_area=key, user_pick=user_pick)
    if user_pick:
        for kind in (KEEP_OFF, KEEP_ON) if scene == SCENE_SLEEP else (KEEP_OFF,):
            note_branch(f"clear {kind}")
            for zone in layer.catalogue.areas[key].ha_areas:
                layer.set(Slot(kind, key, zone), STATE_OFF, source="pick")
    note_branch("set mood and scene")
    layer.set_many([(Slot(MOOD, key), mood), (Slot(SCENE, key), scene)], source="pick")


# --- toggle_light_with_override_booleans ---------------------------------------


async def toggle_light_with_override_booleans(run: Run, data: Mapping[str, Any]) -> None:
    """Flip a zone's lights through its keep pair. The zone is `area_name`, or the one the `keep_on_entity` belongs to."""
    s, hass, layer = settings(run), run.hass, layer_of(run.hass)
    keep_on, keep_off = data.get("keep_on_entity"), data.get("keep_off_entity")
    direction = data.get("direction", INVERT)
    if name := data.get("area_name"):
        layer, key = declared(run, name)
        if len(zones := layer.zones(name)) > 1:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="needs_a_zone", translation_placeholders={"area": repr(name)})
        keep_on, keep_off = (layer.id_for(Slot(kind, key, zones[0])) for kind in (KEEP_ON, KEEP_OFF))
    held = layer.slot_of(keep_on) if layer is not None else None
    tracker = layer.id_for(Slot(TRACKER, held.area, held.zone)) if held is not None and held.kind == KEEP_ON else ""
    current = area_state.read(hass, tracker) if tracker else "unknown"
    lights_on = is_state(hass, data.get("light_entity"), STATE_ON)
    rest = current.split("/", 1)[1] if "/" in current else ""
    suffix = rest if ":" in rest else s.default_suffix
    shown = area_state.changed_at(hass, tracker) if tracker else None
    fresh = current not in MISSING and shown is not None and (dt_util.utcnow() - shown).total_seconds() < s.tracker_fresh_seconds
    declared_on = current.startswith(ON_PREFIXES) if fresh else lights_on
    want_off = declared_on if direction == INVERT else not lights_on
    note_read(tracker=tracker, current=current, lights_on=lights_on, fresh=fresh, want_off=want_off)

    if current not in MISSING and not fresh and lights_on != current.startswith(ON_PREFIXES) and direction == INVERT:
        note_branch("sync tracker")
        await area_state.write(run, tracker, ("on/" if lights_on else "off/") + suffix)

    note_branch("keep off" if want_off else "keep on")
    clear, hold = (keep_on, keep_off) if want_off else (keep_off, keep_on)
    await area_state.write(run, clear, STATE_OFF, source="toggle", domain=BOOLEAN)
    await area_state.write(run, hold, STATE_ON, source="toggle", domain=BOOLEAN)


# --- randomize_area_scene ------------------------------------------------------


def choose(pick: Any, items: list[str]) -> str:
    """A random item, or '' from an empty list."""
    return pick.choice(items) if items else ""


def in_season(hass: HomeAssistant, catalogue: Catalogue, mood: str) -> bool:
    """Whether a seasonal mood is on offer: its live switch, or its dates while that has no value."""
    held = area_state.get(hass, Slot(SEASON, name=mood))
    if held in (STATE_ON, STATE_OFF):
        return held == STATE_ON
    return in_window(catalogue.moods[mood].window, dt_util.now().date())


def moment_now(run: Run) -> Moment:
    """This moment: local time, the sun sensor, and each season's live switch."""
    hass, catalogue = run.hass, run.catalogue
    return Moment(dt_util.now(), number(states(hass, catalogue.defaults.sun_entity)), lambda mood: in_season(hass, catalogue, mood))


def tuned(playlist: Playlist, data: Mapping[str, Any]) -> Playlist:
    """The playlist with the caller's `tolerance` and `min_pool`, when it follows the sun."""
    asked = {k: v for k in ("tolerance", "min_pool") if (v := to_int(data.get(k), 0)) > 0}
    if playlist.brightness is None or not asked:
        return playlist
    return dataclasses.replace(playlist, brightness={**playlist.brightness, **asked})


async def play_playlist(run: Run, data: Mapping[str, Any], playlist: Playlist, name: str) -> bool:
    """Set one scene of a playlist on an area. False when the playlist has nothing to play now."""
    layer, key = declared(run, data.get("area_name"))
    drawn = draw(run.catalogue, tuned(playlist, data), moment_now(run), avoid=layer.get(Slot(SCENE, key)))
    chosen = pick_scene(rng(run.hass), drawn)
    note_read(playlist=name, fit_t=drawn.target, fit_window=drawn.width, fit_pool_size=len(drawn.fitting))
    if chosen is None:
        return False
    await set_pick(run, data, chosen.mood, chosen.scene)
    return True


async def set_pick(run: Run, data: Mapping[str, Any], mood: str, scene: str) -> None:
    note_read(mood=mood, scene=scene)
    keep = flag(data.get("keep_overrides", False))
    await run.step("set_area_mood_scene", {"area_name": data.get("area_name"), "mood": mood, "scene": scene, "keep_overrides": keep})


async def randomize_area_scene(run: Run, data: Mapping[str, Any]) -> None:
    """Pick a scene for an area: from a named playlist, from the playlist behind a mode, or from the mood."""
    hass, moods = run.hass, run.catalogue.moods
    layer, key = declared(run, data.get("area_name"))
    mode, playlists = data.get("mode"), run.catalogue.playlists

    if named := data.get("playlist"):
        if named not in playlists:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="unknown_playlist", translation_placeholders={"playlist": str(named)})
        note_branch("playlist")
        if not await play_playlist(run, data, playlists[named], named):
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="empty_playlist", translation_placeholders={"playlist": str(named)})
        return

    # A mode plays the playlist that claims it. Without one, or when it is empty now, the built-in mix plays.

    if mode in (TIME_FIT, COLORFUL):
        if claimed := playlist_for_mode(run.catalogue, mode):
            note_branch("playlist for the mode")
            if await play_playlist(run, data, playlists[claimed], claimed):
                return
            note_branch("the playlist is empty now")
        note_branch("built-in mix")
        if not await play_playlist(run, data, builtin_playlists(run.catalogue)[mode], ""):
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="empty_playlist", translation_placeholders={"playlist": mode})
        return

    current_mood, current_scene = layer.get(Slot(MOOD, key)), layer.get(Slot(SCENE, key))
    offered = [m for m, record in moods.items() if not record.seasonal or in_season(hass, run.catalogue, m)]
    asked = data.get("mood", "") or ""
    if mode == "any_mood":
        mood = choose(rng(hass), offered)
    elif mode == "any_non_adaptive":
        mood = choose(rng(hass), [m for m in offered if m != MOOD_ADAPTIVE])
    else:
        mood = asked if mode == "within_mood" and asked in moods else current_mood
    if mood not in moods or not moods[mood].scenes:
        raise HomeAssistantError(translation_domain=DOMAIN, translation_key="no_scenes", translation_placeholders={"mood": str(mood)})
    scenes = moods[mood].scenes
    await set_pick(run, data, mood, rng(hass).choice([sc for sc in scenes if sc != current_scene] or scenes))


# --- scene browser -------------------------------------------------------------


def area_list(raw: Any) -> list[str]:
    """The script's `area_list`: split, trimmed, lowercased, blanks dropped, unique."""
    items = raw.split(",") if isinstance(raw, str) else list(raw)
    out: list[str] = []
    for item in items:
        name = str(item).strip().lower()
        if name and name not in out:
            out.append(name)
    return out


def known_areas(run: Run) -> list[str]:
    """The names the scene browser may send: its own rows, then every zone of a lighting area."""
    rows = [row["area_name"] for row in settings(run).browser["areas"]]
    zones = [zone for area in run.catalogue.areas.values() for zone in area.ha_areas]
    return list(dict.fromkeys([*rows, *zones]))


async def checked_areas(run: Run, data: Mapping[str, Any], step: str, detail: str) -> list[str]:
    """The sent area list.

    An empty or unknown list logs an error under the script's logger and
    returns no areas. The script aborts there with `stop` and `error: true`,
    which a top-level script run swallows, so the caller sees no exception.
    """
    logger = f"script.{step}"
    names = area_list(data["areas"])
    known = known_areas(run)
    unknown = [n for n in names if n not in known and n not in run.catalogue.areas]
    if not names:
        message = f"{step}: areas was sent but is empty ({detail})"
        await run.call("system_log", "write", {"level": "error", "logger": logger, "message": message})
        note_branch("stop: areas was sent but is empty")
        return []
    if unknown:
        message = f"{step}: unknown area(s) {', '.join(unknown)}; valid: {', '.join(known)}"
        await run.call("system_log", "write", {"level": "error", "logger": logger, "message": message})
        note_branch("stop: unknown area name in areas")
        return []
    return names


def sent(data: Mapping[str, Any], key: str) -> bool:
    return data.get(key) is not None


def toggled(run: Run) -> list[str]:
    return [row["area_name"] for row in settings(run).browser["areas"] if is_state(run.hass, row["toggle"], STATE_ON)]


async def scene_browser_apply(run: Run, data: Mapping[str, Any]) -> None:
    s = settings(run)
    mood, scene = data.get("mood"), data.get("scene")
    if sent(data, "areas"):
        note_branch("areas")
        for name in await checked_areas(run, data, "scene_browser_apply", f"mood {mood}, scene {scene}"):
            run.step_async("set_area_mood_scene", {"area_name": name, "mood": mood, "scene": scene})
        return
    if data.get("source", "view") == "popup":
        view = data.get("view", s.browser["default_view"])
        select = s.browser["target"].format(view=view)
        if states(run.hass, select) in (*MISSING, "none"):
            note_branch("unknown surface")
            return
        note_branch("popup")
        run.step_async("set_area_mood_scene", {"area_name": states(run.hass, select), "mood": mood, "scene": scene})
        return
    note_branch("view")
    for name in toggled(run):
        run.step_async("set_area_mood_scene", {"area_name": name, "mood": mood, "scene": scene})


async def scene_browser_randomize(run: Run, data: Mapping[str, Any]) -> None:
    s = settings(run)
    view = data.get("view", "")
    fit_on = str(data.get("fit", "off")).lower() == "time"
    forward = {
        "mode": TIME_FIT if fit_on else "within_mood",
        "mood": "" if fit_on else data.get("mood", ""),
        **{k: data[k] for k in ("tolerance", "min_pool") if sent(data, k)},
    }
    if data.get("playlist"):
        forward = {"playlist": data["playlist"]}
    if sent(data, "areas"):
        note_branch("areas")
        detail = f"mood {data.get('mood', '')}, fit {data.get('fit', 'off')}"
        for name in await checked_areas(run, data, "scene_browser_randomize", detail):
            run.step_async("randomize_area_scene", {"area_name": name, **forward})
        return
    targets = s.browser["randomize_targets"]
    if view in targets:
        note_branch("popup")
        run.step_async("randomize_area_scene", {"area_name": states(run.hass, targets[view]), **forward})
        return
    note_branch("view")
    for name in toggled(run):
        run.step_async("randomize_area_scene", {"area_name": name, **forward})


async def scene_browser_randomize_favourites(run: Run, data: Mapping[str, Any]) -> None:
    s = settings(run)
    favourites = list(data.get("favourites") or [])
    exclude = data.get("exclude", "")
    pool = [f for f in favourites if f != exclude] or favourites
    pick = rng(run.hass).choice(pool) if pool else ""
    mood, _, scene = pick.partition(" / ") if " / " in pick else ("", "", "")
    note_read(pick=pick)
    if not (mood and scene):
        note_branch("no pick")
        return
    if sent(data, "areas"):
        await run.step("scene_browser_apply", {"mood": mood, "scene": scene, "areas": data["areas"]})
        return
    await run.step(
        "scene_browser_apply",
        {"mood": mood, "scene": scene, "source": data.get("source", "view"), "view": data.get("view", s.browser["default_view"])},
    )


async def scene_browser_select_occupied(run: Run, data: Mapping[str, Any]) -> None:
    rows = settings(run).browser["occupied"]

    def write(row: Mapping[str, Any]) -> Awaitable[None]:
        on = any(is_state(run.hass, p, STATE_ON) for p in row["presence"])
        return run.call("input_boolean", "turn_on" if on else "turn_off", entities=row["toggle"])

    await asyncio.gather(*(write(row) for row in rows))


AREA_STATE_STEPS: dict[str, Callable[[Run, Mapping[str, Any]], Awaitable[None]]] = {
    "set_area_mood_scene": set_area_mood_scene,
    "toggle_light_with_override_booleans": toggle_light_with_override_booleans,
    "randomize_area_scene": randomize_area_scene,
    "scene_browser_apply": scene_browser_apply,
    "scene_browser_randomize": scene_browser_randomize,
    "scene_browser_randomize_favourites": scene_browser_randomize_favourites,
    "scene_browser_select_occupied": scene_browser_select_occupied,
}
