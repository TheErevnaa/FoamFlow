#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass
from uuid import UUID

from vtkmodules.vtkCommonDataModel import vtkMultiBlockDataSet, vtkPolyData
# R11.14 A2.4 P2: the cut is volume_ops request scaffold.plane (scaffold_ops)

from foamflow.coredb import coredb
from foamflow.coredb.libdb import E, nsmap
from foamflow.base.scaffold.scaffold import Scaffold
from foamflow.volume_ops import scaffold_ops
# (no volume filter or volume read in this module)


@dataclass
class PlaneScaffold(Scaffold):
    originX: str = '0'
    originY: str = '0'
    originZ: str = '0'

    normalX: str = '1'
    normalY: str = '0'
    normalZ: str = '0'

    # bounded plane (S-1): clip the cut to an axis-aligned box (optional)
    bounded: bool = False
    boundsMinX: str = '0'
    boundsMinY: str = '0'
    boundsMinZ: str = '0'
    boundsMaxX: str = '1'
    boundsMaxY: str = '1'
    boundsMaxZ: str = '1'

    @classmethod
    def parseScaffolds(cls) -> dict[UUID, Scaffold]:
        scaffolds: dict[UUID, Scaffold] = {}

        for e in coredb.CoreDB().getElements(Scaffold.SCAFFOLDS_PATH + '/planeScaffolds/planeScaffold'):
            s = PlaneScaffold.fromElement(e)
            scaffolds[s.uuid] = s

        return scaffolds

    @classmethod
    def fromElement(cls, e):
        uuid = UUID(e.find('uuid', namespaces=nsmap).text)
        name = e.find('name', namespaces=nsmap).text

        originX = e.find('origin/x', namespaces=nsmap).text
        originY = e.find('origin/y', namespaces=nsmap).text
        originZ = e.find('origin/z', namespaces=nsmap).text

        normalX = e.find('normal/x', namespaces=nsmap).text
        normalY = e.find('normal/y', namespaces=nsmap).text
        normalZ = e.find('normal/z', namespaces=nsmap).text

        # optional (projects saved before bounded planes existed)
        boundedElement = e.find('bounded', namespaces=nsmap)
        bounded = boundedElement is not None and boundedElement.text == 'true'

        def _opt(path, default):
            el = e.find(path, namespaces=nsmap)
            return el.text if el is not None and el.text else default

        return PlaneScaffold(bounded=bounded,
                          boundsMinX=_opt('boundsMin/x', '0'),
                          boundsMinY=_opt('boundsMin/y', '0'),
                          boundsMinZ=_opt('boundsMin/z', '0'),
                          boundsMaxX=_opt('boundsMax/x', '1'),
                          boundsMaxY=_opt('boundsMax/y', '1'),
                          boundsMaxZ=_opt('boundsMax/z', '1'),
                          uuid=uuid,
                          name=name,
                          originX=originX,
                          originY=originY,
                          originZ=originZ,
                          normalX=normalX,
                          normalY=normalY,
                          normalZ=normalZ)

    def toElement(self):
        return E('planeScaffold',
                 E('uuid', str(self.uuid)),
                 E('name', self.name),
                 E('origin',
                     E('x', self.originX),
                     E('y', self.originY),
                     E('z', self.originZ)),
                 E('normal',
                     E('x', self.normalX),
                     E('y', self.normalY),
                     E('z', self.normalZ)),
                 E('bounded', self.bounded),
                 E('boundsMin',
                     E('x', self.boundsMinX),
                     E('y', self.boundsMinY),
                     E('z', self.boundsMinZ)),
                 E('boundsMax',
                     E('x', self.boundsMaxX),
                     E('y', self.boundsMaxY),
                     E('z', self.boundsMaxZ)))

    def xpath(self):
        return f'/planeScaffold[uuid="{str(self.uuid)}"]'

    def addElement(self):
        coredb.CoreDB().addElement(Scaffold.SCAFFOLDS_PATH + '/planeScaffolds', self.toElement())

    def removeElement(self):
        coredb.CoreDB().removeElement(Scaffold.SCAFFOLDS_PATH + '/planeScaffolds' + self.xpath())

    def requestParams(self) -> dict:
        """The plain inputs of ``scaffold.plane`` (R11.14 A2.4 P2)."""
        bounds = None
        if self.bounded:
            bounds = [float(self.boundsMinX), float(self.boundsMaxX),
                      float(self.boundsMinY), float(self.boundsMaxY),
                      float(self.boundsMinZ), float(self.boundsMaxZ)]
        return {'origin': [float(self.originX), float(self.originY), float(self.originZ)],
                'normal': [float(self.normalX), float(self.normalY), float(self.normalZ)],
                'bounds': bounds}

    async def getDataSet(self, mBlock: vtkMultiBlockDataSet) -> vtkPolyData:
        # R11.14 A2.4 P2: the cut (and the W4-GEO-02 box clip) runs where the
        # volume is, as volume_ops request scaffold.plane.
        return await scaffold_ops.dataSet('scaffold.plane', self.requestParams(), mBlock)


# --------------------------------------------------------------------------- #
# RG-149: the box of a bounded plane goes with the plane.  A moved plane used to
# leave its box behind, so the cut inside the box was empty.  Every route that
# moves a plane (surface window, plane dialog, section handles, API) uses this.
# --------------------------------------------------------------------------- #
def boxWithPlane(boxMin, boxMax, oldOrigin, newOrigin, normal, oldNormal=None) -> tuple:
    """``(boxMin, boxMax)`` moved along ``normal`` as far as the plane went from
    ``oldOrigin`` to ``newOrigin``; a move inside the plane moves nothing. With
    ``oldNormal`` a box made for the plane also turns with it (``turnedBox``)."""
    size = sum(n * n for n in normal)
    if not size > 0.0:
        return tuple(boxMin), tuple(boxMax)
    if oldNormal is not None:
        boxMin, boxMax = turnedBox(boxMin, boxMax, oldOrigin, oldNormal, normal)
    travel = sum((b - a) * n for a, b, n in zip(oldOrigin, newOrigin, normal)) / size
    return (tuple(v + travel * n for v, n in zip(boxMin, normal)),
            tuple(v + travel * n for v, n in zip(boxMax, normal)))


def movedBox(scaffold, origin, normal):
    """The box of the stored plane ``scaffold`` at ``origin`` / ``normal``, or None
    for an unbounded plane (or numbers that do not read)."""
    if not getattr(scaffold, 'bounded', False):
        return None
    try:
        lo, hi, old, was = ([float(getattr(scaffold, prefix + a)) for a in 'XYZ']
                            for prefix in ('boundsMin', 'boundsMax', 'origin', 'normal'))
        return boxWithPlane(lo, hi, old, [float(v) for v in origin], [float(v) for v in normal], was)
    except (TypeError, ValueError, AttributeError):
        return None


def movedBoxFields(scaffold, origin, normal) -> dict:
    """``movedBox`` as the plane's stored texts ({} for an unbounded plane)."""
    box = movedBox(scaffold, origin, normal)
    if box is None:
        return {}
    return {f'bounds{end}{a}': f'{0.0 if v == 0 else v:.12g}'
            for end, corner in zip(('Min', 'Max'), box) for a, v in zip('XYZ', corner)}


class BoxFollower:
    """Moves the box of a plane that is being edited.  Each new box is worked out
    from the box the user gave and the origin it was given at, so typing and
    dragging leave no rounding behind; a box typed in between is a new start."""

    def __init__(self):
        self._start = None      # (origin, normal, boxMin, boxMax) as given
        self._last = None       # the origin and normal of the last call
        self._made = None       # the box this object returned last

    def follow(self, origin, normal, boxMin, boxMax):
        """The box for the plane now at ``origin``, or None when it stays."""
        origin, normal, box = tuple(origin), tuple(normal), (tuple(boxMin), tuple(boxMax))
        if self._last is None or self._start is None or box != self._made:
            self._start = (*(self._last or (origin, normal)), *box)
        self._last = origin, normal
        start, was, lo, hi = self._start
        moved = boxWithPlane(lo, hi, start, origin, normal, was)
        if moved == (lo, hi):       # it did not travel: the user's own numbers stay as typed
            self._made = (lo, hi)
            return None if box == (lo, hi) else (lo, hi)
        moved = tuple(tuple(float(f'{v:.12g}') for v in corner) for corner in moved)
        self._made = moved
        return moved if moved != box else None

    def at(self, origin, normal=None) -> None:
        """The plane is at ``origin`` and has no box to move."""
        self._last, self._start, self._made = (tuple(origin), normal and tuple(normal)), None, None


def _cutOfBox(lo, hi, origin, normal) -> list:
    """The corners of the piece of the plane inside the box."""
    corners = [[(lo, hi)[i >> a & 1][a] for a in range(3)] for i in range(8)]
    side = [sum(n * (c - o) for n, c, o in zip(normal, corner, origin)) for corner in corners]
    points = []
    for i in range(8):
        if side[i] == 0:
            points.append(corners[i])
        for a in range(3):
            j = i | 1 << a
            if j != i and side[i] * side[j] < 0:
                t = side[i] / (side[i] - side[j])
                points.append([p + t * (q - p) for p, q in zip(corners[i], corners[j])])
    return points


def turnedBox(boxMin, boxMax, origin, oldNormal, normal) -> tuple:
    """The box of a plane that was turned about ``origin``. A box that only holds the piece of plane seen (a thin box
    around a section, or one this function made) goes with that piece; a plane turned inside a thin box would keep a
    sliver of it. A box that reaches past the piece is a region the user chose: it stays."""
    import math
    lo, hi = tuple(boxMin), tuple(boxMax)
    la, lb = math.hypot(*oldNormal), math.hypot(*normal)
    if not (la > 0 and lb > 0):
        return lo, hi
    a, b = [v / la for v in oldNormal], [v / lb for v in normal]
    cos = sum(p * q for p, q in zip(a, b))
    if cos < 0:                 # the other side of the same plane is no turn
        b, cos = [-v for v in b], -cos
    if cos > 1.0 - 1e-12:
        return lo, hi
    piece = _cutOfBox(lo, hi, origin, a)
    if len(piece) < 3:
        return lo, hi
    size = max(math.dist(p, q) for p in piece for q in piece)
    ends = [(min(c), max(c)) for c in zip(*piece)]
    room = max(max(abs(l - e[0]), abs(h - e[1])) for l, h, e in zip(lo, hi, ends))
    if room > 0.05 * size:
        return lo, hi
    pad = min(max(room, 1e-6 * size), 0.01 * size)
    axis = [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]
    turned = []
    for point in piece:         # Rodrigues, about the axis both normals share a right angle with
        v = [p - o for p, o in zip(point, origin)]
        cross = [axis[1] * v[2] - axis[2] * v[1], axis[2] * v[0] - axis[0] * v[2], axis[0] * v[1] - axis[1] * v[0]]
        along = sum(p * q for p, q in zip(axis, v)) / (1.0 + cos)
        turned.append([o + p * cos + c + k * along for o, p, c, k in zip(origin, v, cross, axis)])
    ends = [(min(c), max(c)) for c in zip(*turned)]
    lo, hi = tuple(e[0] - pad for e in ends), tuple(e[1] + pad for e in ends)
    # An upright box around a slanted piece holds more of the plane than the piece: keep the area, or the plane
    # would grow with every turn.
    now = _areaOf(_cutOfBox(lo, hi, origin, b), b)
    scale = math.sqrt(_areaOf(piece, a) / now) if now > 0 else 1.0
    mid = [(l + h) / 2 for l, h in zip(lo, hi)]
    half = [max((h - l) / 2 * scale, pad) for l, h in zip(lo, hi)]
    return tuple(m - s for m, s in zip(mid, half)), tuple(m + s for m, s in zip(mid, half))


def _areaOf(points, normal) -> float:
    """The area of the flat convex piece with these corners; ``normal`` is of length 1."""
    import math
    if len(points) < 3:
        return 0.0
    mid = [sum(c) / len(points) for c in zip(*points)]
    rays = [[p - m for p, m in zip(point, mid)] for point in points]
    u = max(rays, key=lambda r: sum(v * v for v in r))
    w = [normal[1] * u[2] - normal[2] * u[1], normal[2] * u[0] - normal[0] * u[2], normal[0] * u[1] - normal[1] * u[0]]
    size = math.hypot(*u) or 1.0
    flat = sorted(((sum(p * q for p, q in zip(r, u)) / size, sum(p * q for p, q in zip(r, w)) / size) for r in rays),
                  key=lambda p: math.atan2(p[1], p[0]))
    return abs(sum(p[0] * q[1] - p[1] * q[0] for p, q in zip(flat, flat[1:] + flat[:1]))) / 2
