# -*- coding: utf-8 -*-
"""Operations of the family ``mesh``: the Mesh menu's Scale / Translate / Rotate,
Mesh > Info, the checkMesh quality dialog and the repair dialog (work package S5-4).

None of these writes the store: they act on the case folder (transformPoints,
checkMesh, the repair utilities and polyMesh.orig)."""
from __future__ import annotations

from ..errors import FieldError, NotFound, PreconditionFailed, ValidationFailed
from ..operations import Operation, Param
from . import check_mesh as cmp
from . import rules

FAMILY = 'mesh'

_KIND = Param('kind', 'string', choices=rules.TRANSFORM_KINDS, description='scale, translate or rotate')
_VALUES = Param('values', 'object', description="scale / translate: {'x', 'y', 'z'}; rotate: {'origin': "
                "[x, y, z], 'axis': [x, y, z], 'angle': degrees}. Numbers or their text")
_QUALITY = (
    Param('non_orth', 'number', required=False, default=cmp.DEFAULT_NON_ORTH,
          description='-nonOrthThreshold in degrees, 1 to 180'),
    Param('skew', 'number', required=False, default=cmp.DEFAULT_SKEW, description='-skewThreshold, 0.1 to 100'),
    Param('write_surfaces', 'boolean', required=False, default=False,
          description='write the failing faces and cells as surfaces (-writeSurfaces)'),
    Param('region', 'string', required=False, default='',
          description="the region of a multi-region case ('' = the first region; single region: '')"),
)
_REQUEST = Param('request', 'object', description="{'utility': key or program (mesh.repair.utilities), "
                 "'args': option text, 'new_time': bool (-noOverwrite), 'backup': bool, 'recheck': bool, "
                 "'existing_backup': 'refuse'|'replace'|'numbered', 'region': str}; keys not given take the "
                 "dialog's defaults")
_REGION = Param('region', 'string', required=False, default='', description="mesh region; '' for a single region")

_RESULT_ROWS = {'type': 'array', 'items': {'type': 'array', 'items': {'type': 'string'}}}
_CHECK_RESULT = {'type': ['object', 'null'], 'properties': {
    'cells': {'type': 'integer'}, 'faces': {'type': 'integer'}, 'points': {'type': 'integer'},
    'patches': {'type': 'integer'}, 'regions': {'type': 'integer'},
    'topology_regions': {'type': ['integer', 'null']}, 'is_2d': {'type': ['boolean', 'null']},
    'bbox': {'type': 'string'}, 'mesh_ok': {'type': 'boolean'}, 'failed_checks': {'type': 'integer'},
    'quality': {'type': 'string', 'enum': ['ok', 'warn', 'failed', 'unknown']},
    'summary': {'type': 'string'}, 'returncode': {'type': ['integer', 'null']},
    'run_failed': {'type': 'boolean'}, 'written_sets': {'type': 'array', 'items': {'type': 'string'}},
    'rows': _RESULT_ROWS}}


def _case():
    from foamflow.openfoam.file_system import FileSystem
    return FileSystem.caseRoot()


def _refuse(problems, message=None):
    errors = [FieldError(k, code, text) for k, code, text in problems]
    raise ValidationFailed(message or problems[0][2], errors=errors, field=problems[0][0])


# --------------------------------------------------------------------------- transform

def _transformation(kind, values):
    try:
        return rules.transformation(kind, values)
    except rules.TransformInputError as ex:
        raise ValidationFailed(str(ex), errors=[FieldError('values', 'schema_refused', str(ex), cause=ex)],
                               field='values', cause=ex) from ex


def transform_check(kind: str, values: dict) -> dict:
    return {'kind': kind, 'transformation': _transformation(kind, values)}


def _need_mesh():
    from foamflow.coredb import coredb
    regions = list(coredb.CoreDB().getRegions())
    if not regions:
        raise PreconditionFailed('Scale, Translate and Rotate need a loaded mesh.', reason='no_mesh')
    return regions


def transform_plan(kind: str, values: dict) -> dict:
    from foamflow.openfoam import parallel
    regions = _need_mesh()
    text = _transformation(kind, values)
    return {'kind': kind, 'transformation': text, 'regions': regions,
            'commands': rules.transform_plan(text, _case(), regions, parallel.getNP()),
            'removes_results': True, 'message': rules.CONFIRM_TEXT}


def _delete_results():
    from .. import run_state
    facade = run_state.facade()
    if facade is not None and getattr(facade, 'case_manager', None) is not None:
        return facade.case_manager.deleteCalculationResults
    from foamflow.case_manager import CaseManager
    return CaseManager().deleteCalculationResults


async def _apply(kind, text):
    outcome = await rules.apply_transform(text, _delete_results())
    return {'kind': kind, 'transformation': text, 'ok': outcome.ok, 'cancelled': outcome.cancelled,
            'message': outcome.message, 'note': rules.STORED_POINTS_NOTE.strip() if outcome.ok else ''}


def transform_apply(kind: str, values: dict):
    _need_mesh()
    return _apply(kind, _transformation(kind, values))


# --------------------------------------------------------------------------- info

def info_get() -> dict:
    case = _case()
    regions = cmp.listMeshRegions(case)
    # FF-1114l: a region's mesh is constant/<region>/polyMesh (the case root and the region, not
    # constant/<region> as a case root, which read constant/<region>/constant/polyMesh and gave {})
    summaries = {r: cmp.readPolyMeshSummary(case, r) for r in regions} if regions \
        else {'': cmp.readPolyMeshSummary(case)}
    last = cmp.lastResult()
    return {'regions': summaries, 'last_check': rules.check_result_dict(last)}


# --------------------------------------------------------------------------- quality

def quality_regions() -> dict:
    return {'regions': cmp.listMeshRegions(_case())}


def _quality_values(non_orth, skew, write_surfaces, region):
    case = _case()
    regions = cmp.listMeshRegions(case)
    values = {'non_orth': non_orth, 'skew': skew, 'write_surfaces': write_surfaces, 'region': region}
    if not region and regions:
        values['region'] = regions[0]          # the dialog's region chooser starts on the first region
    problems = rules.quality_problems(values, regions)
    if problems:
        _refuse(problems)
    return case, values


def quality_argv(non_orth=cmp.DEFAULT_NON_ORTH, skew=cmp.DEFAULT_SKEW, write_surfaces=False, region='') -> dict:
    case, values = _quality_values(non_orth, skew, write_surfaces, region)
    return {'argv': rules.quality_argv(case, values), 'values': values}


async def run_quality(case, values, runner=None, console=None):
    """The quality dialog's run without the dialog: run, parse, publish to the mesh strip."""
    from foamflow.services import mesh_repair as mr
    argv = rules.quality_argv(case, values)
    text, rc = await rules.run_check(case, argv, runner or mr.defaultRunner, console or (lambda t: None))
    res = cmp.parseCheckMesh(text, values['non_orth'], values['skew'])
    res.returncode = rc
    cmp.publishResult(res)
    return dict(rules.check_result_dict(res), argv=argv, log=text)


def quality_check(non_orth=cmp.DEFAULT_NON_ORTH, skew=cmp.DEFAULT_SKEW, write_surfaces=False, region=''):
    case, values = _quality_values(non_orth, skew, write_surfaces, region)
    return run_quality(case, values)


def quality_last() -> dict:
    return {'result': rules.check_result_dict(cmp.lastResult())}


def quality_export(path: str) -> dict:
    res = cmp.lastResult()
    if res is None:
        raise PreconditionFailed('there is no checkMesh result to export: run mesh.quality.check first',
                                 reason='no_result')
    if not res.rows:
        raise PreconditionFailed('the last checkMesh result has no rows to export', reason='no_rows')
    return {'path': str(path), 'csv': cmp.tableToCsv(res.rows, path)}


# --------------------------------------------------------------------------- repair

def repair_utilities() -> dict:
    return {'utilities': rules.utilities()}


def _repair_request(request):
    case = _case()
    regions = cmp.listMeshRegions(case)
    values = rules.normalise_repair(request)
    problems = rules.repair_problems(values, regions)
    if problems:
        _refuse(problems)
    return case, values, rules.repair_request(case, values)


def repair_plan(request: dict) -> dict:
    from foamflow.services import mesh_repair as mr
    case, values, req = _repair_request(request)
    return {'values': values, 'argv': [str(a) for a in req.argv()], 'preview': req.preview(),
            'needs_backup': req.needsBackup(), 'backup_exists': mr.backupDir(case, req.region).exists(),
            'required_dicts': [str(d) for d in mr.requiredDicts(req.program, req.args)]}


async def _repair(case, req):
    return rules.repair_result_dict(await rules.run_repair(req), case)


def repair_run(request: dict):
    case, _values, req = _repair_request(request)
    return _repair(case, req)


def repair_backup(region: str = '') -> dict:
    from foamflow.services import mesh_repair as mr
    case = _case()
    regions = cmp.listMeshRegions(case)
    if region and region not in regions:
        raise NotFound(f'no mesh region {region!r}', reason='unknown_region', regions=regions)
    path = mr.backupDir(case, region)
    from pathlib import Path
    return {'region': region, 'exists': path.is_dir(), 'path': Path(path).relative_to(case).as_posix()}


def repair_restore(region: str = '') -> dict:
    from foamflow.services import mesh_repair as mr
    repair_backup(region)
    try:
        return {'region': region, 'message': rules.restore_backup(_case(), region)}
    except mr.MeshRepairError as e:
        raise PreconditionFailed(str(e), reason='no_backup', cause=e) from e


def operations() -> list:
    q = dict(result='object', errors=('validation_failed',))
    return [
        Operation('mesh.transform.check', FAMILY, transform_check, (_KIND, _VALUES), needs_case=False, **q,
                  description='the transformPoints transformation of Scale / Translate / Rotate values, or '
                  'the sentence that refuses them', source='mesh.mesh_transform.buildTransformation'),
        Operation('mesh.transform.plan', FAMILY, transform_plan, (_KIND, _VALUES), result='object',
                  errors=('validation_failed', 'precondition_failed', 'no_case'), reads=True,
                  description='plan of mesh.transform.apply: the transformPoints runs, the regions and the '
                  'calculation results it removes', source='mesh.mesh_transform.commandPlan'),
        Operation('mesh.transform.apply', FAMILY, transform_apply, (_KIND, _VALUES), result='object',
                  errors=('validation_failed', 'precondition_failed', 'busy', 'confirm_required', 'no_case'), reads=True, destructive=True,
                  plan_op='mesh.transform.plan', refused_while_solver_runs=True, long_running=True,
                  transaction='layer', changes_mesh=True,
                  writes=True, description='scale, translate or rotate the mesh points with transformPoints, then delete '
                  'the calculation results; a failed or cancelled run puts the points back (ok false, message)',
                  source='mesh.mesh_transform.transformMesh'),
        Operation('mesh.info.get', FAMILY, info_get, (), errors=('no_case', 'validation_failed'), result='object', reads=True,
                  description='cells, faces, points, patches and 2D flag of each region from the polyMesh '
                  'headers, and the last checkMesh result (bounding box, volumes in its rows)',
                  source='check_mesh.readPolyMeshSummary'),
        Operation('mesh.quality.regions', FAMILY, quality_regions, (), errors=('no_case', 'validation_failed'), result='object',
                  description='the regions the quality check and the repair can name'),
        Operation('mesh.quality.argv', FAMILY, quality_argv, _QUALITY, **dict(q, errors=('validation_failed', 'no_case')),
                  description='the exact checkMesh command line of these settings'),
        Operation('mesh.quality.check', FAMILY, quality_check, _QUALITY, result='object',
                  errors=('validation_failed', 'no_case'), long_running=True, transaction='none',
                  description='run checkMesh in the Solver Environment, parse the table (one row per check '
                  'with ok / warn / failed) and publish it to the mesh strip',
                  source='view.main_window.menu.mesh.mesh_quality_dialog.MeshQualityDialog.runNow'),
        Operation('mesh.quality.last', FAMILY, quality_last, (), errors=('validation_failed',), result='object', needs_case=False,
                  description='the last checkMesh result (the mesh strip quality chip); null when none'),
        Operation('mesh.quality.export', FAMILY, quality_export,
                  (Param('path', 'string', kind='path_out', description='the CSV file to write'),),
                  result='object', errors=('precondition_failed', 'validation_failed'), needs_case=False, writes=True, transaction='none',
                  description='write the table of the last checkMesh result as CSV '
                  '(group, check, value, limit, status)', source='check_mesh.tableToCsv'),
        Operation('mesh.repair.utilities', FAMILY, repair_utilities, (), errors=('validation_failed',), result='object', needs_case=False,
                  description='the OpenFOAM 13 repair utilities the repair dialog offers'),
        Operation('mesh.repair.plan', FAMILY, repair_plan, (_REQUEST,), result='object',
                  errors=('validation_failed', 'no_case'),
                  description='plan of mesh.repair.run: the exact commands (backup copy, utility, checkMesh)'),
        Operation('mesh.repair.run', FAMILY, repair_run, (_REQUEST,), result='object',
                  errors=('validation_failed', 'busy', 'confirm_required', 'no_case'), destructive=True, plan_op='mesh.repair.plan',
                  refused_while_solver_runs=True, long_running=True, transaction='none', changes_mesh=True,
                  writes=True, description='back constant/polyMesh up, run the utility and check the mesh before and '
                  'after; a refused or failed run (mesh put back) is in the result (ok, status, message)',
                  source='services.mesh_repair.runRepair'),
        Operation('mesh.repair.backup', FAMILY, repair_backup, (_REGION,), result='object',
                  errors=('not_found', 'no_case', 'validation_failed'), description='plan of mesh.repair.restore: whether polyMesh.orig exists'),
        Operation('mesh.repair.restore', FAMILY, repair_restore, (_REGION,), result='object',
                  errors=('not_found', 'precondition_failed', 'busy', 'confirm_required', 'no_case', 'validation_failed'), destructive=True, plan_op='mesh.repair.backup',
                  refused_while_solver_runs=True, transaction='none', changes_mesh=True,
                  writes=True, description='replace constant/polyMesh with polyMesh.orig (the backup is kept)',
                  source='services.mesh_repair.restoreBackup'),
    ]

# Control names: the repair dialog's ``shell.meshRepairWhere`` combo (write into
# the mesh folder / a new time folder) is ``request.new_time`` (-noOverwrite).


# --------------------------------------------------------------------------- #
# R-MW (one code path, 2026-11-18): Mesh > Repair's Run calls mesh.repair.run.
# The dialog's runner and Console and the RepairResult it shows pass through a
# seam (ContextVars for the one call), not API parameters: an API call keeps the
# default runner, no Console and the result dict. EOF override; no line above moves.
# --------------------------------------------------------------------------- #
import contextlib as _contextlib  # noqa: E402
import contextvars as _contextvars  # noqa: E402

_REPAIR_RUNNER = _contextvars.ContextVar('mesh_repair_runner', default=None)
_REPAIR_CONSOLE = _contextvars.ContextVar('mesh_repair_console', default=None)
_REPAIR_SINK = _contextvars.ContextVar('mesh_repair_sink', default=None)


@_contextlib.contextmanager
def repair_window_seam(runner=None, console=None, sink=None):
    """For one mesh.repair.run call: the runner, the Console and a list that receives the
    RepairResult object (the window shows its rows and emits it)."""
    tokens = [(_REPAIR_RUNNER, _REPAIR_RUNNER.set(runner)), (_REPAIR_CONSOLE, _REPAIR_CONSOLE.set(console)),
              (_REPAIR_SINK, _REPAIR_SINK.set(sink))]
    try:
        yield
    finally:
        for var, token in reversed(tokens):
            var.reset(token)


async def _repair_seamed(case, req):
    res = await rules.run_repair(req, _REPAIR_RUNNER.get(), _REPAIR_CONSOLE.get())
    sink = _REPAIR_SINK.get()
    if sink is not None:
        sink.append(res)
    return rules.repair_result_dict(res, case)


_repairLocal = _repair
_repair = _repair_seamed


# --------------------------------------------------------------------------- #
# R-MW (one code path, 2026-11-18): the main window's Scale / Translate / Rotate call
# mesh.transform.apply. The window's progress dialog (its text and its Cancel button,
# which stops transformPoints and puts the points back) reaches the transformation
# through a seam for that one call, not an API parameter. EOF override; no line above moves.
# --------------------------------------------------------------------------- #
_TRANSFORM_PROGRESS = _contextvars.ContextVar('mesh_transform_progress', default=None)


@_contextlib.contextmanager
def transform_window_seam(progress=None):
    """For one mesh.transform.apply call: the window's progress dialog (``cancelClicked``,
    ``hideCancelButton``), as mesh_transform.transformMesh takes it."""
    token = _TRANSFORM_PROGRESS.set(progress)
    try:
        yield
    finally:
        _TRANSFORM_PROGRESS.reset(token)


async def _apply_seamed(kind, text):
    outcome = await rules.apply_transform(text, _delete_results(), progress=_TRANSFORM_PROGRESS.get())
    return {'kind': kind, 'transformation': text, 'ok': outcome.ok, 'cancelled': outcome.cancelled,
            'message': outcome.message, 'note': rules.STORED_POINTS_NOTE.strip() if outcome.ok else ''}


_applyLocal = _apply
_apply = _apply_seamed


# --------------------------------------------------------------------------- #
# FF-0499 (owner's answer, 2026-11-20): mesh.repair.run writes the utility's output
# to the app Console when no Console is given through the window seam, as
# mesh_interfaces.baffles.create does (foamflow.mesh.mesh_change._console: the
# MainWindow's appendConsole; nothing when no window is open). The window's Repair
# dialog keeps its own Console through repair_window_seam. EOF override; no line above moves.
# --------------------------------------------------------------------------- #
def app_console(text) -> None:
    """One output line to the app Console (nothing when no window is open)."""
    from foamflow.mesh.mesh_change import _console
    _console(text)


async def _repair_to_console(case, req):
    if _REPAIR_CONSOLE.get() is not None:
        return await _repair_to_console.__wrapped__(case, req)
    token = _REPAIR_CONSOLE.set(app_console)
    try:
        return await _repair_to_console.__wrapped__(case, req)
    finally:
        _REPAIR_CONSOLE.reset(token)


_repair_to_console.__wrapped__ = _repair
_repair = _repair_to_console
