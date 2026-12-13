"""The live preview of the remesh zones (WP8.3): which cells are protected, buffer, next window and morph band.

``build_layers`` classifies the cells of a ``ZonePlan`` and returns a ``ZoneLayers`` (cell centres of the mesh and a
class per cell) that the zone preview dialog draws as a map and lists with counts. Pure numpy: no Qt, no files.

Classes (a cell has exactly one ``kind``; the morph band is a second, overlapping flag):

* ``protected`` - the cells of the body zone(s): never rebuilt, they move with the body;
* ``window`` - the buffer: the cells the next event rebuilds (the first event takes exactly the buffer; later events
  grow it as the body travels, so this is the minimum window);
* ``retained`` - everything else: never touched;
* ``band`` flag - the rigidBodyMotion morph band, cells whose centre lies between ``innerDistance`` and
  ``min(outerDistance, cap)`` of the body (the cap is the zone-derived limit written into the case), where the mesh
  is morphed between events. The flag overlaps window and retained cells.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np

KINDS = ('protected', 'window', 'retained')


@dataclass
class ZoneLayers:
    centres: np.ndarray                        # (nCells, 3)
    kind: np.ndarray                           # (nCells,) int8: index into KINDS
    band: np.ndarray                           # (nCells,) bool: inside a morph band
    bands: dict = field(default_factory=dict)  # body -> (inner, outer used) in metres
    plane: tuple = (0, 1)                      # the two axes a map is drawn in

    def count(self, name: str) -> int:
        if name == 'band':
            return int(self.band.sum())
        return int((self.kind == KINDS.index(name)).sum())

    def counts(self) -> dict:
        return {k: self.count(k) for k in (*KINDS, 'band')}


def cell_centres(mesh) -> np.ndarray:
    """Cell centres as the mean of the centres of the cell's faces (each face centre the mean of its points)."""
    n = mesh.nCells
    pts = np.asarray(mesh.points, dtype=float)
    fc = np.array([pts[np.asarray(f)].mean(axis=0) for f in mesh.faces]) if mesh.nFaces else np.zeros((0, 3))
    acc = np.zeros((n, 3))
    cnt = np.zeros(n)
    owner = np.asarray(mesh.owner, dtype=np.int64)
    np.add.at(acc, owner, fc)
    np.add.at(cnt, owner, 1.0)
    nb = np.asarray(mesh.neighbour, dtype=np.int64)
    if nb.size:
        np.add.at(acc, nb, fc[:nb.size])
        np.add.at(cnt, nb, 1.0)
    return acc / np.maximum(cnt, 1.0)[:, None]


def drawing_plane(centres: np.ndarray) -> tuple:
    """The two axes with the largest extent (a 2D case lying in x-y is drawn in x-y, a slab in x-z in x-z)."""
    if len(centres) == 0:
        return (0, 1)
    span = np.ptp(centres, axis=0)
    a, b = sorted(np.argsort(span)[::-1][:2])
    return int(a), int(b)


def build_layers(plan, bands: Optional[dict] = None) -> ZoneLayers:
    """Classify the cells of ``plan`` (a ``case_zones.ZonePlan``).

    ``bands`` is ``{body name: (innerDistance, outerDistance)}`` in metres (``body_bands``); the outer distance is
    limited to ``plan.cap`` the way the case writer limits it. Without bands no cell is flagged."""
    mesh, zs = plan.mesh, plan.zones
    centres = cell_centres(mesh)
    kind = np.full(len(centres), KINDS.index('retained'), dtype=np.int8)
    kind[np.asarray(zs.buffer, dtype=np.int64)] = KINDS.index('window')
    for cells in zs.protected.values():
        kind[np.asarray(cells, dtype=np.int64)] = KINDS.index('protected')
    band = np.zeros(len(centres), dtype=bool)
    used = {}
    if bands:
        from scipy.spatial import cKDTree
        pts = np.asarray(mesh.points, dtype=float)
        for body, (inner, outer) in bands.items():
            ids = zs.protected_points.get(body)
            if ids is None or len(ids) == 0:
                continue
            outer = min(float(outer), float(plan.cap)) if plan.cap else float(outer)
            inner = float(inner)
            used[body] = (inner, outer)
            if outer <= inner:
                continue
            d = cKDTree(pts[np.asarray(ids, dtype=np.int64)]).query(centres)[0]
            band |= (d >= inner) & (d <= outer) & (kind != KINDS.index('protected'))
    return ZoneLayers(centres=centres, kind=kind, band=band, bands=used, plane=drawing_plane(centres))


def body_bands(motion) -> dict:
    """``{body: (innerDistance, outerDistance)}`` of every rigid body of a motion payload (root or region)."""
    from foamflow.base.dynamic_mesh.dynamic_mesh import MotionType, resolveMotionSolverFlavor
    if resolveMotionSolverFlavor(motion) != MotionType.RIGID_BODY_DYNAMICS:  # FF-0899
        return {}
    return {b.name: (float(b.deformationOffset), float(b.deformationDistance))
            for b in motion.rigidBodyDynamics.bodies}
