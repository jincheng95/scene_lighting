"""Jobs the integration runs under the `entities` backend.

Under `helpers` and `mirror` the house automations still run these jobs, and
the layer mirrors what they write.

- A keep override ends `keep_expiry_minutes` after it was set, and when its
  zone has been vacant for the vacancy minutes. A zone is vacant when every
  presence sensor reads `off`; an unavailable sensor is not vacancy.
- Vacancy counts from the presence sensors' `last_changed`, so a reload or
  restart picks up a vacancy that began before it.
- A mood picked without a scene takes the mood's first scene after
  `scene_pick_timeout` seconds.
- A seasonal mood is offered inside its window. The check runs at start and
  daily at 00:01. A season set by hand holds until its window next turns.
- The last non-Sleep mood and scene of each area is kept as its pre-sleep pick.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.const import STATE_OFF
from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.event import async_track_point_in_utc_time, async_track_state_change_event, async_track_time_change
from homeassistant.util import dt as dt_util

from ..const import SCENE_SLEEP
from .layer import MISSING, OFF, ON, StateLayer
from .slots import KEEP_OFF, KEEP_ON, KEEPS, MOOD, PRE_SLEEP, SCENE, SEASON, Slot

UNSET = (*MISSING, "")


def in_window(window: dict[str, str] | None, today: date) -> bool:
    """A `MM-DD` window holds today, wrapping the year end. No window always holds."""
    if not window:
        return True
    now = today.strftime("%m-%d")
    start, end = window["start"], window["end"]
    return start <= now <= end if start <= end else now >= start or now <= end


class Jobs:
    """Timers and listeners for one layer under the `entities` backend."""

    def __init__(self, hass: HomeAssistant, layer: StateLayer) -> None:
        self.hass = hass
        self.layer = layer
        self._timers: dict[str, CALLBACK_TYPE] = {}
        self._unsubs: list[CALLBACK_TYPE] = []
        self._in_season: dict[str, bool] = {}

    @callback
    def start(self) -> None:
        layer = self.layer
        layer.hooks.append(self._changed)
        self._unsubs.append(lambda: layer.hooks.remove(self._changed))
        self.seasons()
        self._unsubs.append(async_track_time_change(self.hass, callback(lambda _now: self.seasons()), hour=0, minute=1, second=0))
        for slot in layer.refs.slots:
            if slot.kind in KEEPS and layer.get(slot) == ON:
                self._arm_expiry(slot)
            if slot.kind == SCENE and layer.get(slot) not in layer.scene_options(slot.area):
                self._arm_scene_pick(slot.area)
        presence = {e: (key, zone) for key, area in layer.catalogue.areas.items() for zone, ids in area.presence.items() for e in ids}
        if presence:
            self._unsubs.append(async_track_state_change_event(self.hass, list(presence), callback(lambda event: self._presence(presence[event.data["entity_id"]]))))
        for where in dict.fromkeys(presence.values()):
            self._presence(where)

    @callback
    def stop(self) -> None:
        for unsub in [*self._unsubs, *self._timers.values()]:
            unsub()
        self._unsubs.clear()
        self._timers.clear()

    def _later(self, seconds: float, action: Callable[[datetime], None]) -> CALLBACK_TYPE:
        return async_track_point_in_utc_time(self.hass, action, dt_util.utcnow() + timedelta(seconds=seconds))

    def _timer(self, name: str, cancel: CALLBACK_TYPE | None) -> None:
        if (old := self._timers.pop(name, None)) is not None:
            old()
        if cancel is not None:
            self._timers[name] = cancel

    # --- Hooks ---------------------------------------------------------------

    @callback
    def _changed(self, slot: Slot, _old: str, new: str, _source: str) -> None:
        if slot.kind in KEEPS:
            if new == ON:
                self._arm_expiry(slot)
            else:
                self._timer(slot.key, None)
        elif slot.kind == MOOD:
            self._arm_scene_pick(slot.area)
        elif slot.kind == SCENE:
            self._remember(slot.area)
            if new in self.layer.scene_options(slot.area):
                self._timer(f"pick/{slot.area}", None)

    # --- Keep overrides --------------------------------------------------------

    def _arm_expiry(self, slot: Slot) -> None:
        stamp = self.layer.meta.get(slot.key, {}).get("changed")
        since = dt_util.parse_datetime(stamp) if stamp else dt_util.utcnow()
        due = since + timedelta(minutes=self.layer.settings.keep_expiry_minutes)
        self._timer(slot.key, async_track_point_in_utc_time(self.hass, callback(lambda _now: self._end(slot, "expiry")), due))

    @callback
    def _end(self, slot: Slot, source: str) -> None:
        self._timers.pop(slot.key, None)
        self.layer.set(slot, OFF, source=source)

    def _vacant_since(self, key: str, zone: str) -> datetime | None:
        """When the zone became vacant: every sensor `off`, from the latest change. None while anyone is there."""
        states = [self.hass.states.get(e) for e in self.layer.catalogue.areas[key].presence.get(zone, [])]
        if not states or any(s is None or s.state != STATE_OFF for s in states):
            return None
        return max(s.last_changed for s in states)

    @callback
    def _presence(self, where: tuple[str, str]) -> None:
        key, zone = where
        settings = self.layer.settings
        since = self._vacant_since(key, zone)
        for kind, minutes in ((KEEP_OFF, settings.keep_off_vacancy_minutes), (KEEP_ON, settings.keep_on_vacancy_minutes)):
            slot = Slot(kind, key, zone)
            name = f"vacancy/{slot.key}"
            if since is None:
                self._timer(name, None)
            elif name not in self._timers:
                due = since + timedelta(minutes=minutes)
                if due > dt_util.utcnow():
                    self._timer(name, async_track_point_in_utc_time(self.hass, self._vacancy_due(slot, name), due))
                elif self._set_before(slot, due):
                    self._vacancy_due(slot, name)(due)

    def _set_before(self, slot: Slot, due: datetime) -> bool:
        """The override was on when the vacancy timer fell due, so the running timer would have ended it."""
        stamp = self.layer.meta.get(slot.key, {}).get("changed")
        changed = dt_util.parse_datetime(stamp) if stamp else None
        return changed is None or changed <= due

    def _vacancy_due(self, slot: Slot, name: str) -> Callable[[datetime], None]:
        @callback
        def due(_now: datetime) -> None:
            self._timers.pop(name, None)
            if self.layer.get(slot) == ON:
                self.layer.set(slot, OFF, source="vacancy")

        return due

    # --- Scene pick ----------------------------------------------------------------

    def _arm_scene_pick(self, area: str) -> None:
        layer = self.layer
        if layer.get(Slot(SCENE, area)) in layer.scene_options(area):
            self._timer(f"pick/{area}", None)
            return

        @callback
        def due(_now: datetime) -> None:
            self._timers.pop(f"pick/{area}", None)
            listed = layer.scene_options(area)
            if listed and layer.get(Slot(SCENE, area)) not in listed:
                layer.set(Slot(SCENE, area), listed[0], source="scene_pick")

        self._timer(f"pick/{area}", self._later(layer.settings.scene_pick_timeout, due))

    # --- Seasons and pre-sleep memory --------------------------------------------------

    @callback
    def seasons(self, today: date | None = None) -> None:
        today = today or dt_util.now().date()
        for mood, record in self.layer.catalogue.moods.items():
            if not record.seasonal:
                continue
            slot = Slot(SEASON, name=mood)
            inside = in_window(record.window, today)
            by_hand = self.layer.meta.get(slot.key, {}).get("source") not in (None, "season")
            if not (by_hand and self._in_season.get(mood) == inside):
                self.layer.set(slot, ON if inside else OFF, source="season")
            self._in_season[mood] = inside

    def _remember(self, area: str) -> None:
        layer = self.layer
        mood, scene = layer.get(Slot(MOOD, area)), layer.get(Slot(SCENE, area))
        if scene in (*UNSET, SCENE_SLEEP) or mood in UNSET:
            return
        layer.set(Slot(PRE_SLEEP, area), f"{mood}:{scene}", source="scene")


def remembered(value: Any) -> tuple[str, str] | None:
    """(mood, scene) from a `Mood:Scene` memory, or None."""
    if not isinstance(value, str) or ":" not in value:
        return None
    mood, _, scene = value.partition(":")
    return (mood, scene) if mood and scene else None
