# -*- coding: utf-8 -*-
"""Operations of the family ``parallel`` (work package S5-6 part B3):
Parallel > Environment. The settings live in the project (local.cfg), not in
the store."""
from __future__ import annotations

from pathlib import Path

from ..errors import FieldError, PreconditionFailed, ValidationFailed
from ..operations import Operation, Param
from . import rules

FAMILY = 'parallel'

_DECOMPOSITION = {'type': 'object', 'required': ['method', 'n', 'order'], 'properties': {
    'method': {'type': 'string', 'enum': list(rules.METHODS)}, 'n': {'type': 'string'},
    'order': {'type': 'string'}, 'extra': {'type': 'object'}}}
_LEVEL = {'type': 'object', 'required': ['method'], 'properties': {
    'method': {'type': 'string', 'enum': list(rules.NESTED_METHODS)}, 'n': {'type': 'string'},
    'divisions': {'type': 'string'}, 'order': {'type': 'string'}}}
_NAMES = {'type': ['string', 'array'], 'items': {'type': 'string'}}
_STRUCTURED = {'type': 'object', 'properties': {
    'patches': _NAMES, 'method': {'type': 'string', 'enum': list(rules.NESTED_METHODS)},
    'divisions': {'type': 'string'}, 'order': {'type': 'string'}}}
_CONSTRAINTS = {'type': 'object', 'properties': {
    'preserveBaffles': {'type': 'boolean'}, 'refinementHistory': {'type': 'boolean'},
    'preservePatches': _NAMES, 'preserveFaceZones': _NAMES}}

PARAMS = (
    Param('np', 'integer', description='solver processes: 1 is serial, 2 or more local MPI on this workstation'),
    Param('method', 'string', required=False, default='scotch', choices=rules.METHODS,
          description='decomposition method (ignored when np is 1)'),
    Param('divisions', 'string', required=False, default='',
          description="simple / hierarchical: 'nx ny nz', multiplying to np"),
    Param('order', 'string', required=False, default='xyz', description='hierarchical: a permutation of xyz'),
    Param('seed', 'string', required=False, default='', description='random: a whole number; empty = clock-based'),
    Param('levels', 'array', required=False, default=None, nullable=True,
          schema={'type': ['array', 'null'], 'items': _LEVEL},
          description='multiLevel: one entry per level (two scotch levels when omitted)'),
    Param('structured', 'object', required=False, default=None, nullable=True,
          schema={'oneOf': [_STRUCTURED, {'type': 'null'}]},
          description='structured: patches, nested method, divisions, order'),
    Param('constraints', 'object', required=False, default=None, nullable=True,
          schema={'oneOf': [_CONSTRAINTS, {'type': 'null'}]},
          description='decomposition constraints (names: a word is literal, a pattern becomes a wordRe)'),
)
_SETTINGS = {'type': 'object', 'required': ['np', 'mode', 'decomposition'], 'properties': {
    'np': {'type': 'integer'}, 'mode': {'type': 'string', 'enum': ['serial', 'local_mpi']},
    'decomposition': _DECOMPOSITION}}
_CHECKED = {'type': 'object', 'required': ['np', 'decomposition'], 'properties': {
    'np': {'type': 'integer'}, 'decomposition': _DECOMPOSITION}}
_APPLIED = {'type': 'object', 'required': ['np', 'decomposition', 'outcome', 'preflight'], 'properties': {
    'np': {'type': 'integer'}, 'decomposition': _DECOMPOSITION,
    'outcome': {'type': 'string', 'enum': ['applied', 'applied_not_generated']},
    'preflight': {'type': 'string'}}}


def _checked(values: dict) -> dict:
    try:
        return rules.decomposition(values)
    except rules.ParallelInputError as ex:
        raise ValidationFailed(str(ex), errors=[FieldError(ex.field or 'np', ex.code, str(ex), reason=ex.reason,
                                                                **ex.extra)]) from None


def get() -> dict:
    return rules.current()


def check(**values) -> dict:
    return _checked(values)


async def set_(**values) -> dict:
    """The dialog's Apply: its checks, the preflight, then the window's apply."""
    from foamflow.openfoam.file_system import FileSystem
    from foamflow.services.local_parallel_service import LocalParallelService
    checked = _checked(values)
    preflight = await LocalParallelService.preflight(checked['np'], Path(FileSystem.caseRoot() or Path.cwd()))
    if not preflight.valid:
        raise PreconditionFailed(preflight.summary, reason='preflight_failed')
    outcome = await rules.apply(rules.environment(checked['np']), checked['decomposition'])
    if outcome['kind'] == 'not_applied':
        raise PreconditionFailed('Local execution settings were not applied:\n' + outcome['error'],
                                 reason='not_applied')
    return {**checked, 'outcome': outcome['kind'], 'preflight': preflight.summary}


def operations() -> list:
    return [
        Operation('parallel.environment.get', FAMILY, get, (), errors=('no_case', 'validation_failed'), result='object', result_schema=_SETTINGS,
                  description='the stored number of solver processes and the decomposition'),
        Operation('parallel.environment.check', FAMILY, check, PARAMS, result='object', result_schema=_CHECKED,
                  errors=('validation_failed',), needs_case=False,
                  description="what Parallel > Environment's Apply would store, or the dialog's refusal"),
        Operation('parallel.environment.set', FAMILY, set_, PARAMS, result='object', result_schema=_APPLIED,
                  errors=('validation_failed', 'precondition_failed', 'busy', 'no_case'), reads=True, writes=True,
                  refused_while_solver_runs=True, long_running=True,
                  description='Parallel > Environment > Apply: the checks and the preflight, then the settings '
                  'are stored and, on a generated case with a mesh, the local MPI workspace is prepared; a '
                  'failure puts everything back (precondition_failed, reason not_applied)',
                  source='view.main_window.main_window.MainWindow._updateParallelEnvironment'),
    ]


# ---- R-MW Q1 (owner decision 2026-11-19): the window's seam ------------------------------------
# The Parallel > Environment dialog no longer runs its own preflight: the window calls this
# operation, which runs the one preflight. WINDOW_SEAM (set by the window around its call) is told
# the preflight's result before the apply (the dialog shows its text, its tooltip and, when it
# failed, its box; the window opens its progress dialog) and the apply's stage texts. An API call
# sets nothing and runs as before. Appended so no register-cited line moves.
import contextvars  # noqa: E402

WINDOW_SEAM = contextvars.ContextVar('foamflow_parallel_environment_window_seam', default=None)

_set_local = set_


async def _set_seamed(**values) -> dict:
    seam = WINDOW_SEAM.get()
    if seam is None:
        return await _set_local(**values)
    from foamflow.openfoam.file_system import FileSystem
    from foamflow.services.local_parallel_service import LocalParallelService
    checked = _checked(values)
    preflight = await LocalParallelService.preflight(checked['np'], Path(FileSystem.caseRoot() or Path.cwd()))
    if seam.get('on_preflight') is not None:
        seam['on_preflight'](preflight)
    if not preflight.valid:
        raise PreconditionFailed(preflight.summary, reason='preflight_failed')
    outcome = await rules.apply(rules.environment(checked['np']), checked['decomposition'], label=seam.get('label'))
    if outcome['kind'] == 'not_applied':
        raise PreconditionFailed('Local execution settings were not applied:\n' + outcome['error'],
                                 reason='not_applied', error=outcome['error'])
    return {**checked, 'outcome': outcome['kind'], 'preflight': preflight.summary}


_set_seamed.__name__ = 'set_'
_set_seamed.__doc__ = _set_local.__doc__
set_ = _set_seamed


# Core limit (max_cores of the Solver Environment / FOAMFLOW_MAX_CORES): get also says what the
# project holds and which limit applies. EOF override (the operation's schema is read at call time).
_SETTINGS['properties'].update(
    project_np={'type': 'integer', 'description': 'the number of processes the project holds; np is at most max_cores'},
    max_cores={'type': ['integer', 'null'], 'description': 'the largest number of cores a run may use; null = no limit'},
    max_cores_note={'type': 'string', 'description': "who set the limit, as the dialog shows it, or ''"})
