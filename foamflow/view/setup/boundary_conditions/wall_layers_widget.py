#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import IntEnum, auto

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QLabel, QGroupBox, QWidget, QVBoxLayout

from foamflow.base.boundary.boundary import TemperatureLayers, TemperatureLayer
from foamflow.view.setup.input_refused import InputRefused
from widgets.flat_push_button import FlatPushButton

from foamflow.coredb import coredb
from foamflow.view.setup.boundary_conditions.wall_layers_widget_ui import Ui_WallLayersWidget
from foamflow.view.widgets.batchable_float_edit import BatchableFloatEdit


class Column(IntEnum):
    NO                      = 0
    THICKNESS               = auto()
    THERMAL_CONDUCTIVITY    = auto()
    REMOVE                  = auto()


class WallLayerItem(QObject):
    removeClicked = Signal()

    _removeIcon = QIcon(':/icons/trash-outline.svg')

    def __init__(self, no, thickness='', thermalConductivity=''):
        super().__init__()

        self._widgets = None
        self._hidden = False

        if no > 1:
            removeButton = FlatPushButton(self._removeIcon, '')
            removeButton.setObjectName(f'wallLayer_{no}_removeButton')
            removeButton.clicked.connect(self.removeClicked)
        else:
            removeButton = QLabel()

        self._widgets = [
            QLabel(str(no)),
            BatchableFloatEdit(thickness),
            BatchableFloatEdit(thermalConductivity),
            removeButton]

    def thickness(self):
        return self.widget(Column.THICKNESS).text().strip()

    def thermalConductivity(self):
        return self.widget(Column.THERMAL_CONDUCTIVITY).text().strip()

    def widget(self, column):
        return self._widgets[column]

    def no(self):
        return int(self._widgets[Column.NO].text())

    def isHidden(self):
        return self._hidden

    def hide(self):
        self._hidden = True
        for widget in self._widgets:
            widget.hide()

    def decreaseNO(self):
        if not self._hidden:
            self._widgets[Column.NO].setText(str(self.no() - 1))

    def validate(self):
        self.widget(Column.THICKNESS).validate(self.tr('Wall Layer Thickness'))
        self.widget(Column.THERMAL_CONDUCTIVITY).validate(self.tr('Wall Layer Thermal Conductivity'))


class WallLayersWidget(QWidget):
    _removeIcon = QIcon(':/icons/trash-outline.svg')

    def __init__(self):
        super().__init__()
        self._ui = Ui_WallLayersWidget()
        self._ui.setupUi(self)

        self._layout = self._ui.wallLayersTable.layout()

        self._rows = []
        
        self._connectSignalsSlots()

    def data(self):
        return [TemperatureLayer(thickness=row.thickness(), thermalConductivity=row.thermalConductivity())
                for row in self._rows if not row.isHidden()]

    def addRow(self, thickness='', thermalConductivity=''):
        index = len(self._rows)
        lastNO = 0
        for i in range(index - 1, -1, -1):
            if not self._rows[i].isHidden():
                lastNO = self._rows[i].no()
                break

        item = WallLayerItem(lastNO + 1, thickness, thermalConductivity)
        item.removeClicked.connect(lambda: self._removeRow(index))
        self._rows.append(item)

        row = index + 1    # header row
        for c in range(self._layout.columnCount()):
            self._layout.addWidget(item.widget(c), row, c)

    def load(self, xpath):
        db = coredb.CoreDB()

        thicknessLayers = db.getValue(xpath + '/thicknessLayers').split()
        thermalConductivityLayers = db.getValue(xpath + '/thermalConductivityLayers').split()

        for i in range(min(len(thicknessLayers), len(thermalConductivityLayers))):  # FA-A79-9: generation refuses unequal lists, naming the wall
            self.addRow(thicknessLayers[i], thermalConductivityLayers[i])

    async def updateDB(self, db, xpath):
        # the rule of the wall layers (commands/boundary/wall_layers.py), applied in the host's transaction
        from foamflow.commands.boundary import _bsteps, wall_layers as _layers
        _bsteps.apply_to_db(db, _layers.list_steps(xpath, self.rows(), self.labels()))

    def rows(self):
        """The [thickness, thermal conductivity] pairs of the rows shown."""
        try:
            return [[row.thickness(), row.thermalConductivity()] for row in self._rows if not row.isHidden()]
        except ValueError as e:
            # A2-09: raised, so the dialog shows it after the rollback
            raise InputRefused(str(e)) from e

    def labels(self):
        return {'thickness': self.tr('Thickness'),
                'thermal_conductivity': self.tr('Thermal Conductivity')}

    def validate(self):
        for row in self._rows:
            if not row.isHidden():
                row.validate()

    def _connectSignalsSlots(self):
        self._ui.addWallLayer.clicked.connect(lambda: self.addRow('0.001', '10'))

    def _removeRow(self, index):
        self._rows[index].hide()
        for i in range(index + 1, len(self._rows)):
            self._rows[i].decreaseNO()


class WallLayersBox(QGroupBox):
    def __init__(self, parent):
        super().__init__(parent)

        self._layers = WallLayersWidget()

        layout = QVBoxLayout()
        layout.addWidget(self._layers)
        self.setLayout(layout)

    def isChecked(self):
        return super().isChecked() or not super().isCheckable()

    def data(self):
        return TemperatureLayers(disabled=not self.isChecked(),
                                 layers=self._layers.data() if self.isChecked() else None)  # FF-0832

    def load(self, xpath):
        self.setChecked(coredb.CoreDB().getAttribute(xpath, 'disabled') == 'false')
        self._layers.load(xpath)

    async def updateDB(self, db, xpath):
        # the rule of the wall layers (commands/boundary/wall_layers.py), applied in the host's transaction
        from foamflow.commands.boundary import _bsteps, wall_layers as _layers
        on = self.isChecked()
        _bsteps.apply_to_db(db, _layers.steps(xpath, on, self.rows() if on else None, self._layers.labels()))

    def rows(self):
        """The rows shown, [[thickness, thermal conductivity], ...]."""
        return self._layers.rows()

    def labels(self):
        return self._layers.labels()

    def validate(self):
        if self.isChecked():
            self._layers.validate()


# ------------------------------------------------- GW.6 B3 (widget audit out_D2 bc/20 + bc/19_wall, owner approved
# 2026-12-07; module tail): the layer table is as tall as its rows (no fixed 160 px band) and its unit is plain text
# W/(m·K) (kappaLayers, dimThermalConductivity).
def _gw6FitLayers(self):
    ui = self._ui
    ui.scrollArea.setMinimumSize(0, 0)
    table = ui.wallLayersTable
    table.adjustSize()
    frame = 2 * ui.scrollArea.frameWidth()
    ui.scrollArea.setFixedHeight(table.sizeHint().height() + frame + 12)


_WallLayersWidget_init_before_gw6 = WallLayersWidget.__init__
_WallLayersWidget_addRow_before_gw6 = WallLayersWidget.addRow
_WallLayersWidget_removeRow_before_gw6 = WallLayersWidget._removeRow


def _WallLayersWidget_init_gw6(self):
    _WallLayersWidget_init_before_gw6(self)
    self._ui.label_2.setText(self.tr('Thermal Conductivity, K<br/>(W/(m·K))'))
    _gw6FitLayers(self)


def _WallLayersWidget_addRow_gw6(self, thickness='', thermalConductivity=''):
    _WallLayersWidget_addRow_before_gw6(self, thickness, thermalConductivity)
    _gw6FitLayers(self)


def _WallLayersWidget_removeRow_gw6(self, index):
    _WallLayersWidget_removeRow_before_gw6(self, index)
    _gw6FitLayers(self)


_WallLayersWidget_init_gw6.__wrapped__ = _WallLayersWidget_init_before_gw6
WallLayersWidget.__init__ = _WallLayersWidget_init_gw6
WallLayersWidget.addRow = _WallLayersWidget_addRow_gw6
WallLayersWidget._removeRow = _WallLayersWidget_removeRow_gw6


# ------------------------------------------------- GW.6 NEW-DF-X2 (owner yes 2026-12-07; module tail)
# The wall layers start EMPTY (no invented 0.001 m / 10 W/(m·K)): 'Add' adds an empty row, a box whose stored lists
# are empty shows one empty row to fill, and the cells carry unit placeholders only (no v13 tutorial sets
# thicknessLayers, so no number is offered). While the layers are on, Save refuses an empty layer with the v13
# reason (commands/boundary/wall_layers.blank_refusal, coupledTemperatureFvPatchScalarField.C:156-159).
def _WallLayersWidget_addRow_x2(self, thickness='', thermalConductivity=''):
    from foamflow.commands.boundary.wall_layers import PLACEHOLDERS
    _WallLayersWidget_addRow_before_x2(self, thickness, thermalConductivity)
    item = self._rows[-1]
    item.widget(Column.THICKNESS).setPlaceholderText(PLACEHOLDERS['thickness'])
    item.widget(Column.THERMAL_CONDUCTIVITY).setPlaceholderText(PLACEHOLDERS['thermal_conductivity'])


def _WallLayersWidget_init_x2(self):
    _WallLayersWidget_init_before_x2(self)
    self._ui.addWallLayer.clicked.disconnect()
    self._ui.addWallLayer.clicked.connect(lambda: self.addRow('', ''))


def _WallLayersWidget_load_x2(self, xpath):
    _WallLayersWidget_load_before_x2(self, xpath)
    if not any(not r.isHidden() for r in self._rows):
        self.addRow('', '')


def _WallLayersBox_validate_x2(self):
    from foamflow.commands.boundary.wall_layers import blank_refusal
    if self.isChecked():
        got = blank_refusal(True, self.rows(), self.labels())
        if got:
            raise ValueError(got[2])
    return _WallLayersBox_validate_before_x2(self)


_WallLayersWidget_addRow_before_x2 = WallLayersWidget.addRow
_WallLayersWidget_init_before_x2 = WallLayersWidget.__init__
_WallLayersWidget_load_before_x2 = WallLayersWidget.load
_WallLayersBox_validate_before_x2 = WallLayersBox.validate
WallLayersWidget.addRow = _WallLayersWidget_addRow_x2
WallLayersWidget.__init__ = _WallLayersWidget_init_x2
WallLayersWidget.load = _WallLayersWidget_load_x2
WallLayersBox.validate = _WallLayersBox_validate_x2
