// Every value the state layer holds for an area or for the house, with who
// wrote it last and the ids that name it, behind a fold.

import { agoText, slotLabel, slotValue } from "../lib/areas.js";
import { h } from "../lib/dom.js";

export function stateFold(folds, id, slots, { diff = {}, zoneName = () => "", open = () => {} } = {}) {
  if (!slots.length) return null;
  const entity = (entityId) => h("button", { class: "chip link", type: "button", onclick: () => open(entityId) }, entityId);
  return folds.section({
    id: `${id}/state`,
    tag: "h5",
    cls: "advanced",
    byDefault: true,
    header: [h("span", { class: "grow" }, "Held state"), h("span", { class: "muted" }, `${slots.length}`)],
    body: h(
      "div",
      { class: "table-wrap" },
      h(
        "table",
        { class: "state-table" },
        h("thead", null, h("tr", null, ["State", "Value", "Changed", "By", "Entity", "House helper"].map((t) => h("th", null, t)))),
        h(
          "tbody",
          null,
          slots.map((slot) =>
            h(
              "tr",
              null,
              h("td", null, slotLabel(slot, slot.zone ? zoneName(slot.zone) : "")),
              h("td", null, slotValue(slot), slot.key in diff ? h("span", { class: "chip warning" }, `helper: ${diff[slot.key].legacy}`) : null),
              h("td", { title: slot.changed || "" }, agoText(slot.changed)),
              h("td", null, slot.source || ""),
              h("td", null, slot.entity_id ? entity(slot.entity_id) : h("span", { class: "muted" }, "internal")),
              h("td", null, slot.legacy ? h("code", null, slot.legacy) : ""),
            ),
          ),
        ),
      ),
    ),
  });
}
