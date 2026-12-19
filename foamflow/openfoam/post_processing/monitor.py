#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

import pandas as pd
from PySide6.QtCore import QThread, QObject, QTimer, Signal, Qt

from foamflow.case_manager import CaseManager
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.cell_zone_db import CellZoneDB
from foamflow.coredb.coredb import CoreDB, requireResolved
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.monitor_db import MonitorDB
from foamflow.coredb.project import Project
from foamflow.coredb.run_calculation_db import RunCalculationDB, TimeSteppingMethod
from foamflow.openfoam.function_objects.surface_field_value import SurfaceReportType, surfaceReportTypeText
from foamflow.base.units import field_units
from foamflow.openfoam.post_processing.post_file_reader import PostFileReader, combineSegments

logger = logging.getLogger(__name__)

# FRZ-19 / STB-15: Monitor.stop() runs on the GUI thread.  It waits for the
# worker thread at most this long; a worker stuck in a file read (a hung WSL
# share) is abandoned instead of hanging the GUI.
STOP_WAIT_MS = 3000

# Abandoned (thread, worker) pairs.  A QThread object must outlive its running
# thread (destroying it while it runs aborts the process), so the pair is kept
# here until the thread has finished; _pruneAbandoned drops finished ones.
_abandoned = set()


def _pruneAbandoned():
    for pair in [p for p in _abandoned if p[0].isFinished()]:
        _abandoned.discard(pair)


def calculateMaxX():
    if GeneralDB.isTimeTransient():
        # FF-0114. All three reads were `coredb.CoreDB()`, the editable
        # singleton. `timeStepSize` is batch-parameterisable, so on a
        # project that parameterises it this function raised
        # `ValueError: could not convert string to float: '$DT'` -- and
        # it is called from `_startMonitor`, reached from two asyncSlots
        # with nothing guarding it, so opening such a project broke the
        # residual monitor with no message at all. The third read is
        # swapped with them although `timeSteppingMethod` is not
        # parameterisable: one function reading two different database
        # objects is how this was authored in the first place.
        db = CoreDBReader()
        timeSteppingMethod = db.getValue(RunCalculationDB.RUN_CALCULATION_XPATH + '/runConditions/timeSteppingMethod')
        if timeSteppingMethod == TimeSteppingMethod.FIXED.value:
            # 50 Residual points
            timeStep = float(requireResolved(
                db.getValue(RunCalculationDB.RUN_CALCULATION_XPATH + '/runConditions/timeStepSize')))
            maxX = timeStep * 50
        else:
            # 10% of total case time
            endTime = float(requireResolved(
                db.getValue(RunCalculationDB.RUN_CALCULATION_XPATH + '/runConditions/endTime')))
            maxX = endTime / 10
    else:
        # 50 Residual points
        maxX = 50

    return maxX


class Worker(QObject):
    dataUpdated = Signal(pd.DataFrame)
    stopped = Signal()
    flushed = Signal()

    def __init__(self, name):
        super().__init__()
        self._project = Project.instance()
        self._name = name
        self._reader = None
        self._timer = None
        self._appending = False
        # Set by Monitor when it gave up waiting for this worker: a late
        # finishing read must not emit into a stopped (or deleted) monitor.
        self._abandoned = False

    def _emitData(self, data):
        # STB-24: the frame crosses to the GUI thread, which renames its
        # columns; hand over a copy so the two threads never share one object.
        if not self._abandoned:
            self.dataUpdated.emit(data.copy())

    def createReader(self, rname, functionName, fileName, extension):
        self._reader = PostFileReader(self._name, rname, functionName, fileName, extension)

    def startMonitor(self):
        if self._timer is not None:
            return

        changedFiles = self._reader.changedFiles()
        if changedFiles:   # D-15: one combined frame, later restart segment wins
            data = combineSegments(self._reader.readDataFrame(path) for path in changedFiles)
            if not data.empty:
                self._emitData(data)

        self._appending = False

        if self._abandoned:
            return

        if CaseManager().isRunning():
            self._timer = QTimer()
            self._timer.setInterval(500)
            self._timer.timeout.connect(self._monitor)
            self._timer.start()
        else:
            self.flushed.emit()

    def stopMonitor(self):
        if self._timer:
            self._timer.stop()
            self._timer = None
            self._monitor()
            self._reader.closeMonitor()
            if not self._abandoned:
                self.stopped.emit()

    def _findChangingFile(self):
        if self._reader.changedFiles():
            self._appending = True

        return self._appending

    def _monitor(self):
        if not self._appending:
            if self._findChangingFile():
                self._reader.openMonitor()
            else:
                return

        data = self._reader.readTailDataFrame()
        if data is not None:
            self._emitData(data)

        # FF-0810: a restart segment written after the attach is followed (the old file's tail was read above)
        if self._reader.followNewSegment():
            data = self._reader.readTailDataFrame()
            if data is not None:
                self._emitData(data)


class Monitor(QObject):
    startWorker = Signal()
    stopWorker = Signal()
    stopped = Signal(str)

    def __init__(self, name, functionName):
        super().__init__()

        self._name = name
        self._functionName = functionName
        self._rname = ''
        self._thread = None
        self._worker = None
        self._showChart = True

    @property
    def name(self):
        return self._name

    @property
    def functionName(self):
        return self._functionName

    @property
    def fileName(self):
        return None

    @property
    def extension(self):
        return '.dat'

    def visibility(self):
        return self._showChart

    def start(self):
        if self._thread is not None:
            self.stop()

        self._thread = QThread()
        self._worker = self._newWorker()  # AH MON P1-08: a surface monitor also tails its denominator
        self._worker.moveToThread(self._thread)
        self._worker.createReader(self._rname, self._functionName, self.fileName, self.extension)
        self._worker.dataUpdated.connect(self._deliverData, type=Qt.ConnectionType.QueuedConnection)
        self._worker.stopped.connect(self._deliverStopped, type=Qt.ConnectionType.QueuedConnection)
        self._worker.flushed.connect(self._deliverFlushed, type=Qt.ConnectionType.QueuedConnection)

        # self._thread.started.connect(self._worker.startMonitor, type=Qt.ConnectionType.QueuedConnection)
        self._thread.start()

        self.startWorker.connect(self._worker.startMonitor, type=Qt.ConnectionType.QueuedConnection)
        self.stopWorker.connect(self._worker.stopMonitor, type=Qt.ConnectionType.QueuedConnection)

        self.startWorker.emit()

    def stop(self):
        if self._thread is None:
            return

        self.stopWorker.emit()

        self._thread.quit()
        self._joinWorker()

        self._worker = None
        self._thread = None

    def _joinWorker(self) -> bool:
        """Wait (bounded) for the worker thread to finish; True if it did.

        FRZ-19 / STB-15: an unbounded QThread.wait() here hung the GUI for as
        long as the worker's file read hung.  On timeout the worker is
        disconnected, flagged so it emits nothing more, and parked in
        _abandoned until its thread ends; it is never terminate()d."""
        _pruneAbandoned()
        thread, worker = self._thread, self._worker
        if thread.wait(STOP_WAIT_MS):
            return True

        logger.warning('Monitor %s: worker thread did not stop within %d ms; abandoning it',
                       self._name, STOP_WAIT_MS)
        if worker is not None:
            worker._abandoned = True
            for signal in (worker.dataUpdated, worker.stopped, worker.flushed):
                self._disconnectAll(signal)
        for signal in (self.startWorker, self.stopWorker):
            self._disconnectAll(signal)
        _abandoned.add((thread, worker))
        return False

    def _disconnectAll(self, signal):
        try:
            signal.disconnect()
        except (RuntimeError, TypeError):
            logger.debug('Monitor %s: nothing to disconnect', self._name, exc_info=True)

    def _fromAbandonedWorker(self) -> bool:
        return getattr(self.sender(), '_abandoned', False)

    def _deliverData(self, data):
        if not self._fromAbandonedWorker():
            self._updateChart(data)

    def _deliverStopped(self):
        if not self._fromAbandonedWorker():
            self._stopped()

    def _deliverFlushed(self):
        if not self._fromAbandonedWorker():
            self._fitChart()

    def _updateChart(self, data):
        pass

    def _fitChart(self):
        pass

    def _stopped(self):
        self.stopped.emit(self._name)


class ForceMonitor(Monitor):
    def __init__(self, configuration, chart1, chart2, chart3):
        # GG-807: without coefficients only the `<functionName>_forces` forces object is written
        self._coefficients = getattr(configuration, 'coefficients', True)
        functionName = configuration.monitorBase.functionName
        super().__init__(configuration.monitorBase.name,
                         functionName if self._coefficients else functionName + '_forces')

        self._showChart = configuration.monitorBase.showChart
        self._rname = configuration.region

        self._chart1 = chart1
        self._chart2 = chart2
        self._chart3 = chart3

        titles = ('Cd', 'Cl', 'Cm') if self._coefficients else ('Fx [N]', 'Fy [N]', 'Fz [N]')
        self._chart1.setTitle(f'{self._name} - {titles[0]}')
        self._chart2.setTitle(f'{self._name} - {titles[1]}')
        self._chart3.setTitle(f'{self._name} - {titles[2]}')

    @property
    def fileName(self):
        # GFX-024/D-08: v13 writes forceCoeffs.dat; a forces object writes forces.dat
        return 'forceCoeffs' if self._coefficients else 'forces'

    def deleteChart(self):
        if self._chart1 is not None:
            self._chart1.deleteLater()
            self._chart1 = None

        if self._chart2 is not None:
            self._chart2.deleteLater()
            self._chart2 = None

        if self._chart3 is not None:
            self._chart3.deleteLater()
            self._chart3 = None

    def _updateChart(self, data):
        if not self._coefficients:  # total force: pressure + viscous (+ porous), forcesBase.C
            for chart, axis in ((self._chart1, 'x'), (self._chart2, 'y'), (self._chart3, 'z')):
                parts = [c for c in data.columns if c.startswith('forces_') and c.endswith('_' + axis)]
                chart.dataAppended(pd.DataFrame({'F' + axis: data[parts].sum(axis=1)}, index=data.index))
            return
        cm = 'Cm' if 'Cm' in data.columns else 'CmPitch'   # v13 `Cm`; older `CmPitch`
        self._chart1.dataAppended(pd.DataFrame(data, columns=['Cd']))
        self._chart2.dataAppended(pd.DataFrame(data, columns=['Cl']))
        self._chart3.dataAppended(pd.DataFrame(data, columns=[cm]).rename(columns={cm: 'Cm'}))

    def _fitChart(self):
        self._chart1.fitChart()
        self._chart2.fitChart()
        self._chart3.fitChart()


class PointMonitor(Monitor):
    def __init__(self, configuration, chart):
        super().__init__(configuration.monitorBase.name, configuration.monitorBase.functionName)

        self._showChart = configuration.monitorBase.showChart
        self._rname = configuration.region

        self._field = configuration.field
        # GH U-1/U-2: the unit in the legend; kinematic pressure shown in Pa
        self._display = _monitorDisplay(self._field, '', self._rname)
        self._legend = self._display.label(self._field.displayText())

        self._chart = chart
        self._chart.setTitle(self._name)

    @property
    def fileName(self):
        return self._field.openfoamField()
        # field = self._field
        # if field.type == FieldType.VECTOR:
        #     return getSolverComponentName(field, self._field.component)
        # return getSolverFieldName(field)

    def deleteChart(self):
        if self._chart is not None:
            self._chart.deleteLater()
            self._chart = None

    @property
    def extension(self):
        return ''

    def _updateChart(self, data):
        data.columns = _chartColumns(self._legend, len(data.columns))  # GG-077/GG-640: a full vector has 3
        self._chart.dataAppended(_shown(data, self._display))

    def _fitChart(self):
        self._chart.fitChart()


class SurfaceMonitor(Monitor):
    def __init__(self, configuration, chart):
        super().__init__(configuration.monitorBase.name, configuration.monitorBase.functionName)

        self._showChart = configuration.monitorBase.showChart
        self._rname = BoundaryDB.getBoundaryRegion(
            CoreDB().getValue(MonitorDB.getSurfaceMonitorXPath(self._name) + '/surface'))

        self._chart = chart
        self._chart.setTitle(self._name)

        reportType = configuration.reportType
        self._legend = surfaceReportTypeText(reportType)  # AH MON P1-08: honest weighting names
        self._display = field_units.Display()
        if reportType == SurfaceReportType.MASS_FLOW_RATE:
            self._display, self._legend = _massFlowDisplay(self._rname, self._legend)
        elif reportType != SurfaceReportType.VOLUME_FLOW_RATE:
            # GH U-1/U-2: the unit in the legend; kinematic pressure shown in Pa
            self._display = _monitorDisplay(configuration.field, reportType.value, self._rname)
            self._legend = self._display.label(self._legend + ' ' + configuration.field.displayText())
        self._initSurfaceMonitorAH(reportType)

    @property
    def fileName(self):
        return 'surfaceFieldValue'

    def deleteChart(self):
        if self._chart is not None:
            self._chart.deleteLater()
            self._chart = None

    def _updateChart(self, data):
        if getattr(self, '_reportType', None) == SurfaceReportType.FLOW_SPLIT:   # AK P303: the net flow
            return self._flowSplitUpdated('net', data)
        data = self._resultColumns(data)  # AH MON P1-10: Faces / Area are not report values
        data.columns = _chartColumns(self._legend, len(data.columns))  # GG-077/GG-640: a full vector has 3
        self._chart.dataAppended(_shown(data, self._display))

    def _fitChart(self):
        self._chart.fitChart()

    # ---- AH MON (GUI deep audit 2026-11-13) ---------------------------------------------- #
    def _initSurfaceMonitorAH(self, reportType):
        self._reportType = reportType
        self._baseLegend = self._legend
        if reportType == SurfaceReportType.FLOW_SPLIT:   # AK P303: four curves in the flux basis unit
            self._display, _legend = _massFlowDisplay(self._rname, '')
            self._flowSeries = {}
            self._flowNote = ''
            self._chart.setTitle(self._flowTitle())

    def _newWorker(self):
        from foamflow.openfoam.function_objects.surface_field_value import WEIGHT_SUM_SUFFIX
        from foamflow.openfoam.function_objects.flux_basis import denominatorFields
        if self._reportType == SurfaceReportType.FLOW_SPLIT:   # AK P303: also tail <functionName>_absolute
            from foamflow.openfoam.function_objects.surface_field_value import FLOW_ABSOLUTE_SUFFIX
            worker = _SurfaceWorker(self.name, self._functionName + FLOW_ABSOLUTE_SUFFIX)
            worker.auxUpdated.connect(self._deliverAbsoluteFlow, type=Qt.ConnectionType.QueuedConnection)
            return worker
        try:
            watched = bool(denominatorFields(self._reportType, self._rname, _surfaceMonitorOptions(self._name)))
        except Exception:   # noqa: BLE001 - never stops the chart
            logger.debug('denominator watch not resolved', exc_info=True)
            watched = False
        if not watched:
            return Worker(self.name)
        worker = _SurfaceWorker(self.name, self._functionName + WEIGHT_SUM_SUFFIX)
        worker.auxUpdated.connect(self._deliverDenominator, type=Qt.ConnectionType.QueuedConnection)
        return worker

    def _deliverDenominator(self, data):
        if not self._fromAbandonedWorker():
            self._denominatorUpdated(data)

    def _resultColumns(self, data):
        """P1-10: the report value columns, parsed by header.  v13 writes `Faces` and `Area`
        before the results (surfaceFieldValue.C:422-430); they keep their own units (a count,
        m2) and never enter the chart or its unit conversion."""
        meta = [c for c in data.columns if c in _SURFACE_METADATA]
        store = self.__dict__.setdefault('_metadata', {})
        for c in meta:
            column = data[c].dropna()
            if len(column):
                store[c] = (float(column.iloc[-1]), _SURFACE_METADATA[c])
        result = data.drop(columns=meta) if meta else data
        self._followSummedField(result.columns)
        return result

    def surfaceMetadata(self) -> dict:
        """{'Faces': (count, ''), 'Area': (area, 'm²')} from the latest row, when written."""
        return dict(self.__dict__.get('_metadata', {}))

    def _followSummedField(self, columns):
        """P1-09: a Mass Flow chart's unit follows the field the .dat header says was summed."""
        if getattr(self, '_reportType', None) != SurfaceReportType.MASS_FLOW_RATE or not len(columns):
            return
        head = str(columns[0])
        if not (head.startswith('sum(') and head.endswith(')')):
            return
        field = head[4:-1]
        if field == self.__dict__.get('_summedField'):
            return
        self._summedField = field
        self._display, self._legend = _massFlowDisplay(self._rname, surfaceReportTypeText(self._reportType),
                                                       summedField=field)
        self._baseLegend = self._legend

    def _denominatorUpdated(self, data):
        """P1-08: flag a zero or near-zero weighted-average denominator in the chart title."""
        from foamflow.openfoam.function_objects.flux_basis import denominatorState
        if data is None or not len(data.columns) or not len(data):
            return
        row = data.iloc[-1]
        signedSum = row.iloc[0]
        absSum = row.iloc[1] if len(row) > 1 else None
        peak = self.__dict__.get('_denominatorPeak')
        if absSum is None:
            try:
                seen = float(data.iloc[:, 0].abs().max())
                peak = seen if peak is None else max(peak, seen)
                self._denominatorPeak = peak
            except (TypeError, ValueError):
                pass
        state = denominatorState(signedSum, absSum, peak if absSum is None else None)
        if state == self.__dict__.get('_denominatorFlag'):
            return
        self._denominatorFlag = state
        if self._chart is None:
            return
        if state is None:
            self._chart.setTitle(self._name)
        else:
            what = 'the signed flux cancels' if absSum is not None else 'no flux crosses the surface'
            self._chart.setTitle(f'{self._name} - weighted-average denominator {state} ({what}); '
                                 f'the average is undefined')

    # ---- AK P303: Flow Split (net / forward / reverse / absolute) ------------------------- #
    def _deliverAbsoluteFlow(self, data):
        if not self._fromAbandonedWorker():
            self._flowSplitUpdated('absolute', data)

    def _flowTitle(self) -> str:
        unit = self._display.unit if self._display is not None else ''
        title = f'{self._name} [{unit}]' if unit else self._name
        return f'{title} - {self._flowNote}' if self._flowNote else title

    def _flowSplitUpdated(self, which: str, data):
        """Keep the net or absolute series, then chart Net, Forward, Reverse and Absolute at the
        times both have, from the first newly read time on."""
        data = self._resultColumns(data)
        if data is None or data.empty or not len(data.columns):
            return
        series = pd.to_numeric(data.iloc[:, 0], errors='coerce')
        old = self._flowSeries.get(which)
        self._flowSeries[which] = series if old is None else pd.concat([old[old.index < series.index[0]], series])
        frame = flowSplitFrame(self._flowSeries.get('net'), self._flowSeries.get('absolute'), since=series.index[0])
        if frame is None or frame.empty or self._chart is None:
            return
        self._chart.dataAppended(_shown(frame, self._display))
        from foamflow.openfoam.function_objects.flow_operations import combine
        last = frame.iloc[-1]
        note = combine(last['Net'], last['Absolute']).note
        if note != self._flowNote:
            self._flowNote = note
            self._chart.setTitle(self._flowTitle())


class VolumeMonitor(Monitor):
    def __init__(self, configuration, chart):
        super().__init__(configuration.monitorBase.name, configuration.monitorBase.functionName)

        self._showChart = configuration.monitorBase.showChart
        self._rname = CellZoneDB.getCellZoneRegion(
            CoreDB().getValue(MonitorDB.getVolumeMonitorXPath(self._name) + '/volume'))

        # GH U-1/U-2: the unit in the legend; kinematic pressure shown in Pa
        self._display = _monitorDisplay(configuration.field, configuration.reportType.value, self._rname)
        self._legend = self._display.label(
            f"{MonitorDB.volumeReportTypeToText(configuration.reportType)}"
            f" {configuration.field.displayText()}")

        self._chart = chart
        self._chart.setTitle(self._name)

    @property
    def fileName(self):
        return 'volFieldValue'

    def deleteChart(self):
        if self._chart is not None:
            self._chart.deleteLater()
            self._chart = None

    def _updateChart(self, data):
        data.columns = _chartColumns(self._legend, len(data.columns))  # GG-077/GG-640: a full vector has 3
        self._chart.dataAppended(_shown(data, self._display))

    def _fitChart(self):
        self._chart.fitChart()


# P-A5C-3 (Gate 4 A5 journey 4): the final rows of a run were lost from the chart.
# Monitor.stop() emits the queued stopWorker and then calls QThread.quit() +
# wait() at once; quit() ends the worker's event loop before it dispatches the
# queued event, so Worker.stopMonitor -- the final tail read -- usually never
# ran.  Rows written after the last 500 ms poll stayed off the chart until the
# NEXT run's startMonitor re-read the files.  stop() now checks, once the
# worker thread has finished (so nothing else touches the worker), whether the
# final read ran, and does it if it did not.  The original stop is kept as
# _stopWithoutFinalRead for the regression test's negative control.
_stopWithoutFinalRead = Monitor.stop


def _stopAfterFinalRead(self):
    if self._thread is None:
        return
    worker = self._worker
    self.stopWorker.emit()
    self._thread.quit()
    finished = self._joinWorker()                          # FRZ-19 / STB-15: bounded
    if finished and worker is not None and worker._timer is not None:   # the queued stopMonitor did not run
        worker._timer = None                               # its thread has finished: inert
        worker._monitor()
        worker._reader.closeMonitor()
        worker.stopped.emit()
    self._worker = None
    self._thread = None


Monitor.stop = _stopAfterFinalRead


def _monitorDisplay(monitorField, operation: str, rname) -> field_units.Display:
    """GH U-1/U-2: how a monitor value is shown (unit, factor) -- never raises."""
    try:
        return field_units.reportDisplay(monitorField.openfoamField(), operation, rname or '')
    except Exception:   # noqa: BLE001 - a unit problem never stops the chart
        logger.debug('monitor unit not resolved', exc_info=True)
        return field_units.Display()


def _massFlowDisplay(rname, legend: str, summedField: str = ''):
    """GH LX (UA U-3): ``(display, legend)`` of a mass flow monitor, the report
    path's kg/s rule (``_quantity.massFlowBasis``).  The monitor sums ``phi``:
    a mass flux is shown as it is, a volume flux x the reference density on
    kinematic-pressure cases; otherwise the value is a volume flow and the
    legend says so.  Never raises: a unit problem never stops the chart."""
    try:   # AH MON P1-09: the controlDict sums the resolver's field (the header's, when given)
        from foamflow.openfoam.function_objects.flux_basis import basisForSummedField
        basis = basisForSummedField(summedField, rname or '')
    except Exception:   # noqa: BLE001
        logger.debug('mass flow basis not resolved', exc_info=True)
        return field_units.Display(), legend
    if basis.unit == 'kg/s':
        display = field_units.Display(unit='kg/s', factor=basis.scale, tooltip=basis.note)
        what = 'phi x reference density' if basis.scale != 1.0 else basis.field
        return display, display.label(f'{legend} ({what})')
    # a volume flux summed (VoF without rhoPhi written): a volume flow, said so
    display = field_units.Display(unit=basis.unit or 'm³/s', tooltip=basis.note)
    return display, display.label(f'Volume flow ({basis.field})')


def _shown(data, display):
    """The rows in the shown unit (x reference density for kinematic pressure in Pa)."""
    if display is None or display.factor == 1.0:
        return data
    return data * display.factor


def _chartColumns(legend: str, count: int) -> list:
    """One legend for a scalar column; `<legend> x/y/z` for a full vector (3 columns)."""
    if count == 1:
        return [legend]
    return [f'{legend} {axis}' for axis in ('x', 'y', 'z')[:count]] if count <= 3 else [f'{legend} {i}' for i in range(count)]


# ---- AH MON (GUI deep audit 2026-11-13) ------------------------------------------------------ #
#: v13 surfaceFieldValue metadata columns (writeNumberOfFaces, writeArea) and their units
_SURFACE_METADATA = {'Faces': '', 'Area': 'm²'}


def _newWorker(self):
    return Worker(self.name)


Monitor._newWorker = _newWorker


def _surfaceMonitorOptions(name) -> dict:
    """The stored options of surface monitor `name` (weightFields replace the weight)."""
    from foamflow.base.monitor.monitor import MonitorManager
    for m in MonitorManager.getSurfaceMonitors():
        if m.monitorBase.name == name:
            return m.monitorBase.options or {}
    return {}


class _SurfaceWorker(Worker):
    """A Worker that also tails the `<functionName>_weightSum` companion (P1-08)."""
    auxUpdated = Signal(pd.DataFrame)

    def __init__(self, name, auxFunctionName):
        super().__init__(name)
        self._auxFunctionName = auxFunctionName
        self._aux = None
        self._auxOpen = False

    def createReader(self, rname, functionName, fileName, extension):
        super().createReader(rname, functionName, fileName, extension)
        self._aux = PostFileReader(self._name, rname, self._auxFunctionName, fileName, extension)
        close = self._reader.closeMonitor

        def closeBoth():      # Monitor.stop's final read closes through the main reader
            close()
            self._closeAux()
        self._reader.closeMonitor = closeBoth

    def _emitAux(self, data):
        if not self._abandoned and data is not None and not data.empty:
            self.auxUpdated.emit(data.copy())

    def startMonitor(self):
        if self._timer is None and self._aux is not None:
            try:
                changed = self._aux.changedFiles()
                if changed:
                    self._emitAux(combineSegments(self._aux.readDataFrame(p) for p in changed))
            except Exception:   # noqa: BLE001 - the denominator never stops the chart
                logger.debug('denominator read failed', exc_info=True)
        super().startMonitor()

    def _monitor(self):
        super()._monitor()
        if self._aux is None:
            return
        try:
            if not self._auxOpen:
                if not self._aux.changedFiles():
                    return
                self._aux.openMonitor()
                self._auxOpen = True
            self._emitAux(self._aux.readTailDataFrame())
        except Exception:   # noqa: BLE001
            logger.debug('denominator tail failed', exc_info=True)

    def _closeAux(self):
        if self._aux is not None and self._auxOpen:
            self._auxOpen = False
            try:
                self._aux.closeMonitor()
            except Exception:   # noqa: BLE001
                logger.debug('denominator close failed', exc_info=True)


# ---- AK P303 ------------------------------------------------------------------------------------ #
#: the curves of a Flow Split surface monitor
FLOW_SPLIT_COLUMNS = ['Net', 'Forward', 'Reverse', 'Absolute']


def flowSplitFrame(net, absolute, since=None):
    """Net, Forward, Reverse and Absolute at the times both series have (from ``since`` on), by
    flow_operations.combine: forward = (absolute + net) / 2, reverse = (absolute - net) / 2 >= 0.
    A time whose values are unknown or inconsistent is NaN. None until both series exist."""
    if net is None or absolute is None:
        return None
    from foamflow.openfoam.function_objects.flow_operations import combine
    joined = pd.concat([net.rename('n'), absolute.rename('a')], axis=1, join='inner')
    if since is not None:
        joined = joined[joined.index >= since]
    nan = float('nan')
    rows = []
    for n, a in zip(joined['n'], joined['a']):
        s = combine(None if pd.isna(n) else float(n), None if pd.isna(a) else float(a))
        rows.append([nan if v is None else v for v in (s.net, s.forward, s.reverse, s.absolute)])
    return pd.DataFrame(rows, index=joined.index, columns=FLOW_SPLIT_COLUMNS, dtype=float)


# FF-0259: each monitor keeps the uuid of its configuration (``_configUuid``) so its
# chart can be named by it (stable chart ids, foamflow/base/plot/chart_ids.py).
def _keepConfigUuid(cls):
    init = cls.__init__

    def __init__(self, configuration, *charts):
        init(self, configuration, *charts)
        base = getattr(configuration, 'monitorBase', None)
        self._configUuid = getattr(base, 'uuid', None)

    __init__.__qualname__ = cls.__qualname__ + '.__init__'
    __init__.__wrapped__ = init
    cls.__init__ = __init__


for _cls in (ForceMonitor, PointMonitor, SurfaceMonitor, VolumeMonitor):
    _keepConfigUuid(_cls)
del _cls


# Hosted-window handover, log of 2026-12-18: "QObject::killTimer: Timers cannot be stopped from another thread"
# when a run ended. The worker's 500 ms QTimer lives in the worker thread; when quit() ended that thread before
# the queued stopMonitor ran, the timer was still active and _stopAfterFinalRead dropped it on the GUI thread
# (worker._timer = None), so its destructor stopped it from the wrong thread. The timer is now stopped in its
# own thread, from QThread.finished (emitted in the finishing thread; a direct connection runs there). The
# final read above still runs, as the timer reference stays until it does.
def _stopTimerInWorkerThread(worker):
    timer = getattr(worker, '_timer', None)
    if timer is not None:
        try:
            timer.stop()
        except RuntimeError:      # already deleted
            pass


_stopLeavingTimerActive = Monitor.stop


def _stopWithTimerOnItsThread(self):
    import functools
    thread, worker = self._thread, self._worker
    if thread is not None and worker is not None:
        try:
            thread.finished.connect(functools.partial(_stopTimerInWorkerThread, worker),
                                    Qt.ConnectionType.DirectConnection)
        except (RuntimeError, TypeError):
            logger.debug('Monitor %s: worker timer not hooked to its thread end', self._name, exc_info=True)
    return _stopLeavingTimerActive(self)


_stopWithTimerOnItsThread.__wrapped__ = _stopLeavingTimerActive
Monitor.stop = _stopWithTimerOnItsThread
