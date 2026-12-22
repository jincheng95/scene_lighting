"""Area state services: mood and scene picks, override toggles, the randomizer and the scene browser.

Each service replaces one script and takes its fields. Area state (the mood
and scene, the keep overrides and the trackers) goes through the state
layer. Under `helpers` and `mirror` the options manager automation still
repopulates the scene options, so `set_area_mood_scene` keeps the script's
handshake with it. Under `entities` the layer sets mood and scene at once.

Steps that the scripts ran as `script.<name>` go through `area_state.routes`,
so the shim, its run mode and the test spies see the same script calls.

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
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util

from . import calls
from .catalogue.schema import AreaStateSettings, Catalogue, Playlist
from .const import BACKEND_ENTITIES, BACKEND_MIRROR, DOMAIN, MOOD_ADAPTIVE, SCENE_SLEEP
from .decisions import note_branch, note_read
from .filters import to_float, to_int
from .hassview import is_state, state_attr, states
from .playlists import Moment, draw, fit_width, in_window, number, playlist_for_mode, random_moods, target_level
from .playlists import pick as pick_scene
from .state import layer as area_state
from .state.slots import KEEP_OFF, KEEP_ON, MOOD, SCENE, SEASON, TRACKER, Slot
from .steps import Run, required
from .tasks import spawn

DATA_RNG = f"{DOMAIN}_rng"

MISSING = ("unknown", "unavailable")
ON_PREFIXES = ("on/", "glow/")
INVERT = "invert"
TIME_FIT = "time_fit"
BOOLEAN = "input_boolean"


def rng(hass: HomeAssistant) -> Any:
    return hass.data.get(DATA_RNG, random)


def settings(run: Run) -> AreaStateSettings:
    return required(run.catalogue.defaults.area_state, "area_state")


def flag(value: Any) -> bool:
    """Jinja's `| default(false) | bool`."""
    if isinstance(value, str):
        return value.strip().lower() in ("true", "on", "yes", "1", "enable")
    return bool(value)


async def wait_for(hass: HomeAssistant, entity_id: str, test: Callable[[], bool], timeout: float) -> bool:
    """A `wait_template` on one entity that continues on timeout."""
    if test():
        return True
    done = asyncio.Event()

    @callback
    def changed(_event: Event) -> None:
        if test():
            done.set()

    unsub = async_track_state_change_event(hass, [entity_id], changed)
    try:
        async with asyncio.timeout(timeout):
            await done.wait()
        return True
    except TimeoutError:
        return False
    finally:
        unsub()


async def start(run: Run, route: str, variables: dict[str, Any]) -> None:
    """Start a route without waiting: `script.turn_on` for a script, a task for any other service."""
    domain, service = route.split(".", 1)
    if domain == "script":
        await run.call("script", "turn_on", {"variables": variables}, entities=route)
        return
    spawn(run.hass, calls.async_call(run.hass, domain, service, variables, parent=run.parent), route)


async def call_route(run: Run, route: str, data: dict[str, Any]) -> None:
    """A blocking `script.<name>` action."""
    domain, service = route.split(".", 1)
    await run.call(domain, service, data)


def area_row(s: AreaStateSettings, area: Any) -> dict[str, Any]:
    """The area's helper row, or a validation error naming the area."""
    if area not in s.areas:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="unknown_area", translation_placeholders={"area": repr(area)})
    return s.areas[area]


# --- set_area_mood_scene -------------------------------------------------------


async def set_area_mood_scene(run: Run, data: Mapping[str, Any]) -> None:
    area, mood, scene = data.get("area_name"), data.get("mood"), data.get("scene")

    # Without the area tables, a lighting area under `entities` still takes a pick.

    layer = area_state.layer_of(run.hass)
    if run.catalogue.defaults.area_state is None and layer is not None and layer.backend == BACKEND_ENTITIES and (key := layer.area_key(area)):
        note_branch("set mood and scene")
        if not flag(data.get("keep_overrides", False)):
            for zone in layer.catalogue.areas[key].ha_areas:
                for kind in (KEEP_OFF, KEEP_ON) if scene == SCENE_SLEEP else (KEEP_OFF,):
                    layer.set(Slot(kind, key, zone), "off", source="pick")
        layer.set_many([(Slot(MOOD, key), mood), (Slot(SCENE, key), scene)], source="pick")
        return
    s = settings(run)
    row = area_row(s, area)
    user_pick = not flag(data.get("keep_overrides", False))
    note_read(mood_entity=row["mood"], scene_entity=row["scene"], user_pick=user_pick)

    # A user pick clears keep_off, and keep_on for Sleep, before any select write.

    held = area_state.managed_slot(run.hass, row["mood"])
    owned = held is not None and held[0].backend == BACKEND_ENTITIES
    if user_pick and (row["keep_off"] or owned):
        note_branch("clear keep_off")
        await clear_keeps(run, row, KEEP_OFF)
    if user_pick and scene == SCENE_SLEEP and (row["keep_on"] or owned):
        note_branch("clear keep_on")
        await clear_keeps(run, row, KEEP_ON)

    if owned:
        layer, slot = held
        note_branch("set mood and scene")
        layer.set_many([(Slot(MOOD, slot.area), mood), (Slot(SCENE, slot.area), scene)], source="pick")
        return
    if area_state.read(run.hass, row["mood"]) != mood:
        note_branch("set mood")
        await run.call("input_select", "select_option", {"option": mood}, entities=row["mood"])
        hass, select = run.hass, row["scene"]
        blanked = await wait_for(hass, select, lambda: states(hass, select) == s.blank_option, s.handshake_timeout)
        listed = await wait_for(hass, select, lambda: scene in (state_attr(hass, select, "options") or []), s.handshake_timeout)
        note_read(blanked=blanked, listed=listed)
    await run.call("input_select", "select_option", {"option": scene}, entities=row["scene"])


async def clear_keeps(run: Run, row: Mapping[str, Any], kind: str) -> None:
    """Turn one kind of keep override off for every zone of the row's area."""
    held = area_state.managed_slot(run.hass, row["mood"])
    if held is None or held[0].backend != BACKEND_ENTITIES:
        await run.call("input_boolean", "turn_off", entities=row[kind])
        return
    layer, slot = held
    for zone in layer.catalogue.areas[slot.area].ha_areas:
        layer.set(Slot(kind, slot.area, zone), "off", source="pick")


# --- toggle_light_with_override_booleans ---------------------------------------


def tracker_of(s: AreaStateSettings, keep_on: str) -> str:
    """The tracker an area's keep_on boolean names, or '' when it does not fit the pattern."""
    head, _, tail = s.keep_on_pattern.partition("{slug}")
    if not (keep_on.startswith(head) and keep_on.endswith(tail)) or len(keep_on) <= len(head) + len(tail):
        return ""
    return s.tracker.format(slug=keep_on[len(head) : len(keep_on) - len(tail)])


def zone_tracker(hass: HomeAssistant, s: AreaStateSettings, keep_on: Any) -> str:
    """The tracker of the zone a keep_on entity belongs to, or ''."""
    held = area_state.managed_slot(hass, keep_on)
    if held is not None and held[1].kind == KEEP_ON:
        layer, slot = held
        return layer.id_for(Slot(TRACKER, slot.area, slot.zone))
    return tracker_of(s, str(keep_on))


async def toggle_light_with_override_booleans(run: Run, data: Mapping[str, Any]) -> None:
    s, hass = settings(run), run.hass
    keep_on, keep_off = data.get("keep_on_entity"), data.get("keep_off_entity")
    direction = data.get("direction", INVERT)
    tracker = zone_tracker(hass, s, keep_on)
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

    if want_off:
        note_branch("keep off")
        await area_state.write(run, keep_on, "off", source="toggle", domain=BOOLEAN)
        await area_state.write(run, keep_off, "on", source="toggle", domain=BOOLEAN)
    else:
        note_branch("keep on")
        await area_state.write(run, keep_off, "off", source="toggle", domain=BOOLEAN)
        await area_state.write(run, keep_on, "on", source="toggle", domain=BOOLEAN)


# --- randomize_area_scene ------------------------------------------------------


def choose(pick: Any, items: list[str]) -> str:
    """A random item, or '' from an empty list."""
    return pick.choice(items) if items else ""


def time_fit_target(hass: HomeAssistant, rand: Mapping[str, Any], sun_entity: str) -> float:
    """T on the perceived-brightness scale for the sun position now; 50 without one."""
    return target_level(rand["fit"]["lo"], rand["fit"]["hi"], number(states(hass, sun_entity)))


def in_season(hass: HomeAssistant, catalogue: Catalogue, mood: str) -> bool:
    """Whether a seasonal mood is on offer: its live switch, its helper, or its dates when neither has a value."""
    layer = area_state.layer_of(hass)
    state = catalogue.defaults.area_state
    toggle = state.randomizer["seasonal"].get(mood) if state is not None else None
    if layer is not None and layer.managed and not (toggle and layer.backend == BACKEND_MIRROR):
        held = layer.get(Slot(SEASON, name=mood))
        if held in (STATE_ON, STATE_OFF):
            return held == STATE_ON
    return area_state.is_on(hass, toggle) if toggle else in_window(catalogue.moods[mood].window, dt_util.now().date())


def moment_now(run: Run) -> Moment:
    """This moment: local time, the sun sensor, and each season's live switch."""
    hass, catalogue = run.hass, run.catalogue
    return Moment(dt_util.now(), number(states(hass, catalogue.defaults.sun_entity)), lambda mood: in_season(hass, catalogue, mood))


def takes(hass: HomeAssistant, mood_select: str, mood: str) -> bool:
    """Whether the area's mood select accepts a mood. A helper refuses one it does not list."""
    layer = area_state.layer_of(hass)
    return (layer is not None and layer.backend == BACKEND_ENTITIES) or mood in area_state.options(hass, mood_select)


def _offered(hass: HomeAssistant, playlist: Playlist, mood_select: str) -> Playlist:
    """The playlist without the moods a helper select does not list, because the helper refuses them."""
    layer = area_state.layer_of(hass)
    if layer is not None and layer.backend == BACKEND_ENTITIES:
        return playlist
    listed = area_state.options(hass, mood_select)
    return dataclasses.replace(
        playlist,
        moods={m: e for m, e in playlist.moods.items() if m in listed},
        scenes={k: e for k, e in playlist.scenes.items() if k.partition(" / ")[0] in listed},
    )


async def play_playlist(run: Run, data: Mapping[str, Any], name: str) -> bool:
    """Set one scene of a playlist on an area. False when the playlist has nothing to play now."""
    s, hass = settings(run), run.hass
    area = data.get("area_name")
    row = area_row(s, area)
    current = area_state.read(hass, row["scene"])
    drawn = draw(run.catalogue, _offered(hass, run.catalogue.playlists[name], row["mood"]), moment_now(run), avoid=current)
    chosen = pick_scene(rng(hass), drawn)
    note_read(playlist=name, fit_t=drawn.target, fit_window=drawn.width, fit_pool_size=len(drawn.fitting))
    if chosen is None:
        return False
    note_read(mood=chosen.mood, scene=chosen.scene)
    keep = flag(data.get("keep_overrides", False))
    await call_route(run, s.routes["set_area_mood_scene"], {"area_name": area, "mood": chosen.mood, "scene": chosen.scene, "keep_overrides": keep})
    return True


async def randomize_area_scene(run: Run, data: Mapping[str, Any]) -> None:
    s, hass = settings(run), run.hass
    rand, pick = s.randomizer, rng(hass)
    area, mode = data.get("area_name"), data.get("mode")
    row = area_row(s, area)

    # A named playlist plays, or fails when it has nothing to play. A mode plays
    # the playlist that stands in for it, and picks by itself when that one is empty.

    if named := data.get("playlist"):
        if named not in run.catalogue.playlists:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="unknown_playlist", translation_placeholders={"playlist": str(named)})
        note_branch("playlist")
        if not await play_playlist(run, data, named):
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="empty_playlist", translation_placeholders={"playlist": str(named)})
        return
    if stand_in := playlist_for_mode(run.catalogue, mode):
        note_branch("playlist for the mode")
        if await play_playlist(run, data, stand_in):
            return
        note_branch("the playlist is empty now")

    current_mood = area_state.read(hass, row["mood"])
    current_scene = area_state.read(hass, row["scene"])
    listed = area_state.options(hass, row["scene"])
    presets = {name: list(mood.scenes) for name, mood in run.catalogue.moods.items()}

    # Within the current mood, pick only scenes the scene select lists now.
    # When it lists none of the mood's catalogue scenes, the catalogue list stands.

    if current_mood in presets:
        presets[current_mood] = [sc for sc in presets[current_mood] if sc in listed] or presets[current_mood]
    records = run.catalogue.moods
    moods = [m for m in random_moods(run.catalogue) if not records[m].seasonal or (in_season(hass, run.catalogue, m) and takes(hass, row["mood"], m))]
    if unknown := [m for m in rand["base_moods"] if m not in presets]:
        note_read(unknown_moods=unknown)
    non_adaptive = [m for m in moods if m != MOOD_ADAPTIVE]
    colorful = [m for m in moods if m not in rand["neutral_moods"]]

    fit_scene = fit_mood = ""
    if mode == TIME_FIT:
        pn = rand["pn"]
        candidates: list[str] = []
        for m in non_adaptive:
            candidates += [sc for sc in presets[m] if sc in pn and sc not in candidates]
        target = time_fit_target(hass, rand, run.catalogue.defaults.sun_entity)
        width = fit_width(
            [pn[sc] for sc in candidates], target, to_float(data.get("tolerance", rand["tolerance"]), rand["tolerance"]), to_int(data.get("min_pool", rand["min_pool"]), rand["min_pool"])
        )
        fitting = [sc for sc in candidates if abs(pn[sc] - target) <= width]
        choices = [sc for sc in fitting if sc != current_scene] or fitting
        fit_scene = pick.choice(choices) if choices else ""
        fit_mood = next((m for m in non_adaptive if fit_scene in presets[m]), "")
        note_read(fit_t=target, fit_window=width, fit_pool_size=len(fitting))

    asked = data.get("mood", "") or ""
    if mode == "within_mood":
        mood = asked if asked in presets else current_mood
    elif mode == "any_mood":
        mood = choose(pick, moods)
    elif mode == "any_non_adaptive":
        mood = choose(pick, non_adaptive)
    elif mode == "colorful":
        mood = choose(pick, colorful)
    elif mode == TIME_FIT:
        mood = fit_mood or choose(pick, non_adaptive)
    else:
        mood = current_mood
    if mood not in presets or not presets[mood]:
        raise HomeAssistantError(translation_domain=DOMAIN, translation_key="no_scenes", translation_placeholders={"mood": str(mood)})
    if mode == TIME_FIT and fit_scene and mood == fit_mood:
        scene = fit_scene
    else:
        others = [sc for sc in presets[mood] if sc != current_scene]
        scene = pick.choice(others or presets[mood])
    note_read(mood=mood, scene=scene)
    await call_route(
        run,
        s.routes["set_area_mood_scene"],
        {"area_name": area, "mood": mood, "scene": scene, "keep_overrides": flag(data.get("keep_overrides", False))},
    )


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


async def checked_areas(run: Run, data: Mapping[str, Any], step: str, detail: str) -> list[str]:
    """The sent area list.

    An empty or unknown list logs an error under the script's logger and
    returns no areas. The script aborts there with `stop` and `error: true`,
    which a top-level script run swallows, so the caller sees no exception.
    """
    logger = f"script.{step}"
    names = area_list(data["areas"])
    known = [row["area_name"] for row in settings(run).browser["areas"]]
    unknown = [n for n in names if n not in known]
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
    route = s.routes["set_area_mood_scene"]
    mood, scene = data.get("mood"), data.get("scene")
    if sent(data, "areas"):
        note_branch("areas")
        for name in await checked_areas(run, data, "scene_browser_apply", f"mood {mood}, scene {scene}"):
            await start(run, route, {"area_name": name, "mood": mood, "scene": scene})
        return
    if data.get("source", "view") == "popup":
        view = data.get("view", s.browser["default_view"])
        select = s.browser["target"].format(view=view)
        if states(run.hass, select) in (*MISSING, "none"):
            note_branch("unknown surface")
            return
        note_branch("popup")
        await start(run, route, {"area_name": states(run.hass, select), "mood": mood, "scene": scene})
        return
    note_branch("view")
    for name in toggled(run):
        await start(run, route, {"area_name": name, "mood": mood, "scene": scene})


async def scene_browser_randomize(run: Run, data: Mapping[str, Any]) -> None:
    s = settings(run)
    rand, route = s.randomizer, s.routes["randomize_area_scene"]
    view = data.get("view", "")
    fit_on = str(data.get("fit", "off")).lower() == "time"
    forward = {
        "mode": TIME_FIT if fit_on else "within_mood",
        "mood": "" if fit_on else data.get("mood", ""),
        "tolerance": to_float(data.get("tolerance", rand["tolerance"]), rand["tolerance"]),
        "min_pool": to_int(data.get("min_pool", rand["min_pool"]), rand["min_pool"]),
    }
    if data.get("playlist"):
        forward = {"playlist": data["playlist"]}

        # The route can be a script that declares no playlist field.

        route = f"{DOMAIN}.randomize_area_scene"
    if sent(data, "areas"):
        note_branch("areas")
        detail = f"mood {data.get('mood', '')}, fit {data.get('fit', 'off')}"
        for name in await checked_areas(run, data, "scene_browser_randomize", detail):
            await start(run, route, {"area_name": name, **forward})
        return
    targets = s.browser["randomize_targets"]
    if view in targets:
        note_branch("popup")
        await start(run, route, {"area_name": states(run.hass, targets[view]), **forward})
        return
    note_branch("view")
    for name in toggled(run):
        await start(run, route, {"area_name": name, **forward})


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
        await call_route(run, s.routes["scene_browser_apply"], {"mood": mood, "scene": scene, "areas": data["areas"]})
        return
    await call_route(
        run,
        s.routes["scene_browser_apply"],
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
