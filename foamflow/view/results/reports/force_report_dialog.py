#!/usr/bin/env python
# -*- coding: utf-8 -*-

from pathlib import Path
import uuid

import qasync

from PySide6.QtGui import QDoubleValidator
from PySide6.QtWidgets import QDialog

from foamflow.base.base import DirectionSpecificationMethod
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.reference_values_db import ReferenceValuesDB
from foamflow.openfoam import parallel
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.openfoam.function_objects.force_coeffs import foForceCoeffsReport
from foamflow.openfoam.function_objects.forces import foForcesReport
from foamflow.view.widgets.region_objects_selector import BoundariesSelector
from foamflow.view.results.reports.report_export import attachExportButtons
from foamflow.view.results.reports.report_definition_adapter import saveReportDefinitionOptions

from foamflow_core import utils
from foamflow_core.math import calculateDirectionsByRotation
from widgets.async_message_box import AsyncMessageBox

from .force_report_dialog_ui import Ui_ForceReportDialog


class ForceReportDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)

        self._ui = Ui_ForceReportDialog()
        self._ui.setupUi(self)

        self._rname = None
        self._boundaries = None
        self._lastRows = []

        self._db = CoreDBReader()

        self._ui.specificationMethod.addEnumItems({
            DirectionSpecificationMethod.DIRECT: self.tr('Direct'),
            DirectionSpecificationMethod.AOA_AOS: self.tr('AOA and AOS')
        })

        self._setupValidators()

        self._setBoundaries([])

        self._connectSignalsSlots()
        attachExportButtons(self, self._ui.horizontalLayout_2,
                            self.tr('Export Force Report'),
                            self._exportHeaders, self._exportRows)

        self._ui.specificationMethod.setCurrentData(DirectionSpecificationMethod.DIRECT)

    def _connectSignalsSlots(self):
        self._ui.specificationMethod.currentDataChanged.connect(self._specificationMethodChanged)
        self._ui.select.clicked.connect(self._selectBoundaries)
        self._ui.compute.clicked.connect(self._compute)
        self._ui.close.clicked.connect(self.close)

    def _setupValidators(self):
        self._ui.dragDirectionX.setValidator(QDoubleValidator())
        self._ui.dragDirectionY.setValidator(QDoubleValidator())
        self._ui.dragDirectionZ.setValidator(QDoubleValidator())

        self._ui.liftDirectionX.setValidator(QDoubleValidator())
        self._ui.liftDirectionY.setValidator(QDoubleValidator())
        self._ui.liftDirectionZ.setValidator(QDoubleValidator())

        self._ui.AoA.setValidator(QDoubleValidator(-90, 90, 1000))
        self._ui.AoS.setValidator(QDoubleValidator(-90., 90, 1000))
        self._addPitchAxisRow()  # W2-C (GFX-006 handoff): pitch axis row, defined at the end of the class
        self._ui.centerOfRotationX.setValidator(QDoubleValidator())
        self._ui.centerOfRotationY.setValidator(QDoubleValidator())
        self._ui.centerOfRotationZ.setValidator(QDoubleValidator())

    def _setBoundaries(self, boundaries):
        self._boundaries = boundaries

        self._ui.boundaries.clear()
        for bcid in boundaries:
            self._ui.boundaries.addItem(BoundaryDB.getBoundaryText(bcid))

    def _selectBoundaries(self):
        self._dialog = BoundariesSelector(self, self._boundaries)
        self._dialog.accepted.connect(self._boundariesChanged)
        self._dialog.open()

    def _boundariesChanged(self):
        self._rname = self._dialog.region()
        self._setBoundaries(self._dialog.selectedItems())

    def _specificationMethodChanged(self, method):
        if method == DirectionSpecificationMethod.DIRECT:
            self._ui.direction.setTitle(self.tr('Direction'))
            self._ui.angles.hide()
        else:
            self._ui.direction.setTitle(self.tr('Direction at AOA=0, AOS=0'))
            self._ui.angles.show()

    def _generateForces(self):
        boundaries = []

        for bcid in self._boundaries:
            boundaries.append(BoundaryDB.getBoundaryName(bcid))  # GFX-029/D-14: raw patch name, region via rname

        cofr = [float(self._ui.centerOfRotationX.text()),
                float(self._ui.centerOfRotationY.text()),
                float(self._ui.centerOfRotationZ.text())]

        db = CoreDBReader()  # Not "coredb" because Parsed data is required rather than raw USER PARAMETERS
        referencePressure = float(db.getValue(ReferenceValuesDB.REFERENCE_VALUES_XPATH + '/pressure'))
        operatingPressure = float(db.getValue(GeneralDB.OPERATING_CONDITIONS_XPATH + '/pressure'))
        pRef = forcesPRef(referencePressure, operatingPressure, self._rname)  # REP-01

        data = foForcesReport(boundaries, cofr, pRef, self._rname)

        return data

    def _exportHeaders(self):
        return ['section', 'quantity', 'x', 'y', 'z']

    def _exportRows(self):
        return list(self._lastRows)

    def _collectRows(self):
        return [
            ['coefficients', 'Cd', self._ui.drag.text(), '', ''],
            ['coefficients', 'Cl', self._ui.lift.text(), '', ''],
            ['coefficients', 'Cm', self._ui.moment.text(), '', ''],
            ['force', 'total', self._ui.total_force_x.text(),
             self._ui.total_force_y.text(), self._ui.total_force_z.text()],
            ['force', 'pressure', self._ui.pressure_force_x.text(),
             self._ui.pressure_force_y.text(), self._ui.pressure_force_z.text()],
            ['force', 'viscous', self._ui.viscous_force_x.text(),
             self._ui.viscous_force_y.text(), self._ui.viscous_force_z.text()],
            ['moment', 'total', self._ui.total_moment_x.text(),
             self._ui.total_moment_y.text(), self._ui.total_moment_z.text()],
            ['moment', 'pressure', self._ui.pressure_moment_x.text(),
             self._ui.pressure_moment_y.text(), self._ui.pressure_moment_z.text()],
            ['moment', 'viscous', self._ui.viscous_moment_x.text(),
             self._ui.viscous_moment_y.text(), self._ui.viscous_moment_z.text()],
        ]

    def _generateForceCoeffs(self):
        boundaries = []
        for bcid in self._boundaries:
            boundaries.append(BoundaryDB.getBoundaryName(bcid))

        db = CoreDBReader()  # Not "coredb" because Parsed data is required rather than raw USER PARAMETERS

        aRef = float(db.getValue(ReferenceValuesDB.REFERENCE_VALUES_XPATH + '/area'))
        lRef = float(db.getValue(ReferenceValuesDB.REFERENCE_VALUES_XPATH + '/length'))
        magUInf = float(db.getValue(ReferenceValuesDB.REFERENCE_VALUES_XPATH + '/velocity'))
        rhoInf = float(db.getValue(ReferenceValuesDB.REFERENCE_VALUES_XPATH + '/density'))
        dragDir = [float(self._ui.dragDirectionX.text()),
                   float(self._ui.dragDirectionY.text()),
                   float(self._ui.dragDirectionZ.text())]
        liftDir = [float(self._ui.liftDirectionX.text()),
                   float(self._ui.liftDirectionY.text()),
                   float(self._ui.liftDirectionZ.text())]
        cofr = [float(self._ui.centerOfRotationX.text()),
                float(self._ui.centerOfRotationY.text()),
                float(self._ui.centerOfRotationZ.text())]

        if self._ui.specificationMethod.currentData() == DirectionSpecificationMethod.AOA_AOS:
            dragDir, liftDir = calculateDirectionsByRotation(
                dragDir, liftDir,
                float(self._ui.AoA.text()),
                float(self._ui.AoS.text()))

        referencePressure = float(db.getValue(ReferenceValuesDB.REFERENCE_VALUES_XPATH + '/pressure'))
        operatingPressure = float(db.getValue(GeneralDB.OPERATING_CONDITIONS_XPATH + '/pressure'))
        pRef = forcesPRef(referencePressure, operatingPressure, self._rname)  # REP-01

        data = foForceCoeffsReport(boundaries, aRef, lRef, magUInf, rhoInf, dragDir, liftDir, cofr, pRef, self._rname,
                                   pitchAxis=self._pitchAxis(dragDir, liftDir))

        return data

    def applyReportDefinitionOptions(self, options: dict):
        self._rname = options.get('region') or self._rname
        boundaries = [str(item) for item in options.get('boundaries', '').split()
                      if item]
        if boundaries:
            self._setBoundaries(boundaries)
        widgets = {
            'centerX': self._ui.centerOfRotationX,
            'centerY': self._ui.centerOfRotationY,
            'centerZ': self._ui.centerOfRotationZ,
            'dragX': self._ui.dragDirectionX,
            'dragY': self._ui.dragDirectionY,
            'dragZ': self._ui.dragDirectionZ,
            'liftX': self._ui.liftDirectionX,
            'liftY': self._ui.liftDirectionY,
            'liftZ': self._ui.liftDirectionZ,
            'AoA': self._ui.AoA,
            'AoS': self._ui.AoS,
        }
        for key, widget in widgets.items():
            if key in options:
                widget.setText(str(options[key]))
        for key, widget in self._pitchAxisWidgets().items():
            if key in options:
                widget.setText(str(options[key]))
        method = options.get('specificationMethod')
        if method:
            try:
                self._ui.specificationMethod.setCurrentData(
                    DirectionSpecificationMethod(method))
            except Exception:
                pass

    def reportDefinitionOptions(self) -> dict:
        return {
            'region': self._rname or '',
            'boundaries': ' '.join(self._boundaries or []),
            'specificationMethod': self._ui.specificationMethod.currentData().value,
            'centerX': self._ui.centerOfRotationX.text(),
            'centerY': self._ui.centerOfRotationY.text(),
            'centerZ': self._ui.centerOfRotationZ.text(),
            'dragX': self._ui.dragDirectionX.text(),
            'dragY': self._ui.dragDirectionY.text(),
            'dragZ': self._ui.dragDirectionZ.text(),
            'liftX': self._ui.liftDirectionX.text(),
            'liftY': self._ui.liftDirectionY.text(),
            'liftZ': self._ui.liftDirectionZ.text(),
            'AoA': self._ui.AoA.text(),
            'AoS': self._ui.AoS.text(),
            **{key: widget.text() for key, widget in self._pitchAxisWidgets().items()},
        }

    # ------------------------------------------------------------------ W2-C
    # GFX-020/021/023/D-04/05/07/30.  The superseded slot this replaced was
    # removed in GFX-FU-020 (it passed _rname=None to postProcessingPath).
    @qasync.asyncSlot()
    async def _compute(self):
        saveReportDefinitionOptions(self)   # the one save per Compute (D-25)
        if not self._boundaries:
            await AsyncMessageBox().warning(self, self.tr('Warning'), self.tr('Select Boundaries'))
            return

        self._ui.compute.setEnabled(False)
        self._setResults({field: 'Calculating...' for field in FORCE_RESULT_FIELDS})
        self._lastRows = []

        name = f'delete_me_{uuid.uuid4().hex}'
        forceFoName = f'{name}_force'
        coeffsFoName = f'{name}_coeffs'
        caseRoot = Path(WorkflowAPIFacade.caseRoot())
        postPath = Path(WorkflowAPIFacade.instance().get_post_processing_path(self._rname or ''))
        try:
            functions = {forceFoName: self._generateForces(),
                         coeffsFoName: self._generateForceCoeffs()}
            result = await runStandalone(caseRoot, name, functions,
                                         parallel=parallel.getEnvironment(), time='latest')
            if not result.ok:
                raise ForceReportError(result.error or f'foamPostProcess exited with code {result.rc}')
            values = readForceReport(postPath / forceFoName, postPath / coeffsFoName)
        except Exception as exc:  # noqa: BLE001 -- every failure is shown, none as a zero
            logger.warning('force report failed: %s', exc)
            self._setResults({field: FAILED_TEXT for field in FORCE_RESULT_FIELDS})
            await AsyncMessageBox().warning(self, self.tr('Warning'),
                                            self.tr('Computing failed') + f'\n\n{_bounded(exc)}')
            return
        finally:
            for path in (postPath / forceFoName, postPath / coeffsFoName):
                utils.rmtree(path, ignore_errors=True)
            (caseRoot / f'log.{name}').unlink(missing_ok=True)
            self._ui.compute.setEnabled(True)

        self._setResults({key: str(value) for key, value in values.items()})
        self._lastRows = self._collectRows()

    def _setResults(self, texts: dict):
        for key, text in texts.items():
            getattr(self._ui, key).setText(text)

    def _addPitchAxisRow(self):
        """Pitch axis X/Y/Z beside drag and lift; empty = unit(drag x lift)."""
        from PySide6.QtWidgets import QLabel, QLineEdit
        self._ui.gridLayout.addWidget(QLabel(self.tr('Pitch Axis')), 3, 0)
        for column, axis in enumerate('XYZ', start=1):
            edit = QLineEdit(self)
            edit.setObjectName(f'pitchAxis{axis}')
            edit.setPlaceholderText(self.tr('auto'))
            edit.setValidator(QDoubleValidator())
            self._ui.gridLayout.addWidget(edit, 3, column)
            setattr(self, f'_pitchAxis{axis}', edit)

    def _pitchAxisWidgets(self) -> dict:
        return {f'pitch{axis}': getattr(self, f'_pitchAxis{axis}') for axis in 'XYZ'}

    def _pitchAxis(self, dragDir, liftDir):
        """The pitchAxis for foForceCoeffsReport (W1-A contract), or None for the default.

        `dragDir`/`liftDir` are the directions actually emitted (rotated in AOA/AOS
        mode).  An explicit axis is the axis at AOA=0, AOS=0: it must be normal to
        the unrotated drag and lift, and only its sense carries over to the rotated
        frame.  Anything else is refused instead of being silently replaced."""
        texts = [w.text().strip() for w in self._pitchAxisWidgets().values()]
        if not any(texts):
            return None
        try:
            axis = [float(t) for t in texts]
        except ValueError:
            raise ForceReportError(self.tr('Pitch axis needs three numbers, or none for drag x lift'))
        drag0 = [float(w.text()) for w in (self._ui.dragDirectionX, self._ui.dragDirectionY,
                                            self._ui.dragDirectionZ)]
        lift0 = [float(w.text()) for w in (self._ui.liftDirectionX, self._ui.liftDirectionY,
                                            self._ui.liftDirectionZ)]
        return pitchAxisFor(axis, drag0, lift0, dragDir, liftDir)


# --------------------------------------------------------------------------- #
# W2-C module helpers (end of file so the register's line pins above hold).
# --------------------------------------------------------------------------- #
import logging  # noqa: E402

from foamflow.openfoam.post_processing.post_file_reader import readFunctionObjectOutput  # noqa: E402
from foamflow.openfoam.post_processing.standalone import runStandalone  # noqa: E402

logger = logging.getLogger(__name__)

FAILED_TEXT = 'failed'

# The 21 result line edits, in the order of the dialog.
FORCE_RESULT_FIELDS = (
    'drag', 'lift', 'moment',
    'total_force_x', 'total_force_y', 'total_force_z',
    'pressure_force_x', 'pressure_force_y', 'pressure_force_z',
    'viscous_force_x', 'viscous_force_y', 'viscous_force_z',
    'total_moment_x', 'total_moment_y', 'total_moment_z',
    'pressure_moment_x', 'pressure_moment_y', 'pressure_moment_z',
    'viscous_moment_x', 'viscous_moment_y', 'viscous_moment_z',
)

_ERROR_LIMIT = 1500


class ForceReportError(RuntimeError):
    """The force report could not produce its values; the text says why."""


def _bounded(exc) -> str:
    text = str(exc).strip() or type(exc).__name__
    return text if len(text) <= _ERROR_LIMIT else text[:_ERROR_LIMIT] + ' ...'


def _lastRow(functionDir: Path, fileName: str):
    df = readFunctionObjectOutput(functionDir, fileName)
    if df.empty:
        raise ForceReportError(f'{Path(functionDir).name}/{fileName}: no output was written')
    return df.iloc[-1]


def _column(row, name: str, where: str) -> float:
    if name not in row.index:
        raise ForceReportError(f'{where}: column {name!r} missing (has {", ".join(map(str, row.index))})')
    return float(row[name])


def readForceReport(forceDir, coeffsDir) -> dict:
    """The 21 dialog values from v13 `forces.dat` and `forceCoeffs.dat` (latest row).

    v13 writes no total: total = pressure + viscous (+ porous when written).
    Raises ForceReportError for missing output or columns -- never a zero."""
    coeffs = _lastRow(Path(coeffsDir), 'forceCoeffs.dat')
    forces = _lastRow(Path(forceDir), 'forces.dat')
    values = {
        'drag': _column(coeffs, 'Cd', 'forceCoeffs.dat'),
        'lift': _column(coeffs, 'Cl', 'forceCoeffs.dat'),
        'moment': _column(coeffs, 'Cm', 'forceCoeffs.dat'),
    }
    for quantity, label in (('forces', 'force'), ('moments', 'moment')):
        for axis in 'xyz':
            pressure = _column(forces, f'{quantity}_pressure_{axis}', 'forces.dat')
            viscous = _column(forces, f'{quantity}_viscous_{axis}', 'forces.dat')
            porousName = f'{quantity}_porous_{axis}'
            porous = float(forces[porousName]) if porousName in forces.index else 0.0
            values[f'pressure_{label}_{axis}'] = pressure
            values[f'viscous_{label}_{axis}'] = viscous
            values[f'total_{label}_{axis}'] = pressure + viscous + porous
    return values


def pitchAxisFor(axis, drag0, lift0, dragDir, liftDir):
    """The emitted pitch axis for an explicit `axis` given at AOA=0, AOS=0.

    The axis is turned with the directions (force_coeffs.carryPitchAxis, the
    rule results_api._geometry.pitch_axis_for applies): normal to the plane it
    comes out as unit(dragDir x liftDir) with its sense; in or across the plane
    it is kept (DF-23 rework, owner 2026-12-09: v13 accepts an in-plane axis)."""
    from foamflow.openfoam.function_objects.force_coeffs import carryPitchAxis
    try:
        return carryPitchAxis(axis, drag0, lift0, dragDir, liftDir)
    except ValueError as e:
        raise ForceReportError(str(e)) from e


# W4 D-1 (S-OVR): Compute refuses while the solver runs on this case -- the
# rule results().reports.compute applies (results_api._base.refuse_if_solver_running).
from foamflow.view.results.reports.d1_guard import guardComputeSlot  # noqa: E402

guardComputeSlot(ForceReportDialog, '_compute', 'force report')

# REP-01: pRef carries the operating pressure only where p is absolute.
from foamflow.openfoam.function_objects.case_density import forcesPRef  # noqa: E402


# --------------------------------------------------------------------------- #
# P3 REP-18 (dialog half): QDoubleValidator leaves an out-of-range number
# (AoA 95 on -90..90, 1e400) as Intermediate, so it stayed in the box with no
# message and was computed.  Every numeric box now shows why its text is not
# usable (red border + tooltip) as it is typed, and Compute refuses with that
# message before anything runs.
# --------------------------------------------------------------------------- #
import math  # noqa: E402

_INVALID_STYLE = 'QLineEdit { border: 1px solid #d32f2f; }'


def numberProblem(text: str, name: str, bottom=None, top=None, optional=False):
    """Why `text` is not a usable number for `name`, or None."""
    text = (text or '').strip()
    if not text:
        return None if optional else f'{name} is required.'
    try:
        value = float(text)
    except ValueError:
        return f'{name}: "{text}" is not a number.'
    if not math.isfinite(value):
        return f'{name}: "{text}" is not a finite number.'
    if bottom is not None and value < bottom or top is not None and value > top:
        return f'{name} must be between {bottom:g} and {top:g} (got {value:g}).'
    return None


def _numericChecks(dialog):
    ui = dialog._ui
    checks = []
    for label, prefix in (('Drag direction', 'dragDirection'), ('Lift direction', 'liftDirection'),
                          ('Center of rotation', 'centerOfRotation')):
        for axis in 'XYZ':
            checks.append((getattr(ui, f'{prefix}{axis}'), f'{label} {axis}', None, None, False))
    checks.append((ui.AoA, 'Angle of attack', -90.0, 90.0, False))
    checks.append((ui.AoS, 'Angle of sideslip', -90.0, 90.0, False))
    for axis, edit in zip('XYZ', dialog._pitchAxisWidgets().values()):
        checks.append((edit, f'Pitch axis {axis}', None, None, True))
    return checks


def _showProblem(edit, problem):
    edit.setStyleSheet(_INVALID_STYLE if problem else '')
    edit.setToolTip(problem or '')


def _forceInputProblem(self):
    """The first numeric-input problem of the dialog (only the angles when AOA/AOS is used)."""
    aoa = self._ui.specificationMethod.currentData() == DirectionSpecificationMethod.AOA_AOS
    for edit, name, bottom, top, optional in _numericChecks(self):
        if edit in (self._ui.AoA, self._ui.AoS) and not aoa:
            continue
        problem = numberProblem(edit.text(), name, bottom, top, optional)
        if problem:
            return problem
    return None


_setupValidatorsPlain = ForceReportDialog._setupValidators


def _setupValidatorsWithFeedback(self):
    _setupValidatorsPlain(self)
    for edit, name, bottom, top, optional in _numericChecks(self):
        def check(_text=None, edit=edit, name=name, bottom=bottom, top=top, optional=optional):
            _showProblem(edit, numberProblem(edit.text(), name, bottom, top, optional))
        edit.textChanged.connect(check)


ForceReportDialog._setupValidators = _setupValidatorsWithFeedback
ForceReportDialog.inputProblem = _forceInputProblem

_computeUnchecked = getattr(ForceReportDialog._compute, '__wrapped__', ForceReportDialog._compute)


@qasync.asyncSlot()
async def _computeChecked(self, *_signalArgs):
    problem = self.inputProblem()
    if problem:
        await AsyncMessageBox().warning(self, self.tr('Input Error'), problem)
        return None
    return await _computeUnchecked(self)


_computeChecked.__name__ = '_compute'
setattr(_computeChecked, '_w4D1Guarded', True)
ForceReportDialog._compute = _computeChecked


# ---------------------------------------------------------------------------
# FF-0464 (step 4 S4, 2026-11-20): Compute runs the operation results.reports.compute
# while the command layer serves the FoamFlow window (one code path with the
# Quantities page and a script); the dialog's own body (the input check, the D-1
# guard, the standalone run) is kept as _computeLocal and runs only without it.
# The operation's Cd/Cl/Cm and its Fx..Mz rows (total, pressure, viscous) fill the
# 21 result boxes as readForceReport's values do.  The D-1 guard wraps the routed
# slot.  Appended at the end: the lines above are register-cited (FF-H712).
from foamflow.view.results.reports.surface_report_dialog import (  # noqa: E402
    computeThroughOperation, operationErrorText, reportCommandsServe)

_FORCE_ROW_KEYS = {'F': 'force', 'M': 'moment'}


def operationForceValues(result) -> dict:
    """The 21 dialog values from the operation's ReportResult (Cd, Cl, Cm and the
    x/y/z force and moment rows); ForceReportError when one is missing."""
    values = {}
    for label, key in (('Cd', 'drag'), ('Cl', 'lift'), ('Cm', 'moment')):
        row = next((r for r in result.prefix_rows or () if r and r[0] == label), None)
        if row is None:
            raise ForceReportError(f'the force report gave no {label}')
        values[key] = float(row[1])
    for row in result.rows or ():
        head = str(row[0]).split(' ')[0] if row else ''
        if len(head) == 2 and head[0] in _FORCE_ROW_KEYS and head[1] in 'xyz':
            label = _FORCE_ROW_KEYS[head[0]]
            for part, value in zip(('total', 'pressure', 'viscous'), row[1:4]):
                values[f'{part}_{label}_{head[1]}'] = float(value)
    missing = [f for f in FORCE_RESULT_FIELDS if f not in values]
    if missing:
        raise ForceReportError(f'the force report gave no {", ".join(missing)}')
    return values


_computeGuardedLocal = ForceReportDialog._compute
ForceReportDialog._computeLocal = _computeGuardedLocal.__wrapped__   # the input check, the D-1 guard, the own body


async def _computeThroughOperation(self):
    saveReportDefinitionOptions(self)   # the one save per Compute (D-25)
    if not self._boundaries:
        await AsyncMessageBox().warning(self, self.tr('Warning'), self.tr('Select Boundaries'))
        return
    self._ui.compute.setEnabled(False)
    self._setResults({field: 'Calculating...' for field in FORCE_RESULT_FIELDS})
    self._lastRows = []
    try:
        result = await computeThroughOperation('force', self.reportDefinitionOptions())
        values = operationForceValues(result)
    except Exception as exc:  # noqa: BLE001 -- every failure is shown, none as a zero
        logger.warning('force report failed: %s', exc)
        self._setResults({field: FAILED_TEXT for field in FORCE_RESULT_FIELDS})
        self._ui.compute.setEnabled(True)
        text = operationErrorText(exc) if not isinstance(exc, ForceReportError) else _bounded(exc)
        await AsyncMessageBox().warning(self, self.tr('Warning'), self.tr('Computing failed') + f'\n\n{text}')
        return
    self._ui.compute.setEnabled(True)
    self._setResults({key: str(value) for key, value in values.items()})
    self._lastRows = self._collectRows()


async def _computeRouted(self, *_signalArgs):
    if not reportCommandsServe():
        return await ForceReportDialog._computeLocal(self)
    problem = self.inputProblem()
    if problem:
        await AsyncMessageBox().warning(self, self.tr('Input Error'), problem)
        return None
    return await _computeThroughOperation(self)


_computeRouted.__name__ = '_compute'
_computeRouted.__wrapped__ = _computeGuardedLocal
ForceReportDialog._compute = qasync.asyncSlot()(_computeRouted)
guardComputeSlot(ForceReportDialog, '_compute', 'force report')


# GW.6 lane E (widget audit 2026-12-07, results/04, owner approved): the regrouped layout.
# Appended so no register-cited line moves (FF-H712); see report_regroup.py.
from foamflow.view.results.reports import report_regroup as _gw6Regroup  # noqa: E402

_gw6Regroup.install(ForceReportDialog)


# DF-23 extension (owner 2026-12-09): the report states the pitch axis it used. Blank Pitch Axis boxes mean
# drag x lift (OpenFOAM 13 has no default, forceCoeffs.C:167; the report writes the axis explicitly). A caption
# under the row says which axis Cm and the pitch moment are taken about, live, as the coefficient note states the
# reference values; the export carries it as a 'pitch axis' row. One text with the Quantities page
# (_quantity.pitchAxisStatement). Appended so no register-cited line moves (FF-H712).
from foamflow.services.results_api import _quantity as _qc  # noqa: E402

_addPitchAxisRowWithoutNote = ForceReportDialog._addPitchAxisRow


def _addPitchAxisRowWithNote(self):
    from PySide6.QtWidgets import QLabel
    _addPitchAxisRowWithoutNote(self)
    note = QLabel(self)
    note.setObjectName('pitchAxisNote')
    note.setWordWrap(True)
    note.setProperty('role', 'caption')
    self._ui.gridLayout.addWidget(note, 4, 0, 1, 4)
    self._pitchAxisNote = note
    ui = self._ui
    for edit in (ui.dragDirectionX, ui.dragDirectionY, ui.dragDirectionZ, ui.liftDirectionX, ui.liftDirectionY,
                 ui.liftDirectionZ, ui.AoA, ui.AoS, *self._pitchAxisWidgets().values()):
        edit.textChanged.connect(lambda _text, dialog=self: _showPitchAxisUsed(dialog))
    ui.specificationMethod.currentDataChanged.connect(lambda _method, dialog=self: _showPitchAxisUsed(dialog))
    _showPitchAxisUsed(self)


def _pitchAxisOptions(self) -> dict:
    ui = self._ui
    method = ui.specificationMethod.currentData()
    options = {k: w.text() for k, w in (('dragX', ui.dragDirectionX), ('dragY', ui.dragDirectionY),
                                        ('dragZ', ui.dragDirectionZ), ('liftX', ui.liftDirectionX),
                                        ('liftY', ui.liftDirectionY), ('liftZ', ui.liftDirectionZ),
                                        ('AoA', ui.AoA), ('AoS', ui.AoS))}
    options.update({k: w.text() for k, w in self._pitchAxisWidgets().items()})
    options['specificationMethod'] = method.value if method is not None else 'direct'
    return options


def _showPitchAxisUsed(self):
    note = getattr(self, '_pitchAxisNote', None)
    if note is not None:
        note.setText(self.tr(_qc.pitchAxisStatement(_pitchAxisOptions(self))))


_addPitchAxisRowWithNote.__wrapped__ = _addPitchAxisRowWithoutNote
ForceReportDialog._addPitchAxisRow = _addPitchAxisRowWithNote

_collectRowsWithoutPitchAxis = ForceReportDialog._collectRows


def _collectRowsWithPitchAxis(self):
    rows = _collectRowsWithoutPitchAxis(self)
    try:
        axis, how = _qc.pitchAxisUsed(_pitchAxisOptions(self))
    except ValueError:
        return rows
    how = 'drag x lift' if how.startswith('drag x lift') else 'entered, turned with AoA / AoS' \
        if 'turned' in how else 'as entered'
    return rows + [['pitch axis', how] + [_qc.fmt(float(c), 6) for c in axis]]


_collectRowsWithPitchAxis.__wrapped__ = _collectRowsWithoutPitchAxis
ForceReportDialog._collectRows = _collectRowsWithPitchAxis
