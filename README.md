# Scene Lighting

A Home Assistant custom integration that paints rooms from a catalogue of moods and scenes.

## Status

Early and built for one house. Expect breaking changes. Requires Home Assistant Core 2026.12 or later.

## What it does

| Part | Role |
|---|---|
| Catalogue | Moods, scenes, WLED role maps and house defaults, kept in Home Assistant storage |
| Resolvers | Turn a mood and scene into a scene preset and WLED effect settings |
| Painters | Adaptive (sun-driven) paint, scene paint, glow, Sleep and resume for an area |
| WLED layer | Master wake order, exact presets, per-role effects and palettes |
| Label profiles | Per-light limits read from entity labels |
| Sleep baseline | Re-sends a light that turns on during Sleep at its Sleep level |
| Panel | Admin-only sidebar panel that edits the catalogue and per-light labels |

## Install with HACS

1. In HACS, open the menu and choose **Custom repositories**.
2. Add `https://github.com/jincheng95/scene_lighting` with type **Integration**.
3. Download **Scene Lighting** and restart Home Assistant.
4. Add the integration under **Settings → Devices & services**.

The catalogue starts empty. Fill it in the **Scene Lighting** sidebar panel, or import YAML on the panel's Import / export tab.

## Light labels

The integration reads these labels from the entity registry on every paint. The panel's Lights tab edits them with one control per class.

| Label | Effect |
|---|---|
| `bri_ceiling_<20-100>` | Caps brightness in adaptive and palette paints |
| `bri_floor_<1-100>` | Lifts a lit light to at least this level |
| `task_floor_<1-100>` | Keeps a brightness-only light on in colour scenes |
| `ct_scale_<1-100>` | Scales brightness in adaptive paints |
| `ct_shift_<K>` | Paints the light warmer than the adaptive target |
| `lut_correction_<1500-7000>` | Names the Kelvin of an RGBW strip's white die |

A value outside its range is ignored. Two labels of one class on a light switch that class off for the light.

## Services

Every service is listed with its fields under **Developer tools → Actions**, domain `scene_lighting`.

## Bare turn-on

`defaults.state.adopt_bare_turn_on` (off by default) makes a plain `light.turn_on` follow the area's mood and scene.

| Case | What the light gets |
|---|---|
| Adaptive mood | The scene's level and colour temperature, with the light's labels and LUT |
| Adaptive, Sleep | The Sleep baseline |
| Colour scene, colour light | The scene preset applied to that light at the scene's level |
| Colour scene, brightness-only light | The scene's warm level; a light the scene leaves dark keeps the plain turn-on |
| WLED master, WLED segment in a colour scene, group, `light_no_auto` light | The plain turn-on |

- Only a light that reads `off` in a zone of a lighting area is taken.
- A call with a level, colour or effect passes unchanged. A `transition` rides along.
- The integration's own calls and calls during a running paint pass unchanged.
- A call that names several lights is split: taken lights get their own calls, the rest go on in one call.
- The Sleep baseline listener stands down while the switch is on.
- An off paint under Sleep sets the Sleep level only on lit lights that stay on. Without the switch it also sets it on lit lights about to go dark, so that a later plain turn-on comes up dim; that shows as a warm flash before the lights go off.
- Home Assistant has no public hook for this. The integration replaces the registered `light.turn_on` handler and restores it on unload. An error inside the wrapper sends the call on unchanged.
