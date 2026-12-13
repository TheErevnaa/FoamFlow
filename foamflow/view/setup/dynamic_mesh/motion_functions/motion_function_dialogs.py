#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio

import qasync

from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton, QWidget)

from foamflow.base.dynamic_mesh.motion_function import MotionFunctionType, MotionFunction, OmegaFunction, Positions
from foamflow.base.event_bus import EventBus
from widgets.async_message_box import AsyncMessageBox
from widgets.pfloat_line_edit import PFloatLineEdit
from widgets.simple_sheet_dialog import SimpleSheetDialog
from foamflow.view.widgets.vector_widget import VectorWidget
from foamflow.commands.dynamic_mesh import motion_rules

from .rotation_dialog_ui import Ui_RotationDialog
from .rotating_oscillation_dialog_ui import Ui_RotatingOscillationDialog
from .linear_translation_dialog_ui import Ui_LinearTranslationDialog
from .linear_oscillation_dialog_ui import Ui_LinearOscillationDialog
from .manual_position_dialog_ui import Ui_ManualPositionDialog
from .sda_dialog_ui import Ui_SDADialog


def vectorTexts(widget) -> list:
    """A VectorWidget's three texts as typed (motion_rules.vector reads them)."""
    return [widget._x.text(), widget._y.text(), widget._z.text()]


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
        # GW.6 dynmesh/02: the tick sits under Speed in 'Angular velocity'; its rows are indented under it and
        # shown only while ticked; Speed (rpm) is hidden while ticked, because the writer uses either rpm or
        # value x scale table, never both (dynamic_mesh_dict._rotation_omega).
        self._ui.speedFormLayout.addRow(self._timeVaryingOmega)
        self._omegaRowsBox = QWidget(self)
        self._omegaRowsBox.setObjectName('timeVaryingOmegaRows')
        omegaForm = QFormLayout(self._omegaRowsBox)
        omegaForm.setContentsMargins(20, 0, 0, 0)
        omegaNote = QLabel(self.tr('Replaces Speed (rpm) while ticked: omega = value x scale(t)'), self._omegaRowsBox)
        omegaNote.setObjectName('timeVaryingOmegaNote')
        omegaNote.setWordWrap(True)
        omegaForm.addRow(omegaNote)
        omegaForm.addRow(self.tr('Angular Value (rad/s)'), self._omegaValue)
        omegaForm.addRow(self.tr('Scale Table'), self._omegaTableButton)
        self._ui.speedFormLayout.addRow(self._omegaRowsBox)
        self._showOmegaRows(omegaFunction.enabled)

        self._ui.buttonBox.accepted.connect(self._accept)
        self._ui.buttonBox.rejected.connect(self.reject)
        self._timeVaryingOmega.toggled.connect(self._omegaValue.setEnabled)
        self._timeVaryingOmega.toggled.connect(self._omegaTableButton.setEnabled)
        self._timeVaryingOmega.toggled.connect(self._showOmegaRows)
        self._omegaTableButton.clicked.connect(self._handleOmegaTableButtonClick)

    def _showOmegaRows(self, timeVarying: bool):
        """Hidden, not greyed (GW.6 dynmesh/02): the value + scale rows only while ticked, Speed (rpm) only
        while not. Both keep their values; the save path (motion_rules) reads the same tick."""
        self._omegaRowsBox.setVisible(timeVarying)
        self._ui.speedFormLayout.setRowVisible(self._ui.speed, not timeVarying)
        self.adjustSize()

    @qasync.asyncSlot()
    async def _handleOmegaTableButtonClick(self):
        dialog = SimpleSheetDialog(self, self.tr('Angular Velocity Scale Table'),
                                   [self.tr('t'), self.tr('scale')],
                                   self._omegaRows)
        try:
            self._omegaRows = await dialog.show()
        except asyncio.CancelledError:
            return

    def values(self) -> dict:
        """The fields as a plain dict (motion_rules.FUNCTION_KEYS['rotation'])."""
        return {'origin': vectorTexts(self._ui.origin), 'axis': vectorTexts(self._ui.axis),
                'speed': self._ui.speed.text(), 'time_varying_omega': self._timeVaryingOmega.isChecked(),
                'omega_value': self._omegaValue.text(), 'omega_rows': [list(r) for r in self._omegaRows]}

    @qasync.asyncSlot()
    async def _accept(self):
        """The rule dynamic_mesh.motion_function.check uses (motion_rules.apply_motion_function)."""
        try:
            motion_rules.apply_motion_function(self._mf, self.values())
        except ValueError as e:
            if getattr(e, 'field', None) == 'speed':
                # a refused Speed is shown even while the tick hides it, so the person sees what to fix
                self._ui.speedFormLayout.setRowVisible(self._ui.speed, True)
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return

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

    def values(self) -> dict:
        return {'origin': vectorTexts(self._ui.origin), 'amplitude': vectorTexts(self._ui.amplitude),
                'speed': self._ui.speed.text()}

    @qasync.asyncSlot()
    async def _accept(self):
        try:
            motion_rules.apply_motion_function(self._mf, self.values())
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return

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

    def values(self) -> dict:
        return {'velocity': vectorTexts(self._ui.velocity)}

    @qasync.asyncSlot()
    async def _accept(self):
        try:
            motion_rules.apply_motion_function(self._mf, self.values())
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return

        EventBus().onConfigChanged.emit()

        self.accept()


class LinearOscillationDialog(QDialog):
    def __init__(self, parent, motionFunction: MotionFunction):
        super().__init__(parent)
        self._ui = Ui_LinearOscillationDialog()
        self._ui.setupUi(self)
        self._mf = motionFunction

        self._ui.amplitude.setVector(motionFunction.linearAmplitude)
        self._ui.frequency.setText('' if motionFunction.frequency is None else str(motionFunction.frequency))

        self._ui.buttonBox.accepted.connect(self._accept)
        self._ui.buttonBox.rejected.connect(self.reject)

    def values(self) -> dict:
        return {'amplitude': vectorTexts(self._ui.amplitude), 'frequency': self._ui.frequency.text()}

    @qasync.asyncSlot()
    async def _accept(self):
        try:
            motion_rules.apply_motion_function(self._mf, self.values())
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return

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
        self._showPositionsCount()

        self._ui.positionsButton.clicked.connect(self._handlePositionsButtonClick)
        self._ui.buttonBox.accepted.connect(self._accept)
        self._ui.buttonBox.rejected.connect(self.reject)

    def _showPositionsCount(self):
        """GW.6 dynmesh/06: the table's row count beside its button, so an empty table is visible."""
        n = len(self._positions or [])
        self._ui.positionsCount.setText(self.tr('1 row') if n == 1 else self.tr('{0} rows').format(n))

    @qasync.asyncSlot()
    async def _handlePositionsButtonClick(self):
        dialog = SimpleSheetDialog(self, self.tr('Manual Positions'),
                                   [self.tr('t'), self.tr('surge'), self.tr('sway'), self.tr('heave'), self.tr('roll'), self.tr('pitch'), self.tr('yaw')],
                                   self._positions)
        try:
            self._positions = await dialog.show()
        except asyncio.CancelledError:
            return
        self._showPositionsCount()

    def values(self) -> dict:
        return {'cog': vectorTexts(self._ui.cog), 'position_rows': [list(r) for r in self._positions]}

    @qasync.asyncSlot()
    async def _accept(self):
        try:
            motion_rules.apply_motion_function(self._mf, self.values())
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return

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

    def values(self) -> dict:
        """The fields as a plain dict (motion_rules.SDA_FIELDS keys), texts as typed."""
        out = {'cog': vectorTexts(self._ui.cog)}
        out.update({key: getattr(self._ui, attr).text() for key, attr in motion_rules.SDA_FIELDS.items()})
        return out

    @qasync.asyncSlot()
    async def _accept(self):
        """MOTION-D8a (SDA.C:72-84) and the number checks: motion_rules.apply_motion_function."""
        try:
            motion_rules.apply_motion_function(self._mf, self.values())
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return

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
        self._translationFile.setPlaceholderText('$FOAM_CASE/constant/6DoF.dat')
        self._translationColumns = QLineEdit(motionFunction.sixDoF.translationColumns, self)
        self._translationColumns.setPlaceholderText('0 1')
        self._rotationFile = QLineEdit(motionFunction.sixDoF.rotationFile, self)
        self._rotationFile.setPlaceholderText('$FOAM_CASE/constant/6DoF.dat')
        self._rotationColumns = QLineEdit(motionFunction.sixDoF.rotationColumns, self)
        self._rotationColumns.setPlaceholderText('0 2')

        self._cog.setObjectName('sixDoFCofG')
        self._translationFile.setObjectName('sixDoFTranslationFile')
        self._translationColumns.setObjectName('sixDoFTranslationColumns')
        self._rotationFile.setObjectName('sixDoFRotationFile')
        self._rotationColumns.setObjectName('sixDoFRotationColumns')

        # GG-484: import the table (constant/6DoF.dat in sloshingTank3D6DoF).
        # The text is kept with the project and written into constant/ under
        # the name the `file` entry references (six_dof_data_file.py).
        self._pendingImport = None  # (fileName, text) until OK
        self._importButton = QPushButton(self.tr('Import...'), self)
        self._importButton.setObjectName('sixDoFImportDataFile')
        self._importButton.setToolTip(self.tr(
            'Import the translation/rotation table. It is saved with the project and '
            'copied into constant/ when the case is written.'))
        self._importButton.clicked.connect(self._pickDataFile)

        # GW.6 dynmesh/08: Center of Gravity, then the Import... row above both tables (it fills both), then
        # one box per table pairing its data file with its columns (the v13 entry shape: file + columns).
        form.addRow(self.tr('Center of Gravity (m)'), self._cog)
        importRow = QWidget(self)
        importRow.setObjectName('sixDoFImportRow')
        importLayout = QHBoxLayout(importRow)
        importLayout.setContentsMargins(0, 0, 0, 0)
        importLayout.addWidget(self._importButton)
        importNote = QLabel(self.tr('Copies the picked file into constant/ and points both tables at it'), importRow)
        importNote.setObjectName('sixDoFImportNote')
        importNote.setWordWrap(True)
        importLayout.addWidget(importNote, 1)
        form.addRow(self.tr('Motion table'), importRow)
        for objectName, title, fileEdit, columnsEdit in (
                ('sixDoFTranslationGroup', self.tr('Translation table'), self._translationFile, self._translationColumns),
                ('sixDoFRotationGroup', self.tr('Rotation table'), self._rotationFile, self._rotationColumns)):
            box = QGroupBox(title, self)
            box.setObjectName(objectName)
            boxForm = QFormLayout(box)
            boxForm.addRow(self.tr('Data File'), fileEdit)
            boxForm.addRow(self.tr('Columns (time, value)'), columnsEdit)
            form.addRow(box)

        self._buttonBox = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        form.addRow(self._buttonBox)
        self._buttonBox.accepted.connect(self._accept)
        self._buttonBox.rejected.connect(self.reject)

    def values(self) -> dict:
        """The fields as a plain dict (motion_rules.FUNCTION_KEYS['sixDoFMotion']), texts as typed;
        import_file is the table picked with Import... (read at the pick, kept as _pendingImport)."""
        picked = self._pendingImport is not None and getattr(self, '_pendingPath', None)
        return {'cog': vectorTexts(self._cog), 'translation_file': self._translationFile.text(),
                'translation_columns': self._translationColumns.text(), 'rotation_file': self._rotationFile.text(),
                'rotation_columns': self._rotationColumns.text(),
                **({'import_file': self._pendingPath} if picked else {})}

    @qasync.asyncSlot()
    async def _accept(self):
        """MOTION-D8b and the import kept with the project: motion_rules.apply_motion_function."""
        values = self.values()
        values.pop('import_file', None)
        try:
            motion_rules.apply_motion_function(self._mf, values, self._pendingImport)
            self._pendingImport = None
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return

        EventBus().onConfigChanged.emit()

        self.accept()

    def _tableProblem(self):
        """MOTION-D8b: refuse a table entry sixDoFMotion cannot read (motion_rules.six_dof_table_problem)."""
        texts = {key: box.text() for key, box in (
            ('translation_file', self._translationFile), ('translation_columns', self._translationColumns),
            ('rotation_file', self._rotationFile), ('rotation_columns', self._rotationColumns))}
        problem = motion_rules.six_dof_table_problem(self._mf, texts, self._pendingImport)
        return problem[1] if problem else None

    @qasync.asyncSlot()
    async def _pickDataFile(self):
        path, _ = QFileDialog.getOpenFileName(
            self, self.tr('Import Six-DoF Motion Table'), '',
            self.tr('Data files (*.dat *.csv *.txt);;All files (*)'))
        if not path:
            return
        try:
            self.importDataFile(path)
        except (OSError, ValueError) as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))

    def importDataFile(self, path):
        """Read the picked table and point the `file` entries at the copy the
        case writer puts in constant/.  Stored with the project on OK."""
        from foamflow.openfoam.constant.six_dof_data_file import (
            caseFileName, caseFileReference, readDataFile, referencedConstantName)
        text = readDataFile(path)
        fileName = caseFileName(path)
        previous = self._translationFile.text().strip()
        self._pendingImport = (fileName, text)
        self._pendingPath = str(path)
        self._translationFile.setText(caseFileReference(fileName))
        # One file usually carries both tables (sloshingTank3D6DoF: columns
        # (0 1) and (0 2)), so an empty or same-file rotation entry follows.
        rotation = self._rotationFile.text().strip()
        if not rotation or rotation == previous or referencedConstantName(rotation) == fileName:
            self._rotationFile.setText(caseFileReference(fileName))

    def _storePendingImport(self):
        if self._pendingImport is None:
            return
        from foamflow.openfoam.constant.six_dof_data_file import storeImportedDataFile
        fileName, text = self._pendingImport
        storeImportedDataFile(self._mf, fileName, text)
        self._pendingImport = None


class SquareWaveDialog(QDialog):
    """Square-wave point-motion velocity: the v13 Function1 `square`
    (Function1/Square/Square.C:38-43), as incompressibleFluid/movingCone
    0/pointMotionUx uses it.  value(t) = level + amplitude while in the mark
    half of each period from `start`, level - amplitude in the space half."""

    def __init__(self, parent, motionFunction: MotionFunction):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Square Wave Velocity'))
        self._mf = motionFunction

        form = QFormLayout(self)
        self._amplitude = VectorWidget(self)
        self._amplitude.setObjectName('squareWaveAmplitude')
        self._amplitude.setVector(motionFunction.linearAmplitude)
        self._frequency = PFloatLineEdit('' if motionFunction.frequency is None else str(motionFunction.frequency))
        self._frequency.setObjectName('squareWaveFrequency')
        self._start = PFloatLineEdit(str(motionFunction.start))
        self._start.setObjectName('squareWaveStart')
        self._level = VectorWidget(self)
        self._level.setObjectName('squareWaveLevel')
        self._level.setVector(motionFunction.velocity)

        form.addRow(self.tr('Amplitude (m/s)'), self._amplitude)
        form.addRow(self.tr('Frequency (Hz)'), self._frequency)
        form.addRow(self.tr('Start (s)'), self._start)
        form.addRow(self.tr('Level (m/s)'), self._level)

        self._buttonBox = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        form.addRow(self._buttonBox)
        self._buttonBox.accepted.connect(self._accept)
        self._buttonBox.rejected.connect(self.reject)

    def values(self) -> dict:
        """The fields as a plain dict (motion_rules.FUNCTION_KEYS['squareWave'])."""
        return {'amplitude': vectorTexts(self._amplitude), 'frequency': self._frequency.text(),
                'start': self._start.text(), 'level': vectorTexts(self._level)}

    def _apply(self):
        """Validate and store; raises ValueError on a bad entry (motion_rules.apply_motion_function,
        the rule dynamic_mesh.motion_function.check uses)."""
        motion_rules.apply_motion_function(self._mf, self.values())

    @qasync.asyncSlot()
    async def _accept(self):
        try:
            self._apply()
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return

        EventBus().onConfigChanged.emit()

        self.accept()


class AxisRotationDialog(QDialog):
    """axisRotationMotion: rotation about `origin` at the vector rate `omega`
    [rad/s]; the rotation axis is the direction of omega
    (axisRotationMotion.C:100-101)."""

    def __init__(self, parent, motionFunction: MotionFunction):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Axis Rotation'))
        self._mf = motionFunction

        form = QFormLayout(self)
        self._origin = VectorWidget(self)
        self._origin.setObjectName('axisRotationOrigin')
        self._origin.setVector(motionFunction.origin)
        self._omega = VectorWidget(self)
        self._omega.setObjectName('axisRotationOmega')
        self._omega.setVector(motionFunction.axisOmega)
        form.addRow(self.tr('Origin (m)'), self._origin)
        form.addRow(self.tr('Angular Velocity Vector (rad/s)'), self._omega)

        self._buttonBox = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        form.addRow(self._buttonBox)
        self._buttonBox.accepted.connect(self._accept)
        self._buttonBox.rejected.connect(self.reject)

    def values(self) -> dict:
        return {'origin': vectorTexts(self._origin), 'omega': vectorTexts(self._omega)}

    @qasync.asyncSlot()
    async def _accept(self):
        """MOTION-D8c (axisRotationMotion.C:76-78, a zero omega has no axis): motion_rules.apply_motion_function."""
        try:
            motion_rules.apply_motion_function(self._mf, self.values())
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return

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
    MotionFunctionType.SQUARE_WAVE: SquareWaveDialog,
    MotionFunctionType.AXIS_ROTATION: AxisRotationDialog,
}


# ── D-DM3 item 2 (owner's answer to Q-RDM2-2, 2026-11-19) ──
# The OK no longer stores an imported table in the project: it holds it with the motion
# function (held_imports), which is a copy in the motion definition / point motion dialog
# and then in the page's draft. The page's Save sends it to dynamic_mesh.model.set, which
# stores it with the model, all or nothing; leaving without Save stores nothing. A table
# held from an earlier OK is the dialog's pending import when it opens again.
from foamflow.commands.dynamic_mesh import held_imports as _held_imports

_SixDoFMotionDialog_init_unheld = SixDoFMotionDialog.__init__


def _SixDoFMotionDialog_init(self, parent, motionFunction: MotionFunction):
    _SixDoFMotionDialog_init_unheld(self, parent, motionFunction)
    self._pendingImport = _held_imports.held(motionFunction)


@qasync.asyncSlot()
async def _SixDoFMotionDialog_accept(self):
    """MOTION-D8b (motion_rules.apply_motion_function, nothing stored); the import is held
    with the motion function until the page's Save."""
    values = self.values()
    values.pop('import_file', None)
    try:
        motion_rules.apply_motion_function(self._mf, values, self._pendingImport, keep_import=False)
    except ValueError as e:
        await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
        return
    if self._pendingImport is not None:
        _held_imports.hold(self._mf, self._pendingImport,
                           getattr(self, '_pendingPath', None) or _held_imports.held_path(self._mf))
    self._pendingImport = None

    EventBus().onConfigChanged.emit()

    self.accept()


SixDoFMotionDialog.__init__ = _SixDoFMotionDialog_init
SixDoFMotionDialog._acceptStoring = SixDoFMotionDialog._accept
SixDoFMotionDialog._accept = SixDoFMotionDialog._SixDoFMotionDialog_accept = _SixDoFMotionDialog_accept


# ------------------------------------------------- HO3 wave 3 lane W3A (plan part 3, G5; module tail)
# A solid-body rotation (a sliding mesh) is offered each rotating part of the .foammesh: a row with the
# parts and a button that fills the origin and axis (motion_function_dialogs:39-77). The speed is the
# person's. OK applies the fields through motion_rules as always; the offer writes nothing.
import logging as _w3aLogging  # noqa: E402 - module tail

_w3aLogger = _w3aLogging.getLogger(__name__)
_RotationDialog_init_noPartOffer = RotationDialog.__init__


def _RotationDialog_init(self, parent, motionFunction: MotionFunction):
    _RotationDialog_init_noPartOffer(self, parent, motionFunction)
    try:
        _addPartOffer(self)
    except Exception:  # noqa: BLE001 - the offer is optional; the dialog works without it
        _w3aLogger.warning('rotating-part offer not built', exc_info=True)


def _addPartOffer(self):
    from PySide6.QtWidgets import QComboBox, QWidget
    from foamflow.base.boundary import handoff_setup
    parts = handoff_setup.rotatingParts()
    self._partOffers = parts
    if not parts:
        return
    row = QWidget(self)
    row.setObjectName('rotationPartOffer')
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    combo = QComboBox(row)
    combo.setObjectName('rotationPartOfferPart')
    for p in parts:
        combo.addItem(p['label'])
    button = QPushButton(self.tr("Use part's origin and axis"), row)
    button.setObjectName('applyRotationPartOffer')
    button.setToolTip(self.tr('Fill the origin and axis from the rotating part of the FoamMesh file. '
                              'Enter the speed yourself; its sign about the axis gives the direction.'))
    button.clicked.connect(lambda: _applyPartOffer(self, combo.currentIndex()))
    layout.addWidget(combo, 1)
    layout.addWidget(button)
    self._ui.formLayout.insertRow(0, self.tr('Rotating Part'), row)
    self._ui.rotationPartOfferPart = combo
    self._ui.applyRotationPartOffer = button


def _applyPartOffer(self, index):
    parts = getattr(self, '_partOffers', None) or []
    if not 0 <= index < len(parts):
        return
    for widget, key in ((self._ui.origin, 'origin'), (self._ui.axis, 'axis')):
        for edit, value in zip((widget._x, widget._y, widget._z), parts[index][key]):
            edit.setText(value)


_RotationDialog_init.__wrapped__ = _RotationDialog_init_noPartOffer
RotationDialog.__init__ = _RotationDialog_init
