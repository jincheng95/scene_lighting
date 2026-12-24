"""Image sizes the dashboards keep asking for, rendered for every scene before a request comes.

A custom size joins once `LEARN_SCENES` different scenes were asked for in
it. A background job then renders it for every photo, one at a time, with a
pause after each scene. The same job fills gaps after a start, an upload, an
import, a rename or a crop change.

The image URL needs no token, so anyone who reaches it can name a size. The
sizes together stay inside a pixel budget, which bounds the disk they take
however many shapes a dashboard uses. A full budget only gives up sizes that
nobody asked for lately.

A size that falls out of use is dropped with its files, on a daily check. So
a redesigned dashboard gets its new sizes at once and the old ones clear out.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .catalogue import CatalogueStore
from .const import DOMAIN
from .images import (
    NAMED,
    PHOTO,
    ImagePlan,
    ImageRequest,
    Size,
    known_scenes,
    missing_sizes,
    plan_for,
    purge_custom,
    render_image,
)

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY = f"{DOMAIN}.image_sizes"
STORAGE_VERSION = 1
SAVE_DELAY = 30

LEARN_SCENES = 5

# One size's limit, and the budget of all sizes together, in pixels per scene.
# A WebP takes about 0.1 byte a pixel, so 144 scenes fill the budget at some 230 MB.

MAX_PIXELS = 2_600_000
PIXEL_BUDGET = 16_000_000
MAX_SIZES = 48
MAX_CANDIDATES = 64

# A size nobody asked for in `FORGET_DAYS` is dropped. A full budget gives up
# sizes idle for over `YIELD_DAYS` to a newcomer. Any other custom file goes at that age too.
# Browsers keep versioned pictures for a year, so a size in daily use can go weeks without a request.

FORGET_DAYS = 90
YIELD_DAYS = 30

SCENE_PAUSE = 0.2
TIDY_EVERY = timedelta(days=1)

DATA_READY = f"{DOMAIN}_ready_sizes"


def pixels(size: Size) -> int:
    """The pixels of one file. A `fit` size keeps the photo's shape, so its shorter side bounds it."""
    return min(size.width, size.height) ** 2 if size.fit else size.width * size.height


class ReadySizes:
    """The learned sizes and the background job that renders them."""

    def __init__(self, hass: HomeAssistant, store: CatalogueStore, root: Path) -> None:
        self.hass = hass
        self.root = root
        self._catalogue = store
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._sizes: dict[str, Size] = {}
        self._asked: dict[str, date] = {}
        self._candidates: dict[str, set[str]] = {}
        self._task: asyncio.Task[None] | None = None
        self._again = False
        self._unsaved = False
        self._stopped = False

    async def async_load(self) -> None:
        """Read the learned sizes. A file that cannot be read means they are learned again."""
        try:
            rows = [
                (Size(str(row["label"]), int(row["width"]), int(row["height"]), fit=bool(row["fit"]), close=bool(row["close"])), date.fromisoformat(row["asked"]))
                for row in (await self._store.async_load() or {}).get("sizes", [])
            ]
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("The learned image sizes could not be read and are learned again: %r", err)
            return
        for size, asked in rows:
            if self._fits(size):
                self._sizes[size.label] = size
                self._asked[size.label] = asked

    @property
    def labels(self) -> frozenset[str]:
        return frozenset(self._sizes)

    @property
    def sizes(self) -> tuple[Size, ...]:
        return tuple(self._sizes.values())

    @callback
    def note(self, scene: str, want: ImageRequest) -> None:
        """Count one served photo towards its size."""
        size = want.size
        if want.variant != PHOTO or size.label in NAMED:
            return
        today = dt_util.now().date()
        if size.label in self._sizes:
            if self._asked[size.label] != today:
                self._asked[size.label] = today
                self._save()
            return
        if pixels(size) > MAX_PIXELS:
            return
        scenes = self._candidates.pop(size.label, set())
        scenes.add(scene)
        self._candidates[size.label] = scenes
        if len(self._candidates) > MAX_CANDIDATES:
            del self._candidates[next(iter(self._candidates))]
        if len(scenes) < LEARN_SCENES:
            return
        if not self._make_room(size):
            if len(scenes) == LEARN_SCENES:
                _LOGGER.info("No room to keep image size %s ready", size.label)
            return
        del self._candidates[size.label]
        self._sizes[size.label] = size
        self._asked[size.label] = today
        self._save()
        self.fill()

    def _fits(self, size: Size) -> bool:
        return len(self._sizes) < MAX_SIZES and sum(map(pixels, self._sizes.values())) + pixels(size) <= PIXEL_BUDGET

    def _make_room(self, size: Size) -> bool:
        while not self._fits(size):
            if not self._forget(YIELD_DAYS, 1):
                return False
        return True

    def _forget(self, days: int, most: int = MAX_SIZES) -> bool:
        """Drop up to `most` sizes idle for more than `days`, the idlest first, and delete their files. True when any went."""
        limit = dt_util.now().date() - timedelta(days=days)
        gone = sorted((x for x, asked in self._asked.items() if asked < limit), key=self._asked.__getitem__)[:most]
        for label in gone:
            del self._sizes[label], self._asked[label]
        if gone:
            _LOGGER.info("Image sizes no longer in use: %s", ", ".join(gone))
            self._save()
            self._purge(frozenset(gone))
        return bool(gone)

    def _purge(self, gone: frozenset[str] = frozenset()) -> None:
        self.hass.async_create_background_task(self._run_purge(gone), f"{DOMAIN} image purge")

    async def _run_purge(self, gone: frozenset[str]) -> None:
        oldest = (dt_util.utcnow() - timedelta(days=FORGET_DAYS)).timestamp()
        await self.hass.async_add_executor_job(purge_custom, self.root, self.labels, gone, oldest)

    @callback
    def tidy(self, _now: datetime | None = None) -> None:
        """The daily check: drop idle sizes, delete old custom files and fill gaps."""
        if self._stopped:
            return
        self._forget(FORGET_DAYS)
        self._purge()
        self.fill()

    def _save(self) -> None:
        self._unsaved = True
        self._store.async_delay_save(self._data, SAVE_DELAY)

    def _data(self) -> dict[str, Any]:
        self._unsaved = False
        return {
            "sizes": [
                {"label": s.label, "width": s.width, "height": s.height, "fit": s.fit, "close": s.close, "asked": self._asked[s.label].isoformat()} for s in self._sizes.values()
            ]
        }

    @callback
    def fill(self) -> None:
        """Render what is missing, in the background. A call during a run makes it go round once more."""
        self._again = True
        if self._sizes and not self._stopped and (self._task is None or self._task.done()):
            # A catalogue reload waits for tracked tasks, so this long job stays out of them.

            self._task = self.hass.async_create_background_task(self._fill(), f"{DOMAIN} ready image sizes")

    @callback
    def stop(self) -> None:
        self._stopped = True
        if self._task is not None:
            self._task.cancel()

    async def async_stop(self) -> None:
        """Stop the job and write a save that still waits, so the next setup reads it."""
        self.stop()
        if self._unsaved:
            await self._store.async_save(self._data())

    async def _fill(self) -> None:
        while self._again:
            self._again = False
            catalogue = self._catalogue.catalogue
            plans = [plan for name in known_scenes(catalogue) if (plan := plan_for(catalogue, name)) is not None]
            for name, sizes in await self.hass.async_add_executor_job(self._gaps, plans, (*NAMED.values(), *self.sizes)):
                try:
                    await self._render(name, sizes)
                except ImportError:
                    return
                except Exception as err:  # noqa: BLE001
                    _LOGGER.warning("Could not render the image sizes of %s: %r", name, err)
                await asyncio.sleep(SCENE_PAUSE)

    def _gaps(self, plans: list[ImagePlan], sizes: tuple[Size, ...]) -> list[tuple[str, list[Size]]]:
        """The scenes that miss files, and which. One executor job looks at them all."""
        return [(plan.name, missing) for plan in plans if (missing := missing_sizes(self.root, plan, sizes))]

    async def _render(self, name: str, sizes: list[Size]) -> None:
        """Render one scene's missing sizes. Each render reads the crop anew, because an edit may land in between."""
        for size in sizes:
            if (plan := plan_for(self._catalogue.catalogue, name)) is None:
                return
            if size.label in NAMED or size.label in self._sizes:
                await self.hass.async_add_executor_job(render_image, self.root, plan, ImageRequest(size), self.labels)


def ready_sizes(hass: HomeAssistant) -> ReadySizes | None:
    return hass.data.get(DATA_READY)


async def async_setup_ready_sizes(hass: HomeAssistant, store: CatalogueStore, root: Path) -> Callable[[], None]:
    """Load the learned sizes and fill gaps once Home Assistant has started. Returns the stop of both timers."""
    ready = ReadySizes(hass, store, root)
    await ready.async_load()
    hass.data[DATA_READY] = ready

    @callback
    def started(_hass: HomeAssistant) -> None:
        ready.tidy()

    stop_waiting = async_at_started(hass, started)
    stop_tidying = async_track_time_interval(hass, ready.tidy, TIDY_EVERY, cancel_on_shutdown=True)

    @callback
    def unload() -> None:
        stop_waiting()
        stop_tidying()

        # A setup that failed later never reaches `async_stop_ready_sizes`.

        ready.stop()
        if hass.data.get(DATA_READY) is ready:
            del hass.data[DATA_READY]

    return unload


async def async_stop_ready_sizes(hass: HomeAssistant) -> None:
    if (ready := hass.data.pop(DATA_READY, None)) is not None:
        await ready.async_stop()


async def async_remove_ready_sizes(hass: HomeAssistant) -> None:
    await Store(hass, STORAGE_VERSION, STORAGE_KEY).async_remove()
