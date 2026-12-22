"""Mood and scene selects per lighting area.

The scene list follows the mood. Picking a scene is a user pick: it runs
`set_area_mood_scene`, which clears keep_off, and keep_on for Sleep. Picking
a mood alone keeps the held scene until a scene is picked or the scene pick
timeout takes the mood's first scene.

The scene select always shows the held scene. While it sits outside the
mood's list, the options carry it too, so the select never reads `unknown`
between a mood and a scene write.
"""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import calls
from .const import BACKEND_ENTITIES, DOMAIN
from .entity import AreaEntity, setup_platform
from .state import Slot
from .state.layer import MISSING
from .state.slots import MOOD, SCENE, SEASON

UNSET = (*MISSING, "")


class MoodSelect(AreaEntity, SelectEntity):
    """An area's mood. Seasonal moods are listed inside their season, and the held mood always."""

    @property
    def options(self) -> list[str]:
        listed = self.layer.mood_options()
        held = self.slot_value
        return listed if held in listed or held in UNSET else [*listed, held]

    @property
    def current_option(self) -> str | None:
        return self.slot_value

    async def async_select_option(self, option: str) -> None:
        if self.layer.backend == BACKEND_ENTITIES:
            self.layer.set(self.slot, option, source="select")
            return
        await self.layer.write_slot(self.run(), self.slot, option, source="select")


class SceneSelect(AreaEntity, SelectEntity):
    """An area's scene, from the mood's scene list."""

    @property
    def options(self) -> list[str]:
        listed = self.layer.scene_options(self.slot.area)
        held = self.slot_value
        return listed if held in listed or held in UNSET else [*listed, held]

    @property
    def current_option(self) -> str | None:
        return self.slot_value

    async def async_select_option(self, option: str) -> None:
        area = self.layer.catalogue.areas[self.slot.area]
        data = {"area_name": area.ha_areas[0], "mood": self.layer.get(Slot(MOOD, self.slot.area)), "scene": option}
        await calls.async_call(self.hass, DOMAIN, "set_area_mood_scene", data, parent=self._context)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddConfigEntryEntitiesCallback) -> None:
    def build(layer, key, area):  # noqa: ANN001, ANN202
        seasons = [Slot(SEASON, name=m).key for m, record in layer.catalogue.moods.items() if record.seasonal]
        return [
            MoodSelect(hass, entry, layer, Slot(MOOD, key), "lighting_mood", seasons),
            SceneSelect(hass, entry, layer, Slot(SCENE, key), "lighting_scene", [Slot(MOOD, key).key]),
        ]

    add(setup_platform(hass, entry, build))
