"""A reset button per zone. It is unavailable while every light looks as the last paint left it."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .conformity import SIGNAL_CONFORMITY, conformity_of
from .entity import AreaEntity, setup_platform
from .state import Slot
from .state.slots import TRACKER


class ConformityEntity(AreaEntity):
    """A view of one zone's changed lights. It owns no slot."""

    owns_slot = False

    @property
    def changed_lights(self) -> list[str]:
        tracker = conformity_of(self.hass)
        return tracker.changed(self.slot.zone) if tracker is not None else []

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_CONFORMITY, self._conformity_changed))

    @callback
    def _conformity_changed(self, zone: str) -> None:
        if zone == self.slot.zone:
            self.async_write_ha_state()


class ResetLightingButton(ConformityEntity, ButtonEntity):
    """Send the zone's changed lights back to how the last paint left them."""

    @property
    def available(self) -> bool:
        return bool(self.changed_lights)

    async def async_press(self) -> None:
        tracker = conformity_of(self.hass)
        if tracker is not None:
            await tracker.reset(self.slot.zone, self._context)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddConfigEntryEntitiesCallback) -> None:
    add(
        setup_platform(
            hass,
            entry,
            lambda layer, key, area: [ResetLightingButton(hass, entry, layer, Slot(TRACKER, key, zone), "reset_lighting") for zone in area.ha_areas],
        )
    )
