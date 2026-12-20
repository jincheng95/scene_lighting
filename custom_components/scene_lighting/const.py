"""Constants for the scene_lighting integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "scene_lighting"
TITLE: Final = "Scene Lighting"

STORAGE_KEY: Final = f"{DOMAIN}.catalogue"
STORAGE_VERSION: Final = 1
STORAGE_MINOR_VERSION: Final = 1

# Catalogue sections, in export order.

SECTION_MOODS: Final = "moods"
SECTION_SCENES: Final = "scenes"
SECTION_WLED_ROLES: Final = "wled_roles"
SECTION_DEFAULTS: Final = "defaults"
SECTION_AREAS: Final = "areas"
SECTIONS: Final = (SECTION_MOODS, SECTION_SCENES, SECTION_WLED_ROLES, SECTION_DEFAULTS, SECTION_AREAS)

# Where per-area state lives. `helpers` reads and writes the house's helper
# entities, `mirror` keeps the integration's entities and the helpers in step,
# `entities` uses the integration's entities alone.

BACKEND_HELPERS: Final = "helpers"
BACKEND_MIRROR: Final = "mirror"
BACKEND_ENTITIES: Final = "entities"
BACKENDS: Final = (BACKEND_HELPERS, BACKEND_MIRROR, BACKEND_ENTITIES)

STATE_STORAGE_KEY: Final = f"{DOMAIN}.area_state"
STATE_STORAGE_VERSION: Final = 1

# Entity platforms for the per-area entities.

PLATFORMS: Final = ("binary_sensor", "button", "number", "select", "sensor", "switch")

# WLED segment roles, in the order the role map lists them.

ROLES: Final = ("featured", "ambient", "functional")

SERVICE_RESOLVE_SCENE_PRESET: Final = "resolve_scene_preset"
SERVICE_RESOLVE_WLED_SCENE_EFFECT: Final = "resolve_wled_scene_effect"
SERVICE_RESOLVE_WLED_PRESET: Final = "resolve_wled_preset"

# Painter services, keyed by the live script each one replaces.

PAINTER_SERVICES: Final = {
    "paint_adaptive_lighting": "paint_adaptive",
    "paint_area_matter_adaptive": "paint_area_matter_adaptive",
    "apply_scene_preset_body": "apply_scene_preset_body",
    "apply_magic_area_lighting": "apply_area_lighting",
    "apply_wled_area": "apply_wled_area",
    "wled_exact_preset_release": "wled_exact_preset_release",
    "verify_area_lights_off": "verify_area_lights_off",
    "start_dynamic_scene_async": "start_dynamic_scene",
}

# Area state services, keyed by the live script each one replaces. They keep
# the script names.

AREA_STATE_SERVICES: Final = {
    key: key
    for key in (
        "set_area_mood_scene",
        "toggle_light_with_override_booleans",
        "randomize_area_scene",
        "scene_browser_apply",
        "scene_browser_randomize",
        "scene_browser_randomize_favourites",
        "scene_browser_select_occupied",
    )
}

# Services the controllers call against the integration's area state. No
# script stands behind them.

STATE_SERVICES: Final = (
    "set_area_state",
    "set_keep_override",
    "set_area_lights",
    "get_area_inputs",
    "restore_pre_sleep",
    "get_wled_bookkeeping",
    "set_wled_bookkeeping",
)

# Every ported script and its service, for the shims and the engine switch.

PORTED_SERVICES: Final = {**PAINTER_SERVICES, **AREA_STATE_SERVICES}

# Pipeline vocabulary: the mood that paints from the sun, its fallback scene
# and the scene that means a night light.

MOOD_ADAPTIVE: Final = "Adaptive"
SCENE_DEFAULT: Final = "Ambient"
SCENE_SLEEP: Final = "Sleep"

# Moods whose scenes the painters compute from the sun and the bound rows.
# They have no scene records and take no WLED role map.

COMPUTED_MOODS: Final = (MOOD_ADAPTIVE,)

# Glow: an Adaptive paint divides and clamps its level, a scene paint clamps
# the preset brightness on the 0-255 scale, and a CT light dims its warm level.

GLOW_DIVISOR: Final = 5
GLOW_CLAMP_PCT: Final = (5, 20)
GLOW_SCENE_CLAMP: Final = (13, 51)

# The RGB boost never paints a scene below this level on the 0-255 scale.

SCENE_BOOST_FLOOR: Final = 13
