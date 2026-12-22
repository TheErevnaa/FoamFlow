#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""One-action graphics on a surface (GH R4A, T8).

"Contour on this", "Vectors on this" and "Streamlines from this" create a
graphic on one surface without the create dialog: the field is velocity
magnitude when the case has velocity, else pressure; the time is the latest.
The surface read runs through ``graphic_build.run`` (the same cancellable job
the create dialog uses); a cancel adds nothing.

Entry points:
- a surface row's context menu (``addSurfaceActions``);
- the Section tool panel (``SectionPanel.quickGraphicRequested``);
- the Boundaries group's context menu: "Streamlines from a patch"
  (``addPatchMenu``), which makes (or reuses) a boundary surface for the patch;
- the viewport's no-graphics card: on the first surface (``createOnFirstSurface``,
  which falls back to a new mid-plane, ``createOnMidPlane``, if none exists).
"""
from __future__ import annotations

import logging
import re
from typing import Optional, Sequence

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QMessageBox

logger = logging.getLogger(__name__)

#: preset -> (menu label, objectName suffix); the presets are the workspace's
QUICK_ACTIONS = (
    ('contour', 'Contour on this', 'contour'),
    ('vectors', 'Vectors on this', 'vectors'),
    ('pathlines', 'Streamlines from this', 'streamlines'),
)
#: graphic name prefix per preset (names are user data; the kind is stamped)
_NAME_PREFIX = {'contour': 'contour', 'vectors': 'vectors', 'pathlines': 'streamlines'}

_NAME_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_-]*$')


def _tr(text: str) -> str:
    return QCoreApplication.translate('QuickGraphic', text)


# ------------------------------------------------------------------ fields
def _isVelocity(field) -> bool:
    from foamflow.base.field import VELOCITY
    base = getattr(field, 'base', None)    # PhaseBasicField (U.<phase>)
    return field == VELOCITY or (base is not None and base == VELOCITY)


def _isPressure(field) -> bool:
    from foamflow.base.field import PRESSURE
    base = getattr(field, 'base', None)
    return field == PRESSURE or (base is not None and base == PRESSURE)


def defaultField(fields: Sequence):
    """Velocity (magnitude) when the case has it, else pressure, else the first
    field; None for an empty list."""
    fields = list(fields or ())
    for test in (_isVelocity, _isPressure):
        for field in fields:
            if test(field):
                return field
    return fields[0] if fields else None


def defaultVectorField(fields: Sequence):
    """Velocity when the case has it, else the first vector field, else None."""
    from foamflow.base.constants import FieldType
    vectors = [f for f in (fields or ()) if getattr(f, 'type', None) == FieldType.VECTOR]
    for field in vectors:
        if _isVelocity(field):
            return field
    for field in vectors:
        if getattr(field, 'codeName', '') != 'Coordinate':
            return field
    return None


def _availableFields() -> list:
    from foamflow.base.graphic.graphic_fields import graphicFields
    from foamflow.openfoam.solver_field import getAvailableFields
    return graphicFields(includeCoordinate=True, available=getAvailableFields)


# ------------------------------------------------------------------ geometry
def midPlane(bounds) -> Optional[tuple[tuple, tuple]]:
    """(origin, normal) of the plane through the centre of ``bounds``
    (xmin, xmax, ymin, ymax, zmin, zmax), normal to the thinnest direction (a
    2-D case is cut along its whole extent).  Ties go to z, then y.  None
    without bounds."""
    if not bounds or len(bounds) != 6:
        return None
    centre = tuple((float(bounds[2 * i]) + float(bounds[2 * i + 1])) / 2 for i in range(3))
    extents = [float(bounds[2 * i + 1]) - float(bounds[2 * i]) for i in range(3)]
    axis = min((2, 1, 0), key=lambda i: extents[i])
    normal = tuple(1.0 if i == axis else 0.0 for i in range(3))
    return centre, normal


# ------------------------------------------------------------------ create
def _warn(page, text: str) -> None:
    QMessageBox.warning(page, _tr('New graphic'), text)


def newQuickGraphic(preset: str, times: Sequence[str], fields: Sequence):
    """The unsaved graphic a quick action creates (no display item yet), or
    raises ValueError with the text to show."""
    from uuid import uuid4

    from foamflow.base.graphic.graphic import Graphic
    from foamflow.base.graphic.graphics_db import GraphicsDB
    from foamflow.base.graphic.graphic_kind import normaliseKind, stampKind

    if preset not in _NAME_PREFIX:
        raise ValueError(f'unknown quick graphic {preset!r}')
    if not times:
        raise ValueError(_tr('No results to display yet.'))
    field = defaultField(fields)
    if field is None:
        raise ValueError(_tr('The case has no field to display.'))
    vectorField = defaultVectorField(fields)
    if preset in ('vectors', 'pathlines') and vectorField is None:
        raise ValueError(_tr('The case has no velocity field.'))

    graphic = Graphic(uuid=uuid4(), name=GraphicsDB().getNewGraphicName(_NAME_PREFIX[preset]))
    graphic.time = str(times[-1])
    graphic.field = field
    if vectorField is not None:
        graphic.vectorField = vectorField
    graphic.fieldDisplayName = graphic.getDefaultFieldDisplayName()
    if preset == 'vectors':
        graphic.includeVectors = True
    stampKind(graphic, normaliseKind(preset))
    return graphic


async def createOnSurfaces(page, preset: str, scaffoldUuids: Sequence) -> Optional[object]:
    """Create, add and show a ``preset`` graphic on ``scaffoldUuids``.

    Returns the graphic, or None (refused, cancelled or failed; refusals and
    failures are shown)."""
    from foamflow.base.graphic.display_item import DisplayItem
    from foamflow.base.graphic.graphic import readGraphicMesh
    from foamflow.services.workflow_api_facade import WorkflowAPIFacade
    from foamflow.view.results.graphics import graphic_build

    uuids = [u for u in scaffoldUuids if u is not None]
    if not uuids:
        _warn(page, _tr('Pick a surface first.'))
        return None
    try:
        times = WorkflowAPIFacade.instance().get_times()
        graphic = newQuickGraphic(preset, times, _availableFields())
    except ValueError as exc:
        _warn(page, str(exc))
        return None
    try:
        mesh = await graphic_build.run(
            readGraphicMesh(graphic, graphic.time, uuids), owner=page,
            label=_tr('Creating {}').format(graphic.name))
    except graphic_build.GraphicBuildCancelled:
        return None
    except Exception as exc:
        logger.exception('quick graphic: the surface read failed')
        _warn(page, _tr('The graphic was not created: {}').format(exc))
        return None
    mesh.applyTo(graphic)
    for uuid in uuids:
        await _gfx.item_add(graphic, DisplayItem(scaffoldUuid=uuid,   # S6A S6-3: results.graphic_edit.item_add
                                                 dataSet=mesh.dataSets.get(uuid)))
    graphic.rangeMin, graphic.rangeMax = graphic.getValueRange(
        graphic.useNodeValues, graphic.relevantScaffoldsOnly)
    try:
        await page._commitGraphicCreated(graphic, preset)
    except Exception as exc:
        logger.exception('quick graphic: saving the graphic failed')
        _warn(page, _tr('The graphic was not created: {}').format(exc))
        return None
    return graphic


def queueOnSurface(page, preset: str, scaffoldUuid):
    """Start ``createOnSurfaces`` for one surface as a page task."""
    return page._startTask(createOnSurfaces(page, preset, [scaffoldUuid]))


async def createOnMidPlane(page, preset: str):
    """Save a plane through the model centre, then draw ``preset`` on it."""
    from foamflow.view.results.workspace.scaffold_actions import newScaffold
    from foamflow.view.results.workspace.surface_geometry import meshBounds

    plane = midPlane(meshBounds())
    if plane is None:
        _warn(page, _tr('Load the mesh first: the plane is placed at the model centre.'))
        return None
    scaffold = newScaffold('plane')
    if scaffold is None:
        return None
    origin, normal = plane
    scaffold.originX, scaffold.originY, scaffold.originZ = (repr(v) for v in origin)
    scaffold.normalX, scaffold.normalY, scaffold.normalZ = (repr(v) for v in normal)
    if not await page._saveNewScaffold(scaffold):
        return None
    return await createOnSurfaces(page, preset, [scaffold.uuid])


def firstUserSurface(page):
    """The selected surface, else the first surface (by name) the user made;
    None with none."""
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    from foamflow.view.results.workspace.results_object import ResultsCategory
    ref = None
    try:
        ref = page._tree.selectedRef()
    except Exception:
        logger.debug('quick graphic: no tree selection', exc_info=True)
    if ref is not None and ref.category is ResultsCategory.SURFACES and ref.payload is not None:
        return ref.payload
    hidden = _meshDisplayName()
    scaffolds = [s for s in ScaffoldsDB().getScaffolds().values()
                 if getattr(s, 'name', '') != hidden]
    return min(scaffolds, key=lambda s: str(s.name).casefold()) if scaffolds else None


def _meshDisplayName() -> str:
    from foamflow.view.results.workspace import results_workspace_page
    return results_workspace_page._MESH_DISPLAY_SCAFFOLD_NAME


async def createOnFirstSurface(page, preset: str):
    scaffold = firstUserSurface(page)
    if scaffold is None:
        return await createOnMidPlane(page, preset)
    return await createOnSurfaces(page, preset, [scaffold.uuid])


# ------------------------------------------------------------------ patches
def patchList() -> list[tuple[str, str, bool]]:
    """(boundary id, patch name, is an inlet) for every patch, inlets first."""
    from foamflow.coredb.coredb_reader import CoreDBReader
    out = []
    try:
        db = CoreDBReader()
        for region in db.getRegions():
            for bcid, name, bctype in db.getBoundaryConditions(region):
                out.append((str(bcid), str(name), 'inlet' in str(bctype).lower()))
    except Exception:
        logger.debug('quick graphic: boundary list unavailable', exc_info=True)
        return []
    return sorted(out, key=lambda p: (not p[2], p[1].casefold()))


async def patchSurface(page, bcid: str, name: str):
    """The boundary surface holding exactly ``bcid`` (reused, else saved)."""
    from foamflow.base.scaffold.boundary_scaffold import BoundaryScaffold
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    from foamflow.view.results.workspace.scaffold_actions import newScaffold

    hidden = _meshDisplayName()
    scaffolds = ScaffoldsDB().getScaffolds().values()
    for scaffold in scaffolds:
        if (isinstance(scaffold, BoundaryScaffold) and scaffold.name != hidden
                and [str(b) for b in scaffold.boundaries] == [str(bcid)]):
            return scaffold
    scaffold = newScaffold('boundary')
    if scaffold is None:
        return None
    used = {str(s.name).casefold() for s in scaffolds}
    if _NAME_RE.match(name) and name.casefold() not in used:
        scaffold.name = name
    scaffold.boundaries = [str(bcid)]
    if not await page._saveNewScaffold(scaffold):
        return None
    return scaffold


async def streamlinesFromPatch(page, bcid: str, name: str):
    scaffold = await patchSurface(page, bcid, name)
    if scaffold is None:
        return None
    return await createOnSurfaces(page, 'pathlines', [scaffold.uuid])


# ------------------------------------------------------------------ menus
def addSurfaceActions(menu, page, scaffold) -> list:
    """Append the three quick actions for ``scaffold`` to ``menu``."""
    menu.addSeparator()
    actions = []
    for preset, label, suffix in QUICK_ACTIONS:
        action = menu.addAction(_tr(label))
        action.setObjectName('results.surface.quick.' + suffix)
        action.triggered.connect(
            lambda _c=False, p=preset, u=scaffold.uuid: queueOnSurface(page, p, u))
        actions.append(action)
    return actions


def addPatchMenu(menu, page):
    """A "Streamlines from a patch" submenu listing the patches (inlets first)."""
    sub = menu.addMenu(_tr('Streamlines from a patch'))
    sub.setObjectName('results.boundary.quick.streamlines')
    patches = patchList()
    if not patches:
        sub.setEnabled(False)
        sub.setToolTip(_tr('The case has no boundary patches.'))
        return sub
    for bcid, name, inlet in patches:
        label = _tr('{} (inlet)').format(name) if inlet else name
        action = sub.addAction(label)
        action.setObjectName('results.boundary.quick.streamlines.' + name)
        action.triggered.connect(
            lambda _c=False, b=bcid, n=name: page._startTask(streamlinesFromPatch(page, b, n)))
    return sub


# CS (cell selection): a selection's context menu also lists its Use actions.
# Appended, not moved (FF-H712).
import sys as _sys  # noqa: E402

from . import cell_selection_install as _cellSelectionInstall  # noqa: E402

_cellSelectionInstall.installQuickGraphic(_sys.modules[__name__])


# S6A (S6-3): the graphic's persists go through the command layer
# (results.graphic_edit.*).
from foamflow.commands.results_graphics import client as _gfx  # noqa: E402


def preselectedSurface(page):
    """The surface a new graphic starts on (RG-63, RG-98): the one selected in the
    tree, else the first one drawn on screen, else None (the user picks)."""
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    from foamflow.view.results.workspace.results_object import ResultsCategory
    hidden = _meshDisplayName()
    tree = getattr(page, '_tree', None)
    ref = tree.selectedRef() if hasattr(tree, 'selectedRef') else None
    if ref is not None and ref.category is ResultsCategory.SURFACES and ref.payload is not None:
        return ref.payload if getattr(ref.payload, 'name', '') != hidden else None
    viewport = getattr(page, '_viewport', None)
    for uid in (viewport.activeGraphicUids() if hasattr(viewport, 'activeGraphicUids') else ()):
        graphic = page._resolveGraphic(uid) if hasattr(page, '_resolveGraphic') else None
        for scaffoldUuid, item in (getattr(graphic, 'displayItems', None) or {}).items():
            scaffold = ScaffoldsDB().findScaffold(scaffoldUuid)
            if item.visibility and scaffold is not None and scaffold.name != hidden:
                return scaffold
    shown = [s for s in _userSurfaces(hidden) if _isShown(page, s)]
    surfaces = shown or _userSurfaces(hidden)
    return surfaces[0] if len(surfaces) == 1 or shown else None


def _userSurfaces(hidden) -> list:
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    return [s for s in ScaffoldsDB().getScaffolds().values() if s.name != hidden]


def _isShown(page, scaffold) -> bool:
    """The eye of the surface ``scaffold`` is on."""
    from foamflow.view.results.workspace.results_object import ResultsCategory
    tree = getattr(page, '_tree', None)
    if not hasattr(tree, 'refs') or not hasattr(tree, 'visibilityModel'):
        return False
    return any(r.uid == scaffold.uuid and tree.visibilityModel().isVisible(r)
               for r in tree.refs(ResultsCategory.SURFACES))


def preselect(page, editor) -> None:
    """Start the graphic made in ``editor`` on ``preselectedSurface``; the user can take it off again."""
    data = editor.dataDialog()
    if data is None or data._selectedScaffolds:
        return
    surface = preselectedSurface(page)
    if surface is not None:
        data._setScaffolds([surface.uuid])
