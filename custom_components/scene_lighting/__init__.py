"""Scene Lighting: the house lighting pipeline as one integration.

The integration holds the scene catalogue, the resolver services, the colour
and label maths, the painter services that replace the lighting scripts, the
Sleep baseline listener and the per-area lighting state with its entities.
"""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.typing import ConfigType

from .bare_turn_on import async_setup_bare_turn_on
from .catalogue import CatalogueError, CatalogueStore
from .conformity import async_setup_conformity, async_setup_conformity_service
from .const import DOMAIN, PLATFORMS
from .image_http import async_setup_image_views, image_root
from .image_revisions import images_changed
from .painters import async_setup_painters
from .panel import async_register_panel, async_unregister_panel
from .ready_sizes import async_remove_ready_sizes, async_setup_ready_sizes, async_stop_ready_sizes
from .resend import async_setup_resend
from .services import async_setup_services, loaded_store
from .sleep_baseline import async_setup_sleep_baseline
from .state import async_setup_state, layer_of
from .state_services import async_setup_state_services
from .tasks import DATA_RELOADING, async_cancel_all, async_drain
from .websocket import async_setup_websocket

type SceneLightingConfigEntry = ConfigEntry[CatalogueStore]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

ISSUE_CORRUPT = "corrupt_catalogue"


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register services and websocket commands once per Home Assistant run."""
    async_setup_services(hass)
    async_setup_state_services(hass)
    async_setup_painters(hass, loaded_store)
    async_setup_conformity_service(hass)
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
    layer = await async_setup_state(hass, entry, store)
    entry.async_on_unload(async_setup_sleep_baseline(hass, loaded_store))
    entry.async_on_unload(async_setup_bare_turn_on(hass, loaded_store))
    entry.async_on_unload(async_setup_conformity(hass, lambda _: store))
    entry.async_on_unload(async_setup_resend(hass))
    entry.async_on_unload(await async_setup_ready_sizes(hass, store, image_root(hass)))
    entry.async_on_unload(store.async_add_listener(lambda: images_changed(hass)))

    # Revision subscribers read the catalogue once the entry counts as loaded.

    entry.async_on_unload(entry.async_on_state_change(lambda: images_changed(hass)))
    if layer.catalogue.areas:
        layer.forwarded = True
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await async_register_panel(hass)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SceneLightingConfigEntry) -> bool:
    """Unload the entities, remove the panel and cancel background tasks. The catalogue lives in storage.

    A reload the catalogue asked for lets running paints finish first, up to `RELOAD_GRACE` seconds.

    The listener stops through `async_on_unload`. Services and websocket
    commands stay registered and answer `not_loaded` until the next setup.
    """
    if hass.data.pop(DATA_RELOADING, False):
        await async_drain(hass)
    layer = layer_of(hass)
    if layer is not None and layer.forwarded and not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    async_unregister_panel(hass)
    await async_stop_ready_sizes(hass)
    await async_cancel_all(hass)
    return True


async def async_remove_entry(hass: HomeAssistant, entry: SceneLightingConfigEntry) -> None:
    """Delete the stored catalogue and the learned image sizes with the entry."""
    await CatalogueStore(hass).async_remove()
    await async_remove_ready_sizes(hass)
