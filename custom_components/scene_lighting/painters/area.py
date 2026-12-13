"""Area painter: `script.apply_magic_area_lighting` (AMAL).

The painter reads the area's pools from the Magic Areas groups and labels,
settles the effective mood and scene (the tracker answers a resume), then
takes one of five cases.

| Case | When | Does |
|---|---|---|
| A | `off` | Sleep pre-dim, then lights off; Matter at transition 0 |
| E | `on` with Adaptive:Sleep, outside `sleep_scene_areas` | everything off but the sleep set, which paints as a night light |
| B | `on`, resume | Adaptive: bulbs, accent segments off, dark-master pre-paint, wake, Solid release, effects, segment paint. A scene: ASPB |
| C | `on`, new mood or scene | Adaptive: Solid release, bulbs and segments, wake. A scene: ASPB. Then effects and segment paint |
| D | `glow` | Adaptive at a fifth of the level, or the scene at a clamped level with the masters at 51 |

Adaptive paths end with the Matter lights, started in the background.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from ..catalogue.schema import AreaSettings
from ..const import GLOW_CLAMP_PCT, GLOW_DIVISOR, GLOW_SCENE_CLAMP, MOOD_ADAPTIVE, SCENE_DEFAULT, SCENE_SLEEP
from ..decisions import note_branch, note_read
from ..filters import ha_round, to_float, to_int
from ..hassview import area_entities, device_entities, device_id, expand, expanded_ids, is_state, label_entities, native, state_attr, states
from ..labels import (
    FIXED_CT_LABELS,
    LIGHT_NO_ADAPTIVE,
    LIGHT_NO_AUTO,
    LIGHT_SLEEP,
    MAGIC_AREA_GROUP,
    MATTER,
    SCENE_DOMINANT_COLOUR_ONLY,
    WLED_EXACT_PRESET,
    WLED_FUNCTIONAL,
    WLED_MASTER,
)
from ..resolvers import resolve_scene_preset
from ..steps import Run
from .. import wled
from ..state import layer as area_state

RGB_MODES = ("rgb", "rgbw", "rgbww", "hs", "xy")


def slug_for(aliases: Mapping[str, str], area: Any) -> Any:
    return aliases.get(area, area) if isinstance(area, str) else area


def tracker_for(settings: AreaSettings, area: Any) -> str:
    """AMAL `tracking_entity`: the area's tracker helper."""
    return settings.tracker.format(slug=slug_for(settings.tracker_slug_aliases, area))


def exclude_list(run: Run, area: Any, exclude: Any) -> list[str]:
    """AMAL `exclude_list`: the caller's exclusions plus the configured conditional ones."""
    out = list(exclude) if exclude is not None else []
    for rule in run.areas.extra_excludes:
        if area == rule["area"] and not is_state(run.hass, rule["unless_entity"], rule["unless_state"]):
            out = out + [rule["entity"]]
    return out


def bound_overrides(settings: AreaSettings, area: Any, scene: Any) -> dict[str, int]:
    """AMAL `al_*_ov`: the scene's Adaptive bounds, 0 where the helpers decide."""
    row = settings.area_preset_bounds.get(area, {}).get(scene) or settings.preset_bounds.get(scene)
    return dict(row) if row else {"bri_min": 0, "bri_max": 0, "k_min": 0, "k_max": 0}


def tracker_parts(current: str) -> tuple[str, str] | None:
    """(mood, scene) from a `<prefix>/<Mood>:<Scene>` tracker, or None."""
    if "/" in current and ":" in current:
        return current.split("/", 1)[1].split(":", 1)[0], current.split(":", 1)[1]
    return None


@dataclass(slots=True)
class Pools:
    """AMAL [1] atoms."""

    area_lights: list[str] = field(default_factory=list)
    masters: list[str] = field(default_factory=list)
    segments: list[str] = field(default_factory=list)
    has_wled: bool = False
    standalone: list[str] = field(default_factory=list)
    candidates: list[str] = field(default_factory=list)
    rgb: list[str] = field(default_factory=list)
    ct: list[str] = field(default_factory=list)
    ct_fixed: list[str] = field(default_factory=list)
    paint_segments: list[str] = field(default_factory=list)
    select: str = ""
    dark: bool = False
    stale_fx: bool = False
    pre_pinned: bool = False
    live_at_start: bool = False
    matter: list[str] = field(default_factory=list)
    sleep_set: list[str] = field(default_factory=list)


def read_pools(run: Run, area: Any, excluded: list[str]) -> Pools:
    """AMAL [1]: pools from the MA groups, labels and the WLED device state."""
    hass, settings = run.hass, run.areas
    slug = slug_for(settings.group_slug_aliases, area)
    no_auto = label_entities(hass, LIGHT_NO_AUTO) + label_entities(hass, MAGIC_AREA_GROUP)

    def members(group: str) -> list[str]:
        return list(state_attr(hass, settings.groups[group].format(slug=slug), "entity_id") or [])

    pools = Pools()
    pools.area_lights = [
        e
        for e in members("all_lights")
        if e.startswith("light.") and e not in no_auto and e not in excluded and not e.startswith(settings.group_prefix)
    ]
    pools.masters = wled.masters_in_area(hass, area)
    pools.segments = wled.role_segments(hass, area)
    pools.has_wled = wled.has_role_labels(hass, area)
    pools.standalone = [e for e in members("accent_lights") if e in pools.area_lights]
    pools.candidates = [e for e in members("overhead_lights") if e in pools.area_lights]
    pools.rgb = [
        e for e in pools.candidates if any(str(m) in RGB_MODES for m in (state_attr(hass, e, "supported_color_modes") or []))
    ]
    wled_masters = label_entities(hass, WLED_MASTER)
    pools.ct = [e for e in pools.candidates if e not in pools.rgb and e not in wled_masters]
    fixed = [e for label in FIXED_CT_LABELS for e in label_entities(hass, label)]
    pools.ct_fixed = [e for e in pools.ct if e in fixed]
    no_adaptive = label_entities(hass, LIGHT_NO_ADAPTIVE)
    pools.paint_segments = [e for e in pools.segments if e not in no_adaptive]
    pools.select = wled.area_preset_select(hass, pools.masters)
    pools.dark = wled.masters_dark(hass, pools.masters)
    pools.stale_fx = wled.stale_effect(hass, pools.masters)
    pools.pre_pinned = wled.masters_pre_pinned(hass, pools.masters)
    pools.live_at_start = wled.live_scene_preset(hass, pools.select)
    pools.matter = label_entities(hass, MATTER)
    sleep_label = label_entities(hass, LIGHT_SLEEP)
    pools.sleep_set = [
        e
        for e in area_entities(hass, area)
        if e.startswith("light.") and e in sleep_label and e not in excluded and state_attr(hass, e, "entity_id") is None
    ]
    return pools


class AreaPaint:
    """One AMAL run."""

    def __init__(self, run: Run, data: Mapping[str, Any]) -> None:
        self.run = run
        self.hass = run.hass
        self.data = data
        self.target_state = data.get("target_state")
        self.area = data.get("area_name")
        self.transition = to_float(data.get("transition", 0))
        settings = run.areas
        self.excluded = exclude_list(run, self.area, data.get("exclude_entities", []))
        self.tracker = tracker_for(settings, self.area)
        self.pools = read_pools(run, self.area, self.excluded)

        mood = data.get("mood", "")
        preset = data.get("preset", "")
        self.is_resume = mood == "" or preset == ""
        parts = tracker_parts(area_state.read(self.hass, self.tracker))
        self.mood = native(mood) if mood != "" else native(parts[0] if parts else MOOD_ADAPTIVE)
        self.preset = native(preset) if preset != "" else native(parts[1] if parts else SCENE_DEFAULT)
        bound_scene = preset if preset != "" else (parts[1] if parts else SCENE_DEFAULT)
        self.bounds = bound_overrides(settings, self.area, bound_scene)
        self.suppress = self._muted_suppress()
        self.adaptive = self.mood == MOOD_ADAPTIVE
        self.sleeping = self.preset == SCENE_SLEEP
        self.sleep_entry = self._sleep_entry()

    def _sleep_entry(self) -> bool:
        """A paint that moves a lit area into Sleep.

        A resume, or a transition into a fully dark area, lights the area as
        presence asks, so neither counts. A WLED segment counts as lit only
        through its master, because a segment under a dark master emits
        nothing. Only a master that reads `on` counts; an `unavailable` one
        lights nothing.
        """
        p = self.pools
        if not (
            self.target_state == "on"
            and self.adaptive
            and self.sleeping
            and not self.is_resume
            and self.run.catalogue.defaults.sleep_or_default.keep_dark_lights_dark_on_entry
        ):
            return False
        bulbs = [e for e in p.candidates + p.standalone + p.sleep_set if e not in p.masters + p.segments]
        return bool(expanded_ids(self.hass, bulbs + p.masters, "on"))

    def lit_only(self, lights: list[str]) -> list[str]:
        """On a Sleep entry, the lights that are on now. Otherwise all of them."""
        if not self.sleep_entry:
            return lights
        lit = expanded_ids(self.hass, lights, "on")
        return [e for e in lights if e in lit]

    def _muted_suppress(self) -> list[str]:
        p = self.pools
        for rule in self.run.areas.muted_suppress:
            if (
                self.area == rule["area"]
                and self.mood == rule["mood"]
                and self.preset == rule["preset"]
                and not is_state(self.hass, rule["bypass"], "on")
            ):
                return [e for e in p.candidates + p.standalone + p.paint_segments if e not in rule["keep"]]
        return []

    # --- Shared step data ---------------------------------------------------

    def paint_data(self, lights: list[str], transition: Any, *, glow: bool = False, fire_and_forget: bool = False) -> dict[str, Any]:
        """Data for a `paint_adaptive_lighting` hand-off at the scene's bounds."""
        data: dict[str, Any] = {
            "area_id": native(self.area),
            "lights": list(lights),
            "transition": transition,
            "bri_min_override": self.bounds["bri_min"],
            "bri_max_override": self.bounds["bri_max"],
            "apply_floor": False if glow else not self.sleeping,
            "k_min_override": self.bounds["k_min"],
            "k_max_override": self.bounds["k_max"],
        }
        if glow:
            data.update(bri_divisor=GLOW_DIVISOR, bri_clamp_min=GLOW_CLAMP_PCT[0], bri_clamp_max=GLOW_CLAMP_PCT[1])
        elif fire_and_forget:
            data.update(bri_divisor=1, bri_clamp_min=0, bri_clamp_max=100)
        return data

    def matter_data(self, exclude: list[str], *, glow: bool = False) -> dict[str, Any]:
        """Variables for the background `paint_area_matter_adaptive` start."""
        data: dict[str, Any] = {
            "area_name": native(self.area),
            "transition": self.transition,
            "exclude_entities": exclude,
            "bri_min_override": self.bounds["bri_min"],
            "bri_max_override": self.bounds["bri_max"],
            "apply_floor": False if glow else not self.sleeping,
            "k_min_override": self.bounds["k_min"],
            "k_max_override": self.bounds["k_max"],
        }
        if glow:
            data.update(bri_divisor=GLOW_DIVISOR, bri_clamp_min=GLOW_CLAMP_PCT[0], bri_clamp_max=GLOW_CLAMP_PCT[1])
        return data

    def scene_body_data(self, is_resume: bool) -> dict[str, Any]:
        p = self.pools
        return {
            "area_name": native(self.area),
            "mood": native(self.mood),
            "preset": native(self.preset),
            "transition": self.transition,
            "is_resume": is_resume,
            "rgb_lights": p.rgb,
            "standalone_lights": p.standalone,
            "brightness_only_lights": p.ct,
            "ct_fixed": p.ct_fixed,
            "wled_segments": p.segments,
            "wled_master_in_area": p.masters,
            "area_has_wled": p.has_wled,
            "tracking_entity": native(self.tracker),
        }

    def effects_data(self, mood: Any) -> dict[str, Any]:
        return {"area_name": native(self.area), "mood": mood, "preset": native(self.preset), "segment_preset": ""}

    def unsuppressed(self, lights: list[str]) -> list[str]:
        return [e for e in lights if e not in self.suppress]

    def not_matter(self, lights: list[str]) -> list[str]:
        return [e for e in lights if e not in self.pools.matter]

    def release(self) -> bool:
        p = self.pools
        return wled.release_needed(self.hass, p.select, p.live_at_start, p.stale_fx)

    async def stop_dynamic(self) -> None:
        p = self.pools
        await self.run.call("scene_presets", "stop_dynamic_scenes_for_targets", {"targets": {"entity_id": p.candidates + p.standalone}}, coe=True)

    async def muted_off(self) -> None:
        lit = expanded_ids(self.hass, self.suppress, "on")
        if lit:
            await self.run.call("light", "turn_off", {"transition": self.transition}, entities=lit, coe=True)

    async def solid_release(self) -> bool:
        release = self.release()
        note_read(release=release)
        if release:
            await self.run.call("select", "select_option", {"option": wled.SOLID}, entities=self.pools.select)
        return release

    # --- Run ----------------------------------------------------------------

    async def __call__(self) -> None:
        p = self.pools
        note_read(
            effective_mood=self.mood,
            effective_preset=self.preset,
            is_resume=self.is_resume,
            exclude=self.excluded,
            tracker=self.tracker,
            candidates=p.candidates,
            standalone=p.standalone,
            rgb=p.rgb,
            ct=p.ct,
            masters=p.masters,
            segments=p.segments,
            has_wled=p.has_wled,
            masters_dark=p.dark,
            stale_fx=p.stale_fx,
            pre_pinned=p.pre_pinned,
            bounds=self.bounds,
            muted_suppress=self.suppress,
            sleep_entry=self.sleep_entry,
        )
        exact = self.lit_only([e for e in label_entities(self.hass, WLED_EXACT_PRESET) if e in p.area_lights])
        if self.target_state != "off" and self.adaptive and exact:
            note_branch("exact release")
            await self.run.step("wled_exact_preset_release", {"lights": exact}, coe=True)

        if self.target_state == "off":
            note_branch("A off")
            await self.case_off()
        elif self.target_state == "on" and self.adaptive and self.sleeping and self.area not in self.run.areas.sleep_scene_areas:
            note_branch("E sleep")
            await self.case_sleep()
        elif self.target_state == "on" and self.is_resume:
            note_branch("B resume")
            await self.case_resume()
        elif self.target_state == "on":
            note_branch("C transition")
            await self.case_transition()
        elif self.target_state == "glow":
            note_branch("D glow")
            await self.case_glow()
        else:
            note_branch("no case")

    async def case_off(self) -> None:
        p, hass = self.pools, self.hass
        await self.stop_dynamic()
        pool = [e for e in p.candidates + p.standalone + p.masters if e not in self.excluded and e not in p.segments]
        matter_off = [e for e in pool if e in p.matter]
        rest_off = [e for e in pool if e not in p.matter]
        sleep_label = label_entities(hass, LIGHT_SLEEP)
        keep_all = [
            e
            for e in area_entities(hass, self.area)
            if e.startswith("light.") and e in sleep_label and state_attr(hass, e, "entity_id") is None
        ]
        predim_sync: list[str] = []
        predim_async: list[str] = []
        if self.sleeping:

            # A light going dark needs no Sleep level while a bare turn-on brings it up in the scene.

            adopted = self.run.catalogue.defaults.state_or_default.adopt_bare_turn_on
            going_dark = [] if adopted else [x for x in rest_off if x not in p.masters]
            staying = [x for x in keep_all if x not in p.matter and not (adopted and x in rest_off)]
            candidates: list[str] = []
            for e in going_dark + staying:
                if e not in candidates:
                    candidates.append(e)
            predim_sync = expanded_ids(hass, candidates, "on")
            predim_async = expanded_ids(hass, [x for x in keep_all if x in p.matter and not (adopted and x in matter_off)], "on")
        note_read(off=rest_off, matter_off=matter_off, predim=predim_sync, predim_matter=predim_async)
        if predim_sync:
            await self.run.step("paint_adaptive_lighting", self.paint_data(predim_sync, 0), coe=True)
        if predim_async:
            await self.run.step_async("paint_adaptive_lighting", self.paint_data(predim_async, 0, fire_and_forget=True))
        if rest_off:
            await self.run.call("light", "turn_off", {"transition": self.transition}, entities=rest_off, coe=True)
        if matter_off:
            await self.run.call("light", "turn_off", {"transition": 0}, entities=matter_off)

    async def case_sleep(self) -> None:
        p = self.pools
        await self.stop_dynamic()
        pool = [e for e in p.candidates + p.standalone if e not in p.sleep_set]
        off_rest = [e for e in pool if e not in p.matter]
        off_matter = [e for e in pool if e in p.matter]
        if off_rest:
            await self.run.call("light", "turn_off", {"transition": self.transition}, entities=off_rest, coe=True)
        if off_matter:
            await self.run.call("light", "turn_off", {"transition": 0}, entities=off_matter, coe=True)
        if p.masters:
            await self.run.call("light", "turn_off", entities=p.masters, coe=True)
        sleep_set = self.lit_only(p.sleep_set)
        if self.sleep_entry:
            note_read(kept_dark=[e for e in p.sleep_set if e not in sleep_set])
        sleep_rest = self.not_matter(sleep_set)
        if sleep_rest:
            await self.run.step("paint_adaptive_lighting", self.paint_data(sleep_rest, self.transition), coe=True)
        sleep_matter = [e for e in sleep_set if e in p.matter]
        if sleep_matter:
            await self.run.step_async("paint_adaptive_lighting", self.paint_data(sleep_matter, self.transition, fire_and_forget=True))

    async def case_resume(self) -> None:
        p, hass = self.pools, self.hass
        if self.adaptive:
            bulbs = [e for e in p.candidates if e not in p.segments + p.masters + self.suppress]
            await self.muted_off()
            if self.not_matter(bulbs):
                await self.run.step("paint_adaptive_lighting", self.paint_data(self.not_matter(bulbs), self.transition), coe=True)
            if p.masters and p.standalone:
                on_master = device_entities(hass, device_id(hass, p.masters[0]))
                lit = expanded_ids(hass, [e for e in p.standalone if e in on_master], "on")
                if lit:
                    await self.run.call("light", "turn_off", {"transition": self.transition}, entities=lit, coe=True)
            segments = self.unsuppressed(p.paint_segments)
            if p.dark and segments:
                note_branch("pre-paint")
                await self.run.step("paint_adaptive_lighting", self.paint_data(segments, 0), coe=True)
            if p.masters:
                await self.run.call(
                    "light", "turn_on", {"transition": self.transition, "brightness": wled.PIN_BRIGHTNESS}, entities=p.masters, coe=True
                )
            await self.solid_release()
            if p.has_wled:
                await self.run.step("apply_wled_area", self.effects_data(MOOD_ADAPTIVE), coe=True)
            if segments:
                await self.run.step("paint_adaptive_lighting", self.paint_data(segments, self.transition), coe=True)
        else:
            await self.run.step("apply_scene_preset_body", self.scene_body_data(True), coe=True)
        if self.adaptive:
            await self.run.step_async("paint_area_matter_adaptive", self.matter_data(self.excluded + self.suppress))

    async def case_transition(self) -> None:
        p = self.pools

        # A Sleep entry leaves a dark WLED device dark: no release, wake or segment paint.

        wled_dark = self.sleep_entry and p.dark
        if wled_dark:
            note_read(kept_dark_wled=p.masters)
        if self.adaptive:
            release = False if wled_dark else await self.solid_release()
            await self.stop_dynamic()
            if p.standalone:
                await self.run.call("light", "turn_off", {"transition": self.transition}, entities=p.standalone, coe=True)
            await self.muted_off()
            segments = [] if wled_dark else self.lit_only(self.unsuppressed(p.paint_segments))
            lights = self.lit_only(self.unsuppressed(self.not_matter(p.candidates))) + segments
            if lights:
                await self.run.step("paint_adaptive_lighting", self.paint_data(lights, self.transition), coe=True)
            if p.masters and not wled_dark:
                if release and not p.pre_pinned:
                    await self.run.delay(wled.FADE_WAIT)
                await self.run.call(
                    "light", "turn_on", {"brightness": wled.PIN_BRIGHTNESS, "transition": self.transition}, entities=p.masters, coe=True
                )
        else:
            await self.run.step("apply_scene_preset_body", self.scene_body_data(False), coe=True)
        if p.has_wled and self.adaptive and not wled_dark:
            await self.run.step("apply_wled_area", self.effects_data(native(self.mood)), coe=True)
        segments = [] if wled_dark else self.lit_only(self.unsuppressed(p.paint_segments))
        if self.adaptive and segments:
            await self.run.step("paint_adaptive_lighting", self.paint_data(segments, self.transition), coe=True)
        if self.adaptive:
            matter = [e for e in p.area_lights if e in p.matter]
            dark_matter = [e for e in matter if e not in self.lit_only(matter)]
            await self.run.step_async("paint_area_matter_adaptive", self.matter_data(self.excluded + self.suppress + dark_matter))

    async def case_glow(self) -> None:
        p, hass = self.pools, self.hass
        await self.stop_dynamic()
        if self.adaptive:
            release = await self.solid_release()
            if p.standalone:
                await self.run.call("light", "turn_off", {"transition": self.transition}, entities=p.standalone, coe=True)
            lights = self.not_matter(p.candidates) + p.paint_segments
            if lights:
                await self.run.step("paint_adaptive_lighting", self.paint_data(lights, self.transition, glow=True), coe=True)
            if p.has_wled:
                await self.run.step("apply_wled_area", self.effects_data(MOOD_ADAPTIVE), coe=True)
            if p.paint_segments:
                await self.run.step("paint_adaptive_lighting", self.paint_data(p.paint_segments, self.transition, glow=True), coe=True)
            await self.run.step_async("paint_area_matter_adaptive", self.matter_data(self.excluded, glow=True))
            if p.masters:
                if release and not p.has_wled and not p.pre_pinned:
                    await self.run.delay(wled.FADE_WAIT)
                await self.run.call("light", "turn_on", {"brightness": wled.PIN_BRIGHTNESS, "transition": self.transition}, entities=p.masters)
            return

        scene = resolve_scene_preset(self.run.catalogue, native(self.preset))
        functional = label_entities(hass, WLED_FUNCTIONAL)
        sp_target = [e for e in p.rgb if e not in functional] + p.standalone
        low, high = GLOW_SCENE_CLAMP
        glow_bri = max(low, min(ha_round(to_int(scene["preset_bri"]) / GLOW_DIVISOR), high))
        exact_glow = [e for e in wled.exact_active(hass, self.run.helper("exact_preset_active")) if e in sp_target]
        dominant = scene.get("dominant") or []
        dom_label = label_entities(hass, SCENE_DOMINANT_COLOUR_ONLY)
        dom_lights = [e for e in sp_target if e not in exact_glow and e in dom_label] if len(dominant) == 3 else []
        sp_target = [e for e in sp_target if e not in exact_glow and e not in dom_lights]
        note_read(glow_bri=glow_bri, sp_target=sp_target, exact_glow=exact_glow, dominant_lights=dom_lights)
        if exact_glow:
            await self.run.call("light", "turn_on", {"brightness": wled.GLOW_MASTER_BRIGHTNESS}, entities=exact_glow, coe=True)
        if dom_lights:
            await self.run.call("light", "turn_on", {"rgb_color": dominant, "brightness": glow_bri, "transition": 0}, entities=dom_lights, coe=True)
        if p.masters:
            await self.run.call("light", "turn_on", {"brightness": wled.GLOW_MASTER_BRIGHTNESS}, entities=p.masters, coe=True)
        if sp_target:
            await self.run.call(
                "scene_presets",
                "apply_preset",
                {
                    "preset_id": native(scene["preset_id"]),
                    "shuffle": True,
                    "smart_shuffle": True,
                    "targets": {"entity_id": sp_target},
                    "brightness": glow_bri,
                    "transition": 0,
                },
            )
        clamp_low, clamp_high = GLOW_CLAMP_PCT
        for light in p.ct:
            warm = native(scene["warm"]) if light in p.ct_fixed else 0
            if to_int(warm) > 0:
                pct = max(clamp_low, min(ha_round(to_int(warm) / GLOW_DIVISOR), clamp_high))
                await self.run.call("light", "turn_on", {"brightness_pct": pct, "transition": self.transition}, entities=light, coe=True)
            elif not is_state(hass, light, "off"):
                await self.run.call("light", "turn_off", {"transition": self.transition}, entities=light, coe=True)


async def apply_area_lighting(run: Run, data: Mapping[str, Any]) -> None:
    """Run AMAL for one area."""
    await AreaPaint(run, data)()


__all__ = ["AreaPaint", "apply_area_lighting", "bound_overrides", "expand", "read_pools", "tracker_for"]
