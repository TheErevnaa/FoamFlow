# -*- coding: utf-8 -*-
"""The store-writing steps of the window's mesh import, load and delete (sub-stream VF4, finding F6).

File > Load Mesh runs ``mesh.import.run`` (the window's own boxes and dialogs
answer its questions); the import path itself (``MainWindow._runMeshImport``:
set the old case aside, copy or convert, load, put the old case back on a
failure) stays in the window, because it shows progress dialogs and asks
questions. Each step of that path that changes the case or the store is one
operation here, and the window calls it:

* ``mesh.import.copy_folder``     -- ``MeshManager.importMeshFiles`` (OpenFOAM case or constant folder);
* ``mesh.import.copy_polymeshes`` -- ``MeshManager.importPolyMeshes`` (one polyMesh folder per region);
* ``mesh.import.fluent_single_zone`` -- constant/cellZonesToRegions for a Fluent file with one fluid zone;
* ``mesh.import.convert``         -- ``MeshManager.convertMesh`` (a mesh file through its OpenFOAM converter);
* ``mesh.import.load``            -- ``PolyMeshLoader.loadMesh`` in one store transaction (regions, boundaries);
* ``mesh.import.clear_partial``   -- a failed import with no earlier case: regions, monitors and mesh files go.

These six are steps of an import the window is running: called on their own
they answer ``precondition_failed`` reason ``window_import_step`` (run
``mesh.import.run``). ``mesh.multi_region.energy_on`` is what the window does
after every mesh change (a multi-region mesh turns the energy model on); it
may run on its own.

Live objects (``loader``) are taken in-process only; this module does not
import the view.
"""
from __future__ import annotations

import contextlib
import contextvars
from pathlib import Path

from ..errors import ExecutionFailed, FieldError, PreconditionFailed, ValidationFailed
from ..operations import Operation, Param

FAMILY = 'mesh'

_STEP = contextvars.ContextVar('foamflow_mesh_window_step', default=False)

STEP_REFUSAL = ("a step of the window's mesh import: it runs while File > Load Mesh (or mesh.import.run) "
                "imports a mesh; run mesh.import.run")


@contextlib.contextmanager
def window_step():
    """The window's import path runs its steps inside this."""
    token = _STEP.set(True)
    try:
        yield
    finally:
        _STEP.reset(token)


def _guard():
    if not _STEP.get():
        raise PreconditionFailed(STEP_REFUSAL, reason='window_import_step')


def _failed(exc):
    """The layer's own exception, kept as the cause (the window shows its text as before)."""
    return ExecutionFailed(str(exc), cause=exc, reason='layer_failed')


# --------------------------------------------------------------------------- the steps
async def copy_folder(path) -> dict:
    """``MeshManager().importMeshFiles(path)``: the FoamMesh hand-off check (or None) in ``check``."""
    _guard()
    from foamflow.mesh.mesh_manager import MeshManager
    try:
        check = await MeshManager().importMeshFiles(Path(path))
    except Exception as exc:
        raise _failed(exc) from exc
    return {'check': check}


def _poly_list(meshes):
    if not isinstance(meshes, (list, tuple)) or not meshes:
        raise ValidationFailed('meshes must be a list of {name, path}',
                               errors=[FieldError('meshes', 'wrong_type', 'meshes must be a list of {name, path}')])
    out = []
    for i, m in enumerate(meshes):
        if not isinstance(m, dict) or 'name' not in m or 'path' not in m:
            raise ValidationFailed('an entry is {name, path}',
                                   errors=[FieldError(f'meshes[{i}]', 'wrong_type', 'an entry is {name, path}')])
        out.append((m['name'], Path(m['path'])))
    return out


async def copy_polymeshes(meshes) -> dict:
    """``MeshManager().importPolyMeshes([(name, Path)])``."""
    _guard()
    polyMeshes = _poly_list(meshes)
    from foamflow.mesh.mesh_manager import MeshManager
    try:
        await MeshManager().importPolyMeshes(polyMeshes)
    except Exception as exc:
        raise _failed(exc) from exc
    return {'regions': [n for n, _p in polyMeshes]}


def fluent_single_zone(cell_zone) -> dict:
    """``CellZonesToRegions().setSingleCellZone(cell_zone).write()``."""
    _guard()
    from foamflow.openfoam.constant.cell_zones_to_regions import CellZonesToRegions
    try:
        CellZonesToRegions().setSingleCellZone(cell_zone).write()
    except Exception as exc:
        raise _failed(exc) from exc
    return {'cell_zone': cell_zone}


#: FF-0428: the mesh files the window converts, by the name the step takes (MeshType with a converter)
def convert_choices() -> tuple:
    from foamflow.mesh.mesh_types import OPENFOAM_MESH_CONVERTERS  # pure: no Qt, no Project
    return tuple(t.name.lower() for t, tool in OPENFOAM_MESH_CONVERTERS.items() if tool)


def _is_manager(value) -> bool:
    return value is not None and hasattr(value, 'convertMesh') and hasattr(value, 'cancel')


async def convert(path, mesh_type, manager=None) -> dict:
    """``MeshManager().convertMesh(path, meshType)`` (FF-0428): the mesh file is copied into the case and
    converted there by its OpenFOAM converter (fluentMeshToFoam, ccmToFoam, gmshToFoam, ideasUnvToFoam,
    plot3dToFoam). ``manager``: in-process, the window's MeshManager (its progress dialog's Cancel stops
    the converter)."""
    _guard()
    from foamflow.mesh.mesh_manager import MeshManager, MeshType
    if mesh_type not in convert_choices():
        raise ValidationFailed(f'mesh_type is one of {", ".join(convert_choices())}',
                               errors=[FieldError('mesh_type', 'not_a_choice', ', '.join(convert_choices()))])
    if manager is not None and not _is_manager(manager):
        raise ValidationFailed("manager is the window's mesh manager (in-process only); leave it out",
                               errors=[FieldError('manager', 'wrong_type', 'in-process only')])
    manager = manager if manager is not None else MeshManager()
    try:
        await manager.convertMesh(Path(path), MeshType[mesh_type.upper()])
    except Exception as exc:
        raise _failed(exc) from exc
    return {'path': str(path), 'mesh_type': mesh_type}


def _is_loader(value) -> bool:
    return value is not None and hasattr(value, 'loadMesh')


async def load(loader=None) -> dict:
    """``PolyMeshLoader().loadMesh()`` inside one store transaction (it rebuilds the
    regions and boundaries). ``loader``: in-process, the window's loader whose
    progress it shows."""
    _guard()
    if loader is not None and not _is_loader(loader):
        raise ValidationFailed('loader is the window\'s mesh loader (in-process only); leave it out',
                               errors=[FieldError('loader', 'wrong_type', 'in-process only')])
    from foamflow.coredb import coredb
    if loader is None:
        from foamflow.openfoam.polymesh.polymesh_loader import PolyMeshLoader
        loader = PolyMeshLoader()
    try:
        with coredb.CoreDB():
            await loader.loadMesh()
    except Exception as exc:
        raise _failed(exc) from exc
    return {'loaded': True}


def clear_partial() -> dict:
    """The window's ``_deleteMeshFilesAndData``: regions and monitors out of the
    store (one transaction), then the mesh files out of the case."""
    _guard()
    from foamflow.base.monitor.monitor import MonitorManager
    from foamflow.coredb import coredb
    from ..adapters import workflow
    try:
        db = coredb.CoreDB()
        with db:
            db.clearRegions()
            MonitorManager.clearMonitors()  # writes CoreDB via the same singleton transaction
        workflow.delete_mesh()
    except Exception as exc:
        raise _failed(exc) from exc
    return {'cleared': True}


def energy_on() -> dict:
    """After a mesh change: a multi-region mesh turns the energy model on
    (``ModelManager.energyModelOn``, one transaction). Single region: nothing.

    FF-0859 (owner decision 2026-12-02): v13 needs energy in a multi-region case and the
    mesh import before this step cannot roll back, so the step never refuses. It runs the
    save rules ``models.energy.save`` owns (the same functions, one code path) in report
    mode: a message new after the switch is returned in ``warnings``; Generate stays the
    hard backstop."""
    from foamflow.base.model.model import ModelManager
    from foamflow.coredb import coredb
    from foamflow.coredb.region_db import RegionDB
    from foamflow.commands import save_rules
    if not RegionDB.isMultiRegion():
        return {'multi_region': False, 'energy_on': False, 'warnings': []}
    owned = save_rules.rules_for_op('models.energy.save')
    try:
        with coredb.CoreDB() as db:
            before = {(r.id, m) for r, m in save_rules._judge(owned, db)}
            ModelManager.energyModelOn(db)
            after = [(r.id, m) for r, m in save_rules._judge(owned, db)]
    except Exception as exc:
        raise _failed(exc) from exc
    warnings = [{'rule': rid, 'message': m} for rid, m in dict.fromkeys(after) if (rid, m) not in before]
    return {'multi_region': True, 'energy_on': True, 'warnings': warnings}


# --------------------------------------------------------------------------- registration
_SRC = 'view.main_window.main_window.MainWindow.'
# the session's own codes for every step: validation_failed (unknown parameters) and no_case (needs a case)
_STEP_ERRORS = ('precondition_failed', 'execution_failed', 'validation_failed', 'no_case')


def operations() -> list:
    common = dict(family=FAMILY, result='object', reads=True, writes=True, transaction='layer')
    return [
        Operation('mesh.import.copy_folder', fn=copy_folder, long_running=True, errors=_STEP_ERRORS,
                  params=(Param('path', 'string', kind='path', description='the OpenFOAM case or constant folder'),),
                  description='step of the window\'s import (mesh.import.run): copy the folder\'s mesh into the '
                  'case (MeshManager.importMeshFiles). Result {check}: the FoamMesh hand-off check or null',
                  source=_SRC + '_importOpenFOAMFolder', **common),
        Operation('mesh.import.copy_polymeshes', fn=copy_polymeshes, long_running=True,
                  errors=_STEP_ERRORS,
                  params=(Param('meshes', 'array', kind='path',
                                schema={'type': 'array', 'items': {'type': 'object', 'properties': {
                                    'name': {'type': 'string'}, 'path': {'type': 'string', 'x-kind': 'path'}},
                                    'required': ['name', 'path']}},
                                description='[{name, path}]: one polyMesh folder per region'),),
                  description='step of the window\'s import (mesh.import.run): copy one polyMesh folder per '
                  'region into the case (MeshManager.importPolyMeshes). Result {regions}',
                  source=_SRC + '_importPolyMeshList', **common),
        Operation('mesh.import.fluent_single_zone', fn=fluent_single_zone, errors=_STEP_ERRORS,
                  params=(Param('cell_zone', 'string', description='the Fluent file\'s only cell zone'),),
                  description='step of the window\'s import (mesh.import.run): a Fluent file with one fluid cell '
                  'zone: write constant/cellZonesToRegions for that zone. Result {cell_zone}',
                  source=_SRC + '_importMeshFile', **common),
        Operation('mesh.import.convert', fn=convert, long_running=True, errors=_STEP_ERRORS,
                  params=(Param('path', 'string', kind='path', description='the mesh file to convert'),
                          Param('mesh_type', 'string', choices=convert_choices(),
                                description='its format: the OpenFOAM converter that reads it'),
                          Param('manager', 'any', required=False, default=None, nullable=True,
                                schema={'description': "in-process only: the window's mesh manager", 'x-in-process': True},
                                description="in-process only: the window's mesh manager (its Cancel stops the "
                                'converter); leave it out')),
                  description="step of the window's import (mesh.import.run): copy the mesh file into the case "
                  'and convert it with its OpenFOAM converter (MeshManager.convertMesh). Result {path, mesh_type}',
                  source=_SRC + '_importMeshFile', **common),
        Operation('mesh.import.load', fn=load, long_running=True, errors=_STEP_ERRORS, changes_mesh=True,
                  params=(Param('loader', 'any', required=False, default=None, nullable=True,
                                schema={'description': "in-process only: the window's mesh loader", 'x-in-process': True},
                                description='in-process only: the window\'s mesh loader (its progress is shown); '
                                'leave it out'),),
                  description='step of the window\'s import (mesh.import.run): load the case\'s mesh into the '
                  'store in one transaction (PolyMeshLoader.loadMesh: regions, boundaries). Result {loaded}',
                  source=_SRC + '_loadMesh', **common),
        Operation('mesh.import.clear_partial', fn=clear_partial, errors=_STEP_ERRORS + ('confirm_required',),
                  destructive=True, changes_mesh=True,
                  description='step of the window\'s import (mesh.import.run): an import that failed with no '
                  'earlier case to put back removes the regions, the monitors and the mesh files it left. '
                  'Result {cleared}', source=_SRC + '_deleteMeshFilesAndData', **common),
        Operation('mesh.multi_region.energy_on', fn=energy_on,
                  errors=('execution_failed', 'validation_failed', 'no_case'),
                  description='after a mesh change: a multi-region mesh turns the energy model on (what the window '
                  'does on every mesh load). Result {multi_region, energy_on, warnings}: warnings are the '
                  'models.energy.save rule texts the switch introduced (reported, never refused; FF-0859)',
                  source=_SRC + 'meshUpdated', **common),
    ]


OPERATION_IDS = ('mesh.import.copy_folder', 'mesh.import.copy_polymeshes', 'mesh.import.fluent_single_zone',
                 'mesh.import.convert', 'mesh.import.load', 'mesh.import.clear_partial', 'mesh.multi_region.energy_on')



# --------------------------------------------------------------------------- FF-0462
# The Fluent regions dialog's OK of the window's own import (one that mesh.import.run did not start,
# so no import waits on the host): constant/cellZonesToRegions is written by this step, after the
# dialog's rule (commands.mesh.importing.fluent_regions). A waiting import is finished by
# mesh.import.continue instead. Appended so no register-cited line moves (FF-H712).
def fluent_regions_write(cell_zones, regions) -> dict:
    """``importing.fluent_regions`` then ``CellZonesToRegions().setCellZoneRegions(...).write()``."""
    _guard()
    from . import importing
    if not isinstance(cell_zones, (list, tuple)):
        raise ValidationFailed('cell_zones must be the list of the Fluent file\'s cell zones',
                               errors=[FieldError('cell_zones', 'wrong_type',
                                                  "enter the Fluent file's cell zone names, in its order")])
    try:
        zones, out = importing.fluent_regions(cell_zones, regions)
    except importing.ImportInputError as ex:
        raise ValidationFailed(str(ex), errors=[FieldError(ex.field, ex.code, str(ex))], field=ex.field) from None
    try:
        importing.write_fluent_regions(zones, out)
    except Exception as exc:
        raise _failed(exc) from exc
    return {'regions': list(out)}


_operations_local_ff0462 = operations


def operations() -> list:
    from .import_ops import _FLUENT
    return _operations_local_ff0462() + [
        Operation('mesh.import.fluent_regions.write', fn=fluent_regions_write, family=FAMILY, result='object',
                  reads=True, writes=True, transaction='layer', errors=_STEP_ERRORS,
                  params=(Param('cell_zones', 'array', schema={'type': 'array', 'items': {'type': 'string'}},
                                description="the Fluent file's cell zones, in its order"),
                          Param('regions', 'array', schema=_FLUENT.schema,
                                description='the regions dialog\'s columns: [{name, phase, cell_zones}]')),
                  description="step of the window's import (mesh.import.run): the Fluent regions dialog's OK "
                  'writes constant/cellZonesToRegions (each zone in one region, region names checked as the '
                  'dialog checks them). Result {regions}',
                  source='view.main_window.fluent_regions_dialog.FluentRegionsDialog._accept'),
    ]


OPERATION_IDS = OPERATION_IDS + ('mesh.import.fluent_regions.write',)
