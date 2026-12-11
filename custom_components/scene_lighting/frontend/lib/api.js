// Websocket calls to the integration. Every panel read and write goes through here.

const DOMAIN = "scene_lighting";

export class Api {
  constructor(getHass) {
    this.getHass = getHass;
  }

  ws(type, payload = {}) {
    return this.getHass().callWS({ type: `${DOMAIN}/${type}`, ...payload });
  }

  catalogue(section) {
    return this.ws("catalogue/list", section ? { section } : {});
  }

  getRecord(section, key) {
    return this.ws("catalogue/get", { section, key });
  }

  setRecord(section, key, record) {
    return this.ws("catalogue/update", { section, key, record });
  }

  deleteRecord(section, key) {
    return this.ws("catalogue/delete", { section, key });
  }

  exportFiles() {
    return this.ws("catalogue/export");
  }

  // An apply with `revision` refuses a catalogue that changed since the dry run.

  importFiles(files, dryRun, revision) {
    return this.ws("catalogue/import", { files, dry_run: dryRun, ...(revision ? { revision } : {}) });
  }

  lights() {
    return this.ws("lights/list");
  }

  setLabel(entityId, cls, value) {
    return this.ws("labels/set", { entity_id: entityId, class: cls, value });
  }

  preview(payload) {
    return this.ws("preview", payload);
  }

  decisions(area, limit) {
    const payload = {};
    if (area) payload.area = area;
    if (limit) payload.limit = limit;
    return this.ws("decisions/list", payload);
  }
}

export function errorText(err) {
  if (!err) return "Unknown error";
  if (typeof err === "string") return err;
  return err.message || err.code || JSON.stringify(err);
}
