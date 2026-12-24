"""Scene images: what to serve for a scene, stored photos and their derived sizes.

Photos live in `<config>/scene_lighting/images/originals/`, derived WebP files
in `.../cache/`. The first photo a scene had moves to `.../presets/` when
another replaces it, and stays on offer as the `preset` variant. A file name is a slug of the scene name plus a short
hash of the exact name, so no caller string ever becomes a path.

Everything here that touches the disk or Pillow blocks, so callers run it in
the executor. The plan and match functions are pure. Pillow loads only
inside the functions that use it; without it they raise `ImportError` and
abstract art still serves.

Derived files are made when a photo arrives or its crop changes, one render
at a time behind `RENDER_LOCK`. Writes go through a unique temporary file,
so two writers never share one.
"""

from __future__ import annotations

from collections.abc import Container, Iterable, Mapping
import contextlib
from dataclasses import dataclass, replace
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import unicodedata

from .art import ART_VERSION, DEFAULT_KELVIN, DEFAULT_TYPE, MOOD_TYPES, RETIRED_TYPES, TYPES, kelvin_palette, render
from .catalogue.schema import Catalogue, ImageSetting, computed_scenes
from .const import MOOD_ADAPTIVE

# Served sizes. `thumb` is the panel's 262 x 174 tile at 2x; `hero` is a 16:9
# banner; `full` is the whole photo scaled to fit FULL_EDGE, for the focal picker.

SIZES: dict[str, tuple[int, int]] = {"thumb": (524, 348), "hero": (1600, 900)}
THUMB = "thumb"
FULL = "full"
FULL_EDGE = 1600

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_PIXELS = 50_000_000
UPLOAD_FORMATS = ("JPEG", "PNG", "WEBP")

ORIGINALS = "originals"
PRESETS = "presets"
CACHE = "cache"
PHOTO_EXTS = (".jpg", ".png")
JPEG_QUALITY = 95
WEBP_QUALITY = 82

# Photo files in sizes of a URL's own choosing stay on disk up to this count and
# this many bytes. The oldest go first.

CUSTOM_LIMIT = 300
CUSTOM_BYTES = 100 * 1024 * 1024

# Folder import: full-size files rank by extension; `thumbnail*` folders come last.

FOLDER_EXTS = {".jpg": 0, ".jpeg": 0, ".png": 0, ".webp": 1}
THUMB_FOLDER = "thumbnail"

# Every change to a scene's files holds this, so a render never outlives the photo
# it came from. Reentrant, because a rename deletes and an import renders.

RENDER_LOCK = threading.RLock()


class ImageRejected(ValueError):
    """An upload that is not an image this integration accepts."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


# --- Requests ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Size:
    """One served size.

    `fit` keeps the whole photo inside the box; otherwise the photo is cropped
    to fill it. `close` crops to the scene's thumbnail frame.
    """

    label: str
    width: int
    height: int
    fit: bool = False
    close: bool = False


NAMED: dict[str, Size] = {
    **{name: Size(name, *wh, close=name == THUMB) for name, wh in SIZES.items()},
    FULL: Size(FULL, FULL_EDGE, FULL_EDGE, fit=True),
}
SIZE_NAMES = tuple(NAMED)
DEFAULT_SIZE = "hero"

PHOTO = "photo"

# Change this when photos are cropped or encoded another way, so cached pictures move on.

PHOTO_LOOK = "photo"

ABSTRACT = "abstract"
PRESET = "preset"
VARIANTS = (PHOTO, PRESET, ABSTRACT)

# Limits on a size a URL can ask for, because the view needs no token.

MIN_EDGE = 16
MAX_EDGE = 2400
MAX_ASPECT = 5
_WXH = re.compile(r"^(\d{1,5})x(\d{1,5})$", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class ImageRequest:
    """What a URL asks for. `type` is "" for the mood's own art type."""

    size: Size = NAMED[DEFAULT_SIZE]
    variant: str = PHOTO
    type: str = ""


def _edge(text: str, name: str) -> int:
    if not text.isdecimal() or not MIN_EDGE <= int(text) <= MAX_EDGE:
        raise ValueError(f"{name} takes a whole number from {MIN_EDGE} to {MAX_EDGE}")
    return int(text)


def parse_request(named: str, query: Mapping[str, str]) -> ImageRequest:
    """A URL's size name and query as a request. Raises ValueError with the reason for a bad value.

    `size` takes a name or `WxH`. A custom size asked of `thumb` keeps the
    thumbnail's closer frame. `width` or `height` alone keeps the shape of
    the named size; with `full` it keeps the photo's own shape. Any other
    query field, such as `v`, is ignored.
    """
    variant = query.get("variant", PHOTO)
    if variant not in VARIANTS:
        raise ValueError(f"variant takes {', '.join(VARIANTS)}")
    kind = query.get("type", "")
    kind = RETIRED_TYPES.get(kind, kind)
    if kind and kind not in TYPES:
        raise ValueError(f"type takes one of {', '.join(TYPES)}")
    size, asked = NAMED[named], query.get("size", "")
    width = height = 0
    if asked in NAMED:
        size = NAMED[asked]
    elif asked:
        if not (m := _WXH.match(asked)):
            raise ValueError(f"size takes {', '.join(NAMED)} or a width and height such as 600x400")
        width, height = _edge(m[1], "size"), _edge(m[2], "size")
    if "width" in query:
        width = _edge(query["width"], "width")
    if "height" in query:
        height = _edge(query["height"], "height")
    if width or height:
        if size.fit:
            size = Size(f"fit{width}x{height}", width or MAX_EDGE, height or MAX_EDGE, fit=True)
        else:
            width = width or min(MAX_EDGE, max(MIN_EDGE, round(height * size.width / size.height)))
            height = height or min(MAX_EDGE, max(MIN_EDGE, round(width * size.height / size.width)))
            if max(width, height) > MAX_ASPECT * min(width, height):
                raise ValueError(f"one side can be at most {MAX_ASPECT} times the other")
            size = Size(f"{'close' if size.close else ''}{width}x{height}", width, height, close=size.close)
    return ImageRequest(size, variant, kind)


# --- What to serve ----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ImagePlan:
    """What one scene's image is made of."""

    name: str
    type: str
    focal: tuple[float, float]
    thumb: tuple[float, float, float] | None
    palette: tuple[tuple[int, int, int], ...]


def known_scenes(catalogue: Catalogue) -> list[str]:
    """Every scene that has an image: scene records, then computed scenes."""
    return [*catalogue.scenes, *(s for s in computed_scenes(catalogue) if s not in catalogue.scenes)]


def kelvin_bounds(catalogue: Catalogue, name: str) -> tuple[int, int]:
    """A scene's Kelvin range: its bounds row, else the house limits, else the art default."""
    lo, hi = DEFAULT_KELVIN
    if catalogue.defaults.adaptive is not None:
        lo = catalogue.defaults.adaptive.limits["min_kelvin"] or lo
        hi = catalogue.defaults.adaptive.limits["max_kelvin"] or hi
    row = catalogue.defaults.areas.preset_bounds.get(name) if catalogue.defaults.areas is not None else None
    if row:
        lo, hi = row["k_min"] or lo, row["k_max"] or hi
    return lo, hi


def mood_type(catalogue: Catalogue, scene: str) -> str:
    """The art type of a scene: its mood's own, else the built-in type for a mood of that name.

    A computed scene that no mood lists, such as Sleep, draws as Adaptive.
    """
    listed = (name for name, mood in catalogue.moods.items() if scene in mood.scenes)
    name = next(listed, "" if scene in catalogue.scenes else MOOD_ADAPTIVE)
    mood = catalogue.moods.get(name)
    return (mood.art if mood else None) or MOOD_TYPES.get(name, DEFAULT_TYPE)


def plan_for(catalogue: Catalogue, name: str) -> ImagePlan | None:
    """What a scene's image is made of, or None for a name the catalogue does not know."""
    scene = catalogue.scenes.get(name)
    if scene is None and name not in computed_scenes(catalogue):
        return None
    image = scene.image if scene is not None else ImageSetting()
    palette = (scene.rgb if scene is not None else []) or kelvin_palette(*kelvin_bounds(catalogue, name))
    return ImagePlan(
        name=name,
        type=mood_type(catalogue, name),
        focal=image.focal,
        thumb=image.thumb,
        palette=tuple(tuple(c) for c in palette),  # type: ignore[misc]
    )


def _hash(parts: list[object]) -> str:
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:12]


def photo_revision(plan: ImagePlan, stamp: str) -> str:
    """A short hash of what a served photo depends on. `stamp` identifies the stored file."""
    return _hash([PHOTO_LOOK, stamp, list(plan.focal), plan.thumb])


def art_revision(plan: ImagePlan, kind: str = "") -> str:
    return _hash([ABSTRACT, ART_VERSION, plan.name, kind or plan.type, [list(c) for c in plan.palette]])


def revision(plan: ImagePlan, stamp: str | None) -> str:
    """The scene's image revision, for `?v=`. It covers both variants, because one URL parameter serves any of them."""
    return _hash([PHOTO_LOOK, stamp, list(plan.focal), plan.thumb, art_revision(plan)])


def current_revision(root: Path, plan: ImagePlan) -> str:
    """The scene's revision right now, from the stored photo."""
    src = find_photo(root, plan.name)
    try:
        return revision(plan, photo_stamp(src) if src is not None else None)
    except FileNotFoundError:
        return revision(plan, None)


def art_svg(plan: ImagePlan, size: Size, kind: str = "") -> str:
    """Abstract art at a size. A `fit` size has no shape of its own, so it takes the banner's."""
    width, height = size.width, size.height
    if size.fit:
        banner = NAMED[DEFAULT_SIZE]
        scale = min(width / banner.width, height / banner.height)
        width, height = round(banner.width * scale), round(banner.height * scale)
    return render(plan.name, plan.palette, kind or plan.type, width, height)


# --- Files ------------------------------------------------------------------------


def file_stem(name: str) -> str:
    """A safe file stem: an ASCII slug of the name and 8 hex of its hash."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")[:40] or "scene"
    return f"{slug}-{hashlib.sha256(name.encode()).hexdigest()[:8]}"


def find_photo(root: Path, name: str, folder: str = ORIGINALS) -> Path | None:
    stem = file_stem(name)
    for ext in PHOTO_EXTS:
        path = root / folder / f"{stem}{ext}"
        if path.is_file():
            return path
    return None


def find_variant(root: Path, plan: ImagePlan, variant: str) -> tuple[Path | None, bool]:
    """The file behind a photo variant, and whether it is a preset set aside.

    A photo that was never replaced is the scene's preset too.
    """
    if variant == PRESET and (path := find_photo(root, plan.name, PRESETS)) is not None:
        return path, True
    return (None if variant == ABSTRACT else find_photo(root, plan.name)), False


def photo_stamp(path: Path) -> str:
    st = path.stat()
    return f"{st.st_mtime_ns}-{st.st_size}"


def photo_stamps(root: Path, where: str = ORIGINALS) -> dict[str, str]:
    """Stamp per stored stem, from one directory scan."""
    folder = root / where
    if not folder.is_dir():
        return {}
    out = {}
    with os.scandir(folder) as entries:
        for entry in entries:
            stem, ext = os.path.splitext(entry.name)
            if ext not in PHOTO_EXTS:
                continue

            # Another thread may replace a photo during the scan.

            with contextlib.suppress(FileNotFoundError):
                if entry.is_file():
                    st = entry.stat()
                    out[stem] = f"{st.st_mtime_ns}-{st.st_size}"
    return out


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def clear_cache(root: Path, name: str) -> None:
    for path in (root / CACHE).glob(f"{file_stem(name)}-*.webp"):
        path.unlink(missing_ok=True)


def _drop(root: Path, name: str, folder: str) -> bool:
    found = False
    while (path := find_photo(root, name, folder)) is not None:
        path.unlink()
        found = True
    return found


def delete_photo(root: Path, name: str) -> bool:
    """Remove a scene's photo, its preset and its derived files. True when there was one."""
    with RENDER_LOCK:
        found = [_drop(root, name, folder) for folder in (ORIGINALS, PRESETS)]
        clear_cache(root, name)
    return any(found)


def remove_photo(root: Path, name: str) -> bool:
    """Take a scene's photo away. The photo it replaced, if any, takes its place again. True when there was one."""
    with RENDER_LOCK:
        found = _drop(root, name, ORIGINALS)
        if (preset := find_photo(root, name, PRESETS)) is not None:
            os.replace(preset, root / ORIGINALS / preset.name)
        clear_cache(root, name)
    return found


def rename_photo(root: Path, old: str, new: str) -> bool:
    """Move a scene's photo and preset to a new name. True when there was one."""
    with RENDER_LOCK:
        files = [path for folder in (ORIGINALS, PRESETS) if (path := find_photo(root, old, folder)) is not None]
        clear_cache(root, old)
        if not files:
            return False
        delete_photo(root, new)
        for src in files:
            os.replace(src, src.with_name(f"{file_stem(new)}{src.suffix}"))
    return True


# --- Pillow -----------------------------------------------------------------------


def clean_image(data: bytes) -> tuple[bytes, str]:
    """Validate an upload and re-encode it without metadata.

    EXIF orientation is applied first. An image with transparency stays PNG;
    any other becomes JPEG. Returns the bytes and the file extension.
    """
    from PIL import Image, ImageOps, UnidentifiedImageError  # noqa: PLC0415

    if len(data) > MAX_UPLOAD_BYTES:
        raise ImageRejected("too_large", f"the file is larger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB")
    try:
        img = Image.open(BytesIO(data), formats=UPLOAD_FORMATS)
    except (UnidentifiedImageError, Image.DecompressionBombError) as err:
        raise ImageRejected("unsupported", "not a JPEG, PNG or WebP image") from err
    with img:
        if img.width * img.height > MAX_PIXELS:
            raise ImageRejected("too_large", f"the image has more than {MAX_PIXELS // 1_000_000} million pixels")
        try:
            img.load()
        except (OSError, SyntaxError) as err:
            raise ImageRejected("invalid", "the image data is damaged") from err
        upright = ImageOps.exif_transpose(img)
    alpha = upright.mode in ("RGBA", "LA", "PA") or (upright.mode == "P" and "transparency" in upright.info)
    clean = upright.convert("RGBA" if alpha else "RGB")
    clean.info = {}
    out = BytesIO()
    if alpha:
        clean.save(out, "PNG")
        return out.getvalue(), ".png"
    clean.save(out, "JPEG", quality=JPEG_QUALITY)
    return out.getvalue(), ".jpg"


def cover_box(src_w: int, src_h: int, dst_w: int, dst_h: int, focal: tuple[float, float]) -> tuple[int, int, int, int]:
    """The source crop that covers dst at its aspect, placed like CSS `object-position: fx fy`."""
    scale = max(dst_w / src_w, dst_h / src_h)
    crop_w = min(src_w, round(dst_w / scale))
    crop_h = min(src_h, round(dst_h / scale))
    left = round((src_w - crop_w) * focal[0])
    top = round((src_h - crop_h) * focal[1])
    return left, top, left + crop_w, top + crop_h


def close_box(src_w: int, src_h: int, dst_w: int, dst_h: int, frame: tuple[float, float, float]) -> tuple[float, float, float, float]:
    """The source crop of a thumbnail frame: the widest crop at dst's aspect, divided by the zoom and kept inside the photo."""
    x, y, zoom = frame
    scale = max(dst_w / src_w, dst_h / src_h) * zoom
    crop_w, crop_h = min(src_w, dst_w / scale), min(src_h, dst_h / scale)
    left = min(max(x * src_w - crop_w / 2, 0), src_w - crop_w)
    top = min(max(y * src_h - crop_h / 2, 0), src_h - crop_h)
    return left, top, left + crop_w, top + crop_h


def render_photo(src: Path, size: Size, focal: tuple[float, float], thumb: tuple[float, float, float] | None = None) -> bytes:
    """A stored photo at one served size, as WebP."""
    from PIL import Image  # noqa: PLC0415

    with Image.open(src) as img:
        dst_w, dst_h = size.width, size.height
        if size.fit:
            img.draft(None, (dst_w, dst_h))
            out = img.copy()
            out.thumbnail((dst_w, dst_h), Image.Resampling.LANCZOS)
        else:
            frame = thumb if size.close else None
            scale = max(dst_w / img.width, dst_h / img.height) * (frame[2] if frame else 1)
            img.draft(None, (int(img.width * scale) + 1, int(img.height * scale) + 1))
            box = close_box(img.width, img.height, dst_w, dst_h, frame) if frame else cover_box(img.width, img.height, dst_w, dst_h, focal)
            out = img.resize((dst_w, dst_h), Image.Resampling.LANCZOS, box=box)
    if out.mode not in ("RGB", "RGBA"):
        out = out.convert("RGBA" if "A" in out.mode else "RGB")
    buf = BytesIO()
    out.save(buf, "WEBP", quality=WEBP_QUALITY, method=4)
    return buf.getvalue()


# --- Executor jobs ----------------------------------------------------------------


Served = tuple[bytes, str, str]
_CUSTOM = re.compile(r"(-preset)?-((?:fit|close)?\d+x\d+)-[0-9a-f]+\.webp$")


def _framed(plan: ImagePlan, aside: bool) -> ImagePlan:
    """The scene's crop belongs to its photo, so a preset set aside is cropped at its middle."""
    return replace(plan, focal=ImageSetting().focal, thumb=None) if aside else plan


def _derived(root: Path, plan: ImagePlan, src: Path, size: Size, aside: bool) -> tuple[Path, str, str]:
    """The derived file, its revision, and the pattern of this file's earlier revisions."""
    rev = photo_revision(plan, photo_stamp(src))
    front = f"{file_stem(plan.name)}-{'preset-' if aside else ''}{size.label}"
    return root / CACHE / f"{front}-{rev}.webp", rev, f"{front}-*.webp"


def _art(plan: ImagePlan, want: ImageRequest) -> Served:
    return art_svg(plan, want.size, want.type).encode(), "image/svg+xml", art_revision(plan, want.type)


def read_image(root: Path, plan: ImagePlan, want: ImageRequest) -> Served | None:
    """Body, content type and revision of what is ready to serve, or None when a derived photo is missing.

    Art is drawn here, also for a photo the scene does not have. A photo is
    only read, never rendered.
    """
    src, aside = find_variant(root, plan, want.variant)
    if src is None:
        return _art(plan, want)
    cached, rev, _ = _derived(root, _framed(plan, aside), src, want.size, aside)
    try:
        return cached.read_bytes(), "image/webp", rev
    except FileNotFoundError:
        return None


def render_image(root: Path, plan: ImagePlan, want: ImageRequest, keep: Container[str] = ()) -> Served:
    """Make one derived photo, unless another render made it first. One render runs at a time.

    `keep` holds the labels of the ready sizes, whose files the custom limits leave alone.
    """
    with RENDER_LOCK:
        if (ready := read_image(root, plan, want)) is not None:
            return ready
        src, aside = find_variant(root, plan, want.variant)
        if src is None:
            return _art(plan, want)
        framed = _framed(plan, aside)
        cached, rev, earlier = _derived(root, framed, src, want.size, aside)
        data = render_photo(src, want.size, framed.focal, framed.thumb)
        for old in (root / CACHE).glob(earlier):
            if old != cached:
                old.unlink(missing_ok=True)
        _write(cached, data)
        if want.size.label not in NAMED:
            _trim_custom(root, keep)
        return data, "image/webp", rev


def _trim_custom(root: Path, keep: Container[str]) -> None:
    """Drop the oldest files of custom sizes past the limits. The newest always stays, and so does every ready size."""

    def counts(name: str) -> bool:
        found = _CUSTOM.search(name)
        return found is not None and (found[1] is not None or found[2] not in keep)

    with os.scandir(root / CACHE) as entries:
        files = sorted(((e.stat().st_mtime_ns, e.stat().st_size, e.path) for e in entries if counts(e.name)), reverse=True)
    total = 0
    for i, (_, size, path) in enumerate(files):
        total += size
        if i and (i >= CUSTOM_LIMIT or total > CUSTOM_BYTES):
            Path(path).unlink(missing_ok=True)


def purge_custom(root: Path, keep: Container[str], gone: Container[str], oldest: float) -> int:
    """Delete the files of the sizes in `gone`, and any custom file written before `oldest` that `keep` does not cover. Returns how many."""
    folder = root / CACHE
    if not folder.is_dir():
        return 0
    dropped = 0
    with RENDER_LOCK, os.scandir(folder) as entries:
        for entry in entries:
            found = _CUSTOM.search(entry.name)
            if found is None or (found[1] is None and found[2] in keep):
                continue
            with contextlib.suppress(FileNotFoundError):
                if found[2] in gone or entry.stat().st_mtime < oldest:
                    os.unlink(entry.path)
                    dropped += 1
    return dropped


def load_image(root: Path, plan: ImagePlan, want: ImageRequest) -> Served:
    """What to serve for one request, rendering a missing derived photo."""
    return read_image(root, plan, want) or render_image(root, plan, want)


def render_sizes(root: Path, plan: ImagePlan) -> None:
    """Make every named size of a scene's photo that is not made yet. Art needs none."""
    if find_photo(root, plan.name) is not None:
        for size in NAMED.values():
            render_image(root, plan, ImageRequest(size))


def missing_sizes(root: Path, plan: ImagePlan, sizes: Iterable[Size]) -> list[Size]:
    """The sizes of a scene's photo that are not on disk yet. None for a scene without a photo."""
    src = find_photo(root, plan.name)
    return [] if src is None else [size for size in sizes if not _derived(root, plan, src, size, False)[0].is_file()]


def save_photo(root: Path, plan: ImagePlan, data: bytes) -> str:
    """Validate, clean and store an upload as the scene's photo, then make its sizes. Returns the new revision.

    The scene's first photo is set aside as its preset. Later ones are replaced.
    """
    clean, ext = clean_image(data)
    path = root / ORIGINALS / f"{file_stem(plan.name)}{ext}"

    # The new file is on disk before the old one moves, so a failed write changes nothing.
    # The lock keeps two uploads for one scene apart.

    fresh = path.with_name(f"{path.name}.new")
    with RENDER_LOCK:
        _write(fresh, clean)
        first = find_photo(root, plan.name)
        if first is not None and find_photo(root, plan.name, PRESETS) is None:
            (root / PRESETS).mkdir(parents=True, exist_ok=True)
            os.replace(first, root / PRESETS / first.name)
        _drop(root, plan.name, ORIGINALS)
        clear_cache(root, plan.name)
        os.replace(fresh, path)
    render_sizes(root, plan)
    return revision(plan, photo_stamp(path))


def list_images(root: Path, catalogue: Catalogue) -> dict[str, dict[str, object]]:
    """Per known scene: whether it has a photo, whether an older one is set aside, its art type and its revision."""
    stamps, presets = photo_stamps(root), photo_stamps(root, PRESETS)
    out = {}
    for name in known_scenes(catalogue):
        plan = plan_for(catalogue, name)
        stamp = stamps.get(file_stem(name))
        out[name] = {"photo": stamp is not None, "preset": file_stem(name) in presets, "type": plan.type, "revision": revision(plan, stamp)}  # type: ignore[arg-type]
    return out


def list_revisions(root: Path, catalogue: Catalogue) -> dict[str, str]:
    """The revision of every known scene."""
    return {name: str(row["revision"]) for name, row in list_images(root, catalogue).items()}


# --- Folder import ----------------------------------------------------------------


def resolve_folder(config_dir: Path, relative: str) -> Path:
    """A folder inside the config dir. Raises ValueError for anything else."""
    if not relative or Path(relative).is_absolute():
        raise ValueError("give a folder relative to the config folder")
    base = config_dir.resolve()
    target = (base / relative).resolve()
    if not target.is_relative_to(base):
        raise ValueError("the folder must be inside the config folder")
    if not target.is_dir():
        raise ValueError(f"no folder {relative!r}")
    return target


def match_folder(folder: Path, names: Iterable[str], base: Path) -> tuple[dict[str, Path], list[str]]:
    """The best file per scene, and the file names that match no scene.

    A file matches when its stem equals a scene name, ignoring case.
    Full-size files win over `thumbnail*` subfolders, and JPEG or PNG over
    WebP. Files that resolve outside `base` are skipped.
    """
    lookup = {n.casefold(): n for n in names}
    best: dict[str, tuple[tuple[int, int], Path]] = {}
    unmatched: list[str] = []

    def consider(path: Path, thumb: bool) -> None:
        ext = path.suffix.lower()
        if ext not in FOLDER_EXTS or not path.resolve().is_relative_to(base):
            return
        scene = lookup.get(path.stem.casefold())
        if scene is None:
            if not thumb:
                unmatched.append(path.name)
            return
        rank = (int(thumb), FOLDER_EXTS[ext])
        if scene not in best or rank < best[scene][0]:
            best[scene] = (rank, path)

    for path in sorted(folder.iterdir()):
        if path.is_file():
            consider(path, False)
        elif path.is_dir() and path.name.lower().startswith(THUMB_FOLDER):
            for inner in sorted(path.iterdir()):
                if inner.is_file():
                    consider(inner, True)
    return {scene: best[scene][1] for scene in sorted(best, key=str.casefold)}, unmatched


def import_folder(root: Path, config_dir: Path, relative: str, catalogue: Catalogue, *, dry_run: bool, overwrite: bool) -> dict[str, object]:
    """Match a folder's files to scenes and, unless a dry run, store them as photos.

    Each row says `import`, `skip` (the scene has a photo and `overwrite` is
    off), `imported` or `error` with a message.
    """
    base = config_dir.resolve()
    folder = resolve_folder(config_dir, relative)
    names = known_scenes(catalogue)
    matches, unmatched = match_folder(folder, names, base)
    stamps = photo_stamps(root)
    rows = []
    for scene, path in matches.items():
        row: dict[str, object] = {"scene": scene, "file": str(path.relative_to(base)), "thumbnail": path.parent != folder}
        if file_stem(scene) in stamps and not overwrite:
            row["action"] = "skip"
        elif dry_run:
            row["action"] = "import"
        else:
            try:
                save_photo(root, plan_for(catalogue, scene), path.read_bytes())  # type: ignore[arg-type]
                row["action"] = "imported"
            except ImageRejected as err:
                row |= {"action": "error", "error": str(err)}
        rows.append(row)
    return {
        "rows": rows,
        "unmatched_files": unmatched,
        "scenes_without_file": [n for n in names if n not in matches],
        "dry_run": dry_run,
    }
