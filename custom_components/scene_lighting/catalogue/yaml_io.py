"""Catalogue YAML: export files, parse files and diff against the live catalogue.

The export is one file per section, each a mapping with that section as its
only key. Import accepts any set of files; each section it finds replaces the
live section whole, and sections it does not find stay as they are.
"""

from __future__ import annotations

from collections.abc import Mapping
import re
from typing import Any

import yaml

from ..const import SECTION_DEFAULTS, SECTIONS, STORAGE_MINOR_VERSION, STORAGE_VERSION
from .schema import Catalogue, CatalogueError, Defaults, parse_section

# The header names the storage layout. A generated file without one predates layout 1.2.

HEADER = "# Scene Lighting catalogue, section {section}, layout {major}.{minor}. Generated; edit in the panel or re-import.\n"
_LAYOUT = re.compile(r"^# Scene Lighting catalogue, section \w+, layout \d+\.(\d+)\.", re.MULTILINE)


class _Dumper(yaml.SafeDumper):
    """Block style for mappings, flow style for short lists of scalars."""


def _represent_list(dumper: yaml.SafeDumper, data: list[Any]) -> yaml.Node:
    flow = all(not isinstance(v, (dict, list)) for v in data) or all(
        isinstance(v, dict) and all(not isinstance(x, (dict, list)) for x in v.values()) for v in data
    )
    return dumper.represent_sequence("tag:yaml.org,2002:seq", data, flow_style=flow and bool(data))


_Dumper.add_representer(list, _represent_list)


def dump_section(section: str, data: Any) -> str:
    """One section as YAML text, with a header comment."""
    body = yaml.dump({section: data}, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=120, default_flow_style=False)
    return HEADER.format(section=section, major=STORAGE_VERSION, minor=STORAGE_MINOR_VERSION) + body


def export_files(catalogue: Catalogue) -> dict[str, str]:
    """`{<section>.yaml: text}` for every section."""
    return {f"{section}.yaml": dump_section(section, catalogue.section_dict(section)) for section in SECTIONS}


def layout_minor(files: Mapping[str, str]) -> int:
    """The oldest layout among generated exports. Hand-written files count as current."""
    found = [STORAGE_MINOR_VERSION]
    for text in files.values():
        if "# Scene Lighting catalogue, section" in text:
            layout = _LAYOUT.search(text)
            found.append(int(layout[1]) if layout else 1)
    return min(found)


def parse_files(files: Mapping[str, str]) -> dict[str, Any]:
    """Raw sections from YAML texts. A section may appear in one file only."""
    sections: dict[str, Any] = {}
    for name, text in files.items():
        try:
            doc = yaml.safe_load(text)
        except yaml.YAMLError as err:
            raise CatalogueError(name, f"invalid YAML ({err})") from err
        if doc is None:
            continue
        if not isinstance(doc, dict):
            raise CatalogueError(name, "expected a mapping of sections")
        for section, value in doc.items():
            if section not in SECTIONS:
                raise CatalogueError(name, f"unknown section {section!r}")
            if section in sections:
                raise CatalogueError(name, f"section {section!r} appears in more than one file")
            sections[section] = value if value is not None else {}
    return sections


def validate_sections(sections: Mapping[str, Any]) -> dict[str, Any]:
    """Validated records per section, in the form `Catalogue` holds them."""
    out: dict[str, Any] = {}
    for section, raw in sections.items():
        if section == SECTION_DEFAULTS:
            out[section] = Defaults.from_dict(raw, section)
        else:
            out[section] = parse_section(section, raw)
    return out


def catalogue_from_files(files: Mapping[str, str]) -> Catalogue:
    """A whole catalogue from YAML texts; missing sections stay empty."""
    return merge(Catalogue(), validate_sections(parse_files(files)))


def merge(catalogue: Catalogue, validated: Mapping[str, Any]) -> Catalogue:
    """A new catalogue with the given sections replaced."""
    parts = {section: getattr(catalogue, section) for section in SECTIONS}
    parts.update(validated)
    return Catalogue(**parts)


def diff(old: Catalogue, new: Catalogue, sections: Any = SECTIONS) -> dict[str, dict[str, Any]]:
    """Per section: keys added, removed and changed, with the changed fields.

    Defaults diff as one record per `defaults` key, such as `wled_roles`,
    `adaptive` and `sleep`.
    """
    out: dict[str, dict[str, Any]] = {}
    for section in sections:
        before = old.section_dict(section)
        after = new.section_dict(section)
        added = [k for k in after if k not in before]
        removed = [k for k in before if k not in after]
        changed = {}
        for key in after:
            if key in before and before[key] != after[key]:
                changed[key] = _changed_fields(before[key], after[key])
        out[section] = {"added": added, "removed": removed, "changed": changed}
    return out


def _changed_fields(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    keys = list(before) + [k for k in after if k not in before]
    return [k for k in keys if before.get(k) != after.get(k)]


def is_empty(changes: Mapping[str, Mapping[str, Any]]) -> bool:
    """True when a diff holds no change."""
    return not any(part["added"] or part["removed"] or part["changed"] for part in changes.values())
