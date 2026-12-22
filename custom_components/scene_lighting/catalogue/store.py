"""Storage-backed catalogue.

The store under `.storage/` is the single source of truth. Every edit
validates first, then swaps the in-memory catalogue and saves, so resolvers
see the change at once and no restart is needed.

Whole-catalogue work (validation on load, YAML parse and dump, the import
diff and the revision hash) runs in the executor, off the event loop.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
import dataclasses
import hashlib
import json
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store

from ..const import SECTION_AREAS, SECTION_DEFAULTS, SECTION_PLAYLISTS, SECTION_SCENES, SECTIONS, STORAGE_KEY, STORAGE_MINOR_VERSION, STORAGE_VERSION
from .schema import DEFAULT_RECORD_TYPES, Catalogue, CatalogueError, Defaults, Playlist, check_areas, computed_scenes, parse_record
from .yaml_io import diff, export_files, merge, parse_files, validate_sections


DEFAULT_ROLES = "wled_roles"


class CatalogueChanged(CatalogueError):
    """The catalogue changed after the revision the caller last read."""


def migrate(old_major: int, old_minor: int, data: dict[str, Any]) -> dict[str, Any]:
    """Stored data from an older layout, in the current layout.

    Every 1.x layout matches the current one. A newer major version never
    reaches here, because `Store` refuses it first.
    """
    if old_major != STORAGE_VERSION:
        raise CatalogueError("store", f"cannot migrate a version {old_major}.{old_minor} catalogue")
    return data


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
        """Validate and store one record, adding it or replacing it."""
        record = parse_record(section, key, raw)
        catalogue = _copy(self.catalogue)
        if section == SECTION_DEFAULTS:
            setattr(catalogue.defaults, key, record)
        else:
            getattr(catalogue, section)[key] = record
        if section == SECTION_AREAS:
            check_areas(catalogue.areas)
        if section == SECTION_PLAYLISTS:
            catalogue.playlists = _claim_modes(catalogue.playlists, key)
        await self._async_commit(catalogue)
        return record.to_dict()

    async def async_delete(self, section: str, key: str) -> bool:
        """Remove one record. A defaults record resets to its built-in value.

        The default role map has no built-in value, so it cannot be removed.
        """
        _check_section(section)
        catalogue = _copy(self.catalogue)
        if section == SECTION_DEFAULTS:
            if key not in DEFAULT_RECORD_TYPES:
                return False
            if key == DEFAULT_ROLES:
                raise CatalogueError(f"{section}.{key}", "the default role map backs every partial map, so it cannot be removed; edit it instead")
            setattr(catalogue.defaults, key, getattr(Defaults(), key))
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
            validated = validate_sections(parse_files(files))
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
