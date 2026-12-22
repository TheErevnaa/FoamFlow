#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Results > Plots editor: the P4 capability controls.

``install(editor)`` adds them to the existing sections of ``PlotEditor``
(called from ``PlotBuilderMixin._bindAutosave`` before its signal sweep, so
every control autosaves like its neighbours):

    3 · Y axis       Y range (the export block's Y range row, moved here: it
                     always drew the live preview too), Y numbers   PLOT-10
    4 · X axis       X title, Log X, X range (moved likewise), X numbers
                                                                    PLOT-10/11
    5 · Times        Over the times (overlay / mean / rms), window  PLOT-26
    7 · Appearance   Chart (lines / bars / pie / box / polar) and the polar
                     rows, decimals, font, tick labels, ticks, tick marks,
                     minor ticks, statistics                        PLOT-11/22/23/25
    preview          the statistics table under it                  PLOT-25
    actions          "Data table" (the plotted series as a table)   PLOT-24
    Along a curve    "Trace a pathline" fills the curve's points with the
                     trajectory from a seed point                   PLOT-20

``options(editor)`` / ``applyOptions(editor, options)`` are the stored
option round trip (keys: ``plot_chart_options.DEFAULTS``).
"""
from __future__ import annotations

import logging
import math

import numpy as np
import pandas as pd

from foamflow.view.widgets.narrow_widgets import WrapCheckBox
import qasync
from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QPushButton, QTableView, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from foamflow.base.plot import plot_labels, plot_chart_options as chart_options
from foamflow.base.plot import plot_stats
from foamflow.base.plot.plot_pathline import DIRECTIONS, tracePathline
from foamflow.view.results.plots import plot_input_checks
from foamflow.view.widgets.layout_items import childLayouts, layoutAt

logger = logging.getLogger(__name__)


# ------------------------------------------------------------------ helpers
def _combo(name, items, tr):
    combo = QComboBox()
    combo.setObjectName(name)
    for key, label in items:
        combo.addItem(tr(label), key)
    return combo


def _setCombo(combo, value):
    index = combo.findData(value)
    combo.setCurrentIndex(index if index >= 0 else 0)


def _formOf(widget) -> QFormLayout | None:
    """The QFormLayout directly under the group box that holds ``widget``."""
    parent = widget.parentWidget()
    while parent is not None:
        lay = parent.layout()
        stack = [lay] if lay is not None else []
        while stack:
            current = stack.pop()
            if isinstance(current, QFormLayout):
                row, _role = current.getWidgetPosition(widget)
                if row >= 0:
                    return current
            stack.extend(childLayouts(current))
        parent = parent.parentWidget()
    return None


def _moveRangeRow(exportForm: QFormLayout, edits, target: QFormLayout, label: str):
    """Take the export block's ``<X|Y> range`` row (an HBox of two edits) out
    of ``exportForm`` and put the same two edits in ``target`` under ``label``."""
    for row in range(exportForm.rowCount()):
        item = exportForm.itemAt(row, QFormLayout.ItemRole.FieldRole)
        lay = item.layout() if item is not None else None
        if lay is not None and lay.indexOf(edits[0]) >= 0:
            taken = exportForm.takeRow(row)
            old = taken.labelItem.widget() if taken.labelItem is not None else None
            if old is not None:
                old.hide()
                old.deleteLater()
            for edit in edits:
                lay.removeWidget(edit)
            break
    host = QWidget()
    box = QHBoxLayout(host)
    box.setContentsMargins(0, 0, 0, 0)
    for edit in edits:
        box.addWidget(edit)
    target.addRow(label, host)
    return host


def _float(text, what='Time statistics window'):
    raw = (text or '').strip().lower()
    if raw in ('', 'auto'):
        return None
    try:
        value = float(raw)
    except ValueError:
        value = math.nan
    if not math.isfinite(value):   # FF-0817: a refusal that names the box, not a bare float() error
        raise ValueError(f'{what}: "{text}" is not a time. Enter a number or auto.')
    return value


def _whole(stored, default) -> int:
    """A stored whole-number option; FF-0817: text that is not a finite number falls back to the default."""
    try:
        value = float(stored)
    except (TypeError, ValueError):
        value = math.nan
    return int(value) if math.isfinite(value) else int(float(default))


# ------------------------------------------------------------------ install
def install(editor):
    tr = editor.tr
    p4 = editor.__dict__.setdefault('_p4', {})

    # 3 · Y axis: range and number format
    yForm = _formOf(editor._yLabel)
    exportForm = editor._body.findChild(QGroupBox, 'results.plots.export').layout()
    p4['yRange'] = _moveRangeRow(exportForm, [editor._ranges['y0'], editor._ranges['y1']],
                                 yForm, tr('Y range (min, max)'))
    for key in ('y0', 'y1'):
        editor._ranges[key].setToolTip(tr('Live chart and image: a number, or auto'))
    p4['yfmt'] = _combo('results.plots.yFormat', chart_options.NUMBER_FORMATS, tr)
    yForm.addRow(tr('Y numbers'), p4['yfmt'])

    # 4 · X axis: title, log, range, number format
    xForm = _formOf(editor._reverseX)
    p4['xl'] = QLineEdit('')
    p4['xl'].setObjectName('results.plots.xLabel')
    p4['xl'].setPlaceholderText(tr('automatic'))
    xForm.addRow(tr('X title'), p4['xl'])
    p4['logx'] = QCheckBox(tr('Logarithmic'))
    p4['logx'].setObjectName('results.plots.logX')
    xForm.addRow(tr('Log X'), p4['logx'])
    p4['xRange'] = _moveRangeRow(exportForm, [editor._ranges['x0'], editor._ranges['x1']],
                                 xForm, tr('X range (min, max)'))
    for key in ('x0', 'x1'):
        editor._ranges[key].setToolTip(tr('Live chart and image: a number, or auto'))
    p4['xfmt'] = _combo('results.plots.xFormat', chart_options.NUMBER_FORMATS, tr)
    xForm.addRow(tr('X numbers'), p4['xfmt'])

    # 5 · Times: mean / rms over the plotted times
    p4['tavg'] = _combo('results.plots.timeStat', chart_options.TIME_STATS, tr)
    p4['tavg'].setToolTip(tr('With several times: draw their time-averaged mean and / or the '
                             'rms fluctuation √(⟨y²⟩−⟨y⟩²) instead of one curve per time'))
    editor._timesForm.addRow(tr('Over the times'), p4['tavg'])
    window = QWidget()
    span = QHBoxLayout(window)
    span.setContentsMargins(0, 0, 0, 0)
    p4['tw0'] = QLineEdit('auto')
    p4['tw0'].setObjectName('results.plots.timeStat.from')
    p4['tw1'] = QLineEdit('auto')
    p4['tw1'].setObjectName('results.plots.timeStat.to')
    span.addWidget(p4['tw0'])
    span.addWidget(p4['tw1'])
    p4['window'] = window
    editor._timesForm.addRow(tr('Average from · to [s]'), window)
    editor._times.currentIndexChanged.connect(lambda *_: syncRows(editor))
    p4['tavg'].currentIndexChanged.connect(lambda *_: syncRows(editor))

    # 7 · Appearance: chart kind, polar, decimals, font, ticks, statistics
    appForm = _formOf(editor._grid)
    p4['chart'] = _combo('results.plots.chart', chart_options.CHART_KINDS, tr)
    p4['chart'].setToolTip(tr('Bars: one group per X value. Pie: the first series, one wedge '
                              'per X value. Box: the spread of each series. Polar: X is the '
                              'angle in degrees (e.g. "Around a wall" with the angle on X).'))
    appForm.insertRow(0, tr('Chart'), p4['chart'])
    p4['polr0'] = QLineEdit('auto')
    p4['polr0'].setObjectName('results.plots.polar.r0')
    p4['polr0'].setToolTip(tr('The value at the centre of the polar plot (radial origin): '
                              'a number, or auto'))
    appForm.insertRow(1, tr('Radius at the centre'), p4['polr0'])
    p4['polzero'] = _combo('results.plots.polar.zero', chart_options.POLAR_ZERO, tr)
    appForm.insertRow(2, tr('0° points'), p4['polzero'])
    p4['polcw'] = QCheckBox(tr('Clockwise'))
    p4['polcw'].setObjectName('results.plots.polar.clockwise')
    appForm.insertRow(3, tr('Angle sense'), p4['polcw'])
    p4['ndec'] = plot_input_checks.CheckedSpin(minimum=0, maximum=10)
    p4['ndec'].setObjectName('results.plots.decimals')
    p4['ndec'].setValue(3)
    appForm.addRow(tr('Decimals'), p4['ndec'])
    p4['font'] = _combo('results.plots.font', chart_options.FONTS, tr)
    appForm.addRow(tr('Font'), p4['font'])
    p4['tickfs'] = plot_input_checks.CheckedSpin(minimum=0, maximum=72)
    p4['tickfs'].setObjectName('results.plots.tickSize')
    p4['tickfs'].setSpecialValueText(tr('as the font size'))
    appForm.addRow(tr('Tick labels size'), p4['tickfs'])
    p4['nticks'] = plot_input_checks.CheckedSpin(minimum=0, maximum=30)
    p4['nticks'].setObjectName('results.plots.ticks')
    p4['nticks'].setSpecialValueText(tr('automatic'))
    appForm.addRow(tr('Ticks per axis (at most)'), p4['nticks'])
    p4['tickdir'] = _combo('results.plots.tickDirection', chart_options.TICK_DIRECTIONS, tr)
    appForm.addRow(tr('Tick marks'), p4['tickdir'])
    p4['minor'] = QCheckBox(tr('Minor ticks'))
    p4['minor'].setObjectName('results.plots.minorTicks')
    appForm.addRow(tr('Minor'), p4['minor'])
    p4['stats'] = WrapCheckBox(tr('Min, max, mean, rms under the plot'))
    p4['stats'].setObjectName('results.plots.showStats')
    appForm.addRow(tr('Statistics'), p4['stats'])
    p4['chart'].currentIndexChanged.connect(lambda *_: syncRows(editor))
    p4['xfmt'].currentIndexChanged.connect(lambda *_: syncRows(editor))
    p4['yfmt'].currentIndexChanged.connect(lambda *_: syncRows(editor))
    p4['stats'].toggled.connect(lambda *_: updateStats(editor))

    # the statistics table under the preview
    body = editor._body.layout()
    table = QTableWidget(0, len(plot_stats.STAT_COLUMNS))
    table.setObjectName('results.plots.stats')
    table.setHorizontalHeaderLabels([tr(c) for c in plot_stats.STAT_COLUMNS])
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    table.setMaximumHeight(160)
    table.hide()
    body.insertWidget(body.indexOf(editor._preview) + 1, table)
    p4['statsTable'] = table

    # "Data table" in the action row
    actions = editor._body.findChild(QWidget, 'results.plots.actions')
    button = QPushButton(tr('Data table'))
    button.setObjectName('results.plots.dataTable')
    button.setToolTip(tr('The plotted series as a table (copy to a spreadsheet)'))
    button.clicked.connect(lambda: showDataTable(editor))
    if actions is not None and actions.layout() is not None:
        actions.layout().addWidget(button)
    p4['tableButton'] = button

    # "Along a curve": trace a pathline into the points
    p4['pathline'] = PathlineRow(editor)
    curveForm = layoutAt(editor._tabs['curve'].layout(), 0)
    curveForm.addRow(tr('From a pathline'), p4['pathline'])

    from foamflow.view.widgets.narrow_widgets import fitFormsAndCombos
    fitFormsAndCombos(editor._body)
    from foamflow.view.results.workspace.fit_helpers import fitResultsPage
    fitResultsPage(editor._body)
    plot_input_checks.reportRejections(editor, editor._status.setText)
    syncRows(editor)


def syncRows(editor):
    p4 = editor._p4
    polar = p4['chart'].currentData() == 'polar'
    form = _formOf(p4['chart'])
    for key in ('polr0', 'polzero', 'polcw'):
        form.setRowVisible(p4[key], polar)
    # FA-A68-1: the axis rows a chart kind never draws are not shown
    kind = p4['chart'].currentData()
    unused = {
        'pie': ('logx', 'xl', 'xfmt', 'yfmt', 'ndec', 'font', 'tickfs', 'nticks', 'tickdir', 'minor'),
        'polar': ('logx', 'xl', 'xfmt', 'minor'),
        'box': ('logx',),
    }.get(kind, ())
    for key in ('logx', 'xl', 'xfmt', 'yfmt', 'ndec', 'font', 'tickfs', 'nticks', 'tickdir', 'minor'):
        rowForm = _formOf(p4[key])
        if rowForm is not None:
            rowForm.setRowVisible(p4[key], key not in unused)
    # FA-RR2-3: Decimals only means something for a fixed, scientific or engineering format
    p4['ndec'].setEnabled(any(p4[k].currentData() in ('fixed', 'sci', 'eng') for k in ('xfmt', 'yfmt')))
    several = editor._times.currentData() in ('list', 'all')
    editor._timesForm.setRowVisible(p4['tavg'], several)
    editor._timesForm.setRowVisible(p4['window'], several and p4['tavg'].currentData() != 'off')
    _syncChartRows(editor)


#: FA-A78-4: rows a chart kind does not read (plot_charts: pieFigure draws no
#: grid and build() gives a pie no axes, so no Log Y; boxFigure draws no legend)
CHART_IGNORES = {'pie': ('_grid', '_logY'), 'box': ('_legendLoc', '_legend')}


def _syncChartRows(editor):
    """FA-A78-4: hide the rows the chosen chart kind ignores; a row hidden here
    comes back when the kind reads it again (other rules that hide it, such as
    the line plot's Log Y, are left alone)."""
    chart = editor._p4['chart'].currentData()
    hidden = editor.__dict__.setdefault('_chartHiddenRows', set())
    for names in CHART_IGNORES.values():
        for name in names:
            widget = getattr(editor, name, None)
            form = _formOf(widget) if widget is not None else None
            if form is None:
                continue
            if name in CHART_IGNORES.get(chart, ()):
                form.setRowVisible(widget, False)
                hidden.add(name)
            elif name in hidden:
                form.setRowVisible(widget, True)
                hidden.discard(name)


# ------------------------------------------------------------------ options
def options(editor) -> dict:
    p4 = editor._p4
    return {
        'logx': str(p4['logx'].isChecked()).lower(), 'xl': p4['xl'].text(),
        'xfmt': str(p4['xfmt'].currentData()), 'yfmt': str(p4['yfmt'].currentData()),
        'ndec': str(p4['ndec'].value()), 'font': str(p4['font'].currentData()),
        'tickfs': str(p4['tickfs'].value()), 'nticks': str(p4['nticks'].value()),
        'tickdir': str(p4['tickdir'].currentData()), 'minor': str(p4['minor'].isChecked()).lower(),
        'chart': str(p4['chart'].currentData()), 'polr0': p4['polr0'].text(),
        'polzero': str(p4['polzero'].currentData()), 'polcw': str(p4['polcw'].isChecked()).lower(),
        'stats': str(p4['stats'].isChecked()).lower(), 'tavg': str(p4['tavg'].currentData()),
        'tw0': p4['tw0'].text(), 'tw1': p4['tw1'].text(),
    }


def applyOptions(editor, stored: dict):
    p4 = editor._p4
    o = dict(chart_options.DEFAULTS); o['chart'] = 'bar' if editor.kind() == 'hist' else o['chart']   # RG-75
    o.update({k: v for k, v in (stored or {}).items() if k in chart_options.DEFAULTS})
    p4['logx'].setChecked(o['logx'] == 'true')
    p4['xl'].setText(o['xl'])
    _setCombo(p4['xfmt'], o['xfmt'])
    _setCombo(p4['yfmt'], o['yfmt'])
    p4['ndec'].setValue(_whole(o['ndec'], chart_options.DEFAULTS['ndec']))
    _setCombo(p4['font'], o['font'])
    p4['tickfs'].setValue(_whole(o['tickfs'], chart_options.DEFAULTS['tickfs']))
    p4['nticks'].setValue(_whole(o['nticks'], chart_options.DEFAULTS['nticks']))
    _setCombo(p4['tickdir'], o['tickdir'])
    p4['minor'].setChecked(o['minor'] == 'true')
    _setCombo(p4['chart'], o['chart'])
    p4['polr0'].setText(o['polr0'])
    _setCombo(p4['polzero'], o['polzero'])
    p4['polcw'].setChecked(o['polcw'] == 'true')
    p4['stats'].setChecked(o['stats'] == 'true')
    _setCombo(p4['tavg'], o['tavg'])
    p4['tw0'].setText(o['tw0'])
    p4['tw1'].setText(o['tw1'])
    syncRows(editor)


def extra(editor) -> dict:
    """``ExportSpec.extra`` entries of the controls (``chartExtra``); the editor's
    exportSpec merges them. Before ``install`` (or after a bad edit) the defaults."""
    if not getattr(editor, '_p4', None):
        return chart_options.chartExtra({})
    try:
        return chart_options.chartExtra(options(editor))
    except ValueError:
        o = options(editor)
        o['polr0'] = 'auto'
        return chart_options.chartExtra(o)


def timeStatArgs(editor) -> dict:
    if not getattr(editor, '_p4', None):
        return {}
    o = options(editor)
    several = editor._times.currentData() in ('list', 'all')   # R5-PLOT-01: a hidden row does not act
    return {'stat': o['tavg'] if several else 'off', 'window': (_float(o['tw0']), _float(o['tw1']))}


# ------------------------------------------------------------------ statistics
def updateStats(editor, frame=None):
    p4 = getattr(editor, '_p4', None)
    if not p4:
        return None
    table = p4['statsTable']
    frame = frame if frame is not None else getattr(editor, '_lastFrame', None)
    if not p4['stats'].isChecked() or frame is None or frame.empty:
        table.hide()
        return None
    stats = plot_stats.seriesStats(plot_labels.namedFrame(frame))   # RG-124
    table.setRowCount(len(stats.index))
    table.setVerticalHeaderLabels([str(i) for i in stats.index])
    for r, (_name, row) in enumerate(stats.iterrows()):
        for c, column in enumerate(plot_stats.STAT_COLUMNS):
            value = row[column]
            text = str(int(value)) if column == 'count' else (
                '–' if not np.isfinite(value) else f'{value:.6g}')
            table.setItem(r, c, QTableWidgetItem(text))
    table.show()
    return stats


# ------------------------------------------------------------------ data table
class FrameModel(QAbstractTableModel):
    """A read-only table model of a DataFrame: X (the index) then each series."""

    def __init__(self, frame: pd.DataFrame, parent=None):
        super().__init__(parent)
        self._frame = frame
        self._x = frame.index.to_numpy()
        self._values = frame.to_numpy()
        self._headers = [str(frame.index.name or 'x')] + [str(c) for c in frame.columns]

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._x)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._headers)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or role not in (Qt.ItemDataRole.DisplayRole,
                                               Qt.ItemDataRole.ToolTipRole):
            return None
        value = self._x[index.row()] if index.column() == 0 else \
            self._values[index.row(), index.column() - 1]
        return _cell(value)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if orientation == Qt.Orientation.Horizontal:
            return self._headers[section]
        return str(section + 1)


def _cell(value) -> str:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return str(value)
    return '' if np.isnan(v) else repr(v) if np.isfinite(v) else str(v)


def frameText(frame: pd.DataFrame) -> str:
    """Tab-separated text of ``frame`` (header + rows) for the clipboard."""
    model = FrameModel(frame)
    lines = ['\t'.join(model._headers)]
    for r in range(model.rowCount()):
        lines.append('\t'.join(_cell(model._x[r]) if c == 0 else _cell(model._values[r, c - 1])
                               for c in range(model.columnCount())))
    return '\n'.join(lines)


class DataTableDialog(QDialog):
    def __init__(self, frame: pd.DataFrame, title: str, parent=None):
        super().__init__(parent)
        self.setObjectName('results.plots.dataTableDialog')
        self.setWindowTitle(self.tr('Data table: {0}').format(title))
        self._frame = frame
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(self.tr('{0} rows × {1} series').format(len(frame.index),
                                                                         len(frame.columns))))
        self.view = QTableView()
        self.view.setObjectName('results.plots.dataTable.view')
        self.view.setModel(FrameModel(frame, self.view))
        layout.addWidget(self.view, 1); _fitTable(self.view)   # RG-79: headings in full
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        copy = buttons.addButton(self.tr('Copy all'), QDialogButtonBox.ButtonRole.ActionRole)
        copy.setObjectName('results.plots.dataTable.copy')
        copy.clicked.connect(self.copyAll)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(min(1100, max(640, _tableWidth(self.view))), 480)

    def copyAll(self):
        QApplication.clipboard().setText(frameText(self._frame))


def showDataTable(editor, modal=True):
    frame = editor.currentData()
    if frame is None or frame.empty:
        editor._status.setText(editor.tr('Plot first: the table shows the plotted data.'))
        return None
    dialog = DataTableDialog(tableFrame(frame), editor._plotTitle(), editor)   # RG-79
    if modal:
        dialog.exec()
    return dialog


# ------------------------------------------------------------------ pathline
class PathlineRow(QWidget):
    """Seed point, direction and Trace: fills "Along a curve" with the
    trajectory from the seed (``plot_pathline.tracePathline``) as a polyline."""

    def __init__(self, editor):
        super().__init__()
        self._editor = editor
        tr = editor.tr
        self.setObjectName('results.plots.curve.pathline')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.seed = QLineEdit('0, 0, 0')
        self.seed.setObjectName('results.plots.curve.pathline.seed')
        self.seed.setToolTip(tr('Seed point x, y, z [m]: where the particle is released'))
        from foamflow.view.widgets.xyz_boxes import xyzBoxes; row.addWidget(xyzBoxes(self.seed), 1)  # noqa: E702
        pick = QPushButton(tr('Pick'))
        pick.setObjectName('results.plots.curve.pathline.pick')
        pick.clicked.connect(lambda: editor._pickInto(self.seed))
        row.addWidget(pick)
        layout.addLayout(row)
        row = QHBoxLayout()
        self.direction = _combo('results.plots.curve.pathline.direction', DIRECTIONS, tr)
        self.direction.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.direction.setMinimumContentsLength(7)      # 314-420 px sheet: the full text is the tooltip
        row.addWidget(self.direction, 1)
        self.field = QLineEdit('U')
        self.field.setObjectName('results.plots.curve.pathline.field')
        self.field.setToolTip(tr('The velocity field the particle follows'))
        self.field.setMaximumWidth(48)
        row.addWidget(self.field)
        trace = QPushButton(tr('Trace'))
        trace.setObjectName('results.plots.curve.pathline.trace')
        trace.setToolTip(tr('Replace the points above with the trajectory of a massless '
                            'particle from the seed, in the velocity of the plotted time'))
        trace.clicked.connect(self._traceClicked)
        row.addWidget(trace)
        layout.addLayout(row)

    @qasync.asyncSlot()
    async def _traceClicked(self):
        await self.trace()

    async def trace(self):
        """Trace, fill the curve and return the points (None on failure: the
        reason is on the editor's status line)."""
        from foamflow.services.results_api.plots import vec3_or_raise
        from foamflow.view.results.plots.plot_editor_builder import _pp, _regionOf
        editor = self._editor
        try:
            seed = vec3_or_raise(self.seed.text(), 'seed point')
            times = editor._plotTimes()
            time = times[0] if times else None
            # FF-1116m (A2 switch): pathline.trace where volume_ops holds the volume
            # (the data server in server mode), never on the GUI thread; G9 region rule
            volume = await _pp()._plotVolume(time, ''.join(_regionOf(editor)))
            points = await tracePathlineOn(volume, seed, self.field.text().strip() or 'U',
                                           self.direction.currentData(), ''.join(_regionOf(editor)))
        except Exception as exc:
            logger.info('pathline trace failed: %s', exc)
            editor._status.setText(editor.tr('Pathline not traced: {0}').format(exc))
            return None
        curve = editor._tabs['curve']
        curve._shape.setCurrentIndex(max(0, curve._shape.findData('poly')))
        curve.setPoints([tuple(float(v) for v in p) for p in points])
        index = curve._xAxis.findData('s')
        if index >= 0:
            curve._xAxis.setCurrentIndex(index)
        length = float(np.sum(np.linalg.norm(np.diff(points, axis=0), axis=1)))
        editor._status.setText(editor.tr('Pathline traced: {0} points, {1:.4g} m long. '
                                         'Press Plot to sample along it.').format(len(points), length))
        editor._onEdited()
        return points


# R11.14 A2 switch (FF-1116m): the pathline trace as one volume request.
async def tracePathlineOn(volume, seed, field: str = 'U', direction: str = 'forward', region: str = '',
                          maxLength=None, maxPoints: int = 200) -> np.ndarray:
    """``plot_pathline.tracePathline`` awaited: ``pathline.trace``
    (``foamflow.volume_ops.flow_ops``) on ``volume`` (a ``VolumeRef``, or an injected
    grid held for this request), with the plot region rule G9 (mode 'case').
    Raises ValueError with the reason (seed outside the mesh, no length)."""
    from foamflow.volume_ops import flow_ops
    from foamflow.volume_ops._case_volume import volumeOf
    if direction not in ('forward', 'backward', 'both'):
        raise ValueError(f'direction must be forward, backward or both, got {direction!r}')
    params = {'seed': [float(v) for v in np.asarray(seed, dtype=float).reshape(3)],
              'field': field, 'direction': direction,
              'maxLength': float(maxLength) if maxLength else 0.0, 'maxPoints': int(maxPoints)}
    params.update(mode='case', region=region or '')
    async with volumeOf(volume) as ref:   # flow_ops re-raises the server's VolumeError as ValueError
        res = await flow_ops.requestOn('pathline.trace', params, ref)
    return np.asarray(res.value['points'], dtype=float)


# R11.26 plots (RG-79): the data table's headings are read in full, under the plain
# names of the chart, and a row that holds no value at all is not listed.
def tableFrame(frame: pd.DataFrame) -> pd.DataFrame:
    shown = plot_labels.namedFrame(frame)
    values = shown.apply(pd.to_numeric, errors='coerce')
    return shown[values.notna().any(axis=1).to_numpy()]


def _fitTable(view) -> None:
    header = view.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    metrics = header.fontMetrics()
    model = view.model()
    for c in range(model.columnCount()):
        title = str(model.headerData(c, Qt.Orientation.Horizontal) or '')
        view.setColumnWidth(c, max(110, metrics.horizontalAdvance(title) + 28, view.sizeHintForColumn(c) + 12))


def _tableWidth(view) -> int:
    model = view.model()
    return sum(view.columnWidth(c) for c in range(model.columnCount())) + view.verticalHeader().sizeHint().width() + 60
