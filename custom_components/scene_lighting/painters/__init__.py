"""Painter services: each replaces one lighting script and takes the same fields.

Fields pass through as given, like script variables. A field the caller
leaves out stays absent and the painter applies the script's default.
Every run files a decision; a caller that asks for a response gets it back.
"""

from __future__ import annotations

import time

from collections.abc import Awaitable, Callable, Mapping
from typing import Any

import probatio

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse, callback

from ..area_state import AREA_STATE_STEPS
from ..const import DOMAIN, PORTED_SERVICES
from ..decisions import decision_log, in_flight, last_paint, recording
from ..steps import Run
from ..tasks import tracked_run
from .adaptive import paint_adaptive, paint_area_matter_adaptive
from .area import apply_area_lighting
from .pipeline import start_dynamic_scene, verify_area_lights_off
from .scene import apply_scene_preset_body
from .. import wled

type Painter = Callable[[Run, Mapping[str, Any]], Awaitable[None]]

FIELDS_SCHEMA = probatio.Schema({}, extra=probatio.ALLOW_EXTRA)

# Area keys, in the order a painter's fields name the area.

_AREA_FIELDS = ("area_name", "area_id", "area_label")

# Painters that only watch or start a loop. They paint no area themselves,
# so the Sleep baseline does not wait for them.

NOT_IN_FLIGHT = ("verify_area_lights_off", "start_dynamic_scene_async")


async def _apply_wled_area(run: Run, data: Mapping[str, Any]) -> None:
    await wled.apply_wled_area(run, run.catalogue, data.get("area_name"), data.get("mood"), data.get("preset"), data.get("segment_preset", ""))


async def _exact_release(run: Run, data: Mapping[str, Any]) -> None:
    await wled.exact_preset_release(run, list(data.get("lights") or []))


PAINTERS: dict[str, Painter] = {
    "paint_adaptive_lighting": paint_adaptive,
    "paint_area_matter_adaptive": paint_area_matter_adaptive,
    "apply_scene_preset_body": apply_scene_preset_body,
    "apply_magic_area_lighting": apply_area_lighting,
    "apply_wled_area": _apply_wled_area,
    "wled_exact_preset_release": _exact_release,
    "verify_area_lights_off": verify_area_lights_off,
    "start_dynamic_scene_async": start_dynamic_scene,
}


def area_of(data: Mapping[str, Any]) -> Any:
    return next((data[f] for f in _AREA_FIELDS if data.get(f) not in (None, "")), None)


@callback
def async_setup_painters(hass: HomeAssistant, loaded_store: Callable[[HomeAssistant], Any]) -> None:
    """Register one service per painter and per area state step.

    A painter run counts as in flight for its area. An area state step and
    the `NOT_IN_FLIGHT` painters do not, because they paint nothing themselves.
    """

    def make(script: str, painter: Painter, track: bool) -> Callable[[ServiceCall], Awaitable[ServiceResponse]]:
        service = PORTED_SERVICES[script]

        async def handle(call: ServiceCall) -> ServiceResponse:
            catalogue = loaded_store(hass).catalogue
            log = decision_log(hass)
            if catalogue.defaults.pipeline is not None:
                log.resize(catalogue.defaults.pipeline.decision_log_size)
            data = dict(call.data)
            area = str(area_of(data))
            running = in_flight(hass)
            running[area] = running.get(area, 0) + track
            try:
                with tracked_run(hass), recording(log, area_of(data), service, data) as decision:
                    await painter(Run(hass, call.context, catalogue), data)
            finally:
                running[area] -= track
                if track:
                    last_paint(hass)[area] = time.monotonic()
            return decision.to_dict() if call.return_response else None

        return handle

    steps = [(s, p, s not in NOT_IN_FLIGHT) for s, p in PAINTERS.items()] + [(s, p, False) for s, p in AREA_STATE_STEPS.items()]
    for script, painter, track in steps:
        hass.services.async_register(
            DOMAIN, PORTED_SERVICES[script], make(script, painter, track), schema=FIELDS_SCHEMA, supports_response=SupportsResponse.OPTIONAL
        )
