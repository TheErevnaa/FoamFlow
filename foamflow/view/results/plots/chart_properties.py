#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Properties panel of one chart (UI-E-012 / UI-E-014).

One panel per ChartWidget: series colour (shared ColourField), line width / style /
marker / show-hide, chart title, axis labels and ranges (automatic or fixed), log scale,
legend position / orientation / show-hide. The right-click and double-click editors of
the chart open this same panel focused on the object clicked (`focusOn`).
The panel never keeps state of its own: it reads from and writes to the chart.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QFrame, QLabel,
                               QLineEdit, QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from foamflow.view.widgets.chart_wigdet import LEGEND_CORNERS, LINE_STYLES, MARKERS
from foamflow.view.widgets.collapsible_group import CollapsibleGroup
from foamflow.view.widgets.colour_field import ColourField

PANEL_WIDTH = 280


def _fit(combo: QComboBox) -> QComboBox:
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(10)
    return combo


def _rangeSpin() -> QDoubleSpinBox:
    spin = QDoubleSpinBox()
    spin.setRange(-1e300, 1e300)
    spin.setDecimals(6)
    spin.setStepType(QDoubleSpinBox.StepType.AdaptiveDecimalStepType)
    spin.setMinimumWidth(80)
    return spin


class ChartPropertiesPanel(QScrollArea):
    """Side panel with the chart's editable properties."""

    def __init__(self, chart):
        super().__init__()
        self.setObjectName('chartPropertiesPanel')
        self._chart = chart
        self._busy = False
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFixedWidth(PANEL_WIDTH)

        body = QWidget()
        root = QVBoxLayout(body)
        root.setContentsMargins(6, 6, 6, 6)
        self.setWidget(body)

        self._sections = {}
        self._buildSeries(root)
        self._buildChart(root)
        self._buildAxis(root, 'x', self.tr('X axis'))
        self._buildAxis(root, 'y', self.tr('Y axis'))
        self._buildLegend(root)
        root.addStretch(1)

        chart.styleChanged.connect(self.refresh)
        self.refresh()

    # --- construction -------------------------------------------------------------
    def _section(self, root, key, title) -> QFormLayout:
        group = CollapsibleGroup(title, f'chartProps_{key}', self)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        holder = QWidget()
        holder.setLayout(form)
        group.setBodyWidget(holder)
        group.setCollapsed(False)
        root.addWidget(group)
        self._sections[key] = group
        return form

    def _buildSeries(self, root):
        form = self._section(root, 'series', self.tr('Series'))
        self.series = _fit(QComboBox())
        self.series.setObjectName('chartSeries')
        self.series.currentIndexChanged.connect(self._loadSeries)
        form.addRow(self.tr('Curve'), self.series)
        self.seriesVisible = QCheckBox(self.tr('Show'))
        self.seriesVisible.setObjectName('chartSeriesVisible')
        self.seriesVisible.toggled.connect(lambda on: self._setSeries(visible=on))
        form.addRow(self.seriesVisible)
        self.colour = ColourField('#1f77b4', name='chartSeriesColour')
        self.colour.colourChanged.connect(
            lambda colour: self._setSeries(color=colour.name()))
        form.addRow(self.tr('Colour'), self.colour)
        self.width = QSpinBox()
        self.width.setObjectName('chartSeriesWidth')
        self.width.setRange(1, 12)
        self.width.setSuffix(' px')
        self.width.valueChanged.connect(lambda v: self._setSeries(width=v))
        form.addRow(self.tr('Line width'), self.width)
        self.lineStyle = _fit(QComboBox())
        self.lineStyle.setObjectName('chartSeriesStyle')
        for key in LINE_STYLES:
            self.lineStyle.addItem(self.tr(key.capitalize()), key)
        self.lineStyle.currentIndexChanged.connect(
            lambda: self._setSeries(style=self.lineStyle.currentData()))
        form.addRow(self.tr('Line style'), self.lineStyle)
        self.marker = _fit(QComboBox())
        self.marker.setObjectName('chartSeriesMarker')
        for key in MARKERS:
            self.marker.addItem(self.tr(key.capitalize()), key)
        self.marker.currentIndexChanged.connect(
            lambda: self._setSeries(marker=self.marker.currentData()))
        form.addRow(self.tr('Marker'), self.marker)

    def _buildChart(self, root):
        form = self._section(root, 'chart', self.tr('Title'))
        self.title = QLineEdit()
        self.title.setObjectName('chartTitle')
        self.title.setPlaceholderText(self.tr('Chart title'))
        self.title.editingFinished.connect(self._titleEdited)
        form.addRow(self.tr('Title'), self.title)

    def _buildAxis(self, root, axis, title):
        form = self._section(root, axis, title)
        label = QLineEdit()
        label.setObjectName(f'chart{axis.upper()}Label')
        label.setPlaceholderText(self.tr('Axis label'))
        label.editingFinished.connect(lambda a=axis, e=label: self._chart.setAxisLabel(a, e.text().strip()))
        form.addRow(self.tr('Label'), label)
        auto = QCheckBox(self.tr('Automatic range'))
        auto.setObjectName(f'chart{axis.upper()}Auto')
        lo, hi = _rangeSpin(), _rangeSpin()
        lo.setObjectName(f'chart{axis.upper()}Min')
        hi.setObjectName(f'chart{axis.upper()}Max')
        form.addRow(auto)
        form.addRow(self.tr('Min'), lo)
        form.addRow(self.tr('Max'), hi)

        def changed(*args):
            lo.setEnabled(not auto.isChecked())
            hi.setEnabled(not auto.isChecked())
            if self._busy:
                return
            if auto.isChecked():
                _applyAutoRange(self, axis)
            else:
                if args and not lo.value() < hi.value():   # FF-0475: only the switch from Automatic
                    lo.setValue(self._chart.currentRange(axis)[0])
                    hi.setValue(self._chart.currentRange(axis)[1])
                _applyFixedRange(self, axis, lo, hi)   # FF-0475: a typed Min >= Max is refused

        auto.toggled.connect(changed)
        lo.editingFinished.connect(changed)
        hi.editingFinished.connect(changed)
        setattr(self, f'{axis}Label', label)
        setattr(self, f'{axis}Auto', auto)
        setattr(self, f'{axis}Min', lo)
        setattr(self, f'{axis}Max', hi)
        if axis == 'y':
            self.logY = QCheckBox(self.tr('Log scale'))
            self.logY.setObjectName('chartLogY')
            self.logY.toggled.connect(lambda on: None if self._busy else self._chart.setLogY(on))
            form.addRow(self.logY)

    def _buildLegend(self, root):
        form = self._section(root, 'legend', self.tr('Legend'))
        self.legendVisible = QCheckBox(self.tr('Show legend'))
        self.legendVisible.setObjectName('chartLegendVisible')
        self.legendVisible.toggled.connect(
            lambda on: None if self._busy else self._chart.setLegend(visible=on))
        form.addRow(self.legendVisible)
        self.legendPosition = _fit(QComboBox())
        self.legendPosition.setObjectName('chartLegendPosition')
        for key in LEGEND_CORNERS:
            self.legendPosition.addItem(self.tr(key.replace('-', ' ').capitalize()), key)
        self.legendPosition.currentIndexChanged.connect(
            lambda: None if self._busy else self._chart.setLegend(position=self.legendPosition.currentData()))
        form.addRow(self.tr('Position'), self.legendPosition)
        self.legendOrientation = _fit(QComboBox())
        self.legendOrientation.setObjectName('chartLegendOrientation')
        self.legendOrientation.addItem(self.tr('Vertical'), 'vertical')
        self.legendOrientation.addItem(self.tr('Horizontal'), 'horizontal')
        self.legendOrientation.currentIndexChanged.connect(
            lambda: None if self._busy else self._chart.setLegend(orientation=self.legendOrientation.currentData()))
        form.addRow(self.tr('Orientation'), self.legendOrientation)

    # --- chart <-> controls -------------------------------------------------------
    def _titleEdited(self):
        if self._busy:
            return
        text = self.title.text().strip()
        self._chart.setUserTitle(text if text else None)

    def _setSeries(self, **props):
        name = self.series.currentData()
        if self._busy or name is None:
            return
        self._chart.setSeriesProps(name, **props)

    def _loadSeries(self, *_):
        name = self.series.currentData()
        if name is None:
            return
        props = self._chart.seriesProps(name)
        was, self._busy = self._busy, True
        try:
            self.seriesVisible.setChecked(props['visible'])
            self.colour.setColour(props['color'])
            self.width.setValue(int(props['width']))
            self.lineStyle.setCurrentIndex(max(0, self.lineStyle.findData(props['style'])))
            self.marker.setCurrentIndex(max(0, self.marker.findData(props['marker'])))
        finally:
            self._busy = was

    def refresh(self, *_):
        """Re-read every control from the chart."""
        chart, style = self._chart, self._chart._style
        was, self._busy = self._busy, True
        try:
            names = chart.seriesNames()
            if names != [self.series.itemData(i) for i in range(self.series.count())]:
                current = self.series.currentData()
                self.series.clear()
                for name in names:
                    self.series.addItem(name, name)
                if current in names:
                    self.series.setCurrentIndex(names.index(current))
            self.series.setEnabled(bool(names))
            self._busy = was
            self._loadSeries()
            self._busy = True
            self.title.setText(style.get('title', chart._title or ''))
            for axis in ('x', 'y'):
                getattr(self, f'{axis}Label').setText(style.get(f'{axis}Label', ''))
                fixed = style.get(f'{axis}Range')
                auto = getattr(self, f'{axis}Auto')
                lo, hi = getattr(self, f'{axis}Min'), getattr(self, f'{axis}Max')
                auto.setChecked(not fixed)
                if fixed:
                    lo.setValue(fixed[0])
                    hi.setValue(fixed[1])
                lo.setEnabled(bool(fixed))
                hi.setEnabled(bool(fixed))
            self.logY.setChecked(bool(chart._logScale))
            legend = style.get('legend', {})
            self.legendVisible.setChecked(legend.get('visible', True))
            self.legendPosition.setCurrentIndex(max(0, self.legendPosition.findData(legend.get('position', 'top-left'))))
            self.legendOrientation.setCurrentIndex(
                max(0, self.legendOrientation.findData(legend.get('orientation', 'vertical'))))
        finally:
            self._busy = was

    def focusOn(self, kind: str, name: str = '') -> None:
        """Open on the object a right-click / double-click picked."""
        self.refresh()
        if kind == 'curve' and name:
            index = self.series.findData(name)
            if index >= 0:
                self.series.setCurrentIndex(index)
            target, key = self.colour.hexEdit, 'series'
        elif kind == 'axis-x':
            target, key = self.xLabel, 'x'
        elif kind == 'axis-y':
            target, key = self.yLabel, 'y'
        elif kind == 'legend':
            target, key = self.legendPosition, 'legend'
        else:
            target, key = self.title, 'chart'
        self._sections[key].setCollapsed(False)
        target.setFocus()
        self.ensureWidgetVisible(target)


# ----------------------------------------------------------------------------- S6-5 a2: by value
# Every panel built is listed (weakly) and one provider, the ``chart_properties``
# part, reaches them by index: workspace.chart_properties.list / state / set.
import weakref as _weakref  # noqa: E402

_PANELS: list = []


def _livePanels() -> list:
    import shiboken6
    out = []
    for ref in list(_PANELS):
        panel = ref()
        if panel is None or not shiboken6.isValid(panel):
            _PANELS.remove(ref)
            continue
        out.append(panel)
    return out


def _panelControls(panel) -> list:
    from PySide6.QtWidgets import QAbstractSpinBox
    out = []
    for w in panel.findChildren(QWidget):
        name = w.objectName()
        if not name.startswith('chart') or name == 'chartPropertiesPanel':
            continue
        if isinstance(w, QLineEdit) and isinstance(w.parentWidget(), (QAbstractSpinBox, QComboBox)):
            continue
        if isinstance(w, (QCheckBox, QComboBox, QAbstractSpinBox, QLineEdit)):
            out.append(w)
    return out


def _panelValue(w):
    if isinstance(w, QCheckBox):
        return w.isChecked()
    if isinstance(w, QComboBox):
        return w.currentData() if w.currentData() is not None else w.currentText()
    if isinstance(w, (QSpinBox, QDoubleSpinBox)):
        return w.value()
    return w.text()


def _panelType(w) -> str:
    for cls, name in ((QCheckBox, 'toggle'), (QComboBox, 'choice'), (QSpinBox, 'number'),
                      (QDoubleSpinBox, 'number'), (QLineEdit, 'text')):
        if isinstance(w, cls):
            return name
    return 'other'


class ChartPropertiesCommandHost:
    """The chart properties panels as the ``chart_properties`` part: plain values
    in and out; every change goes through the panel's own signals."""

    def alive(self) -> bool:
        return True

    def owns(self, widget) -> bool:
        return any(p is widget or p.isAncestorOf(widget) for p in _livePanels())

    def _panel(self, panel):
        from foamflow.commands import errors
        panels = _livePanels()
        if not 0 <= panel < len(panels):
            raise errors.NotFound(f'no chart properties panel {panel} (there are {len(panels)})',
                                  reason='no_panel')
        return panels[panel]

    def panels(self):
        return [{'panel': i, 'title': p.title.text() or (p._chart._title or ''),
                 'series': [p.series.itemData(k) for k in range(p.series.count())], 'shown': not p.isHidden()}
                for i, p in enumerate(_livePanels())]

    def state(self, panel):
        p = self._panel(panel)
        p.refresh()
        return {'panel': panel, 'shown': not p.isHidden(),
                'controls': [{'control': w.objectName(), 'type': _panelType(w), 'value': _panelValue(w),
                              'enabled': w.isEnabled()} for w in _panelControls(p)]}

    def setControl(self, panel, control, value):
        from foamflow.commands import errors
        from foamflow.commands.shell import kit
        p = self._panel(panel)
        if p.isHidden():
            raise errors.PreconditionFailed('the panel is not shown (the chart menu Properties... shows it)',
                                            reason='not_shown')
        found = [w for w in _panelControls(p) if w.objectName() == control]
        if not found:
            raise errors.NotFound(f'the panel has no control {control}', reason='no_control')
        w = found[0]
        if not w.isEnabled():
            raise errors.PreconditionFailed(f'{control} is disabled now', reason='disabled')
        if isinstance(w, QCheckBox):
            if not isinstance(value, bool):
                raise kit.bad('value', 'wrong_type', 'true or false')
            w.setChecked(value)
        elif isinstance(w, QComboBox):
            if isinstance(value, bool) or not isinstance(value, (str, int, float)):
                raise kit.bad('value', 'wrong_type', 'the data or text of an item')
            index = w.findData(value)
            if index < 0:
                index = w.findText(str(value))
            if index < 0:
                raise errors.ValidationFailed(errors=[errors.FieldError(
                    'value', 'not_a_choice', f'{value!r} is not an item of {control}',
                    choices=[w.itemData(i) for i in range(w.count())])])
            w.setCurrentIndex(index)
        elif isinstance(w, (QSpinBox, QDoubleSpinBox)):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise kit.bad('value', 'not_a_number', f'{value!r} is not a number')
            if value < w.minimum() or value > w.maximum():
                raise kit.bad('value', 'out_of_range', f'{value} is outside [{w.minimum()}, {w.maximum()}]')
            if isinstance(w, QSpinBox) and float(value) != int(value):
                raise kit.bad('value', 'not_an_integer', f'{value} is not an integer')
            w.setValue(int(value) if isinstance(w, QSpinBox) else float(value))
            w.editingFinished.emit()                      # Min / Max apply when the box is left
        else:
            if not isinstance(value, str):
                raise kit.bad('value', 'wrong_type', 'a string')
            w.setText(value)
            w.editingFinished.emit()
        return {'control': control, 'value': _panelValue(w)}


_PanelInitLocal = ChartPropertiesPanel.__init__


def _panelInit(self, chart):
    _PanelInitLocal(self, chart)
    _PANELS.append(_weakref.ref(self))
    from foamflow.commands.shell import host
    if not isinstance(host.attached('chart_properties'), ChartPropertiesCommandHost):
        host.attach('chart_properties', ChartPropertiesCommandHost())


_panelInit.__wrapped__ = _PanelInitLocal
ChartPropertiesPanel.__init__ = _panelInit


# ----------------------------------------------------------------------------- FF-0475 (D-PLOT)
_REFUSED_STYLE = 'border: 1px solid #d9534f;'


def _rangeNote(panel, axis, create=False):
    """The axis section's refusal line (made on the first refusal)."""
    name = f'chart{axis.upper()}RangeNote'
    note = panel.findChild(QLabel, name)
    if note is None and create:
        lo = getattr(panel, f'{axis}Min')
        form = lo.parentWidget().layout() if lo.parentWidget() is not None else None
        note = QLabel()
        note.setObjectName(name)
        note.setWordWrap(True)
        note.setStyleSheet('color: #d9534f;')
        if isinstance(form, QFormLayout):
            row, _role = form.getWidgetPosition(getattr(panel, f'{axis}Max'))
            form.insertRow(row + 1, note)
    return note


def _rangeRefusal(panel, axis):
    """The text shown while the fixed range of ``axis`` is refused, else ''."""
    note = _rangeNote(panel, axis)
    return note.text() if note is not None and not note.isHidden() else ''


def _markRange(panel, axis, text):
    for box in (getattr(panel, f'{axis}Min'), getattr(panel, f'{axis}Max')):
        box.setStyleSheet(_REFUSED_STYLE if text else '')
        box.setToolTip(text)
    note = _rangeNote(panel, axis, create=bool(text))
    if note is not None:
        note.setText(text)
        note.setVisible(bool(text))


def _applyAutoRange(panel, axis):
    _markRange(panel, axis, '')
    panel._chart.setAxisRange(axis)


def _applyFixedRange(panel, axis, lo, hi):
    """A fixed range is applied only when Min < Max; a typed Min >= Max is
    refused with a message beside the boxes, which stay marked (and the chart
    unchanged) until the pair is valid."""
    if not lo.value() < hi.value():
        _markRange(panel, axis, panel.tr('{0} axis: Min must be smaller than Max; the range was not '
                                         'changed.').format(axis.upper()))
        return False
    _markRange(panel, axis, '')
    panel._chart.setAxisRange(axis, lo.value(), hi.value())
    return True


_SetControlLocal = ChartPropertiesCommandHost.setControl


def _setControlChecked(self, panel, control, value):
    """workspace.chart_properties.set: a Min / Max the panel refuses (FF-0475)
    is validation_failed with the panel's text; the box keeps the value, as
    the window's box does."""
    from foamflow.commands.shell import kit
    out = _SetControlLocal(self, panel, control, value)
    p = self._panel(panel)
    for axis in ('x', 'y'):
        if control in (f'chart{axis.upper()}Min', f'chart{axis.upper()}Max'):
            text = _rangeRefusal(p, axis)
            if text:
                raise kit.bad('value', 'out_of_range', text)
    return out


_setControlChecked.__wrapped__ = _SetControlLocal
ChartPropertiesCommandHost.setControl = _setControlChecked


# ----------------------------------------------------------------------------- D-PLOT2 one code path (FF-0458)
# The curve controls (Show, Colour, Line width, Line style, Marker) run workspace.chart_properties.set, the
# operation an API client calls, when a project is open and the panel is shown; the operation sets the control
# and the panel's own body (``_setSeriesLocal``) applies it to the chart. When the control already holds the
# value (the window's own change: its signal has fired before the operation runs), the operation applies the
# control's value itself. A panel not shown, an operation running, or a refusal: the body as before.
import logging as _logging  # noqa: E402

_logger = _logging.getLogger(__name__)
_SERIES_CONTROLS = {'visible': 'chartSeriesVisible', 'color': 'chartSeriesColourHex', 'width': 'chartSeriesWidth',
                    'style': 'chartSeriesStyle', 'marker': 'chartSeriesMarker'}
_SERIES_KEYS = {control: key for key, control in _SERIES_CONTROLS.items()}
_setSeriesLocal = ChartPropertiesPanel._setSeries


def _seriesValue(panel, key):
    return {'visible': lambda: panel.seriesVisible.isChecked(), 'color': lambda: panel.colour.colour().name(),
            'width': lambda: panel.width.value(), 'style': lambda: panel.lineStyle.currentData(),
            'marker': lambda: panel.marker.currentData()}[key]()


def _routedPanelIndex(panel):
    """The panel's number for workspace.chart_properties.set, or None (the body as before)."""
    from foamflow.commands import session
    from foamflow.commands.shell import host
    from foamflow.coredb import coredb
    try:
        if not coredb.loaded() or session().depth or panel.isHidden():
            return None
        if not isinstance(host.attached('chart_properties'), ChartPropertiesCommandHost):
            return None
        panels = _livePanels()
        return panels.index(panel) if panel in panels else None
    except Exception:       # noqa: BLE001 - no addressable panel: the body as before
        return None


def _setSeriesRouted(self, **props):
    key = next(iter(props)) if len(props) == 1 else None
    index = None
    if key in _SERIES_CONTROLS and not self._busy and self.series.currentData() is not None:
        index = _routedPanelIndex(self)
    if index is None:
        self._seriesApplied = True
        return _setSeriesLocal(self, **props)
    from foamflow.commands import execute
    res = execute('workspace.chart_properties.set', {'panel': index, 'control': _SERIES_CONTROLS[key],
                                                     'value': props[key]})
    if not res['ok']:
        _tellRefused('workspace.chart_properties.set', res['error'], _logger)
        self._seriesApplied = True
        return _setSeriesLocal(self, **props)
    return None


_setSeriesRouted.__name__ = '_setSeries'
_setSeriesRouted.__qualname__ = 'ChartPropertiesPanel._setSeries'
_setSeriesRouted.__wrapped__ = _setSeriesLocal
ChartPropertiesPanel._setSeries = _setSeriesRouted
_SetControlBeforeSeries = ChartPropertiesCommandHost.setControl


def _setControlSeries(self, panel, control, value):
    """workspace.chart_properties.set on a curve control: when setting the control
    fired no change (it held the value), the control's value is applied here."""
    key = _SERIES_KEYS.get(control)
    if key is None:
        return _SetControlBeforeSeries(self, panel, control, value)
    p = self._panel(panel)
    p._seriesApplied = False
    out = _SetControlBeforeSeries(self, panel, control, value)
    if not p._seriesApplied and not p._busy and p.series.currentData() is not None:
        _setSeriesLocal(p, **{key: _seriesValue(p, key)})
    return out


_setControlSeries.__wrapped__ = _SetControlBeforeSeries
ChartPropertiesCommandHost.setControl = _setControlSeries


# FF-0259 (owner's decision 2026-11-19): the panel shows the chart's stable id (the
# id the API names it by: widgets.chart.*), selectable so it can be copied.
# (Added by ChartWidget.propertiesPanel, chart_wigdet.py tail; the panel's __init__ is not rebound.)
def addChartIdRow(panel, chart) -> None:
    """Put the "Chart id" row at the top of ``panel`` (once)."""
    if getattr(panel, 'chartIdLabel', None) is not None:
        return
    row = QWidget()
    form = QFormLayout(row)
    form.setContentsMargins(0, 0, 0, 0)
    panel.chartIdLabel = QLabel('')
    panel.chartIdLabel.setObjectName('chartIdLabel')
    panel.chartIdLabel.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    panel.chartIdLabel.setToolTip(panel.tr('The id of this chart: the API names the chart by it '
                                           '(widgets.chart.*). It never changes and is never given to '
                                           'another chart.'))
    form.addRow(panel.tr('Chart id'), panel.chartIdLabel)
    panel.widget().layout().insertWidget(0, row)
    chart_id = getattr(chart, 'chartId', None)
    if callable(chart_id):
        try:
            panel.chartIdLabel.setText(chart_id())
        except Exception:   # noqa: BLE001 - the panel still opens without the id
            _logging.getLogger(__name__).exception('chart properties: the chart id was not read')


# ----------------------------------------------------------------------------- FF-0458 (step 4 S4, 2026-11-20)
# The title, axis (label, Automatic range, Min, Max, Log scale) and legend (Show, Position, Orientation)
# controls run workspace.chart_properties.set too, as the curve controls do (D-PLOT2 above): when a project is
# open and the panel is shown, the window's change is the operation; the operation sets the control and the
# panel's own body applies it to the chart (the one chart: no second figure path). A control that already
# holds the value (the window's own change) is applied by the operation itself. A panel not shown, an
# operation running, or a refusal: the body as before. Appended: the lines above are register-cited (FF-H712).
_titleEditedLocal = ChartPropertiesPanel._titleEdited
_applyAutoRangeLocal = _applyAutoRange
_applyFixedRangeLocal = _applyFixedRange


def _routeControl(panel, control, value, local):
    """workspace.chart_properties.set for ``control``, else ``local()``."""
    index = None if panel._busy else _routedPanelIndex(panel)
    if index is None:
        panel._controlApplied = True
        return local()
    from foamflow.commands import execute
    res = execute('workspace.chart_properties.set', {'panel': index, 'control': control, 'value': value})
    if not res['ok']:
        _tellRefused('workspace.chart_properties.set', res['error'], _logger)
        if res['error'].get('code') != 'validation_failed':   # a refused Min / Max is marked already
            panel._controlApplied = True
            return local()
    return None


def _titleEditedRouted(self):
    if self._busy:
        return None
    return _routeControl(self, 'chartTitle', self.title.text(), lambda: _titleEditedLocal(self))


def _axisLabelEdited(panel, axis):
    label = getattr(panel, f'{axis}Label')
    return _routeControl(panel, f'chart{axis.upper()}Label', label.text(),
                         lambda: panel._chart.setAxisLabel(axis, label.text().strip()))


def _logYToggled(panel, on):
    if panel._busy:
        return None
    return _routeControl(panel, 'chartLogY', bool(on), lambda: panel._chart.setLogY(on))


def _legendChanged(panel, key):
    if panel._busy:
        return None
    widget, control = {'visible': (panel.legendVisible, 'chartLegendVisible'),
                       'position': (panel.legendPosition, 'chartLegendPosition'),
                       'orientation': (panel.legendOrientation, 'chartLegendOrientation')}[key]
    value = widget.isChecked() if key == 'visible' else widget.currentData()
    return _routeControl(panel, control, value, lambda: panel._chart.setLegend(**{key: value}))


def _applyAutoRangeRouted(panel, axis):
    return _routeControl(panel, f'chart{axis.upper()}Auto', True, lambda: _applyAutoRangeLocal(panel, axis))


def _applyFixedRangeRouted(panel, axis, lo, hi):
    """The control the window changed: Min or Max (the one that differs from the chart's fixed range), else
    the switch from Automatic."""
    fixed = (getattr(panel._chart, '_style', None) or {}).get(f'{axis}Range')
    A = axis.upper()
    if fixed and lo.value() != fixed[0]:
        control, value = f'chart{A}Min', lo.value()
    elif fixed and hi.value() != fixed[1]:
        control, value = f'chart{A}Max', hi.value()
    else:
        control, value = f'chart{A}Auto', False
    out = _routeControl(panel, control, value, lambda: _applyFixedRangeLocal(panel, axis, lo, hi))
    return out if out is not None else not _rangeRefusal(panel, axis)


def _applyAxisControl(panel, axis):
    lo, hi = getattr(panel, f'{axis}Min'), getattr(panel, f'{axis}Max')
    if getattr(panel, f'{axis}Auto').isChecked():
        return _applyAutoRangeLocal(panel, axis)
    return _applyFixedRangeLocal(panel, axis, lo, hi)


#: control -> the panel's own body applying the control's present value (the operation's fallback)
_CHART_APPLIERS = {
    'chartTitle': lambda p: _titleEditedLocal(p),
    'chartXLabel': lambda p: p._chart.setAxisLabel('x', p.xLabel.text().strip()),
    'chartYLabel': lambda p: p._chart.setAxisLabel('y', p.yLabel.text().strip()),
    'chartXAuto': lambda p: _applyAxisControl(p, 'x'),
    'chartYAuto': lambda p: _applyAxisControl(p, 'y'),
    'chartLogY': lambda p: p._chart.setLogY(p.logY.isChecked()),
    'chartLegendVisible': lambda p: p._chart.setLegend(visible=p.legendVisible.isChecked()),
    'chartLegendPosition': lambda p: p._chart.setLegend(position=p.legendPosition.currentData()),
    'chartLegendOrientation': lambda p: p._chart.setLegend(orientation=p.legendOrientation.currentData()),
}
_SetControlBeforeChart = ChartPropertiesCommandHost.setControl


def _setControlChart(self, panel, control, value):
    """workspace.chart_properties.set on a title, axis or legend control: when setting the control fired no
    change (it held the value), the control's value is applied here."""
    apply = _CHART_APPLIERS.get(control)
    if apply is None:
        return _SetControlBeforeChart(self, panel, control, value)
    p = self._panel(panel)
    p._controlApplied = False
    out = _SetControlBeforeChart(self, panel, control, value)
    if not p._controlApplied and not p._busy:
        apply(p)
    return out


_buildAxisToChart = ChartPropertiesPanel._buildAxis
_buildLegendToChart = ChartPropertiesPanel._buildLegend


def _buildAxisRouted(self, root, axis, title):
    """The axis label and Log scale were connected to the chart itself (lambdas); they are connected to their
    routed slots instead (Automatic range, Min and Max reach _applyAutoRange / _applyFixedRange, rebound
    below; the title is its method, rebound below)."""
    _buildAxisToChart(self, root, axis, title)
    label = getattr(self, f'{axis}Label')
    label.editingFinished.disconnect()
    label.editingFinished.connect(lambda: _axisLabelEdited(self, axis))
    if axis == 'y':
        self.logY.toggled.disconnect()
        self.logY.toggled.connect(lambda on: _logYToggled(self, on))


def _buildLegendRouted(self, root):
    _buildLegendToChart(self, root)
    self.legendVisible.toggled.disconnect()
    self.legendVisible.toggled.connect(lambda *_: _legendChanged(self, 'visible'))
    self.legendPosition.currentIndexChanged.disconnect()
    self.legendPosition.currentIndexChanged.connect(lambda *_: _legendChanged(self, 'position'))
    self.legendOrientation.currentIndexChanged.disconnect()
    self.legendOrientation.currentIndexChanged.connect(lambda *_: _legendChanged(self, 'orientation'))


_titleEditedRouted.__name__ = '_titleEdited'
_titleEditedRouted.__qualname__ = 'ChartPropertiesPanel._titleEdited'
_titleEditedRouted.__wrapped__ = _titleEditedLocal
ChartPropertiesPanel._titleEdited = _titleEditedRouted
_applyAutoRangeRouted.__name__, _applyAutoRangeRouted.__wrapped__ = '_applyAutoRange', _applyAutoRangeLocal
_applyFixedRangeRouted.__name__, _applyFixedRangeRouted.__wrapped__ = '_applyFixedRange', _applyFixedRangeLocal
_applyAutoRange = _applyAutoRangeRouted        # the axis sections' closures read these names when they run
_applyFixedRange = _applyFixedRangeRouted
_setControlChart.__wrapped__ = _SetControlBeforeChart
ChartPropertiesCommandHost.setControl = _setControlChart
_buildAxisRouted.__name__, _buildAxisRouted.__wrapped__ = '_buildAxis', _buildAxisToChart
_buildLegendRouted.__name__, _buildLegendRouted.__wrapped__ = '_buildLegend', _buildLegendToChart
ChartPropertiesPanel._buildAxis = _buildAxisRouted
ChartPropertiesPanel._buildLegend = _buildLegendRouted


# FF-0511 (2026-11-21; module tail): a refusal of the routed slots above that call ``execute`` (or
# ``call_async``) themselves is told through the main window's one refusal notice
# (commands.shell.host.refused, FF-0468), which also logs it; it reached only the debug log.
# Appended so no cited line moves (FF-H712).
def _tellRefused(op, error, log=None):
    from foamflow.commands.shell import host as _refusalHost
    return _refusalHost.refused(op, error, log)
