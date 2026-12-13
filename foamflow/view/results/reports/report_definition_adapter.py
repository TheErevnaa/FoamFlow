# -*- coding: utf-8 -*-
"""Small adapter for saved Results Workspace report definitions."""
from __future__ import annotations

import logging

from foamflow.base.report.report import ReportDefinition  # S6A: ReportManager below is the command route
from foamflow.view.results.not_saved import showNotSaved

logger = logging.getLogger(__name__)


def attachReportDefinition(dialog, definition: ReportDefinition | None) -> None:
    if definition is None:
        return
    dialog._reportDefinition = definition
    try:
        dialog.setWindowTitle(f'{dialog.windowTitle()} - {definition.name}')
    except Exception:
        pass
    if hasattr(dialog, 'applyReportDefinitionOptions'):
        try:
            dialog.applyReportDefinitionOptions(definition.options or {})
        except Exception:
            logger.exception('failed to apply report definition options')
            dialog._reportOptionsNotApplied = True      # OK must not overwrite them with defaults
            from foamflow.view.results.graphics import results_notice
            results_notice.tell('The saved report options could not be applied to this dialog; they are kept.')
    try:
        dialog.accepted.connect(lambda: saveReportDefinitionOptions(dialog))
    except Exception:
        logger.debug('report dialog has no accepted signal', exc_info=True)


def saveReportDefinitionOptions(dialog) -> None:
    definition = getattr(dialog, '_reportDefinition', None)
    if definition is None or getattr(dialog, '_reportOptionsNotApplied', False):
        return
    if hasattr(dialog, 'reportDefinitionOptions') and not _unchanged(dialog, definition):
        try:
            definition.options = {**(definition.options or {}), **dialog.reportDefinitionOptions()}  # FA-A51-1
            ReportManager.updateReportDefinition(definition)
        except Exception as exc:
            logger.exception('failed to save report definition options')
            showNotSaved(dialog, getattr(exc, 'cause', None) or exc)  # S6A: the store's own exception


def _unchanged(dialog, definition) -> bool:
    """True when the dialog's options equal the saved ones (D-25).

    Compute saves, and the dialog's accepted signal saves again; with nothing
    changed the second save would rewrite the same element (remove + add, a
    dirty CoreDB) once more.  An options() that raises is not "unchanged": the
    save path reports it.
    """
    try:
        saved = definition.options or {}
        # FA-A51-1: the save merges (Quantities keys the dialog does not own stay)
        return {**saved, **dialog.reportDefinitionOptions()} == saved
    except Exception:
        return False


class _CommandReportManager:
    """S6A (S6-1): the save writes through the command layer.

    ``saveReportDefinitionOptions`` keeps its register-cited lines; the name
    ``ReportManager`` there is this route, which calls
    ``results.reports.definition_options_save`` with the held definition (its
    options already merged by the dialog, FA-A51-1) -- one transaction, a
    duplicate name refused as ``conflict`` before anything is written.
    """

    @staticmethod
    def updateReportDefinition(definition) -> None:
        from foamflow.commands import session
        session().call('results.reports.definition_options_save', {
            'definition': {'uuid': str(definition.uuid), 'name': definition.name, 'kind': definition.kind,
                           'options': dict(definition.options or {})},
            'options': {}, 'force': True})


ReportManager = _CommandReportManager
