"""Plain-language help for every `defaults` record, served to the panel.

The panel builds the Defaults forms from this table and holds no
field prose of its own. Each record has a title, a summary and named
sections; each field has a path inside the record, a control, a label and
help text. A section marked `advanced` holds plumbing the owner rarely
touches and opens collapsed.

Controls:

- `switch`, `number`, `text`: one value
- `select`: one of `options` [{value, title}]
- `wave_style`: one of `options`, each shown as wave art
- `entity`: one entity id; `template`: an entity id with a placeholder
- `lines`: a list of strings, one per line
- `map`: key to value rows; `value` says `text` or `number`
- `bounds`: scene to four limits; `area_bounds`: area to a `bounds` table
- `roles`: the WLED role editor; `json`: nested data as JSON text

A path of "" means the whole record.
"""

from __future__ import annotations

import copy
from typing import Any

from ..art import STYLES
from ..const import BACKEND_ENTITIES, BACKEND_HELPERS, BACKEND_MIRROR
from .schema import IMAGE_AUTO, IMAGE_PHOTO, IMAGE_WAVES, LutSettings, PanelSettings, SleepSettings, StateSettings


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
ADVANCED_HELP = "Helper names, routes and alias tables that connect the integration to the house. Change them only when you rename a helper or an area."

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
        "title": "Default WLED looks",
        "summary": "The look each WLED segment role takes when a scene has no role map of its own, or leaves a role out. All three roles must stay set.",
        "sections": [
            _section(
                "Roles",
                [_f("", "roles", "Featured, ambient and functional", "Effect, palette, brightness and colour per role. A segment's WLED role label picks the row.")],
            ),
        ],
    },
    "adaptive": {
        "title": "Adaptive brightness and colour",
        "summary": "Adaptive paint follows the sun between a lowest and highest brightness and colour temperature. Change the fallback limits to move the house-wide range when no helper has a value.",
        "sections": [
            _section(
                "Sun",
                [
                    _f("sun_position_entity", "entity", "Sun position sensor", "A sensor from -1 at night to 1 at midday. It drives the adaptive curve."),
                    _f("sun_position_default", "number", "Position when the sensor has no value", "Used while the sensor is unavailable.", min=-1, max=1, step=0.1),
                ],
            ),
            _section(
                "Fallback limits",
                _bound_fields(
                    "fallback",
                    "number",
                    "Used when neither the area's helper nor the house-wide helper has a value.",
                    min=0,
                    max=10000,
                    step=1,
                ),
                help_text="Brightness in percent, colour temperature in Kelvin.",
            ),
            _section(
                ADVANCED,
                [
                    *_bound_fields("area_helpers", "template", "A per-area helper. {slug} stands for the area. It wins over the house-wide helper."),
                    *_bound_fields("global_helpers", "entity", "The house-wide helper, read when the area has none."),
                    _f(
                        "helper_slug_aliases",
                        "map",
                        "Helper names per area",
                        "For an area whose helpers use another name than its area id: area id, then the name in the helper.",
                        value="text",
                        key_label="Area id",
                        value_label="Helper slug",
                    ),
                ],
                help_text=ADVANCED_HELP,
                advanced=True,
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
                        "A listed light switched on by hand during Sleep is set straight to the Sleep level.",
                    ),
                    _f("startup_grace", "number", "Start-up grace", "After Home Assistant starts, hand turn-ons are left alone for this long.", min=0, max=600, step=1, unit="s"),
                ],
            ),
            _section(
                "Lights held at the Sleep level",
                [_f("lights", "lines", "Lights", "One light entity id per line. Only these lights are held at the Sleep level.")],
            ),
            _section(
                ADVANCED,
                [
                    _f("mood_helper", "template", "Mood helper", "The area's mood select. {slug} stands for the area."),
                    _f("scene_helper", "template", "Scene helper", "The area's scene select. {slug} stands for the area."),
                    _f(
                        "helper_slug_aliases",
                        "map",
                        "Helper names per area",
                        "For an area whose selects use another name than its area id.",
                        value="text",
                        key_label="Area id",
                        value_label="Helper slug",
                    ),
                ],
                help_text=ADVANCED_HELP,
                advanced=True,
            ),
        ],
    },
    "areas": {
        "title": "Areas and scene limits",
        "summary": "The brightness and colour limits each Adaptive scene paints within, which areas paint Sleep as a scene, and how the area painter finds each area's lights.",
        "sections": [
            _section(
                "Adaptive scene limits",
                [
                    _f(
                        "preset_bounds",
                        "bounds",
                        "Every area",
                        "Brightness in percent and colour temperature in Kelvin for each Adaptive scene. 0 leaves that limit to the area's helpers. A scene with no row paints at the helpers' limits.",
                    ),
                    _f(
                        "area_preset_bounds",
                        "area_bounds",
                        "One area only",
                        "Rows for one area, which replace the row above for that area and scene.",
                    ),
                ],
            ),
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
                    _f("tracker", "template", "Area tracker", "A text helper that records each area's state, mood and scene. {slug} stands for the area."),
                    _f("tracker_slug_aliases", "map", "Tracker names per area", "For an area whose tracker uses another name than its area id.", value="text", key_label="Area id", value_label="Tracker slug"),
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
        "title": "Moods, scenes and the randomizer",
        "summary": "How the randomizer picks a mood and scene, and how each area's mood and scene selects and the scene browser are wired.",
        "sections": [
            _section(
                "Randomizer",
                [
                    _f("randomizer.base_moods", "lines", "Moods to pick from", "One mood per line. A mood the catalogue lacks is skipped."),
                    _f(
                        "randomizer.seasonal",
                        "map",
                        "Seasonal moods",
                        "A mood joins the pool while its switch is on.",
                        value="text",
                        key_label="Mood",
                        value_label="Switch entity id",
                    ),
                    _f("randomizer.neutral_moods", "lines", "Neutral moods", "One mood per line. A colourful pick leaves these out."),
                ],
            ),
            _section(
                "Time fit",
                [
                    _f(
                        "randomizer.fit.lo",
                        "number",
                        "Night target",
                        "The perceived-brightness target when the sun position is -1.",
                        min=0,
                        max=100,
                        step=1,
                    ),
                    _f(
                        "randomizer.fit.hi",
                        "number",
                        "Midday target",
                        "The perceived-brightness target when the sun position is 1.",
                        min=0,
                        max=100,
                        step=1,
                    ),
                    _f(
                        "randomizer.tolerance",
                        "number",
                        "Tolerance",
                        "How far a scene may sit from the target. The window widens by 5 until enough scenes fit.",
                        min=1,
                        max=100,
                        step=1,
                    ),
                    _f("randomizer.min_pool", "number", "Smallest pool", "The window widens until at least this many scenes fit.", min=1, max=1000, step=1),
                    _f(
                        "randomizer.pn",
                        "map",
                        "Perceived brightness per scene",
                        "0 to 100 per scene. A scene without a number never wins a time-fit pick.",
                        value="number",
                        key_label="Scene",
                        value_label="Brightness",
                        min=0,
                        max=100,
                    ),
                ],
                help_text="A time-fit pick prefers scenes whose perceived brightness suits the sun's position.",
            ),
            _section(
                ADVANCED,
                [
                    _f("randomizer.sun_sensor", "entity", "Sun position sensor", "The sensor time fit reads, from -1 to 1."),
                    _f("areas", "json", "Area helpers", "Per area: the mood and scene selects, and the keep_off and keep_on switches a hand pick clears."),
                    _f("blank_option", "text", "Blank scene option", "The option the options manager writes while it refills the scene list."),
                    _f("handshake_timeout", "number", "Handshake wait", "How long a mood change waits for the scene list to refill.", min=0, max=3600, step=1, unit="s"),
                    _f("keep_on_pattern", "template", "Keep-on switch pattern", "Finds an area's slug from its keep_on switch. {slug} stands for the area."),
                    _f("tracker", "template", "Area tracker", "The tracker the override toggle reads. {slug} stands for the area."),
                    _f("tracker_fresh_seconds", "number", "Tracker freshness", "A tracker younger than this is trusted over the light's own state.", min=0, max=3600, step=1, unit="s"),
                    _f("default_suffix", "text", "Default mood and scene", "Used when a tracker holds no mood and scene, written as Mood:Scene."),
                    _f("routes.set_area_mood_scene", "entity", "Set mood and scene", "The service the other steps call to set an area's mood and scene."),
                    _f("routes.randomize_area_scene", "entity", "Randomize", "The service the scene browser calls to randomize an area."),
                    _f("routes.scene_browser_apply", "entity", "Scene browser apply", "The service a favourite pick calls."),
                    _f("browser.areas", "json", "Scene browser areas", "Each row pairs a scene browser switch with the area it targets."),
                    _f("browser.popup", "template", "Pop-up switch", "{view} stands for the dashboard surface."),
                    _f("browser.target", "template", "Pop-up target select", "Names the area a pop-up targets. {view} stands for the surface."),
                    _f("browser.default_view", "text", "Default surface", "The surface used when a call names none."),
                    _f("browser.randomize_targets", "map", "Randomize targets", "Surface, then the select naming the area it randomizes.", value="text", key_label="Surface", value_label="Select entity id"),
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
        "title": "Painter wiring",
        "summary": "How many decisions the Decisions tab keeps, and the helpers and services the painters use for WLED presets and dynamic scenes.",
        "sections": [
            _section(
                "Decision log",
                [_f("decision_log_size", "number", "Decisions kept per area", "Older decisions drop off the Decisions tab.", min=1, max=1000, step=1)],
            ),
            _section(
                ADVANCED,
                [
                    _f("helpers.dynamic_scenes", "entity", "Dynamic scenes switch", "While it is on, a scene paint starts the dynamic scene loop."),
                    _f("helpers.dynamic_interval", "entity", "Dynamic scene interval", "A number helper with the loop's interval; 60 when it has no value."),
                    _f("helpers.external_preset_change", "entity", "External preset stamp", "The WLED sync automation stamps it when a device preset changes outside Home Assistant. A scene paint then leaves the device alone."),
                    _f("helpers.ha_preset_requests", "entity", "Preset request ledger", "Records the device presets Home Assistant asked for, newest five kept."),
                    _f("helpers.exact_preset_active", "entity", "Exact-preset lights", "Lists the lights now showing their own device preset."),
                    _f("scripts.paint_adaptive_lighting", "entity", "Adaptive paint step", "The service each paint step calls. The seed names the live scripts, so shims and script modes keep working."),
                    _f("scripts.paint_area_matter_adaptive", "entity", "Matter paint step", "The service for the background Matter paint."),
                    _f("scripts.apply_scene_preset_body", "entity", "Scene paint step", "The service that paints a scene."),
                    _f("scripts.apply_wled_area", "entity", "WLED segment step", "The service that paints WLED segments by role."),
                    _f("scripts.wled_exact_preset_release", "entity", "Exact-preset release step", "The service that returns exact-preset lights to Solid."),
                    _f("scripts.start_dynamic_scene_async", "entity", "Dynamic scene step", "The service that starts the dynamic scene loop."),
                    _f("verify_logger", "text", "Verify logger", "The logger name for the warning when an off leaves lights on."),
                ],
                help_text=ADVANCED_HELP,
                advanced=True,
            ),
        ],
    },
    "panel": {
        "title": "Panel",
        "summary": "How scene images are chosen, in this panel and at /api/scene_lighting/image/. No paint reads it.",
        "sections": [
            _section(
                "Scene images",
                [
                    _f(
                        "image_mode",
                        "select",
                        "Image",
                        "What a scene shows when its own image setting is House default. A scene without a photo shows wave art in every mode.",
                        options=[
                            {"value": IMAGE_AUTO, "title": "Photo when there is one, else waves"},
                            {"value": IMAGE_PHOTO, "title": "Photo"},
                            {"value": IMAGE_WAVES, "title": "Waves"},
                        ],
                    ),
                    _f(
                        "wave_style",
                        "wave_style",
                        "Wave style",
                        "The wave art drawn from a scene's palette when the scene picks no style of its own.",
                        options=[{"value": s, "title": s.capitalize()} for s in STYLES],
                    ),
                ],
            ),
        ],
    },
    "state": {
        "title": "Area state",
        "summary": "Where each lighting area keeps its mood, scene, overrides and state, and how long overrides last.",
        "sections": [
            _section(
                "Storage",
                [
                    _f(
                        "backend",
                        "select",
                        "State lives in",
                        "Helpers keeps today's helper entities. Mirror adds this integration's entities and keeps both in step. Entities drops the helpers and lets the integration run override timers, seasons and the pre-sleep memory.",
                        options=[
                            {"value": BACKEND_HELPERS, "title": "Helpers"},
                            {"value": BACKEND_MIRROR, "title": "Mirror: entities and helpers"},
                            {"value": BACKEND_ENTITIES, "title": "Entities"},
                        ],
                    ),
                ],
            ),
            _section(
                "Timers",
                [
                    _f("keep_expiry_minutes", "number", "Override expiry", "Under Entities, a keep on or keep off override ends this long after it was set. Under Helpers and Mirror the room controllers end it.", min=1, max=10080, step=1, unit="min"),
                    _f("keep_off_vacancy_minutes", "number", "Keep off ends after vacancy", "Under Entities, keep off ends once every presence sensor of the zone has read off this long. Under Helpers and Mirror the room controllers end it.", min=1, max=1440, step=1, unit="min"),
                    _f("keep_on_vacancy_minutes", "number", "Keep on ends after vacancy", "Under Entities, keep on ends once every presence sensor of the zone has read off this long. Under Helpers and Mirror the room controllers end it.", min=1, max=1440, step=1, unit="min"),
                    _f("scene_pick_timeout", "number", "Scene pick wait", "Under Entities, a mood picked alone takes its first scene after this wait. Under Helpers and Mirror the house automations pick it.", min=1, max=3600, step=1, unit="s"),
                ],
                help_text="The integration runs these timers under Entities. Under Helpers and Mirror the room controllers still run them.",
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
            "Legacy helpers",
            [_f("legacy", "json", "Legacy helpers", "The helpers that held this area's state before. Mirror keeps them in step; Entities ignores them; the migration tools read them.")],
            help_text="Used under Helpers and Mirror. Safe to clear once the house runs on Entities.",
            advanced=True,
        ),
    ],
}

# A record the panel can start from when the catalogue lacks it. The others
# have required house facts, so the panel offers a JSON box instead.

_BLANKS = {"lut": LutSettings, "sleep": SleepSettings, "panel": PanelSettings, "state": StateSettings}


def areas_help() -> dict[str, Any]:
    return copy.deepcopy(AREAS_HELP)


def defaults_help() -> dict[str, dict[str, Any]]:
    """The help table, with a `blank` record where one exists."""
    out = copy.deepcopy(DEFAULTS_HELP)
    for key, record_type in _BLANKS.items():
        out[key]["blank"] = record_type().to_dict()
    return out
