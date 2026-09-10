#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Expanded model for ``constant/zonesGenerator`` (cell/face/point zone generation).

V2-4 additions:
- ``ZoneShape`` enum: CYLINDER | BOX | SPHERE | CONE
- ``ZoneType``  enum: CELL | FACE | POINT
- ``GeneratedZone.validate()`` – geometry consistency checks
- ``ZonesGenerator.validate()`` – duplicate name detection, required zones

OpenFOAM v13 evidence: engine2Valve2D (cylinder ignition zone),
rotatingCube (rotational zone for AMR scoping).
"""
from __future__ import annotations

from dataclasses import dataclass, field as dataClassField
from enum import Enum
from typing import List

from foamflow.coredb.libdb import E, nsmap
from foamflow.base.xml_helper import Vector
from foamflow_core.pfloat import PFloat


class ZoneShape(Enum):
    """Geometry type used to generate the zone."""
    CYLINDER = 'cylinder'
    BOX      = 'box'
    SPHERE   = 'sphere'
    CONE     = 'cone'
    # v13 face zoneGenerator `plane`: the faces a point+normal plane cuts
    # (venturiTube's inlet/throat sampling planes). point1 carries the point and
    # point2 the normal — no radius.
    PLANE    = 'plane'


class ZoneType(Enum):
    """Kind of mesh zone produced."""
    CELL  = 'cell'
    FACE  = 'face'
    POINT = 'point'


def _origin() -> Vector:
    return Vector(PFloat('0'), PFloat('0'), PFloat('0'))


@dataclass
class GeneratedZone:
    """A single named zone generated from a geometric shape.

    Attributes:
        name:        Zone name (must be unique within the ZonesGenerator list).
        shape:       Geometric shape enum (cylinder, box, sphere, cone).
        zoneType:    Kind of zone produced (cell, face, point).
        moveUpdate:  Whether to update zone membership as the mesh moves.
        point1:      First corner / axis start point.
        point2:      Second corner / axis end point.
        radius:      Radius for cylinder/sphere/cone shapes.
    """

    name: str             = ''
    shape: ZoneShape      = ZoneShape.CYLINDER
    zoneType: ZoneType    = ZoneType.CELL
    moveUpdate: bool      = False
    point1: Vector        = dataClassField(default_factory=_origin)
    point2: Vector        = dataClassField(default_factory=_origin)
    radius: str           = '0'

    @classmethod
    def fromElement(cls, e) -> 'GeneratedZone':
        p1 = e.find('point1', namespaces=nsmap)
        p2 = e.find('point2', namespaces=nsmap)

        shape_text = e.findtext('shape', default='cylinder', namespaces=nsmap) or 'cylinder'
        zone_type_text = e.findtext('zoneType', default='cell', namespaces=nsmap) or 'cell'

        try:
            shape = ZoneShape(shape_text)
        except ValueError:
            shape = ZoneShape.CYLINDER

        try:
            zone_type = ZoneType(zone_type_text)
        except ValueError:
            zone_type = ZoneType.CELL

        return GeneratedZone(
            name=e.findtext('name', default='', namespaces=nsmap) or '',
            shape=shape,
            zoneType=zone_type,
            moveUpdate=(e.findtext('moveUpdate', default='false', namespaces=nsmap) == 'true'),
            point1=Vector.fromElement(p1) if p1 is not None else _origin(),
            point2=Vector.fromElement(p2) if p2 is not None else _origin(),
            radius=e.findtext('radius', default='0', namespaces=nsmap) or '0',
        )

    def toElement(self):
        shape_val = self.shape.value if isinstance(self.shape, ZoneShape) else str(self.shape)
        zone_type_val = self.zoneType.value if isinstance(self.zoneType, ZoneType) else str(self.zoneType)
        return E('zone',
                 E('name', self.name),
                 E('shape', shape_val),
                 E('zoneType', zone_type_val),
                 E('moveUpdate', 'true' if self.moveUpdate else 'false'),
                 self.point1.toElement('point1'),
                 self.point2.toElement('point2'),
                 E('radius', str(self.radius)))

    def validate(self) -> List[str]:
        """Return list of error strings; empty means OK."""
        errors = []
        if not self.name.strip():
            errors.append('Zone name must not be empty.')
        shape_val = self.shape.value if isinstance(self.shape, ZoneShape) else str(self.shape)
        if shape_val in ('cylinder', 'sphere', 'cone'):
            try:
                r = float(self.radius)
                if r < 0:
                    errors.append(f'Zone "{self.name}": radius must be >= 0.')
            except (TypeError, ValueError):
                errors.append(f'Zone "{self.name}": radius "{self.radius}" is not a valid number.')
        return errors

    def asDict(self) -> dict:
        """Return OpenFOAM-style dict for embedding in zonesGenerator output.

        Emits shape-specific geometry keys matching the OpenFOAM-13
        zoneGenerator conventions:
          * sphere -> ``centre`` + ``radius``
          * box    -> ``box (min) (max)`` (a boundBox reads two adjacent points)
          * cylinder / cone -> ``point1`` + ``point2`` + ``radius``
        """
        shape_val = self.shape.value if isinstance(self.shape, ZoneShape) else str(self.shape)
        zone_type_val = self.zoneType.value if isinstance(self.zoneType, ZoneType) else str(self.zoneType)
        d = {
            'type': shape_val,
            'zoneType': zone_type_val,
            'moveUpdate': 'true' if self.moveUpdate else 'false',
        }

        p1 = self.point1.toFloatList()
        p2 = self.point2.toFloatList()
        try:
            r = float(self.radius)
        except (TypeError, ValueError):
            r = self.radius

        if shape_val == 'plane':
            d['point'] = p1
            d['normal'] = p2
        elif shape_val == 'sphere':
            d['centre'] = p1
            d['radius'] = r
        elif shape_val == 'box':
            # boundBox is read from two adjacent vectors: box (min) (max).
            # Pass a pre-formatted string so PyFoam does not nest the parens.
            d['box'] = '(%s) (%s)' % (
                ' '.join(repr(x) for x in p1),
                ' '.join(repr(x) for x in p2))
        else:  # cylinder, cone
            d['point1'] = p1
            d['point2'] = p2
            d['radius'] = r
        return d


@dataclass
class ZonesGenerator:
    """List of geometric zones to generate before the solver runs.

    Attributes:
        zones: ordered list of :class:`GeneratedZone` entries.
    """

    zones: list = dataClassField(default_factory=list)   # list[GeneratedZone]
    # Where the zone definitions go. v13 reads `constant/zonesGenerator` during
    # fvMesh construction; the standalone `createZones` utility reads
    # `system/createZonesDict` (its default) instead. Same dictionary format,
    # different consumer — the tutorials use both.
    target: str = 'zonesGenerator'

    @property
    def enabled(self) -> bool:
        return bool(self.zones)

    @classmethod
    def fromElement(cls, e) -> 'ZonesGenerator':
        if e is None:
            return ZonesGenerator()
        return ZonesGenerator(
            zones=[GeneratedZone.fromElement(z) for z in e.findall('zone', namespaces=nsmap)],
            target=(e.findtext('target', default='zonesGenerator', namespaces=nsmap)
                    or 'zonesGenerator'))

    def toElement(self):
        el = E('zonesGenerator')
        el.append(E('target', self.target))
        for z in self.zones:
            el.append(z.toElement())
        return el

    def validate(self, required_zone_names: List[str] | None = None) -> List[str]:
        """Return list of error strings; empty means OK.

        Args:
            required_zone_names: Zone names that must be present (e.g. declared
                by a refiner cellZone or NCC coupling).
        """
        errors = []
        seen_names: set = set()
        for zone in self.zones:
            errors.extend(zone.validate())
            if zone.name:
                if zone.name in seen_names:
                    errors.append(f'Duplicate zone name "{zone.name}".')
                seen_names.add(zone.name)

        for required in (required_zone_names or []):
            if required and required not in seen_names:
                errors.append(f'Required zone "{required}" is not defined.')

        return errors

    def zone_names(self) -> List[str]:
        return [z.name for z in self.zones if z.name]
