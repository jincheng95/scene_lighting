"""Diagnostics: catalogue size, defaults and the decision log, with user ids redacted."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import SceneLightingConfigEntry
from .const import SECTION_MOODS, SECTION_SCENES, SECTION_WLED_ROLES, STORAGE_VERSION
from .decisions import decision_log

TO_REDACT = {"user_id"}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: SceneLightingConfigEntry) -> dict[str, Any]:
    """Record counts, the defaults section, the store version and recent decisions."""
    catalogue = entry.runtime_data.catalogue
    return {
        "store_version": STORAGE_VERSION,
        "counts": {section: len(getattr(catalogue, section)) for section in (SECTION_MOODS, SECTION_SCENES, SECTION_WLED_ROLES)},
        "defaults": catalogue.defaults.to_dict(),
        "decisions": async_redact_data(decision_log(hass).records(), TO_REDACT),
    }
