# -*- coding: utf-8 -*-
"""Room-temperature Young's modulus and Poisson's ratio of the shipped library's primary solids (NEW-G3-1).

OpenFOAM 13 solidDisplacement reads E and nu from constant/<region>/physicalProperties with no default
(solidDisplacementThermo.C:47-48 readProperty, constSolidThermoTemplates.C:37-53 subDict + lookup "value").
FoamFlow used to invent E = 2e11 and nu = 0.3 for every solid. The owner's decision (2026-12-07): no invented
value; the primary solids of the library carry E and nu from a primary source, cited per value, in the sidecar
``resources/material_library/mechanical_room_temperature.json``; any other solid has none, and a structural region
with such a material is refused until the person enters them.

``room_temperature(entry_id)``  ``{'E', 'nu', 'source', 'citation', 'check'}`` or None.
The shipped MaterialEntry reads it through ``constants`` (E and nu filled where the entry's own are null) and
``notes`` (the citation line), so the browser shows the values and the add-to-case path stores them.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

SIDECAR_NAME = 'mechanical_room_temperature.json'
SCHEMA = 'foamflow-mechanical-rt/1'


def sidecar_path() -> Path:
    from .paths import shipped_library_path
    return Path(shipped_library_path()) / SIDECAR_NAME


@lru_cache(maxsize=4)
def _load(path: str) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get('schema') != SCHEMA:
        return {}
    entries = data.get('entries')
    return entries if isinstance(entries, dict) else {}


def entries(path: Path | None = None) -> dict:
    return dict(_load(str(path or sidecar_path())))


def room_temperature(entry_id: str, path: Path | None = None) -> dict | None:
    row = entries(path).get(entry_id)
    if not isinstance(row, dict):
        return None
    try:
        E, nu = float(row['E']), float(row['nu'])
    except (KeyError, TypeError, ValueError):
        return None
    if not (E > 0 and -1.0 <= nu <= 0.5):
        return None
    return {'E': E, 'nu': nu, 'source': row.get('source', ''), 'citation': row.get('citation', ''),
            'check': row.get('check', '')}


def citation_note(row: dict) -> str:
    return f"Young's modulus and Poisson's ratio (room temperature): {row['citation']}"


__all__ = ['SIDECAR_NAME', 'SCHEMA', 'sidecar_path', 'entries', 'room_temperature', 'citation_note']
