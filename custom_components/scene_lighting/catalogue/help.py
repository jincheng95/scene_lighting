"""Plain-language help for every `defaults` record, served to the panel.

The panel builds the Defaults forms from this table and holds no
field prose of its own. Each record has a title, a summary and named
sections; each field has a path inside the record, a control, a label and
help text. A section marked `advanced` holds plumbing the owner rarely
touches and opens collapsed.

Controls:

- `switch`, `number`, `text`: one value
- `select`: one of `options` [{value, title}]
- `entity`: one entity id, picked from the `domain` list when one is given
- `template`: an entity id with a placeholder
- `lines`: a list of strings, one per line
- `map`: key to value rows; `value` says `text`, `number` or `entity`
- `bounds`: scene to four limits; `area_bounds`: area to a `bounds` table
- `roles`: the WLED role editor; `json`: nested data as JSON text

An `entity` field with `live` shows the entity's value now, or the `missing`
text when it has none.

A path of "" means the whole record. An entry edits the record of its own
name, or the one `record` names; a `partial` entry shows only some of that
record's fields.
"""

from __future__ import annotations

import copy
from typing import Any

from .schema import AreaStateSettings, LutSettings, PipelineSettings, SleepSettings, StateSettings


def _f(path: str, control: str, label: str, help_text: str, **extra: Any) -> dict[str, Any]:
    return {"path": path, "control": control, "label": label, "help": help_text, **extra}


def _section(title: str, fields: list[dict[str, Any]], *, help_text: str = "", advanced: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {"title": title, "fields": fields}
    if help_text:
        out["help"] = help_text
    if advanced:
        out["advanced"] = True
    return out


ADVANCED = "Advanced wiring"
ADVANCED_HELP = "Entity names that connect the integration to the house. Change them only when you rename one."

_BOUND_LABELS = {
    "min_brightness": ("Lowest brightness", "%"),
    "max_brightness": ("Highest brightness", "%"),
    "min_kelvin": ("Warmest colour temperature", "K"),
    "max_kelvin": ("Coolest colour temperature", "K"),
}


def _bound_fields(prefix: str, control: str, help_text: str, **extra: Any) -> list[dict[str, Any]]:
    out = []
    for key, (label, unit) in _BOUND_LABELS.items():
        field = _f(f"{prefix}.{key}", control, label, help_text, **extra)
        if control == "number":
            field["unit"] = unit
        out.append(field)
    return out


DEFAULTS_HELP: dict[str, dict[str, Any]] = {
    "wled_roles": {
        "title": "WLED effects",
        "summary": "The effect each WLED segment role runs when a scene has no role map of its own, or leaves a role out. All three roles must stay set.",
        "sections": [
            _section(
                "Roles",
                [_f("", "roles", "Featured, ambient and functional", "Effect, palette, brightness and colour per role. A segment's WLED role label picks the row.")],
            ),
        ],
    },
    "adaptive": {
        "title": "Sun and house limits",
        "summary": "Adaptive paint follows the sun between a lowest and highest brightness and colour temperature.",
        "sections": [
            _section(
                "Sun",
                [
                    _f(
                        "sun_position_entity",
                        "entity",
                        "Sun position sensor",
                        "A sensor from -1 at night to 1 at midday. It drives Adaptive paint and the playlists that follow the sun.",
                        domain=["sensor"],
                        live={"missing": "This sensor has no value now, so Adaptive paints at the fixed position below."},
                    ),
                    _f("sun_position_default", "number", "Position when the sensor has no value", "Used while the sensor is unavailable. 0 is the horizon.", min=-1, max=1, step=0.1),
                ],
            ),
            _section(
                "House limits",
                _bound_fields("limits", "number", "Adaptive stays within this wherever an area has no limit of its own.", min=0, max=10000, step=1),
                help_text="Set an area's own limits in the Areas tab.",
            ),
        ],
    },
    "scene_limits": {
        "title": "Scene limits",
        "summary": "The brightness and colour limits each Adaptive scene paints within.",
        "record": "areas",
        "partial": True,
        "sections": [
            _section(
                "Adaptive scene limits",
                [
                    _f(
                        "preset_bounds",
                        "bounds",
                        "Every area",
                        "Brightness in percent and colour temperature in Kelvin for each Adaptive scene. 0 leaves that limit to the area, or to the house-wide limit where the area has none. A scene with no row paints within those too.",
                    ),
                    _f("area_preset_bounds", "area_bounds", "One area only", "Rows for one area, which replace the row above for that area and scene."),
                ],
            ),
        ],
    },
    "sleep": {
        "title": "Sleep",
        "summary": "How the integration treats an area whose scene is Adaptive:Sleep. Turn a switch off to go back to the old script behaviour.",
        "sections": [
            _section(
                "Behaviour",
                [
                    _f(
                        "keep_dark_lights_dark_on_entry",
                        "switch",
                        "Keep dark lights dark when entering Sleep",
                        "When a lit area switches to Sleep, lights that are off stay off. Lit lights dim to the Sleep level or turn off.",
                    ),
                    _f(
                        "enforce_baseline_on_turn_on",
                        "switch",
                        "Hold lights at the Sleep level",
                        "In an area on Sleep, a light switched on at the device or at a set brightness goes straight to the Sleep level. It covers every light the area's scenes paint. Lights labelled as not automatic, and changes a WLED device makes itself, are left alone.",
                    ),
                    _f("startup_grace", "number", "Start-up grace", "After Home Assistant starts, hand turn-ons are left alone for this long.", min=0, max=600, step=1, unit="s"),
                ],
            ),
        ],
    },
    "areas": {
        "title": "Area painting",
        "summary": "Which areas paint Sleep as a scene, and how the area painter finds each area's lights.",
        "sections": [
            _section(
                "Sleep",
                [
                    _f(
                        "sleep_scene_areas",
                        "lines",
                        "Areas that paint Sleep as a scene",
                        "One area id per line. Under Adaptive:Sleep these areas paint Sleep like any other Adaptive scene, within its limits. Other areas turn off all but their sleep lights.",
                    ),
                ],
            ),
            _section(
                ADVANCED,
                [
                    _f("groups.all_lights", "template", "All-lights group", "The Magic Areas group whose members form the area's light pool."),
                    _f("groups.overhead_lights", "template", "Overhead group", "Members get the scene palette or warm white, by colour support."),
                    _f("groups.accent_lights", "template", "Accent group", "Members join the scene palette as standalone lights."),
                    _f("group_slug_aliases", "map", "Group names per area", "For an area whose Magic Areas groups use another name than its area id.", value="text", key_label="Area id", value_label="Group slug"),
                    _f("group_prefix", "text", "Group id prefix", "Any light whose id starts with this is a Magic Areas group, and the painter leaves it out of the pool."),
                    _f(
                        "extra_excludes",
                        "json",
                        "Conditional exclusions",
                        "Each row leaves one light out of an area's paint unless another entity reads a given state. Keys: area, entity, unless_entity, unless_state.",
                    ),
                    _f(
                        "muted_suppress",
                        "json",
                        "Muted rules",
                        "For one area, mood and scene, every light but the keep list goes dark unless the bypass switch is on. Keys: area, mood, preset, keep, bypass.",
                    ),
                ],
                help_text=ADVANCED_HELP,
                advanced=True,
            ),
        ],
    },
    "area_state": {
        "title": "Scene browser",
        "summary": "The dashboard switches that say which areas a pick goes to, and how the override toggle reads an area.",
        "sections": [
            _section(
                "Override toggle",
                [
                    _f("tracker_fresh_seconds", "number", "Trust the last paint for", "After a paint, the toggle goes by what the area was told to do for this long. Later it goes by the light itself.", min=0, max=3600, step=1, unit="s"),
                    _f("default_suffix", "text", "Default mood and scene", "Used when an area has never been painted, written as Mood:Scene."),
                ],
            ),
            _section(
                ADVANCED,
                [
                    _f("browser.areas", "json", "Scene browser areas", "Each row pairs a scene browser switch with the area it targets."),
                    _f("browser.popup", "template", "Pop-up switch", "{view} stands for the dashboard surface."),
                    _f("browser.target", "template", "Pop-up target select", "Names the area a pop-up targets. {view} stands for the surface."),
                    _f("browser.default_view", "text", "Default surface", "The surface used when a call names none."),
                    _f("browser.randomize_targets", "map", "Randomize targets", "Surface, then the select naming the area it randomizes.", value="entity", domain=["input_select", "select"], key_label="Surface", value_label="Select"),
                    _f("browser.occupied", "json", "Occupied areas", "Each row turns a scene browser switch on while any of its presence sensors is on."),
                ],
                help_text=ADVANCED_HELP,
                advanced=True,
            ),
        ],
    },
    "lut": {
        "title": "RGBW strip calibration",
        "summary": "Tunes the colour adaptive paint sends to RGBW strips that carry a white-LED Kelvin label. Change it only when such a strip's white looks off against the bulbs.",
        "sections": [
            _section(
                "Calibration",
                [
                    _f(
                        "green_gain",
                        "number",
                        "Green gain",
                        "Scales the green mixed in on top of the white LEDs. Raise it when warm white looks pink; lower it when it looks green.",
                        min=0.01,
                        max=10,
                        step=0.005,
                    ),
                    _f("gamma", "number", "Device gamma", "Match the gamma set on the WLED device.", min=0.1, max=10, step=0.1),
                ],
            ),
        ],
    },
    "pipeline": {
        "title": "Decisions and dynamic scenes",
        "summary": "How many decisions the Decisions tab keeps, and the switch that keeps scenes moving.",
        "sections": [
            _section(
                "Decision log",
                [_f("decision_log_size", "number", "Decisions kept per area", "Older decisions drop off the Decisions tab.", min=1, max=1000, step=1)],
            ),
            _section(
                "Dynamic scenes",
                [
                    _f("helpers.dynamic_scenes", "entity", "Dynamic scenes switch", "While it is on, a scene paint starts the dynamic scene loop.", domain=["input_boolean", "switch"]),
                    _f("helpers.dynamic_interval", "entity", "Dynamic scene interval", "A number helper with the loop's interval; 60 when it has no value.", domain=["input_number", "number"]),
                ],
            ),
            _section(
                ADVANCED,
                [_f("verify_logger", "text", "Verify logger", "The logger name for the warning when an off leaves lights on.")],
                advanced=True,
            ),
        ],
    },
    "state": {
        "title": "Overrides and turn-on",
        "summary": "How long overrides last, and what a plain turn-on shows.",
        "sections": [
            _section(
                "Overrides",
                [
                    _f("keep_expiry_minutes", "number", "Override expiry", "A keep on or keep off override ends this long after it was set.", min=1, max=10080, step=1, unit="min"),
                    _f("keep_off_vacancy_minutes", "number", "Keep off ends after vacancy", "Keep off ends once every presence sensor of the zone has read off this long.", min=1, max=1440, step=1, unit="min"),
                    _f("keep_on_vacancy_minutes", "number", "Keep on ends after vacancy", "Keep on ends once every presence sensor of the zone has read off this long.", min=1, max=1440, step=1, unit="min"),
                    _f("scene_pick_timeout", "number", "Scene pick wait", "A mood picked alone takes its first scene after this wait.", min=1, max=3600, step=1, unit="s"),
                ],
            ),
            _section(
                "Turn-on",
                [
                    _f(
                        "adopt_bare_turn_on",
                        "switch",
                        "Scene on a plain turn-on",
                        "A dark light switched on with no level or colour comes up as its area's mood and scene expect. Covers turn-on and toggle calls made through Home Assistant. Lights turned off under Sleep go dark without first showing the Sleep level.",
                    ),
                ],
            ),
        ],
    },
}

# Help for a lighting area record, shown in the Areas view.

AREAS_HELP: dict[str, Any] = {
    "title": "Lighting areas",
    "summary": "Each lighting area has one mood and scene. Its HA areas are zones, each with its own state, overrides and Adaptive limits.",
    "sections": [
        _section(
            "Area",
            [
                _f("name", "text", "Name", "The device name. Entity names start with it."),
                _f("ha_areas", "lines", "HA areas", "The Home Assistant areas this lighting area covers, one per line."),
                _f("sleep", "switch", "Offers Sleep", "List the Sleep scene under the Adaptive mood."),
                _f("lux_threshold", "number", "Starting light threshold", "The threshold an area starts with, before its number entity is set.", min=0, max=10000, step=1, unit="lx"),
            ],
        ),
        _section(
            "Sources",
            [
                _f("presence", "json", "Presence", "Per HA area, the presence sensors whose vacancy ends keep overrides."),
                _f("lux", "map", "Light sensor", "Per HA area, the illuminance sensor compared with the threshold.", value="text", key_label="HA area", value_label="Sensor"),
            ],
        ),
        _section(
            "Old helpers",
            [_f("legacy", "json", "Old helpers", "The helpers that held this area's state before. A caller that still sends one of their ids reaches the area's own state.")],
            help_text="Safe to clear once no automation or dashboard names them.",
            advanced=True,
        ),
    ],
}

# A record the panel can start from when the catalogue lacks it. The others
# have required house facts, so the panel offers a JSON box instead.

_BLANKS = {"lut": LutSettings, "sleep": SleepSettings, "state": StateSettings, "pipeline": PipelineSettings, "area_state": AreaStateSettings}


def areas_help() -> dict[str, Any]:
    return copy.deepcopy(AREAS_HELP)


def defaults_help() -> dict[str, dict[str, Any]]:
    """The help table, with a `blank` record where one exists."""
    out = copy.deepcopy(DEFAULTS_HELP)
    for key, record_type in _BLANKS.items():
        out[key]["blank"] = record_type().to_dict()
    return out
