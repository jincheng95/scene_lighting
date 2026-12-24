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

`defaults.state.adopt_bare_turn_on` (off by default) makes a plain `light.turn_on` or `light.toggle` follow the area's mood and scene.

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
- A call that names several lights is split. Taken lights get their own calls first, then the rest go on in one call.
- A light switched on at the device never reaches the wrapper. The Sleep baseline listener keeps running and corrects every light the area's scenes paint.
- An off paint under Sleep sets the Sleep level only on lit lights that stay on. Without the switch it also sets it on lit lights about to go dark, so that a later plain turn-on comes up dim; that shows as a warm flash before the lights go off.
- Home Assistant has no public hook for this. The integration replaces the registered `light.turn_on` and `light.toggle` handlers and restores them on unload. An error while planning sends the call on unchanged, and an error while painting one light sends that light a plain turn-on.

## Resend to missed lights

A Zigbee or Wi-Fi light can lose one command while its neighbours take theirs. The integration compares each light it commanded with what the light reports, and resends the command on a miss.

| Step | When |
|---|---|
| First check | 8 s after the command and its transition, because cloud lights and slow bulbs report late |
| Next checks | 12 s after the first resend, 20 s after the second and the third |
| Give up | After 3 resends, with one warning in the log |

- Compared: on or off, brightness, colour temperature, and hue and saturation. Effects are not compared.
- Commands that count: every light call of the integration, and each colour `scene_presets` sends for its scenes. A resend repeats the same colour, at transition 0.
- A newer command, a change by a user or an automation, or a light that has shown the command once ends the check. A light switched at the wall after it matched the command stays as it is.
- A light that takes a command its own way, such as a clipped colour, gets one resend and then keeps its look.
- A light that becomes unavailable is not resent to.
- WLED lights and groups are left out.
- A running paint in the light's area postpones the resend by 8 s.
- The decision log files each resend as `resend_missed` with the lights and the attempt.

## Reset lighting

The integration tracks, per zone, which lights still look as the last paint left them.

| Piece | What it is |
|---|---|
| Baseline | Per light, the state it reported while a painter ran for its zone and for 10 s after. A report that carries a user's or an automation's own context is compared, never taken as baseline |
| Changed light | A light whose later report differs from its baseline beyond a tolerance |
| `button.<zone>_reset_lighting` | Sends each changed light back to its baseline. Unavailable while no light is changed |
| `binary_sensor.<zone>_lighting_changed` | On while some light is changed. Attribute `lights` lists them |
| `scene_lighting.reset_area_lighting` | The same reset by lighting area key or HA area |

- A reset sends `light.turn_off`, or `light.turn_on` with the baseline's brightness, colour and effect. It applies no scene preset, so no light draws a new colour.
- Tolerances: brightness 8 of 255, 150 K, 6 on hue and saturation, 12 per RGBW channel.
- Tracked lights are the area painter's pools: the zone's Magic Areas lights less the labelled-out ones, WLED masters, role segments and the Sleep set.
- A reset never writes a baseline. A light stays changed until it reports its baseline again, and a light that becomes unavailable drops off the list.
- A reset waits up to 15 s for a running paint to end.
- A bare turn-on the integration adopted counts as a change, because no paint asked for it.
- While a colour scene rotates its colours on a timer, only on/off and brightness are compared and restored.
- Baselines live in memory and outlive an entry reload. After a restart each light's first state is its baseline.
- A light that reports its painted state later than 10 s after the paint, without a context, reads as changed until the next paint.
- A WLED segment goes back to its colour, brightness and effect. Palette and speed are not restored.

## Active lights

`sensor.<area>[_<zone>]_active_lights` counts the zone's lit light devices.

| Field | Value |
|---|---|
| State | Lit devices. A WLED strip counts once, whatever its master and segments do |
| `device_ids` | Device registry ids of the lit devices. A light without a device stands under its entity id |
| `entity_ids` | Every lit light, WLED segments included |
| `entity_count` | The length of `entity_ids` |
| `device_count` | Every light device in the zone, lit or dark |

- The zone's lights are the single `light.*` entities whose area, or whose device's area, is the zone. Light groups are left out.
- Lights labelled out of automation still count, because the sensor reports what is lit.

`scene_lighting.set_area_lights {area_name, state}` holds an area's lights on or off.

- It raises one of the zone's keep switches and clears the other, as the override toggle does. The area controller then paints or darkens the zone.
- A zone that already has a lit device is left alone for `on`, and a zone with none is left alone for `off`.
- The response lists `on`, `off` or `unchanged` per zone.
- `scene_lighting.apply_area_lighting` remains the direct painter call. It sets no keep switch, so the controller's next presence change can undo it.

## Scene image sizes

A dashboard loads a scene's picture from `/api/scene_lighting/image/<size>/<scene>`, where the size is `thumb`, `hero` or `full`. The query picks any other size, as in `?width=800` or `?width=800&height=400`.

- Once a size was asked for five scenes, the integration renders it for every scene in the background
- A daily check drops a size nobody asked for in 90 days and deletes its files
- Browsers keep a picture for 5 minutes. Add `?v=<revision>` with the scene's current revision and they keep it for a year
- Any signed-in user's dashboard gets the revisions from the websocket subscription `scene_lighting/images/subscribe`, at once and again after a change
- The learned sizes share a budget of 16 million pixels per scene. A size that does not fit renders on its first request
