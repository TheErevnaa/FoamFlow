# -*- coding: utf-8 -*-
"""Results > Reports > Quantities, the R11.26 corrections (loaded with the page).

* RG-107  Rename is off until a quantity is selected; an empty table says how to start.
* RG-140  the result table keeps one height and the page keeps its place when Compute
          fills it; a missing input is told at its row.
* RG-142  values are shown with the digits of the Precision field; a long Last value
          wraps and is whole in its tooltip.
"""
from __future__ import annotations

import logging
import re

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QLabel, QScrollArea

from foamflow.view.results.reports import quantity_compute as qc
from foamflow.view.results.workspace import quantities_page as _page
from foamflow.view.results.workspace.quantities_page import QuantitiesPage
from foamflow.view.results.workspace.quantities_page_p4 import _precision

logger = logging.getLogger(__name__)

RESULT_ROWS = 6         # rows the result table always has room for
_NUMBER = re.compile(r'(?<![\w.])[-+]?\d+\.\d+(?:[eE][-+]?\d+)?(?![\w.])')

# the row a refusal of the computation belongs to
REFUSED_ROW = {'Choose at least one surface.': ('surfaces',), 'Choose a field.': ('field',),
               'Choose at least one field.': ('fields', 'field'), 'Choose the patches.': ('patches', 'boundaries'),
               'Choose the boundaries.': ('boundaries',), 'Choose a volume.': ('volumeId', 'over'),
               'Choose a cell zone.': ('volumeId', 'over'), 'Choose a function object.': ('fo', 'functionObject')}


def _digitsText(value: float, digits: int) -> str:
    """``value`` with ``digits`` significant digits; a whole part below ten million is never cut (101325)."""
    if 10 ** digits <= abs(value) < 1e7:
        return f'{value:.0f}'
    return f'{value:.{digits}g}'


def shortNumbers(text: str, digits: int) -> str:
    """Every decimal number in ``text`` with at most ``digits`` significant digits."""
    return _NUMBER.sub(lambda m: _digitsText(float(m.group(0)), digits), str(text or ''))


# ------------------------------------------------------------------ RG-142: the chosen digits
_digits = [None]
_fullValue = _page.formatValue


def _shownValue(value):
    if _digits[0] is not None and isinstance(value, float) and qc.fmt(value) not in ('nan', 'undefined'):
        return _digitsText(value, _digits[0])
    return _fullValue(value)


_page.formatValue = _shownValue
_showResultFull = QuantitiesPage.showResult


def _showResult(self, result):
    _digits[0] = _precision(self._current.options) if self._current is not None else None
    try:
        _showResultFull(self, result)
    finally:
        _digits[0] = None
    summary = self._summary.text()
    if summary and self._current is not None:
        self._summary.setText(shortNumbers(summary, _precision(self._current.options)))


def _syncDefinitions(self) -> None:
    table = self._definitions
    for i, entry in enumerate(self._entries[:table.rowCount()]):
        item = table.item(i, 3)
        if item is None:
            continue
        short = shortNumbers(item.text(), _precision(entry.options))
        if short != item.text():
            item.setText(short)
        for column in range(table.columnCount()):
            cell = table.item(i, column)
            if cell is not None:
                cell.setToolTip(cell.text())
    table.resizeRowsToContents()
    self._renameButton.setEnabled(self._current is not None)            # RG-107
    self._startHint.setVisible(not self._entries)


# ------------------------------------------------------------------ RG-140: a page that stays
_buildDefinitionBoxMoving = QuantitiesPage._buildDefinitionBox
_buildCollectorsNoHint = QuantitiesPage._buildCollectors


def _buildCollectors(self):
    _buildCollectorsNoHint(self)
    hint = self._startHint = QLabel(self.tr('No quantities yet. Choose New, pick a type, then press Compute.'))
    hint.setObjectName('results.quantities.startHint')
    hint.setWordWrap(True)
    hint.setProperty('muted', True)
    self._collectorsBox.layout().insertWidget(1, hint)
    self._renameButton.setEnabled(False)


def _buildDefinitionBox(self):
    _buildDefinitionBoxMoving(self)
    table, lay = self._results, self._definitionBox.layout()
    row = table.verticalHeader().defaultSectionSize()
    table.setFixedHeight(table.horizontalHeader().sizeHint().height() + RESULT_ROWS * row + 4)
    for widget in (self._summary, self._status):        # what Compute writes comes after the table,
        lay.removeWidget(widget)                        # so nothing above it moves
    at = lay.indexOf(table) + 1
    lay.insertWidget(at, self._summary)
    lay.insertWidget(at + 1, self._status)


# ------------------------------------------------------------------ RG-140: told at the row
def clearRowMark(self) -> None:
    label, self._rowMark = getattr(self, '_rowMark', None), None
    if label is not None:
        try:
            label.setParent(None)
            label.deleteLater()
        except RuntimeError:            # the form it stood in is gone
            pass


def markRefusedRow(self, text: str) -> bool:
    form = self._form
    keys = REFUSED_ROW.get(str(text).strip())
    if form is None or keys is None:
        return False
    for row, holder, _sync in form._rows:
        if (row.key in keys or any(k in keys for k in row.keys or ())) and not holder.isHidden():
            from foamflow.view.theming.live import setTone
            label = QLabel(text)
            label.setObjectName('results.quantities.rowMessage')
            label.setWordWrap(True)
            setTone(label, 'danger')
            form._lay.insertWidget(form._lay.indexOf(holder) + 1, label)
            self._rowMark = label
            scroll = self.findChild(QScrollArea, 'results.quantities.scroll')
            if scroll is not None:
                QTimer.singleShot(0, label, lambda: scroll.ensureWidgetVisible(holder))
            return True
    return False


_computeMoving = QuantitiesPage.computeCurrent


async def _compute(self):
    if not isinstance(self, QuantitiesPage):        # a stand-in without the page's widgets
        return await _computeMoving(self)
    clearRowMark(self)
    bar = self.findChild(QScrollArea, 'results.quantities.scroll').verticalScrollBar()
    place = bar.value()
    result = await _computeMoving(self)
    _syncDefinitions(self)
    if result is None and markRefusedRow(self, self._status.text()):
        return result
    bar.setValue(place)
    QTimer.singleShot(0, bar, lambda: bar.setValue(place))      # after the rebuilt form is laid out
    return result


# ------------------------------------------------------------------ in step with the table
_refreshPlain = QuantitiesPage.refresh
_selectPlain = QuantitiesPage._select


def _refresh(self, select=None):
    out = _refreshPlain(self, select)
    _syncDefinitions(self)
    return out


def _select(self, entry):
    clearRowMark(self)
    _selectPlain(self, entry)
    self._renameButton.setEnabled(entry is not None)
    if self._form is not None:
        self._form.changed.connect(lambda *_: clearRowMark(self))
    if self._exportForm is not None:
        self._exportForm.changed.connect(lambda key: _precisionChanged(self, key))


def _precisionChanged(self, key) -> None:
    if key == 'exportPrecision' and self._result is not None:
        self.showResult(self._result)
        _syncDefinitions(self)


for _name, _fn in (('showResult', _showResult), ('_buildDefinitionBox', _buildDefinitionBox),
                   ('_buildCollectors', _buildCollectors), ('computeCurrent', _compute), ('refresh', _refresh),
                   ('_select', _select)):
    _old = getattr(QuantitiesPage, _name)
    _fn.__name__, _fn.__qualname__ = _name, f'QuantitiesPage.{_name}'
    _fn.__wrapped__ = getattr(_old, '__wrapped__', _old) if _name == 'computeCurrent' else _old
    setattr(QuantitiesPage, _name, _fn)
del _name, _fn, _old
