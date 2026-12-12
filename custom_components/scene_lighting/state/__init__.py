"""Per-area lighting state: the layer, its jobs and its setup.

`layer.read` and `layer.write` are the only way the painters, the area
state services, the Sleep listener and the WLED layer touch area state.
"""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr

from ..catalogue import CatalogueStore
from ..const import BACKEND_ENTITIES, DOMAIN
from ..tasks import DATA_RELOADING
from .jobs import Jobs
from .layer import DATA_LAYER, SIGNAL_SLOT, StateLayer, layer_of
from .slots import Slot


def shape(store: CatalogueStore) -> tuple[Any, ...]:
    """What the published entities depend on: the backend, the area keys with their zones, and the seasonal moods. A change reloads the entry."""
    catalogue = store.catalogue
    backend = catalogue.defaults.state_or_default.backend if catalogue.areas else None
    seasonal = tuple(mood for mood, record in catalogue.moods.items() if record.seasonal)
    return (backend, tuple((key, tuple(area.ha_areas)) for key, area in catalogue.areas.items()), seasonal)


def device_identifier(entry: ConfigEntry, key: str) -> tuple[str, str]:
    return (DOMAIN, f"{entry.entry_id}_{key}")


@callback
def rename_devices(hass: HomeAssistant, entry: ConfigEntry, store: CatalogueStore) -> None:
    """Give each area's device its catalogue name, in place."""
    registry = dr.async_get(hass)
    for key, area in store.catalogue.areas.items():
        device = registry.async_get_device_by_identifier(device_identifier(entry, key), entry.entry_id)
        if device is not None and device.name != area.name:
            registry.async_update_device(device.id, name=area.name)


async def async_setup_state(hass: HomeAssistant, entry: ConfigEntry, store: CatalogueStore) -> StateLayer:
    """Load the layer, start the jobs the backend owns and follow catalogue edits.

    An edit that changes the backend, the area keys, their zones or the seasonal moods reloads
    the entry, so entities appear and disappear without a restart. The reload
    lets running paints finish first. Any other edit, an area's name
    included, rebuilds the layer's refs and renames devices in place.
    """
    layer = StateLayer(hass, lambda: store.catalogue)
    await layer.async_load()
    hass.data[DATA_LAYER] = layer
    jobs = Jobs(hass, layer)
    if layer.backend == BACKEND_ENTITIES:
        jobs.start()
    before = shape(store)

    @callback
    def changed() -> None:
        if shape(store) != before:
            hass.data[DATA_RELOADING] = True
            hass.config_entries.async_schedule_reload(entry.entry_id)
            return
        jobs.stop()
        layer.reconfigure()
        if layer.backend == BACKEND_ENTITIES:
            jobs.start()
        rename_devices(hass, entry, store)

    remove = store.async_add_listener(changed)

    async def unload() -> None:
        remove()
        jobs.stop()
        layer.stop()
        await layer.async_save()
        if hass.data.get(DATA_LAYER) is layer:
            hass.data.pop(DATA_LAYER)

    entry.async_on_unload(unload)
    return layer


__all__ = ["SIGNAL_SLOT", "Slot", "StateLayer", "async_setup_state", "device_identifier", "layer_of"]
