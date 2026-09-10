# -*- coding: utf-8 -*-
"""Small adapter for saved Results Workspace report definitions."""
from __future__ import annotations

import logging

from foamflow.base.report.report import ReportDefinition, ReportManager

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
    try:
        dialog.accepted.connect(lambda: saveReportDefinitionOptions(dialog))
    except Exception:
        logger.debug('report dialog has no accepted signal', exc_info=True)


def saveReportDefinitionOptions(dialog) -> None:
    definition = getattr(dialog, '_reportDefinition', None)
    if definition is None:
        return
    if hasattr(dialog, 'reportDefinitionOptions'):
        try:
            definition.options = dialog.reportDefinitionOptions()
            ReportManager.updateReportDefinition(definition)
        except Exception:
            logger.exception('failed to save report definition options')
