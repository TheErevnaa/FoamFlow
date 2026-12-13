# -*- coding: utf-8 -*-
"""Phase 4 (rep) additions to Results > Reports > Quantities.

* REP-19  "Units" in the Result box: the display unit of the definition
          (``displayUnit``), listing the units of the result's quantities;
          the table, the Last value, the export and the scene annotation
          show the converted values.  Saved with the definition.
* REP-16  Auto-save (export form): after every Compute the table is written
          (overwrite) or its rows appended with their time (append) to the
          chosen file, default ``<case>/postProcessing/reports/<name>.<ext>``.
* REP-20  "Show in scene": adds ``<name>: {report:<name>}`` to the displayed
          graphic's annotations; every Compute updates it (report_annotation).
* REP-15  Time "Range" exports one row per time (it ticks Over time).
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from PySide6.QtWidgets import QComboBox, QLabel, QPushButton, QTableWidgetItem

from foamflow.view.results.reports import quantity_compute as qc
from foamflow.view.results.workspace.quantities_page import QuantitiesPage
from foamflow.view.widgets.layout_items import layoutAt

logger = logging.getLogger(__name__)


def _annotation():
    from foamflow.view.results.graphics import report_annotation
    return report_annotation


# ---- construction ---------------------------------------------------------- #
_buildDefinitionBoxBeforeP4 = QuantitiesPage._buildDefinitionBox


def _buildDefinitionBoxP4(self):
    _buildDefinitionBoxBeforeP4(self)
    head = layoutAt(self._definitionBox.layout(), 0)
    at = head.indexOf(self._compute)
    self._unitLabel = QLabel(self.tr('Units'))
    self._unitCombo = QComboBox()
    self._unitCombo.setObjectName('results.quantities.displayUnit')
    self._unitCombo.setToolTip(self.tr('Show this result in another unit (the computed values are SI)'))
    self._unitCombo.activated.connect(lambda i: self.setDisplayUnit(str(self._unitCombo.itemData(i) or '')))
    self._showInScene = QPushButton(self.tr('Show in scene'))
    self._showInScene.setObjectName('results.quantities.showInScene')
    self._showInScene.setToolTip(self.tr('Add this report value to the displayed graphic as an annotation '
                                         'that follows every Compute'))
    self._showInScene.clicked.connect(lambda _c=False: self.showInScene())
    head.insertWidget(at, self._showInScene)
    head.insertWidget(at, self._unitCombo)
    head.insertWidget(at, self._unitLabel)


QuantitiesPage._buildDefinitionBox = _buildDefinitionBoxP4


# ---- REP-19: display unit -------------------------------------------------- #
def syncUnitCombo(self, result=None):
    combo = getattr(self, '_unitCombo', None)
    if combo is None:
        return
    e = self._current
    unit = str((e.options.get('displayUnit') if e else '') or '')
    si = getattr(result, 'si', None) or result
    choices = qc.unitChoices(qc.resultUnits(si)) if si is not None else [('', 'SI (as computed)')]
    if unit and unit not in [u for u, _t in choices]:
        choices.append((unit, unit))
    combo.blockSignals(True)
    combo.clear()
    for u, text in choices:
        combo.addItem(text, u)
    combo.setCurrentIndex(max(0, combo.findData(unit)))
    combo.blockSignals(False)


def setDisplayUnit(self, unit: str):
    """Show the current definition in ``unit`` ('' = SI) and save the choice
    (through the export form, which edits the definition's options).  The
    saved Last value keeps the unit of its Compute until the next Compute."""
    e = self._current
    if e is None or self._exportForm is None:
        return None
    self._exportForm.set('displayUnit', unit or '')
    result = self._results_by_name.get(e.name)
    converted = None
    if result is not None:
        converted = qc.convertResult(getattr(result, 'si', None) or result, unit or '')
        self._results_by_name[e.name] = converted
        if converted.lastValue:
            self._lastValues[e.name] = converted.lastValue
            row = self._definitions.currentRow()
            if 0 <= row < self._definitions.rowCount():
                self._definitions.setItem(row, 3, QTableWidgetItem(converted.lastValue))
            _annotation().notify(e.name, converted.lastValue)
        self.showResult(converted)
    self._saveCurrent()
    self.syncUnitCombo(converted)
    return converted


_selectBeforeP4 = QuantitiesPage._select


def _selectP4(self, entry):
    _selectBeforeP4(self, entry)
    if entry is not None:
        self.syncUnitCombo(self._results_by_name.get(entry.name))
        # FA-A52-2: a function-object definition stores none of the export
        # settings, the case-report flag or the display unit, and the case
        # report never reads it: those controls are not shown for it
        dead = entry.kind == 'functionObject'
        for widget in (self._exportForm, self._include,
                       getattr(self, '_unitCombo', None), getattr(self, '_unitLabel', None)):
            if widget is not None:
                widget.setHidden(dead)


QuantitiesPage._select = _selectP4
QuantitiesPage.syncUnitCombo = syncUnitCombo
QuantitiesPage.setDisplayUnit = setDisplayUnit


# ---- REP-15: a range exports its series ------------------------------------ #
_formChangedBeforeP4 = QuantitiesPage._formChanged


def _formChangedP4(self, key):
    _formChangedBeforeP4(self, key)
    e = self._current
    if e is not None and key == 'timeMode' and e.options.get('timeMode') == 'range'             and self._exportForm is not None:
        self._exportForm.set('overTime', 'True')


QuantitiesPage._formChanged = _formChangedP4


# ---- REP-16: auto-save ----------------------------------------------------- #
def autoSavePath(self, entry) -> Optional[Path]:
    o = entry.options
    ext = qc.EXPORT_EXT.get(o.get('exportFormat') or 'csv', 'csv')
    text = str(o.get('autoSavePath') or '').strip()
    root = qc.caseRoot()
    if not text:
        return (root / 'postProcessing' / 'reports' / f'{entry.name}.{ext}') if root else None
    path = Path(text)
    if not path.is_absolute():
        if root is None:
            return None
        path = root / path
    return path


def _precision(o) -> int:
    try:
        return int(float(o.get('exportPrecision') or 6))
    except ValueError:
        return 6


def autoSave(self, entry, result) -> Optional[Path]:
    """Write ``result`` as ``entry``'s export settings say (after a Compute)."""
    o = entry.options
    path = self.autoSavePath(entry)
    if path is None:
        self._status.setText(self.tr('Auto-save: no case is open, so there is no folder to write to.'))
        return None
    fmt = o.get('exportFormat') or 'csv'
    overTime = qc.flag(o.get('overTime'), False)
    headers, units, rows = result.exportTable(overTime)
    append = (o.get('autoSaveMode') or 'overwrite') == 'append'
    if append and not (overTime and result.series):
        headers, units = ['Time'] + list(headers), ['s'] + list(units)
        rows = [[result.time] + list(r) for r in rows]
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if append and path.exists() and path.stat().st_size > 0:
            body = qc.exportText(headers, units, rows, fmt_=fmt, precision=_precision(o),
                                 header=False, unitsRow=False)
            if fmt == 'md':
                body = ''.join(body.splitlines(True)[2:])
            with open(path, 'a', encoding='utf-8', newline='\n') as f:
                f.write(body)
        else:
            text = qc.exportText(headers, units, rows, fmt_=fmt, precision=_precision(o),
                                 header=qc.flag(o.get('exportHeader'), True),
                                 unitsRow=qc.flag(o.get('exportUnits'), True))
            from foamflow.view.results.reports import report_runner
            report_runner.writeTextFile(path, text)
    except OSError as exc:
        self._status.setText(self.tr('Auto-save failed: {0}').format(exc))
        return None
    note = self.tr('Auto-saved to {0}').format(path) + _exportPrecision.noteFor(o, qc.caseRoot())  # R5-REP-02
    self._status.setText('\n'.join(t for t in (self._status.text(), note) if t))
    return path


QuantitiesPage.autoSavePath = autoSavePath
QuantitiesPage.autoSave = autoSave


# ---- REP-20: show the value in the scene ----------------------------------- #
def showInScene(self) -> bool:
    e = self._current
    if e is None:
        return False
    view = None
    try:
        getter = getattr(self._workspace, '_currentViewOrWarn', None)
        view = getter() if callable(getter) else None
    except Exception:
        logger.debug('quantities: no view for the annotation', exc_info=True)
    reason = _annotation().addReportLine(view, e.name) if view is not None else \
        self.tr('Open a graphic first: the value is shown in its scene.')
    if reason:
        self._status.setText(reason)
        return False
    value = self._lastValues.get(e.name) or e.options.get('lastValue')
    if value:
        _annotation().notify(e.name, value)
    self._status.setText(self.tr('The scene shows {0}; it follows every Compute.').format(e.name))
    return True


QuantitiesPage.showInScene = showInScene


# ---- after a Compute --------------------------------------------------------- #
_computeCurrentBeforeP4 = QuantitiesPage.computeCurrent


async def _computeCurrentP4(self):
    e = self._current
    result = await _computeCurrentBeforeP4(self)
    if result is None or e is None:
        return result
    if self._current is e:
        self.syncUnitCombo(result)
    if result.lastValue:
        _annotation().notify(e.name, result.lastValue)
    if qc.flag(e.options.get('autoSave'), False):
        self.autoSave(e, result)
    return result


QuantitiesPage.computeCurrent = _computeCurrentP4


from foamflow.services.results_api import export_precision as _exportPrecision  # noqa: E402  R5-REP-02


# ---- FF-0467 (step 4 S4, 2026-11-20): leaving Range gives Over time back ---- #
# REP-15 ticks Over time when the time mode becomes Range; leaving Range left it
# ticked, so Copy and Export refused the single-time table.  The Over time the
# definition had before Range is remembered and set again when the mode leaves
# Range (unticked when it was stored as Range, so nothing was remembered).
# Appended: the lines above are register-cited (FF-H712).
_formChangedNotRestoringOverTime = QuantitiesPage._formChanged
_selectNotRecordingTimeMode = QuantitiesPage._select


def _selectRecordingTimeMode(self, entry):
    _selectNotRecordingTimeMode(self, entry)
    if entry is not None:
        self.__dict__.setdefault('_timeModeShown', {})[entry.name] = entry.options.get('timeMode')


def _formChangedRestoringOverTime(self, key):
    e = self._current
    if e is None or key != 'timeMode':
        return _formChangedNotRestoringOverTime(self, key)
    shown = self.__dict__.setdefault('_timeModeShown', {})
    kept = self.__dict__.setdefault('_overTimeBeforeRange', {})
    previous, mode = shown.get(e.name), e.options.get('timeMode')
    shown[e.name] = mode
    if mode == 'range' and previous != 'range':
        kept[e.name] = str(e.options.get('overTime', 'False'))
    out = _formChangedNotRestoringOverTime(self, key)
    if previous == 'range' and mode != 'range' and self._exportForm is not None:
        self._exportForm.set('overTime', kept.pop(e.name, 'False'))
    return out


_selectRecordingTimeMode.__name__ = '_select'
_selectRecordingTimeMode.__wrapped__ = _selectNotRecordingTimeMode
_formChangedRestoringOverTime.__name__ = '_formChanged'
_formChangedRestoringOverTime.__wrapped__ = _formChangedNotRestoringOverTime
QuantitiesPage._select = _selectRecordingTimeMode
QuantitiesPage._formChanged = _formChangedRestoringOverTime
