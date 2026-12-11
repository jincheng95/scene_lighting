"""Sidebar panel: the static frontend files and the admin-only panel entry.

The files are served under a path that carries the integration version, so
a new version loads fresh modules, relative imports included. Within one
version the browser revalidates instead of caching for long.
"""

from __future__ import annotations

from pathlib import Path

from homeassistant.components import frontend, panel_custom
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration

from .const import DOMAIN, TITLE

PANEL_PATH = "scene-lighting"
WEBCOMPONENT = "scene-lighting-panel"
SIDEBAR_ICON = "mdi:lightbulb-group"
STATIC_ROOT = f"/{DOMAIN}_panel"
FRONTEND_DIR = Path(__file__).parent / "frontend"
DATA_STATIC = f"{DOMAIN}_static_paths"


async def async_register_panel(hass: HomeAssistant) -> str:
    """Serve the frontend once per run and add the panel. Returns the module URL."""
    version = str((await async_get_integration(hass, DOMAIN)).version)
    base = f"{STATIC_ROOT}/{version}"
    served: set[str] = hass.data.setdefault(DATA_STATIC, set())
    if base not in served:
        await hass.http.async_register_static_paths([StaticPathConfig(base, str(FRONTEND_DIR), cache_headers=False)])
        served.add(base)
    module_url = f"{base}/panel.js"
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_PATH,
        webcomponent_name=WEBCOMPONENT,
        sidebar_title=TITLE,
        sidebar_icon=SIDEBAR_ICON,
        module_url=module_url,
        require_admin=True,
        config={"version": version},
    )
    return module_url


def async_unregister_panel(hass: HomeAssistant) -> None:
    """Take the panel out of the sidebar. The static path stays until restart."""
    frontend.async_remove_panel(hass, PANEL_PATH, warn_if_unknown=False)
