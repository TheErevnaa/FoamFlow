# -*- coding: utf-8 -*-
"""Rules of the family ``mesh`` as functions of plain dicts (no widget).

The Mesh menu dialogs, the checkMesh quality dialog and the repair dialog build
the same dicts (their ``values()``) and call these functions; the operations of
``ops.py`` call them with the caller's dict.

Transform values (the texts of the Scale / Translate / Rotate dialogs; numbers
are accepted and read as their text):

    scale     {'x', 'y', 'z'}                     factors
    translate {'x', 'y', 'z'}                     offsets
    rotate    {'origin': [x, y, z], 'axis': [x, y, z], 'angle': degrees}

Quality values: ``non_orth`` (degrees), ``skew``, ``write_surfaces``, ``region``.

Repair values: ``utility`` (key or program), ``args`` (one text, split as a
shell line), ``new_time`` (``-noOverwrite``), ``backup``, ``recheck``,
``existing_backup`` (refuse / replace / numbered), ``region``.
"""
from __future__ import annotations

import inspect
import shlex

from foamflow.mesh.mesh_transform import TransformInputError  # noqa: F401 (re-exported for the window)

from . import check_mesh as cmp

TRANSFORM_KINDS = ('scale', 'translate', 'rotate')
TRANSFORM_KEYS = {'scale': ('x', 'y', 'z'), 'translate': ('x', 'y', 'z'), 'rotate': ('origin', 'axis', 'angle')}

CONFIRM_TEXT = ('This action will transform the points of the current mesh and delete the calculation data.\n'
                'It cannot be recovered.')
STORED_POINTS_NOTE = ('\n\nPoints stored in the project (monitor points, probe locations, seed points) are not '
                      'moved with the mesh. Check them.')

# The spin box ranges of the quality dialog.
NON_ORTH_RANGE = (1.0, 180.0)
SKEW_RANGE = (0.1, 100.0)
QUALITY_DEFAULTS = {'non_orth': cmp.DEFAULT_NON_ORTH, 'skew': cmp.DEFAULT_SKEW, 'write_surfaces': False,
                    'region': ''}

REPAIR_DEFAULTS = {'utility': 'collapse', 'args': '', 'new_time': False, 'backup': True, 'recheck': True,
                   'existing_backup': 'refuse', 'region': ''}
# FA-RP4-4: zipUpMesh and flattenMesh take no -noOverwrite in OpenFOAM 13.
NO_NEW_TIME = frozenset({'zipUpMesh', 'flattenMesh'})


def _text(v) -> str:
    return '' if v is None else str(v)


def _three(v):
    """A vector as texts; anything but a list reads as three empty texts."""
    return tuple(_text(c) for c in v) if isinstance(v, (list, tuple)) else ('', '', '')


# --------------------------------------------------------------------------- transform

def transform_data(kind: str, values: dict):
    """The tuple the dialog's ``data()`` gives, from a values dict."""
    values = values or {}
    if kind in ('scale', 'translate'):
        return tuple(_text(values.get(k, '')) for k in ('x', 'y', 'z'))
    if kind == 'rotate':
        return _three(values.get('origin')), _three(values.get('axis')), _text(values.get('angle', ''))
    raise ValueError(f'unknown mesh transformation {kind!r}')


def transformation(kind: str, values: dict) -> str:
    """The transformPoints transformation string; raises ``TransformInputError``
    with the sentence the dialog's caller shows."""
    from foamflow.mesh import mesh_transform as mt
    return mt.buildTransformation(kind, transform_data(kind, values))


async def apply_transform(transformation_text, delete_results, progress=None, runner=None, **context):
    """Transform the mesh points, then delete the old results (``mesh_transform.transformMesh``)."""
    from foamflow.mesh import mesh_transform as mt
    return await mt.transformMesh(transformation_text, delete_results, runner=runner, progress=progress, **context)


def transform_plan(transformation_text: str, case_root, regions, np) -> list:
    from foamflow.mesh import mesh_transform as mt
    return [{'args': [str(a) for a in args], 'parallel': bool(par)}
            for args, par in mt.commandPlan(transformation_text, case_root, regions, np)]


# --------------------------------------------------------------------------- quality

def quality_argv(case, values: dict) -> list:
    """The checkMesh argv of the quality dialog (``check_mesh.buildCheckMeshArgs``)."""
    v = dict(QUALITY_DEFAULTS, **(values or {}))
    region = v.get('region') or None
    return cmp.buildCheckMeshArgs(case, nonOrth=v['non_orth'], skew=v['skew'],
                                  writeSurfaces=bool(v['write_surfaces']),
                                  allRegions=region == cmp.ALL_REGIONS,
                                  region=None if region == cmp.ALL_REGIONS else region)


def quality_problems(values: dict, regions) -> list:
    """[(key, code, sentence)] that refuse a quality values dict."""
    out = []
    for key, (lo, hi) in (('non_orth', NON_ORTH_RANGE), ('skew', SKEW_RANGE)):
        if key not in values:
            continue
        v = values[key]
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            out.append((key, 'not_a_number', f'{key} must be a number'))
        elif not lo <= float(v) <= hi:
            out.append((key, 'out_of_range', f'{key} must be between {lo:g} and {hi:g}'))
    region = values.get('region') or ''
    if region and region not in regions:
        out.append(('region', 'not_a_choice', f'no mesh region {region!r}; the regions are {list(regions)}'))
    if not region and regions and 'region' in values:
        out.append(('region', 'empty', 'a multi-region case checks one region: name it'))
    return out


async def run_check(case, argv, runner, emit):
    """Run checkMesh with ``runner(argv, cwd, onOutput)``: emits the command line and each
    output line. Returns (the output text, the exit code)."""
    buf = []

    def collect(t):
        buf.append(t)
        emit(t)
    collect('> ' + ' '.join(argv))
    r = runner(argv, case, collect)
    if inspect.isawaitable(r):
        r = await r
    return '\n'.join(buf), r


def check_result_dict(res) -> dict:
    if res is None:
        return None
    return {'cells': res.cells, 'faces': res.faces, 'points': res.points, 'patches': res.patches,
            'regions': res.regions, 'topology_regions': res.topologyRegions, 'is_2d': res.is2D,
            'bbox': res.bbox, 'mesh_ok': res.meshOk, 'failed_checks': res.failedChecks,
            'quality': res.quality, 'summary': res.summaryText(), 'returncode': res.returncode,
            'run_failed': res.runFailed, 'written_sets': list(res.writtenSets),
            'rows': [r.asList() for r in res.rows]}


# --------------------------------------------------------------------------- repair

def repair_request(case, values: dict):
    """The ``RepairRequest`` of a repair values dict (the dialog's ``request()``).
    Raises ``KeyError`` for an unknown utility and ``ValueError`` for options
    that cannot be split (an unfinished quote)."""
    from foamflow.services import mesh_repair as mr
    v = dict(REPAIR_DEFAULTS, **(values or {}))
    return mr.RepairRequest(
        case=case, program=mr.utility(v['utility']).program, args=tuple(shlex.split(_text(v['args']))),
        noOverwrite=bool(v['new_time']), backup=bool(v['backup']), recheck=bool(v['recheck']),
        existingBackup=v['existing_backup'], region=v['region'] or '')


def normalise_repair(values: dict) -> dict:
    """What the dialog's widgets do on their own: replacing constant/polyMesh always
    takes the backup."""
    v = dict(REPAIR_DEFAULTS, **(values or {}))
    if not v['new_time']:
        v['backup'] = True
    return v


def repair_problems(values: dict, regions) -> list:
    """[(key, code, sentence)] that refuse a repair values dict (what the dialog does not offer)."""
    from foamflow.services import mesh_repair as mr
    v = dict(REPAIR_DEFAULTS, **(values or {}))
    out = []
    try:
        program = mr.utility(v['utility']).program
    except KeyError:
        return [('utility', 'not_a_choice', f'unknown repair utility {v["utility"]!r}; the utilities are '
                 f'{[u.key for u in mr.UTILITIES]}')]
    if v['existing_backup'] not in (mr.EXISTING_REFUSE, mr.EXISTING_REPLACE, mr.EXISTING_NUMBERED):
        out.append(('existing_backup', 'not_a_choice', 'existing_backup is one of refuse, replace, numbered'))
    if v['new_time'] and program in NO_NEW_TIME:
        out.append(('new_time', 'not_applicable', f'{program} has no -noOverwrite: it replaces constant/polyMesh'))
    region = v['region'] or ''
    if region and region not in regions:
        out.append(('region', 'not_a_choice', f'no mesh region {region!r}; the regions are {list(regions)}'))
    if region and program in mr.NO_REGION_OPTION:
        out.append(('utility', 'not_applicable', f'{program} has no -region option'))
    if not region and regions:
        out.append(('region', 'empty', 'a multi-region case repairs one region: name it'))
    try:
        shlex.split(_text(v['args']))
    except ValueError as e:
        out.append(('args', 'schema_refused',
                    'The options cannot be read yet (%s). Close the quote to run.' % e))
    return out


def repair_result_dict(res, case=None) -> dict:
    from pathlib import Path
    backup = None
    if res.backupPath is not None:
        backup = str(res.backupPath)
        if case is not None:
            try:
                backup = Path(res.backupPath).relative_to(case).as_posix()
            except ValueError:
                pass
    return {'ok': res.ok, 'status': res.status, 'message': res.message, 'returncode': res.returncode,
            'argv': [str(a) for a in res.argv], 'backup': backup, 'restored': res.restored,
            'before': dict(res.before), 'after': dict(res.after), 'rows': [list(r) for r in res.rows],
            'log': res.log}


async def run_repair(request, runner=None, console=None):
    from foamflow.services import mesh_repair as mr
    return await mr.runRepair(request, runner, console)


def restore_backup(case, region: str = '') -> str:
    """Put polyMesh.orig back; returns the sentence the dialog shows. Raises
    ``MeshRepairError`` (its sentence) when it cannot."""
    from foamflow.services import mesh_repair as mr
    mr.restoreBackup(case, region=region or '')
    return 'constant/polyMesh was restored from polyMesh.orig.'


def utilities() -> list:
    from foamflow.services import mesh_repair as mr
    return [{'key': u.key, 'program': u.program, 'title': u.title, 'when': u.when, 'options': list(u.options),
             'suggested_for': list(u.suggestedFor), 'region_option': u.program not in mr.NO_REGION_OPTION,
             'new_time_option': u.program not in NO_NEW_TIME} for u in mr.UTILITIES]
