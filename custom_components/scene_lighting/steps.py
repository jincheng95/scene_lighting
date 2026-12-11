"""One painter run: how it calls services, hands off sub-steps and waits.

A `Run` carries what every step needs: the caller's context, the catalogue
and the house records. Its methods restate the script actions the painters
were written in.

- `call` is a service action. Targets become an entity id list, as a script
  target does. `coe` is `continue_on_error`, with the script engine's rule:
  configuration errors still stop the run, anything else is logged.
- `step` hands a pipeline step to its route and waits, as a
  `script.<name>` action does. `step_async` starts it without waiting, as
  `script.turn_on` does.
- `delay` is a script delay on the event loop clock.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
import logging
from typing import Any

import probatio

from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.script import CONFIGURATION_ERRORS

from . import calls
from .catalogue.schema import AreaSettings, Catalogue, PipelineSettings
from .const import DOMAIN
from .tasks import spawn

_LOGGER = logging.getLogger(__package__)


class Run:
    """Context and settings for one painter service call."""

    def __init__(self, hass: HomeAssistant, parent: Context | None, catalogue: Catalogue) -> None:
        self.hass = hass
        self.parent = parent
        self.catalogue = catalogue

    @property
    def areas(self) -> AreaSettings:
        return required(self.catalogue.defaults.areas, "areas")

    @property
    def pipeline(self) -> PipelineSettings:
        return required(self.catalogue.defaults.pipeline, "pipeline")

    def helper(self, name: str) -> str:
        return self.pipeline.helpers[name]

    def target(self, entities: Any) -> dict[str, Any]:
        """A script target: an entity id list, lowercased and checked."""
        try:
            ids = cv.comp_entity_ids_or_uuids(entities)
        except probatio.Invalid as err:
            raise HomeAssistantError(f"Invalid entity IDs: {entities}") from err
        if isinstance(ids, list):
            ids = er.async_validate_entity_ids(er.async_get(self.hass), ids)
        return {"entity_id": ids}

    async def call(self, domain: str, service: str, data: dict[str, Any] | None = None, *, entities: Any = None, coe: bool = False) -> None:
        """A service action, blocking."""

        async def action() -> None:
            target = None if entities is None else self.target(entities)
            await calls.async_call(self.hass, domain, service, data, parent=self.parent, target=target)

        await guard(action(), coe)

    async def step(self, name: str, data: dict[str, Any], *, coe: bool = False) -> None:
        """Hand a pipeline step to its route and wait for it."""
        domain, service = self.pipeline.scripts[name].split(".", 1)
        await self.call(domain, service, data, coe=coe)

    async def step_async(self, name: str, variables: dict[str, Any]) -> None:
        """Start a pipeline step without waiting for it."""
        route = self.pipeline.scripts[name]
        domain, service = route.split(".", 1)
        if domain == "script":
            await self.call("script", "turn_on", {"variables": variables}, entities=route)
            return
        spawn(self.hass, calls.async_call(self.hass, domain, service, variables, parent=self.parent), route)

    async def delay(self, seconds: float) -> None:
        await asyncio.sleep(seconds)


async def guard(action: Awaitable[Any], coe: bool) -> None:
    """Await a step with the script engine's `continue_on_error` rule."""
    try:
        await action
    except Exception as err:
        if not coe or isinstance(err, CONFIGURATION_ERRORS):
            raise
        _LOGGER.warning("Continuing after a failed step: %s", err)


def required(record: Any, name: str) -> Any:
    if record is None:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_configured", translation_placeholders={"record": name})
    return record
