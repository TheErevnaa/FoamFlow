#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging
from enum import Enum, auto

from foamflow.commands import session

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QLabel, QWidget

import qasync

from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb import coredb
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.libdb import dbErrorToMessage
from foamflow.coredb.models_db import ModelsDB, MultiphaseModel
from foamflow.coredb.project import Project
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.run_calculation_db import TimeSteppingMethod, DataWriteFormat, RunCalculationDB, getTimeControl
from foamflow.view.widgets.content_page import ContentPage
from widgets.async_message_box import AsyncMessageBox

logger = logging.getLogger(__name__)
from .run_conditions_page_ui import Ui_RunConditionsPage


class TimeCondition(Enum):
    TIME_STEPPING_METHOD = 0
    TIME_STEP_SIZE = auto()
    MAX_COURANT_NUMBER = auto()
    MAX_COURANT_NUMBER_VOF = auto()
    END_TIME = auto()


class RunConditionsPage(ContentPage):
    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_RunConditionsPage()
        self._ui.setupUi(self)

        self._ui.timeSteppingMethod.addItem(self.tr('Fixed'), TimeSteppingMethod.FIXED)
        self._ui.timeSteppingMethod.addItem(self.tr('Adaptive'), TimeSteppingMethod.ADAPTIVE)

        # Binary is intentionally not offered: control_dict.py forces writeFormat
        # ascii so the GUI's PyFoam re-read of result fields never hits an
        # unparseable binary file. Exposing a Binary choice the backend ignores
        # is misleading. (Stored 'binary' from old projects is tolerated in _load.)
        self._ui.dataWriteFormat.addItem(self.tr('ASCII'), DataWriteFormat.ASCII); self._ui.dataWriteFormat.setVisible(False); self._ui.label_8.setVisible(False)  # FA-RG-14: one choice, nothing to decide

        self._xpath = RunCalculationDB.RUN_CALCULATION_XPATH + '/runConditions'

        # Local time stepping: the two coefficients that go with Max Time Step
        # Size, added as rows in the same iteration-conditions form so all three
        # LTS controls sit together. Both were literals in the writer at 0.5,
        # while the nine v13 localEuler tutorials use 0.025, 0.05, 0.1, 0.5 or 1
        # for the smoothing coefficient — so an LTS case could not state the rate
        # at which its local time step is allowed to develop.
        from PySide6.QtWidgets import QLineEdit
        self._rDeltaTSmoothingCoeff = QLineEdit(self)
        self._rDeltaTSmoothingCoeff.setObjectName('rDeltaTSmoothingCoeff')
        self._rDeltaTSmoothingCoeff.setToolTip(self.tr(
            'Smooths the local 1/dt field between neighbouring cells. Lower '
            'values smooth more.'))
        self._rDeltaTDampingCoeff = QLineEdit(self)
        self._rDeltaTDampingCoeff.setObjectName('rDeltaTDampingCoeff')
        self._rDeltaTDampingCoeff.setToolTip(self.tr(
            'Limits how fast the local time step may grow between iterations. '
            '1 applies no damping.'))
        # The other two LTS limiters, on how far the temperature and the mass
        # fractions may move in one pseudo-step. Written by the reacting LTS
        # tutorials (counterFlowFlame2DLTS, DLR_A_LTS, verticalChannelLTS) and
        # previously unavailable anywhere in the GUI.
        self._alphaTemp = QLineEdit(self)
        self._alphaTemp.setObjectName('alphaTemp')
        self._alphaTemp.setToolTip(self.tr(
            'Caps the temperature change per pseudo-step. Leave empty to write '
            'no key and let OpenFOAM apply no limit.'))
        self._alphaY = QLineEdit(self)
        self._alphaY.setObjectName('alphaY')
        self._alphaY.setToolTip(self.tr(
            'Caps the mass-fraction change per pseudo-step. Leave empty to '
            'write no key.'))
        # GG-171: alphaY needs PIMPLE.Yref (multicomponentFluid setRDeltaT.C:90-96).
        self._yref = QLineEdit(self)
        self._yref.setObjectName('Yref')
        self._yref.setPlaceholderText('O2 0.1 CH4 0.1')
        self._yref.setToolTip(self.tr(
            'Reference mass fractions for the LTS mass-fraction limiter (PIMPLE Yref), '
            'as species/value pairs. OpenFOAM needs them whenever the limiter is set.'))
        self._ui.iterationConditionsLayout.addRow(
            self.tr('LTS Smoothing Coefficient'), self._rDeltaTSmoothingCoeff)
        self._ui.iterationConditionsLayout.addRow(
            self.tr('LTS Damping Coefficient'), self._rDeltaTDampingCoeff)
        self._ui.iterationConditionsLayout.addRow(
            self.tr('LTS Temperature Limiter'), self._alphaTemp)
        self._ui.iterationConditionsLayout.addRow(
            self.tr('LTS Mass-Fraction Limiter'), self._alphaY)
        self._ui.iterationConditionsLayout.addRow(
            self.tr('LTS Reference Mass Fractions'), self._yref)

        # B9-01 parallel group removed (2026-06-10): it wrote to CoreDB
        # runCalculation/parallel/* which nothing in the launch path reads.
        # Parallel settings are configured via the toolbar/menu Parallel
        # Environment dialog (Project.np/pType/hostfile) — the single source
        # of truth used by launchSolver and decomposeParDict.
        # Local serial/MPI settings intentionally live in the Parallel
        # Environment dialog and project-local settings. The CoreDB subtree
        # runCalculation/parallel was removed from the schema (OWNERQ5 B).

        # v46: generic user-time (controlDict time-control) selector. Real time is
        # the default; Engine time expresses the run in crank-angle degrees driven
        # by an engine speed (rpm). Orthogonal to dynamic mesh — shown for any case.
        from PySide6.QtWidgets import QComboBox, QLineEdit, QLabel
        self._userTimeCombo = QComboBox()
        self._userTimeCombo.setObjectName('userTimeType')
        self._userTimeCombo.addItem(self.tr('Real (seconds)'), 'real')
        self._userTimeCombo.addItem(self.tr('Engine (crank angle)'), 'engine')
        self._engineOmegaEdit = QLineEdit('1000')
        self._engineOmegaEdit.setObjectName('engineOmega')
        self._engineOmegaLabel = QLabel(self.tr('Engine speed [rpm]:'))
        self._ui.iterationConditionsLayout.addRow(self.tr('Time Control:'), self._userTimeCombo)
        self._ui.iterationConditionsLayout.addRow(self._engineOmegaLabel, self._engineOmegaEdit)
        self._userTimeCombo.currentIndexChanged.connect(self._userTimeChanged)

        # Absolute simulation start time (controlDict startFrom/startTime and
        # the initial-field time directory); engine cases start at a negative
        # crank angle (e.g. -180).
        self._startTimeEdit = QLineEdit('0')
        self._startTimeEdit.setObjectName('startTime')
        self._ui.iterationConditionsLayout.addRow(self.tr('Start Time:'), self._startTimeEdit)

        # GAP-V01-7/8/9/10/11/12/14: the other controlDict time controls
        # (OpenFOAM 13 Time.C:101-131 startFrom, :39-44 stopAt, :46-55 writeControl,
        # TimeIO.C:87-99 timeFormat). The defaults write what the page always wrote.
        from PySide6.QtWidgets import QComboBox
        self._startFromCombo = QComboBox()
        self._startFromCombo.setObjectName('startFrom')
        self._startFromCombo.addItem(self.tr('Start Time'), 'startTime')
        self._startFromCombo.addItem(self.tr('First Time Directory'), 'firstTime')
        self._startFromCombo.addItem(self.tr('Latest Time Directory'), 'latestTime')
        self._stopAtCombo = QComboBox()
        self._stopAtCombo.setObjectName('stopAt')
        self._stopAtCombo.addItem(self.tr('End Time'), 'endTime')
        self._stopAtCombo.addItem(self.tr('Next Write Time'), 'nextWrite')
        self._writeControlCombo = QComboBox()
        self._writeControlCombo.setObjectName('writeControl')
        self._writeControlCombo.addItem(self.tr('Automatic (by time stepping)'), 'auto')
        self._writeControlCombo.addItem(self.tr('Every N Time Steps'), 'timeStep')
        self._writeControlCombo.addItem(self.tr('Every Simulated Time Interval'), 'runTime')
        self._writeControlCombo.addItem(self.tr('Every Wall-Clock Interval'), 'clockTime')
        self._writeControlCombo.addItem(self.tr('Every CPU-Time Interval'), 'cpuTime')
        self._writeIntervalEdit = QLineEdit()
        self._writeIntervalEdit.setObjectName('writeInterval')
        self._writeIntervalLabel = QLabel(self.tr('Write Interval:'))
        self._timeFormatCombo = QComboBox()
        self._timeFormatCombo.setObjectName('timeFormat')
        self._timeFormatCombo.addItem(self.tr('General'), 'general')
        self._timeFormatCombo.addItem(self.tr('Fixed'), 'fixed')
        self._timeFormatCombo.addItem(self.tr('Scientific'), 'scientific')
        _l = self._ui.iterationConditionsLayout
        _l.addRow(self.tr('Start From:'), self._startFromCombo)
        _l.addRow(self.tr('Stop At:'), self._stopAtCombo)
        _l.addRow(self.tr('Write Control:'), self._writeControlCombo)
        _l.addRow(self._writeIntervalLabel, self._writeIntervalEdit)
        _l.addRow(self.tr('Time Directory Format:'), self._timeFormatCombo)
        self._startFromCombo.currentIndexChanged.connect(self._timeControlChanged)
        self._writeControlCombo.currentIndexChanged.connect(self._timeControlChanged)

        self._fit420()
        self._connectSignalsSlots()
        self._updateEnabled()
        self._userTimeChanged()
        self._timeControlChanged()

    def _fit420(self):
        """UI2 PKG-01/02: fit the fixed 420 px panel with one scroll bar, and give
        every value field of the page one left edge (UI-F-006)."""
        from PySide6.QtWidgets import QFormLayout
        from foamflow.view.solution.panel_fit import fitPanel, inlineScrollArea
        inlineScrollArea(self._ui)
        fitPanel(self, self._ui)
        ui = self._ui
        for layout in (ui.iterationConditionsLayout, ui.formLayout, ui.formLayout_9, ui.formLayout_2):
            layout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        for holder in self._labelColumns():
            for label in holder.findChildren(QLabel):
                label.setWordWrap(True)
                label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self._alignFieldEdges()

    # The label column of the top group. A nested group's column is this less
    # the indent its frames and layout margins add (UI-F-006).
    _FIELD_EDGE = 173

    def _labelColumns(self):
        ui = self._ui
        return (ui.iterationConditions, ui.widget, ui.retainOnlyTheMostRecentFiles,
                ui.steadyReportInterval, ui.transientReportInterval)

    def _alignFieldEdges(self):
        """Put every value field of the page on one left edge.

        The groups sit at different depths, and each depth indents by the frame
        the STYLE gives a QGroupBox plus the layout margins, so the indent is
        measured here instead of being written as pixels. Fixed widths
        calibrated on Fusion (3 px group frames) left the nested fields 4 px
        off the top group's under the native Windows 11 style (1 px frames).
        """
        ui = getattr(self, '_ui', None)
        if ui is None:
            return
        outer = ui.groupBox
        for holder in self._labelColumns():
            indent, w = 0, holder
            while w is not None and w is not outer:
                w.ensurePolished()
                layout = w.layout()
                indent += w.contentsMargins().left() + (layout.contentsMargins().left() if layout else 0)
                w = w.parentWidget()
            for label in holder.findChildren(QLabel):
                label.setFixedWidth(self._FIELD_EDGE - indent)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.StyleChange, QEvent.Type.FontChange):
            self._alignFieldEdges()

    @staticmethod
    def _ltsOn() -> bool:
        """FA-A07-1: v13 switches local time stepping on from the ddt word alone
        (localEulerDdt.C:37-42), and the writer emits the LTS controls exactly
        then, whatever the time stepping method."""
        try:
            from foamflow.openfoam.system.writers.fv_solution_writers import _effective_ddt_default
            return _effective_ddt_default(coredb.CoreDB()) == 'localEuler'
        except Exception:  # noqa: BLE001 - nothing readable: no LTS rows
            return False

    def _setLtsRowsVisible(self, visible: bool):
        """Show the two LTS coefficients with the Max Time Step Size row.

        They configure the same local-time-stepping scheme, so they appear and
        disappear together rather than lingering on a fixed-step run that never
        reads them.
        """
        layout = self._ui.iterationConditionsLayout
        for edit in (self._rDeltaTSmoothingCoeff, self._rDeltaTDampingCoeff,
                     self._alphaTemp, self._alphaY, self._yref):
            layout.setRowVisible(edit, visible)

    def _timeControlChanged(self, *_):
        layout = self._ui.iterationConditionsLayout
        layout.setRowVisible(self._startTimeEdit, self._startFromCombo.currentData() == 'startTime')
        control = self._writeControlCombo.currentData()
        layout.setRowVisible(self._writeIntervalEdit, control in ('timeStep', 'clockTime', 'cpuTime'))
        self._writeIntervalLabel.setText({
            'timeStep': self.tr('Write Interval [time steps]:'),
            'clockTime': self.tr('Write Interval [wall-clock s]:'),
            'cpuTime': self.tr('Write Interval [CPU s]:'),
        }.get(control, self.tr('Write Interval:')))

    def _userTimeChanged(self, *_):
        is_engine = self._userTimeCombo.currentData() == 'engine'
        self._engineOmegaEdit.setVisible(is_engine)
        self._engineOmegaLabel.setVisible(is_engine)

    @qasync.asyncSlot()
    async def save(self):
        said = {}  # the page's words (translated) for the refusals made before anything is written
        yref = self._yref.text().strip()
        from foamflow.commands.run_conditions import rules
        said.setdefault(rules.YREF_REFUSED, self.tr(
                'LTS Reference Mass Fractions: enter species/value pairs, e.g. "O2 0.1 CH4 0.1".'))
        said.setdefault(rules.STEPS_REFUSED, self.tr(
                'Write Interval: enter a whole number of time steps, at least 1.'))
        said.setdefault(rules.SECONDS_REFUSED, self.tr(
                'Write Interval: enter a positive number of seconds.'))

        ui = self._ui
        # one save is run_conditions.settings.set (foamflow/commands/run_conditions):
        # what a transient or a steady case writes, and the refusals, are its rule
        settings = {
            'time_stepping_method': ui.timeSteppingMethod.currentData().value,
            'time_step_size': ui.timeStepSize.text(),
            'end_time': ui.endTime.text(),
            'report_interval_seconds': ui.reportIntervalSeconds.text(),
            'number_of_iterations': ui.numberOfIterations.text(),
            'report_interval_steps': ui.reportIntervalIterationSteps.text(),
            'max_courant_number': ui.maxCourantNumber.text(),
            'max_courant_number_vof': ui.maxCourantNumberForVoF.text(),
            'max_delta_t': ui.maxDeltaT.text(),
            'lts_smoothing_coeff': self._rDeltaTSmoothingCoeff.text(),
            'lts_damping_coeff': self._rDeltaTDampingCoeff.text(),
            'lts_alpha_temp': self._alphaTemp.text(),
            'lts_alpha_y': self._alphaY.text(),
            'yref': yref,

            'retain_only_most_recent_files': ui.retainOnlyTheMostRecentFiles.isChecked(),
            'maximum_number_of_data_files': ui.maximumNumberODataFiles.text(),
            'data_write_format': ui.dataWriteFormat.currentData().value,
            'data_write_precision': ui.dataWritePrecision.text(),
            'time_precision': ui.timePrecision.text(),
            'user_time_type': self._userTimeCombo.currentData(),
            'engine_omega': self._engineOmegaEdit.text(),
            'start_time': self._startTimeEdit.text(),
            'start_from': self._startFromCombo.currentData(),
            'stop_at': self._stopAtCombo.currentData(),
            'write_control': self._writeControlCombo.currentData(),
            'write_interval': self._writeIntervalEdit.text(),
            'time_format': self._timeFormatCombo.currentData(),
        }
        from foamflow.commands.errors import CommandError
        try:
            session().call('run_conditions.settings.set', {'settings': settings, 'labels': self._labels()})
        except CommandError as exc:
            await AsyncMessageBox().information(self, self.tr('Input Error'), refusalText(exc, said))
            return False
        return True

    def _labels(self) -> dict:
        """The words a store refusal names each value by (the page's, translated)."""
        return {
            'time_step_size': self.tr('Time Step Size'),
            'end_time': self.tr('End Time'),
            'report_interval_seconds': self.tr('Report Interval Seconds'),
            'number_of_iterations': self.tr('Number of Iteration'),
            'report_interval_steps': self.tr('Report Interval Interation Steps'),
            'max_courant_number': self.tr('Courant Number'),
            'max_courant_number_vof': self.tr('Courant Number For VoF'),
            'max_delta_t': self.tr('Max Time Step Size'),
            'lts_smoothing_coeff': self.tr('LTS Coefficient'),
            'lts_damping_coeff': self.tr('LTS Coefficient'),
            'lts_alpha_temp': self.tr('LTS Coefficient'),
            'lts_alpha_y': self.tr('LTS Coefficient'),
            'maximum_number_of_data_files': self.tr('Maximum Number of Data Files'),
            'data_write_format': self.tr('Data Write Format'),
            'data_write_precision': self.tr('Data Write Precision'),
            'time_precision': self.tr('Time Precision'),
        }

    def showEvent(self, ev):
        if not ev.spontaneous():
            self._load()

        return super().showEvent(ev)

    def _connectSignalsSlots(self):
        Project.instance().solverStatusChanged.connect(self._updateEnabled)

        self._ui.timeSteppingMethod.currentIndexChanged.connect(self._timeSteppingMethodChanged)

    def _load(self):
        db = coredb.CoreDB()

        # v46: generic user-time (controlDict time-control)
        ut_idx = self._userTimeCombo.findData(RunCalculationDB.getUserTimeType(db))
        if ut_idx >= 0:
            self._userTimeCombo.setCurrentIndex(ut_idx)
        self._engineOmegaEdit.setText(str(RunCalculationDB.getEngineOmega(db)).split('[')[0].strip())
        self._startTimeEdit.setText(RunCalculationDB.getStartTime(db))
        _tc = getTimeControl(db)
        for _combo, _key in ((self._startFromCombo, 'startFrom'), (self._stopAtCombo, 'stopAt'),
                             (self._writeControlCombo, 'writeControl'), (self._timeFormatCombo, 'timeFormat')):
            _combo.setCurrentIndex(max(_combo.findData(_tc[_key]), 0))
        self._writeIntervalEdit.setText(_tc['writeInterval'])
        self._timeControlChanged()
        self._userTimeChanged()

        isTimeTransient = GeneralDB.isTimeTransient()
        if isTimeTransient:
            method = TimeSteppingMethod(db.getValue(self._xpath + '/timeSteppingMethod'))

            index = self._ui.timeSteppingMethod.findData(method)
            self._ui.timeSteppingMethod.setCurrentIndex(index)

            self._ui.iterationConditionsLayout.setRowVisible(self._ui.numberOfIterations, False)
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.timeSteppingMethod, True)
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.endTime, True)
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.maxDi, False)  # FA-RG-8

            self._updateVisibleStateOfIterationConditionsLayout(method)

            self._ui.steadyReportInterval.setVisible(False)
            self._ui.transientReportInterval.setVisible(True)
        else:
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.numberOfIterations, True)
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.timeSteppingMethod, False)
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.timeStepSize, False)
            self._ui.iterationConditionsLayout.setRowVisible(
                self._ui.maxCourantNumber,
                ModelsDB.anyVoFSolverRegion())
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.maxDi, False)
            self._ui.iterationConditionsLayout.setRowVisible(
                self._ui.maxCourantNumberForVoF,
                ModelsDB.anyVoFSolverRegion())
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.maxDeltaT, self._ltsOn())  # O1: written under LTS
            self._setLtsRowsVisible(self._ltsOn())  # FA-A07-1
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.endTime, False)
            self._ui.steadyReportInterval.setVisible(True)
            self._ui.transientReportInterval.setVisible(False)

        self._ui.numberOfIterations.setText(db.getValue(self._xpath + '/numberOfIterations'))
        self._ui.maxCourantNumber.setText(db.getValue(self._xpath + '/maxCourantNumber'))
        self._ui.maxCourantNumberForVoF.setText(db.getValue(self._xpath + '/VoFMaxCourantNumber'))
        # FA-RG-8: maxDiffusionNumber is no longer stored
        self._ui.maxDeltaT.setText(db.getValue(self._xpath + '/maxDeltaT'))
        # Empty fallbacks for the two limiters: a blank field means "write no
        # key", which is what every tutorial that does not limit them wants.
        for _leaf, _edit, _fallback in (
                ('rDeltaTSmoothingCoeff', self._rDeltaTSmoothingCoeff, ''),
                ('rDeltaTDampingCoeff', self._rDeltaTDampingCoeff, ''),
                ('alphaTemp', self._alphaTemp, ''),
                ('alphaY', self._alphaY, ''),
                ('Yref', self._yref, '')):
            try:
                _edit.setText(db.getValue(self._xpath + '/' + _leaf) or _fallback)
            except LookupError:
                _edit.setText(_fallback)
        self._ui.timeStepSize.setText(db.getValue(self._xpath + '/timeStepSize'))
        self._ui.endTime.setText(db.getValue(self._xpath + '/endTime'))

        self._ui.reportIntervalIterationSteps.setText(
            db.getValue(self._xpath + '/reportIntervalSteps'))
        self._ui.reportIntervalSeconds.setText(db.getValue(self._xpath + '/reportIntervalSeconds'))
        self._ui.retainOnlyTheMostRecentFiles.setChecked(
            db.getValue(self._xpath + '/retainOnlyTheMostRecentFiles') == 'true')
        self._ui.maximumNumberODataFiles.setText(db.getValue(self._xpath + '/maximumNumberOfDataFiles'))
        writeFormatIndex = self._ui.dataWriteFormat.findData(
            DataWriteFormat(db.getValue(self._xpath + '/dataWriteFormat')))
        if writeFormatIndex < 0:
            # Old project stored 'binary', which is no longer offered; show ASCII.
            writeFormatIndex = self._ui.dataWriteFormat.findData(DataWriteFormat.ASCII)
        self._ui.dataWriteFormat.setCurrentIndex(writeFormatIndex)
        self._ui.dataWritePrecision.setText(db.getValue(self._xpath + '/dataWritePrecision'))
        self._ui.timePrecision.setText(db.getValue(self._xpath + '/timePrecision'))

    def _updateEnabled(self):
        self.setEnabled(not WorkflowAPIFacade.instance().is_batch_running())

    def _timeSteppingMethodChanged(self, index):
        if not GeneralDB.isTimeTransient():
            return

        method = self._ui.timeSteppingMethod.itemData(index)
        self._updateVisibleStateOfIterationConditionsLayout(method)

    def _updateVisibleStateOfIterationConditionsLayout(self, method: TimeSteppingMethod):
        if method == TimeSteppingMethod.FIXED:
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.timeStepSize, True)
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.maxCourantNumber, False)
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.maxCourantNumberForVoF, False)
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.maxDi, False)
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.maxDeltaT, False)
            self._setLtsRowsVisible(self._ltsOn())  # FA-A07-1


        elif method == TimeSteppingMethod.ADAPTIVE:
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.timeStepSize, True)
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.maxCourantNumber, True)
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.maxDeltaT, True)
            self._setLtsRowsVisible(self._ltsOn())  # FA-A07-1
            self._ui.iterationConditionsLayout.setRowVisible(
                self._ui.maxCourantNumberForVoF, ModelsDB.anyVoFSolverRegion())
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.maxDi, False)  # FA-RG-8


def refusalText(exc, said: dict) -> str:
    """What the page shows for a refused save: a refusal made before anything
    is written in the page's words (said), a store refusal in the store's
    (dbErrorToMessage), else the command's own message."""
    errors = getattr(exc, 'errors', None) or []
    if not errors:
        return exc.message
    first = errors[0]
    if first.cause is not None:
        return dbErrorToMessage(first.cause)
    return said.get(first['message'], first['message'])


# FF-0343: the two labels a store refusal names the iteration count and the report
# interval by, spelt as the rules spell them (commands/run_conditions/rules.KEYS).
# _labels keeps its place (line cited by the register); this wrapper corrects them.
_labelsMisspelt = RunConditionsPage._labels


def _labelsSpelt(self) -> dict:
    out = _labelsMisspelt(self)
    out['number_of_iterations'] = self.tr('Number of Iterations')
    out['report_interval_steps'] = self.tr('Report Interval (Iteration Steps)')
    return out


_labelsSpelt.__wrapped__ = _labelsMisspelt
RunConditionsPage._labels = _labelsSpelt


# --------------------------------------------------------------------------------------------------------------
# GW.6 lane A (widget decision pages_solution/04_run_conditions, owner yes 2026-12-07; appended so no cited line
# moves). Four groups in workflow order instead of one box that repeats the page title:
#   Time Control   (time control / engine speed first, then iterations or the transient rows, then the LTS rows)
#   Start and Stop (start from, start time, stop at)
#   Data Writing   (write control, its matching interval row, the save interval, retain the most recent files)
#   Output Format  (collapsed: time directory format, data write format, the two precisions)
# Every widget, objectName and the save are unchanged: rows are moved, not rebuilt. The rows keep their
# visibility rules; `_ui.iterationConditionsLayout` routes setRowVisible / isRowVisible to the form that now
# holds the row, so the load and the time-stepping rules work as before. Labels lose their trailing colons.
class _FormRouter:
    """The page's iterationConditionsLayout, spread over several forms: a row call goes to the form that holds
    the field; anything else goes to the original form."""

    def __init__(self, forms):
        self._forms = forms

    def _formOf(self, field):
        for form in self._forms:
            if form.indexOf(field) >= 0:
                return form
        return self._forms[0]

    def setRowVisible(self, field, visible):
        if isinstance(field, int):
            return self._forms[0].setRowVisible(field, visible)
        return self._formOf(field).setRowVisible(field, visible)

    def isRowVisible(self, field):
        if isinstance(field, int):
            return self._forms[0].isRowVisible(field)
        return self._formOf(field).isRowVisible(field)

    def labelForField(self, field):
        return self._formOf(field).labelForField(field)

    def forms(self):
        return list(self._forms)

    def __getattr__(self, name):
        return getattr(self._forms[0], name)


def _noColon(text: str) -> str:
    return text[:-1].rstrip() if text.endswith(':') else text


_DATA_WRITE_PRECISION_TIP = (
    'Significant figures of the written field values (controlDict writePrecision). OpenFOAM v13 writes 6 when '
    'the keyword is absent (etc/controlDict:34), and 6 is the default here. A compressible or low-Mach case that '
    'restarts from written fields near 101325 Pa keeps only about 1 Pa of pressure resolution at 6 figures; such '
    'a case may want 8 to 12.')


def _regroupGW6(self):
    from PySide6.QtWidgets import QFormLayout, QGroupBox, QVBoxLayout, QWidget
    from foamflow.view.widgets.collapsible_group import CollapsibleGroup
    ui = self._ui
    real = ui.iterationConditionsLayout
    outer = ui.verticalLayout

    # the outer box only repeats the page title: no title, no frame
    ui.groupBox.setTitle('')
    ui.groupBox.setFlat(True)
    ui.groupBox.setStyleSheet('QGroupBox#groupBox { border: 0px; margin-top: 0px; padding-top: 0px; }')

    def newForm(holder):
        form = QFormLayout(holder)
        form.setContentsMargins(0, 0, 0, 0)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        return form

    def move(field, form, row=None):
        taken = real.takeRow(field)
        label = taken.labelItem.widget() if taken.labelItem is not None else None
        if isinstance(label, QLabel):
            label.setText(_noColon(label.text()))
        if row is None:
            form.addRow(label, field)
        else:
            form.insertRow(row, label, field)

    # Time Control: the kind of time first
    timeBox = QGroupBox(self.tr('Time Control'), ui.groupBox)
    timeBox.setObjectName('gw6TimeControlGroup')
    QVBoxLayout(timeBox).setContentsMargins(6, 6, 6, 6)
    outer.removeWidget(ui.iterationConditions)
    timeBox.layout().addWidget(ui.iterationConditions)
    outer.insertWidget(0, timeBox)
    move(self._userTimeCombo, real, 0)
    move(self._engineOmegaEdit, real, 1)
    self._engineOmegaLabel.setText(self.tr('Engine speed [rpm]'))

    # Start and Stop
    startBox = QGroupBox(self.tr('Start and Stop'), ui.groupBox)
    startBox.setObjectName('gw6StartStopGroup')
    QVBoxLayout(startBox).setContentsMargins(6, 6, 6, 6)
    startHolder = QWidget(startBox)
    startHolder.setObjectName('gw6StartStopFields')
    startForm = newForm(startHolder)
    startBox.layout().addWidget(startHolder)
    for field in (self._startFromCombo, self._startTimeEdit, self._stopAtCombo):
        move(field, startForm)
    outer.insertWidget(1, startBox)

    # Data Writing: write control, its interval, the save interval, retention (the Save Interval box)
    ui.groupBox_2.setTitle(self.tr('Data Writing'))
    writeHolder = QWidget(ui.groupBox_2)
    writeHolder.setObjectName('gw6WriteControlFields')
    writeForm = newForm(writeHolder)
    # Write Control gets the full width (its choices are long), its label on the row above
    taken = real.takeRow(self._writeControlCombo)
    wcLabel = taken.labelItem.widget()
    wcLabel.setText(_noColon(wcLabel.text()))
    writeForm.addRow(wcLabel)
    writeForm.addRow(self._writeControlCombo)
    self._writeControlCombo.setToolTip('')
    move(self._writeIntervalEdit, writeForm)
    ui.verticalLayout_5.insertWidget(0, writeHolder)
    ui.label_5.setText(self.tr('Save every (iteration steps)'))
    ui.label_6.setText(self.tr('Save every (seconds)'))
    outer.removeWidget(ui.retainOnlyTheMostRecentFiles)
    ui.verticalLayout_5.addWidget(ui.retainOnlyTheMostRecentFiles)
    ui.retainOnlyTheMostRecentFiles.setTitle(self.tr('Retain only the most recent files'))
    ui.retainOnlyTheMostRecentFiles.setFlat(True)
    ui.label_7.setText(self.tr('Number of files kept'))

    # Output Format: collapsed; the time directory format joins the precisions
    fmt = CollapsibleGroup(self.tr('Output Format'), 'gw6OutputFormatGroup', ui.groupBox)
    outer.removeWidget(ui.widget)
    fmt.setBodyWidget(ui.widget)
    taken = real.takeRow(self._timeFormatCombo)
    tfLabel = taken.labelItem.widget()
    tfLabel.setText(_noColon(tfLabel.text()))
    grid = ui.gridLayout
    from foamflow.view.widgets.layout_items import layoutWidgets  # no itemAtPosition wrappers
    cells = [(*grid.getItemPosition(grid.indexOf(w))[:2], w) for w in layoutWidgets(grid)]
    for _r, _c, w in cells:
        grid.removeWidget(w)
    for r, c, w in cells:
        grid.addWidget(w, r + 1, c)
    grid.addWidget(tfLabel, 0, 0)
    grid.addWidget(self._timeFormatCombo, 0, 1)
    outer.insertWidget(outer.indexOf(ui.groupBox_2) + 1, fmt)
    self._gw6OutputFormat = fmt
    ui.dataWritePrecision.setToolTip(self.tr(_DATA_WRITE_PRECISION_TIP))
    ui.label_9.setToolTip(self.tr(_DATA_WRITE_PRECISION_TIP))

    # labels of the time rows that still end in a colon
    for row in range(real.rowCount()):
        item = real.itemAt(row, QFormLayout.ItemRole.LabelRole)
        if item is not None and isinstance(item.widget(), QLabel):
            item.widget().setText(_noColon(item.widget().text()))

    self._gw6Holders = (startHolder, writeHolder)
    ui.iterationConditionsLayout = _FormRouter([real, startForm, writeForm])
    for holder in self._gw6Holders:
        for label in holder.findChildren(QLabel):
            label.setWordWrap(True)
    self._alignFieldEdges()
    self._timeControlChanged()
    self._userTimeChanged()


_labelColumnsBeforeGW6 = RunConditionsPage._labelColumns


def _labelColumnsGW6(self):
    return tuple(_labelColumnsBeforeGW6(self)) + tuple(getattr(self, '_gw6Holders', ()))


RunConditionsPage._labelColumns = _labelColumnsGW6

_timeControlChangedBeforeGW6 = RunConditionsPage._timeControlChanged


def _timeControlChangedGW6(self, *args):
    _timeControlChangedBeforeGW6(self, *args)
    self._writeIntervalLabel.setText(_noColon(self._writeIntervalLabel.text()))


RunConditionsPage._timeControlChanged = _timeControlChangedGW6

_initBeforeGW6 = RunConditionsPage.__init__


def _initGW6(self, parent):
    _initBeforeGW6(self, parent)
    _regroupGW6(self)


_initGW6.__wrapped__ = _initBeforeGW6
RunConditionsPage.__init__ = _initGW6
