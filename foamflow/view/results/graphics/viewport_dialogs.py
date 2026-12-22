#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Dialogs of the viewport tools (P4 vpa).

  - CameraDialog       VIEW-05 numeric camera (position, focal point, view-up, angle)
  - FieldValuesDialog  VIEW-12 / VIEW-13 table of every field at a point / cell / node
  - FindByIdDialog     VIEW-13 pick a cell or node by id
  - SelectionDialog    VIEW-14 what a rectangle / polygon selected; extract to .vtu
  - ShortcutsDialog    VIEW-30 the viewport keyboard shortcuts
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox, QDoubleSpinBox, QFormLayout, QGroupBox,
                               QHBoxLayout, QHeaderView, QLabel, QPushButton,
                               QSpinBox, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)
from foamflow.base.render import camera_lens

def _spin(lo=-1.0e12, hi=1.0e12, decimals=6):
    spin = QDoubleSpinBox()
    spin.setRange(lo, hi)
    spin.setDecimals(decimals)
    spin.setKeyboardTracking(False)
    spin.setMinimumWidth(90)
    return spin


class _Vector(QWidget):
    def __init__(self, name, parent=None):
        super().__init__(parent)
        self.setObjectName(name)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.spins = []
        for axis in 'xyz':
            spin = _spin()
            spin.setObjectName(f'{name}.{axis}')
            lay.addWidget(spin)
            self.spins.append(spin)

    def value(self):
        return tuple(s.value() for s in self.spins)

    def setValue(self, values):
        for spin, v in zip(self.spins, values):
            spin.blockSignals(True)
            spin.setValue(float(v))
            spin.blockSignals(False)


# ---------------------------------------------------------------------------
# VIEW-05
# ---------------------------------------------------------------------------
class CameraDialog(QDialog):
    """Edit the active camera by numbers.  Apply / OK move the view; Cancel
    puts back the camera the dialog opened on.  ``onAngle(angle)`` persists
    the view angle with the graphic (it is a property of the view, not of
    one camera position)."""
    def __init__(self, parent, renderer, refresh, onAngle=None, onSaveView=None, onParallel=None):
        super().__init__(parent)
        self.setObjectName('results.cameraDialog')
        self.setWindowTitle(self.tr('Camera'))
        self._renderer = renderer
        self._refresh = refresh
        self._onAngle = onAngle
        self._onParallel = onParallel      # FA-A50-4: stores views.parallel with the graphic
        camera = renderer.GetActiveCamera()
        self._original = self._state(camera)
        form = QFormLayout()
        self.position = _Vector('results.camera.position')
        self.focalPoint = _Vector('results.camera.focalPoint')
        self.viewUp = _Vector('results.camera.viewUp')
        self.viewAngle = _spin(1.0, 179.0, 2)
        self.viewAngle.setObjectName('results.camera.viewAngle')
        self.viewAngle.setSuffix('°')
        self.parallel = QCheckBox(self.tr('Parallel (orthographic)'))
        self.parallel.setObjectName('results.camera.parallel')
        self.parallelScale = _spin(1.0e-12, 1.0e12, 6)
        self.parallelScale.setObjectName('results.camera.parallelScale')
        self.roll = _spin(-360.0, 360.0, 2)
        self.roll.setObjectName('results.camera.roll')
        self.roll.setSuffix('°')
        self.roll.setReadOnly(True)
        self.roll.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        # GW.6 (results/19): Placement (X / Y / Z heads), Projection (the
        # choice first, then only its own value) and a read-only Current view.
        placement = QGroupBox(self.tr('Placement'))
        placement.setObjectName('results.camera.placementGroup')
        form = QFormLayout(placement)
        heads = QWidget()
        headRow = QHBoxLayout(heads)
        headRow.setContentsMargins(0, 0, 0, 0)
        for axis in ('X', 'Y', 'Z'):
            head = QLabel(axis)
            head.setAlignment(Qt.AlignmentFlag.AlignCenter)
            headRow.addWidget(head)
        form.addRow('', heads)
        form.addRow(self.tr('Position'), self.position)
        form.addRow(self.tr('Focal point'), self.focalPoint)
        form.addRow(self.tr('View up'), self.viewUp)
        projection = QGroupBox(self.tr('Projection'))
        projection.setObjectName('results.camera.projectionGroup')
        projForm = QFormLayout(projection)
        projForm.addRow(self.parallel)
        projForm.addRow(self.tr('View angle'), self.viewAngle)
        projForm.addRow(self.tr('Parallel scale'), self.parallelScale)
        self.viewAngle.setMaximumWidth(160)
        self.parallelScale.setMaximumWidth(160)
        current = QGroupBox(self.tr('Current view (read-only)'))
        current.setObjectName('results.camera.currentGroup')
        currentForm = QFormLayout(current)
        self.roll.setFrame(False)
        self.roll.setMaximumWidth(160)
        currentForm.addRow(self.tr('Roll'), self.roll)
        self.distance = QLabel()
        self.distance.setObjectName('results.camera.distance')
        currentForm.addRow(self.tr('Distance'), self.distance)
        self._projForm = projForm
        self.error = QLabel()
        self.error.setObjectName('results.camera.error')
        self.error.setStyleSheet('color:#d9534f;')
        self.error.setWordWrap(True)
        self.error.hide()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Apply
                                   | QDialogButtonBox.StandardButton.Cancel)
        self._buttons = buttons
        read = buttons.addButton(self.tr('Read from view'), QDialogButtonBox.ButtonRole.ResetRole)
        read.setObjectName('results.camera.read')
        read.clicked.connect(self.load)
        if onSaveView is not None:
            save = buttons.addButton(self.tr('Save as view…'), QDialogButtonBox.ButtonRole.ActionRole)
            save.setObjectName('results.camera.saveView')
            save.clicked.connect(lambda: self.apply() and onSaveView())
        buttons.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self.apply)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.parallel.toggled.connect(self.parallelScale.setEnabled)
        self.parallel.toggled.connect(self._syncProjection)
        currentForm.addRow(self.error)
        lay = QVBoxLayout(self)
        lay.addWidget(placement)
        lay.addWidget(projection)
        lay.addWidget(current)
        lay.addWidget(buttons)
        self.load()

    def _syncProjection(self, *_):
        """View angle only for Perspective, Parallel scale only for Parallel."""
        parallel = self.parallel.isChecked()
        self._projForm.setRowVisible(self.viewAngle, not parallel)
        self._projForm.setRowVisible(self.parallelScale, parallel)

    @staticmethod
    def _state(camera):
        return dict(position=camera_lens.userPosition(camera), focalPoint=camera.GetFocalPoint(),
                    viewUp=camera.GetViewUp(), viewAngle=camera_lens.userAngle(camera),
                    parallel=bool(camera.GetParallelProjection()),
                    parallelScale=camera.GetParallelScale())

    def load(self):
        camera = self._renderer.GetActiveCamera()
        s = self._state(camera)
        self.position.setValue(s['position'])
        self.focalPoint.setValue(s['focalPoint'])
        self.viewUp.setValue(s['viewUp'])
        self.viewAngle.setValue(s['viewAngle'])
        self.parallel.setChecked(s['parallel'])
        self.parallelScale.setValue(s['parallelScale'])
        self.parallelScale.setEnabled(s['parallel'])
        self._syncProjection()
        self.roll.setValue(camera.GetRoll())
        self.distance.setText('%.6g' % camera.GetDistance())
        self.error.hide()

    def validationError(self) -> str:
        p, f, up = self.position.value(), self.focalPoint.value(), self.viewUp.value()
        if all(abs(a - b) < 1e-300 for a, b in zip(p, f)):
            return self.tr('The position and the focal point must differ.')
        if all(abs(c) < 1e-300 for c in up):
            return self.tr('View up must not be the zero vector.')
        d = [b - a for a, b in zip(p, f)]
        cross = (d[1] * up[2] - d[2] * up[1], d[2] * up[0] - d[0] * up[2],
                 d[0] * up[1] - d[1] * up[0])
        if sum(c * c for c in cross) < 1e-20 * sum(c * c for c in d) * sum(c * c for c in up):
            return self.tr('View up must not be parallel to the view direction.')
        return ''

    def apply(self) -> bool:
        error = self.validationError()
        if error:
            self.error.setText(error)
            self.error.show()
            return False
        self.error.hide()
        camera = self._renderer.GetActiveCamera()
        angleChanged = abs(camera_lens.userAngle(camera) - self.viewAngle.value()) > 1e-9
        parallelChanged = bool(camera.GetParallelProjection()) != self.parallel.isChecked()
        camera_lens.setUserAngle(camera, self.viewAngle.value())
        camera.SetFocalPoint(*self.focalPoint.value())
        camera.SetPosition(*self.position.value())
        camera.SetViewUp(*self.viewUp.value())
        camera.OrthogonalizeViewUp()
        if parallelChanged: camera._ffStraight = None; camera.SetParallelProjection(1 if self.parallel.isChecked() else 0)
        if self.parallel.isChecked():
            camera.SetParallelScale(self.parallelScale.value())
        self._renderer.ResetCameraClippingRange()
        if angleChanged and self._onAngle is not None:
            self._onAngle(self.viewAngle.value())
        if parallelChanged and self._onParallel is not None:
            self._onParallel(self.parallel.isChecked())
        self._refresh()
        self.load()
        return True

    def accept(self):
        if self.apply():
            super().accept()

    def reject(self):
        camera = self._renderer.GetActiveCamera()
        s = self._original
        if abs(camera_lens.userAngle(camera) - s['viewAngle']) > 1e-9 and self._onAngle is not None:
            self._onAngle(s['viewAngle'])
        camera_lens.setUserAngle(camera, s['viewAngle'])
        camera.SetFocalPoint(*s['focalPoint'])
        camera.SetPosition(*s['position'])
        camera.SetViewUp(*s['viewUp'])
        camera.SetParallelProjection(1 if s['parallel'] else 0)
        camera.SetParallelScale(s['parallelScale'])
        self._renderer.ResetCameraClippingRange()
        self._refresh()
        super().reject()


# ---------------------------------------------------------------------------
# VIEW-12 / VIEW-13
# ---------------------------------------------------------------------------
def _rowDisplay(name):
    """A4-06: the unit a field is shown in, the same as the probe readout's
    (kinematic pressure x reference density in Pa)."""
    from foamflow.view.results.graphics.interactor_styles import _probeDisplay
    return _probeDisplay(name)


def _fillTable(table, rows):
    table.setRowCount(0)
    for row in rows:
        r = table.rowCount()
        table.insertRow(r)
        display = _rowDisplay(row.name)
        unit = display.unit if display.unit and display.unit != '-' else ''
        cells = (row.name, row.where, row.valueText(display.factor),
                 '' if len(row.components) == 1 else '%.6g' % display.value(row.magnitude),
                 unit)
        for c, text in enumerate(cells):
            item = QTableWidgetItem(text)
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            table.setItem(r, c, item)


def _makeTable(name):
    table = QTableWidget(0, 5)
    table.setObjectName(name)
    table.setHorizontalHeaderLabels(['Field', 'Location', 'Value', 'Magnitude', 'Unit'])
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    table.horizontalHeader().setStretchLastSection(True)
    table.verticalHeader().hide()
    return table


def tableText(table) -> str:
    lines = ['\t'.join(table.horizontalHeaderItem(c).text() for c in range(table.columnCount()))]
    for r in range(table.rowCount()):
        lines.append('\t'.join((table.item(r, c).text() if table.item(r, c) else '')
                               for c in range(table.columnCount())))
    return '\n'.join(lines)


class FieldValuesDialog(QDialog):
    """Every field at the probed point (point fields interpolated in the cell,
    cell fields of the cell).  Stays open; each probe click refills it."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('results.fieldValues')
        self.setWindowTitle(self.tr('Field values at a point'))
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.header = QLabel()
        self.header.setObjectName('results.fieldValues.header')
        self.header.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.table = _makeTable('results.fieldValues.table')
        copy = QPushButton(self.tr('Copy'))
        copy.setObjectName('results.fieldValues.copy')
        copy.clicked.connect(lambda: QApplication.clipboard().setText(
            self.header.text() + '\n' + tableText(self.table)))
        close = QPushButton(self.tr('Close'))
        close.clicked.connect(self.close)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(copy)
        row.addWidget(close)
        lay = QVBoxLayout(self)
        lay.addWidget(self.header)
        lay.addWidget(self.table)
        lay.addLayout(row)
        self.resize(460, 320)

    def setValues(self, header, rows):
        self.header.setText(header)
        _fillTable(self.table, rows)
        if not rows:
            self.table.setRowCount(1)
            self.table.setItem(0, 0, QTableWidgetItem(self.tr('no field on this surface')))


class FindByIdDialog(QDialog):
    """Pick a cell or a node by id.  ``sources`` is [(label, dataset)]; the
    controller's ``show(dataset, kind, ident, meshIds) -> (header, rows)``
    highlights it and returns the values to list."""
    def __init__(self, parent, sources, show):
        super().__init__(parent)
        self.setObjectName('results.findById')
        self.setWindowTitle(self.tr('Find cell or node by id'))
        self._sources = list(sources)
        self._show = show
        form = QFormLayout()
        self.source = QComboBox()
        self.source.setObjectName('results.findById.source')
        for label, _ in self._sources:
            self.source.addItem(label)
        self.kind = QComboBox()
        self.kind.setObjectName('results.findById.kind')
        self.kind.addItem(self.tr('Cell'), 'cell')
        self.kind.addItem(self.tr('Node (point)'), 'point')
        self.ident = QSpinBox()
        self.ident.setObjectName('results.findById.id')
        self.ident.setRange(0, 2 ** 31 - 1)
        self.meshIds = QCheckBox(self.tr('Id is the mesh id (for a surface extracted from the mesh)'))
        self.meshIds.setObjectName('results.findById.meshIds')
        self.centre = QCheckBox(self.tr('Centre the view on it'))
        self.centre.setObjectName('results.findById.centre')
        self.centre.setChecked(True)
        form.addRow(self.tr('Search in'), self.source)
        form.addRow(self.tr('Kind'), self.kind)
        # GW.6 (results/21): the valid id range sits beside the Id box it limits
        self.range = QLabel()
        self.range.setObjectName('results.findById.range')
        idRow = QHBoxLayout()
        idRow.addWidget(self.ident, 1)
        idRow.addWidget(QLabel(self.tr('valid')))
        idRow.addWidget(self.range)
        form.addRow(self.tr('Id'), idRow)
        form.addRow('', self.meshIds)
        form.addRow('', self.centre)
        self.tableTitle = QLabel(self.tr('Values at the cell / node'))
        self.tableTitle.setObjectName('results.findById.tableTitle')
        self.header = QLabel()
        self.header.setObjectName('results.findById.header')
        self.header.setWordWrap(True)
        self.table = _makeTable('results.findById.table')
        showButton = QPushButton(self.tr('Show'))
        showButton.setObjectName('results.findById.show')
        showButton.setDefault(True)
        showButton.clicked.connect(self.showId)
        close = QPushButton(self.tr('Close'))
        close.clicked.connect(self.close)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(showButton)
        row.addWidget(close)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(self.tableTitle)
        lay.addWidget(self.header)
        lay.addWidget(self.table)
        lay.addLayout(row)
        self.source.currentIndexChanged.connect(self._updateRange)
        self.kind.currentIndexChanged.connect(self._updateRange)
        self._updateRange()
        self.resize(480, 420)

    def _dataset(self):
        index = self.source.currentIndex()
        return self._sources[index][1] if 0 <= index < len(self._sources) else None

    def _updateRange(self, *_):
        dataset = self._dataset()
        if dataset is None:
            self.range.setText('—')
            return
        n = dataset.GetNumberOfCells() if self.kind.currentData() == 'cell' else dataset.GetNumberOfPoints()
        self.range.setText(f'0 … {max(0, n - 1)}' if n else self.tr('none'))

    def showId(self):
        dataset = self._dataset()
        if dataset is None:
            return
        header, rows = self._show(dataset, self.kind.currentData(), self.ident.value(),
                                  self.meshIds.isChecked(), self.centre.isChecked())
        self.showAnswer(header, rows)

    @Slot(str, list)
    def showAnswer(self, header, rows):
        """Show a lookup's answer.  Local mode: at once from ``showId``.  Server
        mode (R11.14 win): ``showId`` shows 'Looking up', then the controller
        calls this when the data server answers."""
        self.header.setText(header)
        _fillTable(self.table, rows)


class SelectionDialog(QDialog):
    """What the last area selection holds, with min / mean / max per field."""
    extractRequested = Signal()
    clearRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('results.selection')
        self.setWindowTitle(self.tr('Selection'))
        self.header = QLabel()
        self.header.setObjectName('results.selection.header')
        self.header.setWordWrap(True)
        self.table = QTableWidget(0, 6)
        self.table.setObjectName('results.selection.table')
        self.table.setHorizontalHeaderLabels(['Field', 'Location', 'Min', 'Mean (unweighted)', 'Max', 'Unit'])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().hide()
        extract = self._extractButton = QPushButton(self.tr('Extract to file…'))
        extract.setObjectName('results.selection.extract')
        extract.clicked.connect(self.extractRequested)
        clear = self._clearButton = QPushButton(self.tr('Clear selection'))
        clear.setObjectName('results.selection.clear')
        clear.clicked.connect(self.clearRequested)
        close = QPushButton(self.tr('Close'))
        close.clicked.connect(self.close)
        row = QHBoxLayout()
        row.addWidget(extract)
        row.addWidget(clear)
        row.addStretch(1)
        row.addWidget(close)
        lay = QVBoxLayout(self)
        lay.addWidget(self.header)
        lay.addWidget(self.table)
        lay.addLayout(row)
        self.resize(520, 340)

    def setSummary(self, header, stats):
        self.header.setText(header)
        self._extractButton.setEnabled(bool(stats))     # FA-A50-6: nothing selected, nothing to extract
        self._clearButton.setEnabled(bool(stats))
        self.table.setRowCount(0)
        for name, where, _n, lo, mean, hi in stats:
            r = self.table.rowCount()
            self.table.insertRow(r)
            display = _rowDisplay(name)      # A4-06: the shown unit, as the probe readout
            unit = display.unit if display.unit and display.unit != '-' else ''
            values = tuple('%.6g' % display.value(v) for v in (lo, mean, hi))
            for c, text in enumerate((name, where) + values + (unit,)):
                self.table.setItem(r, c, QTableWidgetItem(text))


class ShortcutsDialog(QDialog):
    def __init__(self, parent, shortcuts):
        super().__init__(parent)
        self.setObjectName('results.shortcuts')
        self.setWindowTitle(self.tr('Viewport keyboard shortcuts'))
        # GW.6 (results/22): heading rows per family, wrapped action text, a
        # read-only list look; order and shortcuts unchanged.
        rows = []
        for key, text in shortcuts:
            family = shortcutFamily(key)
            if not rows or rows[-1][2] != family:
                rows.append((None, family, family))
            rows.append((key, text, family))
        table = QTableWidget(len(rows), 2)
        table.setObjectName('results.shortcuts.table')
        table.setHorizontalHeaderLabels([self.tr('Key'), self.tr('Action')])
        table.verticalHeader().hide()
        table.horizontalHeader().setStretchLastSection(True)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        table.setShowGrid(False)
        table.setWordWrap(True)
        table.setColumnWidth(0, 90)
        for r, (key, text, _family) in enumerate(rows):
            if key is None:
                heading = QTableWidgetItem(self.tr(text))
                font = heading.font()
                font.setBold(True)
                heading.setFont(font)
                table.setItem(r, 0, heading)
                table.setSpan(r, 0, 1, 2)
            else:
                table.setItem(r, 0, QTableWidgetItem(key))
                table.setItem(r, 1, QTableWidgetItem(text))
        table.resizeRowsToContents()
        self.table = table
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(table)
        lay.addWidget(buttons)
        self.resize(520, 560)


#: GW.6 (results/22): the family heading of each viewport shortcut
SHORTCUT_FAMILIES = (
    ('Standard views', ('X', 'Shift+X', 'Y', 'Shift+Y', 'Z', 'Shift+Z', 'I')),
    ('Navigation', ('F', 'P', 'B', 'C', 'V')),
    ('Measure and probe', ('D', 'A', 'Shift+D', 'Q', 'Ctrl+G')),
    ('Selection', ('R', 'L', 'Shift+R')),
)


def shortcutFamily(key: str) -> str:
    for family, keys in SHORTCUT_FAMILIES:
        if key in keys:
            return family
    return 'General'
