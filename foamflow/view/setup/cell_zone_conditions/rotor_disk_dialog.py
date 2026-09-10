# -*- coding: utf-8 -*-
"""Global rotorDisk editor launched from Cell Zone Conditions."""
import json

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QScrollArea, QVBoxLayout, QWidget

from foamflow.coredb import coredb
from foamflow.openfoam.feature_availability import FeatureAvailability
from foamflow.view.setup.models.fvmodel_editor import FvModelEditor, FieldSpec
from foamflow.view.setup.models.rotor_disk_tables_widget import RotorDiskTablesWidget


class RotorDiskDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Rotor Disk (Rotating Machinery)'))
        self.resize(760, 700)

        outer = QVBoxLayout(self)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        content = QWidget(scroll)
        layout = QVBoxLayout(content)
        choices = []
        db = coredb.CoreDB()
        for region in db.getRegions():
            for _czid, name in db.getCellZones(region):
                label = f'{region}: {name}' if region else name
                choices.append((label, name))

        fields = (
            FieldSpec('cellZone', 'Cell Zone', choices[0][1] if choices else '',
                      'combo', tuple(choices), 'rotorCellZone'),
            FieldSpec('nBlades', 'Number of Blades', '3', object_name='rotorNBlades'),
            FieldSpec('tipEffect', 'Tip Effect', '0.96', object_name='rotorTipEffect'),
            FieldSpec('inletFlowType', 'Inlet Flow Type', 'local', object_name='rotorInletFlowType'),
            FieldSpec('inletVelocity', 'Inlet Velocity', (0, 0, 0), 'vector', object_name='rotorInletVelocity'),
            FieldSpec('origin', 'Origin', (0, 0, 0), 'vector', object_name='rotorOrigin'),
            FieldSpec('axis', 'Axis', (0, 1, 0), 'vector', object_name='rotorAxis'),
            FieldSpec('refDirection', 'Reference Direction', (0, 0, 1), 'vector', object_name='rotorRefDirection'),
            FieldSpec('omega', 'Omega', '1000 [rpm]', object_name='rotorOmega'),
            FieldSpec('trimModel', 'Trim Model', 'fixedTrim', object_name='rotorTrimModel'),
            # fixedTrim blade pitch (degrees). v13 fixedTrim::read looks all
            # three up unconditionally, so they must be authorable.
            FieldSpec('theta0', 'Collective Pitch theta0 [deg]', '0', object_name='rotorTheta0'),
            FieldSpec('theta1c', 'Cyclic Pitch theta1c [deg]', '0', object_name='rotorTheta1c'),
            FieldSpec('theta1s', 'Cyclic Pitch theta1s [deg]', '0', object_name='rotorTheta1s'),
            FieldSpec('beta0', 'Coning Angle beta0 [deg]', '0', object_name='rotorBeta0'),
            FieldSpec('beta1c', 'Lateral Flapping beta1c [deg]', '0', object_name='rotorBeta1c'),
            FieldSpec('beta2s', 'Longitudinal Flapping beta2s [deg]', '0', object_name='rotorBeta2s'),
            FieldSpec('rhoRef', 'rhoRef', '1000', object_name='rotorRhoRef'),
            FieldSpec('rhoInf', 'rhoInf', '1', object_name='rotorRhoInf'),
        )
        self._editor = FvModelEditor(
            self.tr('Global Rotor Disk'), 'rotor_disk', 'rotorDisk', fields, content)
        self._editor.bind(
            self, enable_attr='_rotorEnable', fields={
                'cellZone': '_rotorCellZone', 'nBlades': '_rotorNBlades',
                'tipEffect': '_rotorTipEffect', 'inletFlowType': '_rotorInletFlowType',
                'inletVelocity': '_rotorInletVel', 'origin': '_rotorOrigin',
                'axis': '_rotorAxis', 'refDirection': '_rotorRefDir',
                'omega': '_rotorOmega', 'trimModel': '_rotorTrimModel',
                'rhoRef': '_rotorRhoRef', 'rhoInf': '_rotorRhoInf'})
        layout.addWidget(self._editor)
        self._rotorTables = RotorDiskTablesWidget(content)
        layout.addWidget(self._rotorTables)
        layout.addStretch()
        scroll.setWidget(content)
        outer.addWidget(scroll)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)
        self._loadTables()

    @staticmethod
    def _json(text, default):
        try:
            return json.loads(text) if text else default
        except (TypeError, ValueError):
            return default

    def _loadTables(self):
        db = coredb.CoreDB()
        base = '/models/fvModels/rotorDisk'
        try:
            blade = self._json(db.getValue(base + '/blade'), [])
            profiles = self._json(db.getValue(base + '/profiles'), {})
        except LookupError:
            blade, profiles = [], {}
        self._rotorTables.setData(blade, profiles)

    def _accept(self):
        with coredb.CoreDB() as db:
            if self._editor.save(db) and self._rotorEnable.isChecked():
                base = '/models/fvModels/rotorDisk'
                for tag, value in (
                        ('blade', json.dumps(self._rotorTables.bladeData())),
                        ('profiles', json.dumps(self._rotorTables.profilesData()))):
                    path = f'{base}/{tag}'
                    if not db.exists(path):
                        db.addElementFromString(
                            base, f'<{tag} xmlns="https://foamflow.org"/>')
                    db.setValue(path, value)
        self.accept()

