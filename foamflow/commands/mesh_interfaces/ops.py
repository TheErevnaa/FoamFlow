# -*- coding: utf-8 -*-
"""Operations of the family ``mesh_interfaces``: the createBaffles workflow of a
region (the Mesh Interfaces part of the Multi-Region Coupling page)."""
from __future__ import annotations

from ..errors import FieldError, NotFound, PreconditionFailed, ValidationFailed
from ..operations import Operation, Param
from . import rules

FAMILY = 'mesh_interfaces'
_REGION = Param('region', 'string', required=False, default='',
                description="mesh region; '' for a single-region case")


def _regions() -> list:
    from foamflow.coredb import coredb
    return list(coredb.CoreDB().getRegions())


def _check_region(region: str):
    regions = _regions()
    if region not in regions:
        raise NotFound(f'no mesh region {region!r}', reason='unknown_region', regions=regions)


def stored(region: str):
    """The region's stored workflow (a default one when the region has none)."""
    from foamflow.base.mesh_interfaces.baffle_interface import BaffleWorkflow
    from foamflow.coredb.region_db import RegionDB
    return RegionDB.getBaffleWorkflow(region) or BaffleWorkflow()


def write_workflow(db, region: str, workflow):
    """Write a ``BaffleWorkflow`` (``RegionDB.setBaffleWorkflow``: an unchanged or
    untouched workflow is not written). A document refusal is ``ValidationFailed``
    whose ``cause`` is the ``ValueError`` with the sentence the page shows."""
    from foamflow.coredb.region_db import RegionDB
    try:
        RegionDB.setBaffleWorkflow(db, region, workflow)
    except ValueError as e:
        raise ValidationFailed(str(e), errors=[FieldError('workflow', 'schema_refused', str(e), cause=e)],
                               cause=e) from e


def baffles_get(region: str = '') -> dict:
    _check_region(region)
    return {'region': region, 'workflow': rules.workflow_to_dict(stored(region))}


def baffles_schema() -> dict:
    return rules.workflow_schema()


def baffles_set(workflow: dict, region: str = '') -> dict:
    _check_region(region)
    from foamflow.coredb import coredb
    wf = rules.workflow_from_dict(workflow, stored(region))
    write_workflow(coredb.CoreDB(), region, wf)
    return {'region': region, 'workflow': rules.workflow_to_dict(wf)}


def baffles_check(baffle: dict) -> dict:
    """Plan of a baffle: the sentences that refuse it (the baffle dialog's OK)."""
    problems = rules.baffle_problems(rules.baffle_from_dict(baffle))
    return {'problems': problems, 'ok': not problems}


def baffles_validate(region: str = '') -> dict:
    """Plan of ``mesh_interfaces.baffles.create``: the stored workflow's problems."""
    _check_region(region)
    from foamflow.services import create_baffles
    wf = stored(region)
    return {'problems': list(wf.validate()), 'patches': [list(p) for p in create_baffles.createdPatches(wf)],
            'enabled': wf.enabled}


async def create_now(region: str, runner=None, console=None):
    """Run createBaffles on the region's mesh with its stored workflow: refuse a
    baffle the dialog would refuse (``PreconditionFailed`` reason ``invalid_baffle``
    with the first sentence), write createBafflesDict, back the polyMesh up, run,
    and register the new patches (``services.create_baffles.run``). Returns the
    service's ``BaffleResult``; a refused or failed run is in the result."""
    from foamflow.coredb.region_db import RegionDB
    from foamflow.openfoam.file_system import FileSystem
    from foamflow.openfoam.system.create_baffles_dict import CreateBafflesDict
    from foamflow.services import create_baffles
    workflow = RegionDB.getBaffleWorkflow(region)
    errors = [e for b in (workflow.baffles if workflow else ()) for e in b.validate()]
    if errors:
        raise PreconditionFailed(errors[0], reason='invalid_baffle', problems=errors)
    if workflow is not None and workflow.enabled and create_baffles.createdPatches(workflow):
        CreateBafflesDict(region).build().write()
    return await create_baffles.run(FileSystem.caseRoot(), region, workflow, runner, console)


def result_json(res) -> dict:
    return {'ok': res.ok, 'status': res.status, 'message': res.message, 'returncode': res.returncode,
            'argv': [str(a) for a in res.argv], 'backup': str(res.backupPath) if res.backupPath else None,
            'restored': res.restored, 'added': list(res.added), 'log': res.log}


async def _create(region: str = ''):
    return result_json(await create_now(region))


def baffles_create(region: str = ''):
    _check_region(region)
    return _create(region)


def operations() -> list:
    return [
        Operation('mesh_interfaces.baffles.get', FAMILY, baffles_get, (_REGION,), result='object',
                  errors=('not_found', 'no_case', 'validation_failed'), description='the createBaffles workflow of a region as a plain dict',
                  source='coredb.region_db.RegionDB.getBaffleWorkflow'),
        Operation('mesh_interfaces.baffles.schema', FAMILY, baffles_schema, (), errors=('validation_failed',), result='object',
                  needs_case=False, description='keys, types, choices and defaults of the workflow dict'),
        Operation('mesh_interfaces.baffles.check', FAMILY, baffles_check,
                  (Param('baffle', 'object', description='one baffle as a plain dict (keys of '
                         'mesh_interfaces.baffles.schema baffles.items); keys not given take the defaults'),),
                  result='object', errors=('validation_failed',), needs_case=False,
                  description="the sentences that refuse a baffle (the baffle dialog's OK)",
                  source='base.mesh_interfaces.baffle_interface.BaffleInterface.validate'),
        Operation('mesh_interfaces.baffles.set', FAMILY, baffles_set,
                  (Param('workflow', 'object', description='enabled, internalFacesOnly, updateFields (booleans) '
                         'and baffles (list of baffle dicts; replaces the list). Keys not given stay'),
                   _REGION),
                  result='object', errors=('validation_failed', 'not_found', 'persistence_failed', 'no_case'),
                  reads=True, writes=True, transaction='command',
                  description='set the createBaffles workflow of a region; an unchanged or untouched '
                  'workflow writes nothing', source='coredb.region_db.RegionDB.setBaffleWorkflow'),
        Operation('mesh_interfaces.baffles.validate', FAMILY, baffles_validate, (_REGION,), result='object',
                  errors=('not_found', 'no_case', 'validation_failed'),
                  description='plan of mesh_interfaces.baffles.create: the problems of the stored workflow '
                  'and the patch pairs it creates'),
        Operation('mesh_interfaces.baffles.create', FAMILY, baffles_create, (_REGION,), result='object',
                  errors=('not_found', 'precondition_failed', 'no_case', 'validation_failed'), writes=True, long_running=True,
                  transaction='layer', plan_op='mesh_interfaces.baffles.validate',
                  description='write createBafflesDict, back the polyMesh up, run createBaffles -overwrite '
                  'with the stored workflow and register the new patches; a refused or failed run '
                  '(polyMesh restored) is in the result (ok, status, message)',
                  source='services.create_baffles.run'),
    ]


# --------------------------------------------------------------------------- #
# R-SOL (owner's answer, 2026-11-18): mesh_interfaces.baffles.create always sends
# createBaffles' output to the app Console (foamflow.mesh.mesh_change._console:
# the MainWindow's appendConsole, the sink the window's Create Baffles Now used;
# nothing when no window is open), and its result carries the output (``log``).
# The window's Create Baffles Now calls this operation. The runner is a test
# seam (runner_seam), not an API parameter. EOF override; no line above moves.
# --------------------------------------------------------------------------- #
import contextlib as _contextlib  # noqa: E402
import contextvars as _contextvars  # noqa: E402

_BAFFLE_RUNNER = _contextvars.ContextVar('mesh_interfaces_baffle_runner', default=None)


@_contextlib.contextmanager
def runner_seam(runner):
    """Test seam: createBaffles runs through ``runner(argv, cwd, onOutput)`` for the
    mesh_interfaces.baffles.create calls made inside (None: the Solver Environment)."""
    token = _BAFFLE_RUNNER.set(runner)
    try:
        yield
    finally:
        _BAFFLE_RUNNER.reset(token)


def app_console(text) -> None:
    """One output line to the app Console."""
    from foamflow.mesh.mesh_change import _console
    _console(text)


async def _create_to_console(region: str = ''):
    return result_json(await create_now(region, _BAFFLE_RUNNER.get(), app_console))


_createLocal = _create
_create = _create_to_console
