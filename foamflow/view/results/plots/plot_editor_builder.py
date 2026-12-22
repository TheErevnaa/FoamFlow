#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The Results > Plots builder of the mockup (plotsHTML): the plot list,
sections 1-8 wired to ``plot_builder`` and the action row.

``PlotBuilderMixin`` is a base class of ``plots_page.PlotEditor``; it holds
every method the builder adds, so the editor's cited lines do not move.
``plots_page`` is imported inside the methods (it imports this module)."""
from __future__ import annotations

import dataclasses
import io
import logging
from pathlib import Path
from uuid import uuid4

import numpy as np
import pandas as pd
import qasync
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QSpinBox, QTableWidget, QVBoxLayout, QWidget)

from foamflow.view.results.plots import plot_builder, plot_input_checks, plot_runtime
from foamflow.view.widgets.layout_items import layoutAt

logger = logging.getLogger(__name__)

# plot uuid -> (plot name, last plotted frame), for "6 · Compare with: Other plot"
_FRAME_CACHE: dict = {}

_LINE_FO_AXIS = {'arc': 'distance', 'sL': 'distance', 'x': 'x', 'y': 'y', 'z': 'z'}
_CURVE_FO_AXIS = {'s': 'distance', 'sL': 'distance', 'x': 'x', 'y': 'y'}


def _pp():
    from foamflow.view.results.plots import plots_page
    return plots_page


def _p4():
    from foamflow.view.results.plots import plot_p4_panels
    return plot_p4_panels


def _relabelCombo(combo, labels):
    for i in range(combo.count()):
        if combo.itemData(i) in labels:
            combo.setItemText(i, labels[combo.itemData(i)])


def _takeOutRow(form: QFormLayout, widget):
    """Take ``widget``'s row out of ``form``; its label is hidden. Returns widget."""
    row, _role = form.getWidgetPosition(widget)
    if row < 0:
        return widget
    taken = form.takeRow(row)
    label = taken.labelItem.widget() if taken.labelItem is not None else None
    if label is not None:
        label.hide()
    return widget


def _rehouseRow(form: QFormLayout, widget, label, extras, vertical=False):
    """Put the same ``widget`` instance back in its row next to ``extras``."""
    row, _role = form.getWidgetPosition(widget)
    taken = form.takeRow(row)
    old = taken.labelItem.widget() if taken.labelItem is not None else None
    if old is not None:
        old.hide()
    host = QWidget()
    box = QVBoxLayout(host) if vertical else QHBoxLayout(host)
    box.setContentsMargins(0, 0, 0, 0)
    box.addWidget(widget, 1)
    for extra in extras:
        if isinstance(extra, QWidget):
            box.addWidget(extra)
        else:
            box.addLayout(extra)
    form.insertRow(row, label, host)
    return host


def _hideButtons(tab, names):
    for name in names:
        button = tab.findChild(QPushButton, name)
        if button is not None:
            button.hide()


def _float(text):
    text = (text or '').strip().lower()
    if text in ('', 'auto'):
        return None
    return float(text)


class PlotBuilderMixin:
    """Builder methods of ``PlotEditor`` (see the module docstring)."""

    # ------------------------------------------------------------ layout
    def _group(self, title, number, header=None):
        box = QGroupBox()
        box.setObjectName(f'results.plots.group{number}')
        v = QVBoxLayout(box)
        v.setContentsMargins(8, 6, 8, 8)    # the sheet is narrow: keep the frame tight
        head = QHBoxLayout()
        label = QLabel(title)
        label.setObjectName('results.plots.groupTitle')
        label.setWordWrap(True)        # beside its header button in a narrow sheet
        font = label.font()
        font.setBold(True)
        label.setFont(font)
        head.addWidget(label, 1)
        if header is not None:
            head.addWidget(header)
        v.addLayout(head)
        return box, v

    def _adaptTabs(self):
        """Mockup section 2 / 4 rows on the existing tabs (same instances)."""
        tr = self.tr
        # each tab sits inside a section frame already: its own 9 px margins
        # only took width from the narrow sheet
        for tab in self._tabs.values():
            if tab.layout() is not None:
                tab.layout().setContentsMargins(0, 0, 0, 0)
            for box in tab.findChildren(QGroupBox):     # e.g. "Sample line / rake"
                if box.layout() is not None:
                    m = box.layout().contentsMargins()
                    box.layout().setContentsMargins(6, m.top(), 6, m.bottom())
        # -- along a line
        xy = self._tabs['line']
        form = xy._p1.parentWidget().layout()
        self._lineFrom = QComboBox()
        self._lineFrom.setObjectName('results.plots.line.from')
        self._lineFrom.addItem(tr('Typed below'), '')
        self._lineFrom.activated.connect(self._lineFromChosen)
        form.insertRow(0, tr('From'), self._lineFrom)
        self._pickP1 = QPushButton(tr('Pick'))
        self._pickP1.setObjectName('results.plots.line.pickP1')
        self._pickP1.clicked.connect(lambda: self._pickInto(xy._p1))
        _rehouseRow(form, xy._p1, tr('Start P1 [m]'), [self._pickP1])
        self._pickP2 = QPushButton(tr('Pick'))
        self._pickP2.setObjectName('results.plots.line.pickP2')
        self._pickP2.clicked.connect(lambda: self._pickInto(xy._p2))
        _rehouseRow(form, xy._p2, tr('End P2 [m]'), [self._pickP2])
        from foamflow.view.widgets.xyz_boxes import replaceField; replaceField(xy._p1), replaceField(xy._p2)  # noqa: E702
        row, _ = form.getWidgetPosition(xy._n)
        label = form.itemAt(row, QFormLayout.ItemRole.LabelRole)
        if label is not None and label.widget() is not None:
            label.widget().setText(tr('Points'))
        form.setRowVisible(xy._fields, False)
        form.setRowVisible(xy._logY, False)
        _takeOutRow(form, xy._xAxis)
        _relabelCombo(xy._xAxis, {'arc': tr('Distance from P1 [m]'), 'x': 'x [m]',
                                  'y': 'y [m]', 'z': 'z [m]'})
        xy._xAxis.insertItem(3, tr('Distance / line length [–]'), 'sL')
        self._xStack.addWidget(xy._xAxis)
        from foamflow.view.widgets.narrow_widgets import wrapRow
        swap = QPushButton(tr('⇄ Swap P1 and P2'))
        swap.setObjectName('results.plots.line.swap')
        swap.clicked.connect(self._swapLine)
        self._lineSurface = QPushButton(tr('Save as surface'))
        self._lineSurface.setObjectName('results.plots.line.saveSurface')
        self._lineSurface.clicked.connect(self._saveLineSurface)
        # the two buttons wrap under each other in a narrow sheet
        form.addRow(tr('Also'), wrapRow([swap, self._lineSurface]))
        _hideButtons(xy, ('initRakeButton', 'xyPlotButton', 'xyExportButton',
                          'initProfileButton'))
        xy._hint.hide()

        # -- along a curve
        curve = self._tabs['curve']
        form = layoutAt(curve.layout(), 0)
        # the four point buttons wrap instead of setting the editor's width
        # (one row of them was 550 px, and a stacked widget takes the widest
        # page's minimum even while another page shows)
        from foamflow.view.widgets.narrow_widgets import WrapRowLayout
        buttonsHolder = QWidget()
        buttons = WrapRowLayout(buttonsHolder, spacing=4)
        add = curve.findChild(QPushButton, 'results.plots.curve.addPoint')
        remove = curve.findChild(QPushButton, 'results.plots.curve.removePoint')
        add.setText(tr('＋ Point'))
        buttons.addWidget(add)
        buttons.addWidget(remove)
        self._curvePick = QPushButton(tr('Pick points on the model'))
        self._curvePick.setObjectName('results.plots.curve.pick')
        self._curvePick.setCheckable(True)
        self._curvePick.toggled.connect(self._toggleCurvePick)
        buttons.addWidget(self._curvePick)
        imp = QPushButton(tr('Import CSV / STL edge…'))
        imp.setObjectName('results.plots.curve.import')
        imp.clicked.connect(self._importCurve)
        buttons.addWidget(imp)
        _rehouseRow(form, curve._table, tr('Points'), [buttonsHolder], vertical=True)
        form.setRowVisible(curve._fields, False)
        _takeOutRow(form, curve._xAxis)
        _relabelCombo(curve._xAxis, {'s': tr('Arc length along the curve [m]'),
                                     'sL': tr('Arc length / curve length [–]'),
                                     'x': 'x [m]', 'y': 'y [m]'})
        self._xStack.addWidget(curve._xAxis)
        _hideButtons(curve, ('results.plots.curve.plot',))
        self._picker.armedChanged.connect(self._pickerArmed)

        # -- around a wall
        wall = self._tabs['wall']
        form = layoutAt(wall.layout(), 0)
        form.setRowVisible(wall._fields, False)
        pickStart = QPushButton(tr('Pick'))
        pickStart.setObjectName('results.plots.wall.pickStart')
        pickStart.clicked.connect(lambda: (self._pickInto(wall._startPoint),
                                           wall._start.setCurrentIndex(
                                               max(0, wall._start.findData('point')))))
        _rehouseRow(form, wall._startPoint, tr('Start point [m]'), [pickStart]); replaceField(wall._startPoint), replaceField(wall._origin)  # noqa: E702
        self._wetted = QLabel('–')
        self._wetted.setObjectName('results.plots.wall.wettedLength')
        form.addRow(tr('Wetted length L'), self._wetted)
        _takeOutRow(form, wall._xAxis)
        order = (('theta', tr('Angle from the start point [°]')),
                 ('s', tr('Wetted length s [m]')), ('sL', tr('s / wetted length L [–]')),
                 ('x', 'x [m]'), ('xc', tr('x / chord (diameter) [–]')))
        wall._xAxis.blockSignals(True)
        wall._xAxis.clear()
        for value, text in order:
            wall._xAxis.addItem(text, value)
        wall._xAxis.setCurrentIndex(wall._xAxis.findData('s'))
        wall._xAxis.blockSignals(False)
        self._xStack.addWidget(wall._xAxis)
        _hideButtons(wall, ('results.plots.wall.plot',))

        # -- over time
        hist = self._tabs['time']
        _hideButtons(hist, ('historyPlotButton', 'historyExportButton'))
        right = QFormLayout()
        span = QHBoxLayout()
        self._timeFrom = QLineEdit('auto')
        self._timeFrom.setObjectName('results.plots.time.from')
        self._timeTo = QLineEdit('auto')
        self._timeTo.setObjectName('results.plots.time.to')
        span.addWidget(self._timeFrom)
        span.addWidget(self._timeTo)
        right.addRow(tr('From · to [s]'), span)
        self._timeAverage = plot_input_checks.CheckedDoubleSpin(decimals=4, minimum=0.0, maximum=1e9)
        self._timeAverage.setObjectName('results.plots.time.average')
        self._timeAverage.setSpecialValueText(tr('off'))
        right.addRow(tr('Moving average [s]'), self._timeAverage)
        left = layoutAt(hist.layout(), 0)
        left.removeWidget(hist._live)
        hist._live.setText(tr('Refresh while running (every 2 s)'))
        right.addRow(tr('Live'), hist._live)
        # the quantity list above its settings: side by side they did not fit
        # the floating sheet
        from PySide6.QtWidgets import QBoxLayout
        hist.layout().setDirection(QBoxLayout.Direction.TopToBottom)
        hist.layout().addLayout(right, 1)
        self._xStack.addWidget(self._xOnly('results.plots.xAxis.time', tr('Time [s]')))

        # -- frequency
        fft = self._tabs['fft']
        form = layoutAt(fft.layout(), 0)
        _relabelCombo(fft._window, {'none': tr('None (rectangular)'), 'hann': 'Hann'})
        fft._window.setCurrentIndex(fft._window.findData('hann'))
        _takeOutRow(form, fft._output)
        _relabelCombo(fft._output, {'hz': tr('Frequency [Hz]'), 'period': tr('Period [s]')})
        fft._output.addItem(tr('Strouhal number f·D/U∞ [–]'), 'St')
        self._xStack.addWidget(fft._output)
        span = QHBoxLayout()
        self._fftFrom = QLineEdit('auto')
        self._fftFrom.setObjectName('results.plots.fft.from')
        self._fftTo = QLineEdit('auto')
        self._fftTo.setObjectName('results.plots.fft.to')
        span.addWidget(self._fftFrom)
        span.addWidget(self._fftTo)
        form.addRow(tr('From · to [s]'), span)
        _hideButtons(fft, ('fftPlotButton', 'fftExportButton'))

        # -- histogram
        histo = self._tabs['hist']
        form = layoutAt(histo.layout(), 0)
        form.setRowVisible(histo._field, False)
        self._weight = QComboBox()
        self._weight.setObjectName('results.plots.hist.weight')
        for key, label in plot_builder.WEIGHTS:
            self._weight.addItem(tr(label), key)
        form.addRow(tr('Weight'), self._weight)
        # FA-A54-3: a particle histogram counts particles (no weight) and is drawn by Plot
        # D-PLOT2 2d: the bar's own Plot particles button is removed (nothing to hide)
        self._histBar._source.currentIndexChanged.connect(
            lambda *_: self._weight.setEnabled(self._histBar._source.currentData() != 'particles'))
        _hideButtons(histo, ('histogramPlotButton', 'histogramExportButton'))
        self._xStack.addWidget(self._xOnly('results.plots.xAxis.hist', tr('Field value')))

        # -- field vs field
        self._xStack.addWidget(self._xOnly('results.plots.xAxis.scatter', tr('Field on X')))

    def _xOnly(self, name, text):
        from PySide6.QtWidgets import QLabel   # FA-RR2-2: a fixed X is text, not a one-item combo
        label = QLabel(text)
        label.setObjectName(name)
        return label

    # ------------------------------------------------------------ series
    def _defaultSeries(self, kind):
        if kind in plot_builder.SAMPLED_KINDS:
            fields = [f.strip() for f in self._tabs[kind]._fields.text().split(',') if f.strip()]
            return [(f, 'line') for f in fields] or [('', 'line')]
        if kind == 'hist':
            return [(self._tabs['hist']._field.text().strip(), 'line')]
        if kind == 'scatter':
            return [('', 'markers')]
        return [('', 'line')]

    def _applySeries(self):
        kind = self.kind()
        series = self._series.series()
        if kind in plot_builder.SAMPLED_KINDS:
            self._tabs[kind]._fields.setText(','.join(plot_builder.seriesFields(series)))
        elif kind == 'hist' and series and series[0]:
            self._tabs['hist']._field.setText(plot_builder.baseField(series[0]))
        self._onEdited()

    def _logYToggled(self, on):
        if self.kind() == 'line':
            self._tabs['line']._logY.setChecked(on)

    def _lineLogYToggled(self, on):
        if self.kind() == 'line':
            self._logY.setChecked(on)

    # ------------------------------------------------------------ times
    def _currentTime(self):
        getter = getattr(self._workspace, '_activeWorkspaceTime', None)
        if getter is None:
            return None
        try:
            return getter()
        except Exception:
            return None

    def _availableTimes(self):
        try:
            from foamflow.services.results import result_files
            return [str(t) for t in result_files.times()] if result_files.has_case() else []
        except Exception:
            return []

    def _syncTimes(self, *_):
        current = self._currentTime()
        avail = self._availableTimes()
        self._times.setItemText(0, self.tr('The current time (t = {0} s)').format(
            current if current is not None else (max(avail, key=float) if avail else self.tr('latest'))))
        self._times.setItemText(1, self.tr('Several times, overlaid'))
        if avail:
            self._times.setItemText(2, self.tr('Every written time ({0} times, {1} to {2} s)')
                                    .format(len(avail), avail[0], avail[-1]))
        else:
            self._times.setItemText(2, self.tr('Every written time'))
        _syncTimeRows(self)                                   # tlist + region rows (G9)

    def _plotTimes(self):
        current = self._currentTime()
        return plot_builder.timesFor(self._times.currentData(), self._timeList.text(),
                                     self._availableTimes(),
                                     None if current is None else str(current))

    # ------------------------------------------------------------ compare
    def _experimentToggled(self, on):
        if on and not self._experimentFile and not self._loading:
            path, _ = QFileDialog.getOpenFileName(
                self, self.tr('Experiment data'), _layout().caseFolder(), 'Data (*.csv *.dat *.txt);;All (*)')
            if not path:
                self._experiment.setChecked(False)
                return
            self._experimentFile = path
        self._experiment.setText(Path(self._experimentFile).name if on and self._experimentFile
                                 else self.tr('Import a CSV / .dat (x, y columns)…'))
        self._onEdited()

    def _overlays(self):
        out = []
        if self._experiment.isChecked() and self._experimentFile:
            try:
                out.append((self.tr('Experiment'), plot_builder.readXYFile(_casePath(self._experimentFile))))   # FF-1119o
            except Exception as exc:
                logger.warning('experiment data: %s', exc)
                self._experiment.setText(self.tr('{0} - not read: {1}').format(
                    Path(self._experimentFile).name, exc))     # FA-A66-8: say so next to the box
                self._experiment.setToolTip(str(exc))
        uid = self._comparePlot.currentData()
        if uid and uid in _FRAME_CACHE and uid != str(self._uuid):
            name, frame = _FRAME_CACHE[uid]
            out.append((name, frame))
        return out

    def _xLabelText(self):
        kind = self.kind()
        if kind == 'scatter':
            return self._scatter._xField.currentText()
        if kind == 'hist':   # RG-150: a particle histogram is titled by its own data, not by the cell field
            return '' if self._histBar._source.currentData() == 'particles' else (self._series.series() or [''])[0]
        widget = self._xStack.currentWidget()
        return widget.currentText() if isinstance(widget, QComboBox) else getattr(widget, 'text', str)()

    # ------------------------------------------------------------ definition
    def _builderOptions(self, kind):
        options = {
            'series': ';'.join(f'{q}|{s}' for q, s in zip(self._series.series(),
                                                          self._series.styles())),
            'ysc': str(self._yScale.currentData()), 'yl': self._yLabel.text(),
            'logy': str(self._logY.isChecked()).lower(),
            'revx': str(self._reverseX.isChecked()).lower(),
            'times': str(self._times.currentData()), 'tlist': self._timeList.text(),
            'exp': str(self._experiment.isChecked()).lower(), 'expf': self._experimentFile,
            'cmp': str(self._comparePlot.currentData() or ''),
            'legend': str(self._legendLoc.currentData()),
            'grid': str(self._grid.isChecked()).lower()}
        if kind == 'line':
            options['from_'] = str(self._lineFrom.currentData() or '')
        elif kind == 'scatter':
            options['qx'] = self._scatter.xQuantity()
        elif kind == 'hist':
            options['weight'] = str(self._weight.currentData())
        elif kind == 'time':
            options.update({'from': self._timeFrom.text(), 'to': self._timeTo.text(),
                            'avg': str(self._timeAverage.value())})
        elif kind == 'fft':
            options.update({'from': self._fftFrom.text(), 'to': self._fftTo.text()})
        return _withRegion(self, kind, dict(options, **_p4().options(self)))   # P4 PLOT

    def _applyBuilderOptions(self, kind, options):
        def combo(widget, value):
            index = widget.findData(value)
            if index >= 0:
                widget.setCurrentIndex(index)

        if 'series' in options:
            rows = []
            for part in options['series'].split(';'):
                q, _, s = part.partition('|')
                rows.append((q, s or 'line'))
            self._series.setSeries(rows)
        combo(self._yScale, options.get('ysc', 'none'))
        self._yLabel.setText(options.get('yl', ''))
        if 'logy' in options:
            self._logY.setChecked(options['logy'] == 'true')
        self._reverseX.setChecked(options.get('revx', 'false') == 'true')
        combo(self._times, options.get('times', 'current'))
        self._timeList.setText(options.get('tlist', ''))
        self._experimentFile = options.get('expf', '')
        self._experiment.setChecked(options.get('exp', 'false') == 'true'
                                    and bool(self._experimentFile))
        self._experimentToggled(self._experiment.isChecked())
        self._pendingCompare = options.get('cmp', '')
        combo(self._legendLoc, options.get('legend', 'inside'))
        self._grid.setChecked(options.get('grid', 'true') == 'true')
        if kind == 'line':
            self._refreshLineFrom()
            combo(self._lineFrom, options.get('from_', ''))
        elif kind == 'scatter':
            self._scatter.setXQuantity(options.get('qx', ''))
        elif kind == 'hist':
            combo(self._weight, options.get('weight', 'vol'))
        elif kind == 'time':
            self._timeFrom.setText(options.get('from', 'auto'))
            self._timeTo.setText(options.get('to', 'auto'))
            self._timeAverage.setValue(float(options.get('avg', 0) or 0))
        elif kind == 'fft':
            self._fftFrom.setText(options.get('from', 'auto'))
            self._fftTo.setText(options.get('to', 'auto'))
        _setRegion(self, str(options.get('region', '') or ''))   # W4 PLOT G9: kept on a round trip
        _p4().applyOptions(self, options)                    # P4 PLOT: chart and axis keys
        self._syncTimes()

    # ------------------------------------------------------------ autosave
    def _bindAutosave(self):
        _installRegionRow(self)                               # G9: before the signal sweep
        _installChecks(self)                                  # P3 PLT-11/14
        _p4().install(self)                                   # P4 PLOT controls
        listBar = self._list
        for w in self._body.findChildren(QWidget):
            if w is listBar or listBar.isAncestorOf(w):
                continue
            if isinstance(w, QLineEdit) and not isinstance(w.parentWidget(), QComboBox):
                w.textEdited.connect(self._onEdited)
            elif isinstance(w, QComboBox):
                w.currentIndexChanged.connect(self._onEdited)
                if w.isEditable():
                    w.editTextChanged.connect(self._onEdited)
            elif isinstance(w, (QSpinBox, QDoubleSpinBox)):
                w.valueChanged.connect(self._onEdited)
            elif isinstance(w, QCheckBox):
                w.toggled.connect(self._onEdited)
            elif isinstance(w, QTableWidget):
                w.itemChanged.connect(self._onEdited)
        hist = self._tabs['time']
        hist._tree.itemSelectionChanged.connect(self._onEdited)

    def _onEdited(self, *_):
        if self._loading:
            return
        if self._uuid is not None:
            self._saveTimer.start()
        if self._lastFrame is not None:
            self._schedulePreview()

    def _schedulePreview(self):
        if getattr(self, '_previewTimer', None) is not None and self._lastFrame is not None:
            self._previewTimer.start()

    def saveDefinition(self, caseRoot=None):
        if self._uuid is None:
            return
        previous = self._definition(self._uuid)
        try:
            definition = self.toDefinition()
            refusal = editorRefusal(self, definition.options)
            if refusal is not None:
                raise ValueError(refusal)
            self._store.update(definition)
        except Exception as exc:
            logger.warning('plot definition not saved: %s', exc)
            self._status.setText(self.tr('Not saved: {0}').format(exc))
            return
        if previous is not None and previous.name != definition.name:
            self._movePlotFunctionObject(previous.name, definition.name, caseRoot)
        _syncPlotFunctionObject(self, definition, caseRoot)   # FA-A70-3
        self.refreshPlots()

    # ------------------------------------------------------------ plot list
    def refreshPlots(self):
        definitions = list(self._store.plots())
        self._list.setPlots(definitions, self._uuid)
        current = getattr(self, '_pendingCompare', None) or self._comparePlot.currentData()
        self._pendingCompare = None
        self._comparePlot.blockSignals(True)
        self._comparePlot.clear()
        self._comparePlot.addItem(self.tr('Nothing'), '')
        for d in definitions:
            uid = str(d.uuid)
            if d.uuid == self._uuid:
                continue
            self._comparePlot.addItem(d.name, uid)
            if uid not in _FRAME_CACHE:
                from foamflow.view.widgets.combo_items import disableComboItem
                disableComboItem(self._comparePlot, self._comparePlot.count() - 1,
                                 self.tr('Plot it first: its data is not in memory yet.'))
        index = self._comparePlot.findData(current or '')
        self._comparePlot.setCurrentIndex(max(0, index))
        self._comparePlot.blockSignals(False)

    def _definition(self, uid):
        return next((d for d in self._store.plots() if str(d.uuid) == str(uid)), None)

    def _selectPlot(self, uid):
        self.flushPending()     # FF-0473: the pending autosave is written before another plot loads
        definition = self._definition(uid)
        if definition is not None:
            self.loadDefinition(definition)

    def newPlot(self):
        name = self._store.newName(self.definitionKind())
        self._name.setText(name)
        _setRegion(self, '')
        _defaultLineFromModel(self)                            # PLT-13
        definition = self.toDefinition(name)
        self._store.add(definition)
        self._uuid = definition.uuid
        self._lastFrame = None
        self.refreshPlots()
        return definition

    def duplicatePlot(self, uid):
        from foamflow.base.plot.plot_definition import PlotDefinition
        source = self._definition(uid)
        if source is None:
            return None
        from foamflow.services.results_api.plots import name_conflict
        existing = list(self._store.plots())
        name, i = f'{source.name} copy', 2
        while name_conflict(name, existing) is not None:
            name, i = f'{source.name} copy {i}', i + 1
        copy = PlotDefinition.new(name, source.kind, dict(source.options or {}))
        self._store.add(copy)
        self.loadDefinition(copy)
        return copy

    def deletePlot(self, uid, caseRoot=None):
        definition = self._definition(uid)
        self._store.remove(uid)
        if definition is not None:
            self._removePlotFunctionObject(definition.name, caseRoot)
        _FRAME_CACHE.pop(str(uid), None)
        if str(uid) == str(self._uuid):
            self._uuid = None
        self.refreshPlots()

    # ------------------------------------------------------------ field lists
    def refreshFieldOptions(self):
        _refreshRegions(self)
        options = plot_builder.caseFieldOptions()
        if options:
            self._series.setOptions(options)
            self._scatter.setOptions(options)

    def showEvent(self, event):
        super().showEvent(event)
        self.refreshFieldOptions()
        self._refreshLineFrom()
        self.refreshTime()

    # ------------------------------------------------------------ plotting
    async def plotNow(self):
        """Sample and draw the plot.  PLT-07: the sample (VTK probe / cell
        sizes on the GUI thread, which the shared reader output does not allow
        to move to a worker) runs under a busy cursor."""
        self._plotNotes = []
        _setBusy(True)
        try:
            return await self._plotNowBody()
        finally:
            _setBusy(False)

    async def _plotNowBody(self):
        kind = self.kind()
        self._status.setText(plot_input_checks.pendingRejections(self))   # R5-PLOT-05: a refusal outlives Plot
        refusal = _layout().refusal(self); _layout().clearMark(self)
        if refusal is not None:   # RG-76: told at the field, which is marked
            _layout().markField(self, *refusal); return self._plotFailed(refusal[1])
        try:
            frame = await self.computeFrame()
        except Exception as exc:
            logger.exception('plot failed')
            return self._plotFailed(str(exc))
        if frame is None or frame.empty:
            return self._plotFailed(self.tr('Nothing was sampled: check that the sample '
                                            'crosses the domain and the fields exist.'))
        self._storeFrame(kind, frame)
        await plot_runtime.renderPreview(self)   # R5-PLOT-04: drawn on a worker thread
        try:   # PLT-02: a chart failure reaches the status line, not the event loop
            dock = _pp()._showPlot(self._plotTitle(), _chartFrame(frame), logY=self.exportSpec().extra['logY'])
            _pp()._linkEditorChart(self, dock); _layout().showLarge(self, dock)   # FA-RR2-1; RG-41: shown large
        except Exception as exc:
            logger.exception('plot chart failed')
            self._status.setText(self.tr('The chart could not be drawn: {0}').format(exc))
            return frame
        _appendNote(self, ' '.join(dict.fromkeys(self._plotNotes + _emptyColumnNotes(self, frame) + plot_runtime.magnitudeNote(frame))))
        if kind == 'time':
            self._tabs['time']._dock = dock
            self._tabs['time'].liveFrame = lambda: _liveTimeFrame(self)   # FA-A54-1
        return frame

    def _plotFailed(self, text):
        """PLT-15: a failed plot must not leave the previous result on screen
        looking like the new one: drop the preview and say why."""
        self._status.setText(text)
        self._lastFrame = None; _layout().hideLarge(self)
        self._preview.clear()
        self._preview.setText(self.tr('Plot failed: {0}').format(text))
        return None

    async def computeFrame(self):
        kind = self.kind()
        if kind in ('time', 'fft'):
            frame = self._timeSeriesFrame(kind)
        else:
            frames = []
            for t in self._plotTimes():
                frames.append((t, await self._sampleAt(kind, t)))
            frame = plot_builder.combineTimes(frames, **_p4().timeStatArgs(self))   # P4 PLOT-26
        return plot_builder.scaleFrame(frame, self._yScale.currentData())

    def _timeSeriesFrame(self, kind):
        pp = _pp()
        tab = self._tabs[kind]
        if kind == 'time':
            tab._failed = []
            data = tab._buildData()
            if tab._failed:
                self._status.setText(pp._failedText(self, tab._failed))
            if data is None:
                raise ValueError(pp._failedText(self, tab._failed) if tab._failed else self.tr('Pick a monitor, probe or report in the list.'))   # D-PLOT2: name the unreadable file
            data = plot_builder.timeWindow(data, _float(self._timeFrom.text()),
                                           _float(self._timeTo.text()))
            return plot_builder.movingAverage(data, self._timeAverage.value())
        path = tab._file.text().strip()
        if not path:
            raise ValueError(self.tr('Choose the series file.'))
        df = pp.readOutputSeries(_casePath(path))   # FF-1119o: a case-relative file as results().plots reads it
        column = tab._column.text().strip() or pp._firstColumn(df)
        if column not in df.columns:
            raise ValueError(self.tr('Column "{0}" not found. Available: {1}').format(
                column, ', '.join(map(str, df.columns))))
        return plot_builder.fftFrame(df, column, tab._window.currentData(),
                                     tab._output.currentData(), _float(self._fftFrom.text()),
                                     _float(self._fftTo.text()))

    async def _sampleAt(self, kind, time):
        pp = _pp()
        series = self._series.series()
        if kind == 'line':
            frame = _collectNote(self, await self._probeLine(time), time)
        elif kind in ('curve', 'wall'):
            tab = self._tabs[kind]
            saved = tab._time
            tab._time, tab._region = time, _currentRegion(self)
            try:
                frame = _collectNote(self, await tab._probe(), time)
            finally:
                tab._time, tab._region = saved, ''
            if kind == 'wall' and frame is not None:
                self._wallPoints, self._wallPointsKey = frame.attrs.get('points'), _wallSampleKey(self)
                self._updateWetted()
        elif kind == 'hist':
            bar = self._histBar
            if bar._source.currentData() == 'particles':
                return _particleFrameAt(bar, time, _currentRegion(self))
            region = ''.join(_regionOf(self))   # FF-1116l: plot.frame 'hist' where the volume is held
            volume = await pp._plotVolume(time, region)
            quantity = (series[0] if series else '') or self._tabs['hist']._field.text().strip()
            frame = await pp._frameVolume(volume, {'frame': 'hist', 'quantity': quantity,
                                                   'bins': int(self._tabs['hist']._bins.value()),
                                                   'weight': self._weight.currentData()}, region)
            # (the cell volumes and their count check run in plot.frame, as the API asks it)
            if frame is None:
                raise ValueError(self.tr('Field "{0}" not found.').format(quantity))
            return _collectNote(self, frame, time)
        elif kind == 'scatter':
            xq, yq = self._scatter.xQuantity(), (series[0] if series else '')
            if not xq or not yq:
                raise ValueError(self.tr('Pick the X field (2) and the Y field (3).'))
            frame = await pp._frameVolume(await pp._plotVolume(time, ''.join(_regionOf(self))),   # FF-1116l
                                          {'frame': 'scatter', 'x': xq, 'y': yq}, ''.join(_regionOf(self)))
            if frame is None:
                raise ValueError(self.tr('Field "{0}" or "{1}" not found.').format(xq, yq))
            return frame
        else:
            raise ValueError(kind)
        return plot_builder.seriesColumns(frame, series)

    async def _probeLine(self, time):
        pp = _pp()
        xy = self._tabs['line']
        volume = await pp._plotVolume(time, ''.join(_regionOf(self)))   # FF-1116l: probe.line where it is held
        p1 = np.array(pp._vec3(xy._p1.text()))
        p2 = np.array(pp._vec3(xy._p2.text(), (1, 0, 0)))
        n = plot_input_checks.lineSamples(p1, p2, xy._n.value())   # PLT-08
        pts = p1[None, :] + (p2 - p1)[None, :] * np.linspace(0, 1, n)[:, None]
        axis = xy._xAxis.currentData()
        s = pp.arcLength(pts)
        if axis == 'arc':
            x, name = s, 'distance'
        elif axis == 'sL':
            x, name = (s / s[-1] if s[-1] > 0 else s), 'distance / L'
        else:
            x, name = pts[:, 'xyz'.index(axis)], axis
        wanted = [f.strip() for f in xy._fields.text().split(',') if f.strip()]
        data = await pp._probeVolume(volume, pts, x, name, wanted, ''.join(_regionOf(self)))
        if xy._cumulative.isChecked():
            for c in data.columns:
                xs, cum = pp.cumulativeAlong(data.index.to_numpy(), data[c].to_numpy())
                data = data.copy()
                data[c] = pd.Series(cum, index=xs)
        return data

    def _storeFrame(self, kind, frame):
        if kind == 'hist' and self._histBar._source.currentData() == 'particles':
            self._histBar._data = frame
        else:
            self._tabs[kind]._data = frame
        self._lastFrame = frame
        self._lastKind = kind
        if self._uuid is not None:
            _FRAME_CACHE[str(self._uuid)] = (self._name.text() or self._plotTitle(), frame)

    def renderPreview(self):
        frame = self._lastFrame
        if frame is None or getattr(self, '_lastKind', None) != self.kind() or frame.empty:
            return False
        pp = _pp()
        try:
            width, height = _layout().pictureSize(self)
            spec = dataclasses.replace(self.exportSpec(), widthPx=width,
                                       heightPx=height)
            fig = pp._buildFigure(_chartFrame(frame), spec)   # FF-0450: particle sizes in µm
            buf = io.BytesIO()
            fig.savefig(buf, format='png', dpi=100)
        except Exception as exc:
            logger.warning('plot preview failed: %s', exc)
            self._preview.setText(str(exc))
            return False
        pixmap = QPixmap()
        pixmap.loadFromData(buf.getvalue(), 'PNG')
        self._preview.setPixmap(pixmap)
        _p4().updateStats(self, frame)                        # P4 PLOT-25
        return True

    def _plotTitle(self):
        if self._name.text().strip():
            return self._name.text().strip()
        return self.tr(plot_builder.KIND_INFO[self.kind()][1])

    def _exportCsv(self):
        """Export CSV: CSV or tab-separated text (FF-0448), written with a try
        (FF-0474), through workspace.plot_editor.export_data."""
        from foamflow.view.results.plots import plot_editor_exports
        plot_editor_exports.exportCsvClicked(self)

    def _exportProfile(self):
        """OpenFOAM profile: ``<plot name>`` under a labelled filter (FF-0476),
        written with a try (FF-0474), through workspace.plot_editor.export_profile."""
        from foamflow.view.results.plots import plot_editor_exports
        plot_editor_exports.exportProfileClicked(self)

    # ------------------------------------------------------------ Save to Images
    def saveToImages(self):
        """Write the plot image into the case media folder (Results > Images
        > Saved files) and announce it. Returns the written path."""
        from foamflow.services.results.media_service import MediaService
        frame = self.currentData()
        if frame is None or frame.empty:
            raise ValueError(self.tr('Plot first.'))
        root = MediaService.mediaRoot()
        if root is None:
            raise ValueError(self.tr('Open a case first.'))
        root = Path(root)
        root.mkdir(parents=True, exist_ok=True)
        fmt = self._format.currentData()
        base = plot_builder.foName(self._plotTitle())
        path, i = root / f'{base}.{fmt}', 2
        while path.exists():
            path, i = root / f'{base}_{i}.{fmt}', i + 1
        result = self.exportImage(path, frame)
        written = [Path(p) for p in (result.paths or [path])]
        for p in written:
            MediaService().announce(p)
        return written[0]

    def _saveToImagesClicked(self):
        try:
            path = self.saveToImages()
        except Exception as exc:
            self._status.setText(str(exc))
            return
        self._status.setText(self.tr('Saved {0} to Images.').format(path.name))

    # ------------------------------------------------------------ function object
    def functionObject(self):
        """The OpenFOAM 13 ``sets`` function object this plot's sample is."""
        pp = _pp()
        kind = self.kind()
        if kind not in plot_builder.SAMPLED_KINDS:
            raise ValueError(self.tr('Only a line, curve or wall sample is a sets function object.'))
        tab = self._tabs[kind]
        fields = plot_builder.seriesFields(self._series.series()) or [
            f.strip() for f in tab._fields.text().split(',') if f.strip()]
        name = self._plotTitle()
        region = plot_builder.functionObjectRegion(_currentRegion(self), _caseRegions())  # FA-A70-1
        if kind == 'line':
            return plot_builder.setsFunctionObject(
                'line', name, fields, axis=_LINE_FO_AXIS[tab._xAxis.currentData()],
                start=pp._vec3(tab._p1.text()), end=pp._vec3(tab._p2.text(), (1, 0, 0)),
                nPoints=tab._n.value(), region=region)
        if kind == 'curve':
            pts, _s = tab.pathPoints()
            return plot_builder.setsFunctionObject(
                'curve', name, fields, axis=_CURVE_FO_AXIS[tab._xAxis.currentData()], points=pts,
                region=region)
        pts = _freshWallPoints(self)   # FA-A70-4: only the cut of the current wall settings
        if pts is None or len(pts) < 2:
            raise ValueError(self.tr('Plot the wall first: the function object samples the cut '
                                     'it found.'))
        pts = np.asarray(pts, dtype=float)
        diag = float(np.linalg.norm(np.ptp(pts, axis=0)))
        return plot_builder.setsFunctionObject(
            'wall', name, fields, axis='x' if tab._xAxis.currentData() == 'x' else 'distance',
            points=pts, patch=tab._patch.currentText().strip(), maxDistance=max(1e-6, 0.01 * diag),
            region=region)

    def addFunctionObject(self, caseRoot=None):
        if caseRoot is None:
            from foamflow.services.results import result_files
            caseRoot = result_files.case_root()
        fo = self.functionObject()
        return plot_builder.addFunctionObject(caseRoot, self._plotTitle(), fo)

    def _movePlotFunctionObject(self, oldName, newName, caseRoot=None):
        """A renamed plot takes its function object along (project and case file)."""
        try:
            if caseRoot is None:
                from foamflow.services.results import result_files
                caseRoot = result_files.case_root()
            return plot_builder.renameFunctionObject(caseRoot, oldName, newName)
        except Exception as exc:
            logger.exception('plots: the function object of %s was not renamed', oldName)
            self._status.setText(self.tr('The function object of "{0}" could not be renamed to '
                                         '"{1}": {2}').format(oldName, newName, exc))
            return False

    def _removePlotFunctionObject(self, name, caseRoot=None):
        """A deleted plot takes its function object with it (project and case file)."""
        try:
            if caseRoot is None:
                from foamflow.services.results import result_files
                caseRoot = result_files.case_root()
            return plot_builder.removeFunctionObject(caseRoot, name)
        except Exception as exc:
            logger.exception('plots: the function object of %s was not removed', name)
            self._status.setText(self.tr('The function object of "{0}" could not be removed '
                                         'from the project: {1}').format(name, exc))
            return False

    def _addFunctionObjectClicked(self):
        try:
            path = self.addFunctionObject()
        except Exception as exc:
            self._status.setText(str(exc))
            return
        self._status.setText(self.tr(
            'Added "{0}" to {1} functions: OpenFOAM writes this sample at every write time '
            'of the next run.').format(plot_builder.foName(self._plotTitle()), path))

    # ------------------------------------------------------------ pick / import
    def _pickInto(self, edit):
        if not self._picker.available():
            self._status.setText(self.tr('Open the Results viewport to pick on the model.'))
            return False
        return self._picker.pick(lambda x, y, z: (edit.setText(_layout().pickedText(x, y, z)),
                                                  self._onEdited()))

    def _toggleCurvePick(self, on):
        if not on:
            if self._picker.isPicking():
                self._picker.stop()
            return
        curve = self._tabs['curve']
        if not self._picker.available() or not self._picker.pick(
                lambda x, y, z: curve.addPoint((x, y, z)), keep=True):
            self._status.setText(self.tr('Open the Results viewport to pick on the model.'))
            self._curvePick.setChecked(False)

    def _pickerArmed(self, armed):
        if not armed and self._curvePick.isChecked():
            self._curvePick.blockSignals(True)
            self._curvePick.setChecked(False)
            self._curvePick.blockSignals(False)

    def _importCurve(self, path=None):
        if not path:
            path, _ = QFileDialog.getOpenFileName(
                self, self.tr('Curve points'), _layout().caseFolder(),
                'Points (*.csv *.dat *.txt *.stl);;All (*)')
        if not path:
            return None
        try:
            if Path(path).suffix.lower() == '.stl':
                points = plot_builder.pointsFromStlEdge(path)
            else:
                points = plot_builder.pointsFromCsv(path)
        except Exception as exc:
            self._status.setText(str(exc))
            return None
        self._tabs['curve'].setPoints(points)
        self._onEdited()
        return points

    def _swapLine(self):
        xy = self._tabs['line']
        a, b = xy._p1.text(), xy._p2.text()
        xy._p1.setText(b)
        xy._p2.setText(a)
        self._onEdited()

    def _lineScaffolds(self):
        try:
            from foamflow.base.scaffold.line_scaffold import LineScaffold
            from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
            return [s for s in ScaffoldsDB().getScaffolds().values()
                    if isinstance(s, LineScaffold)]
        except Exception:
            return []

    def _refreshLineFrom(self):
        current = self._lineFrom.currentData()
        self._lineFrom.blockSignals(True)
        self._lineFrom.clear()
        self._lineFrom.addItem(self.tr('Typed below'), '')
        for s in self._lineScaffolds():
            self._lineFrom.addItem(s.name, str(s.uuid))
        self._lineFrom.setCurrentIndex(max(0, self._lineFrom.findData(current or '')))
        self._lineFrom.blockSignals(False)
        try:
            from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
            self._lineSurface.setText(self.tr('Save as surface'))   # short: the 420 px panel
            self._lineSurface.setToolTip(self.tr('Save as surface {0}').format(
                ScaffoldsDB().getNewLineName()))
            self._lineSurface.setEnabled(True)
        except Exception:
            self._lineSurface.setText(self.tr('Save as surface'))
            self._lineSurface.setEnabled(False)

    def _lineFromChosen(self, *_):
        uid = self._lineFrom.currentData()
        scaffold = next((s for s in self._lineScaffolds() if str(s.uuid) == uid), None)
        if scaffold is None:
            return
        xy = self._tabs['line']
        xy._p1.setText(','.join([scaffold.point1X, scaffold.point1Y, scaffold.point1Z]))
        xy._p2.setText(','.join([scaffold.point2X, scaffold.point2Y, scaffold.point2Z]))
        xy._n.setValue(int(scaffold.numberOfSamples))
        self._onEdited()

    @qasync.asyncSlot()
    async def _saveLineSurface(self):
        try:
            scaffold = await self._saveLineSurfaceAsyncLocal()   # FF-0462: the operation's own body
        except Exception as exc:
            self._status.setText(str(exc))
            return
        self._status.setText(self.tr('Saved the line as surface {0}.').format(scaffold.name))

    async def _saveLineSurfaceAsync(self):
        from foamflow.base.scaffold.line_scaffold import LineScaffold
        from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
        pp = _pp()
        xy = self._tabs['line']
        p1 = pp._vec3(xy._p1.text())
        p2 = pp._vec3(xy._p2.text(), (1, 0, 0))
        db = ScaffoldsDB()
        scaffold = LineScaffold(uuid=uuid4(), name=db.getNewLineName(),
                                point1X=repr(p1[0]), point1Y=repr(p1[1]), point1Z=repr(p1[2]),
                                point2X=repr(p2[0]), point2Y=repr(p2[1]), point2Z=repr(p2[2]),
                                numberOfSamples=xy._n.value())
        await db.addScaffold(scaffold)
        self._refreshLineFrom()
        self._lineFrom.setCurrentIndex(max(0, self._lineFrom.findData(str(scaffold.uuid))))
        return scaffold

    def _updateWetted(self):
        pts = self._wallPoints
        if pts is None or len(pts) < 2:
            self._wetted.setText('–')
            return
        length = float(_pp().arcLength(np.asarray(pts, dtype=float))[-1])
        self._wetted.setText(f'{length:.4g} m')


def editorRefusal(editor, options=None):
    """The first reason ``results().plots`` would refuse what the editor holds
    (W4 PLOT G4-G7), or None. One implementation for the GUI and the API:
    ``plots.name_conflict`` (G4) and ``plots.editor_option_errors`` -- the API's
    ``normalize_options`` -- for malformed points (G5), curve cells (G6) and
    axis ranges (G7)."""
    from foamflow.services.results_api import plots as api_plots
    name = editor._name.text()
    errors: list = []
    if name and api_plots.check_name(name, errors) is None:
        return errors[0]['message']
    if name and editor._store is not None:
        conflict = api_plots.name_conflict(name, list(editor._store.plots()), editor._uuid)
        if conflict is not None:
            return api_plots.name_conflict_text(name, conflict)
    if options is None:
        try:
            options = editor.collectOptions()
        except ValueError as exc:
            return str(exc)
    errors = api_plots.editor_option_errors(editor.kind(), options)
    if not errors and options.get('region'):      # G9: the API's stale-region refusal
        errors = api_plots.region_errors(options['region'], _caseRegions())
    if errors:
        return f"{errors[0]['path']}: {errors[0]['message']}"
    return None


def _withRegion(editor, kind, options):
    """``options`` plus the plot's ``region`` (W4 PLOT G9) when one is chosen
    in the Region row and ``kind`` reads the mesh (``plots.REGION_KINDS``).
    Time / FFT plots read files: the row is not shown and no region is
    written, so the editor never builds what the API refuses as
    ``region: not_for_kind``."""
    from foamflow.services.results_api.plots import REGION_KINDS
    region = _currentRegion(editor)
    if region and kind in REGION_KINDS:
        return dict(options, region=region)
    return options


def _regionOf(editor) -> tuple:
    """``(region,)`` of the plot being edited, or ``()`` (every region)."""
    region = _currentRegion(editor)
    return (region,) if region else ()


# ------------------------------------------------------------ region row (G9, Phase C)
def _installRegionRow(editor):
    """The ``Region`` row of ``5 · Times`` (``results.plots.region``): every
    region of a multi-region case, offered only there.  A stored region the
    case no longer has stays selected (marked) so the save keeps it and the
    plot is refused as ``results().plots`` refuses it."""
    combo = QComboBox(editor._timesBox)
    combo.setObjectName('results.plots.region')
    combo.setToolTip(editor.tr('The region whose mesh (or Lagrangian cloud) the plot reads.'))
    editor._regionCombo = combo
    combo.currentIndexChanged.connect(lambda *_: _syncTimeRows(editor))   # FA-A70-1
    editor._timesForm.addRow(editor.tr('Region'), combo)
    if not hasattr(editor, '_plotRegion'):
        editor._plotRegion = ''
    _refreshRegions(editor)


def _caseRegions() -> list:
    from foamflow.services.results_api import plots as api_plots
    return api_plots.case_regions()


def _refreshRegions(editor):
    combo = getattr(editor, '_regionCombo', None)
    if combo is None:
        return
    keep = _currentRegion(editor)
    combo.blockSignals(True)
    try:
        combo.clear()
        combo.addItem(editor.tr('Every region'), '')
        for region in _caseRegions():
            if region:
                combo.addItem(region, region)
    finally:
        combo.blockSignals(False)
    _setRegion(editor, keep)


def _setRegion(editor, region: str):
    editor._plotRegion = region
    combo = getattr(editor, '_regionCombo', None)
    if combo is None:
        return
    combo.blockSignals(True)
    try:
        index = combo.findData(region)
        if index < 0:
            combo.addItem(editor.tr('{0} (not a region of this case)').format(region), region)
            index = combo.count() - 1
        combo.setCurrentIndex(index)
    finally:
        combo.blockSignals(False)
    _syncTimeRows(editor)


def _currentRegion(editor) -> str:
    combo = getattr(editor, '_regionCombo', None)
    if combo is None:
        return getattr(editor, '_plotRegion', '')
    return str(combo.currentData() or '')


def _syncTimeRows(editor):
    editor._timesForm.setRowVisible(editor._timeList, editor._times.currentData() == 'list')
    combo = getattr(editor, '_regionCombo', None)
    if combo is not None:
        regions = [combo.itemData(i) for i in range(combo.count()) if combo.itemData(i)]
        editor._timesForm.setRowVisible(combo, len(regions) > 1 or bool(_currentRegion(editor)))
    _syncFunctionObjectButton(editor)


def _syncFunctionObjectButton(editor):
    """FA-A70-1: "Add as function object" is offered only for a sampled plot
    that names one region on a multi-region case (regionFunctionObject.C:52-55)."""
    button = getattr(editor, '_foButton', None)
    if button is None:
        return
    try:
        sampled = editor.kind() in plot_builder.SAMPLED_KINDS
    except Exception:   # noqa: BLE001 - the editor is still being built
        return
    try:
        plot_builder.functionObjectRegion(_currentRegion(editor), _caseRegions())
        ready = True
    except ValueError:
        ready = False
    button.setEnabled(sampled and ready)


def _particleFrameAt(bar, time, region: str = ''):
    """``bar.particleFrame()`` at the plotted time and region: the bar reads the
    workspace time and the case-level cloud otherwise (G11: every time of an
    overlay drew the workspace time's histogram; G10: a region's cloud)."""
    hist = bar._hist
    saved = hist._time
    hist._time, bar._region = (None if time is None else str(time)), region
    try:
        return bar.particleFrame()
    finally:
        hist._time, bar._region = saved, ''


def _liveTimeFrame(editor):
    """FA-A54-1: the Over-time frame a live tick shows, built as Plot builds
    it (From/to window, moving average, Y scale, shown units), not the raw
    history."""
    frame = plot_builder.scaleFrame(editor._timeSeriesFrame('time'), editor._yScale.currentData())
    dims = getattr(editor, '_storedDims', None)
    if callable(dims):
        frame, _units = plot_builder.shownFrame(frame, dims)
    return frame


def _appendNote(editor, note):
    """Add a plot note (PLT-06/09/12: dropped points, values or columns) to the
    status line after whatever the plot already reported there."""
    if not note:
        return
    current = editor._status.text().strip()
    editor._status.setText(f'{current}  {note}' if current else str(note))


def _setBusy(on: bool):
    """PLT-07: a wait cursor while a plot is sampled."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    if QApplication.instance() is None:
        return
    if on:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    elif QApplication.overrideCursor() is not None:
        QApplication.restoreOverrideCursor()


def _collectNote(editor, frame, time=None):
    """Keep ``frame``'s note (PLT-06 left-out values, PLT-09 points outside the
    mesh) for the status line; it does not survive the later frame steps."""
    note = getattr(frame, 'attrs', {}).get('note') if frame is not None else None
    if note:
        prefix = f't={time}: ' if time is not None and len(editor._plotTimes()) > 1 else ''
        editor.__dict__.setdefault('_plotNotes', []).append(prefix + note)
    return frame


def _emptyColumnNotes(editor, frame) -> list:
    """PLT-12: the chart cannot draw a column with no finite value; say which."""
    empty = [str(c) for c in frame.columns
             if not np.isfinite(pd.to_numeric(frame[c], errors='coerce').to_numpy(dtype=float)).any()]
    if not empty:
        return []
    return [editor.tr('No finite values, not drawn: {0}.').format(', '.join(empty))]


def _installChecks(editor):
    """PLT-14: spin-box rejections reach the status line.  PLT-11: Rescan
    patches reads the Region row and reports an empty result."""
    plot_runtime.warmUp()   # R5-PLOT-04: matplotlib's font scan is not the first plot's wait
    plot_input_checks.reportRejections(editor, editor._status.setText)
    wall = editor._tabs.get('wall')
    if wall is not None:
        wall.scanRegion = lambda: _currentRegion(editor)
        wall.onScanned = lambda note: editor._status.setText(
            note or editor.tr('Patch list updated ({0} patches).').format(wall._patch.count()))


def _defaultLineFromModel(editor):
    """PLT-13: a new line plot runs along the model's longest side through its
    centre instead of (0,0,0)-(1,0,0)."""
    _layout().fillDefaults(editor)          # RG-42, RG-43, RG-73, RG-74: points, field and wall, only where untouched
#
#
#
#
#
#
#
#
#
#


# --- FA-A70-3 / FA-A70-4 (append): the plot's function object follows the plot ---------
def _wallSampleKey(editor) -> tuple:
    """What the cut points of a wall plot depend on: the plot, its region and the
    wall settings (patch, cutting plane, start, direction)."""
    tab = editor._tabs['wall']
    return (str(editor._uuid), _currentRegion(editor), tab._patch.currentText().strip(),
            tab._normal.currentText(), tab._origin.text().strip(), tab._start.currentText(),
            tab._startPoint.text().strip(), tab._dir.currentText())


def _freshWallPoints(editor):
    """The wall cut points when they were found with the current settings, else None
    (another plot was loaded or a wall option changed since the last plot)."""
    if getattr(editor, '_wallPointsKey', None) != _wallSampleKey(editor):
        return None
    return editor._wallPoints


def _syncPlotFunctionObject(editor, definition, caseRoot=None) -> None:
    """A saved plot that owns a ``sets`` function object (Add as function object)
    keeps it in step: a plot that is no longer a line/curve/wall sample loses it,
    otherwise it is planned again and re-written.  A function object that cannot
    be planned (a wall plot not plotted with its current settings) is left as it
    was and the status line says it samples the earlier plot."""
    from foamflow.coredb.user_function_objects_db import UserFunctionObjectsDB
    try:
        stored = UserFunctionObjectsDB.functionObjects(owner=plot_builder.plotOwner(definition.name))
    except Exception:   # noqa: BLE001 - no project: nothing is stored
        logger.debug('plots: stored function object not read', exc_info=True)
        return
    if not stored:
        return
    word = plot_builder.foName(definition.name)
    try:
        if caseRoot is None:
            from foamflow.services.results import result_files
            caseRoot = result_files.case_root()
        kind = editor.kind()
        if kind not in plot_builder.SAMPLED_KINDS:
            plot_builder.removeFunctionObject(caseRoot, definition.name)
            editor._status.setText(editor.tr(
                'Removed the function object "{0}": only a line, curve or wall plot is a sampled '
                'set.').format(word))
            return
        plot_builder.addFunctionObject(caseRoot, definition.name, editor.functionObject())
    except Exception as exc:   # noqa: BLE001 - shown in the status line
        logger.warning('plots: function object %s not updated: %s', word, exc)
        editor._status.setText(editor.tr(
            'The function object "{0}" still samples the earlier plot: {1}').format(word, exc))


# ----------------------------------------------------------------------------- D-PLOT (2026-11-18)
def _chartFrame(frame):
    """FF-0450: the frame the dock chart and the preview draw. A particle
    histogram is drawn in µm under "Diameter [µm]", as its image export draws it
    (``plot_paths.particleHistogramChartFrame``); every other frame as it is. The
    plotted data (data table, Export CSV, API) keeps the stored metres."""
    from foamflow.base.plot import plot_labels, plot_paths
    return plot_labels.namedFrame(plot_paths.particleHistogramChartFrame(frame))   # RG-124: plain names


def _flushPending(self) -> bool:
    """FF-0473 / FF-0477: write the autosave the 400 ms timer holds now, as its
    timeout would (``saveDefinition``). File > Save, Save as and save-on-close
    find it by name (main_window._flushPendingPageEdits); selecting another
    plot calls it first. False when nothing was pending."""
    timer = getattr(self, '_saveTimer', None)
    try:
        if timer is None or not timer.isActive():
            return False
    except RuntimeError:          # the timer's C++ side is gone with the editor
        return False
    timer.stop()
    self.saveDefinition()
    return True


PlotBuilderMixin.flushPending = _flushPending


# FF-0462 (one code path, 2026-11-20): Save as surface stores the line scaffold only through
# workspace.plot_editor.line.save_surface. The button's slot (_saveLineSurface) is rebound to that
# operation in plots_page.py; the operation's provider runs the former slot body, which now calls the
# store side by its kept name _saveLineSurfaceAsyncLocal. Any other caller of _saveLineSurfaceAsync
# goes through the operation too (result {surface, status}); with no Plots editor attached (no
# project), the former body runs. The call line in _saveLineSurface changed in place (FF-H712).
async def _saveLineSurfaceAsyncRouted(self):
    from foamflow.commands.shell import host
    if host.attached('plot_editor') is None:
        return await PlotBuilderMixin._saveLineSurfaceAsyncLocal(self)
    from foamflow.commands import session
    return await session().call_async('workspace.plot_editor.line.save_surface', {})


PlotBuilderMixin._saveLineSurfaceAsyncLocal = PlotBuilderMixin._saveLineSurfaceAsync
_saveLineSurfaceAsyncRouted.__wrapped__ = PlotBuilderMixin._saveLineSurfaceAsyncLocal
PlotBuilderMixin._saveLineSurfaceAsync = _saveLineSurfaceAsyncRouted


def _casePath(text):
    """FF-1119o: a plot's stored file path read against the case, as results().plots reads it."""
    from foamflow.services.results import result_files
    return str(result_files.case_path(text))


def _layout():
    """R11.26: the page's layout, first settings and large chart (``plot_editor_layout``)."""
    from foamflow.view.results.plots import plot_editor_layout
    return plot_editor_layout
