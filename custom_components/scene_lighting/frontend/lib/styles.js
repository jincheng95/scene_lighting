// Panel stylesheet. Theme variables only: HA variables first, then
// --md-sys-* where HA has none. Washes mix a state colour into the card
// background and keep text on --primary-text-color.

export const STYLES = `
:host {
  display: block;
  height: 100%;
  background: var(--primary-background-color);
  color: var(--primary-text-color);
  font-family: var(--ha-font-family-body, var(--paper-font-body1_-_font-family, inherit));
  font-size: var(--ha-font-size-m);
  line-height: var(--ha-line-height-normal);
  --sl-gap: var(--ha-space-4);
  --sl-radius: var(--ha-border-radius-md);
  --sl-card: var(--ha-card-background, var(--card-background-color));
  --sl-ink-primary: color-mix(in srgb, var(--primary-color) 45%, var(--primary-text-color));
  --sl-wash-primary: color-mix(in srgb, var(--primary-color) 18%, var(--sl-card));
  --sl-wash-warning: color-mix(in srgb, var(--warning-color) 22%, var(--sl-card));
  --sl-wash-error: color-mix(in srgb, var(--error-color) 18%, var(--sl-card));
  --sl-wash-success: color-mix(in srgb, var(--success-color) 18%, var(--sl-card));
  --sl-mono: var(--ha-font-family-code, monospace);
}
* { box-sizing: border-box; }

.toolbar {
  position: sticky; top: 0; z-index: 2;
  display: flex; align-items: center; gap: var(--ha-space-2);
  height: var(--header-height, 56px);
  padding: 0 var(--ha-space-4);
  background: var(--app-header-background-color);
  color: var(--app-header-text-color);
  border-bottom: var(--app-header-border-bottom, none);
}
.toolbar .title { font-size: var(--ha-font-size-xl); font-weight: var(--ha-font-weight-normal); flex: 1; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.icon-button {
  display: inline-flex; align-items: center; justify-content: center;
  width: var(--ha-space-10); height: var(--ha-space-10);
  border: none; border-radius: var(--md-sys-shape-corner-full, var(--ha-border-radius-circle));
  background: transparent; color: inherit; cursor: pointer;
}
.icon-button:hover { background: color-mix(in srgb, currentColor 12%, transparent); }
.icon-button svg { width: var(--ha-space-6); height: var(--ha-space-6); fill: currentColor; }

/* HA's own sidebar handles the menu on a wide page. */
:host(:not([narrow])) .menu-button { display: none; }

.tabs {
  position: sticky; top: var(--header-height, 56px); z-index: 1;
  display: flex; gap: var(--ha-space-1); overflow-x: auto;
  padding: 0 var(--ha-space-2);
  background: var(--sl-card);
  border-bottom: 1px solid var(--divider-color);
  scrollbar-width: none;
}
.tab {
  flex: none; border: none; background: none; cursor: pointer;
  padding: var(--ha-space-3) var(--ha-space-4);
  color: var(--secondary-text-color);
  font: inherit; font-weight: var(--ha-font-weight-medium);
  border-bottom: 2px solid transparent;
}
.tab[aria-selected="true"] { color: var(--sl-ink-primary); border-bottom-color: var(--primary-color); }
.tab:hover { background: color-mix(in srgb, var(--primary-text-color) 6%, transparent); }

:host([narrow]) .tab { padding-inline: var(--ha-space-1); flex: 1 0 auto; text-align: center; }
:host([narrow]) .hint, :host([narrow]) .row > input[type="search"] { flex-basis: 100%; }

.fold.card { scroll-margin-top: calc(var(--header-height, 56px) + var(--ha-space-10) + var(--ha-space-6)); }
.content { padding: var(--sl-gap); max-width: 1200px; margin: 0 auto; }
:host([narrow]) .content { padding: var(--ha-space-2); }

.card {
  background: var(--sl-card);
  border-radius: var(--ha-card-border-radius, var(--sl-radius));
  box-shadow: var(--ha-card-box-shadow, none);
  border: var(--ha-card-border-width, 1px) solid var(--ha-card-border-color, var(--divider-color));
  padding: var(--ha-space-4);
  margin-bottom: var(--sl-gap);
}
.card h2, .card h3 { margin: 0 0 var(--ha-space-3); font-weight: var(--ha-font-weight-medium); }
.card h2 { font-size: var(--ha-font-size-l); }
.card h3 { font-size: var(--ha-font-size-m); }
.muted, .help { color: var(--secondary-text-color); font-size: var(--ha-font-size-s); }
.help { display: block; margin-top: var(--ha-space-1); }
.live { margin-top: var(--ha-space-2); }
.live .banner { margin: 0; }
.live:empty { display: none; }
code { font-family: var(--sl-mono); font-size: 0.92em; background: color-mix(in srgb, var(--primary-text-color) 8%, transparent); padding: 0 var(--ha-space-1); border-radius: var(--ha-border-radius-sm); }
pre { font-family: var(--sl-mono); font-size: var(--ha-font-size-s); white-space: pre-wrap; word-break: break-word; margin: 0; }

.row { display: flex; flex-wrap: wrap; align-items: center; gap: var(--ha-space-2); }
.row.spread { justify-content: space-between; }
.card .row > h2, .card .row > h3, .zone h4.row { margin-bottom: 0; }
.grow { flex: 1; min-width: 0; }
.grid { display: grid; gap: var(--ha-space-3); grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); }
.split { display: grid; gap: var(--sl-gap); grid-template-columns: minmax(260px, 340px) 1fr; align-items: start; }
:host([narrow]) .split { grid-template-columns: 1fr; }
.stack > * + * { margin-top: var(--ha-space-3); }

.field { display: block; margin-bottom: var(--ha-space-3); }
.field-label { display: block; font-size: var(--ha-font-size-s); color: var(--secondary-text-color); margin-bottom: var(--ha-space-1); }
input[type="text"], input[type="number"], input[type="search"], input[type="time"], select, textarea {
  font: inherit; color: var(--primary-text-color);
  background: var(--input-fill-color, var(--secondary-background-color));
  border: 1px solid var(--input-idle-line-color, var(--divider-color));
  border-radius: var(--ha-border-radius-sm);
  padding: var(--ha-space-2) var(--ha-space-3);
  min-height: var(--ha-space-10);
  max-width: 100%;
}
input[type="number"] { width: 7em; }
input:focus-visible, select:focus-visible, textarea:focus-visible, button:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 1px; }
textarea { width: 100%; font-family: var(--sl-mono); font-size: var(--ha-font-size-s); min-height: 12em; resize: vertical; }
input[type="range"] { accent-color: var(--primary-color); flex: 1; min-width: 120px; }
input[type="checkbox"] { accent-color: var(--primary-color); width: var(--ha-space-5); height: var(--ha-space-5); }
input[type="color"] { width: var(--ha-space-10); height: var(--ha-space-10); padding: 0; border: 1px solid var(--divider-color); border-radius: var(--ha-border-radius-sm); background: none; }
.invalid-input { border-color: var(--error-color) !important; }
.field-error { display: block; color: color-mix(in srgb, var(--error-color) 55%, var(--primary-text-color)); font-size: var(--ha-font-size-s); margin-top: var(--ha-space-1); }

button.btn {
  font: inherit; font-weight: var(--ha-font-weight-medium);
  border-radius: var(--ha-border-radius-pill, var(--md-sys-shape-corner-full));
  padding: var(--ha-space-2) var(--ha-space-4);
  min-height: var(--ha-space-9);
  cursor: pointer;
  border: 1px solid var(--divider-color);
  background: var(--sl-card); color: var(--primary-text-color);
}
button.btn:hover:not(:disabled) { background: color-mix(in srgb, var(--primary-text-color) 6%, var(--sl-card)); }
button.btn.primary { background: var(--primary-color); color: var(--text-primary-color); border-color: var(--primary-color); }
button.btn.primary:hover:not(:disabled) { background: color-mix(in srgb, var(--primary-color) 88%, var(--primary-text-color)); }
button.btn.danger { color: color-mix(in srgb, var(--error-color) 55%, var(--primary-text-color)); border-color: color-mix(in srgb, var(--error-color) 50%, var(--divider-color)); }
button.btn.small { padding: var(--ha-space-1) var(--ha-space-3); min-height: var(--ha-space-8); font-size: var(--ha-font-size-s); }
button:disabled { opacity: 0.5; cursor: default; }

.banner { border-radius: var(--sl-radius); padding: var(--ha-space-3) var(--ha-space-4); margin-bottom: var(--ha-space-3); color: var(--primary-text-color); }
.banner ul { margin: 0; padding-left: var(--ha-space-5); }
.banner.error { background: var(--sl-wash-error); border-left: 4px solid var(--error-color); }
.banner.warning { background: var(--sl-wash-warning); border-left: 4px solid var(--warning-color); }
.banner.info { background: var(--sl-wash-primary); border-left: 4px solid var(--primary-color); }
.banner.success { background: var(--sl-wash-success); border-left: 4px solid var(--success-color); }

[hidden] { display: none !important; }

.chip {
  display: inline-flex; align-items: center; gap: var(--ha-space-1);
  padding: 0 var(--ha-space-2); min-height: var(--ha-space-6);
  border-radius: var(--ha-border-radius-pill, var(--md-sys-shape-corner-full));
  font-size: var(--ha-font-size-xs); font-weight: var(--ha-font-weight-medium);
  background: color-mix(in srgb, var(--primary-text-color) 8%, var(--sl-card));
  color: var(--primary-text-color);
  white-space: nowrap;
}
.chip.primary { background: var(--sl-wash-primary); }
.chip.warning { background: var(--sl-wash-warning); }
.chip.error { background: var(--sl-wash-error); }

.list { list-style: none; margin: 0; padding: 0; }
.list-item {
  display: flex; align-items: center; gap: var(--ha-space-2);
  width: 100%; text-align: left; font: inherit; color: inherit;
  padding: var(--ha-space-2) var(--ha-space-3);
  border: none; border-radius: var(--ha-border-radius-sm);
  background: none; cursor: pointer;
}
.list-item:hover { background: color-mix(in srgb, var(--primary-text-color) 6%, transparent); }
.list-item[aria-current="true"] { background: var(--sl-wash-primary); }
.list-item .sub { display: block; color: var(--secondary-text-color); font-size: var(--ha-font-size-xs); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.group-title, .card h3.group-title { margin: var(--ha-space-4) 0 var(--ha-space-1); font-size: var(--ha-font-size-xs); font-weight: var(--ha-font-weight-bold); color: var(--secondary-text-color); text-transform: uppercase; letter-spacing: 0.06em; }

.swatches { display: inline-flex; gap: 2px; flex: none; }
.swatch { display: inline-block; width: var(--ha-space-4); height: var(--ha-space-4); border-radius: var(--ha-border-radius-sm); border: 1px solid var(--divider-color); }
.swatch.big { width: var(--ha-space-8); height: var(--ha-space-8); }

.scene-row { display: flex; align-items: center; gap: var(--ha-space-3); }
.scene-row .name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

.class-control { padding: var(--ha-space-3) 0; border-top: 1px solid var(--divider-color); }
.class-control:first-of-type { border-top: none; }
.class-control .head { display: flex; align-items: center; gap: var(--ha-space-2); flex-wrap: wrap; }
.class-control .title { font-weight: var(--ha-font-weight-medium); flex: 1; min-width: 10em; }
.class-control .readout { font-variant-numeric: tabular-nums; min-width: 5em; text-align: right; }
.class-control .slider { display: flex; align-items: center; gap: var(--ha-space-2); margin-top: var(--ha-space-2); }
.class-control.busy { opacity: 0.6; }

.class-control .help { margin-top: 0; }
.label-tag { font-family: var(--sl-mono); font-size: var(--ha-font-size-xs); color: var(--secondary-text-color); }

.switch { position: relative; display: inline-flex; align-items: center; gap: var(--ha-space-2); cursor: pointer; }
input.toggle {
  appearance: none; -webkit-appearance: none; margin: 0; flex: none; cursor: pointer;
  width: var(--ha-space-9); height: var(--ha-space-5);
  border-radius: var(--ha-border-radius-pill, var(--md-sys-shape-corner-full));
  background-color: var(--switch-unchecked-track-color, var(--disabled-text-color));
  background-image: radial-gradient(circle calc(var(--ha-space-2) - 1px) at calc(var(--ha-space-5) / 2) 50%, var(--switch-unchecked-button-color, var(--sl-card)) 98%, transparent);
  transition: background-color 0.15s;
}
input.toggle:checked {
  background-color: var(--switch-checked-track-color, var(--primary-color));
  background-image: radial-gradient(circle calc(var(--ha-space-2) - 1px) at calc(100% - var(--ha-space-5) / 2) 50%, var(--switch-checked-button-color, var(--text-primary-color)) 98%, transparent);
}
input.toggle:disabled { cursor: default; }

.fold > .fold-title { margin: 0; font-size: inherit; font-weight: inherit; }
.fold-head {
  display: flex; align-items: center; gap: var(--ha-space-2); width: 100%;
  border: none; background: none; color: inherit; font: inherit; text-align: left; cursor: pointer;
  padding: var(--ha-space-1) 0; border-radius: var(--ha-border-radius-sm);
}
.fold-head:hover { background: color-mix(in srgb, var(--primary-text-color) 6%, transparent); }
.fold > .fold-title .fold-head { font-weight: var(--ha-font-weight-medium); }
.fold:not(.card) + .fold:not(.card) { margin-top: var(--ha-space-2); }
.fold-head .chevron { display: inline-flex; flex: none; width: var(--ha-space-6); height: var(--ha-space-6); color: var(--secondary-text-color); transition: transform 0.15s; }
.fold-head .chevron svg { width: 100%; height: 100%; fill: currentColor; }
.fold-head[aria-expanded="false"] .chevron { transform: rotate(-90deg); }
.fold-head .grow { min-width: 0; }
:host([narrow]) .fold.card > .fold-title .fold-head { flex-wrap: wrap; }
:host([narrow]) .fold.card > .fold-title .grow { flex-basis: 10em; }
.card > .fold-title .fold-head { font-size: var(--ha-font-size-l); font-weight: var(--ha-font-weight-medium); }
.fold-body { padding-top: var(--ha-space-2); }
.fold-body[hidden] { display: none; }
.fold-group > .fold-title .fold-head { font-size: var(--ha-font-size-xs); font-weight: var(--ha-font-weight-bold); color: var(--secondary-text-color); text-transform: uppercase; letter-spacing: 0.06em; margin-top: var(--ha-space-2); }
.fold.advanced > .fold-title .fold-head { color: var(--secondary-text-color); }
.fold-all { margin-left: auto; }

.icon-box { display: inline-flex; align-items: center; justify-content: center; flex: none; width: var(--ha-space-6); height: var(--ha-space-6); color: var(--secondary-text-color); --mdc-icon-size: var(--ha-space-6); }
.icon-box svg { width: 100%; height: 100%; fill: currentColor; }
.fold-group .icon-box { width: var(--ha-space-5); height: var(--ha-space-5); --mdc-icon-size: var(--ha-space-5); }

.fold-title.has-aside { display: flex; align-items: center; gap: var(--ha-space-2); }
.fold-title.has-aside .fold-head { flex: 1; min-width: 0; }
.fold.card > .fold-title .icon-box, .floor-title .icon-box { color: var(--sl-ink-primary); }
.floor-title { display: flex; align-items: center; gap: var(--ha-space-2); margin: var(--ha-space-5) 0 var(--ha-space-2); font-size: var(--ha-font-size-l); font-weight: var(--ha-font-weight-medium); }

.chip .icon-box, .btn .icon-box { width: var(--ha-space-4); height: var(--ha-space-4); --mdc-icon-size: var(--ha-space-4); color: inherit; }
button.chip.link { border: 1px solid var(--divider-color); font-family: inherit; min-height: var(--ha-space-8); padding: 0 var(--ha-space-3); font-size: var(--ha-font-size-s); cursor: pointer; max-width: 100%; }
button.chip.link:hover { background: var(--sl-wash-primary); border-color: var(--primary-color); }
button.btn.with-icon { display: inline-flex; align-items: center; gap: var(--ha-space-1); }

.go { display: inline-flex; flex: none; width: var(--ha-space-4); height: var(--ha-space-4); }
.go svg { width: 100%; height: 100%; fill: currentColor; }
.go-link { display: inline-flex; align-items: center; justify-content: center; flex: none; width: var(--ha-space-8); height: var(--ha-space-8); padding: 0; border: none; border-radius: var(--ha-border-radius-circle); background: none; color: var(--sl-ink-primary); cursor: pointer; }
.go-link .go { width: var(--ha-space-5); height: var(--ha-space-5); }
.go-link:hover { background: color-mix(in srgb, var(--primary-text-color) 8%, transparent); }
.with-link { display: flex; align-items: center; gap: var(--ha-space-1); }
.with-link select { min-width: 0; }
.fold.collapsed { cursor: pointer; }
.fold.card.collapsed:hover { border-color: color-mix(in srgb, var(--primary-color) 50%, var(--divider-color)); }
.fold-group > .fold-title { margin-top: var(--ha-space-2); }
.fold-group > .fold-title.has-aside { gap: 0; cursor: pointer; }
.fold-group > .fold-title.has-aside .fold-head { flex: 0 1 auto; width: auto; margin-top: 0; }
.fold-tail { margin-left: auto; }
.place-links { align-self: center; }

.filters { display: grid; grid-template-columns: 1fr 1fr; gap: var(--ha-space-2); margin: var(--ha-space-2) 0; }
.filter-chips { grid-column: 1 / -1; display: flex; flex-wrap: wrap; gap: var(--ha-space-1); }
button.chip.pick { border: 1px solid var(--divider-color); font-family: inherit; font-size: var(--ha-font-size-s); min-height: var(--ha-space-8); padding: 0 var(--ha-space-3); cursor: pointer; }
button.chip.pick[aria-pressed="true"] { background: var(--sl-wash-primary); border-color: var(--primary-color); }
.white-filter { margin-top: var(--ha-space-2); }
.white-filter .slider { display: flex; align-items: center; gap: var(--ha-space-2); }
.filters select { width: 100%; min-width: 0; }

.levels { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: var(--ha-space-1) var(--ha-space-3); padding: var(--ha-space-3) 0; border-top: 1px solid var(--divider-color); }
.levels.busy { opacity: 0.6; }
.levels:first-child { border-top: none; }
.levels .title { font-weight: var(--ha-font-weight-medium); }
.levels .detail { grid-column: 2; min-width: 0; }
.level-ends { display: flex; justify-content: space-between; gap: var(--ha-space-2); font-variant-numeric: tabular-nums; }
.level-ends .unset { color: var(--secondary-text-color); }

.dual { position: relative; height: var(--ha-space-10); }
.dual-track { position: absolute; left: 0; right: 0; top: 50%; height: var(--ha-space-1); transform: translateY(-50%); border-radius: var(--ha-border-radius-pill, var(--md-sys-shape-corner-full));
  background: linear-gradient(to right, var(--divider-color) var(--low), var(--primary-color) var(--low), var(--primary-color) var(--high), var(--divider-color) var(--high)); }
.dual input[type="range"] { position: absolute; inset: 0; width: 100%; height: 100%; margin: 0; min-width: 0; appearance: none; -webkit-appearance: none; background: none; pointer-events: none; }
.dual input.front { z-index: 1; }
.dual input::-webkit-slider-runnable-track { background: none; }
.dual input::-moz-range-track { background: none; }
.dual input::-webkit-slider-thumb { -webkit-appearance: none; pointer-events: auto; cursor: grab; width: var(--ha-space-6); height: var(--ha-space-6); border-radius: var(--ha-border-radius-circle); background: var(--primary-color); border: 2px solid var(--sl-card); }
.dual input::-moz-range-thumb { pointer-events: auto; cursor: grab; width: var(--ha-space-5); height: var(--ha-space-5); border-radius: var(--ha-border-radius-circle); background: var(--primary-color); border: 2px solid var(--sl-card); }
.dual input:focus-visible { outline: none; }
.dual input:focus-visible::-webkit-slider-thumb { outline: 2px solid var(--primary-text-color); outline-offset: 1px; }
.dual input:focus-visible::-moz-range-thumb { outline: 2px solid var(--primary-text-color); outline-offset: 1px; }

.light-group { padding: var(--ha-space-3) 0; border-top: 1px solid var(--divider-color); }
.light-group > .row > .name { font-weight: var(--ha-font-weight-medium); }
.light-group p { margin: var(--ha-space-1) 0 var(--ha-space-2); }
.pick-list { max-height: calc(var(--ha-space-10) * 8); overflow: auto; margin: var(--ha-space-2) 0; border: 1px solid var(--divider-color); border-radius: var(--ha-border-radius-sm); }
:host(:not([narrow])) .pick-list { max-height: max(calc(var(--ha-space-10) * 8), 65dvh); }
.pick-head { position: sticky; top: 0; z-index: 1; padding: var(--ha-space-1) var(--ha-space-3); background: var(--sl-card); color: var(--secondary-text-color); font-size: var(--ha-font-size-s); font-weight: var(--ha-font-weight-medium); border-bottom: 1px solid var(--divider-color); }
.pick-list label { display: flex; align-items: center; gap: var(--ha-space-2); padding: var(--ha-space-2) var(--ha-space-3); cursor: pointer; min-height: var(--ha-space-10); }
.pick-list label:hover { background: color-mix(in srgb, var(--primary-text-color) 6%, transparent); }
.pick-list .sub { display: block; color: var(--secondary-text-color); font-size: var(--ha-font-size-xs); overflow: hidden; text-overflow: ellipsis; }

.month-day { display: inline-flex; gap: var(--ha-space-1); }
.mood-row { display: flex; flex-wrap: wrap; align-items: center; gap: var(--ha-space-2) var(--ha-space-3); padding: var(--ha-space-2) 0; border-top: 1px solid var(--divider-color); }
.mood-row > .name { flex: 1; min-width: 8em; }
.mood-field { align-self: center; }
.mood-row ha-icon-picker { width: min(100%, 18em); }

.thumb {
  display: inline-block; flex: none; overflow: hidden;
  width: calc(var(--ha-space-10) * 1.5); aspect-ratio: 262 / 174;
  border-radius: var(--ha-border-radius-sm);
  background: color-mix(in srgb, var(--primary-text-color) 8%, var(--sl-card));
}
.thumb.big { width: calc(var(--ha-space-10) * 4); }
.thumb img { display: block; width: 100%; height: 100%; object-fit: cover; }
.contents { display: contents; }

.image-previews { align-items: flex-end; }
.image-preview { display: flex; flex-direction: column; min-width: 0; }
.image-preview:has(.hero-box) { flex: 1 1 calc(var(--ha-space-10) * 7); max-width: calc(var(--ha-space-10) * 12); }
.image-preview .hero-box { flex: none; width: 100%; }
.art-pick { display: inline-flex; align-items: center; gap: var(--ha-space-2); width: calc(var(--ha-space-10) * 4); padding: var(--ha-space-1); border: 1px solid var(--divider-color); border-radius: var(--ha-border-radius-md); background: none; color: inherit; font: inherit; font-size: var(--ha-font-size-s); cursor: pointer; }
.art-pick:hover, .art-pick[aria-expanded="true"] { background: var(--sl-wash-primary); border-color: var(--primary-color); }
.mood-row .style-tiles { flex-basis: 100%; }
.mood-row.picking { scroll-margin-top: calc(var(--header-height, 56px) + var(--ha-space-10) + var(--ha-space-6)); }
.hero-box {
  display: block; flex: 1 1 calc(var(--ha-space-10) * 8); max-width: calc(var(--ha-space-10) * 12); overflow: hidden;
  aspect-ratio: 16 / 9; border-radius: var(--ha-border-radius-md);
  background: color-mix(in srgb, var(--primary-text-color) 8%, var(--sl-card));
}
.hero-box img { display: block; width: 100%; height: 100%; object-fit: cover; }
.thumb.crop { width: calc(var(--ha-space-10) * 3); }
.thumb.close { position: relative; }
.thumb.close img { position: absolute; max-width: none; object-fit: fill; }
.framing { margin-bottom: var(--ha-space-2); }
.zoom { flex-wrap: nowrap; }
.focal-inputs .zoom input { width: calc(var(--ha-space-10) * 4); }
.style-tiles { display: flex; flex-wrap: wrap; gap: var(--ha-space-2); }
.style-tile {
  display: inline-flex; flex-direction: column; gap: var(--ha-space-1); align-items: center;
  padding: var(--ha-space-1); border: 2px solid transparent; border-radius: var(--ha-border-radius-md);
  background: none; color: var(--primary-text-color); font: inherit; font-size: var(--ha-font-size-s); cursor: pointer;
}
.style-tile .thumb { width: calc(var(--ha-space-10) * 2.5); }
.style-tile[aria-pressed="true"] { border-color: var(--primary-color); }
.style-tile:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }
.focal-box {
  position: relative; width: 100%; max-width: calc(var(--ha-space-10) * 12); aspect-ratio: 3 / 2; cursor: crosshair;
  border-radius: var(--ha-border-radius-md); overflow: hidden;
  background: color-mix(in srgb, var(--primary-text-color) 8%, var(--sl-card));
}
.focal-box img { display: block; width: 100%; height: 100%; object-fit: contain; }
.focal-box:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }
.focal-inputs input { width: calc(var(--ha-space-10) * 2); }
.focal-mark {
  position: absolute; width: var(--ha-space-5); height: var(--ha-space-5); transform: translate(-50%, -50%); pointer-events: none;
  border: 2px solid var(--text-primary-color); border-radius: var(--ha-border-radius-circle);
  box-shadow: 0 0 0 2px var(--primary-color);
}
.thumb-mark {
  position: absolute; box-sizing: border-box; pointer-events: none;
  border: 2px solid var(--text-primary-color); border-radius: var(--ha-border-radius-sm);
  outline: 2px solid var(--primary-color); box-shadow: 0 0 0 100vmax color-mix(in srgb, var(--primary-background-color) 55%, transparent);
}
.focal-mark[hidden], .thumb-mark[hidden] { display: none; }
progress[hidden] { display: none; }
.match-table td:first-child { white-space: nowrap; }
.scene-list.hide-images .thumb, .scene-list.hide-palettes .swatches { display: none; }

.segments {
  display: inline-flex; gap: var(--ha-space-1); padding: var(--ha-space-1); margin-bottom: var(--sl-gap);
  border-radius: var(--ha-border-radius-pill, var(--md-sys-shape-corner-full));
  background: color-mix(in srgb, var(--primary-text-color) 8%, var(--sl-card));
}
.segment {
  border: none; background: none; cursor: pointer;
  font: inherit; font-weight: var(--ha-font-weight-medium); color: var(--secondary-text-color);
  padding: var(--ha-space-1) var(--ha-space-4); min-height: var(--ha-space-8);
  border-radius: var(--ha-border-radius-pill, var(--md-sys-shape-corner-full));
}
.segment[aria-pressed="true"] { background: var(--sl-card); color: var(--sl-ink-primary); }

.segments.wrap { flex-wrap: wrap; border-radius: var(--ha-border-radius-lg, var(--sl-radius)); }
.segments.flush { margin-bottom: 0; flex-wrap: wrap; border-radius: var(--ha-border-radius-lg, var(--sl-radius)); }

.icon-pick { width: calc(var(--ha-space-10) * 5); }
.playlist-actions { margin: var(--ha-space-3) 0; }
.moment { margin: var(--ha-space-3) 0; }
.time-slide { display: grid; grid-template-columns: 3em minmax(0, 1fr) 7.5em; align-items: center; gap: var(--ha-space-2); min-height: var(--ha-space-9); }
.time-slide .readout { text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }
.mode-row { margin-top: var(--ha-space-2); }

.mix-row { border-top: 1px solid var(--divider-color); padding: var(--ha-space-1) 0; }
.fold.mix-row + .fold.mix-row { margin-top: 0; }
.mix-controls { flex: none; flex-wrap: nowrap; }
.mix-row .chance { flex: none; color: var(--secondary-text-color); font-variant-numeric: tabular-nums; }
.weight { display: inline-flex; align-items: center; gap: var(--ha-space-1); color: var(--secondary-text-color); }
.weight input[type="number"] { width: 4.5em; min-height: var(--ha-space-8); padding: var(--ha-space-1) var(--ha-space-2); }
.mix-scene { padding: var(--ha-space-1) 0; }
.mix-scene .help { margin-top: 0; }
.mix-scene.out .thumb { opacity: 0.4; }
.mix-scene.out .grow { color: var(--secondary-text-color); }
.when-block { padding: var(--ha-space-2) var(--ha-space-3); margin: var(--ha-space-1) 0 var(--ha-space-2); border-left: 2px solid var(--divider-color); }
.when-block .row + .row { margin-top: var(--ha-space-2); }
.when-name { width: 3.5em; color: var(--secondary-text-color); font-size: var(--ha-font-size-s); }

.time-chart { margin: var(--ha-space-5) 0 0; --sl-empty: color-mix(in srgb, var(--primary-text-color) 7%, var(--sl-card)); }
.time-chart figcaption { font-weight: var(--ha-font-weight-medium); margin-bottom: var(--ha-space-5); }
.chart-grid { position: relative; display: grid; grid-template-columns: 6.5em minmax(0, 1fr); gap: 2px var(--ha-space-2); align-items: center; }
.row-name { grid-column: 1; font-size: var(--ha-font-size-s); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.heat { grid-column: 2; height: var(--ha-space-4); border-radius: var(--ha-border-radius-sm); }
.plot { grid-column: 2; height: calc(var(--ha-space-10) * 1.5); margin-bottom: var(--ha-space-2); background: var(--sl-empty); border-radius: var(--ha-border-radius-sm); overflow: hidden; }
.plot svg { display: block; width: 100%; height: 100%; }
.plot .band { fill: color-mix(in srgb, var(--primary-color) 28%, transparent); }
.plot .target { fill: none; stroke: var(--primary-color); stroke-width: 2; vector-effect: non-scaling-stroke; }
.cover { position: relative; grid-column: 2; align-self: stretch; cursor: crosshair; }
.cursor, .mark { position: absolute; top: 0; bottom: 0; width: 0; pointer-events: none; }
.cursor { border-left: 2px solid var(--primary-text-color); margin-left: -1px; }
.mark { border-left: 1px dashed var(--secondary-text-color); }
.mark span { position: absolute; bottom: 100%; left: 0; transform: translateX(-50%); font-size: var(--ha-font-size-xs); color: var(--secondary-text-color); white-space: nowrap; }
.axis { position: relative; grid-column: 2; height: var(--ha-space-5); font-size: var(--ha-font-size-xs); color: var(--secondary-text-color); }
.axis span { position: absolute; top: var(--ha-space-1); }
.legend { display: flex; align-items: center; justify-content: flex-end; gap: var(--ha-space-2); font-size: var(--ha-font-size-xs); color: var(--secondary-text-color); }
.legend .scale { width: calc(var(--ha-space-10) * 2); height: var(--ha-space-2); border-radius: var(--ha-border-radius-sm); background: linear-gradient(to right, color-mix(in srgb, var(--primary-color) 18%, var(--sl-empty)), var(--primary-color)); }
.tip {
  position: absolute; z-index: 1; pointer-events: none; margin: var(--ha-space-1); padding: var(--ha-space-2) var(--ha-space-3); width: max-content; max-width: 16em;
  display: flex; flex-direction: column; font-size: var(--ha-font-size-s);
  background: var(--sl-card); border: 1px solid var(--divider-color); border-radius: var(--ha-border-radius-sm); box-shadow: var(--ha-box-shadow-m, none);
}

.scene-grid {
  list-style: none; margin: 0; padding: 0;
  display: grid; gap: var(--ha-space-1);
  grid-template-columns: repeat(auto-fill, minmax(calc(var(--ha-space-10) * 2.75), 1fr));
}
.scene-tile { position: relative; min-width: 0; }
.tile-main {
  display: flex; flex-direction: column; gap: var(--ha-space-1); width: 100%;
  padding: var(--ha-space-1); border: 2px solid transparent; border-radius: var(--ha-border-radius-md);
  background: none; color: inherit; font: inherit; font-size: var(--ha-font-size-s); text-align: left; cursor: pointer;
}
.tile-main:hover { background: color-mix(in srgb, var(--primary-text-color) 6%, transparent); }
.scene-tile.found .tile-main { outline: 2px solid var(--primary-color); outline-offset: 1px; }
.scene-tile.showing .tile-main { border-color: var(--primary-color); background: var(--sl-wash-primary); }
.tile-main .thumb { width: 100%; }
.tile-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.swatches.strip { display: flex; gap: 0; height: var(--ha-space-1); border-radius: var(--ha-border-radius-sm); overflow: hidden; }
.swatches.strip .swatch { flex: 1; width: auto; height: auto; border: none; border-radius: 0; }
.scene-list.hide-images .swatches.strip { height: var(--ha-space-4); }
.tile-edit {
  position: absolute; top: var(--ha-space-2); right: var(--ha-space-2);
  width: var(--ha-space-8); height: var(--ha-space-8);
  background: var(--sl-card); color: var(--primary-text-color); opacity: 0;
}
.tile-edit:hover { background: color-mix(in srgb, var(--primary-text-color) 12%, var(--sl-card)); }
.tile-edit svg { width: var(--ha-space-5); height: var(--ha-space-5); }
.scene-tile:hover .tile-edit, .tile-edit:focus-visible { opacity: 1; }
@media (hover: none) { .tile-edit { opacity: 1; } }
.scene-list.hide-images .tile-main { padding-right: var(--ha-space-10); }
.scene-list.hide-images .tile-edit { top: 0; right: 0; }

.dialog {
  padding: 0; border: none; overflow: hidden;
  width: min(1100px, calc(100vw - var(--ha-space-8))); max-width: none;
  max-height: calc(100dvh - var(--ha-space-8));
  border-radius: var(--ha-card-border-radius, var(--sl-radius));
  background: var(--primary-background-color); color: var(--primary-text-color);
  box-shadow: var(--ha-box-shadow-l, none);
}
.dialog[open] { display: flex; flex-direction: column; }
.dialog::backdrop { background: color-mix(in srgb, var(--md-sys-color-scrim, black) 50%, transparent); }
.dialog-frame { display: flex; flex-direction: column; flex: 1; min-height: 0; }
.dialog-head {
  display: flex; align-items: center; gap: var(--ha-space-2);
  padding: var(--ha-space-2) var(--ha-space-2) var(--ha-space-2) var(--ha-space-4);
  background: var(--sl-card); border-bottom: 1px solid var(--divider-color);
}
.dialog-title { flex: 1; margin: 0; font-size: var(--ha-font-size-l); font-weight: var(--ha-font-weight-medium); }
.dialog-body { flex: 1; min-height: 0; overflow: auto; padding: var(--sl-gap); }
:host([narrow]) .dialog { width: 100vw; height: 100dvh; max-height: 100dvh; margin: 0; border-radius: 0; }
:host([narrow]) .dialog-body { padding: var(--ha-space-2); }

.row.top { align-items: flex-start; }
.row.top > .field { margin-bottom: var(--ha-space-2); }
.fold-head .sub { display: block; color: var(--secondary-text-color); font-size: var(--ha-font-size-xs); font-weight: var(--ha-font-weight-normal); }
.zone { border-top: 1px solid var(--divider-color); padding-top: var(--ha-space-3); margin-top: var(--ha-space-3); }
.zone h4 { margin: 0 0 var(--ha-space-1); font-size: var(--ha-font-size-m); font-weight: var(--ha-font-weight-medium); }
.zone p { margin: 0 0 var(--ha-space-2); }
.state-table td:first-child { white-space: nowrap; }
input.date { width: 6em; }
input.wide { width: min(100%, 28em); }
.entity-pick { display: block; width: min(100%, 32em); margin-bottom: var(--ha-space-1); }
.row > .entity-pick { flex: 1 1 18em; max-width: 32em; }
.entity-row { margin-bottom: var(--ha-space-2); }
:host([narrow]) .entity-row > .entity-pick { flex-basis: 100%; max-width: 100%; order: 1; }
.zone-pick { padding: var(--ha-space-2) 0; border-top: 1px solid var(--divider-color); }
.zone-pick:first-child { border-top: none; }
.zone-sensors { margin-top: var(--ha-space-2); }
.field-path { display: block; margin-top: var(--ha-space-1); font-family: var(--sl-mono); font-size: var(--ha-font-size-xs); color: var(--secondary-text-color); }
.unit { color: var(--secondary-text-color); }
.limits { display: grid; gap: var(--ha-space-2) var(--ha-space-6); grid-template-columns: repeat(auto-fit, minmax(min(260px, 100%), 1fr)); }
.limits > .field { margin-bottom: 0; }
.limit { max-width: 480px; padding: 0 var(--ha-space-1); }
.limit .level-ends { flex-wrap: wrap; font-size: var(--ha-font-size-s); }
.limit-end { display: inline-flex; align-items: center; gap: var(--ha-space-1); min-height: var(--ha-space-8); }
.limit-clear { font: inherit; border: none; background: none; padding: var(--ha-space-1) var(--ha-space-2); min-height: var(--ha-space-8); cursor: pointer; color: inherit; text-decoration: underline; }
.limit-clear[hidden] { display: none; }
.dual input.unset::-webkit-slider-thumb { background: var(--sl-card); border-color: var(--secondary-text-color); }
.dual input.unset::-moz-range-thumb { background: var(--sl-card); border-color: var(--secondary-text-color); }
.bound-row { padding: var(--ha-space-3) 0; border-top: 1px solid var(--divider-color); }
.bound-row:first-child { border-top: none; }
.bound-row > .row { margin-bottom: var(--ha-space-2); }

table { border-collapse: collapse; width: 100%; font-size: var(--ha-font-size-s); }
th, td { text-align: left; padding: var(--ha-space-1) var(--ha-space-2); border-bottom: 1px solid var(--divider-color); vertical-align: top; }
th { color: var(--secondary-text-color); font-weight: var(--ha-font-weight-medium); }
.table-wrap { overflow-x: auto; }

.diff { font-family: var(--sl-mono); font-size: var(--ha-font-size-xs); max-height: 28em; overflow: auto; border: 1px solid var(--divider-color); border-radius: var(--ha-border-radius-sm); }
.diff div { white-space: pre; padding: 0 var(--ha-space-2); }
.diff .add { background: var(--sl-wash-success); }
.diff .del { background: var(--sl-wash-error); }
.diff .gap { color: var(--secondary-text-color); }

details { border-top: 1px solid var(--divider-color); padding: var(--ha-space-2) 0; }
details > summary { cursor: pointer; display: flex; gap: var(--ha-space-2); align-items: center; flex-wrap: wrap; list-style: none; }
details > summary::-webkit-details-marker { display: none; }

.toast {
  position: fixed; left: 50%; bottom: var(--ha-space-6); transform: translateX(-50%);
  z-index: 10; max-width: min(90vw, 560px);
  padding: var(--ha-space-3) var(--ha-space-4);
  border-radius: var(--sl-radius);
  background: var(--md-sys-color-inverse-surface, var(--primary-text-color));
  color: var(--md-sys-color-inverse-on-surface, var(--primary-background-color));
  box-shadow: var(--ha-box-shadow-m, none);
}
.toast[hidden] { display: none; }
.loading { padding: var(--ha-space-6); text-align: center; color: var(--secondary-text-color); }
.sticky-actions { position: sticky; bottom: 0; z-index: 1; background: var(--primary-background-color); padding: var(--ha-space-2) 0; }
`;
