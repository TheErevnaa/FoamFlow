#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QWidget

from foamflow.base.dynamic_mesh.motion_function import MotionFunction, MotionFunctionType

from .motion_function_widget_ui import Ui_MotionFunctionWidget
from foamflow.view.setup.themed_style import mutedStyle


FUNCTION_TYPE_NAMES = {
    MotionFunctionType.ROTATION: 'Rotation',
    MotionFunctionType.ROTATING_OSCILLATION: 'Rotating Oscillation',
    MotionFunctionType.LINEAR_TRANSLATION: 'Linear Translation',
    MotionFunctionType.LINEAR_OSCILLATION: 'Linear Oscillation',
    MotionFunctionType.MANUAL_POSITION: 'Manual Position',
    MotionFunctionType.SDA: 'Ship Motion (SDA)',
    MotionFunctionType.SIX_DOF_MOTION: 'Six-DoF Motion (tabulated)',
    MotionFunctionType.SQUARE_WAVE: 'Square Wave Velocity',
    MotionFunctionType.AXIS_ROTATION: 'Axis Rotation (omega vector)',
}


class MotionFunctionWidget(QWidget):
    def __init__(self, motionFunction: MotionFunction):
        super().__init__()

        self._motionFunction = motionFunction

        self._ui = Ui_MotionFunctionWidget()
        self._ui.setupUi(self)
        mutedStyle(self._ui.detailLabel)

        self.setFixedHeight(48)
        self.load()

    @property
    def motionFunction(self) -> MotionFunction:
        return self._motionFunction

    def load(self):
        f = self._motionFunction
        self._ui.nameLabel.setText(FUNCTION_TYPE_NAMES.get(f.functionType, str(f.functionType.value)))

        detail = ''
        if f.functionType == MotionFunctionType.ROTATION:
            detail = f'{f.rpm} rpm'
        elif f.functionType == MotionFunctionType.ROTATING_OSCILLATION:
            detail = f'{f.rpm} rpm'
        elif f.functionType == MotionFunctionType.LINEAR_TRANSLATION:
            detail = f'{f.velocity} m/s'
        elif f.functionType == MotionFunctionType.LINEAR_OSCILLATION:
            detail = 'no frequency' if f.frequency is None else f'{f.frequency} Hz'
        elif f.functionType == MotionFunctionType.MANUAL_POSITION:
            detail = 'Manual Positions'
        elif f.functionType == MotionFunctionType.SDA:
            detail = f'Tp {f.sda.Tp} s, roll {f.sda.rollAmax} rad'
        elif f.functionType == MotionFunctionType.SIX_DOF_MOTION:
            detail = f.sixDoF.translationFile or 'Tabulated translation/rotation'
        elif f.functionType == MotionFunctionType.SQUARE_WAVE:
            detail = 'no frequency' if f.frequency is None else f'{f.frequency} Hz'
        elif f.functionType == MotionFunctionType.AXIS_ROTATION:
            detail = f'omega {f.axisOmega} rad/s'

        self._ui.detailLabel.setText(detail)
