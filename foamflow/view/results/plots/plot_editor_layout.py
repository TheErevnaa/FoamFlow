#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Results > Plots: how the page is laid out and what it starts with (R11.26).

* RG-40  Plot, its neighbours and the status line stand under the scroll area:
         they are in view whatever section is scrolled to.
* RG-41  the drawn plot is shown large over the 3D view (``showLarge``); the small
         strip in the page is gone (``_preview`` keeps the picture, unseen).
* RG-39  "2 · Where to sample" is as tall as the kind chosen, not the tallest kind
         (``plot_sections.KindStack``).
* RG-42 / RG-43 / RG-73 / RG-74 / RG-138  a plot that was not set up yet starts with
         points inside the model, the field on screen and the first wall.
* RG-75 / RG-150  a histogram shows the rows its source uses and is drawn as bars.
* RG-76  a missing or wrong input is told at its field, which is marked.
* RG-77  residual files switch Log Y on.
* RG-78  the spectrum's series is picked from the monitors, as in Over time.

``install(editor)`` runs last in ``PlotEditor.__init__``.
"""
from __future__ import annotations

import logging
import re

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from foamflow.base.plot import plot_builder, plot_labels
from foamflow.view.theming.live import setTone

logger = logging.getLogger(__name__)

PICTURE_KINDS = ('pie', 'box', 'polar')     # pyqtgraph draws none of these: the page's picture is shown
UNTOUCHED = {'p1': '0,0,0', 'p2': '1,0,0', 'curve': '0.0,0.0,0.0;0.5,0.2,0.0;1.0,0.0,0.0',
             'origin': '0,0,0', 'startPoint': '0,0,0', 'seed': '0, 0, 0'}


def install(editor) -> None:
    _footer(editor)
    _fftPicker(editor)
    _message(editor)
    bar = editor._histBar
    bar._source.currentIndexChanged.connect(lambda *_: syncHistogram(editor))
    editor._kind.currentIndexChanged.connect(lambda *_: _afterKind(editor))
    editor._tabs['time']._tree.itemSelectionChanged.connect(lambda: _residualLog(editor))
    editor._previewTimer.timeout.connect(lambda: refreshLarge(editor))
    _afterKind(editor)


# ----------------------------------------------------------------- RG-40, RG-41: the footer
def _footer(editor) -> None:
    body = editor._body.layout()
    foot = QWidget(editor)
    foot.setObjectName('results.plots.footer')
    lay = QVBoxLayout(foot)
    lay.setContentsMargins(6, 4, 6, 4)
    actions = editor._body.findChild(QWidget, 'results.plots.actions')
    for w in (actions, editor._status):
        body.removeWidget(w)
        lay.addWidget(w)
    editor.layout().addWidget(foot)
    editor._footer = foot
    editor._preview.setMinimumHeight(0)
    editor._preview.hide()


# ----------------------------------------------------------------- RG-75, RG-150: the histogram's rows
def _formRow(widget, visible: bool) -> None:
    from foamflow.view.results.plots.plot_p4_panels import _formOf
    form = _formOf(widget)
    if form is not None:
        form.setRowVisible(widget, visible)


def syncHistogram(editor) -> None:
    bar = editor._histBar
    particles = bar._source.currentData() == 'particles'
    _formRow(bar._cloud, particles)
    _formRow(bar._quantity, particles)
    _formRow(editor._weight, not particles)
    if editor.kind() == 'hist':
        editor._series.setVisible(not particles)
        editor._seriesHint.setText(editor.tr('The number of particles in each bin.') if particles
                                   else editor.tr('Pick each series in 2 · Where to sample.'))
        editor._seriesHint.setVisible(particles)


def _afterKind(editor) -> None:
    kind = editor.kind()
    editor._seriesHint.setText(editor.tr('Pick each series in 2 · Where to sample.'))
    syncHistogram(editor)
    if not editor._loading and getattr(editor, '_p4', None):
        chart = editor._p4['chart']
        want = {'hist': 'bar'}.get(kind)
        if want and chart.currentData() == 'xy':
            chart.setCurrentIndex(chart.findData(want))
            editor._autoBars = True
        elif not want and getattr(editor, '_autoBars', False) and chart.currentData() == 'bar':
            chart.setCurrentIndex(chart.findData('xy'))
            editor._autoBars = False
        fillDefaults(editor)
    if kind == 'fft':
        refreshFftPicker(editor)
    clearMark(editor)


# ----------------------------------------------------------------- the first settings of a plot
def fieldOnScreen(editor) -> str:
    """The quantity (``p``, ``mag(U)``, ``U_x``) that colours the graphic shown now, '' when none."""
    page = editor._workspace
    try:
        uids = page._viewport.activeGraphicUids()
        graphic = page._resolveGraphic(uids[-1]) if uids else None
        if graphic is None:
            return ''
        from foamflow.base.constants import FieldType, VectorComponent
        from foamflow.openfoam.solver_field import getSolverFieldName
        name = getSolverFieldName(graphic.field)
        if graphic.field.type != FieldType.VECTOR:
            return name
        part = {VectorComponent.X: 'x', VectorComponent.Y: 'y', VectorComponent.Z: 'z'}.get(graphic.fieldComponent)
        return f'{name}_{part}' if part else f'mag({name})'
    except Exception:   # noqa: BLE001 - no viewport, no graphic, a coordinate: the first field is used
        logger.debug('plots: the field on screen is not known', exc_info=True)
        return ''


def firstField(editor) -> str:
    keys = [k for k, _label in editor._series._options]
    if not keys:
        return ''
    shown = fieldOnScreen(editor)
    if shown in keys:
        return shown
    return next((k for k in ('p', 'p_rgh', 'mag(U)', 'T') if k in keys), keys[0])


def modelBounds():
    try:
        from foamflow.view.results.workspace.surface_geometry import meshBounds
        return meshBounds()
    except Exception:   # noqa: BLE001 - no mesh: the page's own values stay
        logger.debug('plots: no model bounds', exc_info=True)
        return None


def wallNames() -> list:
    """The wall patches of the open case, in the project's order."""
    try:
        from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
        return [str(row[1]) for row in BoundaryDB.getBoundaryConditionsByType(BoundaryType.WALL)]
    except Exception:   # noqa: BLE001 - no project
        logger.debug('plots: walls not read', exc_info=True)
        return []


def _patchBounds(name):
    try:
        from foamflow.view.results.workspace.surface_geometry import patchDataset
        data = patchDataset(name)
        b = data.GetBounds() if data is not None else None
        return b if b is not None and b[1] >= b[0] else None
    except Exception:   # noqa: BLE001 - the model's bounds are used
        return None


def fillDefaults(editor) -> None:
    """Points, field and wall of a plot whose inputs are still those of an empty page.
    A value typed, picked or stored is never changed."""
    options = [k for k, _label in editor._series._options]
    if options and editor.kind() in plot_builder.SAMPLED_KINDS + ('scatter', 'hist'):
        series = editor._series.series()
        blank = series in ([''], []) or (editor.kind() == 'hist' and series == ['p'] and 'p' not in options)
        if blank:
            style = 'markers' if editor.kind() == 'scatter' else 'line'
            editor._series.setSeries([(firstField(editor), style)])
            _storeSeries(editor)
    bounds = modelBounds()
    line = plot_builder.defaultLine(bounds)
    if line is not None:
        xy, curve, wall = editor._tabs['line'], editor._tabs['curve'], editor._tabs['wall']
        text = plot_builder.pointText
        if (_plain(xy._p1.text()), _plain(xy._p2.text())) == (UNTOUCHED['p1'], UNTOUCHED['p2']):
            xy._p1.setText(text(line[0]))
            xy._p2.setText(text(line[1]))
        if curve.pointsText() == UNTOUCHED['curve']:
            curve.setPoints([tuple(float(v) for v in text(p).split(','))
                             for p in plot_builder.defaultCurve(bounds)])
    wall = editor._tabs['wall']
    names = wallNames()
    if not wall._patch.currentText().strip() and names:
        known = [wall._patch.itemText(i) for i in range(wall._patch.count())]
        wall._patch.blockSignals(True)
        wall._patch.addItems([n for n in names if n not in known])
        wall._patch.setCurrentIndex(-1)
        wall._patch.setEditText(names[0])
        wall._patch.blockSignals(False)
    box = _patchBounds(wall._patch.currentText().strip()) or bounds
    if box is not None:
        centre = plot_builder.pointText([0.5 * (box[2 * i] + box[2 * i + 1]) for i in range(3)])
        for edit, key in ((wall._origin, 'origin'), (wall._startPoint, 'startPoint')):
            if _plain(edit.text()) == UNTOUCHED[key]:
                edit.setText(centre)
        row = editor._p4.get('pathline')
        if row is not None and row.seed.text() == UNTOUCHED['seed'] and bounds is not None:
            row.seed.setText(plot_builder.pointText([0.5 * (bounds[2 * i] + bounds[2 * i + 1]) for i in range(3)]))


def _plain(text: str) -> str:
    return (text or '').replace(' ', '')


def _storeSeries(editor) -> None:
    kind, series = editor.kind(), editor._series.series()
    if kind in plot_builder.SAMPLED_KINDS:
        editor._tabs[kind]._fields.setText(','.join(plot_builder.seriesFields(series)))
    elif kind == 'hist':
        editor._tabs['hist']._field.setText(plot_builder.baseField(series[0]))


def pickedText(x, y, z) -> str:
    """A picked point rounded to a hundred-thousandth of the model (RG-138)."""
    bounds = modelBounds()
    size = max((bounds[2 * i + 1] - bounds[2 * i] for i in range(3)), default=0.0) if bounds else 0.0
    if size <= 0:
        return ','.join(f'{v:.6g}' for v in (x, y, z))
    places = max(0, 5 - int(np.floor(np.log10(size))))
    return ','.join(f'{round(float(v), places) + 0.0:.12g}' for v in (x, y, z))


# ----------------------------------------------------------------- RG-77: residuals
def _residualLog(editor) -> None:
    paths = [str(p).replace('\\', '/') for p in editor._tabs['time'].selectedPaths()]
    residual = bool(paths) and all(plot_labels.isResidual(p) for p in paths)
    if editor._loading:
        return
    if residual and not editor._logY.isChecked():
        editor._logY.setChecked(True)
        editor._autoLog = True
    elif paths and not residual and getattr(editor, '_autoLog', False):
        editor._logY.setChecked(False)
        editor._autoLog = False


# ----------------------------------------------------------------- RG-78: the spectrum's series
def _fftPicker(editor) -> None:
    tr = editor.tr
    tab = editor._tabs['fft']
    form = editor._fftForm = _firstForm(tab)
    monitor, quantity = QComboBox(), QComboBox()
    monitor.setObjectName('results.plots.fft.monitor')
    quantity.setObjectName('results.plots.fft.quantity')
    monitor.setToolTip(tr('The monitors, probes and reports this case has written'))
    for combo in (monitor, quantity):
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(8)
    form.insertRow(0, tr('Monitor'), monitor)
    form.insertRow(1, tr('Quantity'), quantity)
    for widget, text in ((tab._file, tr('Or a file')), (tab._column, tr('Column in the file'))):
        label = form.labelForField(widget) or form.labelForField(widget.parentWidget())
        if label is None:       # the file sits in a row of its own with Browse
            for row in range(form.rowCount()):
                item = form.itemAt(row, QFormLayout.ItemRole.FieldRole)
                if item is not None and item.layout() is not None and item.layout().indexOf(widget) >= 0:
                    head = form.itemAt(row, QFormLayout.ItemRole.LabelRole)
                    label = head.widget() if head is not None else None
        if label is not None:
            label.setText(text)
    note = QLabel(tr('The mean and a steady drift are taken out of the series before the spectrum.'))
    note.setObjectName('results.plots.fft.note')
    note.setWordWrap(True)
    form.addRow(note)
    tab._monitorPick, tab._quantityPick = monitor, quantity

    def fromMonitor(*_):
        path = monitor.currentData()
        if path:
            tab._file.setText(path)
            tab._column.setText('')
            _fillQuantities(editor)
            editor._onEdited()

    def fromQuantity(*_):
        name = quantity.currentData()
        if name:
            tab._column.setText(name)
            editor._onEdited()

    monitor.currentIndexChanged.connect(fromMonitor)
    quantity.currentIndexChanged.connect(fromQuantity)
    tab._file.editingFinished.connect(lambda: refreshFftPicker(editor))


def _firstForm(tab):
    from foamflow.view.widgets.layout_items import layoutAt
    return layoutAt(tab.layout(), 0)


def refreshFftPicker(editor) -> None:
    """The written monitors and the quantities of the chosen one."""
    tab, tree = editor._tabs['fft'], editor._tabs['time']._tree
    editor._tabs['time']._scan() if tree.topLevelItemCount() == 0 else None
    combo = tab._monitorPick
    combo.blockSignals(True)
    combo.clear()
    combo.addItem(editor.tr('Choose…') if tree.topLevelItemCount() else editor.tr('No monitor written yet'), '')
    held = _casePath(tab._file.text())
    for i in range(tree.topLevelItemCount()):
        item = tree.topLevelItem(i)
        path = str(item.data(0, Qt.ItemDataRole.UserRole))
        combo.addItem(item.text(0), path)
        if held and _casePath(path) == held:
            combo.setCurrentIndex(combo.count() - 1)
    combo.blockSignals(False)
    _fillQuantities(editor)


def _casePath(text):
    if not (text or '').strip():
        return ''
    try:
        from foamflow.services.results import result_files
        return str(result_files.case_path(text.strip())).replace('\\', '/').lower()
    except Exception:   # noqa: BLE001 - no case: the text itself
        return text.strip().replace('\\', '/').lower()


def _fillQuantities(editor) -> None:
    from foamflow.view.results.plots import plots_page as pp
    from foamflow.view.results.plots.plot_editor_builder import _casePath as onDisk
    tab = editor._tabs['fft']
    combo = tab._quantityPick
    combo.blockSignals(True)
    combo.clear()
    path = tab._file.text().strip()
    if path:
        try:
            columns = [str(c) for c in pp.readOutputSeries(onDisk(path)).columns]
        except Exception:   # noqa: BLE001 - Plot says why the file is not read
            logger.debug('plots: columns of %s not read', path, exc_info=True)
            columns = []
        for name in columns:
            combo.addItem(name, name)
        index = combo.findData(tab._column.text().strip())
        combo.setCurrentIndex(index if index >= 0 else (0 if columns else -1))
        if columns and not tab._column.text().strip():
            tab._column.setText(columns[0])
    combo.blockSignals(False)
    combo.setEnabled(combo.count() > 0)


# ----------------------------------------------------------------- RG-76: told at the field
def _message(editor) -> None:
    label = QLabel('')
    label.setObjectName('results.plots.fieldMessage')
    label.setWordWrap(True)
    setTone(label, 'danger')
    label.hide()
    editor._fieldMessage = label
    editor._markedField = None


def _fieldOf(editor, key: str):
    """The widget that holds the option ``key`` (the names of ``results().plots``)."""
    tab = editor._tabs[editor.kind()]
    p4 = editor._p4
    names = {
        'name': editor._name, 'tlist': editor._timeList, 'region': getattr(editor, '_regionCombo', None),
        'series': editor._series.rowWidgets(0)[0], 'fields': editor._series.rowWidgets(0)[0],
        'field': editor._series.rowWidgets(0)[0], 'yl': editor._yLabel,
        'exx0': editor._ranges['x0'], 'exx1': editor._ranges['x1'],
        'exy0': editor._ranges['y0'], 'exy1': editor._ranges['y1'],
        'qx': editor._scatter._xField, 'polr0': p4['polr0'], 'tw0': p4['tw0'], 'tw1': p4['tw1'],
    }
    names.update({
        'line': {'point1': getattr(tab, '_p1', None), 'point2': getattr(tab, '_p2', None),
                 'samples': getattr(tab, '_n', None)},
        'curve': {'points': getattr(tab, '_table', None)},
        'wall': {'patch': getattr(tab, '_patch', None), 'origin': getattr(tab, '_origin', None),
                 'startPoint': getattr(tab, '_startPoint', None)},
        'time': {'paths': getattr(tab, '_tree', None), 'from': editor._timeFrom, 'to': editor._timeTo},
        'fft': {'file': getattr(tab, '_monitorPick', None), 'column': getattr(tab, '_quantityPick', None),
                'from': editor._fftFrom, 'to': editor._fftTo},
        'hist': {'cloud': editor._histBar._cloud, 'bins': getattr(tab, '_bins', None)},
    }.get(editor.kind(), {}))
    return names.get(re.split(r'[\[.]', str(key), maxsplit=1)[0])


def missingInput(editor):
    """``(option, message)`` of the first input Plot needs and does not have, or None."""
    tr, kind, tab = editor.tr, editor.kind(), editor._tabs[editor.kind()]
    if kind == 'time' and not (tab.selectedPaths() or tab._selectedPaths):
        return 'paths', tr('Pick a monitor, probe or report in the list.')
    if kind == 'fft' and not tab._file.text().strip():
        return 'file', tr('Pick a monitor, or choose the series file.')
    if kind == 'wall' and not tab._patch.currentText().strip():
        return 'patch', tr('Choose a patch.')
    if kind == 'scatter' and not editor._scatter.xQuantity():
        return 'qx', tr('Pick the X field (2) and the Y field (3).')
    if kind == 'scatter' and not (editor._series.series() or [''])[0]:
        return 'series', tr('Pick the X field (2) and the Y field (3).')
    if kind == 'hist' and editor._histBar._source.currentData() == 'particles' \
            and not editor._histBar._cloud.currentText():
        return 'cloud', tr('Pick a cloud.')
    if kind not in ('time', 'fft') and editor._times.currentData() == 'list' \
            and not editor._timeList.text().strip():
        return 'tlist', tr('Type the times to plot, e.g. 6, 12, 18')
    return None


def markField(editor, key: str, message: str) -> bool:
    """Frame the field of option ``key``, say ``message`` under it and scroll to it."""
    clearMark(editor)
    widget = _fieldOf(editor, key)
    if widget is None:
        return False
    widget.setProperty('invalid', True)
    editor._markedField = (widget, widget.styleSheet())
    from foamflow.view.theming.colors import tokenHex
    widget.setStyleSheet(f'border: 2px solid {tokenHex("status.danger.text")};')
    label = editor._fieldMessage
    label.setText(message)
    from foamflow.view.widgets.xyz_boxes import rowWidget; widget = rowWidget(widget); holder = widget.parentWidget()  # noqa: E702
    lay = holder.layout() if holder is not None else None
    from foamflow.view.results.plots.plot_p4_panels import _formOf
    form = _formOf(widget) or (_formOf(holder) if holder is not None else None)
    if form is not None:
        row = form.getWidgetPosition(widget)[0]
        row = row if row >= 0 else form.getWidgetPosition(holder)[0]
        form.insertRow(row + 1, label)
    elif lay is not None and lay.indexOf(widget) >= 0 and hasattr(lay, 'insertWidget'):
        lay.insertWidget(lay.indexOf(widget) + 1, label)
    else:
        editor._body.layout().insertWidget(0, label)
    label.show()
    scroll = editor.findChild(QScrollArea, 'results.plots.scroll')
    if scroll is not None:
        QTimer.singleShot(0, widget, lambda: scroll.ensureWidgetVisible(widget))
    return True


def clearMark(editor) -> None:
    held, editor._markedField = getattr(editor, '_markedField', None), None
    label = getattr(editor, '_fieldMessage', None)
    if label is not None:
        from foamflow.view.results.plots.plot_p4_panels import _formOf
        form = _formOf(label) if label.parentWidget() is not None else None
        if form is not None:
            form.takeRow(label)
        elif label.parentWidget() is not None and label.parentWidget().layout() is not None:
            label.parentWidget().layout().removeWidget(label)
        label.hide()
        label.setParent(None)
    if held is not None:
        try:
            held[0].setStyleSheet(held[1])
            held[0].setProperty('invalid', False)
        except RuntimeError:        # a series row that was rebuilt
            pass


def refusal(editor):
    """``(option, message)`` of what stops the plot now, or None: a missing input, else
    the first refusal of ``editorRefusal`` (the API's own check)."""
    from foamflow.view.results.plots.plot_editor_builder import editorRefusal
    text = editorRefusal(editor)
    if text is None:
        return missingInput(editor)
    key, colon, message = text.partition(': ')
    if colon and re.fullmatch(r'[\w\[\].]+', key):
        return key, message
    return 'name', text


# ----------------------------------------------------------------- RG-41: the large chart
def needsPicture(extra: dict) -> bool:
    """An appearance setting only the page's own drawing honours: the large view then
    shows that picture, so what is seen is what Export image writes."""
    return (extra.get('chart') in PICTURE_KINDS or extra.get('xFormat', 'auto') != 'auto'
            or extra.get('yFormat', 'auto') != 'auto' or bool(extra.get('font')) or bool(extra.get('tickSize'))
            or bool(extra.get('ticks')) or extra.get('tickDir', 'out') != 'out' or bool(extra.get('minorTicks'))
            or bool(extra.get('marker')) or extra.get('fontSize', 11) != 11)


def pictureSize(editor) -> tuple:
    """Pixels of the page's drawing: large where the large view shows it."""
    if needsPicture(editor.exportSpec().extra):
        return 1400, 800
    width = max(360, editor._preview.width())
    return width, max(220, int(width * 0.5))


def look(editor) -> dict:
    """What the chart needs to know of the plot (``ChartWidget.setLook``)."""
    from foamflow.view.results.plots.plot_editor_builder import _chartFrame
    extra = editor.exportSpec().extra
    frame = _chartFrame(editor._lastFrame)
    from foamflow.base.plot.plot_charts import autoYLabel
    yLabel = extra.get('yLabel') or ('Residual' if frame.attrs.get('residuals') else autoYLabel(frame, extra))
    xLabel = extra.get('xTitle') or extra.get('xLabel') or str(frame.index.name or '')
    if editor.kind() == 'hist':
        xLabel = extra.get('xTitle') or str(frame.index.name or '') or extra.get('xLabel')
    styles = list(extra.get('styles') or [])
    out = {'xLabel': xLabel, 'yLabel': yLabel, 'bars': extra.get('chart') == 'bar',
           'logX': extra.get('logX'), 'reverseX': extra.get('reverseX'), 'grid': bool(extra.get('grid')),
           'xRange': extra.get('xRange'), 'yRange': extra.get('yRange'), 'overlays': extra.get('overlays') or None,
           'lineWidth': extra.get('lineWidth'), 'names': extra.get('legendLoc') != 'off',
           'markers': ('only' if extra.get('scatter') or (styles and set(styles) == {'markers'})
                       else 'both' if set(styles) - {'line'} else None)}
    if needsPicture(extra):
        pixmap = QPixmap(editor._preview.pixmap())
        if not pixmap.isNull():
            out['picture'] = lambda: pixmap
    return out


def showLarge(editor, dock) -> bool:
    """The plot just drawn, large in place of the 3D view."""
    editor._shownDock = dock
    chart = _chartOf(dock)
    if chart is None:
        return False
    chart.setLook(**look(editor))
    viewer = getattr(dock, 'viewer', None)
    return bool(viewer is not None and viewer.showPlot(dock))


def refreshLarge(editor) -> None:
    """An appearance setting changed: the chart that shows this plot follows."""
    dock = getattr(editor, '_shownDock', None)
    frame = editor._lastFrame
    if dock is None or frame is None or getattr(editor, '_lastKind', None) != editor.kind():
        return
    try:
        chart = _chartOf(dock)
        if chart is None:
            return
        chart.setLook(**look(editor))
        viewer = getattr(dock, 'viewer', None)
        if viewer is not None:
            viewer.refreshPlot(dock)
    except RuntimeError:            # the chart was closed
        editor._shownDock = None
    except ValueError as exc:       # a range being typed
        logger.debug('plots: the chart keeps its look: %s', exc)


def hideLarge(editor) -> None:
    dock = getattr(editor, '_shownDock', None)
    viewer = getattr(dock, 'viewer', None) if dock is not None else None
    if viewer is not None:
        try:
            viewer.hidePlot(dock)
        except RuntimeError:
            editor._shownDock = None


def _chartOf(dock):
    chart = getattr(dock, 'chart', None)
    chart = chart() if callable(chart) else None
    return chart if hasattr(chart, 'setLook') else None


def caseFolder() -> str:
    """Where a file window opens: the case folder ('' with no case)."""
    try:
        from foamflow.services.results import result_files
        return str(result_files.case_root()) if result_files.has_case() else ''
    except Exception:   # noqa: BLE001 - no project
        return ''
