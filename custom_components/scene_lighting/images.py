"""Scene images: what to serve for a scene, stored photos and their derived sizes.

Originals live in `<config>/scene_lighting/images/originals/`, derived WebP
files in `.../cache/`. A file name is a slug of the scene name plus a short
hash of the exact name, so no caller string ever becomes a path.

Everything here that touches the disk or Pillow blocks, so callers run it in
the executor. The plan and match functions are pure. Pillow loads only
inside the functions that use it; without it they raise `ImportError` and
wave art still serves.

Derived files are made when a photo arrives or its crop changes, one render
at a time behind `RENDER_LOCK`. Writes go through a unique temporary file,
so two writers never share one.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import unicodedata

from .art import ART_VERSION, DEFAULT_KELVIN, kelvin_palette, render
from .catalogue.schema import IMAGE_AUTO, IMAGE_WAVES, Catalogue, ImageSetting, PanelSettings, computed_scenes

# Served sizes. `thumb` is the panel's 262 x 174 tile at 2x; `hero` is a 16:9
# banner; `full` is the whole photo scaled to fit FULL_EDGE, for the focal picker.

SIZES: dict[str, tuple[int, int]] = {"thumb": (524, 348), "hero": (1600, 900)}
FULL = "full"
FULL_EDGE = 1600
SIZE_NAMES = (*SIZES, FULL)

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_PIXELS = 50_000_000
UPLOAD_FORMATS = ("JPEG", "PNG", "WEBP")

ORIGINALS = "originals"
CACHE = "cache"
PHOTO_EXTS = (".jpg", ".png")
JPEG_QUALITY = 95
WEBP_QUALITY = 82

# Folder import: full-size files rank by extension; `thumbnail*` folders come last.

FOLDER_EXTS = {".jpg": 0, ".jpeg": 0, ".png": 0, ".webp": 1}
THUMB_FOLDER = "thumbnail"

RENDER_LOCK = threading.Lock()


class ImageRejected(ValueError):
    """An upload that is not an image this integration accepts."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


# --- What to serve ----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ImagePlan:
    """The effective image setting of one scene."""

    name: str
    mode: str
    style: str
    focal: tuple[float, float]
    palette: tuple[tuple[int, int, int], ...]

    @property
    def wants_photo(self) -> bool:
        return self.mode != IMAGE_WAVES


def known_scenes(catalogue: Catalogue) -> list[str]:
    """Every scene that has an image: scene records, then computed scenes."""
    return [*catalogue.scenes, *(s for s in computed_scenes(catalogue) if s not in catalogue.scenes)]


def kelvin_bounds(catalogue: Catalogue, name: str) -> tuple[int, int]:
    """A scene's Kelvin range: its bounds row, else the adaptive fallback, else the art default."""
    lo, hi = DEFAULT_KELVIN
    if catalogue.defaults.adaptive is not None:
        lo = catalogue.defaults.adaptive.fallback["min_kelvin"] or lo
        hi = catalogue.defaults.adaptive.fallback["max_kelvin"] or hi
    row = catalogue.defaults.areas.preset_bounds.get(name) if catalogue.defaults.areas is not None else None
    if row:
        lo, hi = row["k_min"] or lo, row["k_max"] or hi
    return lo, hi


def plan_for(catalogue: Catalogue, name: str) -> ImagePlan | None:
    """The effective image setting of a scene, or None for a name the catalogue does not know."""
    scene = catalogue.scenes.get(name)
    if scene is None and name not in computed_scenes(catalogue):
        return None
    own = scene.image if scene is not None else ImageSetting()
    house = catalogue.defaults.panel or PanelSettings()
    rgb = scene.rgb if scene is not None else []
    palette = rgb or kelvin_palette(*kelvin_bounds(catalogue, name))
    return ImagePlan(
        name=name,
        mode=house.image_mode if own.mode == IMAGE_AUTO else own.mode,
        style=own.style or house.wave_style,
        focal=own.focal,
        palette=tuple(tuple(c) for c in palette),  # type: ignore[misc]
    )


def revision(plan: ImagePlan, stamp: str | None) -> str:
    """A short hash of everything the served image depends on.

    `stamp` identifies the stored photo, or is None when there is none.
    """
    if stamp is not None and plan.wants_photo:
        parts: list[object] = ["photo", stamp, list(plan.focal)]
    else:
        parts = ["waves", ART_VERSION, plan.name, plan.style, [list(c) for c in plan.palette]]
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:12]


def kind(plan: ImagePlan, has_photo: bool) -> str:
    return "photo" if has_photo and plan.wants_photo else "waves"


def wave_svg(plan: ImagePlan, size: str, style: str | None = None) -> str:
    width, height = SIZES.get(size, SIZES["hero"])
    return render(plan.name, plan.palette, style or plan.style, width, height)


# --- Files ------------------------------------------------------------------------


def file_stem(name: str) -> str:
    """A safe file stem: an ASCII slug of the name and 8 hex of its hash."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")[:40] or "scene"
    return f"{slug}-{hashlib.sha256(name.encode()).hexdigest()[:8]}"


def find_photo(root: Path, name: str) -> Path | None:
    stem = file_stem(name)
    for ext in PHOTO_EXTS:
        path = root / ORIGINALS / f"{stem}{ext}"
        if path.is_file():
            return path
    return None


def photo_stamp(path: Path) -> str:
    st = path.stat()
    return f"{st.st_mtime_ns}-{st.st_size}"


def photo_stamps(root: Path) -> dict[str, str]:
    """Stamp per stored stem, from one directory scan."""
    folder = root / ORIGINALS
    if not folder.is_dir():
        return {}
    out = {}
    with os.scandir(folder) as entries:
        for entry in entries:
            stem, ext = os.path.splitext(entry.name)
            if ext in PHOTO_EXTS and entry.is_file():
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


def delete_photo(root: Path, name: str) -> bool:
    """Remove a scene's photo and its derived files. True when there was one."""
    found = False
    for ext in PHOTO_EXTS:
        path = root / ORIGINALS / f"{file_stem(name)}{ext}"
        if path.is_file():
            path.unlink()
            found = True
    clear_cache(root, name)
    return found


def rename_photo(root: Path, old: str, new: str) -> bool:
    """Move a scene's photo to a new name. True when there was one."""
    src = find_photo(root, old)
    clear_cache(root, old)
    if src is None:
        return False
    delete_photo(root, new)
    os.replace(src, root / ORIGINALS / f"{file_stem(new)}{src.suffix}")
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


def render_photo(src: Path, size: str, focal: tuple[float, float]) -> bytes:
    """A stored photo at one served size, as WebP."""
    from PIL import Image  # noqa: PLC0415

    with Image.open(src) as img:
        if size == FULL:
            img.draft(None, (FULL_EDGE, FULL_EDGE))
            out = img.copy()
            out.thumbnail((FULL_EDGE, FULL_EDGE), Image.Resampling.LANCZOS)
        else:
            dst_w, dst_h = SIZES[size]
            scale = max(dst_w / img.width, dst_h / img.height)
            img.draft(None, (int(img.width * scale) + 1, int(img.height * scale) + 1))
            box = cover_box(img.width, img.height, dst_w, dst_h, focal)
            out = img.resize((dst_w, dst_h), Image.Resampling.LANCZOS, box=box)
    if out.mode not in ("RGB", "RGBA"):
        out = out.convert("RGBA" if "A" in out.mode else "RGB")
    buf = BytesIO()
    out.save(buf, "WEBP", quality=WEBP_QUALITY, method=4)
    return buf.getvalue()


# --- Executor jobs ----------------------------------------------------------------


Served = tuple[bytes, str, str]


def _derived(root: Path, plan: ImagePlan, src: Path, size: str) -> tuple[Path, str]:
    rev = revision(plan, photo_stamp(src))
    return root / CACHE / f"{file_stem(plan.name)}-{size}-{rev}.webp", rev


def read_image(root: Path, plan: ImagePlan, size: str) -> Served | None:
    """Body, content type and revision of what is ready to serve, or None when a derived photo is missing.

    Wave art is drawn here; a photo is only read, never rendered.
    """
    src = find_photo(root, plan.name) if plan.wants_photo else None
    if src is None:
        return wave_svg(plan, size).encode(), "image/svg+xml", revision(plan, None)
    cached, rev = _derived(root, plan, src, size)
    try:
        return cached.read_bytes(), "image/webp", rev
    except FileNotFoundError:
        return None


def render_image(root: Path, plan: ImagePlan, size: str) -> Served:
    """Make one derived photo, unless another render made it first. One render runs at a time."""
    with RENDER_LOCK:
        if (ready := read_image(root, plan, size)) is not None:
            return ready
        src = find_photo(root, plan.name)
        if src is None:
            return wave_svg(plan, size).encode(), "image/svg+xml", revision(plan, None)
        cached, rev = _derived(root, plan, src, size)
        data = render_photo(src, size, plan.focal)
        stem = file_stem(plan.name)
        for old in (root / CACHE).glob(f"{stem}-{size}-*.webp"):
            if old != cached:
                old.unlink(missing_ok=True)
        _write(cached, data)
        return data, "image/webp", rev


def load_image(root: Path, plan: ImagePlan, size: str) -> Served:
    """What to serve for one size, rendering a missing derived photo."""
    return read_image(root, plan, size) or render_image(root, plan, size)


def render_sizes(root: Path, plan: ImagePlan) -> None:
    """Make every derived size of a scene's photo that is not made yet. Wave art needs none."""
    if plan.wants_photo and find_photo(root, plan.name) is not None:
        for size in SIZE_NAMES:
            render_image(root, plan, size)


def save_photo(root: Path, plan: ImagePlan, data: bytes) -> str:
    """Validate, clean and store an upload as the scene's photo, then make its sizes. Returns the new revision."""
    clean, ext = clean_image(data)
    delete_photo(root, plan.name)
    path = root / ORIGINALS / f"{file_stem(plan.name)}{ext}"
    _write(path, clean)
    render_sizes(root, plan)
    return revision(plan, photo_stamp(path))


def list_images(root: Path, catalogue: Catalogue) -> dict[str, dict[str, object]]:
    """Per known scene: whether it has a photo, what it serves and its revision."""
    stamps = photo_stamps(root)
    out = {}
    for name in known_scenes(catalogue):
        plan = plan_for(catalogue, name)
        stamp = stamps.get(file_stem(name))
        out[name] = {"photo": stamp is not None, "kind": kind(plan, stamp is not None), "revision": revision(plan, stamp)}  # type: ignore[arg-type]
    return out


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
