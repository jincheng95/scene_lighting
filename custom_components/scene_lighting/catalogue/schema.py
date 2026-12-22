"""Typed catalogue records with validation.

Each record class has `from_dict` (validates and raises `CatalogueError` with
a path) and `to_dict` (the stored and exported form). Optional fields that are
absent stay absent in `to_dict`, because the resolvers return role configs as
stored.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import re
from typing import Any

from ..art import RETIRED_TYPES, TYPES
from ..colour import DEFAULT_GAMMA, DEFAULT_GREEN_GAIN
from ..const import (
    BACKEND_ENTITIES,
    BACKENDS,
    COMPUTED_MOODS,
    ROLES,
    SECTION_AREAS,
    SECTION_DEFAULTS,
    SECTION_MOODS,
    SECTION_PLAYLISTS,
    SECTION_SCENES,
    SECTION_WLED_ROLES,
    SECTIONS,
)


class CatalogueError(ValueError):
    """A catalogue record failed validation."""

    def __init__(self, path: str, message: str) -> None:
        super().__init__(f"{path}: {message}")
        self.path = path


# --- Field checks --------------------------------------------------------------


def _mapping(value: Any, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise CatalogueError(path, "expected a mapping")
    for key in value:
        if not isinstance(key, str):
            raise CatalogueError(path, f"key {key!r} is not a string")
    return value


def _no_extra(value: Mapping[str, Any], allowed: tuple[str, ...], path: str) -> None:
    extra = [k for k in value if k not in allowed]
    if extra:
        raise CatalogueError(path, f"unknown field(s) {', '.join(sorted(extra))}")


def _int(value: Any, path: str, lo: int, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise CatalogueError(path, f"expected an integer, got {value!r}")
    if not lo <= value <= hi:
        raise CatalogueError(path, f"{value} is outside {lo}-{hi}")
    return value


def _number(value: Any, path: str, lo: float, hi: float) -> float | int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CatalogueError(path, f"expected a number, got {value!r}")
    if not lo <= value <= hi:
        raise CatalogueError(path, f"{value} is outside {lo}-{hi}")
    return value


def _str(value: Any, path: str, *, empty: bool = False) -> str:
    if not isinstance(value, str) or (not empty and value == ""):
        raise CatalogueError(path, f"expected a {'' if empty else 'non-empty '}string, got {value!r}")
    return value


def _channels(value: Any, path: str, count: int) -> list[int]:
    if not isinstance(value, list) or len(value) != count:
        raise CatalogueError(path, f"expected a list of {count} channels")
    return [_int(c, f"{path}[{i}]", 0, 255) for i, c in enumerate(value)]


def _key(value: Any, path: str) -> str:
    return _str(value, path)


_MONTH_DAY = re.compile(r"^(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$")
_CLOCK = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_ENTITY_ID = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+$")


def _window(value: Any, path: str, pattern: re.Pattern[str], form: str) -> dict[str, str]:
    """A start and an end, each in the given form."""
    value = dict(_mapping(value, path))
    _no_extra(value, ("start", "end"), path)
    for edge in ("start", "end"):
        if not isinstance(value.get(edge), str) or not pattern.match(value[edge]):
            raise CatalogueError(f"{path}.{edge}", f"expected {form}")
    return value


# --- Moods ---------------------------------------------------------------------


@dataclass(slots=True)
class Mood:
    """A mood: its scene order, an icon, its abstract art type and an optional seasonal window."""

    scenes: list[str] = field(default_factory=list)
    icon: str | None = None
    seasonal: bool = False
    window: dict[str, str] | None = None
    art: str | None = None

    FIELDS = ("scenes", "icon", "art", "seasonal", "window")

    @classmethod
    def from_dict(cls, raw: Any, path: str) -> Mood:
        raw = _mapping(raw, path)
        _no_extra(raw, cls.FIELDS, path)
        scenes = raw.get("scenes", [])
        if not isinstance(scenes, list):
            raise CatalogueError(f"{path}.scenes", "expected a list")
        scenes = [_str(s, f"{path}.scenes[{i}]") for i, s in enumerate(scenes)]
        if len(set(scenes)) != len(scenes):
            raise CatalogueError(f"{path}.scenes", "lists a scene twice")
        icon = raw.get("icon")
        if icon is not None:
            _str(icon, f"{path}.icon")
        art = raw.get("art")
        art = RETIRED_TYPES.get(art, art) if isinstance(art, str) else art
        if art is not None and art not in TYPES:
            raise CatalogueError(f"{path}.art", f"expected one of {', '.join(TYPES)}, got {art!r}")
        seasonal = raw.get("seasonal", False)
        if not isinstance(seasonal, bool):
            raise CatalogueError(f"{path}.seasonal", "expected true or false")
        window = raw.get("window")
        if window is not None:
            window = _window(window, f"{path}.window", _MONTH_DAY, "MM-DD")
        return cls(scenes=scenes, icon=icon, seasonal=seasonal, window=window, art=art)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"scenes": list(self.scenes)}
        if self.icon is not None:
            out["icon"] = self.icon
        if self.art is not None:
            out["art"] = self.art
        if self.seasonal:
            out["seasonal"] = True
        if self.window is not None:
            out["window"] = dict(self.window)
        return out


# --- Scenes --------------------------------------------------------------------


SOURCE_SCENE_PRESETS = "scene_presets"
SOURCE_CUSTOM = "custom"

# Where a scene comes from, with the title the panel shows. The painters ignore it.

SCENE_SOURCES: tuple[tuple[str, str], ...] = (
    (SOURCE_SCENE_PRESETS, "Hue · Scene Presets"),
    (SOURCE_CUSTOM, "Custom"),
)


DEFAULT_FOCAL = (0.5, 0.5)


@dataclass(frozen=True, slots=True)
class ImageSetting:
    """How one scene's photo is cropped. No painter reads it.

    `focal` is the point of the photo that crops keep in view, each axis 0 to
    1. It is stored only off its default. A store from before 0.10.0 can
    still hold `mode` and `style`; they are read and dropped.
    """

    focal: tuple[float, float] = DEFAULT_FOCAL

    FIELDS = ("focal",)
    RETIRED = ("mode", "style")

    @classmethod
    def from_dict(cls, raw: Any, path: str) -> ImageSetting:
        raw = {k: v for k, v in _mapping(raw, path).items() if k not in cls.RETIRED}
        _no_extra(raw, cls.FIELDS, path)
        focal = raw.get("focal", list(DEFAULT_FOCAL))
        if not isinstance(focal, (list, tuple)) or len(focal) != 2:
            raise CatalogueError(f"{path}.focal", "expected [x, y]")
        x, y = (_number(v, f"{path}.focal[{i}]", 0, 1) for i, v in enumerate(focal))
        return cls(focal=(x, y))

    @property
    def is_default(self) -> bool:
        return self == ImageSetting()

    def to_dict(self) -> dict[str, Any]:
        return {} if self.is_default else {"focal": list(self.focal)}


@dataclass(slots=True)
class Scene:
    """A scene preset: the SP preset id, levels, palette and where it comes from.

    `source` is `scene_presets` for a scene from the Scene Presets (Hue)
    library and `custom` for a scene defined in this house. Only `custom`
    is stored; the default stays absent. `image` is stored only when it
    differs from the default.
    """

    sp_preset_id: str = ""
    bri: int = 0
    warm: int = 0
    lights: list[dict[str, float]] = field(default_factory=list)
    rgb: list[list[int]] = field(default_factory=list)
    dominant: list[int] = field(default_factory=list)
    effects: dict[str, str] = field(default_factory=dict)
    source: str = SOURCE_SCENE_PRESETS
    image: ImageSetting = field(default_factory=ImageSetting)

    FIELDS = ("sp_preset_id", "bri", "warm", "lights", "rgb", "dominant", "effects", "source", "image")

    @classmethod
    def from_dict(cls, raw: Any, path: str) -> Scene:
        raw = _mapping(raw, path)
        _no_extra(raw, cls.FIELDS, path)
        lights = raw.get("lights", [])
        if not isinstance(lights, list):
            raise CatalogueError(f"{path}.lights", "expected a list")
        checked_lights = []
        for i, xy in enumerate(lights):
            p = f"{path}.lights[{i}]"
            xy = _mapping(xy, p)
            _no_extra(xy, ("x", "y"), p)
            if set(xy) != {"x", "y"}:
                raise CatalogueError(p, "expected x and y")
            checked_lights.append({"x": _number(xy["x"], f"{p}.x", 0, 1), "y": _number(xy["y"], f"{p}.y", 0, 1)})
        rgb = raw.get("rgb", [])
        if not isinstance(rgb, list):
            raise CatalogueError(f"{path}.rgb", "expected a list")
        dominant = raw.get("dominant", [])
        if dominant != []:
            dominant = _channels(dominant, f"{path}.dominant", 3)
        effects = dict(_mapping(raw.get("effects", {}), f"{path}.effects"))
        for entity_id, effect in effects.items():
            if not _ENTITY_ID.match(entity_id):
                raise CatalogueError(f"{path}.effects", f"{entity_id!r} is not an entity id")
            _str(effect, f"{path}.effects.{entity_id}")
        source = raw.get("source", SOURCE_SCENE_PRESETS)
        if not isinstance(source, str) or source not in dict(SCENE_SOURCES):
            raise CatalogueError(f"{path}.source", f"expected one of {', '.join(dict(SCENE_SOURCES))}, got {source!r}")
        return cls(
            sp_preset_id=_str(raw.get("sp_preset_id", ""), f"{path}.sp_preset_id", empty=True),
            bri=_int(raw.get("bri", 0), f"{path}.bri", 0, 255),
            warm=_int(raw.get("warm", 0), f"{path}.warm", 0, 100),
            lights=checked_lights,
            rgb=[_channels(c, f"{path}.rgb[{i}]", 3) for i, c in enumerate(rgb)],
            dominant=dominant,
            effects=effects,
            source=source,
            image=ImageSetting.from_dict(raw.get("image", {}), f"{path}.image"),
        )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "sp_preset_id": self.sp_preset_id,
            "bri": self.bri,
            "warm": self.warm,
            "lights": [dict(xy) for xy in self.lights],
            "rgb": [list(c) for c in self.rgb],
        }
        if self.dominant:
            out["dominant"] = list(self.dominant)
        if self.effects:
            out["effects"] = dict(self.effects)
        if self.source != SOURCE_SCENE_PRESETS:
            out["source"] = self.source
        if not self.image.is_default:
            out["image"] = self.image.to_dict()
        return out


# --- WLED role map -------------------------------------------------------------


@dataclass(slots=True)
class RoleConfig:
    """One WLED role's look: effect, palette, motion, brightness and colour."""

    effect: str
    palette: str
    brightness: int
    speed: int | None = None
    intensity: int | None = None
    color: list[int] | None = None

    FIELDS = ("effect", "palette", "speed", "intensity", "brightness", "color")

    @classmethod
    def from_dict(cls, raw: Any, path: str) -> RoleConfig:
        raw = _mapping(raw, path)
        _no_extra(raw, cls.FIELDS, path)
        for required in ("effect", "palette", "brightness"):
            if required not in raw:
                raise CatalogueError(path, f"missing {required}")
        return cls(
            effect=_str(raw["effect"], f"{path}.effect"),
            palette=_str(raw["palette"], f"{path}.palette"),
            brightness=_int(raw["brightness"], f"{path}.brightness", 0, 255),
            speed=None if raw.get("speed") is None else _int(raw["speed"], f"{path}.speed", 0, 255),
            intensity=None if raw.get("intensity") is None else _int(raw["intensity"], f"{path}.intensity", 0, 255),
            color=None if raw.get("color") is None else _channels(raw["color"], f"{path}.color", 4),
        )

    def to_dict(self) -> dict[str, Any]:

        # Key order follows the live role map: effect, palette, speed, intensity, brightness, color.

        out: dict[str, Any] = {"effect": self.effect, "palette": self.palette}
        if self.speed is not None:
            out["speed"] = self.speed
        if self.intensity is not None:
            out["intensity"] = self.intensity
        out["brightness"] = self.brightness
        if self.color is not None:
            out["color"] = list(self.color)
        return out


@dataclass(slots=True)
class RoleSet:
    """Role configs for one `<Mood> / <Scene>` key, or the default set."""

    roles: dict[str, RoleConfig] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: Any, path: str) -> RoleSet:
        raw = _mapping(raw, path)
        _no_extra(raw, ROLES, path)
        return cls({role: RoleConfig.from_dict(cfg, f"{path}.{role}") for role, cfg in raw.items()})

    def to_dict(self) -> dict[str, Any]:
        return {role: cfg.to_dict() for role, cfg in self.roles.items()}


class DefaultRoles(RoleSet):
    """The default role map. It names all three roles, because it backs every partial map."""

    __slots__ = ()

    @classmethod
    def from_dict(cls, raw: Any, path: str) -> DefaultRoles:
        roles = RoleSet.from_dict(raw, path).roles
        missing = [role for role in ROLES if role not in roles]
        if missing:
            raise CatalogueError(path, f"missing role(s) {', '.join(missing)}; the default role map needs all of {', '.join(ROLES)}")
        return cls(roles)


def role_key(key: Any, path: str) -> str:
    """A role map key, `<Mood> / <Scene>`. A computed mood takes no role map."""
    key = _key(key, path)
    mood = key.split(" / ", 1)[0]
    if mood in COMPUTED_MOODS:
        raise CatalogueError(f"{path}.{key}", f"the {mood} mood is computed from the sun and takes no role map")
    return key


# --- Defaults ------------------------------------------------------------------


@dataclass(slots=True)
class AdaptiveSettings:
    """Where PAL reads its sun position and brightness/Kelvin bounds.

    `area_helpers` values carry a `{slug}` placeholder. `helper_slug_aliases`
    maps an area id onto the slug its helpers use.
    """

    sun_position_entity: str
    area_helpers: dict[str, str]
    global_helpers: dict[str, str]
    fallback: dict[str, int]
    sun_position_default: float | int = 0
    helper_slug_aliases: dict[str, str] = field(default_factory=dict)

    BOUNDS = ("min_brightness", "max_brightness", "min_kelvin", "max_kelvin")
    FIELDS = ("sun_position_entity", "sun_position_default", "area_helpers", "global_helpers", "fallback", "helper_slug_aliases")

    @classmethod
    def from_dict(cls, raw: Any, path: str) -> AdaptiveSettings:
        raw = _mapping(raw, path)
        _no_extra(raw, cls.FIELDS, path)
        for required in ("sun_position_entity", "area_helpers", "global_helpers", "fallback"):
            if required not in raw:
                raise CatalogueError(path, f"missing {required}")

        def bounds_map(name: str, check: Any) -> dict[str, Any]:
            value = dict(_mapping(raw[name], f"{path}.{name}"))
            _no_extra(value, cls.BOUNDS, f"{path}.{name}")
            missing = [b for b in cls.BOUNDS if b not in value]
            if missing:
                raise CatalogueError(f"{path}.{name}", f"missing {', '.join(missing)}")
            return {b: check(value[b], f"{path}.{name}.{b}") for b in cls.BOUNDS}

        def area_helper(value: Any, p: str) -> str:
            value = _str(value, p)
            if "{slug}" not in value:
                raise CatalogueError(p, "needs a {slug} placeholder")
            return value

        def entity(value: Any, p: str) -> str:
            value = _str(value, p)
            if not _ENTITY_ID.match(value):
                raise CatalogueError(p, f"{value!r} is not an entity id")
            return value

        aliases = dict(_mapping(raw.get("helper_slug_aliases", {}), f"{path}.helper_slug_aliases"))
        for area, slug in aliases.items():
            _str(slug, f"{path}.helper_slug_aliases.{area}")
        return cls(
            sun_position_entity=entity(raw["sun_position_entity"], f"{path}.sun_position_entity"),
            sun_position_default=_number(raw.get("sun_position_default", 0), f"{path}.sun_position_default", -1, 1),
            area_helpers=bounds_map("area_helpers", area_helper),
            global_helpers=bounds_map("global_helpers", entity),
            fallback=bounds_map("fallback", lambda v, p: _int(v, p, 0, 10000)),
            helper_slug_aliases=aliases,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "sun_position_entity": self.sun_position_entity,
            "sun_position_default": self.sun_position_default,
            "area_helpers": dict(self.area_helpers),
            "global_helpers": dict(self.global_helpers),
            "fallback": dict(self.fallback),
            "helper_slug_aliases": dict(self.helper_slug_aliases),
        }


@dataclass(slots=True)
class LutSettings:
    """SK6812 LUT calibration: green gain on the linear residual and the device gamma."""

    green_gain: float = DEFAULT_GREEN_GAIN
    gamma: float = DEFAULT_GAMMA

    FIELDS = ("green_gain", "gamma")

    @classmethod
    def from_dict(cls, raw: Any, path: str) -> LutSettings:
        raw = _mapping(raw, path)
        _no_extra(raw, cls.FIELDS, path)
        return cls(
            green_gain=_number(raw.get("green_gain", DEFAULT_GREEN_GAIN), f"{path}.green_gain", 0.01, 10),
            gamma=_number(raw.get("gamma", DEFAULT_GAMMA), f"{path}.gamma", 0.1, 10),
        )

    def to_dict(self) -> dict[str, Any]:
        return {"green_gain": self.green_gain, "gamma": self.gamma}


def _entity(value: Any, path: str) -> str:
    value = _str(value, path)
    if not _ENTITY_ID.match(value):
        raise CatalogueError(path, f"{value!r} is not an entity id")
    return value


def _entity_template(value: Any, path: str) -> str:
    value = _str(value, path)
    if "{slug}" not in value or not _ENTITY_ID.match(value.replace("{slug}", "x")):
        raise CatalogueError(path, f"{value!r} is not an entity id with a {{slug}} placeholder")
    return value


def _str_map(value: Any, path: str) -> dict[str, str]:
    out = dict(_mapping(value, path))
    for key, item in out.items():
        _str(item, f"{path}.{key}")
    return out


def _list_of(value: Any, path: str, check: Any) -> list[Any]:
    if not isinstance(value, list):
        raise CatalogueError(path, "expected a list")
    return [check(item, f"{path}[{i}]") for i, item in enumerate(value)]


BOUND_ROW = ("bri_min", "bri_max", "k_min", "k_max")


def _bound_row(value: Any, path: str) -> dict[str, int]:
    value = _mapping(value, path)
    _no_extra(value, BOUND_ROW, path)
    missing = [k for k in BOUND_ROW if k not in value]
    if missing:
        raise CatalogueError(path, f"missing {', '.join(missing)}")
    return {k: _int(value[k], f"{path}.{k}", 0, 10000) for k in BOUND_ROW}


@dataclass(slots=True)
class AreaSettings:
    """House facts the painters need about areas.

    - `tracker` is the per-area tracker helper, with a `{slug}` placeholder
      that `tracker_slug_aliases` fills.
    - `groups` are the Magic Areas light groups, with a `{slug}` placeholder
      that `group_slug_aliases` fills. `group_prefix` marks any MA group id.
    - `extra_excludes` add an entity to an area's exclude list unless a sensor
      reads a given state.
    - `muted_suppress` rules darken every pool member except `keep` for one
      area, mood and scene, unless `bypass` is on.
    - `sleep_scene_areas` paint Adaptive:Sleep as a scene instead of the
      nightlight case.
    - `preset_bounds` are the Adaptive bound overrides per scene, with
      per-area rows in `area_preset_bounds`. A scene with no row paints at
      the helpers' bounds.
    """

    tracker: str
    groups: dict[str, str]
    group_prefix: str
    tracker_slug_aliases: dict[str, str] = field(default_factory=dict)
    group_slug_aliases: dict[str, str] = field(default_factory=dict)
    extra_excludes: list[dict[str, str]] = field(default_factory=list)
    muted_suppress: list[dict[str, Any]] = field(default_factory=list)
    sleep_scene_areas: list[str] = field(default_factory=list)
    preset_bounds: dict[str, dict[str, int]] = field(default_factory=dict)
    area_preset_bounds: dict[str, dict[str, dict[str, int]]] = field(default_factory=dict)

    GROUPS = ("all_lights", "overhead_lights", "accent_lights")
    FIELDS = (
        "tracker",
        "tracker_slug_aliases",
        "groups",
        "group_slug_aliases",
        "group_prefix",
        "extra_excludes",
        "muted_suppress",
        "sleep_scene_areas",
        "preset_bounds",
        "area_preset_bounds",
    )

    @classmethod
    def from_dict(cls, raw: Any, path: str) -> AreaSettings:
        raw = _mapping(raw, path)
        _no_extra(raw, cls.FIELDS, path)
        for required in ("tracker", "groups", "group_prefix"):
            if required not in raw:
                raise CatalogueError(path, f"missing {required}")
        groups = dict(_mapping(raw["groups"], f"{path}.groups"))
        _no_extra(groups, cls.GROUPS, f"{path}.groups")
        missing = [g for g in cls.GROUPS if g not in groups]
        if missing:
            raise CatalogueError(f"{path}.groups", f"missing {', '.join(missing)}")

        def exclude(value: Any, p: str) -> dict[str, str]:
            value = _mapping(value, p)
            keys = ("area", "entity", "unless_entity", "unless_state")
            _no_extra(value, keys, p)
            if any(k not in value for k in keys):
                raise CatalogueError(p, f"needs {', '.join(keys)}")
            return {
                "area": _str(value["area"], f"{p}.area"),
                "entity": _entity(value["entity"], f"{p}.entity"),
                "unless_entity": _entity(value["unless_entity"], f"{p}.unless_entity"),
                "unless_state": _str(value["unless_state"], f"{p}.unless_state"),
            }

        def muted(value: Any, p: str) -> dict[str, Any]:
            value = _mapping(value, p)
            keys = ("area", "mood", "preset", "keep", "bypass")
            _no_extra(value, keys, p)
            if any(k not in value for k in keys):
                raise CatalogueError(p, f"needs {', '.join(keys)}")
            return {
                "area": _str(value["area"], f"{p}.area"),
                "mood": _str(value["mood"], f"{p}.mood"),
                "preset": _str(value["preset"], f"{p}.preset"),
                "keep": _list_of(value["keep"], f"{p}.keep", _entity),
                "bypass": _entity(value["bypass"], f"{p}.bypass"),
            }

        area_rows = {}
        for area, rows in _mapping(raw.get("area_preset_bounds", {}), f"{path}.area_preset_bounds").items():
            p = f"{path}.area_preset_bounds.{area}"
            area_rows[area] = {scene: _bound_row(row, f"{p}.{scene}") for scene, row in _mapping(rows, p).items()}
        return cls(
            tracker=_entity_template(raw["tracker"], f"{path}.tracker"),
            groups={g: _entity_template(groups[g], f"{path}.groups.{g}") for g in cls.GROUPS},
            group_prefix=_str(raw["group_prefix"], f"{path}.group_prefix"),
            tracker_slug_aliases=_str_map(raw.get("tracker_slug_aliases", {}), f"{path}.tracker_slug_aliases"),
            group_slug_aliases=_str_map(raw.get("group_slug_aliases", {}), f"{path}.group_slug_aliases"),
            extra_excludes=_list_of(raw.get("extra_excludes", []), f"{path}.extra_excludes", exclude),
            muted_suppress=_list_of(raw.get("muted_suppress", []), f"{path}.muted_suppress", muted),
            sleep_scene_areas=_list_of(raw.get("sleep_scene_areas", []), f"{path}.sleep_scene_areas", _str),
            preset_bounds={
                scene: _bound_row(row, f"{path}.preset_bounds.{scene}")
                for scene, row in _mapping(raw.get("preset_bounds", {}), f"{path}.preset_bounds").items()
            },
            area_preset_bounds=area_rows,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "tracker": self.tracker,
            "tracker_slug_aliases": dict(self.tracker_slug_aliases),
            "groups": dict(self.groups),
            "group_slug_aliases": dict(self.group_slug_aliases),
            "group_prefix": self.group_prefix,
            "extra_excludes": [dict(r) for r in self.extra_excludes],
            "muted_suppress": [{**r, "keep": list(r["keep"])} for r in self.muted_suppress],
            "sleep_scene_areas": list(self.sleep_scene_areas),
            "preset_bounds": {k: dict(v) for k, v in self.preset_bounds.items()},
            "area_preset_bounds": {a: {k: dict(v) for k, v in rows.items()} for a, rows in self.area_preset_bounds.items()},
        }


@dataclass(slots=True)
class PipelineSettings:
    """Helper ids the painters read and write, and where each sub-step is sent.

    `scripts` maps a pipeline step to the service that runs it, written as
    `<domain>.<service>`. A `script.*` route keeps the live script name, so a
    shim or the original script answers; any other route calls that service.
    """

    helpers: dict[str, str]
    scripts: dict[str, str]
    verify_logger: str
    decision_log_size: int = 50

    HELPERS = ("external_preset_change", "ha_preset_requests", "exact_preset_active", "dynamic_scenes", "dynamic_interval")
    SCRIPTS = (
        "paint_adaptive_lighting",
        "apply_scene_preset_body",
        "apply_wled_area",
        "wled_exact_preset_release",
        "start_dynamic_scene_async",
    )
    FIELDS = ("helpers", "scripts", "verify_logger", "decision_log_size")

    # Routes a stored catalogue or an older export may still carry. They are dropped on load.

    RETIRED_SCRIPTS = ("paint_area_matter_adaptive",)

    @classmethod
    def from_dict(cls, raw: Any, path: str) -> PipelineSettings:
        raw = _mapping(raw, path)
        _no_extra(raw, cls.FIELDS, path)
        for required in ("helpers", "scripts", "verify_logger"):
            if required not in raw:
                raise CatalogueError(path, f"missing {required}")

        def table(name: str, keys: tuple[str, ...]) -> dict[str, str]:
            value = {k: v for k, v in _mapping(raw[name], f"{path}.{name}").items() if name != "scripts" or k not in cls.RETIRED_SCRIPTS}
            _no_extra(value, keys, f"{path}.{name}")
            missing = [k for k in keys if k not in value]
            if missing:
                raise CatalogueError(f"{path}.{name}", f"missing {', '.join(missing)}")
            return {k: _entity(value[k], f"{path}.{name}.{k}") for k in keys}

        return cls(
            helpers=table("helpers", cls.HELPERS),
            scripts=table("scripts", cls.SCRIPTS),
            verify_logger=_str(raw["verify_logger"], f"{path}.verify_logger"),
            decision_log_size=_int(raw.get("decision_log_size", 50), f"{path}.decision_log_size", 1, 1000),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "helpers": dict(self.helpers),
            "scripts": dict(self.scripts),
            "verify_logger": self.verify_logger,
            "decision_log_size": self.decision_log_size,
        }


def _bool(value: Any, path: str) -> bool:
    if not isinstance(value, bool):
        raise CatalogueError(path, "expected true or false")
    return value


@dataclass(slots=True)
class SleepSettings:
    """How the integration treats an area whose active scene is Adaptive:Sleep.

    - `keep_dark_lights_dark_on_entry`: a paint that moves a lit area into
      Sleep leaves its dark lights dark.
    - `enforce_baseline_on_turn_on`: a painted light that goes off to on while
      its area sits on Sleep, and that the integration did not paint, is
      turned on again at its Sleep baseline.
    - `mood_helper` and `scene_helper` name an area's helpers, with a `{slug}`
      placeholder that `helper_slug_aliases` fills from the area id.
    - `startup_grace` is how long, in seconds after Home Assistant starts,
      the baseline leaves turn-ons alone, so restored states are not re-issued.
    """

    keep_dark_lights_dark_on_entry: bool = True
    enforce_baseline_on_turn_on: bool = True
    startup_grace: int = 30
    mood_helper: str = ""
    scene_helper: str = ""
    helper_slug_aliases: dict[str, str] = field(default_factory=dict)

    FIELDS = (
        "keep_dark_lights_dark_on_entry",
        "enforce_baseline_on_turn_on",
        "startup_grace",
        "mood_helper",
        "scene_helper",
        "helper_slug_aliases",
    )

    # Named the lights the baseline covered before 0.11.0; read and dropped.

    RETIRED = ("lights",)

    @classmethod
    def from_dict(cls, raw: Any, path: str) -> SleepSettings:
        raw = {k: v for k, v in _mapping(raw, path).items() if k not in cls.RETIRED}
        _no_extra(raw, cls.FIELDS, path)
        helpers = {}
        for name in ("mood_helper", "scene_helper"):
            helpers[name] = _entity_template(raw[name], f"{path}.{name}") if raw.get(name) else ""
        return cls(
            keep_dark_lights_dark_on_entry=_bool(raw.get("keep_dark_lights_dark_on_entry", True), f"{path}.keep_dark_lights_dark_on_entry"),
            enforce_baseline_on_turn_on=_bool(raw.get("enforce_baseline_on_turn_on", True), f"{path}.enforce_baseline_on_turn_on"),
            startup_grace=_int(raw.get("startup_grace", 30), f"{path}.startup_grace", 0, 600),
            helper_slug_aliases=_str_map(raw.get("helper_slug_aliases", {}), f"{path}.helper_slug_aliases"),
            **helpers,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "keep_dark_lights_dark_on_entry": self.keep_dark_lights_dark_on_entry,
            "enforce_baseline_on_turn_on": self.enforce_baseline_on_turn_on,
            "startup_grace": self.startup_grace,
            "mood_helper": self.mood_helper,
            "scene_helper": self.scene_helper,
            "helper_slug_aliases": dict(self.helper_slug_aliases),
        }

    def helper(self, name: str, area: str) -> str:
        """An area's mood or scene helper, or '' when none is configured."""
        template = getattr(self, f"{name}_helper")
        return template.format(slug=self.helper_slug_aliases.get(area, area)) if template else ""


def _placeholder(value: Any, path: str, name: str) -> str:
    value = _str(value, path)
    if f"{{{name}}}" not in value or not _ENTITY_ID.match(value.replace(f"{{{name}}}", "x")):
        raise CatalogueError(path, f"{value!r} is not an entity id with a {{{name}}} placeholder")
    return value


def _fields(raw: Mapping[str, Any], names: tuple[str, ...], path: str) -> None:
    _no_extra(raw, names, path)
    missing = [k for k in names if k not in raw]
    if missing:
        raise CatalogueError(path, f"missing {', '.join(missing)}")


@dataclass(slots=True)
class AreaStateSettings:
    """House facts for the mood and scene helpers, the randomizer and the scene browser.

    - `areas` maps an area name to its mood and scene selects and the keep_off
      and keep_on booleans a user pick clears.
    - `blank_option` is the scene option the options manager writes while it
      repopulates; each handshake wait gives up after `handshake_timeout`.
    - `keep_on_pattern` and `tracker` derive an area's tracker from its
      keep_on boolean through the `{slug}` placeholder.
    - `routes` name the services the area state steps call each other through.
    - `randomizer` holds the mood order, neutral moods, perceived-brightness
      map and the time-fit settings. Its `seasonal` map only names the helper
      behind each season under `helpers` and `mirror`; the mood record says
      which moods are seasonal. Its `sun_sensor` serves a catalogue with no
      `adaptive` record.
    - `browser` holds the scene browser area toggles, the per-surface helper
      templates, the randomize targets and the presence behind each toggle.
    """

    areas: dict[str, dict[str, Any]]
    blank_option: str
    handshake_timeout: int
    keep_on_pattern: str
    tracker: str
    tracker_fresh_seconds: int
    default_suffix: str
    routes: dict[str, str]
    randomizer: dict[str, Any]
    browser: dict[str, Any]

    FIELDS = (
        "areas",
        "blank_option",
        "handshake_timeout",
        "keep_on_pattern",
        "tracker",
        "tracker_fresh_seconds",
        "default_suffix",
        "routes",
        "randomizer",
        "browser",
    )
    ROUTES = ("set_area_mood_scene", "randomize_area_scene", "scene_browser_apply")
    RANDOMIZER = ("base_moods", "seasonal", "neutral_moods", "pn", "fit", "sun_sensor", "tolerance", "min_pool")
    BROWSER = ("areas", "popup", "target", "default_view", "randomize_targets", "occupied")

    @classmethod
    def from_dict(cls, raw: Any, path: str) -> AreaStateSettings:
        raw = _mapping(raw, path)
        _fields(raw, cls.FIELDS, path)

        def area(value: Any, at: str) -> dict[str, Any]:
            value = _mapping(value, at)
            _fields(value, ("mood", "scene", "keep_off", "keep_on"), at)
            return {
                "mood": _entity(value["mood"], f"{at}.mood"),
                "scene": _entity(value["scene"], f"{at}.scene"),
                "keep_off": _list_of(value["keep_off"], f"{at}.keep_off", _entity),
                "keep_on": _list_of(value["keep_on"], f"{at}.keep_on", _entity),
            }

        routes = dict(_mapping(raw["routes"], f"{path}.routes"))
        _fields(routes, cls.ROUTES, f"{path}.routes")
        rand = dict(_mapping(raw["randomizer"], f"{path}.randomizer"))
        _fields(rand, cls.RANDOMIZER, f"{path}.randomizer")
        fit = dict(_mapping(rand["fit"], f"{path}.randomizer.fit"))
        _fields(fit, ("lo", "hi"), f"{path}.randomizer.fit")
        browser = dict(_mapping(raw["browser"], f"{path}.browser"))
        _fields(browser, cls.BROWSER, f"{path}.browser")

        def toggle(value: Any, at: str) -> dict[str, str]:
            value = _mapping(value, at)
            _fields(value, ("toggle", "area_name"), at)
            return {"toggle": _entity(value["toggle"], f"{at}.toggle"), "area_name": _str(value["area_name"], f"{at}.area_name")}

        def occupied(value: Any, at: str) -> dict[str, Any]:
            value = _mapping(value, at)
            _fields(value, ("toggle", "presence"), at)
            return {"toggle": _entity(value["toggle"], f"{at}.toggle"), "presence": _list_of(value["presence"], f"{at}.presence", _entity)}

        return cls(
            areas={_key(k, f"{path}.areas"): area(v, f"{path}.areas.{k}") for k, v in _mapping(raw["areas"], f"{path}.areas").items()},
            blank_option=_str(raw["blank_option"], f"{path}.blank_option"),
            handshake_timeout=_int(raw["handshake_timeout"], f"{path}.handshake_timeout", 0, 3600),
            keep_on_pattern=_placeholder(raw["keep_on_pattern"], f"{path}.keep_on_pattern", "slug"),
            tracker=_placeholder(raw["tracker"], f"{path}.tracker", "slug"),
            tracker_fresh_seconds=_int(raw["tracker_fresh_seconds"], f"{path}.tracker_fresh_seconds", 0, 3600),
            default_suffix=_str(raw["default_suffix"], f"{path}.default_suffix"),
            routes={k: _entity(routes[k], f"{path}.routes.{k}") for k in cls.ROUTES},
            randomizer={
                "base_moods": _list_of(rand["base_moods"], f"{path}.randomizer.base_moods", _str),
                "seasonal": {k: _entity(v, f"{path}.randomizer.seasonal.{k}") for k, v in _mapping(rand["seasonal"], f"{path}.randomizer.seasonal").items()},
                "neutral_moods": _list_of(rand["neutral_moods"], f"{path}.randomizer.neutral_moods", _str),
                "pn": {k: _int(v, f"{path}.randomizer.pn.{k}", 0, 100) for k, v in _mapping(rand["pn"], f"{path}.randomizer.pn").items()},
                "fit": {k: _int(fit[k], f"{path}.randomizer.fit.{k}", 0, 100) for k in ("lo", "hi")},
                "sun_sensor": _entity(rand["sun_sensor"], f"{path}.randomizer.sun_sensor"),
                "tolerance": _int(rand["tolerance"], f"{path}.randomizer.tolerance", 1, 100),
                "min_pool": _int(rand["min_pool"], f"{path}.randomizer.min_pool", 1, 1000),
            },
            browser={
                "areas": _list_of(browser["areas"], f"{path}.browser.areas", toggle),
                "popup": _placeholder(browser["popup"], f"{path}.browser.popup", "view"),
                "target": _placeholder(browser["target"], f"{path}.browser.target", "view"),
                "default_view": _str(browser["default_view"], f"{path}.browser.default_view"),
                "randomize_targets": {
                    k: _entity(v, f"{path}.browser.randomize_targets.{k}")
                    for k, v in _mapping(browser["randomize_targets"], f"{path}.browser.randomize_targets").items()
                },
                "occupied": _list_of(browser["occupied"], f"{path}.browser.occupied", occupied),
            },
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "areas": {k: {**v, "keep_off": list(v["keep_off"]), "keep_on": list(v["keep_on"])} for k, v in self.areas.items()},
            "blank_option": self.blank_option,
            "handshake_timeout": self.handshake_timeout,
            "keep_on_pattern": self.keep_on_pattern,
            "tracker": self.tracker,
            "tracker_fresh_seconds": self.tracker_fresh_seconds,
            "default_suffix": self.default_suffix,
            "routes": dict(self.routes),
            "randomizer": {
                **self.randomizer,
                "base_moods": list(self.randomizer["base_moods"]),
                "seasonal": dict(self.randomizer["seasonal"]),
                "neutral_moods": list(self.randomizer["neutral_moods"]),
                "pn": dict(self.randomizer["pn"]),
                "fit": dict(self.randomizer["fit"]),
            },
            "browser": {
                **self.browser,
                "areas": [dict(r) for r in self.browser["areas"]],
                "randomize_targets": dict(self.browser["randomize_targets"]),
                "occupied": [{"toggle": r["toggle"], "presence": list(r["presence"])} for r in self.browser["occupied"]],
            },
        }


@dataclass(slots=True)
class StateSettings:
    """Where per-area state lives and how long overrides last.

    - `backend`: `helpers` reads and writes the house helpers, `mirror` keeps
      the integration's entities and the helpers in step, `entities` uses the
      integration's entities alone and runs the jobs in `state.jobs`.
    - A keep override ends `keep_expiry_minutes` after it was set, and after
      its zone has been vacant for the vacancy minutes.
    - A mood picked without a scene waits `scene_pick_timeout` seconds for a
      scene, then takes the mood's first scene.
    - `adopt_bare_turn_on`: a dark light switched on with no level or colour
      comes up as its area's scene expects.
    """

    backend: str = BACKEND_ENTITIES
    keep_expiry_minutes: int = 180
    keep_off_vacancy_minutes: int = 3
    keep_on_vacancy_minutes: int = 15
    scene_pick_timeout: int = 120
    adopt_bare_turn_on: bool = False

    FIELDS = ("backend", "keep_expiry_minutes", "keep_off_vacancy_minutes", "keep_on_vacancy_minutes", "scene_pick_timeout", "adopt_bare_turn_on")

    @classmethod
    def from_dict(cls, raw: Any, path: str) -> StateSettings:
        raw = _mapping(raw, path)
        _no_extra(raw, cls.FIELDS, path)
        backend = raw.get("backend", BACKEND_ENTITIES)
        if backend not in BACKENDS:
            raise CatalogueError(f"{path}.backend", f"expected one of {', '.join(BACKENDS)}, got {backend!r}")
        return cls(
            backend=backend,
            keep_expiry_minutes=_int(raw.get("keep_expiry_minutes", 180), f"{path}.keep_expiry_minutes", 1, 10080),
            keep_off_vacancy_minutes=_int(raw.get("keep_off_vacancy_minutes", 3), f"{path}.keep_off_vacancy_minutes", 1, 1440),
            keep_on_vacancy_minutes=_int(raw.get("keep_on_vacancy_minutes", 15), f"{path}.keep_on_vacancy_minutes", 1, 1440),
            scene_pick_timeout=_int(raw.get("scene_pick_timeout", 120), f"{path}.scene_pick_timeout", 1, 3600),
            adopt_bare_turn_on=_bool(raw.get("adopt_bare_turn_on", False), f"{path}.adopt_bare_turn_on"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "keep_expiry_minutes": self.keep_expiry_minutes,
            "keep_off_vacancy_minutes": self.keep_off_vacancy_minutes,
            "keep_on_vacancy_minutes": self.keep_on_vacancy_minutes,
            "scene_pick_timeout": self.scene_pick_timeout,
            "adopt_bare_turn_on": self.adopt_bare_turn_on,
        }


@dataclass(slots=True)
class Defaults:
    """Catalogue-wide settings: default WLED roles, PAL sources, LUT constants and house facts.

    `wled_roles` names all three roles. Only a catalogue that never had a
    default role map, such as a fresh store, holds it empty.
    """

    wled_roles: RoleSet = field(default_factory=RoleSet)
    adaptive: AdaptiveSettings | None = None
    lut: LutSettings = field(default_factory=LutSettings)
    areas: AreaSettings | None = None
    pipeline: PipelineSettings | None = None
    sleep: SleepSettings | None = None
    area_state: AreaStateSettings | None = None
    state: StateSettings | None = None

    FIELDS = ("wled_roles", "adaptive", "lut", "areas", "pipeline", "sleep", "area_state", "state")

    # Held the house image mode and wave style before 0.10.0; read and dropped.

    RETIRED = ("panel",)

    @property
    def sleep_or_default(self) -> SleepSettings:
        return self.sleep if self.sleep is not None else SleepSettings()

    @property
    def sun_entity(self) -> str:
        """The one sun position sensor the painters and the randomizer read, or ''."""
        if self.adaptive is not None:
            return self.adaptive.sun_position_entity
        return self.area_state.randomizer["sun_sensor"] if self.area_state is not None else ""

    @property
    def state_or_default(self) -> StateSettings:
        return self.state if self.state is not None else StateSettings()

    @classmethod
    def from_dict(cls, raw: Any, path: str) -> Defaults:
        raw = {k: v for k, v in _mapping(raw, path).items() if k not in cls.RETIRED}
        _no_extra(raw, cls.FIELDS, path)
        return cls(
            wled_roles=DefaultRoles.from_dict(raw["wled_roles"], f"{path}.wled_roles") if raw.get("wled_roles") not in (None, {}) else RoleSet(),
            adaptive=None if raw.get("adaptive") is None else AdaptiveSettings.from_dict(raw["adaptive"], f"{path}.adaptive"),
            lut=LutSettings.from_dict(raw.get("lut", {}), f"{path}.lut"),
            areas=None if raw.get("areas") is None else AreaSettings.from_dict(raw["areas"], f"{path}.areas"),
            pipeline=None if raw.get("pipeline") is None else PipelineSettings.from_dict(raw["pipeline"], f"{path}.pipeline"),
            sleep=None if raw.get("sleep") is None else SleepSettings.from_dict(raw["sleep"], f"{path}.sleep"),
            area_state=None if raw.get("area_state") is None else AreaStateSettings.from_dict(raw["area_state"], f"{path}.area_state"),
            state=None if raw.get("state") is None else StateSettings.from_dict(raw["state"], f"{path}.state"),
        )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"wled_roles": self.wled_roles.to_dict()}
        if self.adaptive is not None:
            out["adaptive"] = self.adaptive.to_dict()
        out["lut"] = self.lut.to_dict()
        if self.areas is not None:
            out["areas"] = self.areas.to_dict()
        if self.pipeline is not None:
            out["pipeline"] = self.pipeline.to_dict()
        if self.sleep is not None:
            out["sleep"] = self.sleep.to_dict()
        if self.area_state is not None:
            out["area_state"] = self.area_state.to_dict()
        if self.state is not None:
            out["state"] = self.state.to_dict()
        return out


# --- Lighting areas --------------------------------------------------------------

BOUND_KEYS = AdaptiveSettings.BOUNDS
_AREA_KEY = re.compile(r"^[a-z0-9_]+$")


def _area_key(value: Any, path: str) -> str:
    value = _str(value, path)
    if not _AREA_KEY.match(value):
        raise CatalogueError(path, f"{value!r} is not a key of lower-case letters, digits and underscores")
    return value


@dataclass(slots=True)
class LightingArea:
    """One lighting area: a scene domain with one mood and scene, over one or more HA areas.

    Each HA area in `ha_areas` is a zone with its own lighting state, keep
    overrides and Adaptive bounds. `presence` and `lux` name each zone's
    sources. `lux_threshold` is the starting value of the area's threshold.
    `sleep` offers the Sleep scene under the Adaptive mood.

    `legacy` names the house helpers that held this state before. The
    `helpers` backend ignores it and keeps its templates; `mirror` keeps
    these helpers in step; the migration tools read them.
    """

    name: str
    ha_areas: list[str]
    presence: dict[str, list[str]] = field(default_factory=dict)
    lux: dict[str, str] = field(default_factory=dict)
    lux_threshold: float | int = 0
    sleep: bool = True
    legacy: dict[str, Any] = field(default_factory=dict)

    FIELDS = ("name", "ha_areas", "presence", "lux", "lux_threshold", "sleep", "legacy")
    LEGACY_SINGLE = ("mood", "scene", "lux_threshold", "pre_sleep")
    LEGACY_ZONED = ("trackers", "keep_on", "keep_off")
    LEGACY = (*LEGACY_SINGLE, *LEGACY_ZONED, "bounds")

    @classmethod
    def from_dict(cls, raw: Any, path: str) -> LightingArea:
        raw = _mapping(raw, path)
        _no_extra(raw, cls.FIELDS, path)
        for required in ("name", "ha_areas"):
            if required not in raw:
                raise CatalogueError(path, f"missing {required}")
        zones = _list_of(raw["ha_areas"], f"{path}.ha_areas", _area_key)
        if not zones:
            raise CatalogueError(f"{path}.ha_areas", "needs at least one area")
        if len(set(zones)) != len(zones):
            raise CatalogueError(f"{path}.ha_areas", "lists an area twice")

        def zoned(name: str, value: Any, check: Any) -> dict[str, Any]:
            value = dict(_mapping(value, f"{path}.{name}"))
            stray = [z for z in value if z not in zones]
            if stray:
                raise CatalogueError(f"{path}.{name}", f"names {', '.join(stray)}, which is not in ha_areas")
            return {z: check(value[z], f"{path}.{name}.{z}") for z in zones if z in value}

        legacy = dict(_mapping(raw.get("legacy", {}), f"{path}.legacy"))
        _no_extra(legacy, cls.LEGACY, f"{path}.legacy")
        at = f"{path}.legacy"
        checked: dict[str, Any] = {k: _entity(legacy[k], f"{at}.{k}") for k in cls.LEGACY_SINGLE if legacy.get(k)}
        for name in cls.LEGACY_ZONED:
            if name in legacy:
                checked[name] = zoned(f"legacy.{name}", legacy[name], _entity)

        def bounds(value: Any, p: str) -> dict[str, str]:
            value = dict(_mapping(value, p))
            _no_extra(value, BOUND_KEYS, p)
            return {k: _entity(value[k], f"{p}.{k}") for k in BOUND_KEYS if k in value}

        if "bounds" in legacy:
            checked["bounds"] = zoned("legacy.bounds", legacy["bounds"], bounds)
        return cls(
            name=_str(raw["name"], f"{path}.name"),
            ha_areas=zones,
            presence=zoned("presence", raw.get("presence", {}), lambda v, p: _list_of(v, p, _entity)),
            lux=zoned("lux", raw.get("lux", {}), _entity),
            lux_threshold=_number(raw.get("lux_threshold", 0), f"{path}.lux_threshold", 0, 100000),
            sleep=_bool(raw.get("sleep", True), f"{path}.sleep"),
            legacy=checked,
        )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name, "ha_areas": list(self.ha_areas)}
        if self.presence:
            out["presence"] = {z: list(v) for z, v in self.presence.items()}
        if self.lux:
            out["lux"] = dict(self.lux)
        out["lux_threshold"] = self.lux_threshold
        out["sleep"] = self.sleep
        if self.legacy:
            legacy: dict[str, Any] = {k: self.legacy[k] for k in self.LEGACY_SINGLE if k in self.legacy}
            for name in self.LEGACY_ZONED:
                if name in self.legacy:
                    legacy[name] = dict(self.legacy[name])
            if "bounds" in self.legacy:
                legacy["bounds"] = {z: dict(v) for z, v in self.legacy["bounds"].items()}
            out["legacy"] = legacy
        return out


def check_areas(areas: Mapping[str, LightingArea]) -> None:
    """Each HA area belongs to one lighting area, and no area key names another area's zone."""
    owner: dict[str, str] = {}
    for key, area in areas.items():
        for zone in area.ha_areas:
            if zone in owner:
                raise CatalogueError(f"{SECTION_AREAS}.{key}.ha_areas", f"{zone} already belongs to {owner[zone]}")
            owner[zone] = key
    for key in areas:
        if key in owner and owner[key] != key:
            raise CatalogueError(f"{SECTION_AREAS}.{key}", f"the key names an area of {owner[key]}")


# --- Playlists -------------------------------------------------------------------

# The randomizer modes a playlist can stand in for, so a button that asks for
# the mode plays the playlist.

PLAYLIST_MODES = ("time_fit", "colorful")

# How the odds spread: over every scene alike, or over moods first.

SPREAD_SCENES = "scenes"
SPREAD_MOODS = "moods"
SPREADS = (SPREAD_SCENES, SPREAD_MOODS)
MAX_WEIGHT = 100


@dataclass(frozen=True, slots=True)
class PlaylistEntry:
    """One mood or scene of a playlist: its weight and when it may play.

    `dates` is a yearly MM-DD window, both days included. `hours` is a daily
    HH:MM window; its end is excluded and it may cross midnight.
    """

    weight: float = 1
    dates: dict[str, str] | None = None
    hours: dict[str, str] | None = None

    FIELDS = ("weight", "dates", "hours")

    @classmethod
    def from_dict(cls, raw: Any, path: str) -> PlaylistEntry:
        raw = _mapping(raw, path)
        _no_extra(raw, cls.FIELDS, path)
        dates, hours = raw.get("dates"), raw.get("hours")
        if hours is not None:
            hours = _window(hours, f"{path}.hours", _CLOCK, "HH:MM")
            if hours["start"] == hours["end"]:
                raise CatalogueError(f"{path}.hours", "start and end are the same time")
        return cls(
            weight=_number(raw.get("weight", 1), f"{path}.weight", 0, MAX_WEIGHT),
            dates=None if dates is None else _window(dates, f"{path}.dates", _MONTH_DAY, "MM-DD"),
            hours=hours,
        )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"weight": self.weight}
        if self.dates is not None:
            out["dates"] = dict(self.dates)
        if self.hours is not None:
            out["hours"] = dict(self.hours)
        return out


@dataclass(slots=True)
class Playlist:
    """A named mix of moods and scenes for the randomizer.

    - `moods`: moods whose scenes play. A seasonal mood plays while it is in
      season, unless its entry has `dates` of its own.
    - `scenes`: single scenes, keyed `<Mood> / <Scene>`. For a scene whose mood
      is in the mix the weight multiplies, and 0 leaves the scene out. Any
      other scene joins on its own.
    - `spread`: `scenes` gives every scene the same base odds, `moods` splits
      the odds over the moods first.
    - `brightness`: when set, only scenes near a target play. The target runs
      from `night` to `day` with the sun, and the window opens from
      `tolerance` until `min_pool` scenes fit.
    - `modes`: randomizer modes this playlist stands in for.
    """

    moods: dict[str, PlaylistEntry] = field(default_factory=dict)
    scenes: dict[str, PlaylistEntry] = field(default_factory=dict)
    icon: str | None = None
    spread: str = SPREAD_SCENES
    brightness: dict[str, int] | None = None
    modes: list[str] = field(default_factory=list)

    FIELDS = ("icon", "moods", "scenes", "spread", "brightness", "modes")
    BRIGHTNESS = {"night": (0, 100), "day": (0, 100), "tolerance": (1, 100), "min_pool": (1, 1000)}

    @classmethod
    def from_dict(cls, raw: Any, path: str) -> Playlist:
        raw = _mapping(raw, path)
        _no_extra(raw, cls.FIELDS, path)
        icon = raw.get("icon")
        if icon is not None:
            _str(icon, f"{path}.icon")
        spread = raw.get("spread", SPREAD_SCENES)
        if spread not in SPREADS:
            raise CatalogueError(f"{path}.spread", f"expected one of {', '.join(SPREADS)}, got {spread!r}")
        brightness = raw.get("brightness")
        if brightness is not None:
            brightness = _mapping(brightness, f"{path}.brightness")
            _fields(brightness, tuple(cls.BRIGHTNESS), f"{path}.brightness")
            brightness = {k: _int(brightness[k], f"{path}.brightness.{k}", lo, hi) for k, (lo, hi) in cls.BRIGHTNESS.items()}
        modes = _list_of(raw.get("modes", []), f"{path}.modes", _str)
        for mode in modes:
            if mode not in PLAYLIST_MODES or modes.count(mode) > 1:
                raise CatalogueError(f"{path}.modes", f"expected {' or '.join(PLAYLIST_MODES)}, each once, got {mode!r}")

        def entries(name: str, check: Any) -> dict[str, PlaylistEntry]:
            rows = _mapping(raw.get(name, {}), f"{path}.{name}")
            return {check(k, f"{path}.{name}"): PlaylistEntry.from_dict(v, f"{path}.{name}.{k}") for k, v in rows.items()}

        return cls(
            moods=entries("moods", _key),
            scenes=entries("scenes", _mood_scene),
            icon=icon,
            spread=spread,
            brightness=brightness,
            modes=modes,
        )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {} if self.icon is None else {"icon": self.icon}
        out["moods"] = {k: e.to_dict() for k, e in self.moods.items()}
        if self.scenes:
            out["scenes"] = {k: e.to_dict() for k, e in self.scenes.items()}
        out["spread"] = self.spread
        if self.brightness is not None:
            out["brightness"] = dict(self.brightness)
        if self.modes:
            out["modes"] = list(self.modes)
        return out


def _mood_scene(key: Any, path: str) -> str:
    mood, sep, scene = _str(key, path).partition(" / ")
    if not (mood and sep and scene):
        raise CatalogueError(path, f"expected '<Mood> / <Scene>', got {key!r}")
    return key


def check_playlists(playlists: Mapping[str, Playlist]) -> None:
    """One playlist per randomizer mode."""
    owner: dict[str, str] = {}
    for name, playlist in playlists.items():
        for mode in playlist.modes:
            if mode in owner:
                raise CatalogueError(f"{SECTION_PLAYLISTS}.{name}.modes", f"{owner[mode]} already stands in for {mode}")
            owner[mode] = name


# --- Whole catalogue -----------------------------------------------------------

RECORD_TYPES: dict[str, type] = {
    SECTION_MOODS: Mood,
    SECTION_SCENES: Scene,
    SECTION_WLED_ROLES: RoleSet,
    SECTION_AREAS: LightingArea,
    SECTION_PLAYLISTS: Playlist,
}

# Defaults behave as a section of named records.

DEFAULT_RECORD_TYPES: dict[str, Any] = {
    "wled_roles": DefaultRoles,
    "adaptive": AdaptiveSettings,
    "lut": LutSettings,
    "areas": AreaSettings,
    "pipeline": PipelineSettings,
    "sleep": SleepSettings,
    "area_state": AreaStateSettings,
    "state": StateSettings,
}


@dataclass(slots=True)
class Catalogue:
    """The whole catalogue. Dict order is display order."""

    moods: dict[str, Mood] = field(default_factory=dict)
    scenes: dict[str, Scene] = field(default_factory=dict)
    wled_roles: dict[str, RoleSet] = field(default_factory=dict)
    defaults: Defaults = field(default_factory=Defaults)
    areas: dict[str, LightingArea] = field(default_factory=dict)
    playlists: dict[str, Playlist] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: Any) -> Catalogue:
        raw = _mapping(raw or {}, "catalogue")
        _no_extra(raw, SECTIONS, "catalogue")
        return cls(
            moods=parse_section(SECTION_MOODS, raw.get(SECTION_MOODS, {})),
            scenes=parse_section(SECTION_SCENES, raw.get(SECTION_SCENES, {})),
            wled_roles=parse_section(SECTION_WLED_ROLES, raw.get(SECTION_WLED_ROLES, {})),
            defaults=Defaults.from_dict(raw.get(SECTION_DEFAULTS, {}), SECTION_DEFAULTS),
            areas=parse_section(SECTION_AREAS, raw.get(SECTION_AREAS, {})),
            playlists=parse_section(SECTION_PLAYLISTS, raw.get(SECTION_PLAYLISTS, {})),
        )

    def to_dict(self) -> dict[str, Any]:
        """Every section. Playlists stay out while there are none, so 0.9.0 can still read the store."""
        return {section: self.section_dict(section) for section in SECTIONS if section != SECTION_PLAYLISTS or self.playlists}

    def section_dict(self, section: str) -> dict[str, Any]:
        if section == SECTION_DEFAULTS:
            return self.defaults.to_dict()
        return {key: record.to_dict() for key, record in getattr(self, section).items()}


def _area_section_key(key: Any, path: str) -> str:
    return _area_key(key, f"{path}.{key}")


_KEY_CHECKS: dict[str, Any] = {SECTION_WLED_ROLES: role_key, SECTION_AREAS: _area_section_key}


def parse_section(section: str, raw: Any) -> dict[str, Any]:
    """Validate one keyed section: any but defaults."""
    raw = _mapping({} if raw is None else raw, section)
    record_type = RECORD_TYPES[section]
    check = _KEY_CHECKS.get(section, _key)
    records = {check(key, section): record_type.from_dict(value, f"{section}.{key}") for key, value in raw.items()}
    if section == SECTION_AREAS:
        check_areas(records)
    if section == SECTION_PLAYLISTS:
        check_playlists(records)
    return records


def parse_record(section: str, key: str, raw: Any) -> Any:
    """Validate one record of any section, defaults included."""
    if section == SECTION_DEFAULTS:
        if key not in DEFAULT_RECORD_TYPES:
            raise CatalogueError(section, f"unknown defaults record {key!r}")
        return DEFAULT_RECORD_TYPES[key].from_dict(raw, f"{section}.{key}")
    if section not in RECORD_TYPES:
        raise CatalogueError(section, "unknown section")
    check = _KEY_CHECKS.get(section, _key)
    return RECORD_TYPES[section].from_dict(raw, f"{section}.{check(key, section)}")


def computed_scenes(catalogue: Catalogue) -> list[str]:
    """Scenes the painters compute: those of computed moods and those with a bounds row."""
    names = [s for mood in COMPUTED_MOODS if mood in catalogue.moods for s in catalogue.moods[mood].scenes]
    if catalogue.defaults.areas is not None:
        names += [s for s in catalogue.defaults.areas.preset_bounds if s not in names]
    return names
