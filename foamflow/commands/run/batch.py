# -*- coding: utf-8 -*-
"""Rules of the batch case table (stream S4, work package S4-6): the import
plan (``view/solution/run/batch_import_plan.py``), the import file check
(``batch_cases_import_dialog.py``) and the store side of the batch case list
(``batch_case_list.py``), as plain functions.

The batch store is the project's ``BatchCases`` table (FileDB; one row per
case, every value as text), its design record (``design_record.py``)
and the batch statuses (the project's local settings). Case folders are
removed through the workflow facade (``remove_case``,
``remove_invalid_cases``), which answers a failure text ('' on success).

AJ BA P0-02 / P2-01: an import is validated and planned whole before anything
changes; an incoming case whose normalized values equal the saved case is
kept with its status and results; a changed case is a replacement that is
confirmed; the table is written first and folders are removed only after it
is saved.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

BATCH_KEY = 'BatchCases'


def _tr(text):
    from PySide6.QtCore import QCoreApplication
    return QCoreApplication.translate('BatchImportPlan', text)


class BatchImportError(ValueError):
    pass


class BatchFileError(ValueError):
    """A refusal of the import file check: ``title`` is the box title the
    dialog shows ('Input Error' or 'Import Error'), ``str()`` the text."""

    def __init__(self, title, text):
        super().__init__(text)
        self.title = title


# --------------------------------------------------------------------------- the import plan
def normalized_value(value):
    """The float a parameter value stands for; refuses non-numeric and nonfinite text."""
    text = str(value).strip()
    try:
        number = float(text)
    except ValueError:
        raise BatchImportError(_tr('Value must be a float - {0}').format(text)) from None
    if not math.isfinite(number):
        raise BatchImportError(_tr('Value must be a finite number - {0}').format(text))
    return number


def same_case(old: dict, new: dict):
    """True when both cases have the same parameters with the same normalized values."""
    if set(old.keys()) != set(new.keys()):
        return False
    try:
        return all(normalized_value(old[p]) == normalized_value(new[p]) for p in old)
    except BatchImportError:
        return False


@dataclass
class ImportPlan:
    parameters: list
    cases: dict                       # the whole new table, in order
    replace: bool
    added: list = field(default_factory=list)
    unchanged: list = field(default_factory=list)
    changed: list = field(default_factory=list)
    dropped: list = field(default_factory=list)
    design: dict = None               # AK FU2: how a generated table was made

    def removedFromDisk(self):
        # a new name may still have a stale directory from an earlier list
        return self.added + self.changed + self.dropped


def build_import_plan(existingParameters, existingCases: dict, df, replace: bool) -> ImportPlan:
    if df is None:
        raise BatchImportError(_tr('No cases to import'))

    columns = [str(c).strip() for c in df.columns]
    if any(not c for c in columns) or len(set(columns)) != len(columns):
        raise BatchImportError(_tr('Parameter names must be unique and not empty'))

    names = [str(n).strip() for n in df.index]
    if any(not n for n in names):
        raise BatchImportError(_tr('Case name is empty'))
    duplicates = sorted({n for n in names if names.count(n) > 1})
    if duplicates:
        raise BatchImportError(
            _tr('Duplicated case names - ') + ', '.join(f'"{d}"' for d in duplicates))

    haveParameters = existingParameters is not None and len(existingParameters) > 0
    if not replace and haveParameters:
        if set(columns) != set(str(p) for p in existingParameters):
            raise BatchImportError(
                _tr('Invalid parameters. Required: ["') + '", "'.join(existingParameters) + '"]')
        parameters = list(existingParameters)
    else:
        parameters = columns

    incoming = {}
    for name, (_, row) in zip(names, df.iterrows()):
        case = {}
        for column, value in zip(columns, row.tolist()):
            try:
                normalized_value(value)
            except BatchImportError as e:
                raise BatchImportError(f'{e} ({name}:{column})') from None
            case[column] = value
        incoming[name] = case

    plan = ImportPlan(parameters=parameters, cases={} if replace else dict(existingCases), replace=replace)
    for name, case in incoming.items():
        if name in existingCases:
            if same_case(existingCases[name], case):
                plan.unchanged.append(name)
                plan.cases[name] = existingCases[name]
                continue
            plan.changed.append(name)
        else:
            plan.added.append(name)
        plan.cases[name] = case

    if replace:
        plan.dropped = [name for name in existingCases if name not in incoming]

    return plan


def plan_questions(plan: ImportPlan, replace: bool) -> list:
    """The questions the import asks before it changes anything, in order:
    ``('replace_changed', names)`` when cases get new values (their results
    are deleted) and ``('remove_all', count)`` when a replacement empties the
    list."""
    questions = []
    if plan.changed:
        questions.append(('replace_changed', list(plan.changed)))
    if replace and not plan.cases and plan.dropped:
        questions.append(('remove_all', len(plan.dropped)))
    return questions


def plan_json(plan: ImportPlan) -> dict:
    return {'parameters': [str(p) for p in plan.parameters], 'replace': bool(plan.replace),
            'cases': len(plan.cases), 'added': list(plan.added), 'unchanged': list(plan.unchanged),
            'changed': list(plan.changed), 'dropped': list(plan.dropped),
            'questions': [{'kind': k, 'cases': v} if k != 'remove_all' else {'kind': k, 'count': v}
                          for k, v in plan_questions(plan, plan.replace)]}


# --------------------------------------------------------------------------- the import file
def read_cases_file(file: str):
    """The cases table of an import file (.xlsx: Excel, any other name: CSV;
    first column the case names, first row the parameter names), checked as
    the Import dialog checks it. Raises :class:`BatchFileError`."""
    import numpy as np
    import pandas as pd

    if file.endswith('xlsx'):
        df = pd.read_excel(file, 0, header=0, index_col=0, na_filter=False, dtype=str)
    else:
        df = pd.read_csv(file, header=0, index_col=0, na_filter=False, dtype=str)

    df.columns = df.columns.str.strip()
    duplicates = set(df.columns[i] for i, duplicated in enumerate(df.columns.duplicated()) if duplicated)
    duplicates = duplicates.union(set(column[:column.find('.')] for column in df.columns if column.find('.') > 0))
    duplicates.discard('')
    if duplicates:
        raise BatchFileError('Input Error', 'Duplicated parameters - ' + ', '.join([f'"{d}"' for d in duplicates]))

    emptyColumns = [len(column) == 0 or column[:8] == 'Unnamed:' and column[0] == '.' for column in df.columns]
    for irow in range(len(df)):
        row = df.iloc[irow]
        name = df.index[irow].strip()
        for icol in range(len(row)):
            value = df.iat[irow, icol].strip()
            if value:
                if emptyColumns[icol]:
                    raise BatchFileError('Input Error', 'Parameter name is empty')
                if not name:
                    raise BatchFileError('Input Error', 'Case name is empty')

            try:
                number = float(value)
            except ValueError:
                if not value and (emptyColumns[icol] or not name):
                    df.iat[irow, icol] = ''
                else:
                    raise BatchFileError('Import Error', 'Value must be a float - ' + f'{name}:{df.columns[icol]}')
            else:
                if not math.isfinite(number):   # AJ BA P2-01: nan / inf refused
                    raise BatchFileError('Import Error',
                                         'Value must be a finite number - ' + f'{name}:{df.columns[icol]}')

    df = df.replace('', np.nan)
    df = df.dropna(how='all', axis=0)
    df = df.dropna(how='all', axis=1)

    df.index = df.index.str.strip()     # AJ BA P2-01: names collide after trimming
    duplicates = set(df.index[i] for i, duplicated in enumerate(df.index.duplicated()) if duplicated)
    if duplicates:
        raise BatchFileError('Input Error', 'Duplicated case names - ' + ', '.join([f'"{d}"' for d in duplicates]))

    for column in df.columns:
        if column[:8] == 'Unnamed:' or not column:
            raise BatchFileError('Input Error', 'Parameter name is empty')

    df.index = df.index.str.strip()
    if '' in df.index:
        raise BatchFileError('Input Error', 'Case name is empty')
    return df


def import_accept_refusal(cases, parameters, clear: bool) -> Optional[str]:
    """The Import dialog's OK check: None when the cases may be imported, else
    the text it shows (no file, no cases without Clear, other parameters
    without Clear)."""
    if cases is None:
        return 'Select file to import'
    # AJ BA P2-01: a file with no cases only replaces the list with Clear checked
    if cases.empty and not clear:
        return 'The file contains no cases. Check "Clear old cases" to empty the list.'
    if (parameters is not None and not parameters.empty and not clear
            and (set(parameters.tolist()) != set(cases.columns.tolist()))):
        return 'Invalid parameters. Required: ["' + '", "'.join(parameters) + '"]'
    return None


# --------------------------------------------------------------------------- the store
def stored_table(project):
    """The stored batch table (a DataFrame) or None."""
    return project.fileDB().getDataFrame(BATCH_KEY)


def stored_cases(project) -> tuple:
    """``(parameters, cases)`` as the list holds them after a load: the
    parameter names (None without a table) and name -> {parameter: text}."""
    df = stored_table(project)
    if df is None:
        return None, {}
    return list(df.columns), df.to_dict(orient='index')


def loaded_statuses(project, names) -> dict:
    """name -> SolverStatus of the stored statuses for the cases *names*, as a
    load shows them (a case stored RUNNING is shown ENDED)."""
    from foamflow.solver_status import SolverStatus
    stored = project.loadBatchStatuses()
    out = {}
    for name in names:
        status = None
        if statusName := stored.get(name):
            status = SolverStatus[statusName]
            if status == SolverStatus.RUNNING:
                status = SolverStatus.ENDED
        out[name] = status
    return out


def store_statuses(project, statuses: dict) -> None:
    """Store name -> SolverStatus (None is not stored)."""
    project.updateBatchStatuses({name: status.name for name, status in statuses.items() if status})


def remove_invalid_folders(facade, names) -> list:
    """FF-0870: the folders of names not in *names* removed; the failures as ``[{name, reason}]``
    (name None: the folder sweep reports no single case)."""
    return _failures([(None, facade.remove_invalid_cases(list(names)))])   # FA-A64-7: the failure text


def _failures(pairs) -> list:
    """FF-0870: (name, failure text) pairs as the structured list, the empty texts left out."""
    return [{'name': None if name is None else str(name), 'reason': text} for name, text in pairs if text]


def failure_text(failures: list) -> str:
    """FF-0870: the structured failures as the one warning text the window shows ('' when none)."""
    return '\n'.join(f['reason'] for f in failures or [])


def design_record(project):
    from foamflow.commands.run.design_record import readRecord
    return readRecord(project.fileDB(), BATCH_KEY)


def store_record(project, record):
    """Store *record* on the table; the record kept (None when it could not be written)."""
    from foamflow.commands.run.design_record import writeRecord
    if record is not None and not writeRecord(project.fileDB(), BATCH_KEY, record):
        record = None
    return record


def save_table(project, cases: dict):
    """Write the table of *cases* (a list change: delete, a hand edit); a
    design record is kept marked edited, removed when the list is empty.
    Returns the record now stored."""
    import pandas as pd
    from foamflow.commands.run.design_record import edited
    oldRecord = design_record(project)   # AK FU2: a hand edit marks the record
    project.fileDB().putDataFrame(BATCH_KEY, pd.DataFrame.from_dict(cases, orient='index'))
    return store_record(project, edited(oldRecord) if cases else None)


def apply_import_store(project, facade, plan: ImportPlan, hadCases: bool, statuses: dict) -> tuple:
    """The store side of an applied import plan, in the list's order: the
    table, its design record, the statuses of the cases kept (``statuses``:
    name -> SolverStatus of the list before), the folders of new, changed and
    dropped cases, the folders of names not in the table.
    Returns ``(record, kept statuses, failures)``: failures ``[{name, reason}]`` (FF-0870)."""
    import pandas as pd
    from foamflow.commands.run.design_record import recordAfterImport
    oldRecord = design_record(project)
    project.fileDB().putDataFrame(BATCH_KEY, pd.DataFrame.from_dict(plan.cases, orient='index'))
    record = store_record(project, recordAfterImport(oldRecord, plan, getattr(plan, 'design', None), hadCases))
    kept = {name: statuses.get(name) for name in plan.cases
            if name not in plan.changed and name not in plan.added}
    store_statuses(project, {name: kept.get(name) for name in plan.cases})
    failures = [(name, facade.remove_case(name)) for name in plan.removedFromDisk()]
    failures.append((None, facade.remove_invalid_cases(list(plan.cases.keys()))))
    return record, kept, _failures(failures)


async def delete_cases(project, facade, cases: dict, names, current) -> list:
    """Delete the cases *names* from *cases* (changed in place): the live case
    is loaded first when the loaded case is one of them; each case's status
    and folder are removed, in order. The table is not written here (the
    caller writes it with :func:`save_table`). Returns the failures ``[{name, reason}]`` (FF-0870)."""
    if current in names:
        await facade.load_live_case()
    failures = []
    for name in names:
        project.removeBatchStatus(name)
        del cases[name]
        failures.append((name, facade.remove_case(name)))
    return _failures(failures)


async def load_case(facade, case, initialize: bool = False) -> None:
    """Load the batch case *case* (a ``case_manager.BatchCase``; with
    *initialize*, set it up again: its results are deleted), then the reader
    and the mesh graphics."""
    from foamflow.base.graphic.graphics_db import GraphicsDB
    from foamflow.openfoam.openfoam_reader import OpenFOAMReader
    if initialize:
        await facade.load_batch_case(case).initialize()
    else:
        facade.load_batch_case(case)

    async with OpenFOAMReader() as reader:
        await reader.setupReader()

    await GraphicsDB().updatePolyMeshAll()


# --------------------------------------------------------------------------- FF-0361
# "Clear old cases" removes the folders (and results) of the cases the import
# drops, unchanged ones included; it was asked only when the list ended empty.
# A replacement that keeps some cases and drops others now asks too
# (``('remove_dropped', names)``). plan_questions above keeps its place (lines
# cited by the register); this one adds the question after its two.
_plan_questions_without_dropped = plan_questions


def plan_questions(plan: ImportPlan, replace: bool) -> list:     # noqa: F811
    """The questions the import asks before it changes anything, in order:
    ``('replace_changed', names)`` when cases get new values (their results
    are deleted), ``('remove_all', count)`` when a replacement empties the
    list, and ``('remove_dropped', names)`` when a replacement keeps cases but
    drops others (their folders and results are deleted)."""
    questions = _plan_questions_without_dropped(plan, replace)
    if replace and plan.cases and plan.dropped:
        questions.append(('remove_dropped', list(plan.dropped)))
    return questions


plan_questions.__wrapped__ = _plan_questions_without_dropped


# --------------------------------------------------------------------------- FF-0359 / FF-0360
# The facade answers None when a batch case cannot be loaded (it logs the
# reason). load_case went on: Initialize called .initialize() on None
# (AttributeError) and Load said nothing. A None is now refused with a message
# the window shows. load_case above keeps its place (line cited by the register).
LOAD_FAILED = 'Batch case "{0}" could not be loaded. The reason is in the log.'
_load_case_unchecked = load_case


async def load_case(facade, case, initialize: bool = False) -> None:     # noqa: F811
    """Load the batch case *case* (a ``case_manager.BatchCase``; with
    *initialize*, set it up again: its results are deleted), then the reader
    and the mesh graphics. A case the facade cannot load is refused
    (PreconditionFailed, reason ``load_failed``) before anything else."""
    from foamflow.base.graphic.graphics_db import GraphicsDB
    from foamflow.openfoam.openfoam_reader import OpenFOAMReader
    from ..errors import PreconditionFailed
    loaded = facade.load_batch_case(case)
    if loaded is None:
        name = getattr(case, 'name', None) or getattr(case, '_name', '')
        raise PreconditionFailed(LOAD_FAILED.format(name), reason='load_failed', name=str(name))
    if initialize:
        await loaded.initialize()

    async with OpenFOAMReader() as reader:
        await reader.setupReader()

    await GraphicsDB().updatePolyMeshAll()


load_case.__wrapped__ = _load_case_unchecked
