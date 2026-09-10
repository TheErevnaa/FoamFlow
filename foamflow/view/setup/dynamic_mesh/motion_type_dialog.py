#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QDialog, QButtonGroup

from foamflow.base.dynamic_mesh.dynamic_mesh import MotionType, MoverType

from .motion_type_dialog_ui import Ui_MotionTypeDialog


class MotionTypeDialog(QDialog):
    def __init__(self, parent, currentType: MotionType, currentMover: MoverType = MoverType.NONE):
        super().__init__(parent)

        self._ui = Ui_MotionTypeDialog()
        self._ui.setupUi(self)

        # Mutually-exclusive motion-mode radios. The engine / reciprocating
        # (multiValveEngine) mover lives in the .ui alongside the others.
        self._buttonGroup = QButtonGroup(self)
        self._buttonGroup.addButton(self._ui.noneRadio)
        self._buttonGroup.addButton(self._ui.movingCellZoneRadio)
        self._buttonGroup.addButton(self._ui.movingBoundaryRadio)
        self._buttonGroup.addButton(self._ui.rigidBodyDynamicsRadio)
        self._buttonGroup.addButton(self._ui.engineRadio)

        self._radioMap = {
            MotionType.NONE: self._ui.noneRadio,
            MotionType.MOVING_CELL_ZONE: self._ui.movingCellZoneRadio,
            MotionType.MOVING_BOUNDARY: self._ui.movingBoundaryRadio,
            MotionType.RIGID_BODY_DYNAMICS: self._ui.rigidBodyDynamicsRadio,
        }

        if currentMover == MoverType.MULTI_VALVE_ENGINE:
            self._ui.engineRadio.setChecked(True)
        else:
            self._radioMap[currentType].setChecked(True)

        self._ui.buttonBox.accepted.connect(self._accept)
        self._ui.buttonBox.rejected.connect(self.reject)

    @property
    def selectedType(self) -> MotionType:
        if self._ui.engineRadio.isChecked():
            return MotionType.NONE
        for motionType, radio in self._radioMap.items():
            if radio.isChecked():
                return motionType
        return MotionType.NONE

    @property
    def selectedMoverType(self) -> MoverType:
        if self._ui.engineRadio.isChecked():
            return MoverType.MULTI_VALVE_ENGINE
        return MoverType.NONE if self.selectedType == MotionType.NONE else MoverType.MOTION_SOLVER

    def _accept(self):
        self.accept()
