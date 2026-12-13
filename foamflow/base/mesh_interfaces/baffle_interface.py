#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Model for the ``createBaffles`` mesh-interface workflow.

OpenFOAM v13 evidence: annularThermalMixer, TJunctionFan, mixerVessel2D,
mixerVesselHorizontal2DParticles and propeller all run ``createBaffles``
against a ``system/createBafflesDict`` before the solver.

``createBaffles`` splits *internal* faces into a facing pair of boundary
patches.  It is a mesh operation, not a boundary condition: the patches it
creates do not exist until it has run, after which the ordinary Boundary
Conditions page authors their fields like any other patch.

Two face-selection sources exist in v13:

* ``faceZone``  -- split the faces of an existing faceZone
  (annularThermalMixer ``couple``, TJunctionFan ``baffle``/``fan``,
  propeller ``innerCylinder``).
* ``surface``   -- split wherever the mesh crosses a searchableSurface
  (mixerVessel2D's mid-radius cylinder).

The created pair is commonly consumed by one of two downstream steps:
``createNonConformalCouples`` (sliding interfaces -- see
:mod:`foamflow.base.dynamic_mesh.ncc_interface`) or a cyclic jump condition
such as a fan.  This model only describes the *creation* of the patches.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field as dataClassField
from enum import Enum
from typing import List, Optional

from foamflow.coredb.libdb import E, nsmap


def _parseVector(text) -> Optional[tuple]:
    """``(x y z)`` with three finite numbers -> a tuple; anything else -> None."""
    text = (text or '').strip()
    if not (text.startswith('(') and text.endswith(')')):
        return None
    parts = text[1:-1].split()
    if len(parts) != 3:
        return None
    try:
        values = tuple(float(v) for v in parts)
    except ValueError:
        return None
    return values if all(math.isfinite(v) for v in values) else None


class BaffleSourceType(Enum):
    """How ``createBaffles`` selects the internal faces to split."""
    FACE_ZONE = 'faceZone'
    SURFACE   = 'surface'


class BafflePatchType(Enum):
    """Patch type given to each side of the created pair."""
    PATCH  = 'patch'    # plain patch, typically fed to createNonConformalCouples
    WALL   = 'wall'     # solid baffle
    CYCLIC = 'cyclic'   # coupled pair, e.g. a fan pressure jump
    # A wall that is also a mappedPatchBase, so the two sides can look each
    # other up. Required by BCs that read across the baffle, e.g.
    # semiPermeableBaffleMassFraction (multicomponentFluid/membrane).
    MAPPED_WALL = 'mappedWall'


class BaffleSurfaceType(Enum):
    """searchableSurface kinds supported for the ``surface`` source."""
    CYLINDER = 'cylinder'
    PLANE    = 'plane'
    SPHERE   = 'sphere'


def _enum(cls, text, default):
    try:
        return cls(text)
    except ValueError:
        return default


@dataclass
class BaffleInterface:
    """One entry of the ``baffles`` dict in ``createBafflesDict``.

    Attributes:
        name:            Dict key for this baffle (e.g. ``nonCouple``, ``fan``).
        sourceType:      faceZone or surface face selection.
        zoneName:        faceZone name, when sourceType is FACE_ZONE.
        surfaceType:     searchableSurface kind, when sourceType is SURFACE.
        point1/point2:   Cylinder axis end points (also plane point / sphere centre).
        radius:          Cylinder or sphere radius.
        normal:          Plane normal.
        ownerPatch/neighbourPatch:      Names of the two created patches.
        ownerPatchType/neighbourPatchType: Their patch types.
    """

    name: str                          = ''
    sourceType: BaffleSourceType       = BaffleSourceType.FACE_ZONE
    zoneName: str                      = ''
    surfaceType: BaffleSurfaceType     = BaffleSurfaceType.CYLINDER
    point1: str                        = '(0 0 -1)'
    point2: str                        = '(0 0 1)'
    radius: str                        = '1'
    normal: str                        = '(0 0 1)'
    ownerPatch: str                    = ''
    neighbourPatch: str                = ''
    ownerPatchType: BafflePatchType    = BafflePatchType.PATCH
    neighbourPatchType: BafflePatchType = BafflePatchType.PATCH

    # ---------------------------------------------------------------- XML ---
    @classmethod
    def fromElement(cls, e) -> 'BaffleInterface':
        if e is None:
            return BaffleInterface()
        return BaffleInterface(
            name=e.findtext('name', default='', namespaces=nsmap) or '',
            sourceType=_enum(BaffleSourceType,
                             e.findtext('sourceType', default='faceZone', namespaces=nsmap),
                             BaffleSourceType.FACE_ZONE),
            zoneName=e.findtext('zoneName', default='', namespaces=nsmap) or '',
            surfaceType=_enum(BaffleSurfaceType,
                              e.findtext('surfaceType', default='cylinder', namespaces=nsmap),
                              BaffleSurfaceType.CYLINDER),
            point1=e.findtext('point1', default='(0 0 -1)', namespaces=nsmap) or '(0 0 -1)',
            point2=e.findtext('point2', default='(0 0 1)', namespaces=nsmap) or '(0 0 1)',
            radius=e.findtext('radius', default='1', namespaces=nsmap) or '1',
            normal=e.findtext('normal', default='(0 0 1)', namespaces=nsmap) or '(0 0 1)',
            ownerPatch=e.findtext('ownerPatch', default='', namespaces=nsmap) or '',
            neighbourPatch=e.findtext('neighbourPatch', default='', namespaces=nsmap) or '',
            ownerPatchType=_enum(BafflePatchType,
                                 e.findtext('ownerPatchType', default='patch', namespaces=nsmap),
                                 BafflePatchType.PATCH),
            neighbourPatchType=_enum(BafflePatchType,
                                     e.findtext('neighbourPatchType', default='patch', namespaces=nsmap),
                                     BafflePatchType.PATCH),
        )

    def toElement(self):
        return E('baffle',
                 E('name', self.name),
                 E('sourceType', self.sourceType.value),
                 E('zoneName', self.zoneName),
                 E('surfaceType', self.surfaceType.value),
                 E('point1', self.point1),
                 E('point2', self.point2),
                 E('radius', self.radius),
                 E('normal', self.normal),
                 E('ownerPatch', self.ownerPatch),
                 E('neighbourPatch', self.neighbourPatch),
                 E('ownerPatchType', self.ownerPatchType.value),
                 E('neighbourPatchType', self.neighbourPatchType.value))

    # ----------------------------------------------------------- validate ---
    def validate(self) -> List[str]:
        errors = []
        label = self.name or '<unnamed>'
        if not self.name.strip():
            errors.append('Baffle name must not be empty.')
        if not self.ownerPatch.strip():
            errors.append(f'Baffle "{label}": owner patch name must not be empty.')
        if not self.neighbourPatch.strip():
            errors.append(f'Baffle "{label}": neighbour patch name must not be empty.')
        if self.ownerPatch and self.ownerPatch == self.neighbourPatch:
            errors.append(
                f'Baffle "{label}": owner and neighbour patch names must differ.')
        if self.sourceType == BaffleSourceType.FACE_ZONE and not self.zoneName.strip():
            errors.append(f'Baffle "{label}": a faceZone baffle needs a zone name.')
        if self.sourceType == BaffleSourceType.SURFACE:
            if self.surfaceType in (BaffleSurfaceType.CYLINDER, BaffleSurfaceType.SPHERE):
                try:
                    radius = float(self.radius)
                except (TypeError, ValueError):
                    errors.append(f'Baffle "{label}": radius must be a number.')
                else:
                    if not math.isfinite(radius):
                        errors.append(f'Baffle "{label}": radius must be a number.')
                    elif radius <= 0.0:
                        errors.append(f'Baffle "{label}": radius must be positive.')
            errors.extend(self._validateVectors(label))
        # v13 requires BOTH sides of a cyclic pair to be cyclic.
        cyclic = BafflePatchType.CYCLIC
        if (self.ownerPatchType == cyclic) != (self.neighbourPatchType == cyclic):
            errors.append(
                f'Baffle "{label}": a cyclic baffle must have both sides set to cyclic.')
        return errors

    def _validateVectors(self, label) -> List[str]:
        """Points and normal of a surface baffle must be ``(x y z)`` with finite numbers."""
        errors = []
        if self.surfaceType == BaffleSurfaceType.CYLINDER:
            fields = (('point 1', self.point1), ('point 2', self.point2))
        elif self.surfaceType == BaffleSurfaceType.SPHERE:
            fields = (('centre', self.point1),)
        else:
            fields = (('point', self.point1), ('normal', self.normal))
        parsed = {}
        for what, text in fields:
            vector = _parseVector(text)
            if vector is None:
                errors.append(f'Baffle "{label}": {what} must be a vector such as (0 0 1).')
            parsed[what] = vector
        if parsed.get('normal') is not None and not any(parsed['normal']):
            errors.append(f'Baffle "{label}": normal must not be zero.')
        if parsed.get('point 1') is not None and parsed.get('point 1') == parsed.get('point 2'):
            errors.append(f'Baffle "{label}": the cylinder axis points must differ.')
        return errors

    # -------------------------------------------------------------- write ---
    def asDict(self) -> dict:
        """Return this baffle's sub-dict for ``createBafflesDict``."""
        d: dict = {}
        if self.sourceType == BaffleSourceType.FACE_ZONE:
            d['type'] = 'faceZone'
            d['zoneName'] = self.zoneName
        else:
            d['type'] = 'surface'
            d['surface'] = self.surfaceType.value
            if self.surfaceType == BaffleSurfaceType.CYLINDER:
                d['point1'] = self.point1
                d['point2'] = self.point2
                d['radius'] = self.radius
            elif self.surfaceType == BaffleSurfaceType.SPHERE:
                d['centre'] = self.point1
                d['radius'] = self.radius
            else:   # plane
                d['planeType'] = 'pointAndNormal'; d['point'] = self.point1  # noqa: E702  v13 plane.C:123 requires planeType
                d['normal'] = self.normal

        def side(name, ptype, otherName):
            s: dict = {'name': name, 'type': ptype.value}
            if ptype in (BafflePatchType.CYCLIC, BafflePatchType.MAPPED_WALL):
                # Each side of a coupled pair names its partner: cyclic for the
                # jump condition, mappedWall so the sampling BC can read the
                # opposite face.
                s['neighbourPatch'] = otherName
            return s

        d['owner'] = side(self.ownerPatch, self.ownerPatchType, self.neighbourPatch)
        d['neighbour'] = side(self.neighbourPatch, self.neighbourPatchType, self.ownerPatch)
        return d


@dataclass
class BaffleWorkflow:
    """The whole ``createBafflesDict`` for one region."""

    enabled: bool           = False
    internalFacesOnly: bool = True    # v13 tutorials all set this true
    updateFields: bool      = False   # 'fields true' -- patch up existing 0/ files
    baffles: list           = dataClassField(default_factory=list)  # list[BaffleInterface]

    @property
    def patch_names(self) -> List[str]:
        """Every patch name this workflow will add to the mesh."""
        names = []
        for b in self.baffles:
            names.extend(n for n in (b.ownerPatch, b.neighbourPatch) if n)
        return names

    @classmethod
    def fromElement(cls, e) -> 'BaffleWorkflow':
        if e is None:
            return BaffleWorkflow()
        items = []
        listEl = e.find('baffles', namespaces=nsmap)
        if listEl is not None:
            for bEl in listEl.findall('baffle', namespaces=nsmap):
                items.append(BaffleInterface.fromElement(bEl))
        return BaffleWorkflow(
            enabled=e.findtext('enabled', default='false', namespaces=nsmap) == 'true',
            internalFacesOnly=(e.findtext('internalFacesOnly', default='true',
                                          namespaces=nsmap) != 'false'),
            updateFields=e.findtext('updateFields', default='false',
                                    namespaces=nsmap) == 'true',
            baffles=items,
        )

    def toElement(self):
        listEl = E('baffles')
        for b in self.baffles:
            listEl.append(b.toElement())
        return E('baffleWorkflow',
                 E('enabled', 'true' if self.enabled else 'false'),
                 E('internalFacesOnly', 'true' if self.internalFacesOnly else 'false'),
                 E('updateFields', 'true' if self.updateFields else 'false'),
                 listEl)

    def validate(self) -> List[str]:
        errors = []
        if not self.enabled:
            return errors
        if not self.baffles:
            errors.append('Baffle workflow is enabled but no baffles are defined.')
            return errors
        seenNames: set = set()
        seenPatches: set = set()
        for b in self.baffles:
            errors.extend(b.validate())
            if b.name:
                if b.name in seenNames:
                    errors.append(f'Duplicate baffle name "{b.name}".')
                seenNames.add(b.name)
            for p in (b.ownerPatch, b.neighbourPatch):
                if not p:
                    continue
                if p in seenPatches:
                    errors.append(
                        f'Patch name "{p}" is created by more than one baffle.')
                seenPatches.add(p)
        return errors

    def asDict(self) -> dict:
        """Return the full ``createBafflesDict`` body."""
        d: dict = {'internalFacesOnly': 'true' if self.internalFacesOnly else 'false'}
        if self.updateFields:
            d['fields'] = 'true'
        d['baffles'] = {b.name: b.asDict() for b in self.baffles if b.name}
        return d
