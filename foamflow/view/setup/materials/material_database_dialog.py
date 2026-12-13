#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from foamflow.commands import session
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QTreeWidgetItem, QFileDialog, QHeaderView

from foamflow_core.simple_db.simple_schema import TextType, EnumType, FloatType
from widgets.async_message_box import AsyncMessageBox

from foamflow.base.material.database import materialsBase, liquidSchema, gasSchema, solidSchema
from foamflow.commands.errors import ValidationFailed
from foamflow.base.material.material import Phase
from .material_database_dialog_ui import Ui_MaterialDatabaseDialog
from .materials_import_dialog import MaterialsImportDialog


def baseSchema(optionalColmuns):
    schema = {
        'CoolPropName': TextType().setOptional(),
        'chemicalFormula': TextType().setOptional(),
        'phase': EnumType(Phase),
        'molecularWeight': FloatType(),
        'density': FloatType(),
        'viscosity': FloatType(),
        'thermalConductivity': FloatType(),
        'specificHeat': FloatType(),
        'emissivity': FloatType(),
        'absorptionCoefficient': FloatType(),
        'sutherlandTemperature': FloatType(),
        'sutherlandCoefficient': FloatType(),
        'surfaceTension': FloatType(),
        'saturationPressure': FloatType(),
        'criticalTemperature': FloatType(),
        'criticalPressure': FloatType(),
        'criticalDensity': FloatType(),
        'acentricFactor':FloatType()
    }

    for column in optionalColmuns:
        schema[column].setOptional()

    return schema


schema = {
    Phase.GAS.value: baseSchema(['emissivity', 'surfaceTension', 'saturationPressure']),
    Phase.LIQUID.value: baseSchema([
        'emissivity', 'absorptionCoefficient', 'sutherlandTemperature', 'sutherlandCoefficient',
        'criticalTemperature', 'criticalPressure', 'criticalDensity', 'acentricFactor']),
    Phase.SOLID.value: baseSchema([
        'molecularWeight', 'viscosity', 'absorptionCoefficient', 'sutherlandTemperature', 'sutherlandCoefficient',
        'surfaceTension', 'saturationPressure',
        'criticalTemperature', 'criticalPressure', 'criticalDensity', 'acentricFactor']),
}


material_columns = list(schema[Phase.GAS.value].keys())


class MaterialDatabaseDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_MaterialDatabaseDialog()
        self._ui.setupUi(self)

        self._columns = None
        self._materials = materialsBase.getRawData()

        columns = dict.fromkeys(liquidSchema)
        columns.update(dict.fromkeys(gasSchema))
        columns.update(dict.fromkeys(solidSchema))
        self._columns = list(columns.keys())

        self._ui.list.setColumnCount(len(self._columns))
        self._ui.list.setHeaderLabels(self._columns)
        self._ui.list.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)

        self._connectSignalsSlots()
        self._updateList()

    def _connectSignalsSlots(self):
        self._ui.list.itemSelectionChanged.connect(self._selectionChanged)
        self._ui.delete_.clicked.connect(self._deleteMaterials)
        self._ui.export_.clicked.connect(self._openExportDialog)
        self._ui.import_.clicked.connect(self._openImportDialog)
        self._ui.ok.clicked.connect(self._accept)

    def _updateList(self):
        self._ui.list.clear()

        phases = ['liquid', 'gas', 'solid']

        for key, data in self._materials.items():
            item = QTreeWidgetItem(self._ui.list, [data['name']])
            for phase in phases:
                if material := data.get(phase):
                    values = [str(material.get(column, '')) for column in self._columns]
                    values[0] = f'{values[0]} ({phase})'
                    materialItem = QTreeWidgetItem(item, values)
                    materialItem.setData(0, Qt.ItemDataRole.UserRole, phase)

        self._ui.list.expandAll()

    def _deleteMaterials(self):
        for item in self._ui.list.selectedItems():
            if parent := item.parent():
                parentName = parent.text(0)
                if parentName in self._materials:
                    self._materials[parentName].pop(item.data(0, Qt.ItemDataRole.UserRole))
                parent.removeChild(item)
                topLevelItem = None if parent.childCount() > 0 else parent
            else:
                topLevelItem = item

            if topLevelItem:
                self._materials.pop(topLevelItem.text(0), None)
                self._ui.list.invisibleRootItem().removeChild(topLevelItem)

    def _selectionChanged(self):
        selected = len(self._ui.list.selectedItems())
        self._ui.delete_.setEnabled(0 < selected < self._ui.list.topLevelItemCount())

    def _openExportDialog(self):
        self._dialog = QFileDialog(self, self.tr('Export Materials'), '', self.tr('YAML (*.yaml)'))
        self._dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        self._dialog.fileSelected.connect(self._exportDatabase)
        self._dialog.open()

    def _openImportDialog(self):
        self._dialog = MaterialsImportDialog(self)
        self._dialog.accepted.connect(self._importDatabase)
        self._dialog.open()

    def _accept(self):
        session().call('materials.database.set', {'materials': self._materials})  # S3-2: the OK writes the file
        self.accept()

    def _exportDatabase(self, path):
        session().call('materials.database.export', {'path': path, 'materials': self._materials})

    @qasync.asyncSlot()
    async def _importDatabase(self):
        try:  # S3-2: materials.database.import_file answers the list after the import (written on OK)
            imported = session().call('materials.database.import_file', {
                'path': self._dialog.selectedFile(), 'clear': self._dialog.isClearChecked(),
                'materials': self._materials})
        except ValidationFailed as e:  # FA-A30-7: a schema error, a bad material name, a malformed or unreadable file
            await AsyncMessageBox().information(self, self.tr('Input Error'), e.message)
            return

        # the command checked the file as loadDatabase does (ValidationError, ValueError,
        # OSError, yaml.YAMLError) and kept the dialog's copy when not clearing
        self._materials = imported['materials']

        self._updateList()


# FF-0350: the delete looked a material up by its row text, the display name
# (data['name']), while self._materials is keyed by the material key; a
# material whose name differs from its key kept its data and was written back
# on OK. The top-level rows now carry their key, and the delete uses it.
_updateListWithoutKeys = MaterialDatabaseDialog._updateList


def _updateListWithKeys(self):
    _updateListWithoutKeys(self)
    for item, key in zip((self._ui.list.topLevelItem(i) for i in range(self._ui.list.topLevelItemCount())),
                         self._materials):
        item.setData(0, Qt.ItemDataRole.UserRole, key)


def _deleteMaterialsByKey(self):
    def keyOf(top):
        key = top.data(0, Qt.ItemDataRole.UserRole)
        return key if key is not None else top.text(0)

    for item in self._ui.list.selectedItems():
        if parent := item.parent():
            key = keyOf(parent)
            if key in self._materials:
                self._materials[key].pop(item.data(0, Qt.ItemDataRole.UserRole), None)
            parent.removeChild(item)
            topLevelItem = None if parent.childCount() > 0 else parent
        else:
            topLevelItem = item

        if topLevelItem:
            self._materials.pop(keyOf(topLevelItem), None)
            self._ui.list.invisibleRootItem().removeChild(topLevelItem)


_updateListWithKeys.__wrapped__ = _updateListWithoutKeys
_deleteMaterialsByKey.__wrapped__ = MaterialDatabaseDialog._deleteMaterials
MaterialDatabaseDialog._updateList = _updateListWithKeys
MaterialDatabaseDialog._deleteMaterials = _deleteMaterialsByKey


# GW.6 lane A, materials/03_material_database (owner yes 2026-12-07, Gemini layout, partly): headings in words with
# units (the stored key stays as the heading's tooltip), no 'Materials' box frame around the only table, Import /
# Export / Delete together under the table with OK / Cancel at the right, and a taller window (12-15 materials).
# Not built: one flat row per material and phase, and a frozen Name column -- the tree's parent / phase rows are what
# the delete, its enabling rule (FF-0350) and the recorded material-files outcomes select on; changing that shape is
# held for the owner (hand-back). Appended so no cited line moves (FF-H712).
COLUMN_HEADINGS = {
    'name': 'Name (Phase)',
    'density': 'Density [kg/m³]',
    'specificHeat': 'Cp [J/(kg·K)]',
    'viscosity': 'Viscosity [Pa·s]',
    'thermalConductivity': 'Thermal Conductivity [W/(m·K)]',
    'standardStateEnthalpy': 'Std. Enthalpy [J/kg]',
    'standardStateEnthalpySource': 'Std. Enthalpy Source',
    'referenceTemperature': 'Reference Temperature [K]',
    'youngsModulus': "Young's Modulus [Pa]",
    'poissonsRatio': "Poisson's Ratio",
    'youngsModulusSource': "Young's Modulus Source",
}

_initBeforeHeadings = MaterialDatabaseDialog.__init__


def _initWithHeadings(self, parent):
    _initBeforeHeadings(self, parent)
    ui = self._ui
    header = ui.list.headerItem()
    for i, key in enumerate(self._columns):
        header.setText(i, self.tr(COLUMN_HEADINGS.get(key, key)))
        header.setToolTip(i, key)
    ui.widget_3.setTitle('')
    ui.widget_3.setFlat(True)
    ui.widget_3.setStyleSheet('QGroupBox#widget_3 { border: 0; margin-top: 0; padding: 0; }')
    for i in range(1, len(self._columns)):
        ui.list.resizeColumnToContents(i)
    row = ui.widget_2.layout()
    row.insertWidget(0, ui.import_)
    row.insertWidget(1, ui.export_)
    row.removeWidget(ui.delete_)
    row.insertWidget(2, ui.delete_)
    self.resize(max(self.width(), 900), max(self.height(), 640))


MaterialDatabaseDialog.__init__ = _initWithHeadings
