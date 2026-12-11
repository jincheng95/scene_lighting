"""Background tasks the integration starts, tracked so an unload can cancel them.

Every task the integration starts for itself is a background task. That
covers a sub-step or route the painters start without waiting, and each
Sleep baseline re-issue. Painter service runs are tracked too, so a reload
can wait for them.

An unload cancels the background tasks. A reload the catalogue asked for
first waits up to `RELOAD_GRACE` seconds for paints and background tasks
to finish.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine, Iterator
from contextlib import contextmanager
from typing import Any

from homeassistant.core import HomeAssistant

from .const import DOMAIN

DATA_TASKS = f"{DOMAIN}_tasks"
DATA_RUNS = f"{DOMAIN}_runs"
DATA_RELOADING = f"{DOMAIN}_reloading"
RELOAD_GRACE = 30


def _tasks(hass: HomeAssistant) -> set[asyncio.Task[Any]]:
    return hass.data.setdefault(DATA_TASKS, set())


def spawn(hass: HomeAssistant, coro: Coroutine[Any, Any, Any], name: str) -> asyncio.Task[Any]:
    """Start a tracked background task."""
    tasks = _tasks(hass)
    task = hass.async_create_background_task(coro, f"{DOMAIN} {name}")
    tasks.add(task)
    task.add_done_callback(tasks.discard)
    return task


@contextmanager
def tracked_run(hass: HomeAssistant) -> Iterator[None]:
    """Count the current task as a running paint while the block runs."""
    task = asyncio.current_task()
    runs: set[asyncio.Task[Any]] = hass.data.setdefault(DATA_RUNS, set())
    if task is not None:
        runs.add(task)
    try:
        yield
    finally:
        runs.discard(task)  # type: ignore[arg-type]


async def async_drain(hass: HomeAssistant, timeout: float = RELOAD_GRACE) -> None:
    """Wait up to `timeout` seconds for running paints and background tasks. The caller's own task is left out."""
    me = asyncio.current_task()
    pending = {t for t in (*hass.data.get(DATA_RUNS, ()), *_tasks(hass)) if t is not me and not t.done()}
    if pending:
        await asyncio.wait(pending, timeout=timeout)


async def async_cancel_all(hass: HomeAssistant) -> None:
    """Cancel every tracked task and wait for them to end."""
    tasks = list(_tasks(hass))
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
