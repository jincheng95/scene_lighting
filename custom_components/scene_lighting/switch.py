"""Keep-on and keep-off overrides per zone, and a season switch per seasonal mood.

Turning one override on turns the other off, as the override toggle does.
Under the `entities` backend the integration ends an override after its
expiry and after the zone stays vacant.

A season switch says whether its mood is offered. Under `entities` the
mood's window sets it; a flip by hand holds until the window next turns.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .entity import AreaEntity, HouseEntity, setup_platform
from .state import Slot, layer_of
from .state.jobs import in_window
from .state.layer import OFF, ON
from .state.slots import KEEP_OFF, KEEP_ON, SEASON


class KeepSwitch(AreaEntity, SwitchEntity):
    """keep_on or keep_off for one zone."""

    @property
    def is_on(self) -> bool:
        return self.slot_value == ON

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        meta = self.layer.meta.get(self.slot.key, {})
        since = dt_util.parse_datetime(meta["changed"]) if meta.get("changed") else None
        expires = since + timedelta(minutes=self.layer.settings.keep_expiry_minutes) if since and self.is_on else None
        return {"expires_at": expires.isoformat() if expires else None, "source": meta.get("source") or None}

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.layer.write_keep(self.run(), self.slot, True, source="switch")

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.layer.write_keep(self.run(), self.slot, False, source="switch")


class SeasonSwitch(HouseEntity, SwitchEntity):
    """Whether a seasonal mood is offered."""

    _attr_translation_key = "season"

    def __init__(self, entry: ConfigEntry, layer: Any, mood: str) -> None:
        super().__init__(entry, layer, Slot(SEASON, name=mood))
        self._attr_translation_placeholders = {"mood": mood}

    @property
    def is_on(self) -> bool | None:
        return self.slot_on

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        record = self.layer.catalogue.moods.get(self.slot.name)
        window = record.window if record is not None else None
        return {
            "window_start": window["start"] if window else None,
            "window_end": window["end"] if window else None,
            "in_window": in_window(window, dt_util.now().date()),
            "source": self.layer.meta.get(self.slot.key, {}).get("source") or None,
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.layer.write_slot(self.run(), self.slot, ON, source="switch")

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.layer.write_slot(self.run(), self.slot, OFF, source="switch")


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddConfigEntryEntitiesCallback) -> None:
    layer = layer_of(hass)
    add(SeasonSwitch(entry, layer, mood) for mood, record in layer.catalogue.moods.items() if record.seasonal)
    add(
        setup_platform(
            hass,
            entry,
            lambda layer, key, area: [
                KeepSwitch(hass, entry, layer, Slot(kind, key, zone), f"light_{kind}") for zone in area.ha_areas for kind in (KEEP_ON, KEEP_OFF)
            ],
        )
    )
