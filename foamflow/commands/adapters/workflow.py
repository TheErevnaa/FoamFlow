# -*- coding: utf-8 -*-
"""The workflow facade (``foamflow.services.workflow_api_facade``) as
operations: run control, generation and validation, state reads, case and
batch lifecycle.

Each operation calls the facade method of the same row with the parameters
as keyword arguments, after converting the two non-JSON parameter types the
facade takes (a ``RunMode`` from its value, a ``Path`` from text). The result
is the direct call's result in its JSON form. An ``async`` method is
``long_running``: the session hands back a job, or awaits it in
``call_async``.

The facade is reached when an operation runs, never when it is registered:
importing it loads QtWidgets (qasync). The window's instance is used when it
exists (``run_state.facade``); otherwise the facade is made the way the
window makes it.

Members of the facade that are not operations are listed in ``EXCLUDED``
with the reason.
"""
from __future__ import annotations

import inspect

from ..operations import Operation
from . import _introspect as I

MODULE = 'foamflow.services.workflow_api_facade'
CLASS = 'WorkflowAPIFacade'
RUN_MODES_MODULE = 'foamflow.services.run_modes'
STATE_MODULE = 'foamflow.services.workflow_state_service'

# op id -> (member, flags). Flags: w = writes, d = destructive, s = refused
# while the solver runs, m = changes the mesh (FF-0278). Parameters, results and long_running come from the
# member's source.
TABLE = {
    'workflow.busy': ('is_workflow_busy', ''),
    'project.is_open': ('is_project_open', ''),
    'project.is_temp': ('is_temp_project', ''),
    'project.path': ('project_path', ''),
    'workflow.mesh_state': ('get_mesh_state', ''),
    'workflow.setup_state': ('get_setup_state', ''),
    'workflow.config_state': ('get_config_state', ''),
    'workflow.run_state': ('get_run_state', ''),
    'workflow.parallel_state': ('get_parallel_state', ''),
    'workflow.evidence_state': ('get_evidence_state', ''),
    'workflow.status_rows': ('get_status_rows', ''),
    'workflow.snapshot': ('get_snapshot', ''),
    'workflow.has_manual_edits': ('has_manual_edits', ''),
    'workflow.detect_manual_edits': ('detect_manual_edits', ''),
    'case.has_existing_files': ('has_existing_case_files', ''),
    'case.result_times': ('existing_result_times', ''),
    'case.generated_start_time': ('generated_start_time', ''),
    'workflow.can_generate': ('can_generate_config', ''),
    'workflow.can_validate': ('can_validate_config', ''),
    'workflow.can_run': ('can_run', ''),
    'workflow.can_open_base_config': ('can_open_base_config', ''),
    'workflow.generate': ('generate_config', 'ws'),
    'workflow.validate': ('validate_config', ''),
    'workflow.open_base_config_folder': ('open_base_config_folder', ''),
    'run.start': ('run_solver', 'ws'),
    'run.stop': ('stop_solver', 'w'),
    'run.kill': ('force_kill_solver', 'wd'),
    'run.batch': ('run_batch', 'w'),
    'workflow.evidence_report': ('generate_evidence_report', ''),
    'run.solver_running': ('is_solver_running', ''),
    'run.solver_ended': ('is_solver_ended', ''),
    'run.solver_active': ('is_solver_active', ''),
    'run.batch_running': ('is_batch_running', ''),
    'case.root': ('get_case_root', ''),
    'mesh.has_poly_mesh': ('has_poly_mesh', ''),
    'case.has_results': ('has_calculation_results', ''),
    'case.times': ('get_times', ''),
    'case.latest_time': ('get_latest_time', ''),
    'case.foam_file_path': ('get_foam_file_path', ''),
    'case.post_processing_path': ('get_post_processing_path', ''),
    'mesh.delete': ('delete_mesh', 'wdsm'),
    'project.save_as': ('save_as', 'w'),
    'case.regions': ('get_regions', ''),
    'run.has_restart_time': ('has_restart_time', ''),
    'case.load_live': ('load_live_case', 'w'),
    'case.delete_results': ('delete_calculation_results', 'wds'),
    'batch.clear_cases': ('clear_cases', 'w'),
    'case.name': ('get_current_case_name', ''),
    'case.status': ('get_case_status', ''),
    'case.latest_time_to_zero': ('latest_time_to_zero', 'wds'),
    'workflow.cancel': ('cancel_operation', 'w'),
    'batch.stop': ('stop_batch_run', 'w'),
    'batch.load_case': ('load_batch_case', 'w'),
    'batch.remove_case': ('remove_case', 'wd'),
    'batch.remove_invalid_cases': ('remove_invalid_cases', 'wd'),
    'case.initialize': ('initialize_case', 'ws'),
    'dynamic_mesh.reload': ('reload_dynamic_mesh', 'w'),
    'batch.remove_invalid_cases.plan': ('remove_invalid_cases_plan', ''),   # FF-0270
}

# FF-0270: destructive op id -> its plan query (what the window's question states)
PLAN_OPS = {'batch.remove_invalid_cases': 'batch.remove_invalid_cases.plan'}
# FF-0272: op id -> how its in-process result becomes plain data (the facade method keeps the object
# for the window's in-process callers)
def _case_data(case):
    """FF-0273: a loaded case (live or batch) as plain data."""
    if case is None:
        return None
    status = case.status()
    return {'name': case.name, 'live': bool(case.isLive()),
            'path': None if case.path is None else str(case.path),
            'status': None if status is None else status.name}


def _batch_case(name):
    """FF-0273: the batch case *name* of the stored table, as the facade loads it."""
    from foamflow.case_manager import BatchCase
    from ..run import batch_ops
    return BatchCase(name, batch_ops._case(name))


def _batch_cases(value):
    """run.batch's ``cases`` from JSON: each item a batch case name, or ``{name, ...}`` as run.batch.start
    takes it; the facade gets the stored cases (it reads ``case.name``)."""
    from ..errors import FieldError, ValidationFailed
    if not isinstance(value, (list, tuple)):
        raise ValidationFailed('cases is a list of batch case names',
                               errors=[FieldError('cases', 'wrong_type', 'a list of batch case names')])
    out = []
    for i, item in enumerate(value):
        name = item.get('name') if isinstance(item, dict) else item
        if not isinstance(name, str) or not name:
            raise ValidationFailed(f'cases[{i}] names no batch case',
                                   errors=[FieldError(f'cases[{i}]', 'wrong_type',
                                                      'a batch case name or {name}')])
        try:
            out.append(_batch_case(name))
        except Exception as exc:  # noqa: BLE001 - NotFound: no stored case of that name
            raise ValidationFailed(f'cases[{i}]: {exc}',
                                   errors=[FieldError(f'cases[{i}]', 'not_a_choice', f'no batch case {name!r} '
                                                      '(run.batch.cases.list)', reason='not_found')]) from exc
    return out


RESULT_DATA = {'workflow.snapshot': lambda v: None if v is None else v.to_dict(),
               'workflow.detect_manual_edits': lambda v: None if v is None else v.to_dict(),
               'batch.load_case': _case_data, 'case.load_live': _case_data}
# R11.20 F9: the rows came back as StatusRow object repr text
RESULT_DATA['workflow.status_rows'] = lambda v: [] if v is None else [
    {'item': r.item, 'status': getattr(r.status, 'value', r.status), 'details': r.details} for r in v]
# FF-0273: op id -> {parameter: how its JSON value becomes what the facade takes}
PARAM_DATA = {'batch.load_case': {'case': _batch_case},
              'run.batch': {'cases': _batch_cases}}           # APP_FAULTS G-S4: items arrived as dicts
# FF-0260: operations whose job follows the solve they start to its end (the facade returns at the launch)
FOLLOWS_SOLVE = ('run.start',)
FOLLOWS_NOTE = ("; the job ends when the solve it started ends (the result is the launch's); a launch "
                'that fails ends it at once')
# FF-0270: op id -> list parameter that must name at least one item (an empty list is refused)
NON_EMPTY = {'batch.remove_invalid_cases': 'valid_cases'}
# FF-0870 (owner decision 2026-12-02): single actions whose facade method answers its failure as text
# (FA-A64-7, '' on success) or None raise execution_failed with that reason over the API; the window keeps
# calling the facade method itself and shows the text.
RAISES_FAILURE = {'batch.stop': 'text', 'batch.remove_case': 'text', 'batch.remove_invalid_cases': 'text',
                  'batch.load_case': 'none'}

EXCLUDED = {
    'instance': 'the singleton accessor, not an action',
    'caseRoot': 'class-level duplicate of get_case_root (case.root)',
    'getFileSystem': 'deprecated; returns a class, not a value',
    'get_solver_process': 'returns the live process object; its state is read by run.solver_* and case.status',
    'case_manager': 'the internal CaseManager object, kept for code not yet migrated',
    'results': 'the Results options API; its operations are registered as results.*',
    'setup_options': 'the Setup options API; its operations are registered as setup.*',
    'notify_mesh_loaded': 'signal plumbing called by the mesh loader, not a user action',
    'notify_mesh_cleared': 'signal plumbing called by the mesh loader, not a user action',
}


def _facade():
    from .. import run_state
    inst = run_state.facade()
    if inst is not None:
        return inst
    import importlib
    return importlib.import_module(MODULE).WorkflowAPIFacade.instance()


def _converters(params, op_id: str = '', annotations: dict = None) -> dict:
    """name -> function turning the JSON value into what the facade takes (by the parameter's
    annotation: ``RunMode``, ``Path``)."""
    out = dict(PARAM_DATA.get(op_id, {}))
    annotations = annotations or {}
    for p in params:
        text = annotations.get(p.name, '')
        if 'RunMode' in text:
            def conv(value):
                import importlib
                return importlib.import_module(RUN_MODES_MODULE).RunMode(value)
            out[p.name] = conv
        elif p.name in out:
            continue
        elif 'Path' in text:
            def conv(value):
                from pathlib import Path
                return None if value is None else Path(value)
            out[p.name] = conv
    return out


def _no_window(member: str):
    from ..monitoring.no_window import probe
    return probe(member)


def _caller(member: str, kind: str, conv: dict):
    def call(**kwargs):
        if kind != 'async' and (alone := _no_window(member)) is not None: return alone()  # noqa: E701
        inst = _facade()
        if kind == 'property':
            return getattr(inst, member)
        args = {k: (conv[k](v) if k in conv else v) for k, v in kwargs.items()}
        return getattr(inst, member)(**args)
    call.__name__ = member
    return call


def _as_data(op_id: str, call):
    """FF-0272: the operation's result as plain data (``RESULT_DATA``)."""
    convert = RESULT_DATA.get(op_id)
    if convert is None:
        return call

    def as_data(**kwargs):
        out = call(**kwargs)
        if inspect.isawaitable(out):
            async def awaited():
                return convert(await out)
            return awaited()
        return convert(out)
    as_data.__name__ = call.__name__
    return as_data


def _follows_solve(op_id: str, call):
    """FF-0260: a ``FOLLOWS_SOLVE`` job ends when the solve it launched ends (its result is the
    launch's, given then); a launch that failed ends the job at once."""
    if op_id not in FOLLOWS_SOLVE:
        return call

    async def to_the_end(**kwargs):
        out = call(**kwargs)
        if inspect.isawaitable(out):
            out = await out
        if getattr(out, 'success', False):
            from ..monitoring import growth
            await growth.wait_for_end()
        return out
    to_the_end.__name__ = call.__name__
    return to_the_end


def _non_empty(op_id: str, call):
    """FF-0270: refuse an empty list for the parameter ``NON_EMPTY`` names."""
    name = NON_EMPTY.get(op_id)
    if name is None:
        return call

    def guarded(**kwargs):
        value = kwargs.get(name)
        if isinstance(value, (list, tuple)) and not value:
            from ..errors import FieldError, ValidationFailed
            raise ValidationFailed(f'{op_id}: {name} names no case; an empty list would remove every batch case '
                                   'folder, so nothing is removed',
                                   errors=[FieldError(name, 'empty', f'{name} must name at least one case')])
        return call(**kwargs)
    guarded.__name__ = call.__name__
    return guarded


def _raises_failure(op_id: str, call):
    """FF-0870: ``RAISES_FAILURE`` -- a failure text, or None from a load, becomes execution_failed."""
    how = RAISES_FAILURE.get(op_id)
    if how is None:
        return call

    def judged(out):
        from ..errors import ExecutionFailed
        if how == 'text':
            if out:
                raise ExecutionFailed(str(out), reason='facade_failed', error=str(out))
            return None
        if out is None:
            raise ExecutionFailed(f'{op_id}: the case could not be loaded (see the log)', reason='facade_failed')
        return out

    def raising(**kwargs):
        out = call(**kwargs)
        if inspect.isawaitable(out):
            async def awaited():
                return judged(await out)
            return awaited()
        return judged(out)
    raising.__name__ = call.__name__
    return raising


def public_members() -> dict:
    cls = I.class_def(MODULE, CLASS)
    return {name: v for name, v in I.members(cls).items() if not name.startswith('_')}


def operations() -> list:
    found = public_members()
    enums = {'RunMode': I.enum_values(RUN_MODES_MODULE, 'RunMode')}
    state_enums = {name: () for name in I.enum_names(STATE_MODULE)}
    records = I.dataclass_names((MODULE,))
    out = []
    for op_id, (member, flags) in TABLE.items():
        if member not in found:
            raise ValueError(f'{CLASS} has no member {member}')
        kind, fn = found[member]
        if kind == 'property':
            params, var_kwargs, reasons = (), False, []
        else:
            params, var_kwargs, reasons = I.params_of(fn, enums)
        annotations = {} if kind == 'property' else I.annotation_texts(fn)
        result, result_open = I.result_of(fn, records, state_enums)
        if result_open:
            reasons.append(f'result {result}')
        family = op_id.split('.', 1)[0]
        out.append(Operation(
            id=op_id, family=family, fn=_as_data(op_id, _raises_failure(op_id, _non_empty(op_id, _follows_solve(
                op_id, _caller(member, kind, _converters(params, op_id, annotations)))))), params=params,
            result=result, result_open=result_open,
            errors=('validation_failed', 'busy', 'precondition_failed', 'internal_error')
            + (('execution_failed',) if op_id in RAISES_FAILURE else ()),
            description=f'{kind}: {CLASS}.{member}' + (FOLLOWS_NOTE if op_id in FOLLOWS_SOLVE else ''),
            reads=True, writes='w' in flags, destructive='d' in flags, needs_case=False,
            refused_while_solver_runs='s' in flags, long_running=kind == 'async', changes_mesh='m' in flags,
            transaction='layer' if 'w' in flags else 'none', var_kwargs=var_kwargs, plan_op=PLAN_OPS.get(op_id, ''),
            source=f'{MODULE}.{CLASS}.{member}', open_reasons=tuple(reasons)))
    return out


__all__ = ['operations', 'TABLE', 'EXCLUDED', 'public_members']


def delete_mesh():
    """The facade's ``delete_mesh`` as the ``mesh.delete`` operation calls it
    (for command steps that delete the mesh as part of a larger step)."""
    member, kind = TABLE['mesh.delete']
    return _caller(member, kind, {})()


# APP_FAULTS G-S4 (step 4 S5 phase 2): the item schema of run.batch ``cases``. The derived parameter
# was an untyped array; ``_batch_cases`` takes a batch case name or an object with that name, so the
# items say exactly that. Appended so no register-cited line moves.
import dataclasses as _dataclasses  # noqa: E402

BATCH_CASE_ITEM = {'oneOf': [
    {'type': 'string', 'minLength': 1, 'description': 'a batch case name (run.batch.cases.list)'},
    {'type': 'object', 'required': ['name'],
     'properties': {'name': {'type': 'string', 'minLength': 1, 'description': 'a batch case name'}}}]}
PARAM_SCHEMAS = {'run.batch': {'cases': {
    'type': 'array', 'items': BATCH_CASE_ITEM,
    'description': 'the stored batch cases to run, in order: each a name or an object with that name'}}}

_operations_before_param_schemas = operations


def _operations_with_param_schemas() -> list:
    out = []
    for op in _operations_before_param_schemas():
        stated = PARAM_SCHEMAS.get(op.id)
        if stated:
            params = tuple(_dataclasses.replace(p, schema=dict(stated[p.name]), open=False,
                                                description=p.description or stated[p.name].get('description', ''))
                           if p.name in stated else p for p in op.params)
            op = _dataclasses.replace(op, params=params)
        out.append(op)
    return out


_operations_with_param_schemas.__wrapped__ = _operations_before_param_schemas
operations = _operations_with_param_schemas


# T6-B (2026-11-21): run.start / run.stop parameters the facade docstrings do not name (SHP3,
# API_CONVENTIONS.md 10). Appended so no register-cited line moves.
PARAM_DESCRIPTIONS = {
    'run.start': {
        'mode': 'GENERATE_AND_RUN: write the case, then run it; RUN_EXISTING_CASE: run the case as written; '
                'CONTINUE_LATEST: continue from the latest written time',
        'force': 'GENERATE_AND_RUN: write the case even when manual edits of its files were detected '
                 '(they are overwritten)'},
    'run.stop': {'write_now': 'write the fields at the stop (stopAt writeNow); false: stop without writing '
                              '(noWriteNow)'},
}

_operations_before_param_descriptions = operations


def _operations_with_param_descriptions() -> list:
    out = []
    for op in _operations_before_param_descriptions():
        stated = PARAM_DESCRIPTIONS.get(op.id)
        if stated:
            op = _dataclasses.replace(op, params=tuple(
                _dataclasses.replace(p, description=stated[p.name])
                if p.name in stated and not (p.description or '').strip() else p for p in op.params))
        out.append(op)
    return out


_operations_with_param_descriptions.__wrapped__ = _operations_before_param_descriptions
operations = _operations_with_param_descriptions
