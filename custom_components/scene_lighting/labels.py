"""Label conventions parsed into a per-light paint profile.

A light's behaviour in the pipeline lives in its entity labels. This module
reads them once into a `LightProfile` and answers the questions each painter
asks, with the gates and precedence of the script that asks them.

Value labels carry a number in their id, as `<class>_<number>`. One rule
decides their validity for every painter.

- The tail after the class prefix must be ASCII digits.
- The number must sit in the class range of `VALUE_CLASSES`.
- A light carries at most one label of a class. Two or more make the class
  ineffective for that light, whatever their values.
- A `bri_floor` above a `bri_ceiling` on the same light is ignored.

An invalid label has no effect. The profile lists it under `invalid`, and
`profile_from_hass` logs each invalid configuration once per light.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
import logging
from typing import Any

from homeassistant.core import HomeAssistant, valid_entity_id
from homeassistant.helpers import entity_registry as er

from .filters import ha_round, to_float, to_int

_LOGGER = logging.getLogger(__package__)

DATA_WARNED = "scene_lighting_label_warnings"

# Label ids. The scripts test label ids, never label names.

FIXED_CT_LABELS = ("light_2700k", "light_3000k", "light_3200k")
LIGHT_NO_AUTO = "light_no_auto"
MAGIC_AREA_GROUP = "magic_area_group"
LIGHT_NO_ADAPTIVE = "light_no_adaptive"
LIGHT_SLEEP = "light_sleep"
MATTER = "matter"
WLED_MASTER = "wled_master"
WLED_EXACT_PRESET = "wled_exact_preset"
SCENE_DOMINANT_COLOUR_ONLY = "scene_dominant_colour_only"
WLED_FUNCTIONAL = "wled_functional"
WLED_ROLE_LABELS = {"wled_featured": "featured", "wled_ambient": "ambient", WLED_FUNCTIONAL: "functional"}


@dataclass(frozen=True, slots=True)
class ValueClass:
    """One value-label class: its id prefix and the numbers it accepts."""

    name: str
    low: int
    high: int | None

    @property
    def prefix(self) -> str:
        return f"{self.name}_"

    def accepts(self, value: int) -> bool:
        return value >= self.low and (self.high is None or value <= self.high)

    @property
    def range_text(self) -> str:
        return f"{self.low}-{self.high}" if self.high is not None else f">= {self.low}"


# A ceiling below 20 would cap Glow-SP's 51/255. Scales above 100 would brighten.

VALUE_CLASSES: tuple[ValueClass, ...] = (
    ValueClass("bri_ceiling", 20, 100),
    ValueClass("bri_floor", 1, 100),
    ValueClass("task_floor", 1, 100),
    ValueClass("ct_scale", 1, 100),
    ValueClass("ct_shift", 1, None),
    ValueClass("bri_scale", 1, 100),
    ValueClass("lut_correction", 1500, 7000),
)
CLASS_BY_NAME = {c.name: c for c in VALUE_CLASSES}

REASON_DUPLICATE = "duplicate"
REASON_NOT_A_NUMBER = "not_a_number"
REASON_OUT_OF_RANGE = "out_of_range"
REASON_FLOOR_ABOVE_CEILING = "floor_above_ceiling"


@dataclass(frozen=True, slots=True)
class InvalidLabels:
    """A value-label class that has no effect on one light, and why."""

    cls: str
    labels: tuple[str, ...]
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {"class": self.cls, "labels": list(self.labels), "reason": self.reason}


def parse_values(labels: Iterable[str]) -> tuple[dict[str, int], tuple[InvalidLabels, ...]]:
    """The valid value of each class, and every invalid configuration."""
    lbs = list(labels)
    values: dict[str, int] = {}
    invalid: list[InvalidLabels] = []
    for vc in VALUE_CLASSES:
        members = tuple(lb for lb in lbs if lb.startswith(vc.prefix))
        if not members:
            continue
        if len(members) > 1:
            invalid.append(InvalidLabels(vc.name, members, REASON_DUPLICATE))
            continue
        tail = members[0][len(vc.prefix) :]
        if not (tail.isascii() and tail.isdigit()):
            invalid.append(InvalidLabels(vc.name, members, REASON_NOT_A_NUMBER))
        elif not vc.accepts(int(tail)):
            invalid.append(InvalidLabels(vc.name, members, REASON_OUT_OF_RANGE))
        else:
            values[vc.name] = int(tail)
    floor, ceiling = values.get("bri_floor"), values.get("bri_ceiling")
    if floor is not None and ceiling is not None and floor > ceiling:
        del values["bri_floor"]
        invalid.append(InvalidLabels("bri_floor", tuple(lb for lb in lbs if lb.startswith("bri_floor_")), REASON_FLOOR_ABOVE_CEILING))
    return values, tuple(invalid)


@dataclass(frozen=True, slots=True)
class LightProfile:
    """What the labels and capabilities of one light tell the painters.

    A value field holds 0 when the light has no valid label of that class.
    """

    labels: tuple[str, ...] = ()
    supported_color_modes: tuple[str, ...] = ()
    min_color_temp_kelvin: int = 0

    lut_die_k: int = 0
    bri_ceiling: int = 0
    bri_floor: int = 0
    ct_scale: int = 0
    ct_shift: int = 0
    bri_scale: int = 0
    task_floor: int = 0
    invalid: tuple[InvalidLabels, ...] = field(default=())

    fixed_ct: bool = False
    no_auto: bool = False
    magic_area_group: bool = False
    no_adaptive: bool = False
    sleep: bool = False
    matter: bool = False
    wled_master: bool = False
    wled_exact_preset: bool = False
    dominant_colour_only: bool = False
    wled_roles: frozenset[str] = frozenset()

    @property
    def uses_lut(self) -> bool:
        """PAL [2a] LUT gate: a die label, `rgbw` support and no native `color_temp`."""
        modes = self.supported_color_modes
        return self.lut_die_k > 0 and "rgbw" in modes and "color_temp" not in modes

    @property
    def is_rgb(self) -> bool:
        """AMAL `rgb_lights` membership test on colour modes."""
        return any(m in self.supported_color_modes for m in ("rgb", "rgbw", "rgbww", "hs", "xy"))

    @property
    def has_task_floor_label(self) -> bool:
        """ASPB `warm_on_count` counts a light with a valid task floor as lit."""
        return self.task_floor > 0

    def to_dict(self) -> dict[str, Any]:
        """The profile as plain data, for the panel."""
        return {
            "labels": list(self.labels),
            "supported_color_modes": list(self.supported_color_modes),
            "min_color_temp_kelvin": self.min_color_temp_kelvin,
            "values": {
                "bri_ceiling": self.bri_ceiling,
                "bri_floor": self.bri_floor,
                "task_floor": self.task_floor,
                "ct_scale": self.ct_scale,
                "ct_shift": self.ct_shift,
                "bri_scale": self.bri_scale,
                "lut_correction": self.lut_die_k,
            },
            "uses_lut": self.uses_lut,
            "flags": sorted(
                name
                for name, on in (
                    ("fixed_ct", self.fixed_ct),
                    ("no_auto", self.no_auto),
                    ("magic_area_group", self.magic_area_group),
                    ("no_adaptive", self.no_adaptive),
                    ("sleep", self.sleep),
                    ("matter", self.matter),
                    ("wled_master", self.wled_master),
                    ("wled_exact_preset", self.wled_exact_preset),
                    ("dominant_colour_only", self.dominant_colour_only),
                )
                if on
            ),
            "wled_roles": sorted(self.wled_roles),
            "invalid": [i.to_dict() for i in self.invalid],
        }


def build_profile(
    labels: Iterable[str],
    supported_color_modes: Iterable[Any] | None = None,
    min_color_temp_kelvin: Any = None,
) -> LightProfile:
    """Parse label ids plus two state attributes into a profile.

    Colour modes may arrive as `ColorMode` members, so each is compared as a
    string, as the script's `map('string')` does.
    """
    lbs = tuple(labels)
    ids = set(lbs)
    values, invalid = parse_values(lbs)
    return LightProfile(
        labels=lbs,
        supported_color_modes=tuple(str(m) for m in (supported_color_modes or ())),
        min_color_temp_kelvin=to_int(min_color_temp_kelvin, 0),
        lut_die_k=values.get("lut_correction", 0),
        bri_ceiling=values.get("bri_ceiling", 0),
        bri_floor=values.get("bri_floor", 0),
        ct_scale=values.get("ct_scale", 0),
        ct_shift=values.get("ct_shift", 0),
        bri_scale=values.get("bri_scale", 0),
        task_floor=values.get("task_floor", 0),
        invalid=invalid,
        fixed_ct=bool(ids.intersection(FIXED_CT_LABELS)),
        no_auto=LIGHT_NO_AUTO in ids,
        magic_area_group=MAGIC_AREA_GROUP in ids,
        no_adaptive=LIGHT_NO_ADAPTIVE in ids,
        sleep=LIGHT_SLEEP in ids,
        matter=MATTER in ids,
        wled_master=WLED_MASTER in ids,
        wled_exact_preset=WLED_EXACT_PRESET in ids,
        dominant_colour_only=SCENE_DOMINANT_COLOUR_ONLY in ids,
        wled_roles=frozenset(role for label, role in WLED_ROLE_LABELS.items() if label in ids),
    )


def entity_labels(hass: HomeAssistant, entity_id: str) -> list[str]:
    """`labels(entity_id)`: the entity's label ids in registry order, or none."""
    if valid_entity_id(str(entity_id).lower()) and (entry := er.async_get(hass).async_get(entity_id)):
        return list(entry.labels)
    return []


def profile_from_hass(hass: HomeAssistant, entity_id: str) -> LightProfile:
    """Profile of one light from its registry labels and current state."""
    state = hass.states.get(entity_id)
    attrs = state.attributes if state else {}
    profile = build_profile(
        entity_labels(hass, entity_id),
        attrs.get("supported_color_modes"),
        attrs.get("min_color_temp_kelvin"),
    )
    if profile.invalid:
        warn_invalid(hass, entity_id, profile.invalid)
    return profile


def warn_invalid(hass: HomeAssistant, entity_id: str, invalid: tuple[InvalidLabels, ...]) -> None:
    """Log an invalid label configuration once per light and configuration."""
    warned: set[tuple[str, tuple[InvalidLabels, ...]]] = hass.data.setdefault(DATA_WARNED, set())
    key = (entity_id, invalid)
    if key in warned:
        return
    warned.add(key)
    for item in invalid:
        vc = CLASS_BY_NAME[item.cls]
        _LOGGER.warning(
            "%s: label %s ignored (%s; one %s_<n> label per light, n in %s)",
            entity_id,
            ", ".join(item.labels),
            item.reason,
            item.cls,
            vc.range_text,
        )


# --- Precedence, per painter -------------------------------------------------


def adaptive_level(
    profile: LightProfile,
    target_bri: int,
    target_k: int,
    *,
    apply_floor: bool = True,
    bri_divisor: float = 1,
) -> tuple[int, int]:
    """PAL [2a] brightness and Kelvin for one light.

    Order is scale, floor, ceiling. The floor needs `apply_floor` and an
    undivided level, so Glow skips it. A shift never goes below the light's
    own minimum Kelvin.
    """
    t, tk = target_bri, target_k
    use_floor = apply_floor and to_float(bri_divisor) == 1
    b = max(ha_round(t * profile.ct_scale / 100), 1) if profile.ct_scale and t > 0 else t
    if use_floor and profile.bri_floor:
        b = max(b, profile.bri_floor)
    if profile.bri_ceiling:
        b = min(b, profile.bri_ceiling)
    k = tk - profile.ct_shift if profile.ct_shift else tk
    if profile.ct_shift and profile.min_color_temp_kelvin > 0:
        k = max(k, profile.min_color_temp_kelvin)
    return b, k


def scene_warm_pct(profile: LightProfile, warm: int, in_ct_fixed: bool) -> int:
    """ASPB CT warm-dim level for a brightness-only light, in percent.

    A fixed-CT light starts at the scene's `warm`; any light rises to its task
    floor. A lit level rises to `bri_floor`, then the ceiling caps it.
    """
    p = max(warm if in_ct_fixed else 0, profile.task_floor)
    p = max(p, profile.bri_floor) if p > 0 else 0
    return min(p, profile.bri_ceiling) if profile.bri_ceiling else p


def counts_as_warm_on(profile: LightProfile, warm: int, in_ct_fixed: bool) -> bool:
    """ASPB `warm_on_count` membership, which feeds the RGB brightness boost."""
    return (in_ct_fixed and warm > 0) or profile.has_task_floor_label


def scene_level(profile: LightProfile, sp_brightness: int) -> int:
    """ASPB `sp_adjusted` level on the 0-255 scale for a scene-painted light.

    The floor lifts only a lit level. The ceiling applies always and wins.
    """
    t = sp_brightness
    b = max(t, ha_round(profile.bri_floor * 2.55)) if profile.bri_floor and t > 0 else t
    if profile.bri_ceiling:
        b = min(b, ha_round(profile.bri_ceiling * 2.55))
    return b



# --- Label classes for the panel ------------------------------------------------
#
# One entry per editable class. The panel reads ranges, steps, groups and texts
# from here and writes labels through `relabel`, so it hardcodes none of them.
# Parsing above stays the authority on what a label means.

KIND_NUMERIC = "numeric"
KIND_TOGGLE = "toggle"
KIND_ENUM = "enum"

APPLIES_ALL = "all"
APPLIES_WLED = "wled"

GROUP_LEVELS = "levels"
GROUP_BEHAVIOUR = "behaviour"
GROUP_WLED = "wled"

# Panel sections in display order.

LABEL_GROUPS: tuple[tuple[str, str], ...] = (
    (GROUP_LEVELS, "Brightness and colour"),
    (GROUP_BEHAVIOUR, "Behaviour"),
    (GROUP_WLED, "WLED"),
)

STATUS_UNSET = "unset"
STATUS_SET = "set"
STATUS_INVALID = "invalid"
STATUS_CONFLICT = "conflict"

REASON_TEXT = {
    REASON_DUPLICATE: "More than one label of this class, so all are ignored.",
    REASON_NOT_A_NUMBER: "The label does not end in a whole number, so it is ignored.",
    REASON_OUT_OF_RANGE: "The number is out of range, so the label is ignored.",
    REASON_FLOOR_ABOVE_CEILING: "The floor sits above the ceiling, so the floor is ignored.",
}


@dataclass(frozen=True, slots=True)
class LabelClass:
    """One label class as the panel edits it.

    A numeric class takes its range from `VALUE_CLASSES`; `slider` only sets
    the slider's reach and step, and `start` the value a new label starts at.
    A toggle owns a set of label ids and is on when the light carries any of
    them; turning it on writes the first. An enum owns a set of label ids, of
    which a light should carry one. `applies_to` names the lights the painters
    read the class on: every light, or WLED lights.
    """

    key: str
    kind: str
    title: str
    explanation: str
    absent: str
    group: str
    unit: str = ""
    labels: tuple[str, ...] = ()
    choice_titles: tuple[str, ...] = ()
    slider: tuple[int, int, int] | None = None
    start: int | None = None
    conflict: str = ""
    applies_to: str = APPLIES_ALL

    def members(self, labels: Iterable[str]) -> list[str]:
        """The light's labels that belong to this class, in the given order."""
        if self.kind == KIND_NUMERIC:
            prefix = CLASS_BY_NAME[self.key].prefix
            return [lb for lb in labels if lb.startswith(prefix)]
        return [lb for lb in labels if lb in self.labels]

    def label_for(self, value: Any) -> str | None:
        """The label id that encodes `value`, or None to clear the class.

        Raises ValueError for a value the class does not accept.
        """
        if value is None:
            return None
        if self.kind == KIND_NUMERIC:
            vc = CLASS_BY_NAME[self.key]
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{self.key} takes a whole number, got {value!r}")
            if not vc.accepts(value):
                raise ValueError(f"{self.key} takes {vc.range_text}, got {value}")
            return f"{vc.prefix}{value}"
        if self.kind == KIND_TOGGLE:
            if not isinstance(value, bool):
                raise ValueError(f"{self.key} takes true or false, got {value!r}")
            return self.labels[0] if value else None
        if value not in self.labels:
            raise ValueError(f"{self.key} takes one of {', '.join(self.labels)}, got {value!r}")
        return value

    def to_dict(self) -> dict[str, Any]:
        """The class as the panel reads it."""
        out: dict[str, Any] = {
            "key": self.key,
            "kind": self.kind,
            "group": self.group,
            "title": self.title,
            "explanation": self.explanation,
            "absent": self.absent,
            "applies_to": self.applies_to,
        }
        if self.kind == KIND_NUMERIC:
            vc = CLASS_BY_NAME[self.key]
            low, high, step = self.slider or (vc.low, vc.high, 1)
            start = self.start if self.start is not None else round((low + high) / 2 / step) * step
            out |= {
                "unit": self.unit,
                "min": vc.low,
                "max": vc.high,
                "step": 1,
                "slider_min": low,
                "slider_max": high,
                "slider_step": step,
                "start": start,
                "range_text": vc.range_text,
                "label_pattern": f"{vc.prefix}<n>",
            }
        elif self.kind == KIND_TOGGLE:
            out |= {"label": self.labels[0], "labels": list(self.labels)}
        else:
            out["choices"] = [{"value": lb, "title": t} for lb, t in zip(self.labels, self.choice_titles, strict=True)]
            out["conflict"] = self.conflict
        return out


LABEL_CLASSES: tuple[LabelClass, ...] = (
    LabelClass(
        "bri_ceiling",
        KIND_NUMERIC,
        "Brightness ceiling",
        "Caps this light's brightness in adaptive and scene paints.",
        "Without it, the light can reach full brightness.",
        GROUP_LEVELS,
        unit="%",
        start=80,
    ),
    LabelClass(
        "bri_floor",
        KIND_NUMERIC,
        "Brightness floor",
        "Keeps a lit light at or above this level, except in Glow and Sleep.",
        "Without it, the light follows the target down.",
        GROUP_LEVELS,
        unit="%",
        start=10,
    ),
    LabelClass(
        "task_floor",
        KIND_NUMERIC,
        "Task floor",
        "Keeps a brightness-only light on at this level in colour scenes.",
        "Without it, the light may go dark in colour scenes.",
        GROUP_LEVELS,
        unit="%",
        start=20,
    ),
    LabelClass(
        "ct_scale",
        KIND_NUMERIC,
        "White-channel brightness scale",
        "Scales this light's adaptive brightness to this share of the target.",
        "Without it, the light takes the area's adaptive level.",
        GROUP_LEVELS,
        unit="%",
        start=70,
    ),
    LabelClass(
        "ct_shift",
        KIND_NUMERIC,
        "Colour temperature shift",
        "Paints this light this many Kelvin warmer than the adaptive target.",
        "Without it, the light takes the adaptive colour temperature.",
        GROUP_LEVELS,
        unit="K",
        slider=(50, 2000, 50),
        start=300,
    ),
    LabelClass(
        "bri_scale",
        KIND_NUMERIC,
        "Uplighter zone scale",
        "Scales brightness for the uplighter zone painter, which runs outside this integration.",
        "Without it, zones paint at full scale.",
        GROUP_LEVELS,
        unit="%",
        start=70,
    ),
    LabelClass(
        "lut_correction",
        KIND_NUMERIC,
        "White LED colour temperature",
        "The Kelvin of an RGBW strip's white LEDs, for calibrated adaptive colour.",
        "Without it, adaptive paint sends a plain colour temperature.",
        GROUP_LEVELS,
        unit="K",
        slider=(1500, 7000, 50),
        start=2700,
    ),
    LabelClass(
        "fixed_ct",
        KIND_TOGGLE,
        "Fixed warm white (brightness only)",
        "In scenes this light dims to the scene's warm level instead of showing colour.",
        "Without it, the light stays dark in scenes unless a task floor holds it on.",
        GROUP_BEHAVIOUR,
        labels=FIXED_CT_LABELS,
    ),
    LabelClass(
        LIGHT_SLEEP,
        KIND_TOGGLE,
        "Sleep light",
        "Stays on as a night light under Adaptive:Sleep while the rest go off.",
        "Without it, the light goes off in Sleep.",
        GROUP_BEHAVIOUR,
        labels=(LIGHT_SLEEP,),
    ),
    LabelClass(
        LIGHT_NO_AUTO,
        KIND_TOGGLE,
        "Manual only",
        "The area painter leaves this light alone, so only you turn it on.",
        "",
        GROUP_BEHAVIOUR,
        labels=(LIGHT_NO_AUTO,),
    ),
    LabelClass(
        LIGHT_NO_ADAPTIVE,
        KIND_TOGGLE,
        "No adaptive",
        "Under Adaptive, a WLED segment turns off and the Matter step skips the light.",
        "",
        GROUP_BEHAVIOUR,
        labels=(LIGHT_NO_ADAPTIVE,),
    ),
    LabelClass(
        SCENE_DOMINANT_COLOUR_ONLY,
        KIND_TOGGLE,
        "Dominant colour only",
        "Takes the scene's dominant colour instead of joining the palette shuffle.",
        "",
        GROUP_BEHAVIOUR,
        labels=(SCENE_DOMINANT_COLOUR_ONLY,),
    ),
    LabelClass(
        MATTER,
        KIND_TOGGLE,
        "Matter light",
        "Paints this light in a separate Matter step after the main paint.",
        "",
        GROUP_BEHAVIOUR,
        labels=(MATTER,),
    ),
    LabelClass(
        MAGIC_AREA_GROUP,
        KIND_TOGGLE,
        "Magic Areas group",
        "Marks a group entity, so the area painter leaves it out.",
        "",
        GROUP_BEHAVIOUR,
        labels=(MAGIC_AREA_GROUP,),
    ),
    LabelClass(
        "wled_role",
        KIND_ENUM,
        "WLED segment role",
        "Picks which role of the scene's WLED role map paints this segment.",
        "Without it, the effects layer skips the segment.",
        GROUP_WLED,
        labels=tuple(WLED_ROLE_LABELS),
        choice_titles=("Featured", "Ambient", "Functional"),
        conflict="Several roles, so the segment is painted once per role and the last of featured, ambient, functional wins.",
        applies_to=APPLIES_WLED,
    ),
    LabelClass(
        WLED_MASTER,
        KIND_TOGGLE,
        "WLED master",
        "Marks a WLED device's main light, which painters wake and load presets through.",
        "",
        GROUP_WLED,
        labels=(WLED_MASTER,),
        applies_to=APPLIES_WLED,
    ),
    LabelClass(
        WLED_EXACT_PRESET,
        KIND_TOGGLE,
        "Exact device preset",
        "Loads the device preset named after the mood and scene, else falls back to Solid.",
        "Without it, the light takes the scene paint.",
        GROUP_WLED,
        labels=(WLED_EXACT_PRESET,),
        applies_to=APPLIES_WLED,
    ),
)
LABEL_CLASS_BY_KEY = {c.key: c for c in LABEL_CLASSES}


def label_classes() -> list[dict[str, Any]]:
    """Every label class as the panel reads it."""
    return [c.to_dict() for c in LABEL_CLASSES]


def label_groups() -> list[dict[str, str]]:
    """The panel's class sections, in display order."""
    return [{"key": k, "title": t} for k, t in LABEL_GROUPS]


def label_state(labels: Iterable[str]) -> dict[str, dict[str, Any]]:
    """Per class: its labels on the light, its effective value and its status.

    An invalid numeric class lists `candidates`, the in-range numbers among
    its labels, for a repair to keep. A toggle is set when the light carries
    any of its labels.
    """
    lbs = list(labels)
    values, invalid = parse_values(lbs)
    bad = {item.cls: item for item in invalid}
    out: dict[str, dict[str, Any]] = {}
    for lc in LABEL_CLASSES:
        members = lc.members(lbs)
        state: dict[str, Any] = {"labels": members, "value": None, "status": STATUS_UNSET}
        if lc.kind == KIND_NUMERIC:
            if lc.key in bad:
                vc = CLASS_BY_NAME[lc.key]
                tails = [m[len(vc.prefix) :] for m in members]
                numbers = [int(t) for t in tails if t.isascii() and t.isdigit() and vc.accepts(int(t))]
                state |= {"status": STATUS_INVALID, "reason": bad[lc.key].reason, "candidates": list(dict.fromkeys(numbers))}
            elif lc.key in values:
                state |= {"status": STATUS_SET, "value": values[lc.key]}
        elif lc.kind == KIND_TOGGLE:
            state |= {"status": STATUS_SET if members else STATUS_UNSET, "value": bool(members)}
        elif len(members) == 1:
            state |= {"status": STATUS_SET, "value": members[0]}
        elif members:
            state["status"] = STATUS_CONFLICT
        out[lc.key] = state
    return out


def relabel(labels: Iterable[str], key: str, value: Any) -> tuple[list[str], str | None, list[str]]:
    """Labels after setting one class: (labels, label added, labels removed).

    Every label of the class goes, so a duplicate repairs itself; labels of
    other classes stay. A toggle turned on that already carries one of its
    labels keeps them all. Raises ValueError for a value the class rejects.
    """
    lc = LABEL_CLASS_BY_KEY[key]
    new = lc.label_for(value)
    lbs = list(labels)
    members = lc.members(lbs)
    if lc.kind == KIND_TOGGLE and value is True and members:
        return lbs, None, []
    kept = [lb for lb in lbs if lb not in members]
    return kept + ([new] if new else []), new, [m for m in members if m != new]
