#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Round-trip saved PlotDefinition options through the existing plot tabs."""
from __future__ import annotations

import json

from PySide6.QtCore import Qt, QTimer

from foamflow.base.plot.plot_definition import PlotDefinitionManager


def _setComboData(combo, value):
    index = combo.findData(value)
    if index >= 0:
        combo.setCurrentIndex(index)


def _loadChartStyle(text) -> dict:
    """Chart style saved with a plot; a missing or damaged value is today's defaults."""
    try:
        style = json.loads(text) if text else {}
    except (TypeError, ValueError):
        return {}
    return style if isinstance(style, dict) else {}


def applyPlotDefinition(widget, definition) -> None:
    options = dict(definition.options or {})
    kind = definition.kind
    widget._chartStyle = _loadChartStyle(options.get('chartStyle'))
    if kind == 'xy':
        widget._p1.setText(options.get('point1', widget._p1.text()))
        widget._p2.setText(options.get('point2', widget._p2.text()))
        widget._n.setValue(int(options.get('samples', widget._n.value())))
        widget._fields.setText(options.get('fields', widget._fields.text()))
        _setComboData(widget._xAxis, options.get('xAxis', 'arc'))
        widget._cumulative.setChecked(options.get('cumulative', 'false') == 'true')
        widget._logY.setChecked(options.get('logY', 'false') == 'true')
    elif kind == 'history':
        ordered = list(dict.fromkeys(filter(None, options.get('paths', '').split('|'))))
        wanted = set(ordered)       # FA-RR2-4: the stored order is the series order
        for index in range(widget._tree.topLevelItemCount()):
            item = widget._tree.topLevelItem(index)
            if item.data(0, Qt.ItemDataRole.UserRole) in wanted:
                item.setSelected(True)
        widget._selectedPaths = ordered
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
    options = _collectKindOptions(widget, kind)
    style = getattr(widget, '_chartStyle', None)
    if style and options:
        options['chartStyle'] = json.dumps(style, sort_keys=True)
    return options


def _collectKindOptions(widget, kind: str) -> dict:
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
        definition.options = _mergedOptions(definition, collectPlotOptions(widget, definition.kind))   # FF-0447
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


# ----------------------------------------------------------------------------- FF-0447 (D-PLOT)
def _parseSeries(text) -> list:
    rows = []
    for part in str(text or '').split(';'):
        quantity, _, style = part.partition('|')
        rows.append((quantity, style or 'line'))
    return rows


def _seriesText(rows) -> str:
    return ';'.join(f'{q}|{s}' for q, s in rows)


def _mergedOptions(definition, collected: dict) -> dict:
    """The options the old Plot dialog stores on an edit (FF-0447).

    The dialog collects only its 4-7 keys; every other option a plot made in
    the Plots editor or by an operation holds (series and their styles, the
    export block, region, times, axis and chart keys) is kept. Where the editor
    keeps the dialog's value under a key of its own, that key follows the edit,
    so the editor shows what the dialog set: ``logy`` follows a line plot's
    ``logY``; ``series`` follows a changed ``fields`` (rows of a field still
    listed keep their quantity and style, a new field is a line) or a changed
    histogram ``field``."""
    from foamflow.base.plot import plot_builder
    old = dict(definition.options or {})
    merged = dict(old)
    merged.update(collected)
    kind = definition.kind
    if kind == 'xy':
        if 'logy' in old and 'logY' in collected:
            merged['logy'] = collected['logY']
        fields = [f.strip() for f in str(collected.get('fields', '')).split(',') if f.strip()]
        if 'series' in old and plot_builder.seriesFields(q for q, _s in _parseSeries(old['series'])) != fields:
            rows = [(q, s) for q, s in _parseSeries(old['series']) if q and plot_builder.baseField(q) in fields]
            covered = {plot_builder.baseField(q) for q, _s in rows}
            rows += [(f, 'line') for f in fields if f not in covered]
            merged['series'] = _seriesText(rows or [('', 'line')])
    elif kind == 'histogram':
        field = str(collected.get('field', '')).strip()
        rows = _parseSeries(old.get('series', ''))
        if 'series' in old and plot_builder.baseField(rows[0][0]) != field:
            merged['series'] = _seriesText([(field, rows[0][1])] + rows[1:])
    return merged
