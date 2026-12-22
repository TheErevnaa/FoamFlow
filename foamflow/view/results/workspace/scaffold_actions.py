#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Centralized scaffold create / edit dispatch (Fluent rework, increment 7).

Single source of truth for "which scaffold class + which dialog" per kind, so
the Results workspace can manage scaffolds (Surfaces) and the standalone
ScaffoldsPage can eventually be retired without duplicating the mapping. Mirrors
``ScaffoldsPage``'s per-type construction (dialog argument quirks included).
"""
from __future__ import annotations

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

# N-24 kinds (WP-40). Fully supported by newScaffold()/dialogFor(); kept out of
# SCAFFOLD_MENU until WP-20 offers them in the grouped + New menu and the tree
# (WP-21) has groups for them; then WP-20 appends this tuple to SCAFFOLD_MENU.
NEW_SURFACE_KINDS = (
    ('Region', 'region'),
    ('Curve', 'curve'),
)


def newScaffold(kind: str):
    """A fresh scaffold of ``kind`` with a unique uuid and generated name (W4 S-MOVE:
    the factory table lives in ``services/results_api/scaffold_kinds``)."""
    from foamflow.services.results_api.scaffold_kinds import newScaffold as _new
    return _new(kind)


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
    from foamflow.base.scaffold.curve_scaffold import CurveScaffold
    from foamflow.base.scaffold.region_scaffold import RegionScaffold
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
    from foamflow.view.results.scaffolds.curve_scaffold_dialog import CurveScaffoldDialog
    from foamflow.view.results.scaffolds.region_scaffold_dialog import RegionScaffoldDialog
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
    if isinstance(scaffold, RegionScaffold):
        return RegionScaffoldDialog(parent, scaffold, isNew=isNew)
    if isinstance(scaffold, CurveScaffold):
        return CurveScaffoldDialog(parent, scaffold, isNew=isNew)
    return None


# WP-B (Results overhaul): the grouped "+ New" surface menu, mockup ``RNEW.Surfaces``
# (M:1031-1035), labels exactly as there minus the "new" markers.  (section, ((label, kind), ...)).
# SCAFFOLD_MENU above stays the flat Classic list (R3); this is the one grouped source.
SURFACE_NEW_MENU = (
    ('Cuts', (('Plane', 'plane'), ('Disk', 'disk'), ('Parallelogram', 'parallelogram'),
              ('Sphere', 'sphere'))),
    ('Boundaries', (('Boundary group', 'boundary'),)),      # RG-112: cuts, boundaries, values, lines
    ('From values', (('Iso-surface', 'isoSurface'), ('Iso-clip', 'isoClip'),
                     ('Region (zone, set, expression)', 'region'))),
    ('Lines and points', (('Line', 'line'), ('Rake', 'rake'),
                          ('Curve (spline, polyline, arc)', 'curve'), ('Point', 'point'))),
)


def newSurfaceKinds() -> tuple[str, ...]:
    """Every kind the grouped menu offers, in menu order."""
    return tuple(kind for _section, entries in SURFACE_NEW_MENU for _label, kind in entries)


def populateNewSurfaceMenu(menu, onKind, translate=None):
    """Fill QMenu ``menu`` with SURFACE_NEW_MENU: one section header per group, then its
    entries.  Each entry calls ``onKind(kind)``; objectName ``results.newSurface.<kind>``.
    Returns {kind: QAction}."""
    tr = translate or (lambda text: text)
    actions = {}
    for section, entries in SURFACE_NEW_MENU:
        header = addTitledSection(menu, tr(section))
        header.setObjectName(f'results.newSurface.section.{section}')
        for label, kind in entries:
            action = menu.addAction(tr(label))
            action.setObjectName(f'results.newSurface.{kind}')
            action.triggered.connect(lambda _checked=False, k=kind: onKind(k))
            actions[kind] = action
    return actions


def orderedSections(*tables) -> tuple:
    """The sections of ``tables`` in the order every New menu has: the derived kinds before the lines (RG-112)."""
    sections = [entry for table in tables for entry in table]
    return tuple([s for s in sections if s[0] != 'Lines and points'] + [s for s in sections if s[0] == 'Lines and points'])


def addTitledSection(menu, title: str):
    """``QMenu.addSection`` whose title is seen: the theme draws a menu separator as a bare line, so the kinds stood
    in one list with no headings.  Returns the section action."""
    from PySide6.QtWidgets import QLabel, QWidgetAction
    section = menu.addSection(title)
    label = QLabel(title, menu)
    label.setObjectName('menuSectionTitle')
    label.setContentsMargins(12, 4, 12, 2)
    font = label.font()
    font.setBold(True)
    label.setFont(font)
    label.setEnabled(False)
    action = QWidgetAction(menu)
    action.setObjectName('menuSectionTitle')
    action.setDefaultWidget(label)
    action.setEnabled(False)
    menu.addAction(action)
    return section
