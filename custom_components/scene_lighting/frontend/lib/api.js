// Calls to the integration. Every panel read and write goes through here:
// websocket commands, plus the image upload over HTTP.

import { UPLOAD_PATH, imagePath, uploadErrorText } from "./images.js";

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

  // Null lets the light follow its device's area again.

  setLightArea(entityId, areaId) {
    return this.ws("lights/area", { entity_id: entityId, area_id: areaId });
  }

  // --- Light groups; each write answers with the full list ---

  groups() {
    return this.ws("groups/list");
  }

  setGroup(area, group, members) {
    return this.ws("groups/set", { area_id: area, group, members });
  }

  createGroup(area, name, members) {
    return this.ws("groups/create", { area_id: area, name, members });
  }

  updateGroup(id, changes) {
    return this.ws("groups/update", { group_id: id, ...changes });
  }

  deleteGroup(id) {
    return this.ws("groups/delete", { group_id: id });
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

  // --- Lighting areas ---

  areasState() {
    return this.ws("areas/state");
  }

  // One keep override, bound or threshold, written through the state layer.

  setAreaSlot(area, kind, zone, name, value) {
    return this.ws("areas/set", { area, kind, zone, name, value });
  }

  // A user pick: clears Keep off, and Keep on for Sleep.

  pickScene(area, mood, scene) {
    return this.ws("areas/pick", { area, mood, scene });
  }

  // Offer or withdraw a seasonal mood by hand.

  setSeason(mood, on) {
    return this.ws("areas/season", { mood, on });
  }

  // Presence and illuminance sensors found in each HA area.

  suggestSensors(haAreas) {
    return this.ws("areas/suggest", { ha_areas: haAreas });
  }

  // --- Playlists ---

  // What a playlist record plays over a day, a year and at one moment. No
  // date and minute means now.

  simulate(record, at = {}) {
    return this.ws("playlists/simulate", { record, ...at });
  }

  playPlaylist(playlist, area) {
    return this.ws("playlists/play", { playlist, area });
  }

  renameScene(key, newKey) {
    return this.ws("catalogue/rename", { key, new_key: newKey });
  }

  // --- Scene images ---

  images() {
    return this.ws("images/list");
  }

  deleteImage(scene) {
    return this.ws("images/delete", { scene });
  }

  importImages(path, dryRun, overwrite = false) {
    return this.ws("images/import_folder", { path, dry_run: dryRun, overwrite });
  }

  // Abstract art of one type, as SVG text; `rgb` draws an unsaved palette.

  async previewArt(scene, type, rgb, size = "thumb") {
    const done = await this.ws("images/preview", { scene, size, types: [type], ...(rgb && rgb.length ? { rgb } : {}) });
    return done.svg[type];
  }

  imageUrl(size, scene, revision, query) {
    const hass = this.getHass();
    const path = imagePath(size, scene, revision, query);
    return hass?.hassUrl ? hass.hassUrl(path) : path;
  }

  // The one HTTP write: a multipart upload with progress. The dev harness
  // answers through `hass.sceneLightingUpload` instead.

  async uploadImage(scene, file, onProgress) {
    const hass = this.getHass();
    if (hass.sceneLightingUpload) return hass.sceneLightingUpload(scene, file, onProgress);
    if (hass.auth?.expired) await hass.auth.refreshAccessToken();
    const form = new FormData();
    form.append("scene", scene);
    form.append("file", file);
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", hass.hassUrl ? hass.hassUrl(UPLOAD_PATH) : UPLOAD_PATH);
      xhr.setRequestHeader("Authorization", `Bearer ${hass.auth?.accessToken}`);
      xhr.upload.addEventListener("progress", (ev) => ev.lengthComputable && onProgress?.(ev.loaded / ev.total));
      xhr.addEventListener("load", () => {
        let body = null;
        try {
          body = JSON.parse(xhr.responseText);
        } catch {
          // A proxy error page is not JSON; the status speaks for it.
        }
        if (xhr.status >= 200 && xhr.status < 300) resolve(body);
        else reject({ code: body?.code || String(xhr.status), message: uploadErrorText(xhr.status, body) });
      });
      xhr.addEventListener("error", () => reject({ code: "network", message: "The upload failed; check the connection." }));
      xhr.send(form);
    });
  }
}

export function errorText(err) {
  if (!err) return "Unknown error";
  if (typeof err === "string") return err;
  return err.message || err.code || JSON.stringify(err);
}
