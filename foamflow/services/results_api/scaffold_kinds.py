#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The scaffold kind factory (Wave 4 SCF, API_CONTRACTS G8 / SCF-01 / SCF-06).

Moved verbatim from ``view/results/workspace/scaffold_actions.newScaffold`` (seam
S-MOVE: that view module is register-cited only at :7, which stays).  The view
function is now a one-line delegate to :func:`newScaffold` here, so the GUI and
the results API build a new scaffold through the same table.

Qt-free: no ``foamflow.view`` / ``PySide6.QtWidgets`` import (guard G-API-1).
"""
from __future__ import annotations

from uuid import uuid4

# Every kind the factory builds, in Classic-menu order then the N-24 kinds.  The
# GUI offers all twelve through the grouped "+ New" menu (scaffold_actions.SURFACE_NEW_MENU);
# the flat Classic menu (SCAFFOLD_MENU) stays at ten by rule R3.
KINDS = ('boundary', 'disk', 'isoSurface', 'line', 'rake', 'parallelogram', 'plane',
         'sphere', 'point', 'isoClip', 'region', 'curve')


def newScaffold(kind: str):
    """A fresh scaffold of ``kind`` with a unique uuid and generated name."""
    from foamflow.base.scaffold.boundary_scaffold import BoundaryScaffold
    from foamflow.base.scaffold.curve_scaffold import CurveScaffold
    from foamflow.base.scaffold.disk_scaffold import DiskScaffold
    from foamflow.base.scaffold.iso_clip import IsoClipScaffold
    from foamflow.base.scaffold.iso_surface import IsoSurface
    from foamflow.base.scaffold.line_scaffold import LineScaffold
    from foamflow.base.scaffold.parallelogram import Parallelogram
    from foamflow.base.scaffold.plane_scaffold import PlaneScaffold
    from foamflow.base.scaffold.point_scaffold import PointScaffold
    from foamflow.base.scaffold.rake_scaffold import RakeScaffold
    from foamflow.base.scaffold.region_scaffold import RegionScaffold
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    from foamflow.base.scaffold.sphere_scaffold import SphereScaffold

    db = ScaffoldsDB()
    u = uuid4()
    factories = {
        'boundary': lambda: BoundaryScaffold(uuid=u, name=db.getNewBoundaryScaffoldName(), boundaries=[]),
        'disk': lambda: DiskScaffold(uuid=u, name=db.getNewDiskName()),
        'isoSurface': lambda: IsoSurface(uuid=u, name=db.getNewIsoSurfaceName()),
        'line': lambda: LineScaffold(uuid=u, name=db.getNewLineName()),
        'rake': lambda: RakeScaffold(uuid=u, name=db.getNewRakeName()),
        'parallelogram': lambda: Parallelogram(uuid=u, name=db.getNewParallelogramName()),
        'plane': lambda: PlaneScaffold(uuid=u, name=db.getNewPlaneName()),
        'sphere': lambda: SphereScaffold(uuid=u, name=db.getNewSphereName()),
        'point': lambda: PointScaffold(uuid=u, name=db.getNewPointName()),
        'isoClip': lambda: IsoClipScaffold(uuid=u, name=db.getNewIsoClipName()),
        'region': lambda: RegionScaffold(uuid=u, name=db.getNewRegionName()),
        'curve': lambda: CurveScaffold(uuid=u, name=db.getNewCurveName()),
    }
    factory = factories.get(kind)
    return factory() if factory else None


# ---- Kind metadata for SCF-01 ``kinds()`` (S-COPY; pinned against the view tables
# by tests/test_w4_scf_api.py::test_kind_metadata_matches_the_gui_tables).
# view/results/workspace/scaffold_actions.SURFACE_NEW_MENU: (section, ((label, kind), ...)).
SURFACE_NEW_MENU = (
    ('Cuts', (('Plane', 'plane'), ('Disk', 'disk'), ('Parallelogram', 'parallelogram'),
              ('Sphere', 'sphere'))),
    ('Boundaries', (('Boundary group', 'boundary'),)),      # RG-112: cuts, boundaries, values, lines
    ('From values', (('Iso-surface', 'isoSurface'), ('Iso-clip', 'isoClip'),
                     ('Region (zone, set, expression)', 'region'))),
    ('Lines and points', (('Line', 'line'), ('Rake', 'rake'),
                          ('Curve (spline, polyline, arc)', 'curve'), ('Point', 'point'))),
)
# view/results/workspace/scaffold_actions.SCAFFOLD_MENU kinds (the flat Classic menu, R3).
CLASSIC_MENU_KINDS = ('boundary', 'disk', 'isoSurface', 'line', 'rake', 'parallelogram', 'plane',
                      'sphere', 'point', 'isoClip')
# view/results/workspace/surface_editor.METHODS values (the inline editor's method combo).
EDITOR_METHODS = {
    'plane': ('pn', 'p2', 'p3', 'XY', 'YZ', 'ZX', 'patch', 'offset'),
    'isoSurface': ('one', 'list', 'range'),
    'line': ('2p', 'dir', 'axis'),
    'point': ('one', 'face'),
    'region': ('expr', 'czone', 'set', 'box'),
    'curve': ('spline', 'poly', 'arc', 'edge'),
}
