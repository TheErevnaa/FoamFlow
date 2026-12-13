#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The record of the fields a FoamMesh hand-off filled (plan part 3, G4).

On import FoamFlow fills every field that has a carried value. A filled field
is an ordinary, editable field: there is no "(proposed)" mark and no Confirm
step (owner decision Q-F6, 2026-12-06). This small record keeps, for each
filled field:

* the stable id from the manifest it was filled from (a patch's
  ``patchUuid``, a relation id, a zone's id, a rotating part's id), with the
  object it was filled into (``target``: kind, region, name);
* the value the file gave (``file``);
* whether the person has changed the field since (``changed``).

It is used for two things only: the reset arrow beside a changed field, which
restores the file's value (:meth:`HandoffValues.reset`), and re-import (G7).
It never decides a value: FoamFlow never invents a boundary-condition value
from carried data, and what the file does not carry is not recorded.

The record is ``case/constant/foamflow_handoff_values.json``, beside the mesh
it describes, so it is replaced with the mesh and survives save and reopen.
It replaces the old boundary-hints store; nothing reads that file any more.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Dict, Optional

from foamflow.core_utils.atomic_io import atomic_write_text

logger = logging.getLogger(__name__)

RECORD_FILE_NAME = 'foamflow_handoff_values.json'
RECORD_VERSION = 1

# fields
FIELD_BOUNDARY_TYPE = 'boundaryType'

# target kinds
TARGET_PATCH = 'patch'
TARGET_RELATION = 'relation'
TARGET_ZONE = 'zone'
TARGET_ROTATING_PART = 'rotatingPart'

# What filled a boundary type at load (polymesh_loader's ``hintBasis``). Only
# PURPOSE and RELATION are the file's values and are recorded; NAME (a name
# guess with no hand-off file) and NONE (a placeholder type) are ordinary
# defaults, recorded nowhere.
BASIS_PURPOSE = 'purpose'
BASIS_RELATION = 'relation'
BASIS_NAME = 'name'
BASIS_NONE = 'none'
RECORDED_BASES = frozenset({BASIS_PURPOSE, BASIS_RELATION})

# The page each filled field shows on (the hand-off summary counts them by page).
PAGE_BOUNDARY_CONDITIONS = 'Boundary Conditions'
PAGE_CELL_ZONES = 'Cell Zones'
PAGE_REFERENCE_VALUES = 'Reference Values'
# The page of a field filled with no page given.
FIELD_PAGES = {FIELD_BOUNDARY_TYPE: PAGE_BOUNDARY_CONDITIONS}


class HandoffValues:
    """The record of one case. ``save`` writes it; nothing is written before."""

    def __init__(self, path: Path, data: Optional[dict] = None):
        self.path = Path(path)
        entries = (data or {}).get('entries') if isinstance(data, dict) else None
        self._entries: Dict[str, dict] = {}
        for sid, entry in (entries or {}).items():
            if isinstance(entry, dict):
                fields = entry.get('fields') if isinstance(entry.get('fields'), dict) else {}
                self._entries[str(sid)] = {
                    'target': dict(entry['target']) if isinstance(entry.get('target'), dict) else None,
                    'fields': {str(f): {'file': v.get('file'), 'changed': bool(v.get('changed')),
                                        'page': v.get('page') if isinstance(v.get('page'), str)
                                        else FIELD_PAGES.get(str(f))}
                               for f, v in fields.items() if isinstance(v, dict)}}

    # -- storage --------------------------------------------------------------
    @classmethod
    def load(cls, constantPath: Path) -> 'HandoffValues':
        path = Path(constantPath) / RECORD_FILE_NAME
        data = None
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                logger.warning('Hand-off value record %s unreadable; starting empty.', path, exc_info=True)
        return cls(path, data)

    def toDict(self) -> dict:
        return {'version': RECORD_VERSION,
                'entries': {sid: {'target': e['target'],
                                  'fields': {f: dict(v) for f, v in e['fields'].items()}}
                            for sid, e in self._entries.items()}}

    def save(self):
        """Write the record (OSError raised). An empty record removes the file."""
        if not self._entries:
            self.path.unlink(missing_ok=True)
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(self.path, json.dumps(self.toDict(), indent=2, sort_keys=True))

    # -- the record -------------------------------------------------------------
    def clear(self):
        self._entries = {}

    def isEmpty(self) -> bool:
        return not self._entries

    def stableIds(self) -> list:
        return list(self._entries)

    def target(self, stable_id: str) -> Optional[dict]:
        entry = self._entries.get(stable_id)
        return dict(entry['target']) if entry and entry['target'] else None

    def fields(self, stable_id: str) -> list:
        entry = self._entries.get(stable_id)
        return list(entry['fields']) if entry else []

    def find(self, kind: str, region: str, name: str) -> Optional[str]:
        """The stable id whose target is (kind, region, name), or None."""
        for sid, entry in self._entries.items():
            t = entry['target'] or {}
            if t.get('kind') == kind and t.get('region', '') == region and t.get('name') == name:
                return sid
        return None

    def set_filled(self, stable_id: str, field: str, value, target: Optional[dict] = None,
                   page: Optional[str] = None):
        """Record that ``field`` of the object with ``stable_id`` was filled with the file's ``value``.
        ``page`` is the page the field shows on; when omitted, the field's usual page (FIELD_PAGES)."""
        entry = self._entries.setdefault(str(stable_id), {'target': None, 'fields': {}})
        if target is not None:
            entry['target'] = dict(target)
        entry['fields'][field] = {'file': value, 'changed': False,
                                  'page': page if page is not None else FIELD_PAGES.get(field)}

    def page(self, stable_id: str, field: str) -> Optional[str]:
        """The page a recorded field shows on, or None."""
        entry = self._entries.get(stable_id)
        value = entry['fields'].get(field) if entry else None
        return value['page'] if value else None

    def by_page(self) -> Dict[str, int]:
        """{page name: count of filled fields} over the whole record (a field with no page is not counted)."""
        counts: Dict[str, int] = {}
        for e in self._entries.values():
            for v in e['fields'].values():
                if v['page']:
                    counts[v['page']] = counts.get(v['page'], 0) + 1
        return counts

    def has(self, stable_id: str, field: str) -> bool:
        entry = self._entries.get(stable_id)
        return bool(entry) and field in entry['fields']

    def file_value(self, stable_id: str, field: str):
        """The value the file gave, or None when the field was not filled from the file."""
        entry = self._entries.get(stable_id)
        value = entry['fields'].get(field) if entry else None
        return value['file'] if value else None

    def is_changed(self, stable_id: str, field: str) -> bool:
        entry = self._entries.get(stable_id)
        value = entry['fields'].get(field) if entry else None
        return bool(value and value['changed'])

    def mark_changed(self, stable_id: str, field: str, changed: bool = True) -> bool:
        """Set the changed flag of a recorded field. True when it flipped."""
        entry = self._entries.get(stable_id)
        value = entry['fields'].get(field) if entry else None
        if not value or value['changed'] == bool(changed):
            return False
        value['changed'] = bool(changed)
        return True

    def note_value(self, stable_id: str, field: str, current) -> bool:
        """The field now holds ``current``: it is changed when that differs from the file's value.
        True when the flag flipped (a field set back to the file's value is unchanged again)."""
        if not self.has(stable_id, field):
            return False
        return self.mark_changed(stable_id, field, current != self.file_value(stable_id, field))

    def reset(self, stable_id: str, field: str):
        """The reset arrow: the file's value, which the caller writes back; the field is unchanged again.
        KeyError when the field was not filled from the file."""
        if not self.has(stable_id, field):
            raise KeyError(f'{stable_id}/{field} was not filled from the hand-off file')
        self.mark_changed(stable_id, field, False)
        return self.file_value(stable_id, field)

    def changed(self) -> list:
        """(stable id, field) of every field the person has changed."""
        return [(sid, f) for sid, e in self._entries.items() for f, v in e['fields'].items() if v['changed']]


def load_record(case_dir) -> HandoffValues:
    """The record of the case folder ``case_dir`` (``<project>/case``); empty when there is none."""
    return HandoffValues.load(Path(case_dir) / 'constant')


def for_case() -> Optional[HandoffValues]:
    """The record of the open case, or None when no case is open (nothing is written then)."""
    try:
        from foamflow.openfoam.file_system import FileSystem
        if not FileSystem.hasCase():   # no case: never write into the working directory
            return None
        return HandoffValues.load(FileSystem.constantPath())
    except Exception:                  # noqa: BLE001 - no readable case: no record
        return None


def patch_target(rname: str, name: str) -> dict:
    return {'kind': TARGET_PATCH, 'region': rname, 'name': name}


def boundary_type_entry(record: Optional[HandoffValues], rname: str, name: str) -> Optional[str]:
    """The stable id of the boundary (rname, name) when its type was filled from the file, else None."""
    if record is None:
        return None
    sid = record.find(TARGET_PATCH, rname, name)
    return sid if sid is not None and record.has(sid, FIELD_BOUNDARY_TYPE) else None


def note_boundary_types(changes) -> bool:
    """The person (or the API) set these boundaries' types: ``changes`` is [(rname, name, type value)].
    Each type filled from the file is marked changed, or unchanged again when set back to the file's
    value. Saves the record when a flag flipped (OSError raised). True when it did."""
    record = for_case()
    if record is None:
        return False
    flipped = False
    for rname, name, value in changes:
        sid = boundary_type_entry(record, rname, name)
        if sid is not None and record.note_value(sid, FIELD_BOUNDARY_TYPE, value):
            flipped = True
    if flipped:
        record.save()
    return flipped


def record_loaded_boundaries(boundaries: dict, handoff) -> Optional[HandoffValues]:
    """The record of a mesh just loaded: every boundary type filled from the hand-off file's patch
    purpose or relation, by the patch's stable id. A mesh with no hand-off file records nothing (the
    previous mesh's record is removed). Written to the open case; returns it (None with no case)."""
    record = for_case()
    if record is None:
        return None
    record.clear()
    if handoff is not None:
        for rname, regionBoundaries in boundaries.items():
            for bcname, b in regionBoundaries.items():
                if b.get('unknownType') or b.get('hintBasis') not in RECORDED_BASES:
                    continue
                bctype = getattr(b.get('bctype'), 'value', b.get('bctype'))
                record.set_filled(handoff.patchStableId(rname, bcname), FIELD_BOUNDARY_TYPE, str(bctype),
                                  target=patch_target(rname, bcname), page=PAGE_BOUNDARY_CONDITIONS)
    record.save()
    return record


# ------------------------------------------------- HO3 G5 (plan part 3, wave 2; module tail)
# The record of a mesh just loaded also holds the mesh details FoamFlow takes from the file (each
# patch's geometry, each region's and cell zone's extent, a 2D or wedge dimensionality), by the
# item's stable id and the page that uses it, so the import summary counts them. A failed check
# records nothing (openfoam/polymesh/handoff_mesh_details.py recordMeshDetails). Appended so no
# cited line moves (FF-H712).
PAGE_INITIALIZATION = 'Initialization'
PAGE_MONITORS = 'Monitors'

# fields filled when the person applies an offer (the reset arrow restores them)
FIELD_REFERENCE_AREA = 'referenceArea'

_record_loaded_boundaries_types_only = record_loaded_boundaries


def _record_loaded_boundaries_with_details(boundaries: dict, handoff) -> Optional[HandoffValues]:
    record = _record_loaded_boundaries_types_only(boundaries, handoff)
    if record is None or handoff is None:
        return record
    from foamflow.openfoam.polymesh import handoff_mesh_details
    if handoff_mesh_details.recordMeshDetails(record, handoff):
        record.save()
    return record


_record_loaded_boundaries_with_details.__wrapped__ = _record_loaded_boundaries_types_only
record_loaded_boundaries = _record_loaded_boundaries_with_details


def note_field(stable_id: str, field: str, current) -> bool:
    """A recorded field now holds ``current`` (the person saved it): marked changed, or unchanged
    again when it equals the file's value. Saves when the flag flipped. True when it did."""
    record = for_case()
    if record is None or not record.has(stable_id, field):
        return False
    if record.note_value(stable_id, field, current):
        record.save()
        return True
    return False


def fill_from_offer(stable_id: str, field: str, value, target: dict, page: str) -> bool:
    """The person applied an offer from the file's values: record the value it filled, so the reset
    arrow can restore it once the person changes the field. Saves; False with no case."""
    record = for_case()
    if record is None:
        return False
    record.set_filled(stable_id, field, value, target=target, page=page)
    record.save()
    return True


# ------------------------------------------------- HO3 wave 3 lane W3A (G5 set-up fills; module tail)
# The record of a mesh from a .foammesh also holds the set-up values W3A takes from the file
# (base/boundary/handoff_setup.py recordSetup): each rotating part's origin and axis (Cell Zones), the
# domain's reference length and area (Reference Values), the force-monitor directions and centre
# (Monitors), the bounds (Initialization), the up axis (General) and each surface's opening values
# (Boundary Conditions). The reference length and area are filled at import (G4); on a re-import the
# G7 rule decides instead (mesh/foammesh_reimport.py, W3A block). Only a .foammesh import is read
# (Q-F5). Appended so no cited line moves (FF-H712).
PAGE_GENERAL = 'General'

_record_loaded_boundaries_noW3A = record_loaded_boundaries


def _record_loaded_boundaries_with_setup(boundaries: dict, handoff) -> Optional[HandoffValues]:
    record = _record_loaded_boundaries_noW3A(boundaries, handoff)
    if record is None or handoff is None:
        return record
    from foamflow.base.boundary import handoff_setup
    from foamflow.openfoam.file_system import FileSystem
    setupHandoff = handoff_setup.setupHandoff(FileSystem.caseRoot())
    if setupHandoff is None or not handoff_setup.recordSetup(record, setupHandoff):
        return record
    record.save()
    from foamflow.mesh import foammesh_reimport
    if foammesh_reimport.armed() is None:      # a re-import keeps the person's values (G7)
        handoff_setup.fillReferenceValues(record)
    return record


_record_loaded_boundaries_with_setup.__wrapped__ = _record_loaded_boundaries_noW3A
record_loaded_boundaries = _record_loaded_boundaries_with_setup


# ------------------------------------------------- HO3 wave 3 lane W3B (G5 setup fills; module tail)
# The record of a mesh just loaded also holds what lane W3B fills from the setup block, after the
# regions are written: the porous jump length from a jump surface's carried thickness (both patches,
# base/boundary/handoff_jumps.py) and the region material selected from the carried name when the
# project has a material of that name (base/boundary/handoff_regions.py; Q-F4: never created). The Fan
# and Porous Jump types themselves are boundary types filled from the jump relation (recorded above
# as boundaryType). Appended so no cited line moves (FF-H712).
FIELD_POROUS_JUMP_LENGTH = 'porousJumpLength'
FIELD_REGION_MATERIAL = 'material'
TARGET_REGION = 'region'

_record_loaded_boundaries_noW3B = record_loaded_boundaries


def _record_loaded_boundaries_W3B(boundaries: dict, handoff) -> Optional[HandoffValues]:
    record = _record_loaded_boundaries_noW3B(boundaries, handoff)
    if record is None or handoff is None:
        return record
    from foamflow.base.boundary import handoff_jumps, handoff_regions
    from foamflow.coredb import coredb
    filled = 0
    for fill in (handoff_jumps.fillLengths, handoff_regions.fillMaterials):
        try:
            with coredb.CoreDB():
                filled += fill(record, handoff)
        except Exception:  # noqa: BLE001 - the mesh is loaded; only this fill failed
            logger.warning('W3B set-up fill %s failed', getattr(fill, '__name__', fill), exc_info=True)
    if filled:
        record.save()
    return record


_record_loaded_boundaries_W3B.__wrapped__ = _record_loaded_boundaries_noW3B
record_loaded_boundaries = _record_loaded_boundaries_W3B
