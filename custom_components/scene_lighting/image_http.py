"""HTTP views for scene images: the public image URL and the admin upload.

`GET /api/scene_lighting/image/{scene}` serves the photo, or abstract art for
a scene without one. The query picks the size and look, as in
`?size=600x400`, `?width=600` or `?variant=abstract&type=wave`. The older
form `/image/{size}/{scene}` names a size in the path and takes the same query.

The view needs no token, because a dashboard `<img>` cannot send one. It serves decorative pictures only, the
same exposure as `/local/`. The scene name is a catalogue key; it never
reaches the file system.

The GET reads files the upload, the folder import, a rename or a crop edit
made already, and those of the sizes `ready_sizes` learned. A derived file that is missing renders once: requests for the
same file share one render, and one render runs at a time. Without Pillow a
photo answers 503; abstract art still serves.
"""

from __future__ import annotations

import asyncio
from http import HTTPStatus
from pathlib import Path

from aiohttp import BodyPartReader, web

from homeassistant.components.http import KEY_HASS, HomeAssistantView, require_admin
from homeassistant.core import HomeAssistant, callback

from .catalogue import CatalogueStore
from .const import DOMAIN
from .image_revisions import images_changed
from .images import DEFAULT_SIZE, MAX_UPLOAD_BYTES, SIZE_NAMES, ImagePlan, ImageRejected, ImageRequest, Served, current_revision, parse_request, plan_for, read_image, render_image, render_sizes, save_photo
from .ready_sizes import ready_sizes
from .tasks import spawn

IMAGE_URL = f"/api/{DOMAIN}/image"
CHUNK = 64 * 1024
PHOTO_TYPE = "image/webp"
MAX_NAME = 512

# A request whose `?v=` is the scene's current revision may stay in the browser.
# Any other `v` gets the plain header, so an outdated URL never pins a picture.

CACHE_VERSIONED = "public, max-age=31536000, immutable"
CACHE_PLAIN = "public, max-age=300"

NO_PILLOW = "Pillow is not installed, so photos cannot be served or stored"
DATA_RENDERS = f"{DOMAIN}_renders"

# Renders that may wait at once, and how many of them in custom sizes. The view
# needs no token, so the queue is bounded.

MAX_WAITING = 256
MAX_WAITING_CUSTOM = 32


def image_root(hass: HomeAssistant) -> Path:
    return Path(hass.config.path(DOMAIN, "images"))


def loaded_store(hass: HomeAssistant) -> CatalogueStore | None:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    return entries[0].runtime_data if entries else None


@callback
def async_setup_image_views(hass: HomeAssistant) -> None:
    hass.http.register_view(SceneImageView())
    hass.http.register_view(SceneImageUploadView())
    hass.http.register_view(ScenePlainImageView())


class TooBusy(Exception):
    """Too many renders wait already."""


class Renders:
    """Single-flight renders for the GET view: one task per file, one render at a time.

    The task outlives a request that goes away, so the requests still waiting get the file.
    """

    def __init__(self) -> None:
        self.flights: dict[tuple[ImagePlan, ImageRequest], asyncio.Task[Served]] = {}
        self.gate = asyncio.Semaphore(1)

    async def get(self, hass: HomeAssistant, root: Path, plan: ImagePlan, want: ImageRequest) -> Served:
        key = (plan, want)
        if (flight := self.flights.get(key)) is None:
            custom = want.size.label not in SIZE_NAMES
            waiting = sum(1 for _, w in self.flights if not custom or w.size.label not in SIZE_NAMES)
            if waiting >= (MAX_WAITING_CUSTOM if custom else MAX_WAITING):
                raise TooBusy
            flight = self.flights[key] = hass.async_create_background_task(self._render(hass, root, plan, want), f"{DOMAIN} image render")
            flight.add_done_callback(lambda _done: self.flights.pop(key, None))
        return await asyncio.shield(flight)

    async def _render(self, hass: HomeAssistant, root: Path, plan: ImagePlan, want: ImageRequest) -> Served:
        async with self.gate:
            ready = ready_sizes(hass)
            return await hass.async_add_executor_job(render_image, root, plan, want, ready.labels if ready else ())


def renders(hass: HomeAssistant) -> Renders:
    if DATA_RENDERS not in hass.data:
        hass.data[DATA_RENDERS] = Renders()
    return hass.data[DATA_RENDERS]


async def async_serve(hass: HomeAssistant, plan: ImagePlan, want: ImageRequest) -> Served:
    """What to serve: a ready file, abstract art, or a single-flight render of a missing file."""
    root = image_root(hass)
    if (ready := await hass.async_add_executor_job(read_image, root, plan, want)) is not None:
        return ready
    return await renders(hass).get(hass, root, plan, want)


@callback
def prerender(hass: HomeAssistant, store: CatalogueStore, name: str) -> None:
    """Make a scene's derived sizes in the background, after its photo, crop or name changed."""
    images_changed(hass)
    plan = plan_for(store.catalogue, name)
    if plan is not None:
        spawn(hass, _prerender(hass, plan), f"prerender {name}")
    if (ready := ready_sizes(hass)) is not None:
        ready.fill()


async def _prerender(hass: HomeAssistant, plan: ImagePlan) -> None:
    try:
        await hass.async_add_executor_job(render_sizes, image_root(hass), plan)
    except ImportError:
        return


async def _respond(request: web.Request, size: str, scene: str) -> web.StreamResponse:
    hass = request.app[KEY_HASS]
    store = loaded_store(hass)
    plan = plan_for(store.catalogue, scene) if store is not None and size in SIZE_NAMES else None
    if plan is None:
        return web.Response(status=HTTPStatus.NOT_FOUND)
    try:
        want = parse_request(size, request.query)
    except ValueError as err:
        return web.Response(status=HTTPStatus.BAD_REQUEST, text=str(err))

    # `v` must be current both before and after the picture is read, so a photo stored in between is never pinned.

    async def is_current() -> bool:
        return "v" in request.query and request.query["v"] == await hass.async_add_executor_job(current_revision, image_root(hass), plan)

    current = await is_current()
    try:
        body, content_type, rev = await async_serve(hass, plan, want)
    except ImportError:
        return web.Response(status=HTTPStatus.SERVICE_UNAVAILABLE, text=NO_PILLOW)
    except TooBusy:
        return web.Response(status=HTTPStatus.SERVICE_UNAVAILABLE, headers={"Retry-After": "5"})
    if content_type == PHOTO_TYPE and (ready := ready_sizes(hass)) is not None:
        ready.note(scene, want)
    current = current and await is_current()
    etag = f'"{rev}-{want.size.label}"'
    headers = {"ETag": etag, "Cache-Control": CACHE_VERSIONED if current else CACHE_PLAIN, "X-Content-Type-Options": "nosniff"}
    if etag in request.headers.get("If-None-Match", ""):
        return web.Response(status=HTTPStatus.NOT_MODIFIED, headers=headers)
    return web.Response(body=body, content_type=content_type, headers=headers)


class SceneImageView(HomeAssistantView):
    """A scene's photo as WebP, or its abstract art as SVG, with the size in the path."""

    url = IMAGE_URL + "/{size}/{scene:.+}"
    name = f"api:{DOMAIN}:image"
    requires_auth = False

    async def get(self, request: web.Request, size: str, scene: str) -> web.StreamResponse:
        return await _respond(request, size, scene)


class ScenePlainImageView(HomeAssistantView):
    """The same image with everything in the query."""

    url = IMAGE_URL + "/{scene}"
    name = f"api:{DOMAIN}:image:plain"
    requires_auth = False

    async def get(self, request: web.Request, scene: str) -> web.StreamResponse:
        return await _respond(request, DEFAULT_SIZE, scene)


REJECT_STATUS = {
    "too_large": HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
    "unsupported": HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
    "invalid": HTTPStatus.BAD_REQUEST,
}


class UploadError(Exception):
    def __init__(self, status: HTTPStatus, message: str) -> None:
        super().__init__(message)
        self.status = status


TOO_LARGE = f"the file is larger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB"


async def _read_capped(part: BodyPartReader, cap: int, message: str) -> bytes:
    buf = bytearray()
    while chunk := await part.read_chunk(CHUNK):
        buf += chunk
        if len(buf) > cap:
            raise UploadError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, message)
    return bytes(buf)


async def read_upload(request: web.Request) -> tuple[str, bytes]:
    """The `scene` and `file` fields of a multipart upload, with the size cap applied while reading."""
    if not request.content_type.startswith("multipart/"):
        raise UploadError(HTTPStatus.BAD_REQUEST, "expected a multipart form")
    if (request.content_length or 0) > MAX_UPLOAD_BYTES + CHUNK:
        raise UploadError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, TOO_LARGE)
    scene, data = None, None
    reader = await request.multipart()
    while (part := await reader.next()) is not None:
        if not isinstance(part, BodyPartReader):
            raise UploadError(HTTPStatus.BAD_REQUEST, "nested multipart is not accepted")
        if part.name == "scene":
            scene = (await _read_capped(part, MAX_NAME, "the scene name is too long")).decode("utf-8", "replace")
        elif part.name == "file":
            data = await _read_capped(part, MAX_UPLOAD_BYTES, TOO_LARGE)
        else:
            await part.release()
    if not scene or data is None:
        raise UploadError(HTTPStatus.BAD_REQUEST, "the form needs a scene and a file")
    return scene, data


class SceneImageUploadView(HomeAssistantView):
    """Store an uploaded photo for one scene. Admin only."""

    url = IMAGE_URL + "/upload"
    name = f"api:{DOMAIN}:image:upload"

    @require_admin
    async def post(self, request: web.Request) -> web.Response:
        hass = request.app[KEY_HASS]
        store = loaded_store(hass)
        if store is None:
            return self.json_message("Scene Lighting is not loaded", HTTPStatus.SERVICE_UNAVAILABLE, "not_loaded")
        try:
            scene, data = await read_upload(request)
        except UploadError as err:
            return self.json_message(str(err), err.status, "invalid_upload")
        plan = plan_for(store.catalogue, scene)
        if plan is None:
            return self.json_message(f"No scene {scene!r}", HTTPStatus.NOT_FOUND, "not_found")
        try:
            rev = await hass.async_add_executor_job(save_photo, image_root(hass), plan, data)
        except ImageRejected as err:
            return self.json_message(str(err), REJECT_STATUS[err.code], err.code)
        except ImportError:
            return self.json_message(NO_PILLOW, HTTPStatus.SERVICE_UNAVAILABLE, "no_pillow")
        finally:
            images_changed(hass)
        prerender(hass, store, scene)
        return self.json({"scene": scene, "photo": True, "revision": rev})
