"""Background tasks the integration starts, tracked so an unload can cancel them.

Every task the integration starts for itself is a background task. That
covers a sub-step or route the painters start without waiting, and each
Sleep baseline re-issue.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any

from homeassistant.core import HomeAssistant

from .const import DOMAIN

DATA_TASKS = f"{DOMAIN}_tasks"


def _tasks(hass: HomeAssistant) -> set[asyncio.Task[Any]]:
    return hass.data.setdefault(DATA_TASKS, set())


def spawn(hass: HomeAssistant, coro: Coroutine[Any, Any, Any], name: str) -> asyncio.Task[Any]:
    """Start a tracked background task."""
    tasks = _tasks(hass)
    task = hass.async_create_background_task(coro, f"{DOMAIN} {name}")
    tasks.add(task)
    task.add_done_callback(tasks.discard)
    return task


async def async_cancel_all(hass: HomeAssistant) -> None:
    """Cancel every tracked task and wait for them to end."""
    tasks = list(_tasks(hass))
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
