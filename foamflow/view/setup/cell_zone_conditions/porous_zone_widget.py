#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QFormLayout, QGroupBox, QLabel, QLineEdit, QWidget

from foamflow.coredb import coredb
from foamflow.coredb.cell_zone_db import PorousZoneModel
from .porous_zone_widget_ui import Ui_porousZoneWidget


class PorousZoneWidget(QWidget):
    def __init__(self, xpath):
        super().__init__()
        self._ui = Ui_porousZoneWidget()
        self._ui.setupUi(self)
        self.setVisible(False)
        self._xpath = xpath + '/porous'
        self._setupFixedCoeffControls()

        # P2-G: Tooltips for porous zone fields
        self._ui.darcyOriginX.setToolTip(self.tr('X component of Darcy-Forchheimer coordinate-system origin'))
        self._ui.darcyOriginY.setToolTip(self.tr('Y component of Darcy-Forchheimer coordinate-system origin'))
        self._ui.darcyOriginZ.setToolTip(self.tr('Z component of Darcy-Forchheimer coordinate-system origin'))
        self._ui.direction1VectorX.setToolTip(self.tr('X component of primary flow direction vector'))
        self._ui.direction1VectorY.setToolTip(self.tr('Y component of primary flow direction vector'))
        self._ui.direction1VectorZ.setToolTip(self.tr('Z component of primary flow direction vector'))
        self._ui.direction2VectorX.setToolTip(self.tr('X component of secondary flow direction vector'))
        self._ui.direction2VectorY.setToolTip(self.tr('Y component of secondary flow direction vector'))
        self._ui.direction2VectorZ.setToolTip(self.tr('Z component of secondary flow direction vector'))
        self._ui.viscousResistanceCoefficientX.setToolTip(self.tr('Viscous resistance coefficient in X direction (1/m²)'))
        self._ui.viscousResistanceCoefficientY.setToolTip(self.tr('Viscous resistance coefficient in Y direction (1/m²)'))
        self._ui.viscousResistanceCoefficientZ.setToolTip(self.tr('Viscous resistance coefficient in Z direction (1/m²)'))
        self._ui.inertialResistanceCoefficientX.setToolTip(self.tr('Inertial resistance coefficient in X direction (1/m)'))
        self._ui.inertialResistanceCoefficientY.setToolTip(self.tr('Inertial resistance coefficient in Y direction (1/m)'))
        self._ui.inertialResistanceCoefficientZ.setToolTip(self.tr('Inertial resistance coefficient in Z direction (1/m)'))
        # Apply numeric validators with live feedback
        from foamflow.view.widgets.numeric_validators import apply_numeric_validator_with_feedback
        for edit, label, field_xpath in (
                (self._ui.darcyOriginX, self.tr('Darcy Origin X'), self._xpath + '/darcyForchheimer/origin/x'),
                (self._ui.darcyOriginY, self.tr('Darcy Origin Y'), self._xpath + '/darcyForchheimer/origin/y'),
                (self._ui.darcyOriginZ, self.tr('Darcy Origin Z'), self._xpath + '/darcyForchheimer/origin/z')):
            apply_numeric_validator_with_feedback(edit, 'generic', label, xpath=field_xpath)

        apply_numeric_validator_with_feedback(self._ui.direction1VectorX, 'direction', self.tr('Direction-1 Vector X'))
        apply_numeric_validator_with_feedback(self._ui.direction1VectorY, 'direction', self.tr('Direction-1 Vector Y'))
        apply_numeric_validator_with_feedback(self._ui.direction1VectorZ, 'direction', self.tr('Direction-1 Vector Z'))
        apply_numeric_validator_with_feedback(self._ui.direction2VectorX, 'direction', self.tr('Direction-2 Vector X'))
        apply_numeric_validator_with_feedback(self._ui.direction2VectorY, 'direction', self.tr('Direction-2 Vector Y'))
        apply_numeric_validator_with_feedback(self._ui.direction2VectorZ, 'direction', self.tr('Direction-2 Vector Z'))
        apply_numeric_validator_with_feedback(self._ui.viscousResistanceCoefficientX, 'resistance', self.tr('Viscous Resistance Coefficient X'), xpath=self._xpath + '/darcyForchheimer/viscousResistanceCoefficient/x')
        apply_numeric_validator_with_feedback(self._ui.viscousResistanceCoefficientY, 'resistance', self.tr('Viscous Resistance Coefficient Y'), xpath=self._xpath + '/darcyForchheimer/viscousResistanceCoefficient/y')
        apply_numeric_validator_with_feedback(self._ui.viscousResistanceCoefficientZ, 'resistance', self.tr('Viscous Resistance Coefficient Z'), xpath=self._xpath + '/darcyForchheimer/viscousResistanceCoefficient/z')
        apply_numeric_validator_with_feedback(self._ui.inertialResistanceCoefficientX, 'resistance', self.tr('Inertial Resistance Coefficient X'), xpath=self._xpath + '/darcyForchheimer/inertialResistanceCoefficient/x')
        apply_numeric_validator_with_feedback(self._ui.inertialResistanceCoefficientY, 'resistance', self.tr('Inertial Resistance Coefficient Y'), xpath=self._xpath + '/darcyForchheimer/inertialResistanceCoefficient/y')
        apply_numeric_validator_with_feedback(self._ui.inertialResistanceCoefficientZ, 'resistance', self.tr('Inertial Resistance Coefficient Z'), xpath=self._xpath + '/darcyForchheimer/inertialResistanceCoefficient/z')
        # Named porosity entry (explicitPorositySource entry name, e.g. a
        # filter zone's entry key in fvModels). Blank = default naming.
        from PySide6.QtWidgets import QLineEdit as _QLineEdit
        self._entryNameEdit = _QLineEdit(self)
        self._entryNameEdit.setObjectName('porousEntryName')
        self._entryNameEdit.setToolTip(self.tr(
            'Porosity fvModels entry name (e.g. "filter1"); blank uses the default.'))
        _lay = self._ui.formLayout if hasattr(self._ui, 'formLayout') else None
        if _lay is not None:
            _lay.addRow(self.tr('Entry Name'), self._entryNameEdit)
        else:
            self.layout().addWidget(self._entryNameEdit)

        self._ui.model.addEnumItems({
            PorousZoneModel.DARCY_FORCHHEIMER: self.tr('Darcy Forchheimer'),
            PorousZoneModel.FIXED_COEFF: self.tr('Fixed Coefficient'),
        })

        self._connectSignalsSlots()

    def _loadEntryName(self, db):
        try:
            self._entryNameEdit.setText(db.getValue(self._xpath + '/entryName'))
        except LookupError:
            self._entryNameEdit.setText('')

    def load(self):
        db = coredb.CoreDB()
        model = PorousZoneModel(db.getValue(self._xpath + '/model'))
        self._ui.model.setCurrentData(model)
        self._loadVector(db, '/darcyForchheimer/origin',
                         (self._ui.darcyOriginX, self._ui.darcyOriginY, self._ui.darcyOriginZ))
        self._ui.direction1VectorX.setText(db.getValue(self._xpath + '/darcyForchheimer/direction1Vector/x'))
        self._ui.direction1VectorY.setText(db.getValue(self._xpath + '/darcyForchheimer/direction1Vector/y'))
        self._ui.direction1VectorZ.setText(db.getValue(self._xpath + '/darcyForchheimer/direction1Vector/z'))
        self._ui.direction2VectorX.setText(db.getValue(self._xpath + '/darcyForchheimer/direction2Vector/x'))
        self._ui.direction2VectorY.setText(db.getValue(self._xpath + '/darcyForchheimer/direction2Vector/y'))
        self._ui.direction2VectorZ.setText(db.getValue(self._xpath + '/darcyForchheimer/direction2Vector/z'))
        self._ui.viscousResistanceCoefficientX.setText(
            db.getValue(self._xpath + '/darcyForchheimer/viscousResistanceCoefficient/x'))
        self._ui.viscousResistanceCoefficientY.setText(
            db.getValue(self._xpath + '/darcyForchheimer/viscousResistanceCoefficient/y'))
        self._ui.viscousResistanceCoefficientZ.setText(
            db.getValue(self._xpath + '/darcyForchheimer/viscousResistanceCoefficient/z'))
        self._ui.inertialResistanceCoefficientX.setText(
            db.getValue(self._xpath + '/darcyForchheimer/inertialResistanceCoefficient/x'))
        self._ui.inertialResistanceCoefficientY.setText(
            db.getValue(self._xpath + '/darcyForchheimer/inertialResistanceCoefficient/y'))
        self._ui.inertialResistanceCoefficientZ.setText(
            db.getValue(self._xpath + '/darcyForchheimer/inertialResistanceCoefficient/z'))

        self._loadVector(db, '/fixedCoeff/alpha',
                         (self._fixedAlphaX, self._fixedAlphaY, self._fixedAlphaZ))
        self._loadVector(db, '/fixedCoeff/beta',
                         (self._fixedBetaX, self._fixedBetaY, self._fixedBetaZ))
        self._fixedRhoRef.setText(db.getValue(self._xpath + '/fixedCoeff/rhoRef'))
        self._loadVector(db, '/fixedCoeff/origin',
                         (self._fixedOriginX, self._fixedOriginY, self._fixedOriginZ))
        self._loadVector(db, '/fixedCoeff/direction1Vector',
                         (self._fixedDirection1X, self._fixedDirection1Y, self._fixedDirection1Z))
        self._loadVector(db, '/fixedCoeff/direction2Vector',
                         (self._fixedDirection2X, self._fixedDirection2Y, self._fixedDirection2Z))

        # entryName (optional, created on save)
        from foamflow.coredb import coredb as _coredb
        self._loadEntryName(_coredb.CoreDB())

    def _saveEntryName(self, newDB):
        text = self._entryNameEdit.text().strip()
        if not text:
            return
        from foamflow.coredb import coredb as _coredb
        db = _coredb.CoreDB()
        from xml.sax.saxutils import escape as _esc
        if not db.exists(self._xpath + '/entryName'):
            with coredb.CoreDB() as txn:
                txn.addElementFromString(
                    self._xpath,
                    f'<entryName xmlns="https://foamflow.org">{_esc(text)}</entryName>')
        else:
            newDB.setValue(self._xpath + '/entryName', text)

    def updateDB(self, newDB):
        self._saveEntryName(newDB)
        model = self._ui.model.currentData()
        newDB.setValue(self._xpath + '/model', model.value, self.tr('Porous Zone Model'))

        if model == PorousZoneModel.DARCY_FORCHHEIMER:
            self._saveVector(newDB, '/darcyForchheimer/origin',
                             (self._ui.darcyOriginX, self._ui.darcyOriginY, self._ui.darcyOriginZ),
                             self.tr('Darcy Origin'))
            newDB.setValue(self._xpath + '/darcyForchheimer/direction1Vector/x', self._ui.direction1VectorX.text(),
                        self.tr('Direction-1 Vector X'))
            newDB.setValue(self._xpath + '/darcyForchheimer/direction1Vector/y', self._ui.direction1VectorY.text(),
                        self.tr('Direction-1 Vector Y'))
            newDB.setValue(self._xpath + '/darcyForchheimer/direction1Vector/z',
                          self._ui.direction1VectorZ.text(), self.tr('Direction-1 Vector Z'))
            newDB.setValue(self._xpath + '/darcyForchheimer/direction2Vector/x',
                          self._ui.direction2VectorX.text(), self.tr('Direction-2 Vector X'))
            newDB.setValue(self._xpath + '/darcyForchheimer/direction2Vector/y',
                          self._ui.direction2VectorY.text(), self.tr('Direction-2 Vector Y'))
            newDB.setValue(self._xpath + '/darcyForchheimer/direction2Vector/z',
                          self._ui.direction2VectorZ.text(), self.tr('Direction-2 Vector Z'))
            newDB.setValue(self._xpath + '/darcyForchheimer/viscousResistanceCoefficient/x',
                          self._ui.viscousResistanceCoefficientX.text(), self.tr('Viscous Resistance Coefficient X'))
            newDB.setValue(self._xpath + '/darcyForchheimer/viscousResistanceCoefficient/y',
                          self._ui.viscousResistanceCoefficientY.text(), self.tr('Viscous Resistance Coefficient Y'))
            newDB.setValue(self._xpath + '/darcyForchheimer/viscousResistanceCoefficient/z',
                          self._ui.viscousResistanceCoefficientZ.text(), self.tr('Viscous Resistance Coefficient Z'))
            newDB.setValue(self._xpath + '/darcyForchheimer/inertialResistanceCoefficient/x',
                          self._ui.inertialResistanceCoefficientX.text(), self.tr('Inertial Resistance Coefficient X'))
            newDB.setValue(self._xpath + '/darcyForchheimer/inertialResistanceCoefficient/y',
                          self._ui.inertialResistanceCoefficientY.text(), self.tr('Inertial Resistance Coefficient Y'))
            newDB.setValue(self._xpath + '/darcyForchheimer/inertialResistanceCoefficient/z',
                          self._ui.inertialResistanceCoefficientZ.text(), self.tr('Inertial Resistance Coefficient Z'))
        elif model == PorousZoneModel.FIXED_COEFF:
            self._saveVector(newDB, '/fixedCoeff/alpha',
                             (self._fixedAlphaX, self._fixedAlphaY, self._fixedAlphaZ),
                             self.tr('Fixed Coefficient Alpha'))
            self._saveVector(newDB, '/fixedCoeff/beta',
                             (self._fixedBetaX, self._fixedBetaY, self._fixedBetaZ),
                             self.tr('Fixed Coefficient Beta'))
            newDB.setValue(self._xpath + '/fixedCoeff/rhoRef',
                           self._fixedRhoRef.text(), self.tr('Reference Density'))
            self._saveVector(newDB, '/fixedCoeff/origin',
                             (self._fixedOriginX, self._fixedOriginY, self._fixedOriginZ),
                             self.tr('Fixed Coefficient Origin'))
            self._saveVector(newDB, '/fixedCoeff/direction1Vector',
                             (self._fixedDirection1X, self._fixedDirection1Y, self._fixedDirection1Z),
                             self.tr('Fixed Coefficient Direction-1'))
            self._saveVector(newDB, '/fixedCoeff/direction2Vector',
                             (self._fixedDirection2X, self._fixedDirection2Y, self._fixedDirection2Z),
                             self.tr('Fixed Coefficient Direction-2'))

        return True

    def _loadVector(self, db, suffix, edits):
        for axis, edit in zip(('x', 'y', 'z'), edits):
            edit.setText(db.getValue(self._xpath + suffix + '/' + axis))

    def _saveVector(self, newDB, suffix, edits, label):
        for axis, edit in zip(('x', 'y', 'z'), edits):
            newDB.setValue(
                self._xpath + suffix + '/' + axis,
                edit.text(),
                f'{label} {axis.upper()}')

    def _connectSignalsSlots(self):
        self._ui.model.currentDataChanged.connect(self._modelChanged)

    def _modelChanged(self, model):
        self._ui.darcyForchheimer.setVisible(model == PorousZoneModel.DARCY_FORCHHEIMER)
        self._fixedCoeffGroup.setVisible(model == PorousZoneModel.FIXED_COEFF)

    def _setupFixedCoeffControls(self):
        self._fixedCoeffGroup = QGroupBox(self.tr('Fixed Coefficient'), self._ui.groupBox)
        layout = QFormLayout(self._fixedCoeffGroup)
        self._fixedAlphaX, self._fixedAlphaY, self._fixedAlphaZ = self._addVectorRows(layout, 'Alpha', '1/s')
        self._fixedBetaX, self._fixedBetaY, self._fixedBetaZ = self._addVectorRows(layout, 'Beta', '1/m')
        self._fixedRhoRef = QLineEdit(self._fixedCoeffGroup)
        # Named like its sibling vector rows so the field is addressable.
        self._fixedRhoRef.setObjectName('fixedCoeffRhoRef')
        layout.addRow(QLabel(self.tr('Reference Density'), self._fixedCoeffGroup), self._fixedRhoRef)
        self._fixedOriginX, self._fixedOriginY, self._fixedOriginZ = self._addVectorRows(layout, 'Origin', 'm')
        self._fixedDirection1X, self._fixedDirection1Y, self._fixedDirection1Z = self._addVectorRows(layout, 'Direction-1', '')
        self._fixedDirection2X, self._fixedDirection2Y, self._fixedDirection2Z = self._addVectorRows(layout, 'Direction-2', '')
        self._ui.verticalLayout.addWidget(self._fixedCoeffGroup)

    def _addVectorRows(self, layout, name, units):
        edits = []
        suffix = f' ({units})' if units else ''
        for axis in ('X', 'Y', 'Z'):
            edit = QLineEdit(self._fixedCoeffGroup)
            edit.setObjectName(f'fixedCoeff{name}{axis}')
            layout.addRow(QLabel(self.tr(f'{name} {axis}{suffix}'), self._fixedCoeffGroup), edit)
            edits.append(edit)
        return edits
