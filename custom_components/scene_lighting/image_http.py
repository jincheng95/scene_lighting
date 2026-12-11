"""HTTP views for scene images: the public image URL and the admin upload.

`GET /api/scene_lighting/image/{size}/{scene}` needs no token, because a
dashboard `<img>` cannot send one. It serves decorative pictures only, the
same exposure as `/local/`. The scene name is a catalogue key; it never
reaches the file system.
"""

from __future__ import annotations

from http import HTTPStatus
from pathlib import Path

from aiohttp import BodyPartReader, web

from homeassistant.components.http import KEY_HASS, HomeAssistantView, require_admin
from homeassistant.core import HomeAssistant, callback

from .catalogue import CatalogueStore
from .const import DOMAIN
from .images import MAX_UPLOAD_BYTES, SIZE_NAMES, ImageRejected, load_image, plan_for, save_photo

IMAGE_URL = f"/api/{DOMAIN}/image"
CHUNK = 64 * 1024
MAX_NAME = 512

# A request with `?v=` names one revision, so the browser may keep it.

CACHE_VERSIONED = "public, max-age=31536000, immutable"
CACHE_PLAIN = "public, max-age=300"


def image_root(hass: HomeAssistant) -> Path:
    return Path(hass.config.path(DOMAIN, "images"))


def loaded_store(hass: HomeAssistant) -> CatalogueStore | None:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    return entries[0].runtime_data if entries else None


@callback
def async_setup_image_views(hass: HomeAssistant) -> None:
    hass.http.register_view(SceneImageView())
    hass.http.register_view(SceneImageUploadView())


class SceneImageView(HomeAssistantView):
    """A scene's photo as WebP, or its wave art as SVG."""

    url = IMAGE_URL + "/{size}/{scene:.+}"
    name = f"api:{DOMAIN}:image"
    requires_auth = False

    async def get(self, request: web.Request, size: str, scene: str) -> web.StreamResponse:
        hass = request.app[KEY_HASS]
        store = loaded_store(hass)
        plan = plan_for(store.catalogue, scene) if store is not None and size in SIZE_NAMES else None
        if plan is None:
            return web.Response(status=HTTPStatus.NOT_FOUND)
        body, content_type, rev = await hass.async_add_executor_job(load_image, image_root(hass), plan, size)
        etag = f'"{rev}-{size}"'
        headers = {"ETag": etag, "Cache-Control": CACHE_VERSIONED if "v" in request.query else CACHE_PLAIN, "X-Content-Type-Options": "nosniff"}
        if etag in request.headers.get("If-None-Match", ""):
            return web.Response(status=HTTPStatus.NOT_MODIFIED, headers=headers)
        return web.Response(body=body, content_type=content_type, headers=headers)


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
        return self.json({"scene": scene, "photo": True, "revision": rev})
