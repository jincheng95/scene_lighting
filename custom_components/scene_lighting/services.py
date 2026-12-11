"""Resolver services. Each returns the same response as the script it replaces."""

from __future__ import annotations

from typing import Any

import probatio

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse, callback
from homeassistant.exceptions import ServiceValidationError

from .catalogue import CatalogueStore
from .const import DOMAIN, SERVICE_RESOLVE_SCENE_PRESET, SERVICE_RESOLVE_WLED_PRESET, SERVICE_RESOLVE_WLED_SCENE_EFFECT
from .resolvers import resolve_scene_preset, resolve_wled_preset, resolve_wled_scene_effect

# Fields take any scalar and are not coerced, because the scripts look values up as given.
# An omitted field resolves the way the script's undefined variable does.

_SCALAR = probatio.Any(None, str, int, float, bool)

SCENE_PRESET_SCHEMA = probatio.Schema({probatio.Optional("preset_name", default=None): _SCALAR})
WLED_SCENE_EFFECT_SCHEMA = probatio.Schema(
    {probatio.Optional("mood", default=""): _SCALAR, probatio.Optional("scene", default=""): _SCALAR}
)
WLED_PRESET_SCHEMA = probatio.Schema(
    {
        probatio.Optional("area_name", default=""): _SCALAR,
        probatio.Optional("mood", default=""): _SCALAR,
        probatio.Optional("preset", default=""): _SCALAR,
    }
)


def loaded_store(hass: HomeAssistant) -> CatalogueStore:
    """The catalogue of the loaded config entry, or a validation error."""
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_loaded")
    return entries[0].runtime_data


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the resolver services."""

    async def scene_preset(call: ServiceCall) -> ServiceResponse:
        return resolve_scene_preset(loaded_store(hass).catalogue, call.data["preset_name"])

    async def wled_scene_effect(call: ServiceCall) -> ServiceResponse:
        return resolve_wled_scene_effect(loaded_store(hass).catalogue, call.data["mood"], call.data["scene"])

    async def wled_preset(call: ServiceCall) -> ServiceResponse:
        loaded_store(hass)
        data: dict[str, Any] = call.data
        return resolve_wled_preset(hass, data["area_name"], data["mood"], data["preset"])

    for name, handler, schema in (
        (SERVICE_RESOLVE_SCENE_PRESET, scene_preset, SCENE_PRESET_SCHEMA),
        (SERVICE_RESOLVE_WLED_SCENE_EFFECT, wled_scene_effect, WLED_SCENE_EFFECT_SCHEMA),
        (SERVICE_RESOLVE_WLED_PRESET, wled_preset, WLED_PRESET_SCHEMA),
    ):
        hass.services.async_register(DOMAIN, name, handler, schema=schema, supports_response=SupportsResponse.ONLY)
