#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P4 cmap: the colour-map controls the ColormapDialog gained (CMAP-02..21).

``ColormapExtras(dialog)`` builds them on the Classic ColormapDialog, in a
"More colour-map options" box after "Advanced legend options"; the workspace
GraphicEditor re-houses the same widgets in its Colour tab
(:func:`addEditorRows`), so both paths save through the dialog's OK.  Every
value is a ``Graphic.renderOptions`` entry read by
``foamflow.base.render.colormap_options``; a value at its default is not
stored (old projects stay byte-identical).
"""
from __future__ import annotations

import json
import logging

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QDoubleValidator, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QSpinBox, QTableWidget, QVBoxLayout, QWidget)

from foamflow.base.render import colormap_defaults as D
from foamflow.base.render import colormap_options as O
from foamflow.view.results.graphics import colormap_range_modes as RM
from foamflow.view.results.graphics import legend_units
from foamflow.view.widgets.colour_field import (
    ColourSwatch, hexFieldFor, pairedWithHex)

logger = logging.getLogger(__name__)


def keep(props: dict, key: str, value: str, default: str) -> None:
    """Store ``value`` unless it is the default (then drop the key)."""
    if value == default or value is None:
        props.pop(key, None)
    else:
        props[key] = value


# --------------------------------------------------------------------------- #
# small widgets
# --------------------------------------------------------------------------- #
class Swatch(ColourSwatch):
    """A colour button: ``color()`` / ``setColor()``; a click opens the palette."""

    def __init__(self, name: str, color: str, parent=None):
        super().__init__(name, color, parent)
        self.setMinimumWidth(56)


class GradientPreview(QWidget):
    """The control points as a gradient, with a tick at each point."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(22)
        self._points = []

    def setPoints(self, points):
        self._points = list(points)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        rect = self.rect().adjusted(0, 0, -1, -6)
        gradient = QLinearGradient(QPointF(rect.left(), 0), QPointF(rect.right(), 0))
        for t, colour in self._points:
            gradient.setColorAt(min(max(float(t), 0.0), 1.0), QColor(colour))
        painter.fillRect(rect, gradient)
        painter.setPen(QPen(self.palette().windowText().color()))
        for t, _c in self._points:
            x = rect.left() + float(t) * rect.width()
            painter.drawLine(int(x), rect.bottom(), int(x), rect.bottom() + 5)
        painter.end()


class PointsEditor(QWidget):
    """CMAP-09: control points (position 0..1, colour) of a custom colour
    map.  Add inserts a point midway after the selected one; Remove drops the
    selected one (the two end points stay)."""

    changed = Signal()

    def __init__(self, points=None, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.preview = GradientPreview(self)
        layout.addWidget(self.preview)
        self.table = QTableWidget(0, 2, self)
        self.table.setObjectName('cmapPointsTable')
        self.table.setHorizontalHeaderLabels([self.tr('Position'), self.tr('Colour')])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setMinimumHeight(120)
        layout.addWidget(self.table)
        self.setPoints(points or [(0.0, '#3b4cc0'), (0.5, '#dddddd'), (1.0, '#b40426')])

    def points(self) -> list[tuple[float, str]]:
        out = []
        for row in range(self.table.rowCount()):
            spin = self.table.cellWidget(row, 0)
            swatch = self.table.cellWidget(row, 1)
            out.append((round(spin.value(), 4), swatch.color().name()))
        return sorted(out, key=lambda p: p[0])

    def setPoints(self, points):
        self.table.setRowCount(0)
        for t, colour in sorted(points, key=lambda p: float(p[0])):
            self._addRow(float(t), colour)
        self._changed()

    def _addRow(self, t, colour, row=None):
        row = self.table.rowCount() if row is None else row
        self.table.insertRow(row)
        spin = QDoubleSpinBox(decimals=4, minimum=0.0, maximum=1.0, singleStep=0.05)
        spin.setValue(t)
        spin.valueChanged.connect(self._changed)
        swatch = Swatch('', colour)
        swatch.colorChanged.connect(self._changed)
        self.table.setCellWidget(row, 0, spin)
        cell = pairedWithHex(swatch)
        cell.color = swatch.color            # PointsEditor.points() reads the cell
        self.table.setCellWidget(row, 1, cell)

    def addPoint(self) -> tuple[float, str]:
        points = self.points()
        row = max(0, self.table.currentRow())
        row = min(row, len(points) - 2)
        (t0, c0), (t1, c1) = points[row], points[row + 1]
        a, b = QColor(c0), QColor(c1)
        mid = QColor.fromRgbF((a.redF() + b.redF()) / 2, (a.greenF() + b.greenF()) / 2,
                              (a.blueF() + b.blueF()) / 2)
        point = (round((t0 + t1) / 2, 4), mid.name())
        self.setPoints(points + [point])
        return point

    def removePoint(self) -> bool:
        points = self.points()
        row = self.table.currentRow()
        if len(points) <= 2 or row <= 0 or row >= len(points) - 1:
            return False   # the two end points anchor the map
        del points[row]
        self.setPoints(points)
        return True

    def _changed(self, *_):
        self.preview.setPoints(self.points())
        self.changed.emit()


class ValueHistogram(QWidget):
    """CMAP-21: the field's value histogram with the colour range marked."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('cmapHistogram')
        self.setMinimumHeight(56)
        self._counts, self._edges, self._range = [], [], None

    def setData(self, counts, edges):
        self._counts, self._edges = list(counts), list(edges)
        self.update()

    def setRange(self, lo, hi):
        self._range = (lo, hi) if lo is not None and hi is not None else None
        self.update()

    def counts(self):
        return list(self._counts)

    def markerFractions(self):
        """Where the range ends sit, as fractions of the plotted span."""
        if not self._edges or self._range is None:
            return None
        a, b = self._edges[0], self._edges[-1]
        span = (b - a) or 1.0
        return tuple(min(max((v - a) / span, 0.0), 1.0) for v in self._range)

    def paintEvent(self, event):
        painter = QPainter(self)
        palette = self.palette()
        painter.fillRect(self.rect(), palette.base())
        if not self._counts:
            painter.setPen(palette.placeholderText().color())
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.tr('No values'))
            painter.end()
            return
        w = self.width() / len(self._counts)
        peak = max(self._counts) or 1
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(palette.highlight())
        for i, c in enumerate(self._counts):
            h = (c / peak) * (self.height() - 4)
            painter.drawRect(QRectF(i * w, self.height() - h, max(1.0, w - 1), h))
        marks = self.markerFractions()
        if marks is not None:
            painter.setPen(QPen(palette.windowText().color(), 2))
            for f in marks:
                x = int(f * (self.width() - 1))
                painter.drawLine(x, 0, x, self.height())
        painter.end()


# --------------------------------------------------------------------------- #
# finding the canvas and the values
# --------------------------------------------------------------------------- #
def findGraphicView(widget):
    """The VisualReportView the dialog belongs to (its parent chain, or the
    workspace editor's current view), or None."""
    w = widget
    while w is not None:
        if hasattr(w, '_graphicLookupTables') and hasattr(w, '_controls'):
            return w
        current = getattr(w, '_currentView', None)
        if callable(current):
            try:
                view = current()
            except Exception:   # noqa: BLE001
                view = None
            if view is not None:
                return view
        w = w.parent() if hasattr(w, 'parent') else None
    return None


def graphicValues(graphic):
    """Every value the graphic colours by, over its display items (CMAP-21)."""
    import numpy as np
    from foamflow.base.constants import FieldType, VectorComponent
    from foamflow.openfoam.solver_field import getSolverFieldName
    try:
        name = getSolverFieldName(graphic.field)
    except Exception:   # noqa: BLE001
        return np.zeros(0)
    component = None
    if graphic.field.type == FieldType.VECTOR and graphic.fieldComponent != VectorComponent.MAGNITUDE:
        component = {VectorComponent.X: 0, VectorComponent.Y: 1, VectorComponent.Z: 2}.get(
            graphic.fieldComponent)
    chunks = []
    for item in getattr(graphic, 'displayItems', {}).values():
        data = getattr(item, 'dataSet', None)
        if data is not None:
            chunks.append(O.arrayValues(data, name, bool(graphic.useNodeValues), component))
    return np.concatenate(chunks) if chunks else np.zeros(0)


# --------------------------------------------------------------------------- #
# the dialog part
# --------------------------------------------------------------------------- #
class ColormapExtras:
    """The new controls of one ColormapDialog."""

    def __init__(self, dialog):
        self.dialog = dialog
        self.graphic = dialog._graphic
        props = self.graphic.renderOptions
        tr = dialog.tr

        box = QGroupBox(tr('More colour-map options'))
        box.setObjectName('cmapMoreOptions')
        self.box = box
        form = QFormLayout(box)
        self.form = form

        # CMAP-02 / 19 / 10 / 11
        self.reverse = QCheckBox(tr('Reverse the colour map'))
        self.reverse.setObjectName('cmapReverse')
        self.reverse.setChecked(O.getBool(props, O.REVERSE))
        form.addRow(self.reverse)
        self.centre = QLineEdit(props.get(O.CENTER, ''))
        self.centre.setObjectName('cmapCentre')
        self.centre.setPlaceholderText(tr('empty: not centred, e.g. 0'))
        self.centre.setToolTip(tr('The middle colour of the map sits at this value '
                                  '(a diverging map centred at zero, for example).'))
        unit = legend_units.graphicDisplay(self.graphic).unit   # A4-05: the shown unit
        form.addRow(tr('Centre at') + (f' [{unit}]' if unit and unit != '-' else ''),
                    self.centre)
        self.opacity = QLineEdit(props.get(O.OPACITY, ''))
        self.opacity.setObjectName('cmapOpacity')
        self.opacity.setPlaceholderText(tr('empty: opaque; 0.5; or 0:0.1, 1:1'))
        self.opacity.setToolTip(tr('Opacity along the range: position:opacity pairs '
                                   '(0 = range minimum, 1 = maximum), or one number.'))
        form.addRow(tr('Opacity function'), self.opacity)
        self.nanColor = Swatch('cmapNanColor', props.get(O.NAN_COLOR, O.DEFAULT_NAN))
        self.nanPair = pairedWithHex(self.nanColor)
        form.addRow(tr('No-value (NaN) colour'), self.nanPair)

        # CMAP-09: control points
        imported = props.get(O.IMPORTED, '')
        points = []
        if imported:
            try:
                points = O.pointsFromRgbPoints(json.loads(imported))
            except (ValueError, TypeError):
                points = []
        self.usePoints = QCheckBox(tr('Colour by my own control points'))
        self.usePoints.setObjectName('cmapUsePoints')
        self.usePoints.setChecked(bool(imported and points))
        self.points = PointsEditor(points or None)
        self._pointsName = props.get(O.IMPORTED_NAME, '') or 'Custom'
        self._pointsTouched = bool(imported and points)
        self.addPoint = QPushButton(tr('Add point'))
        self.addPoint.setObjectName('cmapAddPoint')
        self.removePoint = QPushButton(tr('Remove point'))
        self.removePoint.setObjectName('cmapRemovePoint')
        self.fromScheme = QPushButton(tr('Start from the scheme'))
        self.fromScheme.setObjectName('cmapPointsFromScheme')
        self.exportMap = QPushButton(tr('Export (.json)…'))
        self.exportMap.setObjectName('cmapExportMap')
        buttons = QWidget()
        row = QHBoxLayout(buttons)
        row.setContentsMargins(0, 0, 0, 0)
        for b in (self.addPoint, self.removePoint, self.fromScheme, self.exportMap):
            row.addWidget(b)
        self.pointButtons = buttons
        form.addRow(self.usePoints)
        form.addRow(self.points)
        form.addRow(buttons)

        # CMAP-20
        self.saveDefault = QPushButton(tr('Save as field default'))
        self.saveDefault.setToolTip(tr('Use as the default for this field'))
        self.saveDefault.setObjectName('cmapSaveFieldDefault')
        self.clearDefault = QPushButton(tr('Forget default'))
        self.clearDefault.setToolTip(tr('Forget the default'))
        self.clearDefault.setObjectName('cmapClearFieldDefault')
        self.defaultNote = QLabel()
        from foamflow.view.widgets.narrow_widgets import wrapRow
        defaults = wrapRow([self.saveDefault, self.clearDefault])   # wraps at 420 px
        self.defaultButtons = defaults
        form.addRow(tr('Field default'), defaults)
        form.addRow(self.defaultNote)

        # CMAP-04 / 05 / 21: range
        self.rescaleVisible = QPushButton(tr('Rescale to visible data'))
        self.rescaleVisible.setObjectName('cmapRescaleVisible')
        self.rescaleVisible.setToolTip(tr('Set a custom range from the values the visible '
                                          'surfaces of this graphic draw now.'))
        form.addRow(self.rescaleVisible)
        self.lockRange = QCheckBox(tr('Lock current range'))
        self.lockRange.setToolTip(tr('Keep the range now in force for every time step.'))
        self.lockRange.setObjectName('cmapLockRange')
        self.lockRange.setChecked(O.parseRange(props.get(O.LOCKED_RANGE)) is not None)
        form.addRow(self.lockRange)
        self.linkGroup = QLineEdit(props.get(O.LINK_GROUP, ''))
        self.linkGroup.setObjectName('cmapLinkGroup')
        self.linkGroup.setPlaceholderText(tr('empty: own range; a name links graphics'))
        self.linkGroup.setToolTip(tr('Graphics with the same link name share one colour '
                                     'range (the union of their ranges).'))
        form.addRow(tr('Link range with'), self.linkGroup)
        self.sharedLegend = QCheckBox(tr('Share legend'))
        self.sharedLegend.setToolTip(tr('Share one legend with the linked graphics'))
        self.sharedLegend.setObjectName('cmapSharedLegend')
        self.sharedLegend.setChecked(O.getBool(props, O.SHARED_LEGEND))
        form.addRow(self.sharedLegend)
        self.histogram = ValueHistogram()
        form.addRow(tr('Values'), self.histogram)

        # CMAP-14 / 16 / 18: legend text and box
        self.units = QLineEdit(props.get(O.UNITS, ''))
        self.units.setObjectName('cmapUnits')
        self.units.setPlaceholderText(tr('e.g. m/s'))
        # GH U-1: free text on the legend; it is not a unit conversion
        self.units.setToolTip(tr('Text shown on the legend only. The values are not converted.'))
        form.addRow(tr('Units'), self.units)
        self.fontFamily = QComboBox()
        self.fontFamily.setObjectName('cmapFontFamily')
        for value, text in (('default', tr('Default')), ('Arial', 'Arial'),
                            ('Courier', 'Courier'), ('Times', 'Times')):
            self.fontFamily.addItem(text, value)
        self.fontFamily.setCurrentIndex(max(0, self.fontFamily.findData(
            props.get(O.FONT_FAMILY, 'default'))))
        form.addRow(tr('Legend font'), self.fontFamily)
        self.fontSize = QSpinBox(minimum=0, maximum=72)
        self.fontSize.setObjectName('cmapFontSize')
        self.fontSize.setSpecialValueText(tr('Automatic'))
        try:
            self.fontSize.setValue(int(float(props.get(O.FONT_SIZE, 0) or 0)))
        except ValueError:
            self.fontSize.setValue(0)
        form.addRow(tr('Label size'), self.fontSize)
        self.textColor = Swatch('cmapTextColor', props.get(O.TEXT_COLOR, O.DEFAULT_TEXT))
        self.textPair = pairedWithHex(self.textColor)
        form.addRow(tr('Text colour'), self.textPair)
        self.ticks = QLineEdit(props.get(O.TICKS, ''))
        self.ticks.setObjectName('cmapTicks')
        self.ticks.setPlaceholderText(tr('empty: automatic; e.g. 0, 0.5, 1'))
        form.addRow(tr('Tick values'), self.ticks)
        self.rangeLabels = QCheckBox(tr('Label only min and max'))
        self.rangeLabels.setToolTip(tr('Label only the range minimum and maximum'))
        self.rangeLabels.setObjectName('cmapRangeLabels')
        self.rangeLabels.setChecked(O.getBool(props, O.RANGE_LABELS))
        form.addRow(self.rangeLabels)
        self.background = QCheckBox(tr('Background'))
        self.background.setObjectName('cmapBackground')
        self.background.setChecked(O.getBool(props, O.BACKGROUND))
        self.backgroundColor = Swatch('cmapBackgroundColor',
                                      props.get(O.BACKGROUND_COLOR, O.DEFAULT_BACKGROUND))
        self.backgroundPair = self._pair(self.background, self.backgroundColor)
        form.addRow(tr('Legend box'), self.backgroundPair)
        self.frame = QCheckBox(tr('Border'))
        self.frame.setObjectName('cmapFrame')
        self.frame.setChecked(O.getBool(props, O.FRAME))
        self.frameColor = Swatch('cmapFrameColor', props.get(O.FRAME_COLOR, O.DEFAULT_FRAME))
        self.framePair = self._pair(self.frame, self.frameColor)
        form.addRow(tr('Legend border'), self.framePair)

        for edit in (self.centre,):
            edit.setValidator(QDoubleValidator())
        self._lockedAtOpen = props.get(O.LOCKED_RANGE)
        self._connect()
        self._syncPoints()
        self.refreshHistogram()
        self._showDefault()

    @staticmethod
    def _pair(a, b):
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(a)
        h.addWidget(b)
        if hasattr(b, 'colorChanged'):       # UI-C-006: every swatch has its hex box
            h.addWidget(hexFieldFor(b))
        return w

    def _connect(self):
        self.usePoints.toggled.connect(self._syncPoints)
        self.addPoint.clicked.connect(self.points.addPoint)
        self.removePoint.clicked.connect(self.points.removePoint)
        self.fromScheme.clicked.connect(self.pointsFromScheme)
        self.exportMap.clicked.connect(self._exportClicked)
        self.saveDefault.clicked.connect(self.saveFieldDefault)
        self.clearDefault.clicked.connect(self.clearFieldDefault)
        self.rescaleVisible.clicked.connect(self.rescaleToVisible)
        ui = self.dialog._ui
        for edit in (ui.customRangeMin, ui.customRangeMax, ui.rangeMin, ui.rangeMax):
            edit.textChanged.connect(self._rangeShown)
        ui.useCustomRange.toggled.connect(self._rangeShown)

    def _syncPoints(self, *_):
        on = self.usePoints.isChecked()
        for w in (self.points, self.addPoint, self.removePoint, self.fromScheme):
            w.setEnabled(on)
        if on and not self._pointsTouched:
            self.pointsFromScheme()
        if on:
            self._pointsTouched = True

    # ---- actions ---------------------------------------------------------
    def pointsFromScheme(self):
        """Five points sampled from the preset the dialog shows."""
        from foamflow.base.graphic.color_scheme import getColorTable
        try:
            table = getColorTable(self.dialog._presetColorScheme, 256)
        except Exception:   # noqa: BLE001 - presets not loaded
            return False
        from vtkmodules.vtkCommonCore import vtkLookupTable
        lut = vtkLookupTable()
        lut.SetNumberOfTableValues(256)
        for i in range(256):
            lut.SetTableValue(i, table[3 * i], table[3 * i + 1], table[3 * i + 2])
        self.points.setPoints(O.pointsFromTable(lut, 5))
        self._pointsName = 'Custom'
        return True

    def loadImported(self, rgbPointsJson: str, name: str = ''):
        try:
            points = O.pointsFromRgbPoints(json.loads(rgbPointsJson))
        except (ValueError, TypeError):
            return False
        if len(points) < 2:
            return False
        self.points.setPoints(points)
        self._pointsName = name or 'Custom'
        self._pointsTouched = True
        self.usePoints.setChecked(True)
        return True

    def exportTo(self, path) -> bool:
        # S6A S6-3: results.graphic_edit.colormap_export (an unreadable opacity is
        # left out there too; a write failure reaches the caller as its OSError)
        _gfx.call('results.graphic_edit.colormap_export', {
            'path': str(path), 'name': self._pointsName, 'opacity': self.opacity.text(),
            'points': [[float(t), str(c)] for t, c in self.points.points()]})
        return True




    def _exportClicked(self):
        path, _ = QFileDialog.getSaveFileName(self.dialog, self.dialog.tr('Export Colormap'),
                                              '', 'ParaView colormap (*.json)')
        if not path:
            return
        try:
            self.exportTo(path)
        except OSError as exc:
            QMessageBox.warning(self.dialog, self.dialog.tr('Export Colormap'), str(exc))

    def currentEntry(self) -> dict:
        d = self.dialog
        imported = ''
        if self.usePoints.isChecked():
            imported = json.dumps(O.rgbPointsFromPoints(self.points.points()))
        return D.entryFrom(d._presetColorScheme, d._ui.useCustomColorScheme.isChecked(),
                           d._customMinColor.name(), d._customMaxColor.name(),
                           self.reverse.isChecked(), imported, self._pointsName)

    def saveFieldDefault(self) -> bool:
        ok = _gfx.call('results.graphic_edit.colormap_default_set', {'field': D.fieldKey(self.graphic.field), 'entry': self.currentEntry()})   # S6A S6-3
        self._showDefault(self.dialog.tr('Saved as the default.') if ok else
                          self.dialog.tr('The default could not be saved.'))
        return ok

    def clearFieldDefault(self) -> bool:
        ok = _gfx.call('results.graphic_edit.colormap_default_clear', {'field': D.fieldKey(self.graphic.field)})   # S6A S6-3
        self._showDefault()
        return ok

    def _showDefault(self, extra=''):
        has = D.defaultFor(self.graphic.field) is not None
        text = self.dialog.tr('This field has a default colour map.') if has else \
            self.dialog.tr('No default colour map for this field.')
        self.clearDefault.setEnabled(has)
        self.defaultNote.setText((extra + ' ' + text).strip())

    def rescaleToVisible(self):
        """CMAP-04: the custom range becomes what the visible surfaces draw."""
        from foamflow.view.results.graphics.colormap_view_hooks import visibleRangeOf
        view = findGraphicView(self.dialog)
        rng = visibleRangeOf(view, self.graphic) if view is not None else None
        if rng is None:
            self.defaultNote.setText(self.dialog.tr('No visible values to rescale to.'))
            return None
        lo, hi = legend_units.shownRange(self.graphic, *rng)   # GH U-2: the shown unit
        if not lo < hi:
            hi = lo + (abs(lo) * 1e-6 or 1e-6)
        ui = self.dialog._ui
        ui.useCustomRange.setChecked(True)
        ui.customRangeMin.setText(f'{lo:.10g}')
        ui.customRangeMax.setText(f'{hi:.10g}')
        return lo, hi

    def refreshHistogram(self):
        try:
            values = graphicValues(self.graphic) * legend_units.graphicDisplay(self.graphic).factor
            lo, hi = self._shownRange()
            counts, edges = O.histogram(values, 32, lo, hi)
        except Exception:   # noqa: BLE001 - no data yet
            logger.debug('histogram unavailable', exc_info=True)
            counts, edges = [], []
        self.histogram.setData(counts, edges)
        self._rangeShown()

    def _shownRange(self):
        ui = self.dialog._ui
        edits = (ui.customRangeMin, ui.customRangeMax) if ui.useCustomRange.isChecked() \
            else (ui.rangeMin, ui.rangeMax)
        try:
            return float(edits[0].text()), float(edits[1].text())
        except ValueError:
            return None, None

    def _rangeShown(self, *_):
        self.histogram.setRange(*self._shownRange())

    # ---- validation and save ---------------------------------------------
    def problems(self) -> list[str]:
        return O.optionProblems({O.OPACITY: self.opacity.text(), O.TICKS: self.ticks.text(),
                                 O.CENTER: self.centre.text()})

    def _lockValue(self):
        if not self.lockRange.isChecked():
            return None
        if self._lockedAtOpen and O.parseRange(self._lockedAtOpen) is not None:
            return self._lockedAtOpen
        source = getattr(self, 'rangeSource', None)     # FF-0805: a dpm lock keeps the particles' range
        shown = source() if source is not None else None
        if shown is not None and shown[0] < shown[1]:
            return f'{shown[0]:g},{shown[1]:g}'
        lo, hi = self._shownRange()
        if lo is not None and hi is not None:
            lo, hi = legend_units.storedRange(self.graphic, lo, hi)   # GH U-2: locks store values
        if lo is None or not lo < hi:
            try:
                lo, hi = self.graphic.getValueRange(self.graphic.useNodeValues,
                                                    self.graphic.relevantScaffoldsOnly)
            except Exception:   # noqa: BLE001
                lo, hi = 0.0, 1.0
        return f'{lo:g},{hi:g}'

    def write(self):
        props = self.graphic.renderOptions
        keep(props, O.REVERSE, 'true' if self.reverse.isChecked() else 'false', 'false')
        keep(props, O.CENTER, self.centre.text().strip(), '')
        keep(props, O.OPACITY, self.opacity.text().strip(), '')
        keep(props, O.NAN_COLOR, self.nanColor.color().name(), O.DEFAULT_NAN)
        if self.usePoints.isChecked():
            props[O.IMPORTED] = json.dumps(O.rgbPointsFromPoints(self.points.points()))
            props[O.IMPORTED_NAME] = self._pointsName or 'Custom'
        else:
            props.pop(O.IMPORTED, None)
            props.pop(O.IMPORTED_NAME, None)
        lock = self._lockValue()
        if lock is None:
            props.pop(O.LOCKED_RANGE, None)
        else:
            props[O.LOCKED_RANGE] = lock
        self._lockedAtOpen = lock
        keep(props, O.LINK_GROUP, self.linkGroup.text().strip(), '')
        keep(props, O.SHARED_LEGEND, 'true' if self.sharedLegend.isChecked() else 'false', 'false')
        keep(props, O.UNITS, self.units.text().strip(), '')
        keep(props, O.FONT_FAMILY, self.fontFamily.currentData(), 'default')
        keep(props, O.FONT_SIZE, str(self.fontSize.value()), '0')
        keep(props, O.TEXT_COLOR, self.textColor.color().name(), O.DEFAULT_TEXT)
        keep(props, O.TICKS, self.ticks.text().strip(), '')
        keep(props, O.RANGE_LABELS, 'true' if self.rangeLabels.isChecked() else 'false', 'false')
        keep(props, O.BACKGROUND, 'true' if self.background.isChecked() else 'false', 'false')
        keep(props, O.BACKGROUND_COLOR, self.backgroundColor.color().name(), O.DEFAULT_BACKGROUND)
        keep(props, O.FRAME, 'true' if self.frame.isChecked() else 'false', 'false')
        keep(props, O.FRAME_COLOR, self.frameColor.color().name(), O.DEFAULT_FRAME)
        # PKG-10: "all time steps" has no check box of its own; the dialog's Range box
        # writes it only after the user chose from it (the editor path writes its own).
        modeBox = getattr(self.dialog, '_rangeMode', None)
        if modeBox is not None and getattr(self.dialog, '_rangeModeTouched', False):
            keep(props, RM.RANGE_KEY,
                 'global' if modeBox.currentData() == RM.ALL_TIMES else 'time', 'time')


# --------------------------------------------------------------------------- #
# the workspace editor's Colour tab
# --------------------------------------------------------------------------- #
def addEditorRows(editor, f, gate=None) -> bool:
    """Re-house the dialog's new controls in the GraphicEditor Colour tab."""
    c = editor._panels.get('colour') if hasattr(editor, '_panels') else None
    x = getattr(c, '_p4Extras', None)
    if x is None:
        return False
    g = gate or (lambda: True)
    f.section('Colour map', when=g)
    f.row('Reverse', x.reverse, when=g)
    f.row('Centre at', x.centre, when=g)
    f.row('Opacity function', x.opacity, when=g)
    f.row('No-value colour', [x.nanColor, hexFieldFor(x.nanColor)], when=g)
    f.row('Control points', x.usePoints, when=g)
    f.row('', x.points, when=lambda: g() and x.usePoints.isChecked())
    f.row('', x.pointButtons, when=lambda: g() and x.usePoints.isChecked())
    f.row('Field default', x.defaultButtons, when=g)
    f.section('Range options', when=g)
    f.row('Visible data', x.rescaleVisible, when=g)
    f.row('Lock', x.lockRange, when=g)
    f.row('Link range with', x.linkGroup, when=g)
    f.row('Shared legend', x.sharedLegend, when=g)
    f.row('Values', x.histogram, when=g)
    f.section('Legend text and box', when=g)
    f.row('Units', x.units, when=g)
    f.row('Font', [x.fontFamily, x.fontSize], when=g)
    f.row('Text colour', [x.textColor, hexFieldFor(x.textColor)], when=g)
    f.row('Tick values', x.ticks, when=g)
    f.row('Range labels', x.rangeLabels, when=g)
    f.row('Background', [x.background, x.backgroundColor, hexFieldFor(x.backgroundColor)], when=g)
    f.row('Border', [x.frame, x.frameColor, hexFieldFor(x.frameColor)], when=g)
    for w in (x.usePoints,):
        w.toggled.connect(lambda *_: f.refresh())
    return True


# S6A (S6-3): Export (.json) and the field default go through the command layer
# (results.graphic_edit.colormap_export / colormap_default_set / _clear).
from foamflow.commands.results_graphics import client as _gfx  # noqa: E402
