"""Storage-backed catalogue.

The store under `.storage/` is the single source of truth. Every edit
validates first, then swaps the in-memory catalogue and saves, so resolvers
see the change at once and no restart is needed.

Whole-catalogue work (validation on load, YAML parse and dump, the import
diff and the revision hash) runs in the executor, off the event loop.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
import copy
import dataclasses
import hashlib
import json
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store

from ..const import BACKEND_HELPERS, SECTION_AREAS, SECTION_DEFAULTS, SECTION_MOODS, SECTION_PLAYLISTS, SECTION_SCENES, SECTIONS, STORAGE_KEY, STORAGE_MINOR_VERSION, STORAGE_VERSION
from .schema import DEFAULT_RECORD_TYPES, Catalogue, CatalogueError, Defaults, Playlist, StateSettings, check_areas, computed_scenes, parse_record
from .yaml_io import diff, export_files, is_old, merge, parse_files, validate_sections


DEFAULT_ROLES = "wled_roles"
DEFAULT_STATE = "state"

# The defaults records that name house helpers.

HELPER_RECORDS = ("adaptive", "area_state", "areas", "sleep")


class CatalogueChanged(CatalogueError):
    """The catalogue changed after the revision the caller last read."""


def migrate(old_major: int, old_minor: int, data: dict[str, Any]) -> dict[str, Any]:
    """Stored data from an older layout, in the current layout.

    A newer major version never reaches here, because `Store` refuses it
    first. Layout 1.2 changed two things:

    - `entities` became the default backend. A house that ran `helpers` by
      default gets that backend written out, so it keeps its helpers. Areas,
      or any defaults record that names helpers, mark such a house.
    - A mood record alone says whether the mood is seasonal. A mood the
      randomizer listed as seasonal takes the flag.
    """
    if old_major != STORAGE_VERSION:
        raise CatalogueError("store", f"cannot migrate a version {old_major}.{old_minor} catalogue")
    if old_minor < 2:
        data = copy.deepcopy(data)
        defaults = data.get("defaults") or {}
        state, area_state = defaults.get("state"), defaults.get("area_state")
        wired = data.get("areas") or any(defaults.get(k) is not None for k in HELPER_RECORDS)
        if wired and not (state or {}).get("backend"):
            defaults["state"] = {**(state or {}), "backend": BACKEND_HELPERS}
            data["defaults"] = defaults
        for mood in ((area_state or {}).get("randomizer") or {}).get("seasonal") or {}:
            if mood in (data.get("moods") or {}):
                data["moods"][mood]["seasonal"] = True
    return data


def settle(base: Catalogue, sections: dict[str, Any], *, old: bool) -> dict[str, Any]:
    """Imported raw sections, made safe to replace the live ones.

    Imported defaults that name no backend keep the live one, so an import
    never moves a house by omission. An `old` export predates layout 1.2 and
    goes through `migrate`, with the live defaults standing in for a missing
    section.
    """
    sections = copy.deepcopy(sections)
    defaults, moods = sections.get(SECTION_DEFAULTS), sections.get(SECTION_MOODS)
    if not all(isinstance(x, dict | None) for x in (defaults, moods)):
        return sections
    if defaults is not None:
        state = defaults.get(DEFAULT_STATE)
        if base.defaults.state is not None and isinstance(state, dict | None) and "backend" not in (state or {}):
            defaults[DEFAULT_STATE] = {**(state or {}), "backend": base.defaults.state.backend}
    if old:
        try:
            moved = migrate(STORAGE_VERSION, 1, {**sections, SECTION_DEFAULTS: base.defaults.to_dict() if defaults is None else defaults})
        except (AttributeError, TypeError):
            return sections  # Malformed records; validation names the fault.
        sections = {k: v for k, v in moved.items() if k in sections}
    return sections


class _CatalogueStorage(Store[dict[str, Any]]):
    async def _async_migrate_func(self, old_major_version: int, old_minor_version: int, old_data: dict[str, Any]) -> dict[str, Any]:
        return migrate(old_major_version, old_minor_version, old_data)


def revision(catalogue: Catalogue) -> str:
    """A short hash of the whole catalogue. Any edit changes it."""
    text = json.dumps(catalogue.to_dict(), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


class CatalogueStore:
    """The loaded catalogue plus its persistence."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._store = _CatalogueStorage(hass, STORAGE_VERSION, STORAGE_KEY, minor_version=STORAGE_MINOR_VERSION)
        self.catalogue = Catalogue()
        self._listeners: list[Callable[[], None]] = []

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call `listener` after every committed change. Returns the remover."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    async def async_load(self) -> None:
        """Load and validate the stored catalogue. An empty store gives an empty catalogue.

        Raises `CatalogueError` when the stored data fails validation.
        """
        data = await self._store.async_load() or {}
        self.catalogue = await self.hass.async_add_executor_job(Catalogue.from_dict, data)

    async def async_remove(self) -> None:
        """Delete the stored catalogue."""
        await self._store.async_remove()

    async def _async_commit(self, catalogue: Catalogue) -> None:
        self.catalogue = catalogue
        await self._store.async_save(catalogue.to_dict())
        for listener in list(self._listeners):
            listener()

    def get(self, section: str, key: str) -> dict[str, Any] | None:
        """One record in its stored form, or None."""
        _check_section(section)
        return self.catalogue.section_dict(section).get(key)

    async def async_set(self, section: str, key: str, raw: Any) -> dict[str, Any]:
        """Validate and store one record, adding it or replacing it.

        The first area writes the state record out, so a later version with
        another default backend leaves the house where it is.
        """
        record = parse_record(section, key, raw)
        catalogue = _copy(self.catalogue)
        if section == SECTION_DEFAULTS:
            setattr(catalogue.defaults, key, record)
        else:
            getattr(catalogue, section)[key] = record
        if section == SECTION_AREAS:
            check_areas(catalogue.areas)
            if catalogue.defaults.state is None:
                catalogue.defaults.state = StateSettings()
        if section == SECTION_PLAYLISTS:
            catalogue.playlists = _claim_modes(catalogue.playlists, key)
        await self._async_commit(catalogue)
        return record.to_dict()

    async def async_delete(self, section: str, key: str) -> bool:
        """Remove one record. A defaults record resets to its built-in value.

        The default role map has no built-in value, so it cannot be removed.
        The state record keeps its backend, because a reset must not move the
        house from its helpers.
        """
        _check_section(section)
        catalogue = _copy(self.catalogue)
        if section == SECTION_DEFAULTS:
            if key not in DEFAULT_RECORD_TYPES:
                return False
            if key == DEFAULT_ROLES:
                raise CatalogueError(f"{section}.{key}", "the default role map backs every partial map, so it cannot be removed; edit it instead")
            fresh = getattr(Defaults(), key)
            if key == DEFAULT_STATE and catalogue.defaults.state is not None:
                fresh = StateSettings(backend=catalogue.defaults.state.backend)
            setattr(catalogue.defaults, key, fresh)
        else:
            records = getattr(catalogue, section)
            if key not in records:
                return False
            del records[key]
        await self._async_commit(catalogue)
        return True

    def check_rename(self, old: str, new: str) -> None:
        """Raise `CatalogueError` unless `old` is a scene record and `new` a free name."""
        if old not in self.catalogue.scenes:
            raise CatalogueError(f"{SECTION_SCENES}.{old}", "no such scene")
        if not new.strip():
            raise CatalogueError(SECTION_SCENES, "a scene needs a name")
        if new in self.catalogue.scenes:
            raise CatalogueError(f"{SECTION_SCENES}.{new}", "a scene with this name exists")
        if new in computed_scenes(self.catalogue):
            raise CatalogueError(f"{SECTION_SCENES}.{new}", "the painters compute a scene of this name")

    async def async_rename_scene(self, old: str, new: str) -> dict[str, Any]:
        """Rename a scene everywhere the catalogue names it.

        The record keeps its place; mood lists, `<Mood> / <Scene>` role keys,
        playlist entries, the randomizer's perceived-brightness entry, the bounds rows and the
        Muted rules follow the new name.
        """
        self.check_rename(old, new)
        catalogue = _copy(self.catalogue)
        catalogue.scenes = {new if k == old else k: v for k, v in catalogue.scenes.items()}
        catalogue.moods = {
            k: dataclasses.replace(m, scenes=[new if s == old else s for s in m.scenes]) if old in m.scenes else m for k, m in catalogue.moods.items()
        }
        suffix = f" / {old}"
        catalogue.wled_roles = {(k[: -len(suffix)] + f" / {new}" if k.endswith(suffix) else k): v for k, v in catalogue.wled_roles.items()}
        catalogue.playlists = {
            k: dataclasses.replace(p, scenes={(e[: -len(suffix)] + f" / {new}" if e.endswith(suffix) else e): v for e, v in p.scenes.items()})
            for k, p in catalogue.playlists.items()
        }
        state = catalogue.defaults.area_state
        if state is not None and old in state.randomizer["pn"]:
            pn = {new if k == old else k: v for k, v in state.randomizer["pn"].items()}
            catalogue.defaults.area_state = dataclasses.replace(state, randomizer={**state.randomizer, "pn": pn})
        areas = catalogue.defaults.areas
        if areas is not None:

            def renamed(rows: dict[str, Any]) -> dict[str, Any]:
                return {new if k == old else k: v for k, v in rows.items()}

            catalogue.defaults.areas = dataclasses.replace(
                areas,
                preset_bounds=renamed(areas.preset_bounds),
                area_preset_bounds={a: renamed(rows) for a, rows in areas.area_preset_bounds.items()},
                muted_suppress=[{**r, "preset": new} if r["preset"] == old else r for r in areas.muted_suppress],
            )
        await self._async_commit(catalogue)
        return catalogue.scenes[new].to_dict()

    async def async_export(self) -> tuple[dict[str, str], str]:
        """The catalogue as YAML files, and its revision."""
        catalogue = self.catalogue
        return await self.hass.async_add_executor_job(lambda: (export_files(catalogue), revision(catalogue)))

    async def async_import(self, files: Mapping[str, str], *, dry_run: bool, expected: str | None = None) -> tuple[dict[str, Any], str]:
        """Diff YAML files against the live catalogue and, unless a dry run, apply them.

        Returns the diff and the revision it was taken against. With
        `expected`, an apply refuses a catalogue whose revision differs.
        """
        base = self.catalogue

        def work() -> tuple[Catalogue, dict[str, Any], str]:
            validated = validate_sections(settle(base, parse_files(files), old=is_old(files)))
            new = merge(base, validated)
            return new, diff(base, new, [s for s in SECTIONS if s in validated]), revision(base)

        new, changes, rev = await self.hass.async_add_executor_job(work)
        if not dry_run:
            if self.catalogue is not base or (expected is not None and expected != rev):
                raise CatalogueChanged("catalogue", "it changed since the dry run; run the dry run again")
            await self._async_commit(new)
        return changes, rev


def _check_section(section: str) -> None:
    if section not in SECTIONS:
        raise CatalogueError(section, "unknown section")


def _copy(catalogue: Catalogue) -> Catalogue:
    """A copy whose sections can change without touching the live catalogue.

    Records are never changed in place, so a shallow copy of each section
    is enough and no record is validated again.
    """
    return Catalogue(
        moods=dict(catalogue.moods),
        scenes=dict(catalogue.scenes),
        wled_roles=dict(catalogue.wled_roles),
        defaults=dataclasses.replace(catalogue.defaults),
        areas=dict(catalogue.areas),
        playlists=dict(catalogue.playlists),
    )


def _claim_modes(playlists: dict[str, Playlist], owner: str) -> dict[str, Playlist]:
    """The playlists with the owner's randomizer modes taken from every other one."""
    taken = playlists[owner].modes
    return {
        k: p if k == owner or not set(p.modes) & set(taken) else dataclasses.replace(p, modes=[m for m in p.modes if m not in taken])
        for k, p in playlists.items()
    }
