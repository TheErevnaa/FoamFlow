#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QFormLayout, QGroupBox, QLabel, QLineEdit, QWidget

from foamflow.coredb import coredb
from foamflow.coredb.cell_zone_db import PorousZoneModel
from foamflow.view.setup.models.optional_leaf import read_optional_leaf
from .porous_zone_widget_ui import Ui_porousZoneWidget


class PorousZoneWidget(QWidget):
    def __init__(self, xpath):
        super().__init__()
        self._ui = Ui_porousZoneWidget()
        self._ui.setupUi(self)
        self.setVisible(False)
        self._xpath = xpath + '/porous'
        self._setupFixedCoeffControls()
        self._setupPowerLawControls()
        self._setupFieldNames()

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
        # A labelled row beside Model (porous_zone_widget.ui `formLayout_6`).
        # This asked for `formLayout`, which the .ui does not define, so the
        # hasattr fallback always ran and the field sat unlabelled below every
        # group (FF-P006).
        self._ui.formLayout_6.addRow(self.tr('Entry Name'), self._entryNameEdit)

        # MA-050: optional global coordinateSystem name / axes order / e3.
        from PySide6.QtWidgets import QComboBox as _QComboBox
        self._csNameEdit = _QLineEdit(self)
        self._csNameEdit.setObjectName('porousCoordinateSystemName')
        self._csNameEdit.setToolTip(self.tr(
            'Name of a global coordinateSystem (constant/coordinateSystems); '
            'blank writes the inline axes below.'))
        self._ui.formLayout_6.addRow(self.tr('Coordinate System Name'), self._csNameEdit)
        self._axesOrderCombo = _QComboBox(self)
        self._axesOrderCombo.setObjectName('porousAxesOrder')
        for order in ('e1e2', 'e2e3', 'e3e1'):
            self._axesOrderCombo.addItem(order, order)
        self._ui.formLayout_6.addRow(self.tr('Axes Order'), self._axesOrderCombo)
        self._dir3Edits = []
        for axis in ('X', 'Y', 'Z'):
            edit = _QLineEdit(self)
            edit.setObjectName(f'porousDirection3{axis}')
            edit.setToolTip(self.tr('Direction-3 vector (used by the e2/e3 and e3/e1 axes orders)'))
            self._ui.formLayout_6.addRow(self.tr('Direction-3 {0}').format(axis), edit)
            self._dir3Edits.append(edit)

        self._ui.model.addEnumItems({
            PorousZoneModel.DARCY_FORCHHEIMER: self.tr('Darcy Forchheimer'),
            PorousZoneModel.FIXED_COEFF: self.tr('Fixed Coefficient'),
            PorousZoneModel.POWER_LAW: self.tr('Power Law'),
            PorousZoneModel.SOLIDIFICATION: self.tr('Solidification'),
        })

        self._connectSignalsSlots()

    def _loadCoordinateSystem(self, db):
        def get(tag):
            try:
                return db.getValue(self._xpath + '/' + tag) or ''
            except LookupError:
                return ''
        self._csNameEdit.setText(get('coordinateSystemName'))
        index = self._axesOrderCombo.findData(get('axesOrder') or 'e1e2')
        self._axesOrderCombo.setCurrentIndex(max(index, 0))
        for axis, edit in zip(('x', 'y', 'z'), self._dir3Edits):
            edit.setText(get('direction3Vector/' + axis))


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
        self._loadCoordinateSystem(_coredb.CoreDB())
        self._loadPowerLaw(db)
        self._fieldNames.setText(read_optional_leaf(db, self._xpath + '/fieldNames'))

    def values(self):
        """The porous settings of cell_zones.condition.set (the command refuses
        an entry name another zone of the region uses, AUD-140)."""
        ui = self._ui

        def texts(*edits):
            return [e.text() for e in edits]
        return {'entry_name': self._entryNameEdit.text(), 'field_names': self._fieldNames.text(),
                'coordinate_system_name': self._csNameEdit.text(), 'axes_order': self._axesOrderCombo.currentData(),
                'direction3': texts(*self._dir3Edits), 'model': ui.model.currentData().value,
                'darcy': {'origin': texts(ui.darcyOriginX, ui.darcyOriginY, ui.darcyOriginZ),
                          'direction1': texts(ui.direction1VectorX, ui.direction1VectorY, ui.direction1VectorZ),
                          'direction2': texts(ui.direction2VectorX, ui.direction2VectorY, ui.direction2VectorZ),
                          'viscous': texts(ui.viscousResistanceCoefficientX, ui.viscousResistanceCoefficientY,
                                           ui.viscousResistanceCoefficientZ),
                          'inertial': texts(ui.inertialResistanceCoefficientX, ui.inertialResistanceCoefficientY,
                                            ui.inertialResistanceCoefficientZ)},
                'fixed_coeff': {'alpha': texts(self._fixedAlphaX, self._fixedAlphaY, self._fixedAlphaZ),
                                'beta': texts(self._fixedBetaX, self._fixedBetaY, self._fixedBetaZ),
                                'rho_ref': self._fixedRhoRef.text(),
                                'origin': texts(self._fixedOriginX, self._fixedOriginY, self._fixedOriginZ),
                                'direction1': texts(self._fixedDirection1X, self._fixedDirection1Y,
                                                    self._fixedDirection1Z),
                                'direction2': texts(self._fixedDirection2X, self._fixedDirection2Y,
                                                    self._fixedDirection2Z)},
                'power_law': {tag: edit.text() for tag, (edit, _d) in self._powerLawEdits.items()},
                'solidification': {tag: edit.text() for tag, (edit, _d) in self._solidificationEdits.items()}}
    def _loadVector(self, db, suffix, edits):
        for axis, edit in zip(('x', 'y', 'z'), edits):
            edit.setText(db.getValue(self._xpath + suffix + '/' + axis))


    def _connectSignalsSlots(self):
        self._ui.model.currentDataChanged.connect(self._modelChanged)

    def _modelChanged(self, model):
        self._ui.darcyForchheimer.setVisible(model == PorousZoneModel.DARCY_FORCHHEIMER)
        self._fixedCoeffGroup.setVisible(model == PorousZoneModel.FIXED_COEFF)
        self._powerLawGroup.setVisible(model == PorousZoneModel.POWER_LAW)
        self._solidificationGroup.setVisible(model == PorousZoneModel.SOLIDIFICATION)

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

    # MA-055: powerLaw (C0, C1, rho) and solidification (D, T, alpha, rho). The
    # blocks are optional in the schema, so they are created on first save.
    _POWER_LAW_FIELDS = (('C0', 'C0', ''), ('C1', 'C1', ''), ('rho', 'Density field', 'rho'))  # FF-H1358: powerLaw.C:55-56
    _SOLIDIFICATION_FIELDS = (('D', 'D (Function1 of T)', '0'), ('T', 'Temperature field', 'T'),
                              ('alpha', 'Alpha field', 'none'), ('rho', 'Density field', 'rho'))

    def _setupPowerLawControls(self):
        self._powerLawEdits = {}
        self._solidificationEdits = {}
        for block, fields, title, attr in (
                ('powerLaw', self._POWER_LAW_FIELDS, 'Power Law', '_powerLawGroup'),
                ('solidification', self._SOLIDIFICATION_FIELDS, 'Solidification', '_solidificationGroup')):
            group = QGroupBox(self.tr(title), self._ui.groupBox)
            layout = QFormLayout(group)
            edits = self._powerLawEdits if block == 'powerLaw' else self._solidificationEdits
            for tag, label, default in fields:
                edit = QLineEdit(group)
                edit.setObjectName(f'{block}{tag}')
                edit.setText(default); edit.setPlaceholderText('' if default else self.tr('required'))  # FF-H1358
                layout.addRow(QLabel(self.tr(label), group), edit)
                edits[tag] = (edit, default)
            setattr(self, attr, group)
            self._ui.verticalLayout.addWidget(group)

    def _setupFieldNames(self):
        # MA-071: porosityForce.C:55-61 U/UNames; DarcyForchheimer.C:57-59 rho/mu/nu
        self._fieldNames = QLineEdit(self)
        self._fieldNames.setObjectName('porousFieldNames')
        self._fieldNames.setPlaceholderText('U=Uair; rho=rhoL; mu=muL; nu=nuL')
        self._fieldNames.setToolTip(self.tr(
            'Optional field / property names as key=value; keys: U, UNames (U1 U2), '
            'rho, mu, nu (Darcy-Forchheimer). Blank = the v13 defaults.'))
        self._ui.formLayout_6.addRow(self.tr('Field Names'), self._fieldNames)

    def _loadPowerLaw(self, db):
        for block, edits in (('powerLaw', self._powerLawEdits), ('solidification', self._solidificationEdits)):
            for tag, (edit, default) in edits.items():
                try:
                    edit.setText(db.getValue(f'{self._xpath}/{block}/{tag}') or default)
                except LookupError:
                    edit.setText(default)


    def _addVectorRows(self, layout, name, units):
        edits = []
        suffix = f' ({units})' if units else ''
        for axis in ('X', 'Y', 'Z'):
            edit = QLineEdit(self._fixedCoeffGroup)
            edit.setObjectName(f'fixedCoeff{name}{axis}')
            layout.addRow(QLabel(self.tr('{0} {1}{2}').format(name, axis, suffix), self._fixedCoeffGroup), edit)
            edits.append(edit)
        return edits


# ---------------------------------------------------------------------------------------------- W3B
# HO3 wave 3 lane W3B (plan G5 datums): an imported datum coordinate system (origin, e1, e2) fills
# the coordinate system of the model shown (Darcy-Forchheimer or fixed coefficients: origin,
# direction-1 = e1, direction-2 = e2); the cell zone's Save stores it through its operation.
# Shown only for those two models and only when the .foammesh file carries a coordinate system.
def _w3bFillFrame(self, d):
    from foamflow.view.widgets.datum_picker import setVector
    ui = self._ui
    model = ui.model.currentData()
    if model == PorousZoneModel.DARCY_FORCHHEIMER:
        sets = ((ui.darcyOriginX, ui.darcyOriginY, ui.darcyOriginZ),
                (ui.direction1VectorX, ui.direction1VectorY, ui.direction1VectorZ),
                (ui.direction2VectorX, ui.direction2VectorY, ui.direction2VectorZ))
    elif model == PorousZoneModel.FIXED_COEFF:
        sets = ((self._fixedOriginX, self._fixedOriginY, self._fixedOriginZ),
                (self._fixedDirection1X, self._fixedDirection1Y, self._fixedDirection1Z),
                (self._fixedDirection2X, self._fixedDirection2Y, self._fixedDirection2Z))
    else:
        return
    for edits, vector in zip(sets, (d.point, d.e1, d.e2)):
        setVector(edits, vector)


def _w3bShowFramePicker(self, model=None):
    picker = getattr(self, '_frameDatumPicker', None)
    if picker is None:
        return
    model = self._ui.model.currentData() if model is None else model
    picker.setVisible(picker.hasDatums()
                      and model in (PorousZoneModel.DARCY_FORCHHEIMER, PorousZoneModel.FIXED_COEFF))


def _w3bAddFramePicker(self):
    from foamflow.view.widgets.datum_picker import DatumPicker
    self._frameDatumPicker = DatumPicker(self, ['frame'], lambda d: _w3bFillFrame(self, d), 'porousFrameDatumPicker')
    self._ui.verticalLayout.insertWidget(1, self._frameDatumPicker)
    self._ui.model.currentDataChanged.connect(lambda m: _w3bShowFramePicker(self, m))
    _w3bShowFramePicker(self)


def _w3bInstall():
    from foamflow.view.widgets.datum_picker import wrapInit
    wrapInit(PorousZoneWidget, _w3bAddFramePicker, 'imported coordinate-system picker')


_w3bInstall()


# ---- GW.6 lane A (cellzones/01_cell_zone_condition, owner-approved 2026-12-07): porous Advanced collapsed --------
# The expert rows (Field Names, Entry Name, Coordinate System Name, Axes Order, Direction-3) move out of the Model
# form into a collapsed Advanced group below the model's coefficients, so the imported frame picker sits directly
# above Origin / Direction-1 / Direction-2. Only the rows move (same widgets, objectNames, load and values); the
# group opens by itself when a stored value is not its blank / e1e2 default, so a set value is never out of sight.
# Appended so no cited line moves.
_gw6_porous_init_before = PorousZoneWidget.__init__
_gw6_porous_load_before = PorousZoneWidget.load


def _gw6PorousAdvancedWidgets(self):
    return [self._fieldNames, self._entryNameEdit, self._csNameEdit, self._axesOrderCombo, *self._dir3Edits]


def _gw6PorousInit(self, *args, **kwargs):
    _gw6_porous_init_before(self, *args, **kwargs)
    from foamflow.view.widgets.collapsible_group import CollapsibleGroup
    form = self._ui.formLayout_6
    advanced = CollapsibleGroup(self.tr('Advanced'), 'porousAdvanced', self._ui.groupBox)
    body = QWidget(advanced.body())
    bodyForm = QFormLayout(body)
    bodyForm.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    for w in _gw6PorousAdvancedWidgets(self):
        if form.indexOf(w) < 0:
            continue
        taken = form.takeRow(w)
        label = taken.labelItem.widget() if taken.labelItem is not None else None
        if label is not None:
            bodyForm.addRow(label, w)
        else:
            bodyForm.addRow(w)
    advanced.setBodyWidget(body)
    self._ui.verticalLayout.addWidget(advanced)
    self._porousAdvanced = advanced
    self._ui.porousAdvanced = advanced


def _gw6PorousLoad(self, *args, **kwargs):
    result = _gw6_porous_load_before(self, *args, **kwargs)
    advanced = getattr(self, '_porousAdvanced', None)
    if advanced is not None:
        stored = (any(e.text().strip() for e in (self._fieldNames, self._entryNameEdit, self._csNameEdit,
                                                 *self._dir3Edits))
                  or (self._axesOrderCombo.currentData() or 'e1e2') != 'e1e2')
        if stored:
            advanced.setCollapsed(False)
    return result


_gw6PorousInit.__wrapped__ = _gw6_porous_init_before
PorousZoneWidget.__init__ = _gw6PorousInit
PorousZoneWidget.load = _gw6PorousLoad
