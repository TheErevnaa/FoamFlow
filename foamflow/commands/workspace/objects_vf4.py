# -*- coding: utf-8 -*-
"""The Results workspace page's own object saves (sub-stream VF4, finding D1).

The page (``view/results/workspace/results_workspace_page.py``) built a
surface or a graphic and then wrote it into the store itself. Those writes are
these operations now; the page calls them:

* ``workspace.surface.add``    -- a new surface: the store's check, then
  ``ResultsObjectsService.add_scaffold`` (the page's ``_saveNewScaffold``,
  also Quick Graphic's surfaces);
* ``workspace.surface.update`` -- an edited surface replaced by its draft
  (``ResultsObjectsService.update_scaffold``, the page's ``_saveEditedScaffold``);
* ``workspace.graphic.add``    -- a new graphic into the project
  (``ResultsObjectsService.add_graphic``: the page's new graphic, its
  duplicate and the Mesh Display graphic);
* ``workspace.mesh_display.ensure`` -- the boundary surface the Mesh Display
  graphic shows: made from every boundary of the case, or brought up to date.

``workspace.surface.add`` / ``.update`` and ``workspace.graphic.add`` take the
page's live object (in-process only): a value caller creates a surface with
``results.surfaces.save`` and a graphic with ``results.graphics.create``. The
store's own exception is kept as the cause, so the page shows the same text.
This module does not import the view.
"""
from __future__ import annotations

from uuid import UUID

from ..errors import ExecutionFailed, FieldError, ValidationFailed
from ..operations import Operation, Param

FAMILY = 'workspace'

#: the page's name for the Mesh Display boundary surface (results_workspace_page._MESH_DISPLAY_SCAFFOLD_NAME)
MESH_DISPLAY_SCAFFOLD_NAME = '__foamflow_mesh_display_boundaries__'


def _live(value) -> bool:
    return value is not None and not isinstance(value, (str, bytes, UUID, int, float, bool, dict, list, tuple))


def _need_live(value, field: str, use: str):
    if not _live(value):
        message = f'{field} is the page\'s own object (in-process only); {use}'
        raise ValidationFailed(message, errors=[FieldError(field, 'wrong_type', message)])
    return value


def _failed(exc):
    """The store's own exception, kept as the cause (the page shows its text as before)."""
    return ExecutionFailed(str(exc), cause=exc, reason='store_refused')


def _surface(scaffold) -> dict:
    uid = getattr(scaffold, 'uuid', None)
    return {'id': None if uid is None else str(uid), 'name': getattr(scaffold, 'name', None)}


# --------------------------------------------------------------------------- operations
async def surface_add(scaffold) -> dict:
    """``ScaffoldsDB().validateScaffold(scaffold)``, then ``ResultsObjectsService.add_scaffold``."""
    _need_live(scaffold, 'scaffold', 'a value caller saves a surface with results.surfaces.save')
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    from foamflow.services.results.results_objects_service import ResultsObjectsService
    try:
        ScaffoldsDB().validateScaffold(scaffold)
        await ResultsObjectsService.add_scaffold(scaffold)
    except Exception as exc:
        raise _failed(exc) from exc
    return _surface(scaffold)


async def surface_update(scaffold, draft) -> dict:
    """``ResultsObjectsService.update_scaffold(scaffold, draft)``: the stored
    surface takes the draft's values (a refusal leaves it as stored)."""
    _need_live(scaffold, 'scaffold', 'a value caller saves a surface with results.surfaces.save (mode update)')
    _need_live(draft, 'draft', 'a value caller saves a surface with results.surfaces.save (mode update)')
    from foamflow.services.results.results_objects_service import ResultsObjectsService
    try:
        await ResultsObjectsService.update_scaffold(scaffold, draft)
    except Exception as exc:
        raise _failed(exc) from exc
    return _surface(scaffold)


async def graphic_add(graphic) -> dict:
    """``ResultsObjectsService.add_graphic(graphic)``."""
    _need_live(graphic, 'graphic', 'a value caller creates a graphic with results.graphics.create')
    from foamflow.services.results.results_objects_service import ResultsObjectsService
    try:
        await ResultsObjectsService.add_graphic(graphic)
    except Exception as exc:
        raise _failed(exc) from exc
    return _surface(graphic)


def mesh_display_surface():
    """GW.7 nsh: THE Mesh Display surface function, run by ``workspace.mesh_display.ensure``
    (the page's Mesh Display) and by results_api ``GraphicsAPI.create('mesh')``: the
    boundary surface of every boundary of the case. Returns ``(scaffold, created,
    updated)``; ``scaffold`` None: no project or no boundary (nothing to display).
    A new surface is kept by ``ScaffoldsDB.storeNewScaffold`` (the store's one add
    path); an existing one is brought up to date in CoreDB. No signal: the caller
    announces it (:func:`mesh_display_announce`, or the API after its commit)."""
    from uuid import uuid4

    from foamflow.base.scaffold.boundary_scaffold import BoundaryScaffold
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    from foamflow.coredb import coredb
    from foamflow.coredb.coredb_reader import CoreDBReader
    if not coredb.loaded():
        return None, False, False
    boundaryIds = []
    try:
        db = CoreDBReader()
        for regionName in db.getRegions():
            for boundaryId, _name, _type in db.getBoundaryConditions(regionName):
                boundaryIds.append(str(boundaryId))
    except Exception:
        return None, False, False
    if not boundaryIds:
        return None, False, False
    store = ScaffoldsDB()
    for scaffold in store.getScaffolds().values():
        if isinstance(scaffold, BoundaryScaffold) and scaffold.name == MESH_DISPLAY_SCAFFOLD_NAME:
            if list(scaffold.boundaries) == boundaryIds:
                return scaffold, False, False
            old = list(scaffold.boundaries)
            scaffold.boundaries = boundaryIds
            try:
                with coredb.CoreDB():
                    scaffold.removeElement()
                    scaffold.addElement()
            except Exception:
                scaffold.boundaries = old
                raise
            return scaffold, False, True
    scaffold = BoundaryScaffold(uuid=uuid4(), name=MESH_DISPLAY_SCAFFOLD_NAME, boundaries=boundaryIds)
    store.storeNewScaffold(scaffold)
    return scaffold, True, False


async def mesh_display_announce(scaffold, created: bool, updated: bool) -> None:
    """The store signals of :func:`mesh_display_surface`'s change (as ``addScaffold``
    / ``markUpdated`` gave them before)."""
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    if created:
        await ScaffoldsDB().scaffoldAdded.emit(scaffold.uuid)
    elif updated:
        await scaffold.markUpdated()


async def mesh_display_ensure() -> dict:
    """The Mesh Display boundary surface: every boundary of the case. An
    existing one is brought up to date, else one is made (:func:`mesh_display_surface`).
    ``id`` null: no project or no boundary (nothing to display)."""
    try:
        scaffold, created, updated = mesh_display_surface()
        if scaffold is not None:
            await mesh_display_announce(scaffold, created, updated)
    except Exception as exc:
        raise _failed(exc) from exc
    if scaffold is None:
        return {'id': None, 'created': False, 'updated': False}
    return {'id': str(scaffold.uuid), 'created': created, 'updated': updated}


# --------------------------------------------------------------------------- registration
_SRC = 'view.results.workspace.results_workspace_page.ResultsWorkspacePage.'
_ERRS = ('validation_failed', 'execution_failed')


def operations() -> list:
    common = dict(family=FAMILY, result='object', reads=True, writes=True, transaction='layer', long_running=True)
    live_scaffold = 'in-process only: the page\'s surface object'

    def live(name, description):   # FF-0524: no JSON form, so x-in-process (as mesh.import.convert's manager)
        return Param(name, 'any', description=description,
                     schema={'description': description, 'x-in-process': True})
    return [
        Operation('workspace.surface.add', fn=surface_add, errors=_ERRS,
                  params=(live('scaffold', live_scaffold),),
                  description='the page\'s new surface: the store\'s check, then add it (in-process; a value caller '
                  'uses results.surfaces.save). Result {id, name}', source=_SRC + '_saveNewScaffold', **common),
        Operation('workspace.surface.update', fn=surface_update, errors=_ERRS,
                  params=(live('scaffold', live_scaffold + ' (as stored)'),
                          live('draft', 'in-process only: the edited copy')),
                  description='the page\'s edited surface: the stored surface takes the draft\'s values (in-process; '
                  'a value caller uses results.surfaces.save mode update). Result {id, name}',
                  source=_SRC + '_saveEditedScaffold', **common),
        Operation('workspace.graphic.add', fn=graphic_add, errors=_ERRS,
                  params=(live('graphic', 'in-process only: the page\'s new graphic object'),),
                  description='the page\'s new graphic (new, duplicate, Mesh Display) into the project (in-process; '
                  'a value caller uses results.graphics.create). Result {id, name}',
                  source=_SRC + '_commitGraphicCreated', **common),
        Operation('workspace.mesh_display.ensure', fn=mesh_display_ensure, errors=('execution_failed',),
                  needs_case=False,
                  description='the boundary surface Mesh Display shows: every boundary of the case, made or brought '
                  'up to date. Result {id, created, updated}; id null: no project or no boundary',
                  source=_SRC + '_ensureMeshDisplayScaffold', **common),
    ]


OPERATION_IDS = ('workspace.surface.add', 'workspace.surface.update', 'workspace.graphic.add',
                 'workspace.mesh_display.ensure')
