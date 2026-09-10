#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QWidget

from foamflow.coredb import coredb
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

    def load(self):
        db = coredb.CoreDB()
        self._ui.diskDirectionX.setText(db.getValue(self._xpath + '/diskDirection/x'))
        self._ui.diskDirectionY.setText(db.getValue(self._xpath + '/diskDirection/y'))
        self._ui.diskDirectionZ.setText(db.getValue(self._xpath + '/diskDirection/z'))
        self._ui.powerCoefficient.setText(db.getValue(self._xpath + '/powerCoefficient'))
        self._ui.thrustCoefficient.setText(db.getValue(self._xpath + '/thrustCoefficient'))
        self._ui.diskArea.setText(db.getValue(self._xpath + '/diskArea'))
        self._ui.upstreamPointX.setText(db.getValue(self._xpath + '/upstreamPoint/x'))
        self._ui.upstreamPointY.setText(db.getValue(self._xpath + '/upstreamPoint/y'))
        self._ui.upstreamPointZ.setText(db.getValue(self._xpath + '/upstreamPoint/z'))

    def updateDB(self, newDB):
        newDB.setValue(self._xpath + '/diskDirection/x', self._ui.diskDirectionX.text(), self.tr("Disk Direction X"))
        newDB.setValue(self._xpath + '/diskDirection/y', self._ui.diskDirectionY.text(), self.tr("Disk Direction Y"))
        newDB.setValue(self._xpath + '/diskDirection/z', self._ui.diskDirectionZ.text(), self.tr("Disk Direction Z"))
        newDB.setValue(self._xpath + '/powerCoefficient', self._ui.powerCoefficient.text(), self.tr("Power Coefficient"))
        newDB.setValue(self._xpath + '/thrustCoefficient',
                    self._ui.thrustCoefficient.text(), self.tr("Thrust Coefficient"))
        newDB.setValue(self._xpath + '/diskArea', self._ui.diskArea.text(), self.tr("Disk Area"))
        newDB.setValue(self._xpath + '/upstreamPoint/x', self._ui.upstreamPointX.text(), self.tr("Upstream Point X"))
        newDB.setValue(self._xpath + '/upstreamPoint/y', self._ui.upstreamPointY.text(), self.tr("Upstream Point Y"))
        newDB.setValue(self._xpath + '/upstreamPoint/z', self._ui.upstreamPointZ.text(), self.tr("Upstream Point Z"))

        return True
