#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QWidget

from foamflow.coredb import coredb
from foamflow.view.setup.models.optional_leaf import read_optional_leaf
from .actuator_disk_widget_ui import Ui_ActuatorDiskWidget


class ActuatorDiskWidget(QWidget):
    def __init__(self, xpath):
        super().__init__()
        self._ui = Ui_ActuatorDiskWidget()
        self._ui.setupUi(self)
        self.setVisible(False)

        # P2-G: Tooltips for actuator disk fields
        self._ui.diskDirectionX.setToolTip(self.tr('X component of disk normal direction'))
        self._ui.diskDirectionY.setToolTip(self.tr('Y component of disk normal direction'))
        self._ui.diskDirectionZ.setToolTip(self.tr('Z component of disk normal direction'))
        self._ui.powerCoefficient.setToolTip(self.tr('Power coefficient Cp — ratio of extracted power to available wind power'))
        self._ui.thrustCoefficient.setToolTip(self.tr('Thrust coefficient Ct — ratio of thrust force to dynamic pressure × disk area'))
        self._ui.diskArea.setToolTip(self.tr('Cross-sectional area of the actuator disk (m²)'))
        self._ui.upstreamPointX.setToolTip(self.tr('X coordinate of the upstream reference point'))
        self._ui.upstreamPointY.setToolTip(self.tr('Y coordinate of the upstream reference point'))
        self._ui.upstreamPointZ.setToolTip(self.tr('Z coordinate of the upstream reference point'))

        self._xpath = xpath + '/actuatorDisk'

        # MA-070: actuationDisk.C:57-64 optional phase / U names
        from PySide6.QtWidgets import QLineEdit
        self._fieldNames = QLineEdit(self)
        self._fieldNames.setObjectName('actuatorDiskFieldNames')
        self._fieldNames.setPlaceholderText('phase=water; U=Uw')
        self._fieldNames.setToolTip(self.tr('Optional key=value names: phase, U. Blank = v13 defaults.'))
        self._ui.verticalLayout_2.addWidget(self._fieldNames)

        # GAP-V04-9: radialActuationDisk.C:53-56 -- the same disk with a radial
        # load distribution given by three coefficients (`coeffs`).
        from PySide6.QtWidgets import QComboBox, QFormLayout
        radial_form = QFormLayout()
        self._diskModel = QComboBox(self)
        self._diskModel.setObjectName('actuatorDiskModel')
        self._diskModel.addItem(self.tr('Uniform (actuationDisk)'), 'actuationDisk')
        self._diskModel.addItem(self.tr('Radial distribution (radialActuationDisk)'),
                                'radialActuationDisk')
        self._radialCoeffs = QLineEdit(self)
        self._radialCoeffs.setObjectName('actuatorDiskRadialCoeffs')
        self._radialCoeffs.setPlaceholderText('0.1 0.5 0.01')
        self._radialCoeffs.setToolTip(self.tr(
            'Three radial distribution coefficients c0 c1 c2 (radialActuationDisk coeffs).'))
        radial_form.addRow(self.tr('Disk Model'), self._diskModel)
        radial_form.addRow(self.tr('Radial Coefficients (c0 c1 c2)'), self._radialCoeffs)
        self._ui.verticalLayout_2.addLayout(radial_form)
        self._diskModel.currentIndexChanged.connect(self._diskModelChanged)
        self._diskModelChanged()

        # Apply numeric validators with live feedback
        from foamflow.view.widgets.numeric_validators import apply_numeric_validator_with_feedback
        apply_numeric_validator_with_feedback(self._ui.diskDirectionX, 'direction', self.tr('Disk Direction X'), xpath=self._xpath + '/diskDirection/x')
        apply_numeric_validator_with_feedback(self._ui.diskDirectionY, 'direction', self.tr('Disk Direction Y'), xpath=self._xpath + '/diskDirection/y')
        apply_numeric_validator_with_feedback(self._ui.diskDirectionZ, 'direction', self.tr('Disk Direction Z'), xpath=self._xpath + '/diskDirection/z')
        apply_numeric_validator_with_feedback(self._ui.powerCoefficient, 'ratio', self.tr('Power Coefficient'), xpath=self._xpath + '/powerCoefficient')
        apply_numeric_validator_with_feedback(self._ui.thrustCoefficient, 'ratio', self.tr('Thrust Coefficient'), xpath=self._xpath + '/thrustCoefficient')
        apply_numeric_validator_with_feedback(self._ui.diskArea, 'area', self.tr('Disk Area'), xpath=self._xpath + '/diskArea')
        apply_numeric_validator_with_feedback(self._ui.upstreamPointX, 'length', self.tr('Upstream Point X'), xpath=self._xpath + '/upstreamPoint/x')
        apply_numeric_validator_with_feedback(self._ui.upstreamPointY, 'length', self.tr('Upstream Point Y'), xpath=self._xpath + '/upstreamPoint/y')
        apply_numeric_validator_with_feedback(self._ui.upstreamPointZ, 'length', self.tr('Upstream Point Z'), xpath=self._xpath + '/upstreamPoint/z')

    def _diskModelChanged(self, *_):
        radial = self._diskModel.currentData() == 'radialActuationDisk'
        self._radialCoeffs.setEnabled(radial)

    def load(self):
        db = coredb.CoreDB()
        self._fieldNames.setText(read_optional_leaf(db, self._xpath + '/fieldNames'))
        model = read_optional_leaf(db, self._xpath + '/diskModel') or 'actuationDisk'
        self._diskModel.setCurrentIndex(max(0, self._diskModel.findData(model)))
        self._radialCoeffs.setText(read_optional_leaf(db, self._xpath + '/radialCoeffs'))
        self._ui.diskDirectionX.setText(db.getValue(self._xpath + '/diskDirection/x'))
        self._ui.diskDirectionY.setText(db.getValue(self._xpath + '/diskDirection/y'))
        self._ui.diskDirectionZ.setText(db.getValue(self._xpath + '/diskDirection/z'))
        self._ui.powerCoefficient.setText(db.getValue(self._xpath + '/powerCoefficient'))
        self._ui.thrustCoefficient.setText(db.getValue(self._xpath + '/thrustCoefficient'))
        self._ui.diskArea.setText(db.getValue(self._xpath + '/diskArea'))
        self._ui.upstreamPointX.setText(db.getValue(self._xpath + '/upstreamPoint/x'))
        self._ui.upstreamPointY.setText(db.getValue(self._xpath + '/upstreamPoint/y'))
        self._ui.upstreamPointZ.setText(db.getValue(self._xpath + '/upstreamPoint/z'))

    def values(self):
        """The actuator_disk settings of cell_zones.condition.set."""
        ui = self._ui
        return {'field_names': self._fieldNames.text(), 'disk_model': self._diskModel.currentData(),
                'radial_coeffs': self._radialCoeffs.text(),
                'direction': [ui.diskDirectionX.text(), ui.diskDirectionY.text(), ui.diskDirectionZ.text()],
                'power_coefficient': ui.powerCoefficient.text(), 'thrust_coefficient': ui.thrustCoefficient.text(),
                'disk_area': ui.diskArea.text(),
                'upstream_point': [ui.upstreamPointX.text(), ui.upstreamPointY.text(), ui.upstreamPointZ.text()]}
