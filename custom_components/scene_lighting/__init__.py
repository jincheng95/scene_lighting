"""Scene Lighting: the house lighting pipeline as one integration.

The integration holds the scene catalogue, the resolver services, the colour
and label maths, the painter services that replace the lighting scripts and
the Sleep baseline listener.
"""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.typing import ConfigType

from .catalogue import CatalogueError, CatalogueStore
from .const import DOMAIN
from .image_http import async_setup_image_views
from .painters import async_setup_painters
from .panel import async_register_panel, async_unregister_panel
from .services import async_setup_services, loaded_store
from .sleep_baseline import async_setup_sleep_baseline
from .tasks import async_cancel_all
from .websocket import async_setup_websocket

type SceneLightingConfigEntry = ConfigEntry[CatalogueStore]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

ISSUE_CORRUPT = "corrupt_catalogue"


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register services and websocket commands once per Home Assistant run."""
    async_setup_services(hass)
    async_setup_painters(hass, loaded_store)
    async_setup_websocket(hass)
    async_setup_image_views(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: SceneLightingConfigEntry) -> bool:
    """Load the catalogue, start the Sleep baseline listener and add the sidebar panel.

    A stored catalogue that fails validation stops the setup and raises a
    repair issue that names the failing record.
    """
    store = CatalogueStore(hass)
    try:
        await store.async_load()
    except CatalogueError as err:
        ir.async_create_issue(
            hass,
            DOMAIN,
            ISSUE_CORRUPT,
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key=ISSUE_CORRUPT,
            translation_placeholders={"error": str(err)},
        )
        raise ConfigEntryError(translation_domain=DOMAIN, translation_key=ISSUE_CORRUPT, translation_placeholders={"error": str(err)}) from err
    ir.async_delete_issue(hass, DOMAIN, ISSUE_CORRUPT)
    entry.runtime_data = store
    entry.async_on_unload(async_setup_sleep_baseline(hass, loaded_store))
    await async_register_panel(hass)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SceneLightingConfigEntry) -> bool:
    """Remove the panel and cancel the integration's background tasks. The catalogue lives in storage.

    The listener stops through `async_on_unload`. Services and websocket
    commands stay registered and answer `not_loaded` until the next setup.
    """
    async_unregister_panel(hass)
    await async_cancel_all(hass)
    return True


async def async_remove_entry(hass: HomeAssistant, entry: SceneLightingConfigEntry) -> None:
    """Delete the stored catalogue with the entry."""
    await CatalogueStore(hass).async_remove()
