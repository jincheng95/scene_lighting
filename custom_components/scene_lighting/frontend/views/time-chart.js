// A chart of what a playlist plays over time: the brightness it aims for on
// top, then one row per mood shaded by its chance. One hue carries the
// chance; the legend gives its scale. The pointer reads any moment, and a
// click moves the preview there.

import { h, replace } from "../lib/dom.js";
import { bandPaths, peakOf, percentText, rowGradient } from "../lib/playlists.js";

const NS = "http://www.w3.org/2000/svg";

function plot({ target, low, high }) {
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", "0 0 100 100");
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("aria-hidden", "true");
  const { line, band } = bandPaths({ target, low, high });
  for (const [cls, d] of [["band", band], ["target", line]]) {
    const path = document.createElementNS(NS, "path");
    path.setAttribute("class", cls);
    path.setAttribute("d", d);
    svg.append(path);
  }
  return svg;
}

export class TimeChart {
  // `label` names the chart, `at(i)` names a column, `onPick(share)` gets a click as 0 to 1.

  constructor({ label, at, onPick }) {
    Object.assign(this, { label, at, onPick });
    this.el = h("figure", { class: "time-chart" });
  }

  // `ticks` and `marks` are [{at: 0..1, text}]; `cursor` is 0..1.

  draw(series, { title, ticks, marks = [], cursor }) {
    this.series = series;
    const peak = peakOf(series.chance);
    const moods = Object.entries(series.chance);
    const fit = series.target[0] !== null;
    this.rows = [];
    const row = (key, text, cell) => {
      this.rows.push({ key, cell });
      const name = h("span", { class: "row-name", title: text }, text);
      name.style.gridRow = cell.style.gridRow = String(this.rows.length);
      return [name, cell];
    };
    this.cursorEl = h("span", { class: "cursor" });
    this.tip = h("div", { class: "tip", hidden: true });
    this.cover = h(
      "div",
      { class: "cover", onpointermove: (ev) => this.hover(ev), onpointerleave: () => (this.tip.hidden = true), onclick: (ev) => this.onPick(this.share(ev)) },
      marks.map((m) => this.pin(h("span", { class: "mark" }, h("span", null, m.text)), m.at)),
      this.cursorEl,
      this.tip,
    );
    const bodies = [
      fit ? row("target", "Brightness", h("div", { class: "plot" }, plot(series))) : null,
      moods.map(([mood, values]) => {
        const cell = h("div", { class: "heat" });
        cell.style.background = rowGradient(values, peak);
        return row(mood, mood, cell);
      }),
    ];
    this.cover.style.gridRow = `1 / span ${Math.max(1, this.rows.length)}`;
    replace(
      this.el,
      h("figcaption", null, title),
      h("div", { class: "chart-grid", role: "img", "aria-label": `${this.label}. The list of scenes below gives the numbers at the chosen moment.` }, bodies, this.cover),
      h("div", { class: "chart-grid" }, h("span"), h("div", { class: "axis" }, ticks.map((t) => this.pin(h("span", null, t.text), t.at)))),
      peak ? h("div", { class: "legend" }, "Chance", h("span", null, "0%"), h("span", { class: "scale" }), h("span", null, percentText(peak))) : null,
    );
    this.move(cursor);
  }

  pin(el, at) {
    el.style.left = `${at * 100}%`;
    if (at > 0.85) el.classList.add("end");
    return el;
  }

  move(cursor) {
    if (this.cursorEl) this.cursorEl.style.left = `${cursor * 100}%`;
  }

  share(ev) {
    const box = this.cover.getBoundingClientRect();
    return Math.min(0.9999, Math.max(0, (ev.clientX - box.left) / box.width));
  }

  hover(ev) {
    const share = this.share(ev);
    const { series } = this;
    const i = Math.floor(share * series.count.length);
    const row = this.rows.find(({ cell }) => ev.clientY <= cell.getBoundingClientRect().bottom) || this.rows[this.rows.length - 1];
    if (!row) return;
    const text =
      row.key === "target"
        ? `Aims for ${Math.round(series.target[i])}%, takes ${Math.round(series.low[i])} to ${Math.round(series.high[i])}%`
        : `${row.key} ${percentText(series.chance[row.key][i])}`;
    replace(this.tip, h("strong", null, this.at(i)), h("span", null, text), h("span", { class: "muted" }, `${series.count[i]} scenes can play`));
    this.tip.hidden = false;
    this.tip.style.top = `${row.cell.offsetTop + row.cell.offsetHeight}px`;
    this.tip.style.left = share > 0.5 ? "" : `${share * 100}%`;
    this.tip.style.right = share > 0.5 ? `${(1 - share) * 100}%` : "";
  }
}
