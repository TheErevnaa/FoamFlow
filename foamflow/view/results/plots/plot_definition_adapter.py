#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Round-trip saved PlotDefinition options through the existing plot tabs."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer

from foamflow.base.plot.plot_definition import PlotDefinitionManager


def _setComboData(combo, value):
    index = combo.findData(value)
    if index >= 0:
        combo.setCurrentIndex(index)


def applyPlotDefinition(widget, definition) -> None:
    options = dict(definition.options or {})
    kind = definition.kind
    if kind == 'xy':
        widget._p1.setText(options.get('point1', widget._p1.text()))
        widget._p2.setText(options.get('point2', widget._p2.text()))
        widget._n.setValue(int(options.get('samples', widget._n.value())))
        widget._fields.setText(options.get('fields', widget._fields.text()))
        _setComboData(widget._xAxis, options.get('xAxis', 'arc'))
        widget._cumulative.setChecked(options.get('cumulative', 'false') == 'true')
        widget._logY.setChecked(options.get('logY', 'false') == 'true')
    elif kind == 'history':
        wanted = set(filter(None, options.get('paths', '').split('|')))
        for index in range(widget._tree.topLevelItemCount()):
            item = widget._tree.topLevelItem(index)
            if item.data(0, Qt.ItemDataRole.UserRole) in wanted:
                item.setSelected(True)
        widget._selectedPaths = list(wanted)
        widget._live.setChecked(options.get('live', 'false') == 'true')
    elif kind == 'histogram':
        widget._field.setText(options.get('field', widget._field.text()))
        widget._bins.setValue(int(options.get('bins', widget._bins.value())))
    elif kind == 'fft':
        widget._file.setText(options.get('file', widget._file.text()))
        widget._column.setText(options.get('column', widget._column.text()))
        _setComboData(widget._window, options.get('window', 'none'))
        _setComboData(widget._output, options.get('output', 'hz'))


def collectPlotOptions(widget, kind: str) -> dict:
    if kind == 'xy':
        return {
            'point1': widget._p1.text(), 'point2': widget._p2.text(),
            'samples': str(widget._n.value()), 'fields': widget._fields.text(),
            'xAxis': str(widget._xAxis.currentData()),
            'cumulative': str(widget._cumulative.isChecked()).lower(),
            'logY': str(widget._logY.isChecked()).lower(),
        }
    if kind == 'history':
        return {'paths': '|'.join(widget.selectedPaths() or widget._selectedPaths),
                'live': str(widget._live.isChecked()).lower()}
    if kind == 'histogram':
        return {'field': widget._field.text(), 'bins': str(widget._bins.value())}
    if kind == 'fft':
        return {'file': widget._file.text(), 'column': widget._column.text(),
                'window': str(widget._window.currentData()),
                'output': str(widget._output.currentData())}
    return {}


def attachPlotDefinition(widget, definition) -> None:
    applyPlotDefinition(widget, definition)
    timer = QTimer(widget)
    timer.setSingleShot(True)
    timer.setInterval(200)

    def save():
        definition.options = collectPlotOptions(widget, definition.kind)
        PlotDefinitionManager.updatePlot(definition)

    timer.timeout.connect(save)
    signals = []
    kind = definition.kind
    if kind == 'xy':
        signals = [widget._p1.textChanged, widget._p2.textChanged,
                   widget._n.valueChanged, widget._fields.textChanged,
                   widget._xAxis.currentIndexChanged,
                   widget._cumulative.toggled, widget._logY.toggled]
    elif kind == 'history':
        signals = [widget._tree.itemSelectionChanged, widget._live.toggled]
    elif kind == 'histogram':
        signals = [widget._field.textChanged, widget._bins.valueChanged]
    elif kind == 'fft':
        signals = [widget._file.textChanged, widget._column.textChanged,
                   widget._window.currentIndexChanged,
                   widget._output.currentIndexChanged]
    for signal in signals:
        signal.connect(lambda *_: timer.start())
    widget._plotDefinitionTimer = timer
