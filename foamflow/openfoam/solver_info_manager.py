#!/usr/bin/env python
# -*- coding: utf-8 -*-

import codecs
import glob
import io
import re
from typing import Final, TextIO, Optional
from io import StringIO
from pathlib import Path
from dataclasses import dataclass
import logging

import numpy as np
import pandas as pd
from PySide6.QtCore import Qt, QTimer, QObject, QThread, Signal

from foamflow.case_manager import CaseManager


# One solverInfo file per "Region" is updated by solver during calculation.
# By the way, there can be a region where the solverInfo is not updated.
# It is a case when there is no field to calculate since calculation is disabled in Advanced numerical condition.
# (Typically in solid region when energy equation is configured not to be solved)
# When identifying these changing files, once a file in a region is detected as changing, charting can start.
# Yet we need to wait for a while until the writing is settled.
CHANGING_FILE_CHEKING_THRESHOLD_COUNT: Final[int] = 2


# "solverInfo.dat" sample
#   It is tab separated yet has spaces in it.
"""
# Solver information
# Time          	U_solver        	Ux_initial      	Ux_final        	Ux_iters        	Uy_initial      	Uy_final        	Uy_iters        	Uz_initial      	Uz_final        	Uz_iters        	U_converged
0.0120482       	DILUPBiCGStab	1.00000000e+00	8.58724200e-08	1	1.00000000e+00	5.78842110e-14	1	1.00000000e+00	6.57355850e-14	1	false
0.0265769       	DILUPBiCGStab	3.66757700e-01	2.17151110e-13	1	9.06273050e-01	3.18900850e-13	1	3.76387760e-01	3.48509970e-13	1	false
0.0439595       	DILUPBiCGStab	2.31957720e-02	2.67950170e-08	1	5.38653860e-01	3.35496420e-13	1	3.79282860e-02	5.53125350e-08	1	false
...
"""

mrRegexPattern = r'(?P<rname>[^/\\]+)[/\\]solverInfo_\d+[/\\](?P<time>[0-9]+(?:\.[0-9]+)?)[/\\]solverInfo(?:_(?P<dup>[0-9]+(?:\.[0-9]+)?))?\.dat'
srRegexPattern = r'[/\\]solverInfo_\d+[/\\](?P<time>[0-9]+(?:\.[0-9]+)?)[/\\]solverInfo(?:_(?P<dup>[0-9]+(?:\.[0-9]+)?))?\.dat'


logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


@dataclass
class _SolverInfo:
    rname: str
    time: float
    dup: str
    size: int
    path: Path
    f: Optional[TextIO]


def readCompleteLineOnly(f):
    line = f.readline()
    if line.endswith('\n'):
        if hasattr(f, 'incompleteLine'):
            line = f.incompleteLine + line
            f.incompleteLine = ''
        return line
    else:
        if hasattr(f, 'incompleteLine'):
            f.incompleteLine += line
        else:
            f.incompleteLine = line
        return ''


def readOutFile(f: TextIO):
    lines = ''

    while line := readCompleteLineOnly(f):
        if not hasattr(f, 'residualHeader'):  # Initial State
            if not line.startswith(('# Solver information', '# Residuals')):
                raise RuntimeError
            f.residualHeader = None
        elif not f.residualHeader:  # Waiting residual header
            if len(names := line.split()) < 2: continue  # FF-0908: a bare '#' line is no header; keep waiting
            names.pop(0)  # remove '#' from the list
            if names[0] != 'Time':
                raise RuntimeError
            f.residualHeader = names
        else:  # Parse residuals
            lines += line

    if hasattr(f, 'residualHeader'):
        return lines, f.residualHeader
    else:
        return lines, None


def mergeDataFrames(data: [pd.DataFrame]):
    merged = None
    for df in data:
        if df is None:
            continue
        
        if merged is None:
            merged = df
        else:
            left_on = {'Time', *(merged.columns.values.tolist())}
            right_on = {'Time', *(df.columns.values.tolist())}
            on = list(left_on.intersection(right_on))

            # "merge" rather than "concat" should be used because of multi-region cases
            merged = pd.merge(merged, df, how='outer', on=on)
            merged = merged.sort_values(by='Time')

    return merged


_STDOUT_TIME_RE = re.compile(
    r'^\s*Time\s*=\s*(?P<time>[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)(?:\s*[A-Za-z]\w*)?\s*$'  # D-CAD
)
_STDOUT_RESIDUAL_RE = re.compile(
    r'Solving for\s+(?P<field>[A-Za-z0-9_.:-]+),\s+'
    r'Initial residual\s*=\s*(?P<initial>[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)'
)


_STDOUT_READ_CHUNK: Final[int] = 4 * 1024 * 1024


class StdoutResidualParser:
    """Initial residuals from a solver's stdout.log, parsed incrementally (FRZ-18).

    Each `feed()` reads only the bytes appended since the last call. A partial
    last line is held back and parsed again once its newline arrives; `frame()`
    still counts it, so a snapshot equals a full parse of the same bytes. A file
    that shrank or was replaced (another file id) is parsed again from byte 0.
    """

    def __init__(self, rname: str = ''):
        self.rname = rname
        self._reset()

    def _reset(self):
        self.offset = 0
        self._fileId = None
        self._decoder = io.IncrementalNewlineDecoder(
            codecs.getincrementaldecoder('utf-8')(errors='ignore'), translate=True)
        self._partial = ''
        self._rows = []
        self._time = None
        self._row = None

    def feed(self, path: Path, opener=open) -> bool:
        """Parse what was appended to `path`; True if any byte was read."""
        try:
            st = path.stat()
        except OSError:
            return False
        fileId = (st.st_dev, st.st_ino)
        if st.st_size < self.offset or (self._fileId is not None and fileId != self._fileId):
            self._reset()          # truncated or rotated: start again
        self._fileId = fileId
        if st.st_size == self.offset:
            return False

        read = False
        with opener(path, 'rb') as f:
            f.seek(self.offset)
            while data := f.read(_STDOUT_READ_CHUNK):
                read = True
                self.offset += len(data)
                lines = (self._partial + self._decoder.decode(data)).split('\n')
                self._partial = lines.pop()
                for line in lines:
                    self._parseLine(line)
        return read

    def _parseLine(self, line, state=None):
        rows, time, row = state if state is not None else (self._rows, self._time, self._row)
        time_match = _STDOUT_TIME_RE.match(line)
        if time_match:
            if row and len(row) > 1:
                rows.append(row)
            time = float(time_match.group('time'))
            row = {'Time': time}
        elif time is not None:
            residual_match = _STDOUT_RESIDUAL_RE.search(line)
            if residual_match:
                field = residual_match.group('field')
                column = _stdoutColumn(line, self.rname, field)  # MONa: the line's own region prefix wins
                row.setdefault(column, float(residual_match.group('initial')))  # A3-08: first solve, as v13 residuals
        if state is not None:
            return rows, time, row
        self._time, self._row = time, row
        return None

    def frame(self) -> Optional[pd.DataFrame]:
        rows, time, row = self._rows, self._time, self._row
        if self._partial:
            # The held-back last line counts as a full parse would count it;
            # it is parsed again once complete. Parse it on copies.
            rows, time, row = self._parseLine(
                self._partial, (list(rows), time, dict(row) if row is not None else None))
        if row and len(row) > 1:
            rows = rows + [row]

        if not rows:
            return None

        df = pd.DataFrame(rows)
        df = df.groupby('Time', as_index=False).last()
        df.set_index('Time', inplace=True)
        return df.sort_index()


def readStdoutResiduals(path: Path, rname: str = '') -> Optional[pd.DataFrame]:
    if not path.is_file():
        return None

    parser = StdoutResidualParser(rname)
    parser.feed(path)
    return parser.frame()


def readExistingResiduals(casePath: Path, regions: [str], residualFunctions=None) -> Optional[pd.DataFrame]:
    worker = Worker(casePath, regions, residualFunctions)
    data = []

    for solver_info in worker.getInfoFiles().values():
        df = worker._getDataFrame(solver_info.rname, solver_info.path)
        if df is not None and not df.empty:
            data.append(df)

    merged = mergeDataFrames(data)
    if merged is not None and not merged.empty:
        return merged

    return readStdoutResiduals(casePath / 'stdout.log', regions[0] if len(regions) > 1 else '')


def updateData(target, source):
    if target is None:
        return source
    else:
        # Drop obsoleted rows.
        # Dataframes should be kept PER REGION because of this dropping.
        # If dataframes of regions are merged, updated data in other regions can be lost.
        if (time := source.first_valid_index()) is None: return target  # FF-0908: header-only file, no rows
        filtered = target[target.index < time]
        return mergeDataFrames([filtered, source])


class Worker(QObject):
    start = Signal()
    stop = Signal()
    updateResiduals = Signal()
    residualsUpdated = Signal(pd.DataFrame)
    flushed = Signal()

    def __init__(self, casePath: Path, regions: [str], residualFunctions=None):
        super().__init__()

        self.casePath = casePath
        self.mrGlobPattern = casePath / 'postProcessing' / '*' / 'solverInfo_*' / '*' / 'solverInfo*.dat'
        self.srGlobPattern = casePath / 'postProcessing' / 'solverInfo_*' / '*' / 'solverInfo*.dat'

        self.regions = regions
        self.residualFunctions = dict(residualFunctions or {})
        self.changingFiles = None
        self.data = None

        self.collectionReady = 0

        self.infoFiles = None
        self.stdoutFallbackSize = -1
        self.stdoutFallbackData = None
        self.stdoutParser = None

        self.timer = None
        self.running = False

        self.start.connect(self.startRun, type=Qt.ConnectionType.QueuedConnection)
        self.stop.connect(self.stopRun, type=Qt.ConnectionType.QueuedConnection)

    def startRun(self):
        if self.running:
            return

        self.running = CaseManager().isRunning()

        self.collectionReady = 0

        self.changingFiles = {r: None for r in self.regions}
        self.data = {r: None for r in self.regions}
        self.stdoutFallbackSize = -1
        self.stdoutFallbackData = None
        self.stdoutParser = None

        if self.running:
            # Get current snapshot of info files
            self.infoFiles = self.getInfoFiles()

            self.timer = QTimer()
            self.timer.setInterval(500)
            self.timer.timeout.connect(self.process)
            self.timer.start()
        else:
            self.infoFiles = {}
            self.process()
            self.stopRun()
            self.flushed.emit()

    def stopRun(self):
        if self.running:
            self.timer.stop()

        self.process()

        for s in self.changingFiles.values():
            if s is not None and s.f is not None:  # "s" or "s.f" could remain "None" if the solver stops by error as soon as it starts
                s.f.close()
        for s in (self.infoFiles or {}).values():   # FF-0807: files opened by the regular update too
            if s.f is not None and not s.f.closed:
                s.f.close()
        QThread.currentThread().quit()
        self.running = False

    def process(self):
        updatedFiles = self.getUpdatedFiles(self.infoFiles)
        if not self.infoFiles and not updatedFiles:
            if self._updateFromStdoutFallback():
                return

        for p, s in updatedFiles.items():
            if p in self.infoFiles:
                self.infoFiles[p].size = s.size
            else:
                self.infoFiles[p] = s

            if self.changingFiles[s.rname] is None or self.infoFiles[p].time > self.changingFiles[s.rname].time:
                self.changingFiles[s.rname] = self.infoFiles[p]

        if self.collectionReady < CHANGING_FILE_CHEKING_THRESHOLD_COUNT:
            collectionReady = any(self.changingFiles.values())
            if not collectionReady:
                self._updateFromStdoutFallback()
                return
            else:
                self.collectionReady += 1
                if self.collectionReady < CHANGING_FILE_CHEKING_THRESHOLD_COUNT:
                    return

                hasUpdate = False
                for s in self.infoFiles.values():
                    if s not in self.changingFiles.values():  # not-changing files
                        df = self._getDataFrame(s.rname, s.path)
                        if df is not None:
                            self.data[s.rname] = updateData(self.data[s.rname], df)

                for s in self.changingFiles.values():
                    if s is None:
                        continue

                    s.f = open(s.path, 'r')
                    updated, df = self._updateDataFromFile(self.data[s.rname], s.rname, s.f)
                    if updated:
                        self.data[s.rname] = updateData(self.data[s.rname], df)
                        hasUpdate = True

                if hasUpdate:
                    self.residualsUpdated.emit(mergeDataFrames(self.data.values()))

                return

        # regular update routine
        hasUpdate = False
        for s in updatedFiles.values():
            info = self.infoFiles[s.path]
            if info.f is None:
                # FF-0807: a file that appeared after the collection (another region's, or a new segment that
                # replaces the changing file) was never opened; it is read from its start like the others were.
                info.f = open(info.path, 'r')
            updated, df = self._updateDataFromFile(self.data[s.rname], s.rname, info.f)
            if updated:
                self.data[s.rname] = df
                hasUpdate = True

        if hasUpdate:
            self.residualsUpdated.emit(mergeDataFrames(self.data.values()))

    def _updateFromStdoutFallback(self) -> bool:
        stdout = self.casePath / 'stdout.log'
        if not stdout.is_file():
            return False

        size = stdout.stat().st_size
        if size == self.stdoutFallbackSize:
            return False

        # v13 cases may not generate solverInfo function-object files. The
        # solver still writes residuals to stdout.log, so keep the live plot
        # useful even when postProcessing/solverInfo is absent or a run crashes.
        # FRZ-18: parse only the bytes appended since the last tick.
        if self.stdoutParser is None:
            self.stdoutParser = StdoutResidualParser(self.regions[0] if len(self.regions) > 1 else '')
        self.stdoutParser.feed(stdout)
        df = self.stdoutParser.frame()
        self.stdoutFallbackSize = size
        if df is None or df.empty:
            return False

        self.stdoutFallbackData = df
        self.residualsUpdated.emit(df)
        return True

    def getUpdatedFiles(self, current: {Path: _SolverInfo}) -> {Path: _SolverInfo}:
        infoFiles = self.getInfoFiles()

        updatedFiles = {}

        for p, s in infoFiles.items():
            if (p not in current) or (s.size != current[p].size):
                updatedFiles[p] = s

        return updatedFiles

    def _getInfoFilesMultiRegion(self) -> {Path: _SolverInfo}:
        mrFiles = [((p := Path(pstr)), p.stat().st_size) for pstr in glob.glob(str(self.mrGlobPattern))]
        infoFiles = {}
        for path, size in mrFiles:
            m = re.search(mrRegexPattern, str(path))
            if m is None or m.group('rname') not in self.regions:   # FF-0908: not a time folder
                continue
            infoFiles[path] = _SolverInfo(m.group('rname'), float(m.group('time')), m.group('dup'), size, path, None)
        return infoFiles

    def _getInfoFilesSingleRegion(self) -> {Path: _SolverInfo}:
        srFiles = [((p := Path(pstr)), p.stat().st_size) for pstr in glob.glob(str(self.srGlobPattern))]
        infoFiles = {}
        for path, size in srFiles:
            if (m := re.search(srRegexPattern, str(path))) is None: continue  # FF-0908: not a time folder
            infoFiles[path] = _SolverInfo('', float(m.group('time')), m.group('dup'), size, path, None)
        return infoFiles

    def getInfoFiles(self) -> {Path: _SolverInfo}:
        if len(self.regions) > 1:
            infoFiles = self._getInfoFilesMultiRegion()
        else:
            infoFiles = self._getInfoFilesSingleRegion()
        infoFiles.update(self._getV13ResidualsFiles())
        # Drop obsoleted info file, which has newer info file in the same directory
        newerFiles = [p.parent for p, s in infoFiles.items() if s.dup is not None]
        infoFiles = {p: s for p, s in infoFiles.items() if s.dup is not None or s.path.parent not in newerFiles}

        infoFiles = dict(sorted(infoFiles.items(), key=lambda x: (x[1].rname, x[1].time)))

        return infoFiles

    def update(self):
        self.residualsUpdated.emit(mergeDataFrames(self.data.values()))

    def _updateDataFromFile(self, target: pd.DataFrame, rname: str, f: TextIO) -> (bool, pd.DataFrame):
        lines, names = readOutFile(f)
        if not lines:
            return False, target

        names, columns = self._getHeader(names, rname)

        stream = StringIO(lines)
        df = pd.read_csv(stream, sep=r'\s+', names=names, dtype={'Time': np.float64})[columns]
        stream.close()

        df.set_index('Time', inplace=True)

        return True, updateData(target, df)

    def _getDataFrame(self, rname, path) -> Optional[pd.DataFrame]:
        with path.open(mode='r') as f:
            f.readline()  # skip '# Solver information' comment
            names = f.readline().split()  # read header
            if len(names) < 2:   # FF-0908: no header yet, or only the '#' of a partly flushed one
                return None

            names.pop(0)  # remove '#' from the list
            if names[0] != 'Time':
                raise RuntimeError

            names, columns = self._getHeader(names, rname)

            df = pd.read_csv(f, sep=r'\s+', names=names, dtype={'Time': np.float64}, skiprows=0)[columns]
            df.set_index('Time', inplace=True)
            return df

    def _getResidualHeader(self, names: [str], rname: str):
        header = names.copy()
        columns = [names[0]]     # Time
        for i in range(1, len(names)):
            if names[i].endswith('_initial'):
                header[i] = names[i][:-8]
                columns.append(header[i])

        if rname != '':
            header = [k if k == 'Time' else rname + ':' + k for k in header]
            columns = [k if k == 'Time' else rname + ':' + k for k in columns]

        return header, columns

    def _getHeader(self, names: [str], rname: str):
        """Pick the parser for the layout the header line carries.

        ESI ``solverInfo`` writes ``Ux_initial``, ``Ux_final``, ``Ux_iters``
        per component and only the ``_initial`` columns are residuals.
        v13 ``residuals`` writes one bare column per valid component
        holding the initial residual (``residualsTemplates.C:34-55`` and
        ``:79``), so every column after ``Time`` is kept.
        """
        if any(n.endswith('_initial') for n in names[1:]):
            return self._getResidualHeader(names, rname)
        return self._getV13ResidualHeader(names, rname)

    def _getV13ResidualHeader(self, names: [str], rname: str):
        header = names.copy()
        if rname != '':
            header = [k if k == 'Time' else rname + ':' + k for k in header]
        return header, header.copy()

    def _getV13ResidualsFiles(self) -> {Path: _SolverInfo}:
        """Find the files of the residuals monitors this case configures.

        v13 writes ``[<region>/]<functionName>/<time>/residuals.dat``
        (``logFiles.C:42-44``, ``writeFile.C:49-69``). The directory is
        the monitor's instance name, which is user text, so the file
        cannot be found by shape; the caller names the instances.
        """
        infoFiles = {}
        postProcessing = self.casePath / 'postProcessing'
        for functionName, rname in self.residualFunctions.items():
            if rname not in self.regions:
                continue
            base = postProcessing / rname if rname else postProcessing
            pattern = str(Path(glob.escape(str(base / functionName)))
                          / '*' / V13_RESIDUALS_FILE)
            for pstr in glob.glob(pattern):
                path = Path(pstr)
                try:
                    time = float(path.parent.name)
                except ValueError:
                    continue
                infoFiles[path] = _SolverInfo(
                    rname, time, None, path.stat().st_size, path, None)
        return infoFiles


# A3-01: stopCollecting() runs on the GUI thread and waits for the worker at
# most this long (the same bounded-wait pattern as monitor.py, FRZ-19/STB-15).
STOP_WAIT_MS: Final[int] = 1000

# Abandoned (thread, worker) pairs.  A QThread object must outlive its running
# thread (destroying it while it runs aborts the process), so a pair whose
# thread did not stop within STOP_WAIT_MS is kept here until it has finished;
# _pruneAbandoned drops finished ones.
_abandoned = set()


def _pruneAbandoned():
    for pair in [p for p in _abandoned if p[0].isFinished()]:
        _abandoned.discard(pair)


class SolverInfoManager(QObject):
    residualsUpdated = Signal(pd.DataFrame)
    flushed = Signal()

    def __init__(self):
        super().__init__()

        self.worker = None
        self.thread = None

    def startCollecting(self, casePath: Path, regions: [str], functions=None):
        if self.thread is not None:
            self.stopCollecting()

        if not casePath.is_absolute():
            raise AssertionError

        self.thread = QThread()
        self.worker = Worker(casePath, regions, functions)

        self.worker.moveToThread(self.thread)

        self.worker.residualsUpdated.connect(self.residualsUpdated, type=Qt.ConnectionType.QueuedConnection)
        self.worker.flushed.connect(self.flushed, type=Qt.ConnectionType.QueuedConnection)

        self.thread.start()

        self.worker.start.emit()

    def stopCollecting(self):
        if self.thread is None:
            return

        _pruneAbandoned()
        thread, worker = self.thread, self.worker
        self.worker = None
        self.thread = None

        worker.stop.emit()
        # usually 1ms is sufficient, yet delay over 500ms was seen once
        if thread.wait(STOP_WAIT_MS):
            return

        # A3-01: the worker is still busy (a slow read ahead of the queued
        # stop).  Never drop a running QThread: disconnect the worker so it
        # can no longer reach the chart, and park the pair until its thread
        # ends (Worker.stopRun quits the thread once the stop is processed).
        logger.warning('Residual collector did not stop within %d ms; parking its thread until it ends',
                       STOP_WAIT_MS)
        for signal in (worker.residualsUpdated, worker.flushed):
            try:
                signal.disconnect()
            except (RuntimeError, TypeError):
                logger.debug('Residual collector: nothing to disconnect', exc_info=True)
        _abandoned.add((thread, worker))

    def updateResiduals(self):
        if self.thread is None:
            raise FileNotFoundError

        self.worker.updateResiduals.emit()


# v13 `residuals` resets its log-file name to its type name
# (`residuals.C:78`), so every instance writes this one file name.
V13_RESIDUALS_FILE: Final[str] = 'residuals.dat'


def residualFunctionObjects() -> dict:
    """functionName -> region of every residuals monitor in CoreDB.

    These are the instance names the controlDict writer emits, and on v13
    they are the only residual files a case can have: the automatic
    ``solverInfo_<n>`` objects are not written for that backend.
    """
    from foamflow.base.monitor.monitor import MonitorManager
    return {m.monitorBase.functionName: m.region
            for m in MonitorManager.getFunctionObjectMonitors()
            if m.functionObjectKey == 'residuals'}


# MONa (APP_API_RUN_MONITORING_AUDIT_2026-11-18 section 2): the stdout fallback
# labelled every residual with the first region's name. OpenFOAM 13 foamMultiRun
# prefixes each line a region writes with that region's name (regionSolvers.C:
# 156-193), so a prefixed line is labelled with its own region; an unprefixed
# line keeps the parser's region (single-region runs: none).
_STDOUT_REGION_PREFIX_RE = re.compile(r'^\s*(?P<region>[A-Za-z_][\w.\-]*)\s+[A-Za-z_]\w*:\s+Solving for\s')


def _stdoutColumn(line: str, rname: str, field: str) -> str:
    prefix = _STDOUT_REGION_PREFIX_RE.match(line)
    region = prefix.group('region') if prefix else rname
    return f'{region}:{field}' if region else field


# FF-0265 (owner decision 2026-11-20: keep, documented). StdoutResidualParser._parseLine
# keeps, per field and time step, the initial residual of the FIRST solve of that field
# (``row.setdefault`` above; later solves in the same time step, such as the PIMPLE outer
# correctors' or the p corrector solves, are not recorded). This is what OpenFOAM 13's own
# residuals function object writes: src/functionObjects/utilities/residuals/
# residualsTemplates.C:79 ``sp.first().initialResidual()``, so the stdout plot and a
# residuals-file plot agree. Pinned by tests/test_fix_g1_residual_first_solve.py.


# FF-0908: the file-name patterns, widened. OpenFOAM 13 names a function object's time folder (and a
# restarted file's ``_<time>`` suffix) by a time name in general format, so ``1e-05`` is as valid as
# ``0.001``; the patterns declared at the top of this module accept only fixed-format names and match a
# prefix of the path. They are rebound here, after every use is defined; the uses look them up at call time.
_TIME_NAME = r'[-+]?[0-9]+(?:\.[0-9]*)?(?:[eE][-+]?[0-9]+)?'
mrRegexPattern = (r'(?P<rname>[^/\\]+)[/\\]solverInfo_\d+[/\\](?P<time>' + _TIME_NAME
                  + r')[/\\]solverInfo(?:_(?P<dup>' + _TIME_NAME + r'))?\.dat$')
srRegexPattern = (r'[/\\]solverInfo_\d+[/\\](?P<time>' + _TIME_NAME
                  + r')[/\\]solverInfo(?:_(?P<dup>' + _TIME_NAME + r'))?\.dat$')
