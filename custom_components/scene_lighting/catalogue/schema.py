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
    COMPUTED_MOODS,
    DOMAIN,
    MOOD_ADAPTIVE,
    ROLES,
    SCENE_DEFAULT,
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
MAX_ZOOM = 4


@dataclass(frozen=True, slots=True)
class ImageSetting:
    """How one scene's photo is cropped. No painter reads it.

    `focal` is the point of the photo that crops keep in view, each axis 0 to
    1. `thumb` frames the thumbnail closer: the middle of its crop, each axis
    0 to 1, and a zoom from 1 to `MAX_ZOOM` over the widest crop. Without it
    the thumbnail is the widest crop at `focal`. Both are stored only when
    set. A store from before 0.10.0 can still hold `mode` and `style`; they
    are read and dropped.
    """

    focal: tuple[float, float] = DEFAULT_FOCAL
    thumb: tuple[float, float, float] | None = None

    FIELDS = ("focal", "thumb")
    RETIRED = ("mode", "style")

    @classmethod
    def from_dict(cls, raw: Any, path: str) -> ImageSetting:
        raw = {k: v for k, v in _mapping(raw, path).items() if k not in cls.RETIRED}
        _no_extra(raw, cls.FIELDS, path)
        focal = raw.get("focal", list(DEFAULT_FOCAL))
        if not isinstance(focal, (list, tuple)) or len(focal) != 2:
            raise CatalogueError(f"{path}.focal", "expected [x, y]")
        x, y = (_number(v, f"{path}.focal[{i}]", 0, 1) for i, v in enumerate(focal))
        thumb = raw.get("thumb")
        if thumb is not None:
            if not isinstance(thumb, (list, tuple)) or len(thumb) != 3:
                raise CatalogueError(f"{path}.thumb", "expected [x, y, zoom]")
            thumb = (*(_number(v, f"{path}.thumb[{i}]", 0, 1) for i, v in enumerate(thumb[:2])), _number(thumb[2], f"{path}.thumb[2]", 1, MAX_ZOOM))
        return cls(focal=(x, y), thumb=thumb)

    @property
    def is_default(self) -> bool:
        return self == ImageSetting()

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {} if self.focal == DEFAULT_FOCAL else {"focal": list(self.focal)}
        return out if self.thumb is None else {**out, "thumb": list(self.thumb)}


@dataclass(slots=True)
class Scene:
    """A scene preset: the SP preset id, levels, palette and where it comes from.

    `source` is `scene_presets` for a scene from the Scene Presets (Hue)
    library and `custom` for a scene defined in this house. Only `custom`
    is stored; the default stays absent. `image` is stored only when it
    differs from the default. `level` is how bright the scene looks, 0 to
    100; a playlist that follows the sun picks by it, and estimates it for a
    scene that has none.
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
    level: int | None = None

    FIELDS = ("sp_preset_id", "bri", "warm", "lights", "rgb", "dominant", "effects", "source", "image", "level")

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
            level=None if raw.get("level") is None else _int(raw["level"], f"{path}.level", 0, 100),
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
        if self.level is not None:
            out["level"] = self.level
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
    """The sun position sensor, and the house limits Adaptive paints within.

    A lighting area's own limits, held as its number entities, win over these.
    """

    sun_position_entity: str
    limits: dict[str, int]
    sun_position_default: float | int = 0

    BOUNDS = ("min_brightness", "max_brightness", "min_kelvin", "max_kelvin")
    FIELDS = ("sun_position_entity", "sun_position_default", "limits")

    @classmethod
    def from_dict(cls, raw: Any, path: str) -> AdaptiveSettings:
        raw = _mapping(raw, path)
        _no_extra(raw, cls.FIELDS, path)
        for required in ("sun_position_entity", "limits"):
            if required not in raw:
                raise CatalogueError(path, f"missing {required}")
        limits = _mapping(raw["limits"], f"{path}.limits")
        _fields(limits, cls.BOUNDS, f"{path}.limits")
        return cls(
            sun_position_entity=_entity(raw["sun_position_entity"], f"{path}.sun_position_entity"),
            sun_position_default=_number(raw.get("sun_position_default", 0), f"{path}.sun_position_default", -1, 1),
            limits={b: _int(limits[b], f"{path}.limits.{b}", 0, 10000) for b in cls.BOUNDS},
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "sun_position_entity": self.sun_position_entity,
            "sun_position_default": self.sun_position_default,
            "limits": dict(self.limits),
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
      the area's or the house's limits.
    """

    groups: dict[str, str]
    group_prefix: str
    group_slug_aliases: dict[str, str] = field(default_factory=dict)
    extra_excludes: list[dict[str, str]] = field(default_factory=list)
    muted_suppress: list[dict[str, Any]] = field(default_factory=list)
    sleep_scene_areas: list[str] = field(default_factory=list)
    preset_bounds: dict[str, dict[str, int]] = field(default_factory=dict)
    area_preset_bounds: dict[str, dict[str, dict[str, int]]] = field(default_factory=dict)

    GROUPS = ("all_lights", "overhead_lights", "accent_lights")
    FIELDS = (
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
        for required in ("groups", "group_prefix"):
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
            groups={g: _entity_template(groups[g], f"{path}.groups.{g}") for g in cls.GROUPS},
            group_prefix=_str(raw["group_prefix"], f"{path}.group_prefix"),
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
    """The house switches the painters follow, the verify logger and the decision log size.

    `helpers` names the dynamic scenes switch and the number that holds its
    interval. Either may be absent, and then no scene paint starts a loop.
    """

    helpers: dict[str, str] = field(default_factory=dict)
    verify_logger: str = f"{DOMAIN}.verify"
    decision_log_size: int = 50

    HELPERS = ("dynamic_scenes", "dynamic_interval")
    FIELDS = ("helpers", "verify_logger", "decision_log_size")

    @classmethod
    def from_dict(cls, raw: Any, path: str) -> PipelineSettings:
        raw = _mapping(raw, path)
        _no_extra(raw, cls.FIELDS, path)
        helpers = _mapping(raw.get("helpers", {}), f"{path}.helpers")
        _no_extra(helpers, cls.HELPERS, f"{path}.helpers")
        return cls(
            helpers={k: _entity(helpers[k], f"{path}.helpers.{k}") for k in cls.HELPERS if helpers.get(k)},
            verify_logger=_str(raw.get("verify_logger", f"{DOMAIN}.verify"), f"{path}.verify_logger"),
            decision_log_size=_int(raw.get("decision_log_size", 50), f"{path}.decision_log_size", 1, 1000),
        )

    def to_dict(self) -> dict[str, Any]:
        return {"helpers": dict(self.helpers), "verify_logger": self.verify_logger, "decision_log_size": self.decision_log_size}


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
    - `startup_grace` is how long, in seconds after Home Assistant starts,
      the baseline leaves turn-ons alone, so restored states are not re-issued.
    """

    keep_dark_lights_dark_on_entry: bool = True
    enforce_baseline_on_turn_on: bool = True
    startup_grace: int = 30

    FIELDS = ("keep_dark_lights_dark_on_entry", "enforce_baseline_on_turn_on", "startup_grace")

    # Named the lights the baseline covered before 0.11.0; read and dropped.

    RETIRED = ("lights",)

    @classmethod
    def from_dict(cls, raw: Any, path: str) -> SleepSettings:
        raw = {k: v for k, v in _mapping(raw, path).items() if k not in cls.RETIRED}
        _no_extra(raw, cls.FIELDS, path)
        return cls(
            keep_dark_lights_dark_on_entry=_bool(raw.get("keep_dark_lights_dark_on_entry", True), f"{path}.keep_dark_lights_dark_on_entry"),
            enforce_baseline_on_turn_on=_bool(raw.get("enforce_baseline_on_turn_on", True), f"{path}.enforce_baseline_on_turn_on"),
            startup_grace=_int(raw.get("startup_grace", 30), f"{path}.startup_grace", 0, 600),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "keep_dark_lights_dark_on_entry": self.keep_dark_lights_dark_on_entry,
            "enforce_baseline_on_turn_on": self.enforce_baseline_on_turn_on,
            "startup_grace": self.startup_grace,
        }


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


def _blank_browser() -> dict[str, Any]:
    return {"areas": [], "popup": "", "target": "", "default_view": "", "randomize_targets": {}, "occupied": []}


@dataclass(slots=True)
class AreaStateSettings:
    """The override toggle's tracker rules and the scene browser's switches.

    - A tracker younger than `tracker_fresh_seconds` is trusted over the
      light's own state. `default_suffix` stands in for a tracker that names
      no mood and scene.
    - `browser` holds the scene browser area toggles, the per-surface helper
      templates, the randomize targets and the presence behind each toggle.
      Every part may be absent.
    """

    tracker_fresh_seconds: int = 35
    default_suffix: str = f"{MOOD_ADAPTIVE}:{SCENE_DEFAULT}"
    browser: dict[str, Any] = field(default_factory=_blank_browser)

    FIELDS = ("tracker_fresh_seconds", "default_suffix", "browser")
    BROWSER = ("areas", "popup", "target", "default_view", "randomize_targets", "occupied")

    @classmethod
    def from_dict(cls, raw: Any, path: str) -> AreaStateSettings:
        raw = _mapping(raw, path)
        _no_extra(raw, cls.FIELDS, path)
        at = f"{path}.browser"
        browser = {**_blank_browser(), **_mapping(raw.get("browser", {}), at)}
        _no_extra(browser, cls.BROWSER, at)

        def toggle(value: Any, p: str) -> dict[str, str]:
            value = _mapping(value, p)
            _fields(value, ("toggle", "area_name"), p)
            return {"toggle": _entity(value["toggle"], f"{p}.toggle"), "area_name": _str(value["area_name"], f"{p}.area_name")}

        def occupied(value: Any, p: str) -> dict[str, Any]:
            value = _mapping(value, p)
            _fields(value, ("toggle", "presence"), p)
            return {"toggle": _entity(value["toggle"], f"{p}.toggle"), "presence": _list_of(value["presence"], f"{p}.presence", _entity)}

        def surface(name: str) -> str:
            return _placeholder(browser[name], f"{at}.{name}", "view") if browser[name] else ""

        return cls(
            tracker_fresh_seconds=_int(raw.get("tracker_fresh_seconds", 35), f"{path}.tracker_fresh_seconds", 0, 3600),
            default_suffix=_str(raw.get("default_suffix", f"{MOOD_ADAPTIVE}:{SCENE_DEFAULT}"), f"{path}.default_suffix"),
            browser={
                "areas": _list_of(browser["areas"], f"{at}.areas", toggle),
                "popup": surface("popup"),
                "target": surface("target"),
                "default_view": _str(browser["default_view"], f"{at}.default_view", empty=True),
                "randomize_targets": {
                    k: _entity(v, f"{at}.randomize_targets.{k}") for k, v in _mapping(browser["randomize_targets"], f"{at}.randomize_targets").items()
                },
                "occupied": _list_of(browser["occupied"], f"{at}.occupied", occupied),
            },
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "tracker_fresh_seconds": self.tracker_fresh_seconds,
            "default_suffix": self.default_suffix,
            "browser": {
                **self.browser,
                "areas": [dict(r) for r in self.browser["areas"]],
                "randomize_targets": dict(self.browser["randomize_targets"]),
                "occupied": [{"toggle": r["toggle"], "presence": list(r["presence"])} for r in self.browser["occupied"]],
            },
        }


@dataclass(slots=True)
class StateSettings:
    """How long overrides last, and what a plain turn-on shows.

    - A keep override ends `keep_expiry_minutes` after it was set, and after
      its zone has been vacant for the vacancy minutes.
    - A mood picked without a scene waits `scene_pick_timeout` seconds for a
      scene, then takes the mood's first scene.
    - `adopt_bare_turn_on`: a dark light switched on with no level or colour
      comes up as its area's scene expects.
    """

    keep_expiry_minutes: int = 180
    keep_off_vacancy_minutes: int = 3
    keep_on_vacancy_minutes: int = 15
    scene_pick_timeout: int = 120
    adopt_bare_turn_on: bool = False

    FIELDS = ("keep_expiry_minutes", "keep_off_vacancy_minutes", "keep_on_vacancy_minutes", "scene_pick_timeout", "adopt_bare_turn_on")

    @classmethod
    def from_dict(cls, raw: Any, path: str) -> StateSettings:
        raw = _mapping(raw, path)
        _no_extra(raw, cls.FIELDS, path)
        return cls(
            keep_expiry_minutes=_int(raw.get("keep_expiry_minutes", 180), f"{path}.keep_expiry_minutes", 1, 10080),
            keep_off_vacancy_minutes=_int(raw.get("keep_off_vacancy_minutes", 3), f"{path}.keep_off_vacancy_minutes", 1, 1440),
            keep_on_vacancy_minutes=_int(raw.get("keep_on_vacancy_minutes", 15), f"{path}.keep_on_vacancy_minutes", 1, 1440),
            scene_pick_timeout=_int(raw.get("scene_pick_timeout", 120), f"{path}.scene_pick_timeout", 1, 3600),
            adopt_bare_turn_on=_bool(raw.get("adopt_bare_turn_on", False), f"{path}.adopt_bare_turn_on"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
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
        """The one sun position sensor the painters and the playlists read, or ''."""
        return self.adaptive.sun_position_entity if self.adaptive is not None else ""

    @property
    def pipeline_or_default(self) -> PipelineSettings:
        return self.pipeline if self.pipeline is not None else PipelineSettings()

    @property
    def area_state_or_default(self) -> AreaStateSettings:
        return self.area_state if self.area_state is not None else AreaStateSettings()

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

    `legacy` names the house helpers that held this state before. A caller
    that still sends one of those ids reaches the area's own state, and an
    area that has held no value yet starts from its helper's.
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
        """Every section. Playlists stay out while there are none."""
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
