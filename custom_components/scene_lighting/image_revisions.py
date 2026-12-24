"""The live list of image revisions, for dashboards that put `?v=` in image URLs.

A subscriber gets every scene's revision at once, then the whole list again
after a change to a photo, a crop, a palette or a scene name. It stays
subscribed through a reload of the integration.
"""

from __future__ import annotations

import asyncio

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send

from .const import DOMAIN
from .images import list_revisions

SIGNAL_IMAGES = f"{DOMAIN}_images_changed"


@callback
def images_changed(hass: HomeAssistant) -> None:
    """Tell every subscriber that some revision may have changed."""
    async_dispatcher_send(hass, SIGNAL_IMAGES)


class RevisionFeed:
    """One subscription. Changes that arrive while a list is being read share the next read."""

    def __init__(self, hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg_id: int) -> None:
        self.hass = hass
        self.connection = connection
        self.msg_id = msg_id
        self.sent: dict[str, str] | None = None
        self.dirty = False
        self.task: asyncio.Task[None] | None = None
        self._unsub = async_dispatcher_connect(hass, SIGNAL_IMAGES, self.changed)

    @callback
    def changed(self) -> None:
        self.dirty = True
        if self.task is None or self.task.done():
            self.task = self.hass.async_create_background_task(self._send(), f"{DOMAIN} image revisions")

    @callback
    def stop(self) -> None:
        self._unsub()
        if self.task is not None:
            self.task.cancel()

    async def _send(self) -> None:
        from .image_http import image_root, loaded_store  # noqa: PLC0415

        while self.dirty:
            self.dirty = False
            if (store := loaded_store(self.hass)) is None:
                return
            revisions = await self.hass.async_add_executor_job(list_revisions, image_root(self.hass), store.catalogue)
            if revisions != self.sent:
                self.sent = revisions
                self.connection.send_message(websocket_api.event_message(self.msg_id, {"revisions": revisions}))
