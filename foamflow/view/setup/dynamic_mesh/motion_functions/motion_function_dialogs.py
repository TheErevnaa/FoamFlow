#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio

import qasync

from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFormLayout,
                               QLineEdit, QPushButton)

from foamflow.base.dynamic_mesh.motion_function import MotionFunctionType, MotionFunction, OmegaFunction, Positions
from foamflow.base.event_bus import EventBus
from widgets.async_message_box import AsyncMessageBox
from widgets.pfloat_line_edit import PFloatLineEdit
from widgets.simple_sheet_dialog import SimpleSheetDialog
from foamflow.view.widgets.vector_widget import VectorWidget

from .rotation_dialog_ui import Ui_RotationDialog
from .rotating_oscillation_dialog_ui import Ui_RotatingOscillationDialog
from .linear_translation_dialog_ui import Ui_LinearTranslationDialog
from .linear_oscillation_dialog_ui import Ui_LinearOscillationDialog
from .manual_position_dialog_ui import Ui_ManualPositionDialog
from .sda_dialog_ui import Ui_SDADialog


class RotationDialog(QDialog):
    def __init__(self, parent, motionFunction: MotionFunction):
        super().__init__(parent)
        self._ui = Ui_RotationDialog()
        self._ui.setupUi(self)
        self._mf = motionFunction

        self._ui.origin.setVector(motionFunction.origin)
        self._ui.axis.setVector(motionFunction.axis)
        self._ui.speed.setPFloat(motionFunction.rpm)
        omegaFunction = getattr(motionFunction, 'omegaFunction', None) or OmegaFunction()
        self._omegaRows = [list(row) for row in omegaFunction.values]
        self._timeVaryingOmega = QCheckBox(self.tr('Time-varying angular velocity'), self)
        self._timeVaryingOmega.setObjectName('timeVaryingOmega')
        self._timeVaryingOmega.setChecked(omegaFunction.enabled)
        self._omegaValue = PFloatLineEdit(str(omegaFunction.value))
        self._omegaValue.setObjectName('omegaValue')
        self._omegaValue.setEnabled(omegaFunction.enabled)
        self._omegaTableButton = QPushButton(self.tr('Edit Scale Table'), self)
        self._omegaTableButton.setObjectName('omegaTableButton')
        self._omegaTableButton.setEnabled(omegaFunction.enabled)
        self._ui.formLayout.addRow(self._timeVaryingOmega)
        self._ui.formLayout.addRow(self.tr('Angular Value (rad/s)'), self._omegaValue)
        self._ui.formLayout.addRow(self.tr('Scale Table'), self._omegaTableButton)

        self._ui.buttonBox.accepted.connect(self._accept)
        self._ui.buttonBox.rejected.connect(self.reject)
        self._timeVaryingOmega.toggled.connect(self._omegaValue.setEnabled)
        self._timeVaryingOmega.toggled.connect(self._omegaTableButton.setEnabled)
        self._omegaTableButton.clicked.connect(self._handleOmegaTableButtonClick)

    @qasync.asyncSlot()
    async def _handleOmegaTableButtonClick(self):
        dialog = SimpleSheetDialog(self, self.tr('Angular Velocity Scale Table'),
                                   [self.tr('t'), self.tr('scale')],
                                   self._omegaRows)
        try:
            self._omegaRows = await dialog.show()
        except asyncio.CancelledError:
            return

    @qasync.asyncSlot()
    async def _accept(self):
        try:
            center = self._ui.origin.vector(self.tr('Origin'))
            axis = self._ui.axis.vector(self.tr('Axis'))
            rpm = self._ui.speed.pFloat(self.tr('Speed'))
            omegaValue = (self._omegaValue.pFloat(self.tr('Angular Value'))
                          if self._timeVaryingOmega.isChecked()
                          else None)
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return
        if self._timeVaryingOmega.isChecked() and not self._omegaRows:
            await AsyncMessageBox().warning(
                self, self.tr('Warning'), self.tr('Enter at least one scale-table row.'))
            return

        self._mf.origin = center
        self._mf.axis = axis
        self._mf.rpm = rpm
        self._mf.omegaFunction = (
            OmegaFunction(functionType='scaleTable', values=self._omegaRows, value=omegaValue)
            if self._timeVaryingOmega.isChecked()
            else OmegaFunction()
        )

        EventBus().onConfigChanged.emit()

        self.accept()


class RotatingOscillationDialog(QDialog):
    def __init__(self, parent, motionFunction: MotionFunction):
        super().__init__(parent)
        self._ui = Ui_RotatingOscillationDialog()
        self._ui.setupUi(self)
        self._mf = motionFunction

        self._ui.origin.setVector(motionFunction.origin)
        self._ui.amplitude.setVector(motionFunction.angularAmplitude)
        self._ui.speed.setPFloat(motionFunction.rpm)

        self._ui.buttonBox.accepted.connect(self._accept)
        self._ui.buttonBox.rejected.connect(self.reject)

    @qasync.asyncSlot()
    async def _accept(self):
        try:
            center = self._ui.origin.vector(self.tr('Origin'))
            angularAmplitude = self._ui.amplitude.vector(self.tr('Amplitude'))
            omega = self._ui.speed.pFloat(self.tr('Speed'))
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return

        self._mf.origin = center
        self._mf.angularAmplitude = angularAmplitude
        self._mf.rpm = omega

        EventBus().onConfigChanged.emit()

        self.accept()


class LinearTranslationDialog(QDialog):
    def __init__(self, parent, motionFunction: MotionFunction):
        super().__init__(parent)
        self._ui = Ui_LinearTranslationDialog()
        self._ui.setupUi(self)
        self._mf = motionFunction

        self._ui.velocity.setVector(motionFunction.velocity)

        self._ui.buttonBox.accepted.connect(self._accept)
        self._ui.buttonBox.rejected.connect(self.reject)

    @qasync.asyncSlot()
    async def _accept(self):
        try:
            velocity = self._ui.velocity.vector('Velocity')
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return

        self._mf.velocity = velocity

        EventBus().onConfigChanged.emit()

        self.accept()


class LinearOscillationDialog(QDialog):
    def __init__(self, parent, motionFunction: MotionFunction):
        super().__init__(parent)
        self._ui = Ui_LinearOscillationDialog()
        self._ui.setupUi(self)
        self._mf = motionFunction

        self._ui.amplitude.setVector(motionFunction.linearAmplitude)
        self._ui.frequency.setPFloat(motionFunction.frequency)

        self._ui.buttonBox.accepted.connect(self._accept)
        self._ui.buttonBox.rejected.connect(self.reject)

    @qasync.asyncSlot()
    async def _accept(self):
        try:
            linearAmplitude = self._ui.amplitude.vector('Amplitude')
            frequency = self._ui.frequency.pFloat(self.tr('Frequency'), low=0, lowInclusive=False)
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return

        self._mf.linearAmplitude = linearAmplitude
        self._mf.frequency = frequency

        EventBus().onConfigChanged.emit()

        self.accept()


class ManualPositionDialog(QDialog):
    def __init__(self, parent, motionFunction: MotionFunction):
        super().__init__(parent)
        self._ui = Ui_ManualPositionDialog()
        self._ui.setupUi(self)
        self._mf = motionFunction
        self._positions = self._mf.positions.toRows()

        self._ui.cog.setVector(motionFunction.origin)

        self._ui.positionsButton.clicked.connect(self._handlePositionsButtonClick)
        self._ui.buttonBox.accepted.connect(self._accept)
        self._ui.buttonBox.rejected.connect(self.reject)

    @qasync.asyncSlot()
    async def _handlePositionsButtonClick(self):
        dialog = SimpleSheetDialog(self, self.tr('Manual Positions'),
                                   [self.tr('t'), self.tr('surge'), self.tr('sway'), self.tr('heave'), self.tr('roll'), self.tr('pitch'), self.tr('yaw')],
                                   self._positions)
        try:
            self._positions = await dialog.show()
        except asyncio.CancelledError:
            return

    @qasync.asyncSlot()
    async def _accept(self):
        try:
            origin = self._ui.cog.vector('Center of Gravity')
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return

        self._mf.origin = origin
        self._mf.positions = Positions.fromRows(self._positions)

        EventBus().onConfigChanged.emit()

        self.accept()


class SDADialog(QDialog):
    """Ship Design Analysis (SDA) motion.

    Parameters mirror OpenFOAM's SDA solidBodyMotionFunction
    (cf. tutorials/incompressibleVoF/sloshingTank2D)."""

    # SDA scalar parameters (one QLineEdit per attr in the .ui, same names).
    _FIELDS = ('scaleRatio', 'rollAmax', 'rollAmin', 'heaveA', 'swayA',
               'Q', 'Tp', 'Tpn', 'dTi', 'dTp')

    def __init__(self, parent, motionFunction: MotionFunction):
        super().__init__(parent)
        self._ui = Ui_SDADialog()
        self._ui.setupUi(self)
        self._mf = motionFunction

        self._ui.cog.setVector(motionFunction.origin)
        for attr in self._FIELDS:
            getattr(self._ui, attr).setText(str(getattr(motionFunction.sda, attr)))

        self._ui.buttonBox.accepted.connect(self._accept)
        self._ui.buttonBox.rejected.connect(self.reject)

    @qasync.asyncSlot()
    async def _accept(self):
        values = {}
        for attr in self._FIELDS:
            try:
                values[attr] = float(getattr(self._ui, attr).text())
            except ValueError:
                await AsyncMessageBox().warning(
                    self, self.tr('Warning'), self.tr(f'Invalid value for {attr}.'))
                return

        try:
            self._mf.origin = self._ui.cog.vector(self.tr('Center of Gravity'))
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return

        for attr, value in values.items():
            setattr(self._mf.sda, attr, value)

        EventBus().onConfigChanged.emit()

        self.accept()


class SixDoFMotionDialog(QDialog):
    """Prescribed six-degree-of-freedom motion read from tabulated data.

    Mirrors OpenFOAM's `sixDoFMotion` solidBodyMotionFunction
    (cf. tutorials/incompressibleVoF/sloshingTank3D6DoF): a centre of gravity
    plus a translation and a rotation table. Both tables usually live in one
    data file and are told apart by which columns each reads."""

    def __init__(self, parent, motionFunction: MotionFunction):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Six-DoF Motion'))
        self._mf = motionFunction

        form = QFormLayout(self)
        self._cog = VectorWidget(self)
        self._cog.setObjectName('cog')
        self._cog.setVector(motionFunction.origin)
        self._translationFile = QLineEdit(motionFunction.sixDoF.translationFile, self)
        self._translationFile.setPlaceholderText('"$FOAM_CASE/constant/6DoF.dat"')
        self._translationColumns = QLineEdit(motionFunction.sixDoF.translationColumns, self)
        self._translationColumns.setPlaceholderText('0 1')
        self._rotationFile = QLineEdit(motionFunction.sixDoF.rotationFile, self)
        self._rotationFile.setPlaceholderText('"$FOAM_CASE/constant/6DoF.dat"')
        self._rotationColumns = QLineEdit(motionFunction.sixDoF.rotationColumns, self)
        self._rotationColumns.setPlaceholderText('0 2')

        self._cog.setObjectName('sixDoFCofG')
        self._translationFile.setObjectName('sixDoFTranslationFile')
        self._translationColumns.setObjectName('sixDoFTranslationColumns')
        self._rotationFile.setObjectName('sixDoFRotationFile')
        self._rotationColumns.setObjectName('sixDoFRotationColumns')

        form.addRow(self.tr('Center of Gravity'), self._cog)
        form.addRow(self.tr('Translation Data File'), self._translationFile)
        form.addRow(self.tr('Translation Columns'), self._translationColumns)
        form.addRow(self.tr('Rotation Data File'), self._rotationFile)
        form.addRow(self.tr('Rotation Columns'), self._rotationColumns)

        self._buttonBox = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        form.addRow(self._buttonBox)
        self._buttonBox.accepted.connect(self._accept)
        self._buttonBox.rejected.connect(self.reject)

    @qasync.asyncSlot()
    async def _accept(self):
        try:
            origin = self._cog.vector(self.tr('Center of Gravity'))
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return

        self._mf.origin = origin
        self._mf.sixDoF.translationFile = self._translationFile.text().strip()
        self._mf.sixDoF.translationColumns = self._translationColumns.text().strip()
        self._mf.sixDoF.rotationFile = self._rotationFile.text().strip()
        self._mf.sixDoF.rotationColumns = self._rotationColumns.text().strip()

        EventBus().onConfigChanged.emit()

        self.accept()


MOTION_FUNCTION_DIALOGS = {
    MotionFunctionType.ROTATION: RotationDialog,
    MotionFunctionType.ROTATING_OSCILLATION: RotatingOscillationDialog,
    MotionFunctionType.LINEAR_TRANSLATION: LinearTranslationDialog,
    MotionFunctionType.LINEAR_OSCILLATION: LinearOscillationDialog,
    MotionFunctionType.MANUAL_POSITION: ManualPositionDialog,
    MotionFunctionType.SDA: SDADialog,
    MotionFunctionType.SIX_DOF_MOTION: SixDoFMotionDialog,
}
