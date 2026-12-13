#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Expanded model for ``constant/zonesGenerator`` (cell/face/point zone generation).

V2-4 additions:
- ``ZoneShape`` enum: CYLINDER | BOX | SPHERE | TRUNCATED_CONE (v13 `truncatedCone`)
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
    # AUD-110: v13 src/meshTools/zoneGenerators/volume has annulus, box, cylinder, hemisphere, insideSurface,
    # sphere, truncatedCone - no `cone`. truncatedCone.C:75-78 reads point1, point2, radius1, radius2.
    TRUNCATED_CONE = 'truncatedCone'
    # v13 face zoneGenerator `plane`: the faces a point+normal plane cuts
    # (venturiTube's inlet/throat sampling planes). point1 carries the point and
    # point2 the normal — no radius.
    PLANE    = 'plane'; CYLINDER_HEAD_POINTS = 'cylinderHeadPoints'; PISTON_BOWL_POINTS = 'pistonBowlPoints'  # SMC-045 (pistonBowlPoints.C, no geometry keys); GG-257: multiValveEngine zoneGenerators/cylinderHeadPoints, no geometry keys
    # Step E (GAP-V04-24..42), OpenFOAM 13 src/meshTools/zoneGenerators. Volumes:
    ANNULUS    = 'annulus'     # annulus.C:72-75 point1 point2 outerRadius (radius) innerRadius (radius2)
    HEMISPHERE = 'hemisphere'  # hemisphere.C:60-62 centre (point1) axis (point2) radius
    # Faces / points from patches, sets or other zones. `sources` name zones generated above or held by the
    # mesh; each is written as an empty keyword, the zoneGenerators::lookup form (zoneGeneratorList.C:101-150)
    PATCH  = 'patch'           # patch_zoneGenerator.H:85 patches
    FACE   = 'face'            # face_zoneGenerator.C:70-73 sources, cellFaces
    FLIP   = 'flip'            # flip_zoneGenerator.C:57 one source
    NORMAL = 'normal'          # normal_zoneGenerator.C:57-59 one source, normal (point2), tol
    ORIENT = 'orient'          # orient_zoneGenerator.C:421-426 one source, normal (point2) or outsidePoint (point1)
    POINT  = 'point'           # point_zoneGenerator.C:57 sources
    SET    = 'set'             # set.C:55-56 zoneType, setName
    # Operations
    UNION        = 'union'         # union.C:228-230 zoneType, sources
    INTERSECTION = 'intersection'  # intersection.C:115-117
    DIFFERENCE   = 'difference'    # difference.H: the first source less the others
    INVERT       = 'invert'        # invert.H
    PERIODIC     = 'periodic'      # periodic.C:86-108 one source, begin, end, repeat, deactivate
    CLEAR        = 'clear'         # clear.H: no keys
    REMOVE       = 'remove'        # remove.C:54-68 <zoneType>Zones (sources)
    WRITE        = 'write'         # write.C:78-82 zoneType


# Step E: what each zoneGenerator reads beyond `type` (for the editors and the writer)
SOURCE_SHAPES = ('face', 'flip', 'normal', 'orient', 'point', 'union', 'intersection', 'difference', 'invert',
                 'periodic', 'remove')
SINGLE_SOURCE_SHAPES = ('flip', 'normal', 'orient', 'periodic')
NO_ZONE_TYPE_SHAPES = ('patch', 'face', 'flip', 'normal', 'orient', 'point', 'periodic', 'clear', 'remove',
                       'cylinderHeadPoints', 'pistonBowlPoints')
# key=value options a shape reads, with the OpenFOAM 13 choices for a word option (None = a number,
# setName a word)
ZONE_OPTIONS = {
    'face': {'cellFaces': ('all', 'inner', 'outer', 'outerInternal')},
    'normal': {'tol': None},
    'orient': {'orientBy': ('normal', 'outsidePoint')},
    'set': {'setName': None},
    'periodic': {'begin': None, 'end': None, 'repeat': None, 'deactivate': ('false', 'true')},
}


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
        radius:      Radius for cylinder/sphere shapes; radius1 (at point1) of a truncatedCone.
        radius2:     Radius at point2 of a truncatedCone (ignored by every other shape).
    """

    name: str             = ''
    shape: ZoneShape      = ZoneShape.CYLINDER
    zoneType: ZoneType    = ZoneType.CELL
    moveUpdate: bool      = False
    point1: Vector        = dataClassField(default_factory=_origin)
    point2: Vector        = dataClassField(default_factory=_origin)
    radius: str           = '0'
    radius2: str          = '0'
    # Step E: zones / patches a generator reads, its key=value options, and the further boxes of a box
    # generator (box.C:69-73 `boxes`: min max pairs), each [x1 y1 z1 x2 y2 z2]
    sources: list         = dataClassField(default_factory=list)
    patches: list         = dataClassField(default_factory=list)
    options: dict         = dataClassField(default_factory=dict)
    boxes: list           = dataClassField(default_factory=list)

    @classmethod
    def fromElement(cls, e) -> 'GeneratedZone':
        p1 = e.find('point1', namespaces=nsmap)
        p2 = e.find('point2', namespaces=nsmap)

        shape_text = e.findtext('shape', default='cylinder', namespaces=nsmap) or 'cylinder'
        zone_type_text = e.findtext('zoneType', default='cell', namespaces=nsmap) or 'cell'

        radius2 = e.findtext('radius2', default='0', namespaces=nsmap) or '0'
        if shape_text == 'cone':
            # AUD-110: the old `cone` was never a v13 zoneGenerator type; its one radius is the base
            # radius of a cone whose apex is point2 (radius2 0), which is what truncatedCone expresses.
            shape_text, radius2 = 'truncatedCone', '0'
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
            radius2=radius2,
            sources=(e.findtext('sources', default='', namespaces=nsmap) or '').split(),
            patches=(e.findtext('patches', default='', namespaces=nsmap) or '').split(),
            options={o.get('key'): (o.text or '') for o in e.findall('option', namespaces=nsmap) if o.get('key')},
            boxes=[[float(x) for x in (b.text or '').split()] for b in e.findall('box', namespaces=nsmap)
                   if len((b.text or '').split()) == 6],
        )

    def toElement(self):
        shape_val = self.shape.value if isinstance(self.shape, ZoneShape) else str(self.shape)
        zone_type_val = self.zoneType.value if isinstance(self.zoneType, ZoneType) else str(self.zoneType)
        el = E('zone',
               E('name', self.name),
               E('shape', shape_val),
               E('zoneType', zone_type_val),
               E('moveUpdate', 'true' if self.moveUpdate else 'false'),
               self.point1.toElement('point1'),
               self.point2.toElement('point2'),
               E('radius', str(self.radius)))
        if shape_val in ('truncatedCone', 'cone', 'annulus'):  # second radius (annulus: innerRadius)
            el.append(E('radius2', str(self.radius2)))
        if self.sources:
            el.append(E('sources', ' '.join(self.sources)))
        if self.patches:
            el.append(E('patches', ' '.join(self.patches)))
        for key, value in self.options.items():
            o = E('option', str(value))
            o.set('key', key)
            el.append(o)
        for b in self.boxes:
            el.append(E('box', ' '.join(repr(float(x)) for x in b)))
        return el

    def validate(self) -> List[str]:
        """Return list of error strings; empty means OK."""
        errors = []
        if not self.name.strip():
            errors.append('Zone name must not be empty.')
        shape_val = self.shape.value if isinstance(self.shape, ZoneShape) else str(self.shape)
        if shape_val in ('cylinder', 'sphere', 'truncatedCone', 'cone'):
            radii = [('radius', self.radius)]
            if shape_val in ('truncatedCone', 'cone'):
                radii.append(('radius2', self.radius2))
            for label, value in radii:
                try:
                    if float(value) < 0:
                        errors.append(f'Zone "{self.name}": {label} must be >= 0.')
                except (TypeError, ValueError):
                    errors.append(f'Zone "{self.name}": {label} "{value}" is not a valid number.')
        errors.extend(self._stepEErrors(shape_val))
        return errors

    def _stepEErrors(self, shape_val) -> List[str]:
        """What OpenFOAM 13 would refuse for the step E generators (the readers named in ZoneShape)."""
        errors = []
        if shape_val in ('annulus', 'hemisphere'):
            radii = [('radius', self.radius)] + ([('radius2', self.radius2)] if shape_val == 'annulus' else [])
            for label, value in radii:
                try:
                    if float(value) < 0:
                        errors.append(f'Zone "{self.name}": {label} must be >= 0.')
                except (TypeError, ValueError):
                    errors.append(f'Zone "{self.name}": {label} "{value}" is not a valid number.')
            try:
                if shape_val == 'annulus' and float(self.radius2) >= float(self.radius):
                    errors.append(f'Zone "{self.name}": the inner radius (radius2) must be below the outer radius.')
            except (TypeError, ValueError):
                pass
        if shape_val in SOURCE_SHAPES and not self.sources:
            errors.append(f'Zone "{self.name}": {shape_val} needs the zones it works on (from=...).')
        if shape_val in SINGLE_SOURCE_SHAPES and len(self.sources) > 1:
            errors.append(f'Zone "{self.name}": {shape_val} reads one zone, not {len(self.sources)}.')
        if shape_val == 'patch' and not self.patches:
            errors.append(f'Zone "{self.name}": patch needs one or more patches (patches=...).')
        if shape_val == 'normal' and 'tol' not in self.options:
            errors.append(f'Zone "{self.name}": normal needs tol (normal_zoneGenerator.C:59).')
        allowed = ZONE_OPTIONS.get(shape_val, {})
        for key, value in self.options.items():
            if key not in allowed:
                errors.append(f'Zone "{self.name}": {shape_val} does not read "{key}".')
            elif allowed[key] is not None and value not in allowed[key]:
                errors.append(f'Zone "{self.name}": {key} must be one of {", ".join(allowed[key])}.')
            elif allowed[key] is None and key != 'setName':
                try:
                    float(value)
                except (TypeError, ValueError):
                    errors.append(f'Zone "{self.name}": {key} "{value}" is not a number.')
        if self.boxes and shape_val != 'box':
            errors.append(f'Zone "{self.name}": only a box takes further boxes.')
        return errors

    def asDict(self) -> dict:
        """Return OpenFOAM-style dict for embedding in zonesGenerator output;
        emits shape-specific geometry keys matching v13 zoneGenerators:
          * sphere -> ``centre`` + ``radius``
          * box    -> ``box (min) (max)`` (a boundBox reads two adjacent points)
          * cylinder -> ``point1`` + ``point2`` + ``radius``
          * truncatedCone -> ``point1`` + ``point2`` + ``radius1`` + ``radius2``
        """
        if getattr(self.shape, 'value', self.shape) == 'cylinderHeadPoints':  # GG-257 (XiFluid/kivaTest)
            return {'type': 'cylinderHeadPoints'}
        if getattr(self.shape, 'value', self.shape) == 'pistonBowlPoints':  # SMC-045
            return {'type': 'pistonBowlPoints'}
        if getattr(self.shape, 'value', self.shape) in _STEP_E_SHAPES:
            return self._stepEDict()
        shape_val = self.shape.value if isinstance(self.shape, ZoneShape) else str(self.shape)
        radius2 = self.radius2
        if shape_val == 'cone':  # AUD-110: a plain string from a table cell; v13 has no `cone` type
            shape_val, radius2 = 'truncatedCone', '0'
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
            d['point'] = p1; d.pop('zoneType')  # noqa: E702  FA-A73-14: plane reads point, normal, include only and always makes a faceZone (plane_zoneGenerator.C:67-69)
            d['normal'] = p2
        elif shape_val == 'sphere':
            d['centre'] = p1
            d['radius'] = r
        elif shape_val == 'box' and self.boxes:
            # GAP-V07-40: box.C:69-73 `boxes` -- a list of min max point pairs, the first box then the others
            pairs = [p1 + p2] + [[float(x) for x in b] for b in self.boxes]
            d['boxes'] = _unparsed('(%s)' % ' '.join(
                '(%s) (%s)' % (' '.join(repr(x) for x in b[:3]), ' '.join(repr(x) for x in b[3:]))
                for b in pairs))
        elif shape_val == 'box':
            # boundBox is read from two adjacent vectors: box (min) (max).
            # Pass a pre-formatted string so PyFoam does not nest the parens.
            d['box'] = '(%s) (%s)' % (
                ' '.join(repr(x) for x in p1),
                ' '.join(repr(x) for x in p2))
        elif shape_val == 'truncatedCone':
            try:
                r2 = float(radius2)
            except (TypeError, ValueError):
                r2 = radius2
            d['point1'] = p1
            d['point2'] = p2
            d['radius1'] = r
            d['radius2'] = r2
        else:  # cylinder
            d['point1'] = p1
            d['point2'] = p2
            d['radius'] = r
        return d


    def _stepEDict(self) -> dict:
        """Step E zoneGenerators (GAP-V04-24..42), in the OpenFOAM 13 form of each reader (see ZoneShape)."""
        shape_val = self.shape.value if isinstance(self.shape, ZoneShape) else str(self.shape)
        zone_type_val = self.zoneType.value if isinstance(self.zoneType, ZoneType) else str(self.zoneType)
        d = {'type': shape_val}
        if shape_val not in NO_ZONE_TYPE_SHAPES:
            d['zoneType'] = zone_type_val
        if self.moveUpdate and shape_val not in ('clear', 'remove', 'periodic'):
            d['moveUpdate'] = 'true'
        p1 = self.point1.toFloatList()
        p2 = self.point2.toFloatList()

        def num(v):
            try:
                return float(v)
            except (TypeError, ValueError):
                return v

        if shape_val == 'annulus':
            d.update(point1=p1, point2=p2, outerRadius=num(self.radius), innerRadius=num(self.radius2))
        elif shape_val == 'hemisphere':
            d.update(centre=p1, axis=p2, radius=num(self.radius))
        elif shape_val == 'patch':
            d['patches'] = list(self.patches)
        elif shape_val == 'face':
            d['cellFaces'] = self.options.get('cellFaces', 'all')
        elif shape_val == 'normal':
            d['normal'] = p2
            d['tol'] = num(self.options.get('tol', '0'))
        elif shape_val == 'orient':
            if self.options.get('orientBy', 'normal') == 'outsidePoint':
                d['outsidePoint'] = p1
            else:
                d['normal'] = p2
        elif shape_val == 'set':
            if self.options.get('setName'):
                d['setName'] = self.options['setName']
        elif shape_val == 'periodic':
            for key in ('begin', 'end', 'repeat'):
                if self.options.get(key, '') != '':
                    d[key] = num(self.options[key])
            if self.options.get('deactivate') == 'true':
                d['deactivate'] = 'true'
        elif shape_val == 'remove':
            d[f'{zone_type_val}Zones'] = list(self.sources)
        if shape_val in SOURCE_SHAPES and shape_val != 'remove':
            for name in self.sources:
                d[name] = _unparsed('')  # an empty keyword: look the zone up (zoneGeneratorList.C:101-150)
        return d


_STEP_E_SHAPES = ('annulus', 'hemisphere', 'patch', 'face', 'flip', 'normal', 'orient', 'point', 'set', 'union',
                  'intersection', 'difference', 'invert', 'periodic', 'clear', 'remove', 'write')


def _unparsed(text):
    from PyFoam.Basics.DataStructures import Unparsed
    return Unparsed(text)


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
