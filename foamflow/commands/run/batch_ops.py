# -*- coding: utf-8 -*-
"""Operations of the family ``run`` for the batch tools of the Run page
(work package S4-6): Generate Samples (``doe_dialog.py``), Import
(``batch_cases_import_dialog.py`` and ``batch_import_plan.py``), the batch
case list and its menu (``batch_case_list.py``) and the design line.

The schedule (Schedule Calculation / Cancel Schedule) is the selection of the
cases a batch run takes: through the commands it is the ``cases`` argument of
``run.batch.start``; ``run.batch.cases.list`` gives each case's values.
"""
from __future__ import annotations

from ..errors import FieldError, NotFound, PreconditionFailed, ValidationFailed
from ..operations import Operation, Param
from . import batch, doe, rules

FAMILY = 'run'

_CASE = {'type': 'object', 'required': ['name', 'parameters'], 'properties': {
    'name': {'type': 'string'},
    'parameters': {'type': 'object', 'additionalProperties': {'type': 'string'}},
    'status': {'type': ['string', 'null'], 'description': 'NONE, WAITING, RUNNING, ENDED, ERROR or null'},
    'loaded': {'type': 'boolean', 'description': 'the case is the one loaded in the window'}}}
_LIST = {'type': 'object', 'properties': {
    'parameters': {'type': ['array', 'null'], 'items': {'type': 'string'}},
    'cases': {'type': 'array', 'items': _CASE},
    'current': {'type': ['string', 'null']},
    'design': {'type': ['object', 'null'], 'description': 'how the table was generated (method, seed, samples, '
                                                          'parameters, edited), null when not recorded'},
    'design_line': {'type': 'string'}, 'design_line_shown': {'type': 'boolean'}}}
_QUESTION = {'type': 'object', 'properties': {
    'kind': {'type': 'string', 'enum': ['replace_changed', 'remove_all', 'remove_dropped']},  # FF-0361
    'cases': {'type': 'array', 'items': {'type': 'string'}}, 'count': {'type': 'integer'}}}
_PLAN = {'type': 'object', 'properties': {
    'parameters': {'type': 'array', 'items': {'type': 'string'}}, 'replace': {'type': 'boolean'},
    'cases': {'type': 'integer', 'description': 'cases in the table after the import'},
    'added': {'type': 'array', 'items': {'type': 'string'}},
    'unchanged': {'type': 'array', 'items': {'type': 'string'}},
    'changed': {'type': 'array', 'items': {'type': 'string'}},
    'dropped': {'type': 'array', 'items': {'type': 'string'}},
    'questions': {'type': 'array', 'items': _QUESTION},
    'table': {'type': 'object', 'description': 'the incoming table: index (case names), columns, rows (text)'}}}
# FF-0870 (owner decision 2026-12-02): a multi-item step keeps its partial success; what failed is
# listed per case (name null: the sweep of folders not in the table) and said once in `warning`.
_FAILURES = {'type': 'array', 'description': 'case folders that could not be removed: name (null for the sweep '
             'of folders not in the table) and reason', 'items': {
                 'type': 'object', 'required': ['name', 'reason'],
                 'properties': {'name': {'type': ['string', 'null']}, 'reason': {'type': 'string'}}}}
_WARNING = {'type': 'string', 'description': "the failures as the one text the page shows ('' when none)"}
_IMPORTED = {'type': 'object', 'properties': {
    'plan': _PLAN, 'failures': _FAILURES, 'warning': _WARNING, 'list': _LIST}}
_VARIABLE = {'type': 'object', 'required': ['name', 'min', 'max'], 'properties': {
    'name': {'type': 'string'}, 'min': {'type': ['string', 'number']}, 'max': {'type': ['string', 'number']},
    'levels': {'type': ['string', 'integer'], 'description': 'full factorial only; default 3'},
    'scale': {'type': 'string', 'enum': list(doe.SCALES)}}}

_VARIABLES = Param('variables', 'array', description='one row per batch parameter (the dialog\'s table): '
                   'name, min, max, levels, scale; texts are read as the dialog reads them',
                   schema={'type': 'array', 'items': _VARIABLE})
_METHOD = Param('method', 'string', required=False, default='lhs', choices=doe.METHODS,
                description='lhs (Latin hypercube), sobol, fullFactorial')
_SAMPLES = Param('samples', 'integer', required=False, default=30,
                 description='samples of lhs / sobol (1..1000; the dialog\'s spin box)')
_CLEAR = Param('clear', 'boolean', required=False, default=False,
               description='Clear old cases: replace the list (cases not in the import are deleted)')
_PATH = Param('path', 'string', kind='path', description='the import file: .xlsx (Excel) or CSV; the first column '
              'holds the case names, the first row the parameter names')
_IMPORT_ERRORS = ('validation_failed', 'precondition_failed', 'not_found')


def _project():
    from foamflow.coredb.project import Project
    return Project.instance()


def _fc():
    return rules.facade()


def _table_json(df) -> dict:
    return {'index': [str(i) for i in df.index], 'columns': [str(c) for c in df.columns],
            'rows': [[str(v) for v in r] for r in df.values.tolist()]}


# --------------------------------------------------------------------------- the list
def cases_list() -> dict:
    from foamflow.commands.run.design_record import designLine
    project = _project()
    parameters, cases = batch.stored_cases(project)
    statuses = batch.loaded_statuses(project, cases.keys())
    current = _fc().get_current_case_name()
    record = batch.design_record(project) if cases else None
    return {'parameters': parameters,
            'cases': [{'name': str(n), 'parameters': {str(k): str(v) for k, v in c.items()},
                       'status': statuses[n].name if statuses[n] else None, 'loaded': n == current}
                      for n, c in cases.items()],
            'current': current, 'design': record, 'design_line': designLine(record),
            'design_line_shown': bool(cases)}


def _case(name: str) -> dict:
    _, cases = batch.stored_cases(_project())
    if name not in cases:
        raise NotFound(f'no batch case {name!r}', name=name)
    return cases[name]


async def _load(name, case, initialize):
    from foamflow.case_manager import BatchCase
    await batch.load_case(_fc(), BatchCase(name, case), initialize=initialize)
    return None


def case_load(name: str):
    return _load(name, _case(name), False)


def case_initialize(name: str):
    return _load(name, _case(name), True)


async def _delete(names):
    project = _project()
    _, cases = batch.stored_cases(project)
    failures = await batch.delete_cases(project, _fc(), cases, names, _fc().get_current_case_name())
    batch.save_table(project, cases)
    return {'deleted': list(names), 'failures': failures, 'warning': batch.failure_text(failures),
            'list': cases_list()}


def cases_delete(names: list):
    names = [str(n) for n in names or []]
    if not names:
        raise ValidationFailed('name at least one case', errors=[{'path': 'names', 'code': 'empty',
                                                                   'message': 'name at least one case'}])
    _, cases = batch.stored_cases(_project())
    for n in names:
        if n not in cases:
            raise NotFound(f'no batch case {n!r}', name=n)
    return _delete(list(dict.fromkeys(names)))


def list_open() -> dict:
    """VF3: what the batch case list does when the page opens it: the stored
    statuses as a load shows them (RUNNING read as ENDED) stored back, then the
    case folders whose names are not in the table removed. A table with no case
    is refused: the folder removal keeps only the names it is given, so an empty
    list would remove every case folder (D-P13-7)."""
    project = _project()
    _, cases = batch.stored_cases(project)
    if not cases:
        raise PreconditionFailed('the batch table holds no case: no case folder is removed',
                                 reason='no_cases')
    statuses = batch.loaded_statuses(project, cases.keys())
    batch.store_statuses(project, statuses)
    failures = batch.remove_invalid_folders(_fc(), cases.keys())
    return {'failures': failures, 'warning': batch.failure_text(failures), 'list': cases_list()}


# --------------------------------------------------------------------------- Generate Samples
def doe_variables() -> dict:
    params = rules.user_parameters()
    if not params:
        raise PreconditionFailed(rules.NO_BATCH_PARAMETER, reason='no_batch_parameters')
    _, cases = batch.stored_cases(_project())
    return {'variables': doe.default_rows(params), 'max_doe_index': rules.max_doe_index(cases.keys()),
            'methods': list(doe.METHODS), 'samples': 30}


def _check_samples(samples):
    if not 1 <= int(samples) <= 1000:
        msg = f'samples {samples} is outside 1..1000 (the dialog\'s spin box)'
        raise ValidationFailed(msg, errors=[{'path': 'samples', 'code': 'out_of_range', 'message': msg}])


def doe_preview(variables: list, method: str = 'lhs', samples: int = 30) -> dict:
    """The preview box: its text exactly (``(preview error) ...`` when a box is
    not a number), whether it is a design, the row count."""
    _check_samples(samples)
    try:
        rows = doe.read_rows(variables)
        text = doe.preview_text(method, samples, rows)
    except Exception as e:  # noqa: BLE001 -- shown in the preview box, as the dialog does
        return {'text': f'(preview error) {e}', 'ok': False, 'rows': None, 'over_limit': False}
    over = method == 'fullFactorial' and doe.full_factorial_count(rows) > doe.FULL_FACTORIAL_MAX_ROWS
    count = None if over else (doe.full_factorial_count(rows) if method == 'fullFactorial' else int(samples))
    return {'text': text, 'ok': not over, 'rows': count, 'over_limit': over}


def _doe_plan(variables, method, samples, clear):
    _check_samples(samples)
    params = rules.user_parameters()
    if not params:
        raise PreconditionFailed(rules.NO_BATCH_PARAMETER, reason='no_batch_parameters')
    project = _project()
    parameters, cases = batch.stored_cases(project)
    try:
        rows = doe.read_rows(variables)
        df = doe.generate_design(method, samples, rows)
        design = dict(df.attrs.get('doe', {}))
        df = doe.named_table(df, clear, rules.max_doe_index(cases.keys()))
    except Exception as e:  # noqa: BLE001 -- the dialog shows "Failed: <e>" and stays open
        msg = f'Failed: {e}'
        raise ValidationFailed(msg, errors=[FieldError('variables', 'schema_refused', msg,
                                                       reason='design_failed')]) from e
    return _plan(project, parameters, cases, df, clear, design)


def _plan(project, parameters, cases, df, replace, design=None):
    try:
        plan = batch.build_import_plan(parameters, cases, df, replace)
    except batch.BatchImportError as e:
        raise ValidationFailed(str(e), errors=[FieldError('cases', 'schema_refused', str(e),
                                                          reason='import_error')]) from e
    plan.design = dict(design) if design else None
    return plan, df


def _plan_out(plan, df) -> dict:
    out = batch.plan_json(plan)
    out['table'] = _table_json(df)
    return out


def doe_import_plan(variables: list, method: str = 'lhs', samples: int = 30, clear: bool = False) -> dict:
    return _plan_out(*_doe_plan(variables, method, samples, clear))


def _apply(plan, df) -> dict:
    project = _project()
    _, cases = batch.stored_cases(project)
    statuses = batch.loaded_statuses(project, cases.keys())
    _record, _kept, failures = batch.apply_import_store(project, _fc(), plan, bool(cases), statuses)
    return {'plan': _plan_out(plan, df), 'failures': failures, 'warning': batch.failure_text(failures),
            'list': cases_list()}


def doe_import(variables: list, method: str = 'lhs', samples: int = 30, clear: bool = False) -> dict:
    """OK of Generate Samples: the design, named ``case_<n>``, imported as the
    page imports it (the plan's questions answered by ``confirm``)."""
    return _apply(*_doe_plan(variables, method, samples, clear))


# --------------------------------------------------------------------------- Import (file)
def _read(path):
    from pathlib import Path
    if not Path(path).is_file():
        raise NotFound(f'no file {path}', path=path)
    try:
        return batch.read_cases_file(path)
    except batch.BatchFileError as e:
        reason = 'input_error' if e.title == 'Input Error' else 'import_error'    # FF-0741: kept as reason
        raise ValidationFailed(str(e), errors=[FieldError('path', 'schema_refused', str(e), reason=reason)]) from e


def file_read(path: str) -> dict:
    df = _read(path)
    return {'parameters': [str(c) for c in df.columns], 'cases': [
        {'name': str(n), 'parameters': {str(k): str(v) for k, v in row.items()}}
        for n, row in df.to_dict(orient='index').items()]}


def _file_plan(path, clear):
    import pandas as pd
    df = _read(path)
    project = _project()
    parameters, cases = batch.stored_cases(project)
    refusal = batch.import_accept_refusal(df, None if parameters is None else pd.Index(parameters), clear)
    if refusal is not None:
        raise ValidationFailed(refusal, errors=[FieldError('path', 'schema_refused', refusal,
                                                           reason='input_error')])
    return _plan(project, parameters, cases, df, clear)


def file_import_plan(path: str, clear: bool = False) -> dict:
    return _plan_out(*_file_plan(path, clear))


async def _file_import(plan, df):
    await _fc().load_live_case()
    return _apply(plan, df)


def file_import(path: str, clear: bool = False):
    """OK of Import: the file read and checked, the plan, the live case
    loaded, then the import applied."""
    return _file_import(*_file_plan(path, clear))


def operations() -> list:
    src = 'view.solution.run.'
    return [
        Operation('run.batch.cases.list', FAMILY, cases_list, (), errors=('no_case', 'validation_failed'), result='object', result_schema=_LIST,
                  description='the batch case list: the parameters, each case\'s values, stored status (RUNNING '
                  'shown as ENDED), which case is loaded, the design record and its line',
                  source=src + 'batch_case_list.BatchCaseList.load'),
        Operation('run.batch.case.load', FAMILY, case_load, (Param('name', 'string', description='the case'),),
                  result='null', errors=('not_found', 'busy', 'no_case', 'validation_failed', 'precondition_failed'), writes=True, long_running=True, transaction='layer',
                  refused_while_solver_runs=True,
                  description='Load (batch case menu): load the case for viewing, then the reader and the mesh '
                  'graphics', source=src + 'batch_case_list.BatchCaseList._loadCase'),
        Operation('run.batch.case.initialize', FAMILY, case_initialize,
                  (Param('name', 'string', description='the case'),),
                  result='null', errors=('not_found', 'busy', 'confirm_required', 'no_case', 'validation_failed', 'precondition_failed'), writes=True, destructive=True, long_running=True,
                  plan_op='run.batch.cases.list', transaction='layer', refused_while_solver_runs=True,
                  description='Initialize Case (batch case menu): load the case and set it up again (its '
                  'calculation results are deleted)', source=src + 'batch_case_list.BatchCaseList._initialize'),
        Operation('run.batch.cases.delete', FAMILY, cases_delete,
                  (Param('names', 'array', description='the cases to delete',
                         schema={'type': 'array', 'items': {'type': 'string'}}),),
                  result='object', result_schema={'type': 'object', 'properties': {
                      'deleted': {'type': 'array', 'items': {'type': 'string'}}, 'failures': _FAILURES,
                      'warning': _WARNING, 'list': _LIST}},
                  errors=('validation_failed', 'not_found', 'confirm_required', 'no_case'), writes=True, destructive=True, long_running=True,
                  plan_op='run.batch.cases.list', transaction='layer',
                  description='Delete (batch case menu): the live case is loaded first when the loaded case is '
                  'deleted; each case\'s status and folder are removed and the table written (a design record '
                  'is marked edited)', source=src + 'batch_case_list.BatchCaseList._delete'),
        Operation('run.batch.list.open', FAMILY, list_open, (), result='object', result_schema={
            'type': 'object', 'properties': {
                'failures': _FAILURES, 'warning': _WARNING, 'list': _LIST}},
                  errors=('precondition_failed', 'confirm_required', 'no_case', 'validation_failed'), writes=True,
                  destructive=True, plan_op='run.batch.cases.list', transaction='layer',
                  description='the batch case list as the page opens it: the stored statuses (RUNNING read as '
                  'ENDED) stored back, and the folders of cases not in the table removed; refused when the '
                  'table holds no case (no folder is removed then)',
                  source=src + 'batch_case_list.BatchCaseList.load'),
        Operation('run.doe.variables', FAMILY, doe_variables, (), result='object', result_schema={
            'type': 'object', 'properties': {'variables': {'type': 'array', 'items': _VARIABLE},
                                             'max_doe_index': {'type': 'integer'},
                                             'methods': {'type': 'array', 'items': {'type': 'string'}},
                                             'samples': {'type': 'integer'}}},
                  errors=('precondition_failed', 'no_case', 'validation_failed'),
                  description='what Generate Samples opens with: one row per batch parameter (min = max = its '
                  'value, 3 levels, linear), the largest case_<n> of the list, the default samples',
                  source=src + 'doe_dialog.DoEDialog._populateVariablesTable'),
        Operation('run.doe.preview', FAMILY, doe_preview, (_VARIABLES, _METHOD, _SAMPLES), result='object',
                  result_schema={'type': 'object', 'properties': {
                      'text': {'type': 'string'}, 'ok': {'type': 'boolean'},
                      'rows': {'type': ['integer', 'null']}, 'over_limit': {'type': 'boolean'}}},
                  errors=('validation_failed', 'no_case'),
                  description='the preview box of Generate Samples: the design (seed 42; at most 1000 rows shown), '
                  'the over-limit text of a full factorial above 10000 rows, or "(preview error) ..."',
                  source=src + 'doe_dialog.DoEDialog._refreshPreview'),
        Operation('run.doe.import.plan', FAMILY, doe_import_plan, (_VARIABLES, _METHOD, _SAMPLES, _CLEAR),
                  result='object', result_schema=_PLAN, errors=('validation_failed', 'precondition_failed', 'not_found', 'no_case'),
                  description='plan of run.doe.import: the generated table (case_<n> names) and what the import '
                  'adds, keeps, replaces and drops, with the questions the page asks'),
        Operation('run.doe.import', FAMILY, doe_import, (_VARIABLES, _METHOD, _SAMPLES, _CLEAR),
                  result='object', result_schema=_IMPORTED, errors=('validation_failed', 'precondition_failed', 'not_found', 'confirm_required', 'no_case'), writes=True, destructive=True,
                  plan_op='run.doe.import.plan', transaction='layer',
                  description='OK of Generate Samples: generate the design and import it into the batch table '
                  '(replaced cases lose their results; with clear the cases not generated are deleted); the '
                  'design record is stored with the table', source=src + 'doe_dialog.DoEDialog.accept'),
        Operation('run.batch.file.read', FAMILY, file_read, (_PATH,), result='object', result_schema={
            'type': 'object', 'properties': {'parameters': {'type': 'array', 'items': {'type': 'string'}},
                                             'cases': {'type': 'array', 'items': _CASE}}},
                  errors=('validation_failed', 'not_found', 'no_case'), paths_declared=True,
                  description='read and check an import file as the Import dialog does (duplicated or empty '
                  'names, values that are not finite numbers; blank rows and columns dropped)',
                  source=src + 'batch_cases_import_dialog.BatchCasesImportDialog._fileSelected'),
        Operation('run.batch.file.import.plan', FAMILY, file_import_plan, (_PATH, _CLEAR), result='object',
                  result_schema=_PLAN, errors=('validation_failed', 'precondition_failed', 'not_found', 'no_case'), paths_declared=True,
                  description='plan of run.batch.file.import: the file checked, the OK check (cases and the '
                  'list\'s parameters unless clear) and what the import adds, keeps, replaces and drops'),
        Operation('run.batch.file.import', FAMILY, file_import, (_PATH, _CLEAR), result='object',
                  result_schema=_IMPORTED, errors=('validation_failed', 'precondition_failed', 'not_found', 'confirm_required', 'no_case'), writes=True, destructive=True, long_running=True,
                  plan_op='run.batch.file.import.plan', transaction='layer', paths_declared=True,
                  description='OK of Import: load the live case, then import the file into the batch table '
                  '(replaced cases lose their results; with clear the cases not in the file are deleted)',
                  source=src + 'batch_import_plan.importBatchCases'),
    ]

# Control names: the DOE dialog's txtPreview shows the preview this operation
# returns.
