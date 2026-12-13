# -*- coding: utf-8 -*-
"""Operations of the family ``app_settings`` (work package S5-6 part B).

They read and write the application settings file (AppSettings), never the
project store: no case is needed and none is touched."""
from __future__ import annotations

import asyncio

from ..errors import FieldError, ValidationFailed
from ..operations import Operation, Param
from . import rules

FAMILY = 'app_settings'

_ENV_PROPS = {
    'backend': {'type': 'string', 'enum': list(rules.BACKENDS)},
    'exec_mode': {'type': 'string', 'enum': list(rules.EXEC_MODES)},
    'wsl_mode': {'type': 'string', 'enum': list(rules.WSL_MODES)},
    'wsl_distro': {'type': 'string'}, 'wsl_user': {'type': 'string'}, 'bashrc': {'type': 'string'},
    'install_path': {'type': 'string'}, 'container_image': {'type': 'string'},
    'container_engine': {'type': 'string', 'enum': list(rules.ENGINES)},
}
ENV_SCHEMA = {'type': 'object', 'properties': _ENV_PROPS, 'additionalProperties': False}
_STORED_ENV = {'type': 'object', 'required': ['exec_mode', 'wsl_distro', 'wsl_user', 'bashrc', 'install_path',
                                              'container_image', 'container_engine'],
               'properties': {k: _ENV_PROPS[k] for k in ('exec_mode', 'wsl_distro', 'wsl_user', 'bashrc',
                                                         'install_path', 'container_image',
                                                         'container_engine')}}
QUALITY_SCHEMA = {'type': 'object', 'additionalProperties': False, 'properties': {
    'anti_aliasing': {'type': 'string'}, 'better_transparency': {'type': 'boolean'}, 'gpu': {'type': 'string'}}}
_CHECK_ROW = {'type': 'object', 'required': ['key', 'name', 'icon', 'detail', 'status'], 'properties': {
    'key': {'type': 'string'}, 'name': {'type': 'string'}, 'icon': {'type': 'string'},
    'detail': {'type': 'string'}, 'status': {'type': 'string', 'enum': ['pass', 'fail', 'warn']}}}


def _refuse(problems):
    raise ValidationFailed(problems[0][2], errors=[FieldError(k, c, t) for k, c, t in problems],
                           field=problems[0][0])


def _values(values):
    if values is None:
        return {}
    if not isinstance(values, dict):
        _refuse([('values', 'wrong_type', 'values must be an object')])
    return values


# --------------------------------------------------------------------------- Solver Environment

def env_get() -> dict:
    out = rules.solver_environment()
    out['stored'] = rules.exec_environment(out)
    return out


def env_set(values) -> dict:
    values = _values(values)
    problems = rules.environment_problems(values)
    if problems:
        _refuse(problems)
    merged = rules.merged_environment(values)
    stored = rules.apply_solver_environment(merged)
    return {'backend': merged['backend'], 'stored': stored}


async def env_validate(values=None) -> dict:
    values = _values(values)
    problems = rules.environment_problems(values)
    if problems:
        _refuse(problems)
    env = rules.exec_environment(rules.merged_environment(values))
    try:
        result = await rules.executor_for(env).validate()
    except Exception as e:      # the dialog shows "Error: ..." for these
        return {'valid': False, 'version': '', 'error': str(e), 'environment': env, 'raised': True}
    return {'valid': bool(result.valid), 'version': result.version_string or '',
            'error': result.error_message or '', 'environment': env, 'raised': False}


# --------------------------------------------------------------------------- 3D view quality

def quality_get() -> dict:
    out = rules.viewport_quality()
    out['choices'] = rules.quality_choices()
    return out


def quality_set(values) -> dict:
    values = _values(values)
    problems = rules.quality_problems(values)
    if problems:
        _refuse(problems)
    current = rules.viewport_quality()
    merged = dict(current, **values)
    applied = rules.apply_viewport_quality(merged, current['gpu'])
    return dict(merged, **applied)


# --------------------------------------------------------------------------- v13 Readiness

async def readiness_run() -> dict:
    def run():
        rows = []
        for key, name in rules.CHECKS:
            try:
                icon, detail, status = rules.run_check(key)
            except Exception as e:      # never let one check stop the others
                icon, detail, status = '❌', str(e), 'fail'
            rows.append({'key': key, 'name': name, 'icon': icon, 'detail': detail, 'status': status})
        return rows
    rows = await asyncio.to_thread(run)          # the checks may stat network or WSL paths
    return {'checks': rows, 'passed': sum(r['status'] == 'pass' for r in rows),
            'failed': sum(r['status'] == 'fail' for r in rows), 'warnings': sum(r['status'] == 'warn' for r in rows)}


def operations() -> list:
    vals = Param('values', 'object', schema=ENV_SCHEMA,
                 description='Solver Environment values; keys not given keep their stored value')
    return [
        Operation('app_settings.solver_environment.get', FAMILY, env_get, (), errors=('validation_failed',), result='object', needs_case=False,
                  result_schema={'type': 'object', 'properties': dict(_ENV_PROPS, stored=_STORED_ENV)},
                  description='the stored Solver Environment as the dialog shows it, and what OK would store',
                  source='view.widgets.solver_environment_widget.SolverEnvironmentWidget._load_settings'),
        Operation('app_settings.solver_environment.set', FAMILY, env_set, (vals,), result='object',
                  reads=True, writes=True, needs_case=False, errors=('validation_failed',),
                  result_schema={'type': 'object', 'required': ['backend', 'stored'], 'properties': {
                      'backend': _ENV_PROPS['backend'], 'stored': _STORED_ENV}},
                  description="the dialog's OK: store the solver backend and environment (application "
                  'settings, not the project), reload and warm the environment. Managed WSL stores '
                  f'{rules.MANAGED_DISTRO} / {rules.MANAGED_USER}; distribution and user only in WSL mode',
                  source='view.main_window.menu.settings.settings_solver_environment_dialog.accept'),
        Operation('app_settings.solver_environment.validate', FAMILY, env_validate,
                  (Param('values', 'object', required=False, default=None, nullable=True, schema=ENV_SCHEMA,
                         description='values to check instead of the stored ones (not stored)'),),
                  result='object', needs_case=False, errors=('validation_failed',), long_running=True,
                  result_schema={'type': 'object', 'required': ['valid', 'version', 'error', 'environment'],
                                 'properties': {'valid': {'type': 'boolean'}, 'version': {'type': 'string'},
                                                'error': {'type': 'string'}, 'environment': _STORED_ENV,
                                                'raised': {'type': 'boolean', 'description': 'the check raised '
                                                           '(the dialog shows Error:, not Failed:)'}}},
                  description='Validate Environment: run the OpenFOAM version check of the environment',
                  source='view.widgets.solver_environment_widget.SolverEnvironmentWidget._on_validate_clicked'),
        Operation('app_settings.viewport_quality.get', FAMILY, quality_get, (), errors=('validation_failed',), result='object',
                  needs_case=False, result_schema={'type': 'object', 'properties': dict(
                      QUALITY_SCHEMA['properties'], choices={'type': 'object', 'properties': {
                          'anti_aliasing': {'type': 'array', 'items': {'type': 'string'}},
                          'gpu': {'type': 'array', 'items': {'type': 'string'}}}})},
                  description='anti-aliasing, better transparency and graphics processor, with their choices'),
        Operation('app_settings.viewport_quality.set', FAMILY, quality_set,
                  (Param('values', 'object', schema=QUALITY_SCHEMA,
                         description='anti_aliasing, better_transparency, gpu; keys not given are kept'),),
                  result='object', needs_case=False, errors=('validation_failed',), writes=True,
                  result_schema={'type': 'object', 'properties': dict(
                      QUALITY_SCHEMA['properties'], views_updated={'type': 'integer'},
                      gpu_changed={'type': 'boolean'})},
                  description="the dialog's OK: store anti-aliasing and transparency and apply them to the open "
                  '3D views; the graphics processor applies at the next start',
                  source='view.main_window.menu.settings.viewport_quality_dialog.ViewportQualityDialog.accept'),
        Operation('app_settings.v13_readiness.run', FAMILY, readiness_run, (), errors=('validation_failed',), result='object',
                  needs_case=False, long_running=True,
                  result_schema={'type': 'object', 'required': ['checks', 'passed', 'failed', 'warnings'],
                                 'properties': {'checks': {'type': 'array', 'items': _CHECK_ROW},
                                                'passed': {'type': 'integer'}, 'failed': {'type': 'integer'},
                                                'warnings': {'type': 'integer'}}},
                  description='Run All Checks: the eight OpenFOAM v13 readiness checks',
                  source='view.main_window.menu.settings.v13_readiness_dialog.V13ReadinessDialog._runAllChecks'),
        Operation('app_settings.recent_projects.list', FAMILY, recent_list, (), errors=('validation_failed',), result='object', needs_case=False,
                  result_schema=_RECENT, description='File > Open Recent: the folders, newest first (a folder '
                  'that no longer exists is listed with exists false; the menu shows it disabled)',
                  source='view.main_window.recent_projects.refreshRecentMenu'),
        Operation('app_settings.recent_projects.clear', FAMILY, recent_clear, (), errors=('validation_failed',), result='object',
                  needs_case=False, reads=False, result_schema=_RECENT,
                  writes=True, description='File > Open Recent > Clear list'),
    ]


_RECENT = {'type': 'object', 'required': ['projects'], 'properties': {'projects': {'type': 'array', 'items': {
    'type': 'object', 'required': ['path', 'exists'], 'properties': {
        'path': {'type': 'string'}, 'exists': {'type': 'boolean'}}}}}}


def recent_list() -> dict:
    from . import recent
    return recent.listing()


def recent_clear() -> dict:
    from . import recent
    recent.clearRecentProjects()
    return recent.listing()


# --------------------------------------------------------------------------- #
# R-MW (one code path, 2026-11-18): the Readiness dialog's Run All Checks calls
# app_settings.v13_readiness.run. The dialog shows each check as it starts and
# ends; that progress passes through a seam (a ContextVar for the one call, seen
# by the checks' worker thread), not an API parameter. EOF override; no line above moves.
# --------------------------------------------------------------------------- #
import contextlib as _contextlib  # noqa: E402
import contextvars as _contextvars  # noqa: E402

_READINESS_PROGRESS = _contextvars.ContextVar('app_settings_readiness_progress', default=None)


@_contextlib.contextmanager
def readiness_progress_seam(callback):
    """``callback(phase, index, row)`` from the checks' worker thread: ('started', i, None),
    ('finished', i, row) for each check, then ('all', n, None) once, also after a failure."""
    token = _READINESS_PROGRESS.set(callback)
    try:
        yield
    finally:
        _READINESS_PROGRESS.reset(token)


async def _readiness_run_with_progress() -> dict:
    progress = _READINESS_PROGRESS.get() or (lambda *a: None)

    def run():
        rows = []
        try:
            for i, (key, name) in enumerate(rules.CHECKS):
                progress('started', i, None)
                try:
                    icon, detail, status = rules.run_check(key)
                except Exception as e:      # never let one check stop the others
                    icon, detail, status = '❌', str(e), 'fail'
                row = {'key': key, 'name': name, 'icon': icon, 'detail': detail, 'status': status}
                rows.append(row)
                progress('finished', i, row)
        finally:
            progress('all', len(rows), None)
        return rows
    rows = await asyncio.to_thread(run)          # the checks may stat network or WSL paths
    return {'checks': rows, 'passed': sum(r['status'] == 'pass' for r in rows),
            'failed': sum(r['status'] == 'fail' for r in rows), 'warnings': sum(r['status'] == 'warn' for r in rows)}


readiness_runLocal = readiness_run
readiness_run = _readiness_run_with_progress


# --------------------------------------------------------------------------- #
# FF-0462 (one code path, 2026-11-20): the main window's own settings. Closing
# the window stores its rectangle, whether it was maximised and the Classic
# shell's three splitter sizes; File > Load Mesh stores the folder it opened
# last. The window calls these operations; an API client calls the same ones.
# They write the application settings file only (no case). EOF override; no
# line above moves.
# --------------------------------------------------------------------------- #
_GEOMETRY_KEYS = ('x', 'y', 'width', 'height')
GEOMETRY_SCHEMA = {'type': 'object', 'required': list(_GEOMETRY_KEYS), 'additionalProperties': False,
                   'properties': {'x': {'type': 'integer'}, 'y': {'type': 'integer'},
                                  'width': {'type': 'integer', 'minimum': 1},
                                  'height': {'type': 'integer', 'minimum': 1}}}
LAYOUT_SCHEMA = {'type': 'object', 'additionalProperties': False, 'properties': {
    'geometry': GEOMETRY_SCHEMA, 'maximized': {'type': 'boolean'},
    'shell_splitter_sizes': {'type': 'array', 'minItems': 3, 'maxItems': 3,
                             'items': {'type': 'integer', 'minimum': 1}}}}


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def layout_problems(values: dict) -> list:
    """``[(field, code, text)]``: each says why the value is refused and what to enter."""
    out = []
    unknown = sorted(set(values) - set(LAYOUT_SCHEMA['properties']))
    if unknown:
        out.append(('values', 'unknown_field', f'not a window setting: {unknown}; enter geometry, maximized '
                                                'or shell_splitter_sizes'))
    if 'geometry' in values:
        g = values['geometry']
        if not isinstance(g, dict) or sorted(g) != sorted(_GEOMETRY_KEYS) or not all(_is_int(g[k]) for k in g):
            out.append(('values.geometry', 'wrong_type', 'geometry is {x, y, width, height}: four whole numbers '
                                                          'in screen pixels'))
        elif g['width'] < 1 or g['height'] < 1:
            out.append(('values.geometry', 'out_of_range', 'the window width and height must be at least 1 '
                                                            'pixel; enter the size of the window as it is shown'))
    if 'maximized' in values and not isinstance(values['maximized'], bool):
        out.append(('values.maximized', 'wrong_type', 'maximized is true or false'))
    if 'shell_splitter_sizes' in values:
        s = values['shell_splitter_sizes']
        if not isinstance(s, (list, tuple)) or len(s) != 3 or not all(_is_int(v) for v in s):
            out.append(('values.shell_splitter_sizes', 'wrong_type',
                        "three whole numbers: the widths in pixels of the Classic shell's three panes"))
        elif not all(v > 0 for v in s):
            out.append(('values.shell_splitter_sizes', 'out_of_range',
                        'each pane width must be at least 1 pixel (a collapsed pane is not stored); open the '
                        'pane, then store the sizes'))
    return out


def layout_get() -> dict:
    from foamflow.coredb.app_settings import AppSettings
    r = AppSettings.getLastMainWindowGeometry()
    return {'geometry': {'x': r.x(), 'y': r.y(), 'width': r.width(), 'height': r.height()},
            'maximized': AppSettings.getLastMainWindowMaximized(),
            'shell_splitter_sizes': AppSettings.getShellSplitterSizes()}


def layout_set(values) -> dict:
    values = _values(values)
    problems = layout_problems(values)
    if problems:
        _refuse(problems)
    from foamflow.coredb.app_settings import AppSettings
    if 'geometry' in values:
        from PySide6.QtCore import QRect
        g = values['geometry']
        AppSettings.updateLastMainWindowGeometry(QRect(g['x'], g['y'], g['width'], g['height']))
    if 'maximized' in values:
        AppSettings.setLastMainWindowMaximized(values['maximized'])
    if 'shell_splitter_sizes' in values:
        AppSettings.setShellSplitterSizes([int(v) for v in values['shell_splitter_sizes']])
    return layout_get()


def recent_mesh_directory_get() -> dict:
    from foamflow.coredb.app_settings import AppSettings
    return {'path': str(AppSettings.getRecentMeshDirectory())}


def recent_mesh_directory_set(path) -> dict:
    if not isinstance(path, str) or not path.strip():
        _refuse([('path', 'empty', 'enter the folder or mesh file File > Load Mesh opened last; the next '
                                   'file dialog starts there')])
    from foamflow.coredb.app_settings import AppSettings
    AppSettings.updateRecentMeshDirectory(path)
    return recent_mesh_directory_get()


_LAYOUT_RESULT = {'type': 'object', 'required': ['geometry', 'maximized', 'shell_splitter_sizes'], 'properties': {
    'geometry': GEOMETRY_SCHEMA, 'maximized': {'type': 'boolean'},
    'shell_splitter_sizes': {'type': 'array', 'items': {'type': 'integer'}}}}
_RECENT_MESH = {'type': 'object', 'required': ['path'], 'properties': {'path': {'type': 'string'}}}

_operations_local_ff0462 = operations


def operations() -> list:
    return _operations_local_ff0462() + [
        Operation('app_settings.main_window_layout.get', FAMILY, layout_get, (), errors=('validation_failed',),
                  result='object', needs_case=False, result_schema=_LAYOUT_RESULT,
                  description="the main window's stored rectangle, maximised state and Classic shell splitter "
                              'sizes (what the next start opens with)',
                  source='coredb.app_settings.AppSettings.getLastMainWindowGeometry'),
        Operation('app_settings.main_window_layout.set', FAMILY, layout_set,
                  (Param('values', 'object', schema=LAYOUT_SCHEMA,
                         description='geometry {x, y, width, height}, maximized, shell_splitter_sizes [3]; keys '
                                     'not given keep their stored value'),),
                  result='object', needs_case=False, reads=False, writes=True, result_schema=_LAYOUT_RESULT,
                  errors=('validation_failed',),
                  description="store the main window's rectangle, maximised state and Classic shell splitter "
                              'sizes, as closing the window does (the next start opens with them)',
                  source='view.main_window.main_window.MainWindow._asyncCloseSteps'),
        Operation('app_settings.recent_mesh_directory.get', FAMILY, recent_mesh_directory_get, (),
                  errors=('validation_failed',), result='object', needs_case=False, result_schema=_RECENT_MESH,
                  description='where the File > Load Mesh file dialogs start (the folder or file opened last)',
                  source='coredb.app_settings.AppSettings.getRecentMeshDirectory'),
        Operation('app_settings.recent_mesh_directory.set', FAMILY, recent_mesh_directory_set,
                  (Param('path', 'string', description='the folder or mesh file File > Load Mesh opened last'),),
                  result='object', needs_case=False, reads=False, writes=True, result_schema=_RECENT_MESH,
                  errors=('validation_failed',),
                  description='store where the next File > Load Mesh file dialog starts, as choosing a mesh '
                              'folder or file does',
                  source='view.main_window.main_window.MainWindow._meshFileSelected'),
    ]


# --------------------------------------------------------------------------- #
# Host environment (foamflow/coredb/host_environment.py): get says where each value comes from, set
# and validate refuse another value for a key the session fixed (rules.environment_problems), and the
# readiness checks of an environment another program looks after are answered by a real probe. Before
# a validate or the checks, the WSL machine another program looks after is searched for when the
# managed machine is not there (services.host_marker: nothing is started at other times). EOF override.
# --------------------------------------------------------------------------- #
_ENV_PROPS.update(
    max_cores={'type': ['integer', 'null'], 'minimum': 1, 'maximum': 4096,
               'description': 'the largest number of cores a parallel run may use; null = no limit'},
    run_location={'type': 'string', 'enum': list(rules.RUN_LOCATIONS),
                  'description': 'in_place: run in the case folder; staged: run on a copy under staging_root'},
    staging_root={'type': 'string', 'description': 'a folder inside the OpenFOAM machine for staged runs, '
                  'for example /home/foamuser/runs'})
_SOURCE = {'type': 'string', 'enum': ['stored', 'environment', 'marker']}
_SOURCES_PROPS = {
    'source': dict(_SOURCE, description='environment: set by the program that started FoamFlow; marker: the '
                   'WSL machine another program looks after; stored: the settings file'),
    'sources': {'type': 'object', 'additionalProperties': _SOURCE, 'description': 'the source of each key'},
    'fixed': {'type': 'object', 'additionalProperties': {'type': 'string'},
              'description': 'the keys that cannot be changed in this session, with the reason'},
    'host': {'type': 'string', 'description': "the program that set or looks after the environment, or ''"},
    'managed_by_host': {'type': 'boolean', 'description': 'another program looks after the environment: '
                        'FoamFlow offers no set-up, repair or install, and wsl_mode managed is not available'},
    'note': {'type': 'string'},
    'problems': {'type': 'array', 'items': {'type': 'object', 'properties': {
        'variable': {'type': 'string'}, 'value': {'type': 'string'}, 'problem': {'type': 'string'}}},
        'description': 'FOAMFLOW_... variables that were ignored, and why'}}


def env_get() -> dict:
    out = rules.solver_environment()
    stored = rules.exec_environment(out) if rules._host().source() == 'stored' else rules.stored_environment()
    out.update(rules.environment_sources(), stored=stored)
    return out


_env_validate_given = env_validate


async def env_validate(values=None) -> dict:
    from foamflow.services import host_marker
    given = _values(values)
    await host_marker.ensure(full=True)
    if rules._host().source() == 'marker' and _is_managed(given):
        # the form still shows the managed machine: check the one used in its place
        given = {k: v for k, v in given.items() if k not in rules.EXEC_KEYS}
    return await _env_validate_given(given)


def _is_managed(values: dict) -> bool:
    return values.get('exec_mode', 'wsl') == 'wsl' and values.get('wsl_mode') == 'managed'


async def _readiness_run_of_session() -> dict:
    from foamflow.services import host_marker
    await host_marker.ensure(full=True)
    progress = _READINESS_PROGRESS.get() or (lambda *a: None)
    try:
        probe = await rules.probe_environment()
    except Exception as error:      # noqa: BLE001 - reported on the first row
        from foamflow_core.environment_manager import ValidationResult
        probe = ValidationResult(valid=False, error_message=f'{error}. {rules._host().repairText()}'), {}
    if probe is None:
        return await _readiness_run_with_progress()
    checks = rules.readiness_checks()

    def run():
        rows = []
        try:
            for i, (key, name) in enumerate(checks):
                progress('started', i, None)
                try:
                    icon, detail, status = rules.run_check_probed(key, probe)
                except Exception as e:      # never let one check stop the others
                    icon, detail, status = '❌', str(e), 'fail'
                row = {'key': key, 'name': name, 'icon': icon, 'detail': detail, 'status': status}
                rows.append(row)
                progress('finished', i, row)
        finally:
            progress('all', len(rows), None)
        return rows
    rows = await asyncio.to_thread(run)
    return {'checks': rows, 'passed': sum(r['status'] == 'pass' for r in rows),
            'failed': sum(r['status'] == 'fail' for r in rows), 'warnings': sum(r['status'] == 'warn' for r in rows)}


readiness_run = _readiness_run_of_session
_operations_before_host = operations


def operations() -> list:
    import dataclasses
    out = []
    for op in _operations_before_host():
        if op.id == 'app_settings.solver_environment.get':
            op = dataclasses.replace(op, result_schema={'type': 'object', 'properties': dict(
                _ENV_PROPS, stored=_STORED_ENV, **_SOURCES_PROPS)},
                description='the Solver Environment in use as the dialog shows it (the values the program that '
                'started FoamFlow set for this session win over the stored ones: source, sources, fixed, host) '
                'and what the settings file holds (stored)')
        elif op.id == 'app_settings.solver_environment.set':
            op = dataclasses.replace(op, description=op.description + '. max_cores, run_location and staging_root '
                                     'limit and place the runs. A key in get.fixed is refused (read_only) unless '
                                     'it is given with the value in use; values of the session are never stored')
        elif op.id == 'app_settings.v13_readiness.run':
            op = dataclasses.replace(op, description=op.description + '; when another program looks after the '
                                     'environment they are answered by a real probe, with a ninth row for mpirun')
        out.append(op)
    return out
