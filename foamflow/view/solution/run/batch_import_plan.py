#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""AJ BA: a batch import is validated and planned whole before anything changes.

P0-02  an incoming case whose normalized parameter values equal the saved case is
       kept with its status and its results; a changed case is a replacement the
       user confirms; the batch table is written first and case directories are
       removed only after the table is saved.
P2-01  names are trimmed before the collision check, nonfinite or non-numeric
       values are refused, and a replacement that would leave the list empty
       needs an explicit confirmation.
"""

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QMessageBox

from widgets.async_message_box import AsyncMessageBox

# S4-6: the plan, its checks and its questions are the rules of run.doe.import /
# run.batch.file.import (foamflow/commands/run/batch.py); the names stay here.
from foamflow.commands.run import batch as _batch
from foamflow.commands.run.batch import BatchImportError, ImportPlan  # noqa: F401  (re-exported)

normalizedValue = _batch.normalized_value
sameCase = _batch.same_case
buildImportPlan = _batch.build_import_plan


def _tr(text):
    return QCoreApplication.translate('BatchImportPlan', text)


async def _askPlanQuestions(parent, plan, replace) -> bool:
    """Ask the plan's questions (rules.plan_questions) in order; False at the first No.
    FF-0361: with "Clear old cases" the dropped cases are named and asked about before
    their folders and results are deleted."""
    for kind, value in _batch.plan_questions(plan, replace):
        if kind == 'replace_changed':
            confirm = await AsyncMessageBox().question(
                parent, _tr('Replace Batch Cases'),
                _tr('These cases have new parameter values. Their results will be deleted:\n')
                + ', '.join(value) + _tr('\n\nReplace them?'))
        elif kind == 'remove_dropped':
            confirm = await AsyncMessageBox().question(
                parent, _tr('Remove Batch Cases'),
                _tr('"Clear old cases" is checked. These cases are not in the import; they and their '
                    'results will be deleted:\n') + ', '.join(str(v) for v in value) + _tr('\n\nRemove them?'))
        else:
            confirm = await AsyncMessageBox().question(
                parent, _tr('Remove All Batch Cases'),
                _tr('The file contains no cases. All {0} batch cases and their results will be deleted.\n\n'
                    'Remove them?').format(value))
        if confirm != QMessageBox.StandardButton.Yes:
            return False
    return True


async def importBatchCases(parent, batchList, df, replace, loadLiveCase=None, design=None) -> bool:
    """Validate, confirm and apply one import. On any refusal or failure the list,
    the saved table, the statuses and the case directories are left as they were."""
    try:
        plan = batchList.planImport(df, replace)
        plan.design = dict(design) if design else None   # AK FU2: stored with the table
    except BatchImportError as e:
        await AsyncMessageBox().information(parent, _tr('Import Error'), str(e))
        return False

    # S4-6: the questions are the plan's (rules.plan_questions; run.*.import refuses
    # without confirm=true where a question would be asked)
    if not await _askPlanQuestions(parent, plan, replace):
        return False

    if loadLiveCase is not None:
        await loadLiveCase()

    try:
        batchList.applyImportPlanLocal(plan)
    except Exception as e:
        await AsyncMessageBox().information(
            parent, _tr('Import Error'), _tr('The batch cases could not be saved - {0}').format(e))
        return False

    return True


# ---- VF3: the import is applied by run.batch.file.import / run.doe.import ----------------------------
# The window plans the import and asks its questions as before (its own boxes, its own words); a Yes is
# the operation's confirm. The operation then reads the file again (Import; it loads the live case
# first) or generates the same design again (Generate Samples: one seed, one generator), writes the
# table, its design record and the kept statuses, and removes the folders of new, changed and dropped
# cases; the list shows the plan with what the operation kept (BatchCaseList.showImported). With no
# project open, or a frame that came from neither dialog, the old body runs (importBatchCasesLocal).
def _doeVariables(dialog) -> list:
    tbl = dialog._ui.tblVars
    rows = []
    for r in range(tbl.rowCount()):
        levels = tbl.item(r, 3)
        rows.append({'name': tbl.item(r, 0).text(), 'min': tbl.item(r, 1).text(), 'max': tbl.item(r, 2).text(),
                     'levels': levels.text() if levels else None, 'scale': tbl.cellWidget(r, 4).currentText()})
    for row in rows:
        if row['levels'] is None:
            del row['levels']
    return rows


def _importRoute(parent, replace):
    """(operation, params) of the dialog the frame came from, or None."""
    from foamflow.coredb import coredb
    if not coredb.loaded():
        return None
    from .batch_cases_import_dialog import BatchCasesImportDialog
    from .doe_dialog import DoEDialog
    dialog = getattr(parent, '_dialog', None)
    if isinstance(dialog, BatchCasesImportDialog) and dialog._ui.file.text():
        return 'run.batch.file.import', {'path': dialog._ui.file.text(), 'clear': bool(replace)}
    if isinstance(dialog, DoEDialog):
        return 'run.doe.import', {'variables': _doeVariables(dialog), 'method': dialog._designMethod(),
                                  'samples': dialog._samples(), 'clear': bool(replace)}
    return None


async def _importBatchCases_routed(parent, batchList, df, replace, loadLiveCase=None, design=None) -> bool:
    route = _importRoute(parent, replace)
    if route is None:
        return await importBatchCasesLocal(parent, batchList, df, replace, loadLiveCase, design)

    try:
        plan = batchList.planImport(df, replace)
        plan.design = dict(design) if design else None   # AK FU2: stored with the table
    except BatchImportError as e:
        await AsyncMessageBox().information(parent, _tr('Import Error'), str(e))
        return False

    if not await _askPlanQuestions(parent, plan, replace):
        return False

    from foamflow.commands import session
    op, params = route
    try:
        # the window's Yes (or no question) is the operation's confirm; run.batch.file.import
        # loads the live case itself, as loadLiveCase did
        result = await session().call_async(op, dict(params, confirm=True))
    except Exception as e:
        await AsyncMessageBox().information(
            parent, _tr('Import Error'), _tr('The batch cases could not be saved - {0}').format(e))
        return False

    batchList.showImported(plan, result)
    return True


importBatchCasesLocal = importBatchCases
_importBatchCases_routed.__wrapped__ = importBatchCases
importBatchCases = _importBatchCases_routed
