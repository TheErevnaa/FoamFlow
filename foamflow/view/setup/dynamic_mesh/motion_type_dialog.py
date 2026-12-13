#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QDialog, QButtonGroup, QRadioButton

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
        # SMC-043: fvMeshMovers inkJet and interpolator (added in code, like the .ui radios).
        self._inkJetRadio = QRadioButton(self.tr('Ink-jet mesh scaling (inkJet)'), self)
        self._inkJetRadio.setObjectName('inkJetRadio')
        self._interpolatorRadio = QRadioButton(self.tr('Interpolated point motion (interpolator)'), self)
        self._interpolatorRadio.setObjectName('interpolatorRadio')
        for radio in (self._inkJetRadio, self._interpolatorRadio):
            self._ui.verticalLayout.insertWidget(self._ui.verticalLayout.indexOf(self._ui.buttonBox), radio)
            self._buttonGroup.addButton(radio)

        self._radioMap = {
            MotionType.NONE: self._ui.noneRadio,
            MotionType.MOVING_CELL_ZONE: self._ui.movingCellZoneRadio,
            MotionType.MOVING_BOUNDARY: self._ui.movingBoundaryRadio,
            MotionType.RIGID_BODY_DYNAMICS: self._ui.rigidBodyDynamicsRadio,
        }

        if currentMover == MoverType.MULTI_VALVE_ENGINE:
            self._ui.engineRadio.setChecked(True)
        elif currentMover == MoverType.INK_JET:
            self._inkJetRadio.setChecked(True)
        elif currentMover == MoverType.INTERPOLATOR:
            self._interpolatorRadio.setChecked(True)
        else:
            self._radioMap[currentType].setChecked(True)

        self._ui.buttonBox.accepted.connect(self._accept)
        self._ui.buttonBox.rejected.connect(self.reject)

    @property
    def selectedType(self) -> MotionType:
        if (self._ui.engineRadio.isChecked() or self._inkJetRadio.isChecked()
                or self._interpolatorRadio.isChecked()):
            return MotionType.NONE
        for motionType, radio in self._radioMap.items():
            if radio.isChecked():
                return motionType
        return MotionType.NONE

    @property
    def selectedMoverType(self) -> MoverType:
        if self._ui.engineRadio.isChecked():
            return MoverType.MULTI_VALVE_ENGINE
        if self._inkJetRadio.isChecked():
            return MoverType.INK_JET
        if self._interpolatorRadio.isChecked():
            return MoverType.INTERPOLATOR
        return MoverType.NONE if self.selectedType == MotionType.NONE else MoverType.MOTION_SOLVER

    def values(self) -> dict:
        """The dialog's choice as a plain dict: ``{'mode': ...}``, one of
        foamflow.commands.dynamic_mesh.rules.MODES (the radio that is checked)."""
        radios = (('multi_valve_engine', self._ui.engineRadio), ('ink_jet', self._inkJetRadio),
                  ('interpolator', self._interpolatorRadio), ('moving_cell_zone', self._ui.movingCellZoneRadio),
                  ('moving_boundary', self._ui.movingBoundaryRadio),
                  ('rigid_body_dynamics', self._ui.rigidBodyDynamicsRadio))
        return {'mode': next((mode for mode, radio in radios if radio.isChecked()), 'none')}

    def _accept(self):
        self.accept()
