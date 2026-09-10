#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Centralized scaffold create / edit dispatch (Fluent rework, increment 7).

Single source of truth for "which scaffold class + which dialog" per kind, so
the Results workspace can manage scaffolds (Surfaces) and the standalone
ScaffoldsPage can eventually be retired without duplicating the mapping. Mirrors
``ScaffoldsPage``'s per-type construction (dialog argument quirks included).
"""
from __future__ import annotations

from uuid import uuid4

# Add-menu entries: (label, kind). Mirrors the ScaffoldsPage add menu.
SCAFFOLD_MENU = (
    ('Boundary', 'boundary'),
    ('Disk', 'disk'),
    ('Iso Surface', 'isoSurface'),
    ('Line', 'line'),
    ('Rake', 'rake'),
    ('Parallelogram', 'parallelogram'),
    ('Plane', 'plane'),
    ('Sphere', 'sphere'),
    ('Point', 'point'),
    ('Iso-Clip', 'isoClip'),
)


def newScaffold(kind: str):
    """A fresh scaffold of ``kind`` with a unique uuid and generated name."""
    from foamflow.base.scaffold.boundary_scaffold import BoundaryScaffold
    from foamflow.base.scaffold.disk_scaffold import DiskScaffold
    from foamflow.base.scaffold.iso_clip import IsoClipScaffold
    from foamflow.base.scaffold.iso_surface import IsoSurface
    from foamflow.base.scaffold.line_scaffold import LineScaffold
    from foamflow.base.scaffold.parallelogram import Parallelogram
    from foamflow.base.scaffold.plane_scaffold import PlaneScaffold
    from foamflow.base.scaffold.point_scaffold import PointScaffold
    from foamflow.base.scaffold.rake_scaffold import RakeScaffold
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
    }
    factory = factories.get(kind)
    return factory() if factory else None


def dialogFor(parent, scaffold, isNew: bool = False):
    """The edit/create dialog for ``scaffold`` (constructs it). Handles per-type
    constructor quirks (IsoSurface needs the time list; Boundary takes no isNew).
    Returns None for an unknown scaffold type."""
    from foamflow.base.scaffold.boundary_scaffold import BoundaryScaffold
    from foamflow.base.scaffold.disk_scaffold import DiskScaffold
    from foamflow.base.scaffold.iso_clip import IsoClipScaffold
    from foamflow.base.scaffold.iso_surface import IsoSurface
    from foamflow.base.scaffold.line_scaffold import LineScaffold
    from foamflow.base.scaffold.parallelogram import Parallelogram
    from foamflow.base.scaffold.plane_scaffold import PlaneScaffold
    from foamflow.base.scaffold.point_scaffold import PointScaffold
    from foamflow.base.scaffold.rake_scaffold import RakeScaffold
    from foamflow.base.scaffold.sphere_scaffold import SphereScaffold

    from foamflow.view.results.scaffolds.boundary_scaffold_dialog import BoundaryScaffoldDialog
    from foamflow.view.results.scaffolds.disk_scaffold_dialog import DiskScaffoldDialog
    from foamflow.view.results.scaffolds.iso_clip_dialog import IsoClipDialog
    from foamflow.view.results.scaffolds.iso_surface_dialog import IsoSurfaceDialog
    from foamflow.view.results.scaffolds.line_scaffold_dialog import LineScaffoldDialog
    from foamflow.view.results.scaffolds.parallelogram_dialog import ParallelogramDialog
    from foamflow.view.results.scaffolds.plane_scaffold_dialog import PlaneScaffoldDialog
    from foamflow.view.results.scaffolds.point_scaffold_dialog import PointScaffoldDialog
    from foamflow.view.results.scaffolds.rake_scaffold_dialog import RakeScaffoldDialog
    from foamflow.view.results.scaffolds.sphere_scaffold_dialog import SphereScaffoldDialog

    # Order matters: RakeScaffold subclasses LineScaffold, so test it first.
    if isinstance(scaffold, IsoSurface):
        from foamflow.services.workflow_api_facade import WorkflowAPIFacade
        return IsoSurfaceDialog(parent, scaffold, WorkflowAPIFacade.instance().get_times(), isNew=isNew)
    if isinstance(scaffold, RakeScaffold):
        return RakeScaffoldDialog(parent, scaffold, isNew=isNew)
    if isinstance(scaffold, LineScaffold):
        return LineScaffoldDialog(parent, scaffold, isNew=isNew)
    if isinstance(scaffold, Parallelogram):
        return ParallelogramDialog(parent, scaffold, isNew=isNew)
    if isinstance(scaffold, PlaneScaffold):
        return PlaneScaffoldDialog(parent, scaffold, isNew=isNew)
    if isinstance(scaffold, DiskScaffold):
        return DiskScaffoldDialog(parent, scaffold, isNew=isNew)
    if isinstance(scaffold, SphereScaffold):
        return SphereScaffoldDialog(parent, scaffold, isNew=isNew)
    if isinstance(scaffold, PointScaffold):
        return PointScaffoldDialog(parent, scaffold, isNew=isNew)
    if isinstance(scaffold, BoundaryScaffold):
        return BoundaryScaffoldDialog(parent, scaffold)
    if isinstance(scaffold, IsoClipScaffold):
        return IsoClipDialog(parent, scaffold, isNew=isNew)
    return None
