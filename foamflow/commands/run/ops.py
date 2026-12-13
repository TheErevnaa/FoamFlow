# -*- coding: utf-8 -*-
"""Operations of the family ``run``: the Run page (solution/run/
process_information_page.py) -- start, continue, stop, the questions it asks
first, the state it shows, batch mode and the batch table export.

The workflow facade's own members (``run.stop``, ``run.kill``,
``batch.stop``, ``workflow.generate`` / ``validate`` /
``open_base_config_folder``, ...) are registered by the adapters; this family
adds what the page does around them (the plan queries of its questions and the
confirmed runs) and closes the schemas of the adapter operations it uses
(``schemas.py``).
"""
from __future__ import annotations

from ..errors import (Cancelled, Conflict, ExecutionFailed, FieldError, NotFound, PreconditionFailed,
                      ValidationFailed)
from ..operations import Operation, Param
from . import rules

FAMILY = 'run'

_RESULT = 'object'
_PARAMETERS = {'type': 'object', 'properties': {'parameters': {
    'type': 'object', 'description': 'name -> value and the number of settings using it',
    'additionalProperties': {'type': 'object', 'properties': {
        'value': {'type': 'string'}, 'usages': {'type': 'integer'}}}}}}
_RUN_ERRORS = ('precondition_failed', 'cancelled', 'execution_failed', 'busy')


def _fc():
    return rules.facade()


async def _finish(awaitable) -> dict:
    """A run's ``WorkflowResult`` as a dict; the page's three failure kinds
    as errors (solver not found, cancelled, a launch error)."""
    from foamflow.openfoam.case_generator import CanceledException
    from foamflow.openfoam.solver import SolverNotFound
    try:
        res = await awaitable
    except SolverNotFound as e:
        raise PreconditionFailed(str(e), reason='solver_not_found', cause=e) from e
    except CanceledException as e:
        raise Cancelled('the calculation was cancelled', cause=e) from e
    except RuntimeError as e:
        raise ExecutionFailed(str(e), cause=e) from e
    return rules.result_json(res)


def _saved():
    if not rules.project_saved():
        raise PreconditionFailed('the project must be saved before running the solver (project.save_as)',
                                 reason='project_not_saved')


# --------------------------------------------------------------------------- reads
def status(mode: str = 'live') -> dict:
    return rules.status(_fc(), live=mode == 'live')


def fresh_plan() -> dict:
    return rules.fresh_run_plan(_fc())


def continue_plan() -> dict:
    from ..monitoring.live import store_case_difference  # + store_differs_from_case, differing_entries, hint
    return {**rules.continue_plan(_fc()), **store_case_difference()}


def batch_mode_check() -> dict:
    allowed, text = rules.batch_mode_permission()
    return {'allowed': allowed, 'message': text.format(rules.app_name()) if text else ''}


def user_parameters_get() -> dict:
    return {'parameters': {name: {'value': str(d['value']), 'usages': int(d['usages'])}
                           for name, d in rules.user_parameters().items()}}



def user_parameters_set(values=None, remove=None) -> dict:
    """OK of the batch parameters dialog: the rules and the refusals of
    ``user_parameters_dialog.py`` (S4-6), from plain values."""
    from . import user_parameters as up
    values = {str(k): _user_parameter_value(k, v) for k, v in (values or {}).items()}
    remove = [str(n) for n in (remove or [])]
    stored = rules.user_parameters()
    for name in remove:
        if name not in stored:
            raise NotFound(f'no batch parameter {name!r}', name=name, reason='unknown_parameter')
        if int(stored[name]['usages']) > 0:
            raise PreconditionFailed(f'{name} is used by {stored[name]["usages"]} setting(s); the dialog offers '
                                     f'no remove button for it', reason='referenced', name=name,
                                     users=int(stored[name]['usages']))
    # FF-0358: a name that is not upper case is refused by up.check (reason invalid_name, with its line)
    parameters, refusal = up.check(up.rows_for(stored, values, remove))
    if refusal is not None:
        msg = up.refusal_text(refusal)
        if refusal['code'] == 'duplicate':
            # API_CONVENTIONS 4.2: a taken name is the operation code conflict
            raise Conflict(msg, field=f'values.{refusal["name"]}', reason='duplicate_name', name=refusal['name'])
        raise ValidationFailed(msg, errors=[FieldError(f'values.{refusal["name"]}',
                                                       _USER_PARAMETER_CODES[refusal['code']], msg,
                                                       reason=refusal['code'], line=refusal['line'])])
    error = up.apply(parameters, stored)
    if error:
        raise ValidationFailed(error, errors=[FieldError('values', 'schema_refused', error, reason='store_refused')])
    return user_parameters_get()


# the dialog's refusal codes -> the field-code vocabulary (the dialog's own code stays in ``reason``)
_USER_PARAMETER_CODES = {'empty_name': 'empty', 'not_a_float': 'not_a_number', 'invalid_name': 'schema_refused'}


def _user_parameter_value(name, value) -> str:
    """One value of run.user_parameters.set: a JSON number or text (the
    dialog's own check then refuses text that is not a finite number).
    A JSON number is stored as its shortest text."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValidationFailed(errors=[FieldError(f'values.{name}', 'wrong_type',
                                                  f'{name}: a number or the text of a number')])
    return str(value)

# --------------------------------------------------------------------------- runs
def generate_and_run():
    _saved()
    fc = _fc()
    rules.approve_overwrite(fc)
    return _finish(rules.start_fresh(fc))


def existing_case():
    _saved()
    return _finish(rules.run_existing(_fc()))


def continue_run():
    """Continue from Latest. Destructive (API_CONVENTIONS 5): ``confirm=true``
    is the answer Yes to the page's question about edited initial fields, which
    ``run.continue.plan`` names (initial_field_edits)."""
    fc = _fc()
    if not rules.continue_plan_restart(fc):
        raise PreconditionFailed(rules.NO_RESTART_TIME, reason='no_restart_time')  # FF-0352: one text
    _saved()
    return _finish(rules.continue_latest(fc))


def batch_start(cases: list):
    pairs = []
    for i, c in enumerate(cases):
        if not isinstance(c, dict) or not isinstance(c.get('name'), str) or not c['name']:
            msg = f'case {i}: a case is {{"name": text, "parameters": {{...}}}}'
            raise ValidationFailed(msg, errors=[FieldError(f'cases[{i}]', 'wrong_type', msg, reason='bad_case')])
        params = c.get('parameters') or {}
        if not isinstance(params, dict):
            msg = f'case {i}: parameters must be an object'
            raise ValidationFailed(msg, errors=[FieldError(f'cases[{i}].parameters', 'wrong_type', msg,
                                                           reason='bad_case')])
        pairs.append((c['name'], {str(k): str(v) for k, v in params.items()}))
    if not pairs:
        raise PreconditionFailed(rules.NO_CASE_SCHEDULED, reason='no_case_scheduled')
    _saved()
    return _finish(rules.start_batch(_fc(), pairs))


async def _force_stop():
    await rules.force_stop(_fc())
    return None


def force_stop():
    return _force_stop()


async def _live():
    await _fc().load_live_case()
    return None


def live_case_load():
    return _live()


def batch_export(dest: str) -> dict:
    names = list(rules.user_parameters().keys())
    if not names:
        raise PreconditionFailed(rules.NO_BATCH_PARAMETER, reason='no_batch_parameters')
    df = rules.stored_batch_cases()
    rules.write_batch_table(df, names, dest)
    return {'dest': dest, 'cases': int(len(df.index)), 'format': 'xlsx' if dest.endswith('xlsx') else 'csv'}


_MODE = Param('mode', 'string', required=False, default='live', choices=('live', 'batch'),
              description='the page mode: live (one case) or batch (the batch case table)')


def operations() -> list:
    return [
        Operation('run.page.status', FAMILY, status, (_MODE,), result=_RESULT, errors=('validation_failed', 'no_case'),
                  description='what the Run page shows: solver status and its text, process id and start time, '
                  'compile errors of a coded boundary condition, which run actions are available and why not, '
                  'the workflow status rows', source='view.solution.run.process_information_page._updateStatus'),
        Operation('run.fresh.plan', FAMILY, fresh_plan, (), errors=('no_case', 'validation_failed'), result=_RESULT,
                  description='plan of run.generate_and_run: whether the project is saved, manual edits it '
                  'overwrites, existing result times it may overwrite and the time it starts at '
                  '(runs the manual-edit file pass)'),
        Operation('run.generate_and_run', FAMILY, generate_and_run, (), result=_RESULT, errors=('precondition_failed', 'cancelled', 'execution_failed', 'busy', 'confirm_required', 'no_case', 'validation_failed'),
                  writes=True, destructive=True, plan_op='run.fresh.plan', long_running=True,
                  refused_while_solver_runs=True, transaction='layer',
                  description='Generate & Run: regenerate the configuration (overwriting manual edits) and '
                  'start the solver; refused while the project is unsaved (project_not_saved). The result '
                  'is the workflow result (success, message, errors)',
                  source='services.workflow_api_facade.WorkflowAPIFacade.run_solver'),
        Operation('run.existing_case', FAMILY, existing_case, (), result=_RESULT, errors=('precondition_failed', 'cancelled', 'execution_failed', 'busy', 'no_case', 'validation_failed'),
                  writes=True, long_running=True, refused_while_solver_runs=True, transaction='layer',
                  description='Run Solver Only: start the solver on the case files as they are'),
        Operation('run.continue.plan', FAMILY, continue_plan, (), errors=('no_case', 'validation_failed'), result=_RESULT,
                  description='plan of run.continue: a restart time, the latest time, edited initial-field '
                  'files (when every manual edit is under 0/); store_differs_from_case and differing_entries: '
                  'stored settings the case files do not have yet (continue uses the case files as they are)'),
        Operation('run.continue', FAMILY, continue_run, (),
                  result=_RESULT, destructive=True, errors=('precondition_failed', 'cancelled', 'execution_failed', 'busy', 'no_case', 'validation_failed', 'confirm_required'), writes=True, long_running=True,
                  refused_while_solver_runs=True, transaction='layer', plan_op='run.continue.plan',
                  description='Continue from Latest: start the solver from the latest saved time; '
                  'confirm=true accepts that edited initial fields (0/, named by run.continue.plan) do not '
                  'apply to a continued run'),
        Operation('run.batch.start', FAMILY, batch_start,
                  (Param('cases', 'array', description='the scheduled cases, in order',
                         schema={'type': 'array', 'items': {
                             'type': 'object', 'required': ['name'],
                             'properties': {'name': {'type': 'string'},
                                            'parameters': {'type': 'object',
                                                           'additionalProperties': {'type': 'string'}}}}}),),
                  result=_RESULT, errors=('precondition_failed', 'cancelled', 'execution_failed', 'busy', 'no_case', 'validation_failed'), writes=True, long_running=True,
                  refused_while_solver_runs=True, transaction='layer',
                  description='Start Batch Calculation: run the given batch cases one after another; the '
                  'result comes when the whole batch has ended'),
        Operation('run.force_stop', FAMILY, force_stop, (), result='null', errors=('internal_error', 'confirm_required', 'no_case', 'validation_failed'),
                  writes=True, destructive=True, plan_op='run.page.status', long_running=True, transaction='layer',
                  description='Force Stop: kill the solver process (the last iteration may be corrupt) and '
                  'mark the run stopped'),
        Operation('run.live_case.load', FAMILY, live_case_load, (), errors=('no_case', 'validation_failed'), result='null', writes=True,
                  long_running=True, transaction='layer',
                  description='switch to the live case (the Run page leaving batch mode)'),
        Operation('run.batch_mode.check', FAMILY, batch_mode_check, (), errors=('validation_failed',), result=_RESULT, needs_case=False,
                  description='whether batch mode may be entered (on Windows it needs an administrator: '
                  'batch cases are symbolic links)'),
        Operation('run.user_parameters.get', FAMILY, user_parameters_get, (), errors=('no_case', 'validation_failed'), result=_RESULT,
                  description='the batch (user) parameters: name -> value and the number of fields using it'),
        Operation('run.user_parameters.set', FAMILY, user_parameters_set, (
            Param('values', 'object', required=False, default=None, nullable=True,
                  description='name -> value (text of a float): a stored name gets the value, a new name is '
                  'added (after the stored ones, in this order)'),
            Param('remove', 'array', required=False, default=None, nullable=True,
                  description='stored names to remove (not one a setting uses); given in values too, the name '
                  'is added again with that value')),
                  result=_RESULT, result_schema=_PARAMETERS, errors=('validation_failed', 'not_found', 'precondition_failed', 'no_case', 'conflict'),
                  writes=True, transaction='layer',
                  description='OK of the batch parameters dialog: check the rows as the dialog does, set the '
                  'run-time parameters, then write the store',
                  source='view.solution.run.user_parameters_dialog.UserParametersDialog._accept'),
        Operation('run.batch.export', FAMILY, batch_export,
                  (Param('dest', 'string', kind='path_out',
                         description='the file to write; .xlsx writes Excel, any other name CSV'),),
                  result=_RESULT, errors=('precondition_failed', 'no_case', 'validation_failed'), paths_declared=True,
                  writes=True, description='export the batch table (Case Name and one column per parameter)'),
    ]


# FF-0260 (step 4 S5 phase 2): run.generate_and_run, run.existing_case and run.continue end their job when
# the solve they launched ends, as run.start does (adapters/workflow.py ``_follows_solve``); the result is
# the launch's, given then, and a launch that fails ends the job at once. Appended so no register-cited
# line moves.
import dataclasses as _dataclasses  # noqa: E402
import functools as _functools  # noqa: E402

FOLLOWS_SOLVE = ('run.generate_and_run', 'run.existing_case', 'run.continue')
FOLLOWS_NOTE = ("; the job ends when the solve it started ends (the result is the launch's); a launch "
                'that fails ends it at once')


def _following_solve(fn):
    @_functools.wraps(fn)
    def to_the_end(*args, **kwargs):
        launched = fn(*args, **kwargs)        # a refusal before the launch raises here, as before

        async def follow():
            result = await launched
            if isinstance(result, dict) and result.get('success'):
                from ..monitoring import growth
                await growth.wait_for_end()
            return result
        return follow()
    return to_the_end


generate_and_run = _following_solve(generate_and_run)
existing_case = _following_solve(existing_case)
continue_run = _following_solve(continue_run)

_operations_before_follows_solve = operations


def _operations_following_solve() -> list:
    return [_dataclasses.replace(op, description=op.description + FOLLOWS_NOTE) if op.id in FOLLOWS_SOLVE else op
            for op in _operations_before_follows_solve()]


_operations_following_solve.__wrapped__ = _operations_before_follows_solve
operations = _operations_following_solve


# --------------------------------------------------------------------------- staged runs (2026-12-10)
_STAGED_COPY = {'type': ['object', 'null'], 'description': 'the staged copy that holds results this case still waits '
                'for; null: none', 'properties': {
                    'folder': {'type': 'string', 'description': 'the folder inside the machine'},
                    'machine': {'type': 'string', 'description': 'the WSL machine; empty on Linux itself'},
                    'id': {'type': 'string'},
                    'place': {'type': 'string', 'description': 'folder and machine as the messages name them'},
                    'problem': {'type': 'string', 'description': 'why the last copy back failed; empty: none did'}}}
_STAGED_STATUS = {'type': 'object', 'required': ['run_location', 'copy'], 'properties': {
    'run_location': {'type': 'string', 'enum': ['in_place', 'staged'],
                     'description': 'where the next run takes place (app_settings.solver_environment)'},
    'copy': _STAGED_COPY}}
_STAGED_BACK = {'type': 'object', 'required': ['copied', 'skipped', 'removed', 'folder', 'message'], 'properties': {
    'copied': {'type': 'integer', 'description': 'files copied into the case folder'},
    'skipped': {'type': 'array', 'items': {'type': 'string'},
                'description': 'time folders the running solver was still writing; they come with the next copy'},
    'removed': {'type': 'boolean', 'description': 'the staged copy was removed (never while the solver runs)'},
    'folder': {'type': 'string'}, 'message': {'type': 'string'}}}


def _staged_copy_or_refuse() -> dict:
    copy = rules.staged_status()['copy']
    if copy is None:
        raise PreconditionFailed(rules.NO_STAGED_COPY, reason='no_staged_copy')
    return copy


def staged_copy_back():
    _staged_copy_or_refuse()

    async def back():
        from foamflow.services.staged_run import StagedRunError
        try:
            answer = await rules.staged_copy_back(_fc())
        except StagedRunError as e:
            raise ExecutionFailed(str(e), cause=e) from e
        if not answer:
            raise PreconditionFailed(rules.NO_STAGED_COPY, reason='no_staged_copy')
        return answer
    return back()


def staged_release() -> dict:
    _staged_copy_or_refuse()
    if rules.is_active(_fc().get_case_status()):
        raise PreconditionFailed('the solver works in the staged copy; stop it first (run.stop)',
                                 reason='solver_running')
    return {'place': rules.staged_release()}


_operations_before_staged = operations


def _operations_with_staged() -> list:
    return _operations_before_staged() + [
        Operation('run.staged.status', FAMILY, rules.staged_status, (), result=_RESULT, result_schema=_STAGED_STATUS,
                  errors=('no_case', 'validation_failed'),
                  description='whether runs take place in the case folder or in a staging folder inside the machine, '
                  'and the staged copy that still holds results of this case'),
        Operation('run.staged.copy_back', FAMILY, staged_copy_back, (), result=_RESULT, result_schema=_STAGED_BACK,
                  errors=('precondition_failed', 'execution_failed', 'no_case', 'validation_failed'),
                  writes=True, long_running=True, transaction='layer',
                  description='Copy Results Back: copy the results of a staged run into the case folder. While the '
                  'solver runs: the finished time folders, and the copy stays. After the run: everything, compared '
                  'file by file, then the copy is removed. A failure keeps the copy and names its folder'),
        Operation('run.staged.release', FAMILY, staged_release, (), result=_RESULT,
                  result_schema={'type': 'object', 'required': ['place'], 'properties': {
                      'place': {'type': 'string', 'description': 'the folder that was left, with its results'}}},
                  errors=('precondition_failed', 'confirm_required', 'no_case', 'validation_failed'),
                  writes=True, destructive=True, plan_op='run.staged.status', transaction='layer',
                  description='Leave Them There: the case stops waiting for the staged results, which stay in the '
                  'machine and are not looked after any more; the case can be run again. Nothing is deleted'),
    ]


_operations_with_staged.__wrapped__ = _operations_before_staged
operations = _operations_with_staged
