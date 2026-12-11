// Import / export: the catalogue as YAML files, and an import that always
// shows a dry-run diff before it applies. The dry run fetches a fresh export
// for the line diff and keeps the catalogue revision it ran against; the
// server refuses an apply once the catalogue has moved on.

import { button } from "../lib/controls.js";
import { compactDiff, diffIsEmpty, lineDiff, summariseDiff } from "../lib/diff.js";
import { download, errorBox, h, replace } from "../lib/dom.js";

export class TransferView {
  constructor(ctx) {
    this.ctx = ctx;
    this.el = h("div");
    this.exported = null;
    this.staged = {};
    this.dry = null;
  }

  isDirty() {
    return Object.keys(this.staged).length > 0;
  }

  discard() {
    this.staged = {};
    this.dry = null;
  }

  async show() {
    this.render();
  }

  render() {
    this.exportEl = h("div");
    this.importEl = h("div");
    replace(
      this.el,
      h(
        "div",
        { class: "card" },
        h("h2", null, "Export"),
        h("p", { class: "muted" }, "One YAML file per section, in the format the seed and the importer use."),
        h("div", { class: "row" }, button("Export catalogue", () => this.export(), "primary"), this.exported ? button("Download all", () => this.downloadAll()) : null),
        this.exportEl,
      ),
      h(
        "div",
        { class: "card" },
        h("h2", null, "Import"),
        h("p", { class: "muted" }, "Pick YAML files or paste one. A dry run shows what would change; nothing applies until you confirm."),
        this.importEl,
      ),
    );
    this.renderExport();
    this.renderImport();
  }

  async export() {
    try {
      this.exported = (await this.ctx.api.exportFiles()).files;
    } catch (err) {
      replace(this.exportEl, errorBox(this.ctx.errorText(err)));
      return;
    }
    this.render();
  }

  downloadAll() {
    for (const [name, text] of Object.entries(this.exported)) download(name, text);
  }

  renderExport() {
    if (!this.exported) return;
    replace(
      this.exportEl,
      Object.entries(this.exported).map(([name, text]) =>
        h(
          "details",
          null,
          h(
            "summary",
            null,
            h("code", null, name),
            h("span", { class: "muted" }, `${text.split("\n").length} lines`),
            button("Download", (ev) => (ev.preventDefault(), download(name, text)), "small"),
            button("Copy", (ev) => (ev.preventDefault(), this.copy(text)), "small"),
          ),
          h("textarea", { readOnly: true, rows: 16, value: text, "aria-label": name }),
        ),
      ),
    );
  }

  async copy(text) {
    try {
      await navigator.clipboard.writeText(text);
      this.ctx.toast("Copied");
    } catch {
      this.ctx.toast("The browser refused clipboard access");
    }
  }

  renderImport() {
    const files = h("input", {
      type: "file",
      accept: ".yaml,.yml",
      multiple: true,
      "aria-label": "YAML files",
      onchange: async (ev) => {
        for (const file of ev.target.files) this.staged[file.name] = await file.text();
        this.dry = null;
        this.renderImport();
      },
    });
    const pasteName = h("input", { type: "text", value: "pasted.yaml", "aria-label": "File name" });
    const paste = h("textarea", { rows: 8, placeholder: "scenes:\n  My Scene:\n    bri: 120\n    …", "aria-label": "Pasted YAML" });
    const names = Object.keys(this.staged);
    replace(
      this.importEl,
      h("div", { class: "row" }, files),
      h("details", null, h("summary", null, "Paste YAML"), pasteName, paste, button("Stage pasted text", () => {
        if (!paste.value.trim()) return;
        this.staged[pasteName.value || "pasted.yaml"] = paste.value;
        this.dry = null;
        this.renderImport();
      }, "small")),
      names.length
        ? h(
            "div",
            { class: "stack" },
            h("h3", null, "Staged"),
            h("div", { class: "row" }, names.map((n) => h("span", { class: "chip" }, n, h("button", { class: "btn small", type: "button", "aria-label": `Unstage ${n}`, onclick: () => (delete this.staged[n], (this.dry = null), this.renderImport()) }, "×")))),
            h(
              "div",
              { class: "row" },
              button("Dry run", () => this.dryRun(), "primary"),
              button("Apply", () => this.apply(), "", { disabled: !this.dry || !this.dry.changed }),
              button("Clear", () => ((this.staged = {}), (this.dry = null), this.renderImport())),
            ),
          )
        : null,
      this.dry ? this.dryResult() : null,
    );
  }

  async dryRun() {
    try {
      this.dry = await this.ctx.api.importFiles(this.staged, true);
      this.exported = (await this.ctx.api.exportFiles()).files;
    } catch (err) {
      this.dry = null;
      this.renderImportError(this.ctx.errorText(err));
      return;
    }
    this.render();
  }

  renderImportError(text) {
    this.renderImport();
    this.importEl.append(errorBox(text));
  }

  dryResult() {
    const { diff } = this.dry;
    if (diffIsEmpty(diff)) return h("div", { class: "banner info" }, "The staged files match the catalogue. Nothing to apply.");
    return h(
      "div",
      { class: "stack" },
      h("h3", null, "Dry run"),
      h(
        "div",
        { class: "table-wrap" },
        h(
          "table",
          null,
          h("thead", null, h("tr", null, h("th", null, "Section"), h("th", null, "Change"), h("th", null, "Records"))),
          h(
            "tbody",
            null,
            summariseDiff(diff).map((s) =>
              h(
                "tr",
                null,
                h("td", null, s.section),
                h("td", null, s.text),
                h(
                  "td",
                  null,
                  s.added.map((k) => h("div", null, `+ ${k}`)),
                  s.removed.map((k) => h("div", null, `− ${k}`)),
                  Object.entries(s.changed).map(([k, fields]) => h("div", null, `~ ${k} (${fields.join(", ")})`)),
                ),
              ),
            ),
          ),
        ),
      ),
      Object.entries(this.staged).map(([name, text]) => {
        const before = this.exported?.[name];
        if (before === undefined) return h("p", { class: "muted" }, `${name}: no exported file of that name to compare line by line.`);
        const rows = compactDiff(lineDiff(before, text));
        return h(
          "details",
          null,
          h("summary", null, h("code", null, name), h("span", { class: "muted" }, "line diff against the current export")),
          h(
            "div",
            { class: "diff" },
            rows.map((r) => h("div", { class: r.op === "+" ? "add" : r.op === "-" ? "del" : r.op === "…" ? "gap" : "" }, `${r.op === "…" ? "…" : r.op} ${r.line}`)),
          ),
        );
      }),
    );
  }

  async apply() {
    if (!window.confirm("Apply the staged files to the catalogue? The change is live at once.")) return;
    try {
      await this.ctx.api.importFiles(this.staged, false, this.dry.revision);
    } catch (err) {
      if (err?.code === "catalogue_changed") {
        this.dry = null;
        this.renderImportError("The catalogue changed since the dry run. Run the dry run again before you apply.");
        return;
      }
      this.renderImportError(this.ctx.errorText(err));
      return;
    }
    this.staged = {};
    this.dry = null;
    this.exported = null;
    this.ctx.invalidate();
    this.ctx.toast("Imported");
    this.render();
  }
}
