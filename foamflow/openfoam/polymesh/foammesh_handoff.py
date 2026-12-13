#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""FoamMesh's hand-off file, ``constant/foammesh_handoff.json``, read as data.

FoamMesh (1.1.4 and later) writes this file beside the polyMesh it exports. It
says what FoamMesh built: regions and whether each is fluid or solid, every
patch with its mesh type and parameters, which patches are coupled to which
(``relations``), which patches a utility made (``auxiliaryPatches``), and what
each ordinary patch is for (``purpose``: inlet, outlet, wall, ...).

FoamFlow never imports FoamMesh. This module reads the JSON and answers the
questions the import path asks:

* at import (``checkSource``): is the file usable for the mesh being imported?
  Its checksums are compared with the SOURCE mesh files, because the copy's
  ``boundary`` is rewritten later. A usable file is copied into the case, so
  its presence in the case's ``constant/`` means "accepted".
* after import (``load`` / ``current``): which patches to keep, which type each
  patch has, which patch is paired with which, and what purpose to propose.

No file means today's behaviour, exactly: every caller checks for ``None``.
Nothing here fills a physical value.

Manifest version 2 (FoamMesh ``handoff_v2.py``; plan part 2 R13-R15, part 3
G3) keeps every version 1 key and adds ``setup``, ``meshDetails``, region
and zone measurements, patch ``geometry`` and ``layers``, relation side
lists with ``verification``, ``couplings`` and ``export``. Version 1 files
are still read; a later version is refused. Every measured value may be
null, which means "not measured": the accessors answer ``None`` for it, and
for a malformed value too. A key this module does not know is ignored. A
``setup`` item whose FoamMesh ``check`` failed, and a relation whose
``verification`` failed, is read but flagged (``CarriedItem.failed``) with
FoamMesh's reason kept: it fills no field.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

HANDOFF_FILE_NAME = 'foammesh_handoff.json'
SCHEMA_NAME = 'foammesh-handoff'
SUPPORTED_SCHEMA_VERSION = 2
# Every version this FoamFlow reads (version 1: the plain folder export's sidecar).
SUPPORTED_SCHEMA_VERSIONS = (1, 2)

# Version 2 (FoamMesh handoff_v2.py).
MESH_ROOT_OPENFOAM = 'openfoam'
MESH_ROOT_SU2 = 'su2'
SETUP_VERSION = 1
DETAIL_LEVELS = ('cells', 'boundary', 'none')
DIMENSIONALITIES = ('3D', '2D', 'wedge')
RELATION_SLIDING_INTERFACE = 'slidingInterface'
RELATION_JUMP = 'jump'
JUMP_KINDS = ('fan', 'porous')
VERIFIED = 'verified'
FAILED = 'failed'
NOT_CHECKED = 'notChecked'

# FoamMesh calls the single region 'region0'; FoamFlow calls it ''.
SINGLE_REGION_NAME = 'region0'

# Patch types that are kept even with zero faces: they ARE the coupling, or
# the error patch the stitcher fills (HANDOVER 1.1.6 §3.3, §3.4, §5.2).
KEPT_ZERO_FACE_TYPES = frozenset({'nonConformalMappedWall', 'nonConformalCyclic', 'nonConformalError'})

# Constraint and coupled mesh types: their purpose is ignored (1.1.6 copies the
# source surface's purpose onto them, §3.4) and the type decides the field.
CONSTRAINT_OR_COUPLED_TYPES = frozenset({
    'cyclic', 'cyclicAMI', 'cyclicACMI', 'cyclicSlip', 'nonConformalCyclic', 'nonConformalError',
    'nonConformalMappedWall', 'mappedWall', 'mappedPatch', 'empty', 'symmetry', 'symmetryPlane',
    'wedge', 'processor',
})

# Purposes that propose a boundary-condition family (§4.5). Anything else
# (far_field, unclassified, none) proposes nothing; the user picks.
PROPOSING_PURPOSES = frozenset({'inlet', 'outlet', 'wall', 'symmetry', 'empty', 'wedge'})


def toFoamFlowRegion(name: str) -> str:
    return '' if name == SINGLE_REGION_NAME else name


@dataclass
class HandoffCheck:
    """The outcome of reading a hand-off file at import."""
    handoff: Optional['Handoff'] = None     # None: import as an ordinary mesh
    found: bool = False
    messages: List[str] = field(default_factory=list)   # shown to the user
    failures: List[dict] = field(default_factory=list)  # validation.failures of a failed file

    @property
    def accepted(self) -> bool:
        return self.handoff is not None


class Handoff:
    """A hand-off file that has been accepted for the mesh in the case."""

    def __init__(self, data: dict, path: Optional[Path] = None):
        self._data = data
        self.path = path
        self._patches: Dict[Tuple[str, str], dict] = {}
        for p in data.get('patches') or []:
            if isinstance(p, dict) and 'name' in p:
                self._patches[(toFoamFlowRegion(str(p.get('region', SINGLE_REGION_NAME))), str(p['name']))] = p
        self._relations: Dict[str, dict] = {}
        for r in data.get('relations') or []:
            if isinstance(r, dict) and r.get('id'):
                self._relations[str(r['id'])] = r
        self._auxiliary = set()
        for a in data.get('auxiliaryPatches') or []:
            if isinstance(a, dict) and 'patch' in a:
                self._auxiliary.add((toFoamFlowRegion(str(a.get('region', SINGLE_REGION_NAME))), str(a['patch'])))

    # -- file-level -------------------------------------------------------
    @property
    def data(self) -> dict:
        return self._data

    @property
    def producerVersion(self) -> str:
        return str((self._data.get('producer') or {}).get('version', ''))

    @property
    def route(self) -> str:
        return str(self._data.get('route', ''))

    @property
    def validationStatus(self) -> str:
        return str((self._data.get('validation') or {}).get('status', ''))

    # -- regions ----------------------------------------------------------
    def regions(self) -> List[dict]:
        return [r for r in (self._data.get('regions') or []) if isinstance(r, dict)]

    def regionNames(self) -> List[str]:
        """FoamFlow region names, in the file's order ('' for a single region)."""
        return [toFoamFlowRegion(str(r.get('name', ''))) for r in self.regions()]

    def fluidSolid(self, rname: str) -> str:
        """'fluid', 'solid' or 'unknown' (ask the user)."""
        for r in self.regions():
            if toFoamFlowRegion(str(r.get('name', ''))) == rname:
                value = str(r.get('fluidSolid') or 'unknown')
                return value if value in ('fluid', 'solid') else 'unknown'
        return 'unknown'

    # -- patches ----------------------------------------------------------
    def patch(self, rname: str, name: str) -> Optional[dict]:
        return self._patches.get((rname, name))

    def patches(self, rname: Optional[str] = None) -> List[dict]:
        return [p for (r, _), p in self._patches.items() if rname is None or r == rname]

    def isAuxiliary(self, rname: str, name: str) -> bool:
        return (rname, name) in self._auxiliary

    def keepsPatch(self, rname: str, name: str, meshType: str) -> bool:
        """A zero-face patch that must survive removeVoidBoundaries."""
        if self.isAuxiliary(rname, name) or meshType in KEPT_ZERO_FACE_TYPES:
            return True
        p = self.patch(rname, name)
        return bool(p and p.get('auxiliary'))

    def meshType(self, rname: str, name: str) -> Optional[str]:
        p = self.patch(rname, name)
        return str(p['type']) if p and p.get('type') else None

    def parameters(self, rname: str, name: str) -> dict:
        p = self.patch(rname, name)
        params = (p or {}).get('parameters') or {}
        return dict(params) if isinstance(params, dict) else {}

    def role(self, rname: str, name: str) -> Optional[str]:
        p = self.patch(rname, name)
        return (p or {}).get('role')

    def purpose(self, rname: str, name: str) -> Optional[str]:
        """The proposing purpose of an ordinary patch, or None.

        None for constraint and coupled types (the type decides, §3.4), for
        purposes that propose nothing, and for patches the file does not list.
        """
        p = self.patch(rname, name)
        if not p:
            return None
        if str(p.get('type', '')) in CONSTRAINT_OR_COUPLED_TYPES:
            return None
        purpose = p.get('purpose')
        return purpose if purpose in PROPOSING_PURPOSES else None

    def isBlockingBaffle(self, rname: str, name: str) -> bool:
        """Either side of a blocking baffle: '<n>' with role blockingBaffle, or its '<n>_slave'."""
        if self.role(rname, name) == 'blockingBaffle':
            return True
        return name.endswith('_slave') and self.role(rname, name[:-len('_slave')]) == 'blockingBaffle'

    def isNonConformalOriginal(self, rname: str, name: str) -> bool:
        """The original surface of a non-conformal couple (keeps its faces, needs a wall condition).

        A patch that a nonConformal* patch of its region names as `originalPatch`.
        """
        for p in self.patches(rname):
            if (str(p.get('type', '')) in ('nonConformalMappedWall', 'nonConformalCyclic')
                    and str((p.get('parameters') or {}).get('originalPatch', '')) == name):
                return True
        return False

    # -- pairs by identity --------------------------------------------------
    def relation(self, relationId: str) -> Optional[dict]:
        return self._relations.get(relationId)

    def relations(self) -> List[dict]:
        return list(self._relations.values())

    def partner(self, rname: str, name: str) -> Optional[Tuple[str, str]]:
        """The patch coupled to (rname, name), matched by identity, or None.

        Identity is a relation listing both patches in exportedPatches AND each
        patch's own neighbourRegion/neighbourPatch pointing at the other. A
        name pattern (<n>/<n>_slave) never pairs anything.
        """
        p = self.patch(rname, name)
        if not p:
            return None
        for rid in p.get('relationIds') or []:
            rel = self.relation(str(rid))
            if not rel or rel.get('verification') == FAILED:
                continue    # version 2: a relation FoamMesh's check failed pairs nothing (it fills no field)
            exported = [(toFoamFlowRegion(str(e.get('region', SINGLE_REGION_NAME))), str(e.get('patch', '')))
                        for e in rel.get('exportedPatches') or [] if isinstance(e, dict)]
            if (rname, name) not in exported or len(exported) != 2:
                continue
            other = exported[0] if exported[1] == (rname, name) else exported[1]
            if self._pointsAt(rname, name, other) and self._pointsAt(other[0], other[1], (rname, name)):
                return other
        return None

    def _pointsAt(self, rname: str, name: str, target: Tuple[str, str]) -> bool:
        p = self.patch(rname, name)
        if not p:
            return False
        params = p.get('parameters') or {}
        npatch = params.get('neighbourPatch')
        if npatch is None:
            return False
        nregion = params.get('neighbourRegion')
        nregion = rname if nregion in (None, '') else toFoamFlowRegion(str(nregion))
        return (nregion, str(npatch)) == target

    def relationFor(self, rname: str, name: str) -> Optional[dict]:
        p = self.patch(rname, name)
        for rid in (p or {}).get('relationIds') or []:
            rel = self.relation(str(rid))
            if rel:
                return rel
        return None

    def patchUuids(self, rname: str, name: str) -> List[str]:
        p = self.patch(rname, name)
        return [str(s['patchUuid']) for s in (p or {}).get('sources') or []
                if isinstance(s, dict) and s.get('patchUuid')]

    # -- version 2: file level ----------------------------------------------
    @property
    def schemaVersion(self) -> int:
        return int(self._data.get('schemaVersion') or 1)

    @property
    def meshRoot(self) -> str:
        """The archive folder of the mesh: 'openfoam' or 'su2' (version 1: 'openfoam')."""
        root = (self._data.get('mesh') or {}).get('root')
        return root if root in (MESH_ROOT_OPENFOAM, MESH_ROOT_SU2) else MESH_ROOT_OPENFOAM

    # -- version 2: setup (the CAD data carried for the solver set-up) ------
    def setup(self) -> dict:
        """The ``setup`` block; ``{'version': 1}`` when the file carries none (version 1 too)."""
        block = self._data.get('setup')
        return dict(block) if isinstance(block, dict) else {'version': SETUP_VERSION}

    def hasSetup(self) -> bool:
        """Whether ``setup`` holds anything beside its version."""
        return any(key != 'version' and value not in (None, [], {}) for key, value in self.setup().items())

    def setupItems(self, kind: str) -> List['CarriedItem']:
        """The items of one ``setup`` key (``rotatingParts``, ``surfaces``, ``jumpSurfaces``,
        ``regions``, ``symmetry``, ``datums``; ``domain`` and ``frame`` give one item), each
        flagged when its FoamMesh check failed. A key the file does not carry gives []."""
        value = self.setup().get(kind)
        if isinstance(value, dict):
            value = [value]
        if not isinstance(value, list):
            return []
        return [CarriedItem.fromSetup(kind, item) for item in value if isinstance(item, dict)]

    def usableSetupItems(self, kind: str) -> List['CarriedItem']:
        """The items of one ``setup`` key that may fill fields: those whose FoamMesh check did not fail."""
        return [item for item in self.setupItems(kind) if item.usable]

    def rotatingParts(self) -> List['CarriedItem']:
        return self.setupItems('rotatingParts')

    def setupDomain(self) -> Optional['CarriedItem']:
        items = self.setupItems('domain')
        return items[0] if items else None

    def setupFrame(self) -> Optional['CarriedItem']:
        items = self.setupItems('frame')
        return items[0] if items else None

    def setupSurfaces(self) -> List['CarriedItem']:
        return self.setupItems('surfaces')

    def jumpSurfaces(self) -> List['CarriedItem']:
        return self.setupItems('jumpSurfaces')

    def setupRegions(self) -> List['CarriedItem']:
        return self.setupItems('regions')

    def symmetryPlanes(self) -> List['CarriedItem']:
        return self.setupItems('symmetry')

    def datums(self) -> List['CarriedItem']:
        return self.setupItems('datums')

    def failedItems(self) -> List['CarriedItem']:
        """Every carried item that fills no field because FoamMesh's check of it failed:
        the ``setup`` items, then the relations whose verification failed (the summary lists them)."""
        out = []
        for kind, value in self.setup().items():
            if kind != 'version':
                out.extend(item for item in self.setupItems(kind) if item.failed)
        out.extend(item for item in self.relationItems() if item.failed)
        return out

    # -- version 2: mesh-wide details --------------------------------------
    def meshDetails(self) -> Optional[dict]:
        """``meshDetails`` as written, or None (version 1, or not written)."""
        block = self._data.get('meshDetails')
        return dict(block) if isinstance(block, dict) else None

    def meshDetailLevel(self) -> str:
        """'cells', 'boundary' or 'none' (nothing measured)."""
        level = (self.meshDetails() or {}).get('level')
        return level if level in DETAIL_LEVELS else 'none'

    def meshCounts(self) -> Optional[dict]:
        return _counts((self.meshDetails() or {}).get('counts'))

    def meshBoundingBox(self) -> Optional[dict]:
        return _box((self.meshDetails() or {}).get('boundingBox'))

    def meshVolume(self) -> Optional[float]:
        return _num((self.meshDetails() or {}).get('volume'))

    def checkMesh(self) -> Optional[dict]:
        """FoamMesh's checkMesh summary of the exported mesh, or None (not run)."""
        value = (self.meshDetails() or {}).get('checkMesh')
        return dict(value) if isinstance(value, dict) else None

    def meshNotes(self) -> List[str]:
        return _notes((self.meshDetails() or {}).get('notes'))

    # -- version 2: regions --------------------------------------------------
    def region(self, rname: str) -> Optional[dict]:
        """The file's entry for FoamFlow region ``rname`` ('' for a single region)."""
        for r in self.regions():
            if toFoamFlowRegion(str(r.get('name', ''))) == rname:
                return r
        return None

    def regionCounts(self, rname: str) -> Optional[dict]:
        return _counts((self.region(rname) or {}).get('counts'))

    def regionVolume(self, rname: str) -> Optional[float]:
        return _num((self.region(rname) or {}).get('volume'))

    def regionCentre(self, rname: str) -> Optional[List[float]]:
        return _vector((self.region(rname) or {}).get('centre'))

    def regionBoundingBox(self, rname: str) -> Optional[dict]:
        return _box((self.region(rname) or {}).get('boundingBox'))

    def regionDetailLevel(self, rname: str) -> str:
        level = (self.region(rname) or {}).get('detailLevel')
        return level if level in DETAIL_LEVELS else 'none'

    def regionCellSize(self, rname: str) -> Optional[dict]:
        """``{smallest, largest, typical}``; None unless FoamMesh measured the cells (detailLevel 'cells')."""
        if self.regionDetailLevel(rname) != 'cells':
            return None
        value = (self.region(rname) or {}).get('cellSize')
        if not isinstance(value, dict):
            return None
        out = {key: _num(value.get(key)) for key in ('smallest', 'largest', 'typical')}
        return out if all(v is not None for v in out.values()) else None

    def regionInsidePoint(self, rname: str) -> Optional[List[float]]:
        return _vector((self.region(rname) or {}).get('insidePoint'))

    def regionMaterial(self, rname: str) -> Optional[str]:
        """The material name set in FoamCAD, or None. A name only: FoamFlow's own list decides."""
        value = (self.region(rname) or {}).get('material')
        return value if isinstance(value, str) and value else None

    def regionNotes(self, rname: str) -> List[str]:
        return _notes((self.region(rname) or {}).get('notes'))

    # -- version 2: patches ---------------------------------------------------
    def patchStableId(self, rname: str, name: str) -> str:
        """The id that follows the patch across re-exports: its source surfaces' ``patchUuid``
        (several joined by '+', sorted). A patch with none falls back to its region and name,
        which a rename does not survive."""
        uuids = sorted(set(self.patchUuids(rname, name)))
        if not uuids:
            return f'name:{rname or SINGLE_REGION_NAME}/{name}'
        sid = '+'.join(uuids)
        # Two patches made from the same surfaces (a baffle's two sides): the id names the side too.
        twins = [key for key in self._patches if sorted(set(self.patchUuids(*key))) == uuids]
        return sid if len(twins) < 2 else f'{sid}@{rname or SINGLE_REGION_NAME}/{name}'

    def patchGeometry(self, rname: str, name: str) -> Optional[dict]:
        """``{area, normal, axis, centre, planar, planarDeviation, boundingBox}``, each None when not
        measured; None when the patch has no geometry (version 1, or not measured)."""
        value = (self.patch(rname, name) or {}).get('geometry')
        if not isinstance(value, dict):
            return None
        planar = value.get('planar')
        return {'area': _num(value.get('area')), 'normal': _vector(value.get('normal')),
                'axis': _vector(value.get('axis')), 'centre': _vector(value.get('centre')),
                'planar': planar if isinstance(planar, bool) else None,
                'planarDeviation': _num(value.get('planarDeviation')),
                'boundingBox': _box(value.get('boundingBox'))}

    def patchLayers(self, rname: str, name: str) -> Optional[dict]:
        """``{requested, achieved, firstLayerThickness, coverage}``, each None when not measured;
        None when the patch has no layer record."""
        value = (self.patch(rname, name) or {}).get('layers')
        if not isinstance(value, dict):
            return None
        requested = value.get('requested')
        return {'requested': requested if isinstance(requested, int) and not isinstance(requested, bool) else None,
                'achieved': _num(value.get('achieved')),
                'firstLayerThickness': _num(value.get('firstLayerThickness')),
                'coverage': _num(value.get('coverage'))}

    # -- version 2: zones -------------------------------------------------------
    def zones(self, rname: Optional[str] = None, kind: Optional[str] = None) -> List[dict]:
        """The file's zones (``cellZone``, ``faceZone``, ``pointZone``), of one region and kind when given."""
        out = []
        for z in self._data.get('zones') or []:
            if not isinstance(z, dict) or 'name' not in z:
                continue
            if rname is not None and toFoamFlowRegion(str(z.get('region', SINGLE_REGION_NAME))) != rname:
                continue
            if kind is not None and z.get('kind') != kind:
                continue
            out.append(z)
        return out

    def zone(self, rname: str, name: str, kind: Optional[str] = None) -> Optional[dict]:
        for z in self.zones(rname, kind):
            if str(z['name']) == name:
                return z
        return None

    def zoneStableId(self, rname: str, name: str, kind: str) -> str:
        """The zone's own id when FoamMesh writes one; until then its region, kind and name."""
        z = self.zone(rname, name, kind) or {}
        if z.get('id'):
            return str(z['id'])
        return f'zone:{rname or SINGLE_REGION_NAME}/{kind}/{name}'

    def zonePurpose(self, rname: str, name: str, kind: Optional[str] = None) -> Optional[str]:
        value = (self.zone(rname, name, kind) or {}).get('purpose')
        return value if isinstance(value, str) and value else None

    def zoneCells(self, rname: str, name: str) -> Optional[int]:
        value = (self.zone(rname, name, 'cellZone') or {}).get('cells')
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    def zoneFaces(self, rname: str, name: str) -> Optional[int]:
        value = (self.zone(rname, name, 'faceZone') or {}).get('faces')
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    def zoneVolume(self, rname: str, name: str) -> Optional[float]:
        return _num((self.zone(rname, name, 'cellZone') or {}).get('volume'))

    def zoneArea(self, rname: str, name: str) -> Optional[float]:
        return _num((self.zone(rname, name, 'faceZone') or {}).get('area'))

    def zoneCentre(self, rname: str, name: str, kind: Optional[str] = None) -> Optional[List[float]]:
        return _vector((self.zone(rname, name, kind) or {}).get('centre'))

    def zoneBoundingBox(self, rname: str, name: str, kind: Optional[str] = None) -> Optional[dict]:
        return _box((self.zone(rname, name, kind) or {}).get('boundingBox'))

    # -- version 2: relations ---------------------------------------------------
    def relationSides(self, relationId: str) -> Tuple[List[dict], List[dict]]:
        """(owner sides, neighbour sides). Version 2 writes lists; a version 1 single side is
        given as a one-item list."""
        rel = self.relation(relationId) or {}
        return _sides(rel.get('owner')), _sides(rel.get('neighbour'))

    def relationKind(self, relationId: str) -> Optional[str]:
        value = (self.relation(relationId) or {}).get('kind')
        return str(value) if value else None

    def jumpKind(self, relationId: str) -> Optional[str]:
        """'fan' or 'porous' for a ``jump`` relation, else None."""
        rel = self.relation(relationId) or {}
        value = rel.get('jumpKind')
        return value if rel.get('kind') == RELATION_JUMP and value in JUMP_KINDS else None

    def relationsOfKind(self, kind: str) -> List[dict]:
        return [r for r in self.relations() if r.get('kind') == kind]

    def relationTransform(self, relationId: str) -> Optional[dict]:
        value = (self.relation(relationId) or {}).get('transform')
        return dict(value) if isinstance(value, dict) and value else None

    def relationShared(self, relationId: str) -> bool:
        return (self.relation(relationId) or {}).get('shared') is True

    def relationVerification(self, relationId: str) -> Tuple[str, str]:
        """(``verified``/``failed``/``notChecked``, FoamMesh's reason). A version 1 relation, which
        has no verification, is 'notChecked'."""
        rel = self.relation(relationId) or {}
        status = rel.get('verification')
        if status not in (VERIFIED, FAILED, NOT_CHECKED):
            status = NOT_CHECKED
        return status, str(rel.get('verificationReason') or '')

    def relationItems(self) -> List['CarriedItem']:
        """Every relation as a carried item, flagged when its verification failed."""
        return [CarriedItem.fromRelation(r) for r in self.relations()]

    # -- version 2: couplings and export -----------------------------------------
    def couplings(self) -> List[dict]:
        return [dict(c) for c in self._data.get('couplings') or [] if isinstance(c, dict)]

    def export(self) -> Optional[dict]:
        block = self._data.get('export')
        return dict(block) if isinstance(block, dict) else None

    def dimensionality(self) -> Optional[str]:
        """'3D', '2D' or 'wedge'; None when the file does not say (version 1)."""
        value = (self.export() or {}).get('dimensionality')
        return value if value in DIMENSIONALITIES else None

    def exportThickness(self) -> Optional[float]:
        """The 2D mesh's thickness, else None."""
        return _num((self.export() or {}).get('thickness')) if self.dimensionality() == '2D' else None

    def exportNormal(self) -> Optional[List[float]]:
        """The 2D mesh's normal, else None."""
        return _vector((self.export() or {}).get('normal')) if self.dimensionality() == '2D' else None

    def exportAxis(self) -> Optional[dict]:
        """The wedge's axis ``{point, direction}`` (each None when not measured), else None."""
        value = (self.export() or {}).get('axis')
        if self.dimensionality() != 'wedge' or not isinstance(value, dict):
            return None
        return {'point': _vector(value.get('point')), 'direction': _vector(value.get('direction'))}

    def exportAngleDegrees(self) -> Optional[float]:
        return _num((self.export() or {}).get('angleDegrees')) if self.dimensionality() == 'wedge' else None

    def exportPatches(self) -> List[Tuple[str, str]]:
        """(region, patch) of the patches the dimensionality was read from."""
        return [(toFoamFlowRegion(str(p.get('region', SINGLE_REGION_NAME))), str(p.get('patch', '')))
                for p in (self.export() or {}).get('patches') or [] if isinstance(p, dict)]


# ---------------------------------------------------------------------------
# version 2 values

def _sides(value) -> List[dict]:
    """A relation's owner or neighbour: a list of side dicts (a version 1 single side is one item)."""
    if isinstance(value, dict):
        return [value]
    return [s for s in value if isinstance(s, dict)] if isinstance(value, list) else []


def _num(value) -> Optional[float]:
    """A finite number, else None ("not measured"; a malformed value too)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def _vector(value) -> Optional[List[float]]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        return None
    out = [_num(v) for v in value]
    return out if all(v is not None for v in out) else None


def _box(value) -> Optional[dict]:
    if not isinstance(value, dict):
        return None
    lo, hi = _vector(value.get('min')), _vector(value.get('max'))
    return {'min': lo, 'max': hi} if lo is not None and hi is not None else None


def _counts(value) -> Optional[dict]:
    if not isinstance(value, dict):
        return None
    return {key: (value.get(key) if isinstance(value.get(key), int) and not isinstance(value.get(key), bool)
                  else None) for key in ('points', 'faces', 'internalFaces', 'cells')}


def _notes(value) -> List[str]:
    return [str(n) for n in value if isinstance(n, str)] if isinstance(value, list) else []


def _checkOutcome(check) -> Tuple[str, str]:
    """(status, reason) of a setup item's ``check``: a string, or ``{status, reason}``."""
    if isinstance(check, str):
        return check, ''
    if isinstance(check, dict):
        return str(check.get('status') or ''), str(check.get('reason') or check.get('message') or '')
    return '', ''


@dataclass(frozen=True)
class CarriedItem:
    """One carried item of the manifest (a ``setup`` item or a relation).

    ``failed``: FoamMesh's check of it failed, so it fills no field; ``reason`` is
    FoamMesh's reason, shown in the import summary. ``check`` is 'passed', 'failed',
    'notChecked' (or, for a relation, 'verified'/'failed'/'notChecked'); '' when the
    file says nothing.
    """
    kind: str
    data: dict
    check: str = ''
    reason: str = ''

    @property
    def failed(self) -> bool:
        return self.check == FAILED

    @property
    def usable(self) -> bool:
        return not self.failed

    @property
    def id(self) -> Optional[str]:
        value = self.data.get('id')
        return str(value) if value else None

    @property
    def name(self) -> Optional[str]:
        value = self.data.get('name')
        return str(value) if value else None

    def number(self, key: str) -> Optional[float]:
        return _num(self.data.get(key))

    def vector(self, key: str) -> Optional[List[float]]:
        return _vector(self.data.get(key))

    def box(self, key: str) -> Optional[dict]:
        return _box(self.data.get(key))

    def get(self, key: str, default=None):
        value = self.data.get(key)
        return default if value is None else value

    @classmethod
    def fromSetup(cls, kind: str, item: dict) -> 'CarriedItem':
        status, reason = _checkOutcome(item.get('check'))
        reason = reason or str(item.get('checkReason') or '')
        return cls(kind=kind, data=dict(item), check=status, reason=reason)

    @classmethod
    def fromRelation(cls, rel: dict) -> 'CarriedItem':
        status = rel.get('verification')
        status = status if status in (VERIFIED, FAILED, NOT_CHECKED) else NOT_CHECKED
        return cls(kind='relation', data=dict(rel), check=status, reason=str(rel.get('verificationReason') or ''))


# ---------------------------------------------------------------------------
# reading

def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _readJson(path: Path) -> dict:
    with open(path, 'r', encoding='utf-8') as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError('the file is not a JSON object')
    return data


def unsupportedVersionReason(version) -> str:
    """Why a manifest of ``version`` is not read (the reader of a ``.foammesh`` says the same)."""
    return (f'it uses schemaVersion {version}; this FoamFlow reads versions '
            f'{" and ".join(str(v) for v in SUPPORTED_SCHEMA_VERSIONS)} only. '
            f'A newer FoamFlow is needed to open it')


def checkShape(data) -> Optional[str]:
    """The reason a parsed manifest cannot be used, or None (for the ``.foammesh`` reader)."""
    if not isinstance(data, dict):
        return 'the file is not a JSON object'
    return _checkShape(data)


def _checkShape(data: dict) -> Optional[str]:
    """The reason the file cannot be used, or None. Unknown keys are ignored."""
    if data.get('schema') != SCHEMA_NAME:
        return f'it is not a FoamMesh hand-off file (schema "{data.get("schema")}")'
    version = data.get('schemaVersion')
    if not isinstance(version, int) or isinstance(version, bool):
        return 'its schemaVersion is missing'
    if version not in SUPPORTED_SCHEMA_VERSIONS:
        return unsupportedVersionReason(version)
    for key in ('regions', 'patches'):
        if not isinstance(data.get(key), list):
            return f'its "{key}" list is missing'
    if not isinstance((data.get('mesh') or {}).get('files'), dict):
        return 'its mesh.files checksums are missing'
    names = [str(r.get('name')) for r in data['regions'] if isinstance(r, dict)]
    if len(names) != len(set(names)):
        return 'it names a region twice'
    return None


def _checksumMismatches(data: dict, caseRoot: Path) -> List[str]:
    bad = []
    for rel, info in (data['mesh']['files'] or {}).items():
        path = caseRoot / rel
        if not path.is_file():
            gz = path.with_name(path.name + '.gz')
            bad.append(rel if not gz.is_file() else rel + ' (gzipped)')
            continue
        want = str((info or {}).get('sha256', '')).lower()
        if not want or _sha256(path) != want:
            bad.append(rel)
    return bad


def _missingPartners(data: dict) -> List[str]:
    """Coupled patches whose partner is not in the file (a hand-edited or damaged file)."""
    known = {(str(p.get('region')), str(p.get('name'))) for p in data.get('patches') or [] if isinstance(p, dict)}
    out = []
    for p in data.get('patches') or []:
        if not isinstance(p, dict):
            continue
        params = p.get('parameters') or {}
        npatch = params.get('neighbourPatch')
        if npatch is None or str(p.get('type', '')) not in ('mappedWall', 'cyclic', 'nonConformalCyclic',
                                                            'nonConformalMappedWall'):
            continue
        nregion = params.get('neighbourRegion') or p.get('region')
        if (str(nregion), str(npatch)) not in known:
            out.append(f'{p.get("region")}/{p.get("name")} -> {nregion}/{npatch}')
    return out


def checkSource(constantPath: Path) -> HandoffCheck:
    """Read and check the hand-off file beside a mesh that is about to be imported.

    ``constantPath`` is the exported ``constant/``; mesh.files paths are
    relative to its parent, the case root. Never raises: a file that cannot be
    used is reported in ``messages`` and the mesh imports as an ordinary mesh.
    """
    result = HandoffCheck()
    path = Path(constantPath) / HANDOFF_FILE_NAME
    if not path.is_file():
        return result

    result.found = True
    try:
        data = _readJson(path)
    except (OSError, ValueError) as e:
        result.messages.append(f'The FoamMesh hand-off file could not be read ({e}). '
                               f'The mesh is imported as an ordinary mesh.')
        return result

    reason = _checkShape(data)
    if reason:
        result.messages.append(f'The FoamMesh hand-off file is not used: {reason}. '
                               f'The mesh is imported as an ordinary mesh.')
        return result

    try:
        stale = _checksumMismatches(data, Path(constantPath).parent)
    except OSError as e:
        stale = [str(e)]
    if stale:
        shown = ', '.join(stale[:3]) + (' ...' if len(stale) > 3 else '')
        result.messages.append(f'The FoamMesh hand-off file is older than this mesh '
                               f'(checksum differs: {shown}). It is ignored and the mesh is '
                               f'imported as an ordinary mesh.')
        return result

    validation = data.get('validation') or {}
    if validation.get('status') == 'failed':
        result.failures = [f for f in validation.get('failures') or [] if isinstance(f, dict)]
        lines = [f'  - {f.get("code", "?")}: {f.get("message", "")}' for f in result.failures] or ['  - (no details)']
        result.messages.append('FoamMesh reported that this export FAILED its own validation:\n'
                               + '\n'.join(lines))

    missing = _missingPartners(data)
    if missing:
        result.messages.append('The FoamMesh hand-off file names coupled patches whose partner is '
                               'missing; they are not paired:\n' + '\n'.join(f'  - {m}' for m in missing))

    result.handoff = Handoff(data, path)
    return result


def load(constantPath: Path) -> Optional[Handoff]:
    """The accepted hand-off file in a case's ``constant/``, or None.

    Only a file that passed ``checkSource`` is copied into a case, so no
    checksum is checked here (the case's ``boundary`` has been rewritten).
    """
    path = Path(constantPath) / HANDOFF_FILE_NAME
    if not path.is_file():
        return None
    try:
        data = _readJson(path)
    except (OSError, ValueError):
        logger.warning('Hand-off file %s could not be read; ignored.', path, exc_info=True)
        return None
    if _checkShape(data):
        return None
    return Handoff(data, path)


def current() -> Optional[Handoff]:
    """The accepted hand-off file of the open case, or None."""
    from foamflow.openfoam.file_system import FileSystem
    try:
        return load(FileSystem.constantPath())
    except Exception:
        return None
