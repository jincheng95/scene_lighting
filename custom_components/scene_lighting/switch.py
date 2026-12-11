"""Keep-on and keep-off overrides per zone.

Turning one on turns the other off, as the override toggle does. Under the
`entities` backend the integration ends an override after its expiry and
after the zone stays vacant.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .entity import AreaEntity, setup_platform
from .state import Slot
from .state.layer import ON
from .state.slots import KEEP_OFF, KEEP_ON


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


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddConfigEntryEntitiesCallback) -> None:
    add(
        setup_platform(
            hass,
            entry,
            lambda layer, key, area: [
                KeepSwitch(hass, entry, layer, Slot(kind, key, zone), f"light_{kind}") for zone in area.ha_areas for kind in (KEEP_ON, KEEP_OFF)
            ],
        )
    )
