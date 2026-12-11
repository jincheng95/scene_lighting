"""Config flow: one confirm step, no options yet.

The manifest's `single_config_entry` makes Home Assistant refuse a second
entry before this flow runs.
"""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult

from .const import DOMAIN, TITLE


class SceneLightingConfigFlow(ConfigFlow, domain=DOMAIN):
    """Create the Scene Lighting entry."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Confirm, then create the entry."""
        if user_input is None:
            return self.async_show_form(step_id="user")
        return self.async_create_entry(title=TITLE, data={})
