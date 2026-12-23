"""Small pipeline steps: `script.verify_area_lights_off` and `script.start_dynamic_scene_async`."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
import logging
from typing import Any

from homeassistant.core import Event, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.event import async_track_state_change_event

from ..decisions import note_branch, note_read
from ..filters import to_int
from ..hassview import expand, expanded_ids, label_entities, native, state_attr
from ..labels import LIGHT_NO_AUTO, MAGIC_AREA_GROUP
from ..state import layer as area_state
from ..steps import Run

VERIFY_DEFAULT_WAIT = 33


def still_on(run: Run, proxy: Any, exclude: Any) -> list[str]:
    """Proxy members still on, less the unowned and excluded lights."""
    hass = run.hass
    skip = label_entities(hass, LIGHT_NO_AUTO) + label_entities(hass, MAGIC_AREA_GROUP) + list(exclude or [])
    return [e for e in expanded_ids(hass, state_attr(hass, proxy, "entity_id") or [], "on") if e not in skip]


def watched(run: Run, proxy: Any, tracker: Any) -> list[str]:
    """The entities whose changes can settle a verify: the tracker, the proxy and its members, groups expanded."""
    members = list(state_attr(run.hass, proxy, "entity_id") or [])
    ids = [str(e) for e in (tracker, proxy, *members) if e]
    ids += [s.entity_id for s in expand(run.hass, members)]
    return area_state.watch_ids(run.hass, ids)


async def verify_area_lights_off(run: Run, data: Mapping[str, Any]) -> None:
    """Wait for the area to go dark, then log any light the off left on.

    With `background` the call returns at once and the wait goes on by itself.
    """
    hass = run.hass
    if cv.boolean(data.get("background", False)):
        note_branch("background")
        run.step_async("verify_area_lights_off", {k: v for k, v in data.items() if k != "background"})
        return
    proxy, tracker, exclude = data.get("proxy"), data.get("tracker"), data.get("exclude", [])
    wait = to_int(data.get("wait_seconds"), VERIFY_DEFAULT_WAIT)

    def settled() -> bool:
        return not still_on(run, proxy, exclude) or not area_state.read(hass, tracker).startswith("off/")

    if not settled():
        done = asyncio.Event()

        @callback
        def changed(_: Event) -> None:
            if settled():
                done.set()

        unsub = async_track_state_change_event(hass, watched(run, proxy, tracker), changed)
        try:
            async with asyncio.timeout(wait):
                await done.wait()
        except TimeoutError:
            note_branch("timeout")
        finally:
            unsub()

    lit = still_on(run, proxy, exclude)
    shown = area_state.read(hass, tracker)
    note_read(still_on=lit, tracker=shown)
    if lit and shown.startswith("off/"):
        note_branch("log")
        await run.call(
            "system_log",
            "write",
            {
                "level": "warning",
                "logger": run.pipeline.verify_logger,
                "message": f"Off for {data.get('area_label')} left {', '.join(lit)} on after {wait} s; tracker stays off/.",
            },
            coe=True,
        )


async def start_dynamic_scene(run: Run, data: Mapping[str, Any]) -> None:
    """Start the scene preset loop unless the area moved on since dispatch."""
    tracking = data.get("tracking_entity", "")
    if not (tracking == "" or area_state.read(run.hass, tracking) == data.get("expected_tracking", "")):
        note_branch("zombie guard")
        logging.getLogger(__package__).debug("Dynamic scene for %s dropped; the tracker moved on", tracking)
        return
    await run.call(
        "scene_presets",
        "start_dynamic_scene",
        {
            "preset_id": native(data.get("preset_id")),
            "targets": {"entity_id": native(data.get("target_entities"))},
            "brightness": to_int(data.get("brightness", 255)),
            "interval": to_int(data.get("interval", 60)),
            "transition": to_int(data.get("transition", 1)),
        },
    )
