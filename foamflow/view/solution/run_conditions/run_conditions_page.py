#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging
from enum import Enum, auto

from lxml import etree

import qasync

from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb import coredb
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.libdb import ValueException, dbErrorToMessage
from foamflow.coredb.models_db import ModelsDB, MultiphaseModel
from foamflow.coredb.project import Project
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.run_calculation_db import TimeSteppingMethod, DataWriteFormat, RunCalculationDB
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
        self._ui.dataWriteFormat.addItem(self.tr('ASCII'), DataWriteFormat.ASCII)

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
        self._ui.iterationConditionsLayout.addRow(
            self.tr('LTS Smoothing Coefficient'), self._rDeltaTSmoothingCoeff)
        self._ui.iterationConditionsLayout.addRow(
            self.tr('LTS Damping Coefficient'), self._rDeltaTDampingCoeff)
        self._ui.iterationConditionsLayout.addRow(
            self.tr('LTS Temperature Limiter'), self._alphaTemp)
        self._ui.iterationConditionsLayout.addRow(
            self.tr('LTS Mass-Fraction Limiter'), self._alphaY)

        # B9-01 parallel group removed (2026-06-10): it wrote to CoreDB
        # runCalculation/parallel/* which nothing in the launch path reads.
        # Parallel settings are configured via the toolbar/menu Parallel
        # Environment dialog (Project.np/pType/hostfile) — the single source
        # of truth used by launchSolver and decomposeParDict.
        # Local serial/MPI settings intentionally live in the Parallel
        # Environment dialog and project-local settings. Do not mirror them
        # into the legacy CoreDB runCalculation/parallel subtree.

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

        self._connectSignalsSlots()
        self._updateEnabled()
        self._userTimeChanged()

    def _setLtsRowsVisible(self, visible: bool):
        """Show the two LTS coefficients with the Max Time Step Size row.

        They configure the same local-time-stepping scheme, so they appear and
        disappear together rather than lingering on a fixed-step run that never
        reads them.
        """
        layout = self._ui.iterationConditionsLayout
        for edit in (self._rDeltaTSmoothingCoeff, self._rDeltaTDampingCoeff,
                     self._alphaTemp, self._alphaY):
            layout.setRowVisible(edit, visible)

    def _userTimeChanged(self, *_):
        is_engine = self._userTimeCombo.currentData() == 'engine'
        self._engineOmegaEdit.setVisible(is_engine)
        self._engineOmegaLabel.setVisible(is_engine)

    @qasync.asyncSlot()
    async def save(self):
        try:
            with coredb.CoreDB() as db:
                if GeneralDB.isTimeTransient():
                    timeSteppingMethod = self._ui.timeSteppingMethod.currentData()
                    db.setValue(self._xpath + '/timeSteppingMethod', timeSteppingMethod.value)
                    db.setValue(self._xpath + '/timeStepSize', self._ui.timeStepSize.text(),
                                self.tr('Time Step Size'))

                    db.setValue(self._xpath + '/endTime', self._ui.endTime.text(), self.tr('End Time'))

                    db.setValue(self._xpath + '/reportIntervalSeconds', self._ui.reportIntervalSeconds.text(),
                                self.tr('Report Interval Seconds'))
                else:
                    db.setValue(self._xpath + '/numberOfIterations', self._ui.numberOfIterations.text(),
                                self.tr('Number of Iteration'))

                    db.setValue(self._xpath + '/reportIntervalSteps', self._ui.reportIntervalIterationSteps.text(),
                                self.tr('Report Interval Interation Steps'))

                db.setValue(self._xpath + '/maxCourantNumber', self._ui.maxCourantNumber.text(),
                            self.tr('Courant Number'))
                db.setValue(self._xpath + '/VoFMaxCourantNumber', self._ui.maxCourantNumberForVoF.text(),
                            self.tr('Courant Number For VoF'))
                db.setValue(self._xpath + '/maxDiffusionNumber', self._ui.maxDi.text(), self.tr('Max Diffusion Number'))
                db.setValue(self._xpath + '/maxDeltaT', self._ui.maxDeltaT.text(),
                            self.tr('Max Time Step Size'))
                for _leaf, _edit in (('rDeltaTSmoothingCoeff', self._rDeltaTSmoothingCoeff),
                                     ('rDeltaTDampingCoeff', self._rDeltaTDampingCoeff),
                                     ('alphaTemp', self._alphaTemp),
                                     ('alphaY', self._alphaY)):
                    if not _edit.text().strip():
                        continue
                    try:
                        db.setValue(self._xpath + '/' + _leaf, _edit.text().strip(),
                                    self.tr('LTS Coefficient'))
                    except LookupError:
                        # A project written before these elements existed has no
                        # such leaf, and setValue raises rather than creating it.
                        # Losing an LTS coefficient must not abort the entire
                        # page save — which is what happened, leaving the case
                        # with no generated configuration at all.
                        try:
                            db.addElementFromString(
                                self._xpath,
                                f'<{_leaf} xmlns="https://foamflow.org">'
                                f'{_edit.text().strip()}</{_leaf}>')
                        except (LookupError, ValueError, etree.DocumentInvalid) as e:
                            # runConditions is an xs:sequence and this appends at
                            # the end, so an old project may reject it. The value
                            # is then simply not applied and the save continues —
                            # but say so, rather than dropping it in silence.
                            logger.warning(
                                'could not create runConditions/%s (%s); '
                                'the LTS coefficient was not applied', _leaf, e)

                if self._ui.retainOnlyTheMostRecentFiles.isChecked():
                    db.setValue(self._xpath + '/retainOnlyTheMostRecentFiles', 'true')
                    db.setValue(self._xpath + '/maximumNumberOfDataFiles', self._ui.maximumNumberODataFiles.text(),
                                self.tr('Maximum Number of Data Files'))
                else:
                    db.setValue(self._xpath + '/retainOnlyTheMostRecentFiles', 'false')

                db.setValue(self._xpath + '/dataWriteFormat', self._ui.dataWriteFormat.currentData().value,
                              self.tr('Data Write Format'))
                db.setValue(self._xpath + '/dataWritePrecision', self._ui.dataWritePrecision.text(),
                              self.tr('Data Write Precision'))
                db.setValue(self._xpath + '/timePrecision', self._ui.timePrecision.text(), self.tr('Time Precision'))

                # v46: generic user-time (controlDict time-control)
                RunCalculationDB.setUserTimeType(self._userTimeCombo.currentData(), db)
                if self._userTimeCombo.currentData() == 'engine':
                    RunCalculationDB.setEngineOmega(self._engineOmegaEdit.text(), db)
                RunCalculationDB.setStartTime(self._startTimeEdit.text().strip() or '0', db)

                return True
        except ValueException as ve:
            await AsyncMessageBox().information(self, self.tr('Input Error'), dbErrorToMessage(ve))
            return False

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
        self._userTimeChanged()

        isTimeTransient = GeneralDB.isTimeTransient()
        if isTimeTransient:
            method = TimeSteppingMethod(db.getValue(self._xpath + '/timeSteppingMethod'))

            index = self._ui.timeSteppingMethod.findData(method)
            self._ui.timeSteppingMethod.setCurrentIndex(index)

            self._ui.iterationConditionsLayout.setRowVisible(self._ui.numberOfIterations, False)
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.timeSteppingMethod, True)
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.endTime, True)
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.maxDi, RegionDB.isMultiRegion())

            self._updateVisibleStateOfIterationConditionsLayout(method)

            self._ui.steadyReportInterval.setVisible(False)
            self._ui.transientReportInterval.setVisible(True)
        else:
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.numberOfIterations, True)
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.timeSteppingMethod, False)
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.timeStepSize, False)
            self._ui.iterationConditionsLayout.setRowVisible(
                self._ui.maxCourantNumber,
                ModelsDB.getMultiphaseModel() == MultiphaseModel.VOLUME_OF_FLUID)
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.maxDi, False)
            self._ui.iterationConditionsLayout.setRowVisible(
                self._ui.maxCourantNumberForVoF,
                ModelsDB.getMultiphaseModel() == MultiphaseModel.VOLUME_OF_FLUID)
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.maxDeltaT, False)
            self._setLtsRowsVisible(False)
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.endTime, False)
            self._ui.steadyReportInterval.setVisible(True)
            self._ui.transientReportInterval.setVisible(False)

        self._ui.numberOfIterations.setText(db.getValue(self._xpath + '/numberOfIterations'))
        self._ui.maxCourantNumber.setText(db.getValue(self._xpath + '/maxCourantNumber'))
        self._ui.maxCourantNumberForVoF.setText(db.getValue(self._xpath + '/VoFMaxCourantNumber'))
        self._ui.maxDi.setText(db.getValue(self._xpath + '/maxDiffusionNumber'))
        self._ui.maxDeltaT.setText(db.getValue(self._xpath + '/maxDeltaT'))
        # Empty fallbacks for the two limiters: a blank field means "write no
        # key", which is what every tutorial that does not limit them wants.
        for _leaf, _edit, _fallback in (
                ('rDeltaTSmoothingCoeff', self._rDeltaTSmoothingCoeff, ''),
                ('rDeltaTDampingCoeff', self._rDeltaTDampingCoeff, ''),
                ('alphaTemp', self._alphaTemp, ''),
                ('alphaY', self._alphaY, '')):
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
            self._setLtsRowsVisible(False)


        elif method == TimeSteppingMethod.ADAPTIVE:
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.timeStepSize, True)
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.maxCourantNumber, True)
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.maxDeltaT, True)
            self._setLtsRowsVisible(True)
            self._ui.iterationConditionsLayout.setRowVisible(
                self._ui.maxCourantNumberForVoF, ModelsDB.getMultiphaseModel() == MultiphaseModel.VOLUME_OF_FLUID)
            self._ui.iterationConditionsLayout.setRowVisible(self._ui.maxDi, RegionDB.isMultiRegion())
