#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Results > Plots page (R6-T1..T7).

Tabs: XY | History | Histogram | FFT
  XY        line/rake probe of any fields vs arc-length or x/y/z,
            cumulative option, CSV + OpenFOAM-profile export
  History   any postProcessing/**/*.dat overlay, live refresh while solving
  Histogram field distribution over the internal mesh, bins control, CSV
  FFT       spectrum of any history column (Hann/none, Hz or period)
"""
import logging
from pathlib import Path

import numpy as np
import pandas as pd
import qasync
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFileDialog, QFormLayout,
                               QGroupBox, QHBoxLayout, QLabel,
                               QInputDialog, QLineEdit, QMessageBox, QPushButton, QSpinBox,
                               QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from foamflow.base.render.plot_math import (arcLength, cumulativeAlong, fftAmplitude,
                                            isUniformDt,
                                            writeOpenFoamTable)
from foamflow.services.results import result_files
from foamflow.openfoam.openfoam_reader import OpenFOAMReader
from foamflow.openfoam.post_processing.post_file_reader import readOutputSeries, readPostFile  # noqa: F401
from foamflow.app import app

logger = logging.getLogger(__name__)


def _showPlot(title, data, logY=False):
    """Send a plotted chart to a fresh dock tab next to Console/Mesh/
    Residuals/Monitor. Returns the dock (or None if there is no window yet)."""
    window = app.window
    if window is None:
        return None
    return window.openPlotDock(title, data, logY)


def _vec3(text, default=(0.0, 0.0, 0.0)):
    """W4 PLOT G5: the results().plots parser; a malformed or wrong-arity point
    raises ValueError (it used to fall back to ``default`` silently). ``default``
    is kept for the callers' signature only."""
    from foamflow.services.results_api.plots import vec3_or_raise
    return vec3_or_raise(text)


# D-PLOT2 2b (the owner's yes, 2026-11-19, FF-0491): the old plot export dialog
# (PlotExportDialog), its _range helper and _exportPlotData are removed; the Plots editor
# exports the same files: workspace.plot_editor.export_data (csv, txt) and .export_image
# (parity: tests/test_app_def_plot2_parity.py::test_2b_*).
# These comment lines hold its place so that the register-cited line
# numbers further down this file do not move.
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
# D-PLOT2 2b: _exportPlotData (old export dialog path) stood here; removed, lines kept as comments so later lines do not move.
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#


# R11.14 A2 switch (FF-1116l): the Plots page no longer reads the case in the window.
# ``_plotVolume`` (appended at the end of this file) gives the volume volume_ops holds
# (the time cache in local mode, the data server in server mode) and ``_askVolume``
# runs probe.line / plot.frame / plot.patches where it is held (G9 region rule
# 'case', D-17 None = the latest time).  These comment lines hold the place of the
# old window read (``_readInternalMesh``) so the register-cited line numbers below
# do not move.
#


# ====================================================================== #
# XY tab (R6-T2, T6, T7)
# ====================================================================== #
class XyTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)

        box = QGroupBox(self.tr('Sample line / rake'))
        form = QFormLayout(box)
        self._p1 = QLineEdit('0,0,0')
        self._p1.setObjectName('p1')
        self._p2 = QLineEdit('1,0,0')
        self._p2.setObjectName('p2')
        form.addRow(self.tr('Point 1 (x,y,z)'), self._p1)
        form.addRow(self.tr('Point 2 (x,y,z)'), self._p2)
        self._n = _checks.CheckedSpin(minimum=2, maximum=100000)
        self._n.setObjectName('n')
        self._n.setValue(100)
        form.addRow(self.tr('Samples (N)'), self._n)
        self._fields = QLineEdit('')
        self._fields.setObjectName('fields')
        self._fields.setPlaceholderText(self.tr('field names, comma separated (empty = all)'))
        form.addRow(self.tr('Fields'), self._fields)
        self._xAxis = QComboBox()
        self._xAxis.setObjectName('xAxis')
        for label, value in ((self.tr('Arc length'), 'arc'), ('x', 'x'), ('y', 'y'), ('z', 'z')):
            self._xAxis.addItem(label, value)
        form.addRow(self.tr('X axis'), self._xAxis)
        self._cumulative = WrapCheckBox(self.tr('Cumulative sum along axis'))
        self._cumulative.setObjectName('cumulative')
        form.addRow(self._cumulative)
        self._logY = QCheckBox(self.tr('Log Y axis'))
        self._logY.setObjectName('logY')
        form.addRow(self._logY)
        layout.addWidget(box)

        # D-PLOT2 2a (the owner's yes, FF-0491): From Rake..., Plot, Export Plot and Export OpenFOAM Profile buttons are removed; the Plots
        # editor does it (workspace.plot_editor.*; parity: tests/test_app_def_plot2_parity.py).
        # These comment lines hold its place so that the register-cited line
        # numbers further down this file do not move.
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #

        self._hint = QLabel(self.tr('Define a line and press Plot. The line is probed '
                                    'through the Results workspace time shown below; the '
                                    'result opens as a new chart tab in the dock panel.'))
        self._hint.setWordWrap(True)
        layout.addWidget(self._hint)
        self._timeLabel = wrapLabel(_timeText(self, None))
        layout.addWidget(self._timeLabel)
        layout.addStretch(1)
        self._data: pd.DataFrame = None
        self._time = None
        self._plotCount = 0

    def showEvent(self, event):
        super().showEvent(event)
        # D-PLOT2 2c: the old Pick buttons are gone; the Plots editor's Pick (results.plots.line.pickP1/P2) picks

    def setWorkspaceTime(self, time):   # D-17: str or float; None = latest
        self._time = None if time is None else str(time)
        self._timeLabel.setText(_timeText(self, self._time))

    def workspaceTime(self):
        return self._time

    # D-PLOT2 2a (the owner's yes, FF-0491): From Rake... (_fromRake) and the tab's own Plot (_plot) are removed; the Plots
    # editor does it (workspace.plot_editor.*; parity: tests/test_app_def_plot2_parity.py).
    # These comment lines hold its place so that the register-cited line
    # numbers further down this file do not move.
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #

    async def _probe(self) -> pd.DataFrame:
        # FF-1115z (R11.14 A2.4 P5): the probe runs where volume_ops holds the mesh
        # ('probe.line', the same columns as the results API, FF-0820 names).
        # FF-1116l (A2 switch): the volume volume_ops holds, the G9 region rule there.
        region = ''.join(_regionArg(self))
        volume = await _plotVolume(self._time, region)
        p1 = np.array(_vec3(self._p1.text()))
        p2 = np.array(_vec3(self._p2.text(), (1, 0, 0)))
        n = _checks.lineSamples(p1, p2, self._n.value())   # PLT-08
        pts = p1[None, :] + (p2 - p1)[None, :] * np.linspace(0, 1, n)[:, None]

        wanted = [f.strip() for f in self._fields.text().split(',') if f.strip()]
        res = await _askVolume('probe.line', {'points': pts, 'wanted': wanted},   # FA-A57-7: off the GUI thread
                               volume, region)
        valid = np.asarray(res.value['valid'], dtype=bool)
        columns = dict(zip(res.value['names'], res.value['columns']))

        axis = self._xAxis.currentData()
        if axis == 'arc':
            x = arcLength(pts)
            xLabel = 's'
        else:
            x = pts[:, {'x': 0, 'y': 1, 'z': 2}[axis]]
            xLabel = axis

        # R11.14 A2.4 P5: these comment lines hold the place of the probe code that moved
        # to volume_ops (probe.line), so the register-cited line numbers below do not move.
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        data = pd.DataFrame(columns, index=pd.Index(x, name=xLabel))[valid]
        if self._cumulative.isChecked():
            for c in data.columns:
                xs, cum = cumulativeAlong(data.index.to_numpy(), data[c].to_numpy())
                data = data.copy()
                data[c] = pd.Series(cum, index=xs)
        return data

    # D-PLOT2 2a (the owner's yes, FF-0491): Export Plot / Export OpenFOAM Profile (_exportPlot, _exportProfile) are removed; the Plots
    # editor does it (workspace.plot_editor.*; parity: tests/test_app_def_plot2_parity.py).
    # These comment lines hold its place so that the register-cited line
    # numbers further down this file do not move.
    #
    #
    #
    #
    #
    #
    #
    #


# ====================================================================== #
# History tab (R6-T3)
# ====================================================================== #
class HistoryTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)

        left = QVBoxLayout(); layout.addLayout(left, stretch=1)
        self._tree = QTreeWidget()
        self._tree.setHeaderLabel(self.tr('postProcessing'))
        self._tree.setSelectionMode(QTreeWidget.SelectionMode.ExtendedSelection)
        left.addWidget(self._tree)
        refreshButton = QPushButton(self.tr('Rescan'))
        refreshButton.setObjectName('initRefreshButton')
        refreshButton.clicked.connect(self._scan)
        left.addWidget(refreshButton)
        # D-PLOT2 2a (the owner's yes, FF-0491): Plot selected and Export Plot buttons are removed; the Plots
        # editor does it (workspace.plot_editor.*; parity: tests/test_app_def_plot2_parity.py).
        # These comment lines hold its place so that the register-cited line
        # numbers further down this file do not move.
        #
        #
        #
        #
        self._live = QCheckBox(self.tr('Live refresh (2 s)'))
        self._live.setObjectName('live')
        self._live.toggled.connect(self._toggleLive)
        left.addWidget(self._live)
        # 'left' joined its layout above, while still empty (layout_items.py)

        self._timer = QTimer(self)
        self._timer.setInterval(2000)
        self._timer.timeout.connect(self._refresh)
        self._selectedPaths = []
        self._dock = None
        self._data = None
        self._plotCount = 0
        self._scan()

    def selectedPaths(self):
        return [item.data(0, Qt.ItemDataRole.UserRole)
                for item in self._tree.selectedItems()
                if item.data(0, Qt.ItemDataRole.UserRole)]

    def _scan(self):
        self._tree.clear()
        root = result_files.post_processing_root()
        if not root.is_dir():
            return
        seen = set()   # D-15: one item per quantity, not per restart segment
        for path in result_files.series_paths(root):
            if path.suffix in ('.dat', '.csv') or (path.is_file() and path.suffix == ''):
                if not path.is_file() or _quantityLabel(root, path) in seen:
                    continue
                seen.add(_quantityLabel(root, path))
                item = QTreeWidgetItem([_quantityLabel(root, path)])
                item.setData(0, Qt.ItemDataRole.UserRole, str(path))
                self._tree.addTopLevelItem(item)

    def _buildData(self):
        paths = self.selectedPaths() or self._selectedPaths
        if not paths:
            return None
        self._selectedPaths = paths
        data, self._failed = _historyData(result_files.post_processing_root(), [str(result_files.case_path(p)) for p in paths])   # FF-1119o
        return data

    # D-PLOT2 2a (the owner's yes, FF-0491): Plot selected (_plot) is removed; the Plots
    # editor does it (workspace.plot_editor.*; parity: tests/test_app_def_plot2_parity.py).
    # These comment lines hold its place so that the register-cited line
    # numbers further down this file do not move.
    #
    #
    #
    #
    #
    #

    def _refresh(self):
        """Live-mode tick: update the most recent History dock in place rather
        than spawning a fresh tab every two seconds."""
        if self._dock is None:
            return
        data = _liveData(self)   # FA-A54-1: the editor's frame when the editor drew the dock
        if data is None:
            return
        try:
            self._dock.updateData(_shownNames(data))   # RG-124: the chart shows plain names
            self._data = data
        except RuntimeError:
            # The dock tab was closed by the user — stop refreshing it.
            self._dock = None
            self._timer.stop()
            self._live.setChecked(False)

    def hideEvent(self, event):
        # FA-A62-4: no re-reading of postProcessing while the tab is not on screen
        super().hideEvent(event)
        self._timer.stop()

    def showEvent(self, event):
        super().showEvent(event)
        if self._live.isChecked() and self._dock is not None:
            self._timer.start()

    def _toggleLive(self, on):
        if on:
            if self._dock is None:
                _requestEditorPlot(self)   # D-PLOT2 2a: the Plots editor holding the tab plots
            self._timer.start()
        else:
            self._timer.stop()

    # D-PLOT2 2a (the owner's yes, FF-0491): Export Plot (_exportPlot) is removed; the Plots
    # editor does it (workspace.plot_editor.*; parity: tests/test_app_def_plot2_parity.py).
    # These comment lines hold its place so that the register-cited line
    # numbers further down this file do not move.


# ====================================================================== #
# Histogram tab (R6-T4)
# ====================================================================== #
class HistogramTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self._field = QLineEdit('p')
        self._field.setObjectName('field')
        form.addRow(self.tr('Field'), self._field)
        self._bins = _checks.CheckedSpin(minimum=2, maximum=1000)
        self._bins.setObjectName('bins')
        self._bins.setValue(32)
        form.addRow(self.tr('Bins'), self._bins)
        layout.addLayout(form)
        # D-PLOT2 2a (the owner's yes, FF-0491): Plot and Export Plot buttons are removed; the Plots
        # editor does it (workspace.plot_editor.*; parity: tests/test_app_def_plot2_parity.py).
        # These comment lines hold its place so that the register-cited line
        # numbers further down this file do not move.
        #
        #
        #
        #
        #
        #
        #
        self._timeLabel = wrapLabel(_timeText(self, None))
        layout.addWidget(self._timeLabel)
        layout.addStretch(1)
        self._data = None
        self._time = None
        self._plotCount = 0

    setWorkspaceTime = XyTab.setWorkspaceTime
    workspaceTime = XyTab.workspaceTime

    # D-PLOT2 2a (the owner's yes, FF-0491): the histogram tab's own Plot (_plot) is removed; the Plots
    # editor does it (workspace.plot_editor.*; parity: tests/test_app_def_plot2_parity.py).
    # These comment lines hold its place so that the register-cited line
    # numbers further down this file do not move.
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #

    # D-PLOT2 2a: Export Plot (_exportPlot) is removed (the Plots editor does it)
    #


# ====================================================================== #
# FFT tab (R6-T5)
# ====================================================================== #
class FftTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        form = QFormLayout(); layout.addLayout(form)
        self._file = QLineEdit()
        self._file.setObjectName('file')
        self._file.setPlaceholderText(self.tr('postProcessing .dat file'))
        browse = QPushButton(self.tr('Browse...'))
        browse.setObjectName('fftBrowse')
        browse.clicked.connect(self._browse)
        fileRow = QHBoxLayout()
        fileRow.addWidget(self._file)
        fileRow.addWidget(browse)
        form.addRow(self.tr('Series file'), fileRow)
        self._column = QLineEdit()
        self._column.setObjectName('column')
        self._column.setPlaceholderText(self.tr('column name (empty = first column)'))
        form.addRow(self.tr('Column'), self._column)
        self._window = QComboBox()
        self._window.setObjectName('window')
        self._window.addItem(self.tr('None'), 'none')
        self._window.addItem('Hann', 'hann')
        form.addRow(self.tr('Window'), self._window)
        self._output = QComboBox()
        self._output.setObjectName('output')
        self._output.addItem('Hz', 'hz')
        self._output.addItem(self.tr('Period (s)'), 'period')
        form.addRow(self.tr('X axis'), self._output)
        # 'form' joined its layout above, while still empty (layout_items.py)
        # D-PLOT2 2a (the owner's yes, FF-0491): Plot spectrum and Export Plot buttons are removed; the Plots
        # editor does it (workspace.plot_editor.*; parity: tests/test_app_def_plot2_parity.py).
        # These comment lines hold its place so that the register-cited line
        # numbers further down this file do not move.
        #
        #
        #
        #
        layout.addStretch(1)
        self._data = None
        self._plotCount = 0

    def _browse(self):
        fileName, _ = QFileDialog.getOpenFileName(
            self, self.tr('Series file'), str(result_files.post_processing_root()),
            'Data (*.dat *.csv);;All (*)')
        if fileName:
            self._file.setText(fileName)

    # D-PLOT2 (the owner's yes, 2026-11-19, FF-0491): the tab's own FFT plot (_plot) is removed;
    # the Plots editor computes the FFT (plot_editor_builder._timeSeriesFrame, workspace.plot_editor.*).
    # These comment lines hold its place so that the register-cited line
    # numbers further down this file do not move.
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #

    # D-PLOT2 2a: Export Plot (_exportPlot) is removed (the Plots editor does it)
    #


# ====================================================================== #
# W2-B helpers. Defined after the tabs so that the lines cited above keep
# their numbers; they are resolved when called, not when classes are built.
# ====================================================================== #
def _timeText(widget, time):
    """The time label of a mesh-reading tab (D-17)."""
    if time is None:
        return widget.tr('Time: latest available (no Results workspace time set)')
    return widget.tr('Time: {0}').format(time)


def _rewriteBase(path: Path):
    """``<stem>`` of a same-start-time rewrite ``<stem>_<t><suffix>``, else None."""
    from foamflow.services.results_api import _plot_frames
    return _plot_frames.rewrite_base(path)

# W4 PLOT phase B: the body that stood here now lives in
# services/results_api (one implementation with results().plots).
# These comment lines hold its place so that the register- and
# ledger-cited line numbers further down this file do not move.
#
#
#


def _quantityLabel(root: Path, path: Path) -> str:
    """``<functionDir rel>/<file>`` (D-15): ``_plot_frames.quantity_label``."""
    from foamflow.services.results_api import _plot_frames
    return _plot_frames.quantity_label(root, path)

# W4 PLOT phase B: the body that stood here now lives in
# services/results_api (one implementation with results().plots).
# These comment lines hold its place so that the register- and
# ledger-cited line numbers further down this file do not move.
#


def _historyData(root: Path, paths):
    """(frame or None, [(path, reason), ...]) for the History tab.

    One implementation with results().plots (``_plot_frames.history_data``):
    W4 PLOT G1 -- a probe outside the mesh (+-VGREAT) is a gap (NaN), not a
    value; G2 -- repeated column names are kept as ``name (2)`` instead of
    being dropped. Columns are prefixed with the function-object directory.
    """
    from foamflow.services.results_api import _plot_frames
    data, failed, _meta = _plot_frames.history_data(root, paths, reader=readOutputSeries)
    return data, failed

# W4 PLOT phase B: the body that stood here now lives in
# services/results_api (one implementation with results().plots).
# These comment lines hold its place so that the register- and
# ledger-cited line numbers further down this file do not move.
#
#
#
#
#
#
#
#


def _failedText(widget, failed):
    return widget.tr('These files could not be read and are not plotted:\n{0}').format(
        '\n'.join(f'{p}: {reason}' for p, reason in failed))


def _firstColumn(df):
    if df.empty or not len(df.columns):
        raise ValueError('The file has no data rows yet.')
    return df.columns[0]


def _cellVolumes(internal):
    """|cell volume| per cell: ``_plot_frames.cell_volumes`` (shared with the API)."""
    from foamflow.services.results_api import _plot_frames
    return _plot_frames.cell_volumes(internal)

# W4 PLOT phase B: the body that stood here now lives in
# services/results_api (one implementation with results().plots).
# These comment lines hold its place so that the register- and
# ledger-cited line numbers further down this file do not move.
#
#
#


def _histogramFrame(internal, name, bins):
    """Histogram of field ``name`` (D-16), or None when it is absent:
    ``_plot_frames.histogram_frame`` (shared with the API)."""
    from foamflow.services.results_api import _plot_frames
    return _plot_frames.histogram_frame(internal, name, bins)

# W4 PLOT phase B: the body that stood here now lives in
# services/results_api (one implementation with results().plots).
# These comment lines hold its place so that the register- and
# ledger-cited line numbers further down this file do not move.
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#


# ====================================================================== #
# WP-30: the plot editor. Everything below is appended so that the line
# numbers the register cites above this point do not move.
# ====================================================================== #

from PySide6.QtCore import Signal  # noqa: E402
from PySide6.QtWidgets import (QAbstractItemView,  # noqa: E402
                               QStackedWidget, QTableWidget, QTableWidgetItem)

from foamflow.view.results.plots import plot_paths  # noqa: E402

# editor kind -> the PlotDefinition.kind stored today
DEFINITION_KIND = {'line': 'xy', 'curve': 'curve', 'wall': 'wall',
                   'time': 'history', 'fft': 'fft', 'hist': 'histogram',
                   'scatter': 'scatter'}
KIND_LABELS = (('line', 'Along a line'), ('curve', 'Along a curve'),
               ('wall', 'Around a wall'), ('time', 'Over time'),
               ('fft', 'Frequency (FFT)'), ('hist', 'Histogram'),
               ('scatter', 'Field vs field'))
_PLOT_BUTTON = {'line': 'xyPlotButton', 'curve': 'results.plots.curve.plot',
                'wall': 'results.plots.wall.plot', 'time': 'historyPlotButton',
                'fft': 'fftPlotButton', 'hist': 'histogramPlotButton'}
IMAGE_FORMATS = (('PNG', 'png'), ('SVG', 'svg'), ('PDF', 'pdf'))
MARKERS = (('None', ''), ('Circle', 'o'), ('Square', 's'), ('Triangle', '^'), ('Cross', 'x'))

from PySide6.QtWidgets import (QButtonGroup, QFrame, QScrollArea,  # noqa: E402
                               QToolButton)

from foamflow.view.results.plots import plot_builder  # noqa: E402
from foamflow.view.results.plots.plot_editor_builder import PlotBuilderMixin  # noqa: E402


def _spec(**kwargs):
    """ExportSpec, imported by name so the results-view facade guard sees no
    import of the shell view package."""
    from foamflow.view.shell.interfaces import ExportSpec
    return ExportSpec(**kwargs)


def _probeFrame(internal, pts, x, xLabel, wanted=()):
    """Probe ``internal`` at ``pts``: ``_plot_frames.probe_frame`` (shared with the API)."""
    from foamflow.services.results_api import _plot_frames
    return _plot_frames.probe_frame(internal, pts, x, xLabel, wanted)

# W4 PLOT phase B: the body that stood here now lives in
# services/results_api (one implementation with results().plots).
# These comment lines hold its place so that the register- and
# ledger-cited line numbers further down this file do not move.
from foamflow.view.results.plots import plot_input_checks as _checks  # noqa: E402  (P3 PLT-08/10/14)
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#


class CurveTab(QWidget):
    """Plot along a curve (polyline / spline / 3-point arc) through points."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('results.plots.curve')
        layout = QVBoxLayout(self)
        form = QFormLayout(); layout.addLayout(form)
        self._shape = QComboBox()
        self._shape.setObjectName('results.plots.curve.shape')
        for label, value in ((self.tr('Spline through the points'), 'spline'),
                             (self.tr('Polyline (straight segments)'), 'poly'),
                             (self.tr('Arc (3 points)'), 'arc')):
            self._shape.addItem(label, value)
        form.addRow(self.tr('Shape'), self._shape)
        self._table = QTableWidget(0, 3)
        self._table.setObjectName('results.plots.curve.points')
        self._table.setHorizontalHeaderLabels(['x', 'y', 'z'])
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        form.addRow(self.tr('Points'), self._table)
        self._n = _checks.CheckedSpin(minimum=2, maximum=100000)
        self._n.setObjectName('results.plots.curve.n')
        self._n.setValue(200)
        form.addRow(self.tr('Points along it'), self._n)
        self._length = QLabel('')
        self._length.setObjectName('results.plots.curve.length')
        form.addRow(self.tr('Length'), self._length)
        self._fields = QLineEdit('')
        self._fields.setObjectName('results.plots.curve.fields')
        self._fields.setPlaceholderText(self.tr('field names, comma separated (empty = all)'))
        form.addRow(self.tr('Fields'), self._fields)
        self._xAxis = QComboBox()
        self._xAxis.setObjectName('results.plots.curve.xAxis')
        for label, value in ((self.tr('Arc length along the curve'), 's'),
                             (self.tr('Arc length / curve length'), 'sL'),
                             ('x', 'x'), ('y', 'y')):
            self._xAxis.addItem(label, value)
        form.addRow(self.tr('X axis'), self._xAxis)
        # 'form' joined its layout above, while still empty (layout_items.py)
        row = QHBoxLayout(); layout.addLayout(row)
        add = QPushButton(self.tr('Add point'))
        add.setObjectName('results.plots.curve.addPoint')
        add.clicked.connect(lambda: self.addPoint((0.0, 0.0, 0.0)))
        row.addWidget(add)
        remove = QPushButton(self.tr('Remove point'))
        remove.setObjectName('results.plots.curve.removePoint')
        remove.clicked.connect(self._removeSelected)
        row.addWidget(remove)
        # D-PLOT2 2a (the owner's yes, FF-0491): the curve tab's own Plot button is removed; the Plots
        # editor does it (workspace.plot_editor.*; parity: tests/test_app_def_plot2_parity.py).
        # These comment lines hold its place so that the register-cited line
        # numbers further down this file do not move.
        row.addStretch()
        # 'row' joined its layout above, while still empty (layout_items.py)
        self._timeLabel = wrapLabel(_timeText(self, None))
        layout.addWidget(self._timeLabel)
        layout.addStretch(1)
        self._data = None
        self._time = None
        self._plotCount = 0
        self.setPoints([(0.0, 0.0, 0.0), (0.5, 0.2, 0.0), (1.0, 0.0, 0.0)])
        self._table.itemChanged.connect(lambda *_: self._updateLength())

    setWorkspaceTime = XyTab.setWorkspaceTime
    workspaceTime = XyTab.workspaceTime

    def addPoint(self, xyz):
        row = self._table.rowCount()
        self._table.insertRow(row)
        for c, v in enumerate(xyz):
            self._table.setItem(row, c, QTableWidgetItem(repr(float(v))))
        self._updateLength()

    def setPoints(self, points):
        self._table.blockSignals(True)
        self._table.setRowCount(0)
        for p in points:
            self.addPoint(p)
        self._table.blockSignals(False)
        self._updateLength()

    def points(self):
        """The table's points. W4 PLOT G6: a cell that is not a finite number
        raises ValueError (it used to be plotted as 0.0); an empty cell is 0.
        Parsed by results().plots (``vec3_or_raise``) from ``pointsText``."""
        from foamflow.services.results_api.plots import vec3_or_raise
        rows = self.pointsText().split(';') if self._table.rowCount() else []
        return [tuple(vec3_or_raise(row, f'curve point {r + 1}')) for r, row in enumerate(rows)]

    def pointsText(self) -> str:
        """The stored ``points`` option; a cell that is not a number is kept
        verbatim so the shared check reports it (``malformed_cell``)."""
        return _curvePointsText(self._table)

    def pathPoints(self):
        return plot_paths.curvePoints(self.points(), self._shape.currentData(), self._n.value())

    def _removeSelected(self):
        rows = sorted({i.row() for i in self._table.selectedItems()}, reverse=True)
        for r in rows or ([self._table.rowCount() - 1] if self._table.rowCount() else []):
            self._table.removeRow(r)
        self._updateLength()

    def _updateLength(self):
        try:
            self._length.setText(f'{self.pathPoints()[1][-1]:.3f}')
        except ValueError as exc:
            self._length.setText(str(exc))

    # D-PLOT2 2a (the owner's yes, FF-0491): the curve tab's own Plot (_plot) is removed; the Plots
    # editor does it (workspace.plot_editor.*; parity: tests/test_app_def_plot2_parity.py).
    # These comment lines hold its place so that the register-cited line
    # numbers further down this file do not move.
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #

    async def _probe(self):
        volume = await _plotVolume(self._time, ''.join(_regionArg(self)))   # FF-1116l: probe.line there
        pts, s = self.pathPoints()
        axis = self._xAxis.currentData()
        x = {'s': s, 'sL': s / s[-1] if s[-1] > 0 else s,
             'x': pts[:, 0], 'y': pts[:, 1]}[axis]
        wanted = [f.strip() for f in self._fields.text().split(',') if f.strip()]
        return await _probeVolume(volume, pts, x, axis, wanted, ''.join(_regionArg(self)))


class WallTab(QWidget):
    """Plot around a wall patch: the patch cut by a plane, ordered from a
    start point, over the top or bottom first."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('results.plots.wall')
        layout = QVBoxLayout(self)
        form = QFormLayout(); layout.addLayout(form)
        self._patch = QComboBox()
        self._patch.setObjectName('results.plots.wall.patch')
        self._patch.setEditable(True)
        form.addRow(self.tr('Patch'), self._patch)
        self._normal = QComboBox()
        self._normal.setObjectName('results.plots.wall.normal')
        for label, value in (('x', 0), ('y', 1), ('z', 2)):
            self._normal.addItem(self.tr('Plane normal to {0}').format(label), value)
        self._normal.setCurrentIndex(2)
        form.addRow(self.tr('Cut plane'), self._normal)
        self._origin = QLineEdit('0,0,0')
        self._origin.setObjectName('results.plots.wall.origin')
        form.addRow(self.tr('Plane point (x,y,z)'), self._origin)
        self._start = QComboBox()
        self._start.setObjectName('results.plots.wall.start')
        for label, value in ((self.tr('Front point (min of first in-plane axis)'), 'front'),
                             (self.tr('Rear point (max of first in-plane axis)'), 'rear'),
                             (self.tr('A point I give'), 'point')):
            self._start.addItem(label, value)
        form.addRow(self.tr('Start at'), self._start)
        self._startPoint = QLineEdit('0,0,0')
        self._startPoint.setObjectName('results.plots.wall.startPoint')
        form.addRow(self.tr('Start point (x,y,z)'), self._startPoint)
        self._dir = QComboBox()
        self._dir.setObjectName('results.plots.wall.direction')
        self._dir.addItem(self.tr('Over the top first'), 'top')
        self._dir.addItem(self.tr('Under the bottom first'), 'bottom')
        form.addRow(self.tr('Direction'), self._dir)
        self._xAxis = QComboBox()
        self._xAxis.setObjectName('results.plots.wall.xAxis')
        for label, value in ((self.tr('Wetted length s'), 's'), (self.tr('s / wetted length L'), 'sL'),
                             (self.tr('Angle from the start [deg]'), 'theta'),
                             ('x', 'x'), (self.tr('x / chord'), 'xc')):
            self._xAxis.addItem(label, value)
        form.addRow(self.tr('X axis'), self._xAxis)
        self._fields = QLineEdit('')
        self._fields.setObjectName('results.plots.wall.fields')
        self._fields.setPlaceholderText(self.tr('field names, comma separated (empty = all)'))
        form.addRow(self.tr('Fields'), self._fields)
        # 'form' joined its layout above, while still empty (layout_items.py)
        row = QHBoxLayout(); layout.addLayout(row)
        scan = QPushButton(self.tr('Rescan patches'))
        scan.setObjectName('results.plots.wall.scan')
        scan.clicked.connect(self._scanPatches)
        row.addWidget(scan)
        # D-PLOT2 2a (the owner's yes, FF-0491): the wall tab's own Plot button is removed; the Plots
        # editor does it (workspace.plot_editor.*; parity: tests/test_app_def_plot2_parity.py).
        # These comment lines hold its place so that the register-cited line
        # numbers further down this file do not move.
        row.addStretch()
        # 'row' joined its layout above, while still empty (layout_items.py)
        self._timeLabel = wrapLabel(_timeText(self, None))
        layout.addWidget(self._timeLabel)
        layout.addStretch(1)
        self._data = None
        self._time = None
        self._plotCount = 0

    setWorkspaceTime = XyTab.setWorkspaceTime
    workspaceTime = XyTab.workspaceTime

    def startSpec(self):
        kind = self._start.currentData()
        return _vec3(self._startPoint.text()) if kind == 'point' else kind

    @qasync.asyncSlot()
    async def _scanPatches(self):   # PLT-11: every region (or the editor's), and say so when none
        from foamflow.services.results_api import _plot_frames
        try:   # FF-1116l: the names come from the volume volume_ops holds (R5-PLOT-02: None = latest)
            volume = await _plotVolume(self._time)
            res = await _askVolume('plot.patches', {}, volume, getattr(self, 'scanRegion', str)())
            names = list(res.value['names'])
            # (PLT-11: every region, or the editor's: plot.patches keeps
            # _plot_frames.patch_names' order and its "no repeats" rule)
            note = '' if names else self.tr('No patches found in the mesh read: type the patch name.')
        except Exception as exc:
            logger.warning('patch scan failed: %s', exc)
            names, note = None, self.tr('Patch scan failed: {0}').format(exc)
        if names is not None:
            current = self._patch.currentText()
            self._patch.clear()
            self._patch.addItems(names)
            self._patch.setEditText(current)
        getattr(self, 'onScanned', self._patch.lineEdit().setPlaceholderText)(note)

    # D-PLOT2 2a (the owner's yes, FF-0491): the wall tab's own Plot (_plot) is removed; the Plots
    # editor does it (workspace.plot_editor.*; parity: tests/test_app_def_plot2_parity.py).
    # These comment lines hold its place so that the register-cited line
    # numbers further down this file do not move.
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #

    async def _probe(self):
        from foamflow.services.results_api import _plot_frames   # G9: the patch's region
        patch = self._patch.currentText().strip()
        if not patch:
            raise ValueError(self.tr('Choose a patch.'))
        region = ''.join(_regionArg(self))   # FF-1116l: plot.frame 'wall' where the volume is held (G9)
        volume = await _plotVolume(self._time, region)
        start = self.startSpec()
        return await _frameVolume(volume, {
            'frame': 'wall', 'patch': patch, 'normal': int(self._normal.currentData()),
            'origin': list(_vec3(self._origin.text())), 'start': list(start) if isinstance(start, tuple) else start,
            'direction': self._dir.currentData(), 'xAxis': self._xAxis.currentData(),
            'wanted': [f.strip() for f in self._fields.text().split(',') if f.strip()]}, region)


def wallFrame(poly, patch, normalAxis, origin, start, direction, xAxis, wanted=()):
    """Wall-plot frame: ``_plot_frames.wall_frame`` (shared with the API; the
    path order is ``plot_paths.wallPath``, W4 PLOT G8)."""
    from foamflow.services.results_api import _plot_frames
    return _plot_frames.wall_frame(poly, patch, normalAxis, origin, start, direction, xAxis,
                                   wanted)

# W4 PLOT phase B: the body that stood here now lives in
# services/results_api (one implementation with results().plots).
# These comment lines hold its place so that the register- and
# ledger-cited line numbers further down this file do not move.
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#


class ParticleHistogramBar(QWidget):
    """Histogram data source: mesh cells (the HistogramTab below) or the
    particles of a Lagrangian cloud (count per bin of d, |U|, T or age)."""

    def __init__(self, histogram, parent=None):
        super().__init__(parent)
        self.setObjectName('results.plots.hist.source')
        self._hist = histogram
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self._source = QComboBox()
        self._source.setObjectName('results.plots.hist.sourceKind')
        self._source.addItem(self.tr('Fields (cells)'), 'cells')
        self._source.addItem(self.tr('Particles'), 'particles')
        form.addRow(self.tr('Data source'), self._source)
        self._cloud = QComboBox()
        self._cloud.setObjectName('results.plots.hist.cloud')
        form.addRow(self.tr('Cloud'), self._cloud)
        self._quantity = QComboBox()
        self._quantity.setObjectName('results.plots.hist.particleQuantity')
        for key, label in plot_paths.PARTICLE_QUANTITIES:
            self._quantity.addItem(self.tr(label), key)
        form.addRow(self.tr('Particle quantity'), self._quantity)
        layout.addLayout(form)
        # D-PLOT2 2d (the owner's yes, FF-0491): the old "Plot particles" button is removed;
        # the Plots editor's Plot draws the particle histogram (source = particles, in µm).
        # These comment lines hold its place so that the register-cited line numbers
        # further down this file do not move.
        layout.addWidget(histogram)
        self._data = None
        self._plotCount = 0
        self._source.currentIndexChanged.connect(self._sync)
        self.rescan()

    def particleClouds(self):
        """{cloud name} found in the case time directories (empty = none)."""
        from foamflow.services.results_api import _plot_frames   # G10: region clouds too
        found = set()
        if not result_files.has_case():
            return found
        root = Path(result_files.case_root())
        for t in result_files.times():
            found.update(_plot_frames.time_clouds(root, str(t)))
        return found

    def rescan(self):
        clouds = sorted(self.particleClouds())
        self._cloud.clear()
        self._cloud.addItems(clouds)
        model = self._source.model()
        item = model.item(1)
        item.setEnabled(bool(clouds))
        item.setToolTip('' if clouds else self.tr(
            'No Lagrangian cloud was found in the case time directories.'))
        if not clouds and self._source.currentData() == 'particles':
            self._source.setCurrentIndex(0)
        self._sync()

    def _sync(self):
        particles = self._source.currentData() == 'particles'
        self._cloud.setEnabled(particles)
        self._quantity.setEnabled(particles)
        # D-PLOT2 2d: no Plot particles button to enable (the editor's Plot draws particles)
        self._hist._field.setEnabled(not particles)

    def setWorkspaceTime(self, time):
        self._hist.setWorkspaceTime(time)

    def particleFrame(self):
        from foamflow.services.results_api import _plot_frames   # G10: region clouds too
        cloud = self._cloud.currentText()
        quantity = self._quantity.currentData()
        root = Path(result_files.case_root())
        times = [str(t) for t in result_files.times()]
        time = self._hist.workspaceTime() or (times[-1] if times else None)
        if not cloud or time is None:
            raise ValueError(self.tr('No cloud or time available.'))
        data = _plot_frames.read_cloud(root, time, cloud, [quantity], getattr(self, '_region', ''))
        values = plot_paths.particleValues(data, quantity)
        if values is None:
            raise ValueError(self.tr('Cloud "{0}" has no "{1}" at time {2}.')
                             .format(cloud, quantity, time))
        return plot_paths.particleHistogram(values, quantity, self._hist._bins.value())

    # D-PLOT2 2d: ``_plot`` (the old Plot particles) stood here; the Plots editor's Plot
    # draws the particle histogram (plot_editor_builder._sampleAt -> _particleFrameAt ->
    # particleFrame, drawn in µm by _chartFrame). These comment lines hold its place so
    # that the register-cited line numbers further down this file do not move.
    #
    #
    #
    #

    @property
    def _currentData(self):
        return self._data if self._source.currentData() == 'particles' else self._hist._data


def _parseRange(lo, hi):
    """(min, max) from two optional texts; 'auto'/empty = open end; None when both
    open. W4 PLOT G7: any other text raises ValueError (``_plot_frames.parse_range``)."""
    from foamflow.services.results_api import _plot_frames
    return _plot_frames.parse_range(lo, hi)

# W4 PLOT phase B: the body that stood here now lives in
# services/results_api (one implementation with results().plots).
# These comment lines hold its place so that the register- and
# ledger-cited line numbers further down this file do not move.
#
#


def _buildFigure(data: pd.DataFrame, spec):
    """matplotlib Figure for ``data``: ``_plot_frames.build_figure`` (shared with the API)."""
    from foamflow.services.results_api import _plot_frames
    return _plot_frames.build_figure(data, spec)

# W4 PLOT phase B: the body that stood here now lives in
# services/results_api (one implementation with results().plots).
# These comment lines hold its place so that the register- and
# ledger-cited line numbers further down this file do not move.
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#


class PlotEditor(PlotBuilderMixin, QWidget):
    """Results > Plots editor: kind, source, axes, styles, image export.
    The mockup builder (plot list, sections 1-8, actions) is PlotBuilderMixin."""

    imageSaved = Signal(str)

    def __init__(self, workspace=None, parent=None, store=None):
        super().__init__(parent)
        from foamflow.view.results.plots.plot_sections import (ManagerStore, PagePicker,
                                                               PlotListBar, ScatterTab,
                                                               SeriesEditor)
        self.setObjectName('results.plots.editor')
        self._workspace = workspace
        self._store = store if store is not None else ManagerStore()
        self._uuid = None
        self._loading = False
        self._lastFrame = None
        self._wallPoints = None
        self._shownKind = None
        self._seriesByKind = {}
        self._experimentFile = ''
        self._picker = PagePicker(self)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setObjectName('results.plots.scroll')
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._body = QWidget()
        self._body.setObjectName('results.plots.body')
        scroll.setWidget(self._body)
        outer.addWidget(scroll)
        layout = QVBoxLayout(self._body)
        layout.setContentsMargins(6, 6, 6, 6)

        # plot list cards
        self._list = PlotListBar()
        self._list.selected.connect(self._selectPlot)
        self._list.newRequested.connect(self.newPlot)
        self._list.duplicateRequested.connect(self.duplicatePlot)
        self._list.deleteRequested.connect(self.deletePlot)
        layout.addWidget(self._list)

        # 1 · What kind of plot
        self._name = QLineEdit('')
        self._name.setObjectName('results.plots.name')
        self._name.setPlaceholderText(self.tr('Name'))
        self._name.setToolTip(self.tr('Name'))
        self._kind = QComboBox()
        self._kind.setObjectName('results.plots.kind')
        for key, label in KIND_LABELS:
            self._kind.addItem(self.tr(label), key)
        self._kind.hide()   # driven by the type chips below
        box, v = self._group(self.tr('1 · What kind of plot'), 1, self._name)
        chipHolder = QWidget()
        chips = QGridLayout(chipHolder)      # UI-C-004: a uniform 2-column grid
        chips.setContentsMargins(0, 0, 0, 0)
        chips.setSpacing(4)
        chips.setColumnStretch(0, 1)
        chips.setColumnStretch(1, 1)
        self._kindGroup = QButtonGroup(self)
        self._kindGroup.setExclusive(True)
        self._kindButtons = {}
        for i, (key, _label) in enumerate(KIND_LABELS):
            icon, label, desc = plot_builder.KIND_INFO[key]
            chip = QToolButton()
            chip.setObjectName(f'results.plots.type.{key}')
            chip.setText(f'{icon}  {self.tr(label)}')
            chip.setToolTip(self.tr(desc))
            chip.setCheckable(True)
            chip.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
            chip.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            chip.setStyleSheet('QToolButton { padding: 3px 8px; }'
                               'QToolButton:!checked { border: 1px solid rgba(128, 128, 128, 110); }')
            chip.clicked.connect(lambda _=False, k=key: self.setKind(k))
            self._kindGroup.addButton(chip)
            self._kindButtons[key] = chip
            # the chips wrap as the width allows: four in a row did not fit
            # the floating sheet (the third and fourth were cut off at its edge)
            chips.addWidget(chip, i // 2, i % 2)
        v.addWidget(chipHolder)
        self._kindDesc = QLabel('')
        self._kindDesc.setObjectName('results.plots.kindDesc')
        self._kindDesc.setWordWrap(True)
        v.addWidget(self._kindDesc)
        v.addWidget(self._kind)
        layout.addWidget(box)

        # 2 · Where to sample
        self._tabs = {
            'line': XyTab(), 'curve': CurveTab(), 'wall': WallTab(),
            'time': HistoryTab(), 'fft': FftTab(),
        }
        self._histogram = HistogramTab()
        self._histBar = ParticleHistogramBar(self._histogram)
        self._tabs['hist'] = self._histogram
        self._scatter = ScatterTab()
        self._tabs['scatter'] = self._scatter
        self._stack = KindStack()          # RG-39: as tall as the kind shown
        self._stack.setObjectName('results.plots.stack')
        for key, _label in KIND_LABELS:
            self._stack.addWidget(self._histBar if key == 'hist' else self._tabs[key])
        box, v = self._group(self.tr('2 · Where to sample'), 2)
        v.addWidget(self._stack, 1)
        layout.addWidget(box)

        # 3 · Y axis · what is plotted
        self._addSeries = QPushButton(self.tr('＋ Series'))
        self._addSeries.setObjectName('results.plots.addSeries')
        self._series = SeriesEditor()
        self._addSeries.clicked.connect(lambda: self._series.addSeries())
        box, v = self._group(self.tr('3 · Y axis · what is plotted'), 3, self._addSeries)
        self._seriesHint = QLabel(self.tr('Pick each series in 2 · Where to sample.'))
        self._seriesHint.setObjectName('results.plots.seriesHint')
        self._seriesHint.setWordWrap(True)
        v.addWidget(self._seriesHint)
        v.addWidget(self._series)
        form = QFormLayout()
        self._yScale = QComboBox()
        self._yScale.setObjectName('results.plots.yScale')
        for key, label in plot_builder.SCALE_MODES:
            self._yScale.addItem(self.tr(label), key)
        form.addRow(self.tr('Scale'), self._yScale)
        self._yLabel = QLineEdit('')
        self._yLabel.setObjectName('results.plots.yLabel')
        self._yLabel.setPlaceholderText(self.tr('automatic'))
        form.addRow(self.tr('Y label'), self._yLabel)
        self._logY = QCheckBox(self.tr('Logarithmic'))
        self._logY.setObjectName('results.plots.logY')
        form.addRow(self.tr('Log Y'), self._logY)
        v.addLayout(form)
        layout.addWidget(box)

        # 4 · X axis · along what
        self._xStack = KindStack()
        self._xStack.setObjectName('results.plots.xAxis')
        box, v = self._group(self.tr('4 · X axis · along what'), 4)
        form = QFormLayout()
        form.addRow(self.tr('Variable'), self._xStack)
        self._reverseX = QCheckBox(self.tr('Right to left'))
        self._reverseX.setObjectName('results.plots.reverseX')
        form.addRow(self.tr('Reverse'), self._reverseX)
        v.addLayout(form)
        layout.addWidget(box)

        # 5 · Times
        self._times = QComboBox()
        self._times.setObjectName('results.plots.times')
        for key in ('current', 'list', 'all'):
            self._times.addItem(key, key)
        self._timeList = QLineEdit('')
        self._timeList.setObjectName('results.plots.timeList')
        self._timeList.setPlaceholderText('6, 12, 18')
        self._timesBox, v = self._group(self.tr('5 · Times'), 5)
        self._timesForm = QFormLayout()
        self._timesForm.addRow(self.tr('Plot at'), self._times)
        self._timesForm.addRow(self.tr('Times [s]'), self._timeList)
        v.addLayout(self._timesForm)
        layout.addWidget(self._timesBox)

        # 6 · Compare with
        self._experiment = WrapCheckBox(self.tr('Import a CSV / .dat (x, y columns)…'))
        self._experiment.setObjectName('results.plots.compare.experiment')
        self._comparePlot = QComboBox()
        self._comparePlot.setObjectName('results.plots.compare.plot')
        box, v = self._group(self.tr('6 · Compare with'), 6)
        form = QFormLayout()
        form.addRow(self.tr('Experiment'), self._experiment)
        form.addRow(self.tr('Other plot'), self._comparePlot)
        v.addLayout(form)
        layout.addWidget(box)

        # 7 · Appearance
        self._legendLoc = QComboBox()
        self._legendLoc.setObjectName('results.plots.legend')
        for key, label in plot_builder.LEGEND_MODES:
            self._legendLoc.addItem(self.tr(label), key)
        self._grid = QCheckBox(self.tr('Show grid'))
        self._grid.setObjectName('results.plots.grid')
        self._grid.setChecked(True)
        box, v = self._group(self.tr('7 · Appearance'), 7)
        form = QFormLayout()
        form.addRow(self.tr('Legend'), self._legendLoc)
        form.addRow(self.tr('Grid'), self._grid)
        v.addLayout(form)
        layout.addWidget(box)

        # 8 · Image export
        layout.addWidget(self._buildExportBlock())

        # preview and actions
        self._preview = QLabel(self.tr('Press Plot to draw the plot here.'))
        self._preview.setObjectName('results.plots.preview')
        self._preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._preview.setMinimumHeight(220)
        layout.addWidget(self._preview)
        actionButtons = []
        plot = QPushButton(self.tr('▸ Plot'))
        plot.setObjectName('results.plots.plot')
        plot.setDefault(True)
        plot.clicked.connect(self.plot)
        actionButtons.append(plot)
        csv = QPushButton(self.tr('Export CSV'))
        csv.setObjectName('results.plots.exportCsv')
        csv.clicked.connect(self._exportCsv)
        actionButtons.append(csv)
        save = QPushButton(self.tr('Save image to Images'))
        save.setObjectName('results.plots.saveImage')
        save.clicked.connect(self._saveToImagesClicked)
        actionButtons.append(save)
        self._foButton = QPushButton(self.tr('Add as function object'))
        self._foButton.setObjectName('results.plots.addFunctionObject')
        self._foButton.clicked.connect(self._addFunctionObjectClicked)
        actionButtons.append(self._foButton)
        profile = QPushButton(self.tr('OpenFOAM profile'))
        profile.setObjectName('results.plots.profile')
        profile.clicked.connect(self._exportProfile)
        actionButtons.append(profile)
        actions = wrapRow(actionButtons)
        actions.setObjectName('results.plots.actions')
        layout.addWidget(actions)
        self._status = QLabel('')
        self._status.setObjectName('results.plots.status')
        self._status.setWordWrap(True)
        layout.addWidget(self._status)
        layout.addStretch(1)

        self._adaptTabs()
        # every form row and combo of the editor gives way to the sheet width
        fitFormsAndCombos(self._body)
        fitResultsPage(self._body)      # full text in the tooltip, list at full width
        self._experiment.setToolTip(self.tr('Import a CSV / .dat (x, y columns)…'))
        self._saveTimer = QTimer(self)
        self._saveTimer.setSingleShot(True)
        self._saveTimer.setInterval(400)
        self._saveTimer.timeout.connect(self.saveDefinition)
        self._previewTimer = QTimer(self)
        self._previewTimer.setSingleShot(True)
        self._previewTimer.setInterval(150)
        self._previewTimer.timeout.connect(self.renderPreview)
        self._series.changed.connect(self._applySeries)
        self._logY.toggled.connect(self._logYToggled)
        self._tabs['line']._logY.toggled.connect(self._lineLogYToggled)
        self._times.currentIndexChanged.connect(self._syncTimes)
        self._experiment.toggled.connect(self._experimentToggled)
        self._kind.currentIndexChanged.connect(self._kindChanged)
        self._kindChanged()
        self._syncTimes()
        self._bindAutosave()
        self.refreshPlots()

    # --- export block ("8 · Image export") ------------------------------
    def _buildExportBlock(self):
        box = QGroupBox(self.tr('8 · Image export'))
        box.setObjectName('results.plots.export')
        grid = QFormLayout(box)
        self._format = QComboBox()
        self._format.setObjectName('results.plots.export.format')
        for label, value in IMAGE_FORMATS:
            self._format.addItem(label, value)
        sizeHolder = wrapRow([])
        size = sizeHolder.layout()
        self._exw = _checks.CheckedSpin(minimum=100, maximum=12000)
        self._exw.setObjectName('results.plots.export.width')
        self._exw.setSingleStep(100)
        self._exw.setValue(1600)
        self._exh = _checks.CheckedSpin(minimum=100, maximum=12000)
        self._exh.setObjectName('results.plots.export.height')
        self._exh.setSingleStep(100)
        self._exh.setValue(900)
        size.addWidget(self._exw)
        size.addWidget(QLabel('×'))
        size.addWidget(self._exh)
        size.addWidget(QLabel('px'))
        grid.addRow(self.tr('Size'), sizeHolder)
        self._lineWidth = _checks.CheckedDoubleSpin(decimals=1, minimum=0.1, maximum=20.0)
        self._lineWidth.setObjectName('results.plots.export.lineWidth')
        self._lineWidth.setSingleStep(0.5)
        self._lineWidth.setValue(1.5)
        grid.addRow(self.tr('Line thickness'), self._lineWidth)
        self._marker = QComboBox()
        self._marker.setObjectName('results.plots.export.marker')
        for label, value in MARKERS:
            self._marker.addItem(self.tr(label), value)
        grid.addRow(self.tr('Markers'), self._marker)
        self._ranges = {}
        for axis in ('x', 'y'):
            row = QHBoxLayout()
            for end in ('0', '1'):
                edit = QLineEdit('auto')
                edit.setObjectName(f'results.plots.export.{axis}{end}')
                self._ranges[axis + end] = edit
                row.addWidget(edit)
            grid.addRow(self.tr('{0} range').format(axis.upper()), row)
        self._fontSize = _checks.CheckedSpin(minimum=6, maximum=72)
        self._fontSize.setObjectName('results.plots.export.fontSize')
        self._fontSize.setValue(11)
        grid.addRow(self.tr('Font size'), self._fontSize)
        self._legend = WrapCheckBox(self.tr('Include the legend'))
        self._legend.setObjectName('results.plots.export.legend')
        self._legend.setChecked(True)
        grid.addRow(self.tr('Legend in the file'), self._legend)
        grid.addRow(self.tr('Format'), self._format)   # CSV: the Export CSV action
        return box

    def exportSpec(self, path='') -> object:
        """The ExportSpec the export block currently describes."""
        fmt = self._format.currentData()
        kind = self._kind.currentData()
        logY = self._logY.isChecked() or bool(
            kind == 'line' and self._tabs['line']._logY.isChecked())
        return _spec(
            path=str(path), fmt=fmt, vector=fmt in ('svg', 'pdf'),
            widthPx=self._exw.value(), heightPx=self._exh.value(), dpi=100,
            legend=self._legend.isChecked(),
            extra={'lineWidth': self._lineWidth.value(), 'marker': self._marker.currentData(),
                   'xRange': _parseRange(self._ranges['x0'].text(), self._ranges['x1'].text()),
                   'yRange': _parseRange(self._ranges['y0'].text(), self._ranges['y1'].text()),
                   'fontSize': self._fontSize.value(), 'logY': logY,
                   'yLabel': self._yLabel.text().strip(), 'xLabel': self._xLabelText(),
                   'reverseX': self._reverseX.isChecked(),
                   'legendLoc': self._legendLoc.currentData(), 'grid': self._grid.isChecked(),
                   'styles': [] if kind in ('time', 'fft', 'hist') else self._series.styles(),
                   'scatter': kind == 'scatter', 'overlays': self._overlays(),
                   # the API's export_spec (R5-PLOT-03) adds yUnits only when one unit is shared
                   **({'yUnits': unit} if (unit := self._shownYUnit()) else {}), **_p4Extra(self)})

    async def computeFrame(self):
        """GH U-2: the sampled frame as it is shown: the kinematic pressure family
        in Pa (x the reference density the forces use) on an incompressible case,
        unless the project shows kinematic pressure; other columns as sampled."""
        frame = await super().computeFrame()
        frame, _units = plot_builder.shownFrame(frame, self._storedDims)
        return frame

    def _storedDims(self, name):
        from foamflow.base.units import field_units
        root = field_units.openCaseRoot()
        if root is None:
            return None
        time = self._currentTime()
        return field_units.fieldDimensions(root, '0' if time is None else str(time), name)

    def _shownYUnit(self) -> str:
        """The Y axis unit: the one unit every plotted column shares, else ''."""
        frame = self._lastFrame
        units = getattr(frame, 'attrs', {}).get(plot_builder.SHOWN_UNITS_ATTR) if frame is not None else None
        return plot_builder.sharedUnit(units or {})

    # --- editor state -------------------------------------------------
    def kind(self):
        return self._kind.currentData()

    def setKind(self, kind):
        index = self._kind.findData(kind)
        if index >= 0:
            self._kind.setCurrentIndex(index)

    def tab(self, kind=None):
        return self._tabs[kind or self.kind()]

    def definitionKind(self):
        return DEFINITION_KIND[self.kind()]

    def _kindChanged(self):
        index = self._kind.currentIndex()
        kind = self.kind()
        if self._shownKind is not None and self._shownKind != kind:
            self._seriesByKind[self._shownKind] = list(zip(self._series.series(),
                                                           self._series.styles()))
        self._stack.setCurrentIndex(index)
        self._xStack.setCurrentIndex(index)
        chip = self._kindButtons.get(kind)
        if chip is not None:
            chip.setChecked(True)
        self._kindDesc.setText(self.tr(plot_builder.KIND_INFO[kind][2]))
        multi = kind in plot_builder.SAMPLED_KINDS
        picked = kind not in ('time', 'fft')
        self._series.setMode(multi, kind not in ('hist', 'fft'))
        self._series.setSeries(self._seriesByKind.get(kind) or self._defaultSeries(kind))
        self._series.setVisible(picked)
        self._seriesHint.setVisible(not picked)
        self._addSeries.setVisible(multi)
        self._timesBox.setVisible(picked)
        sampled = kind in plot_builder.SAMPLED_KINDS
        self._foButton.setEnabled(sampled)
        self._foButton.setToolTip(self.tr(
            'Write this sample as an OpenFOAM sets/patch function object so it is written '
            'at every write time') if sampled else self.tr(
            'Only a line, curve or wall sample is an OpenFOAM sets function object.'))
        if kind == 'line':
            self._logY.setChecked(self._tabs['line']._logY.isChecked())
        self._shownKind = kind
        self.refreshTime()
        self._schedulePreview()

    def refreshTime(self):
        time = self._currentTime()
        for widget in (self._tabs['line'], self._tabs['curve'], self._tabs['wall'],
                       self._histBar, self._scatter):
            widget.setWorkspaceTime(time)
        self._syncTimes()

    @qasync.asyncSlot()
    async def plot(self):
        await self.plotNow()

    def currentData(self):
        kind = self.kind()
        if kind == 'hist':
            return self._histBar._currentData
        return getattr(self.tab(kind), '_data', None)

    # --- definition round trip -----------------------------------------
    def collectOptions(self) -> dict:
        """Options stored in the plot definition (strings, as today) plus the
        export block under ``ex*`` keys (mockup names)."""
        from foamflow.view.results.plots.plot_definition_adapter import collectPlotOptions
        kind = self.kind()
        tab = self.tab(kind)
        if kind == 'curve':
            options = {'shape': str(tab._shape.currentData()), 'samples': str(tab._n.value()),
                       'points': tab.pointsText(),
                       'fields': tab._fields.text(), 'xAxis': str(tab._xAxis.currentData())}
        elif kind == 'wall':
            options = {'patch': tab._patch.currentText(), 'normal': str(tab._normal.currentData()),
                       'origin': tab._origin.text(), 'start': str(tab._start.currentData()),
                       'startPoint': tab._startPoint.text(), 'direction': str(tab._dir.currentData()),
                       'xAxis': str(tab._xAxis.currentData()), 'fields': tab._fields.text()}
        else:
            options = collectPlotOptions(tab, DEFINITION_KIND[kind])
            if kind == 'hist':
                options['source'] = str(self._histBar._source.currentData())
                options['cloud'] = self._histBar._cloud.currentText()
                options['particleQuantity'] = str(self._histBar._quantity.currentData())
        options.update({
            'exw': str(self._exw.value()), 'exh': str(self._exh.value()),
            'exlt': str(self._lineWidth.value()), 'exmk': str(self._marker.currentData()),
            'exx0': self._ranges['x0'].text(), 'exx1': self._ranges['x1'].text(),
            'exy0': self._ranges['y0'].text(), 'exy1': self._ranges['y1'].text(),
            'exfs': str(self._fontSize.value()), 'exleg': str(self._legend.isChecked()).lower(),
            'exfmt': str(self._format.currentData())})
        options.update(self._builderOptions(kind))
        if getattr(self, '_chartStyle', None):   # FA-RR2-1: the chart dock's properties
            import json
            options['chartStyle'] = json.dumps(self._chartStyle, sort_keys=True)
        return options

    def toDefinition(self, name=None):
        from foamflow.base.plot.plot_definition import PlotDefinition
        definition = PlotDefinition.new(name or self._name.text() or 'plot',
                                        self.definitionKind(), self.collectOptions())
        if name is None and self._uuid is not None:   # the plot being edited keeps its id
            definition.uuid = self._uuid
        return definition

    def loadDefinition(self, definition):
        kind = next((k for k, v in DEFINITION_KIND.items() if v == definition.kind), None)
        if kind is None:
            return
        self._loading = True
        try:
            self._seriesByKind.pop(kind, None)
            self._loadDefinition(definition, kind)
            self._applyBuilderOptions(kind, dict(definition.options or {}))
            from foamflow.view.results.plots.plot_definition_adapter import _loadChartStyle
            self._chartStyle = _loadChartStyle((definition.options or {}).get('chartStyle'))   # FA-RR2-1
            self._uuid = definition.uuid
        finally:
            self._loading = False
        self.refreshPlots()

    def _loadDefinition(self, definition, kind):
        from foamflow.view.results.plots.plot_definition_adapter import applyPlotDefinition
        from foamflow.services.results_api.plots import COMMON_DEFAULTS, KIND_DEFAULTS
        # FF-0823: a key the definition lacks loads its fresh-editor default, never the previous plot's value
        options = {**COMMON_DEFAULTS, **KIND_DEFAULTS.get(kind, {}), **dict(definition.options or {})}
        self._name.setText(definition.name)
        self.setKind(kind)
        tab = self.tab(kind)
        if kind == 'curve':
            tab._shape.setCurrentIndex(max(0, tab._shape.findData(options.get('shape', 'spline'))))
            tab._n.setValue(int(options.get('samples', tab._n.value())))
            raw = options.get('points', '')
            if raw:
                tab.setPoints([tuple(float(v) for v in p.split(',')) for p in raw.split(';')])
            tab._fields.setText(options.get('fields', ''))
            tab._xAxis.setCurrentIndex(max(0, tab._xAxis.findData(options.get('xAxis', 's'))))
        elif kind == 'wall':
            tab._patch.setEditText(options.get('patch', ''))
            tab._normal.setCurrentIndex(max(0, tab._normal.findData(int(options.get('normal', 2)))))
            tab._origin.setText(options.get('origin', tab._origin.text()))
            tab._start.setCurrentIndex(max(0, tab._start.findData(options.get('start', 'front'))))
            tab._startPoint.setText(options.get('startPoint', tab._startPoint.text()))
            tab._dir.setCurrentIndex(max(0, tab._dir.findData(options.get('direction', 'top'))))
            tab._xAxis.setCurrentIndex(max(0, tab._xAxis.findData(options.get('xAxis', 's'))))
            tab._fields.setText(options.get('fields', ''))
        else:
            applyPlotDefinition(tab, definition)
            if kind == 'hist':
                bar = self._histBar
                bar._source.setCurrentIndex(max(0, bar._source.findData(options.get('source', 'cells'))))
                cloud = options.get('cloud', '')
                index = bar._cloud.findText(cloud)
                if index < 0 and cloud:              # FF-0823: a stored cloud not listed now is kept, not swapped
                    bar._cloud.addItem(cloud)
                    index = bar._cloud.findText(cloud)
                bar._cloud.setCurrentIndex(index if index >= 0 else min(0, bar._cloud.count() - 1))
                bar._quantity.setCurrentIndex(
                    max(0, bar._quantity.findData(options.get('particleQuantity', 'd'))))
        if 'exw' in options:
            self._exw.setValue(int(float(options['exw'])))
            self._exh.setValue(int(float(options.get('exh', self._exh.value()))))
            self._lineWidth.setValue(float(options.get('exlt', self._lineWidth.value())))
            self._marker.setCurrentIndex(max(0, self._marker.findData(options.get('exmk', ''))))
            for key, edit in self._ranges.items():
                edit.setText(options.get('ex' + key, 'auto'))
            self._fontSize.setValue(int(float(options.get('exfs', self._fontSize.value()))))
            self._legend.setChecked(options.get('exleg', 'true') == 'true')
            self._format.setCurrentIndex(max(0, self._format.findData(options.get('exfmt', 'png'))))

    # --- image export ----------------------------------------------------
    def exportImage(self, path, data=None):
        """Write the current plot to ``path`` through the WP-27b backend
        (matplotlib figure -> ``image_export.export``). Returns its result."""
        from foamflow.base.render import image_export
        frame = data if data is not None else self.currentData()
        if frame is None or frame.empty:
            raise ValueError(self.tr('Nothing to export: plot first.'))
        spec = self.exportSpec(path)
        fig = _buildFigure(plot_paths.particleHistogramChartFrame(frame), spec)   # A4 P3-1
        result = image_export.export(spec, fig)
        if result.paths:
            self.imageSaved.emit(result.paths[0])
        return result


def _factory(workspace) -> QWidget:
    return PlotEditor(workspace)


def registerPages(registry) -> None:
    # MenuItem sits in a non-results view package; resolve it dynamically so the
    # results-views facade guard sees no VIEW import.
    from foamflow.view.main_window.navigator_view import MenuItem as menu
    registry.register(menu.MENU_RESULTS_PLOTS, _factory)


# Narrow-sheet widgets, imported last so the lines cited above keep their
# numbers; the names are resolved when the editor is built at run time.
from PySide6.QtWidgets import QGridLayout, QSizePolicy  # noqa: E402

from foamflow.view.results.workspace.fit_helpers import fitResultsPage  # noqa: E402

from foamflow.view.widgets.narrow_widgets import (  # noqa: E402
    WrapCheckBox, WrapRowLayout, fitFormsAndCombos, wrapLabel, wrapRow)


def _curvePointsText(table) -> str:
    """``x,y,z;...`` of a curve table (W4 PLOT G6): number cells as
    ``repr(float)``, an empty cell as 0.0, any other text verbatim."""
    rows = []
    for r in range(table.rowCount()):
        row = []
        for c in range(3):
            item = table.item(r, c)
            text = item.text().strip() if item else ''
            try:
                row.append(repr(float(text)) if text else '0.0')
            except ValueError:
                row.append(text)
        rows.append(','.join(row))
    return ';'.join(rows)


def _regionArg(tab) -> tuple:
    """``(region,)`` when the editor set one on ``tab`` for this read (W4 PLOT G9),
    else ``()`` so the call reads every region as before."""
    region = getattr(tab, '_region', '')
    return (region,) if region else ()


def _p4Extra(editor) -> dict:
    """P4 PLOT: the chart kind and axis controls in ``exportSpec().extra``."""
    from foamflow.view.results.plots import plot_p4_panels
    return plot_p4_panels.extra(editor)


def _showPlotFor(tab, title, data, logY=False):
    """_showPlot, then tie the new chart to the tab's saved plot definition (UI-E-012):
    a style saved with the definition is applied, and later edits are written back."""
    dock = _showPlot(title, data, logY)
    chart = getattr(dock, 'chart', None)
    chart = chart() if callable(chart) else None
    if chart is None:
        return dock
    saved = getattr(tab, '_chartStyle', None)
    if saved:
        chart.applyStyle(saved)

    def remember():
        tab._chartStyle = chart.chartStyle()
        timer = getattr(tab, '_plotDefinitionTimer', None)
        if timer is not None:
            timer.start()

    chart.styleChanged.connect(remember)
    return dock


def _liveData(tab):
    """FA-A54-1: a live tick's data: the Plot editor's frame (``tab.liveFrame``,
    set when the editor drew the dock) or, on the History page, the raw history."""
    liveFrame = getattr(tab, 'liveFrame', None)
    if not callable(liveFrame):
        return tab._buildData()
    try:
        return liveFrame()
    except Exception:   # noqa: BLE001 - e.g. the selection was cleared: keep the chart
        logger.debug('plots: live frame not built', exc_info=True)
        return None


def _linkEditorChart(editor, dock):
    """FA-RR2-1: tie a chart the Plot editor drew to the plot it belongs to.
    The chart properties saved with the plot are applied, the editor's Y label,
    Reverse X and Grid reach the chart, and a later chart-property edit is kept
    in ``editor._chartStyle`` and saved with the plot definition."""
    chart = getattr(dock, 'chart', None)
    chart = chart() if callable(chart) else None
    if chart is None:
        return
    extra = editor.exportSpec().extra
    style = plot_labels.renamedStyle(dict(getattr(editor, '_chartStyle', None) or {}), getattr(editor, '_lastFrame', None))
    if extra.get('yLabel'):
        style['yLabel'] = extra['yLabel']
    frame = getattr(editor, '_lastFrame', None)   # D-PLOT2 2d: a particle histogram's X is titled with
    shown = plot_paths.particleHistogramChartFrame(frame) if frame is not None else None   # its unit, as
    if shown is not None and shown is not frame and not style.get('xLabel'):   # Plot particles titled it
        pass    # RG-150: ChartWidget.setLook titles it (a title here was saved with the plot and outlived the source)
    if style:
        chart.applyStyle(style)
    try:
        plotItem = chart._chart.getPlotItem()
        plotItem.invertX(bool(extra.get('reverseX')))
        plotItem.showGrid(x=bool(extra.get('grid')), y=bool(extra.get('grid')))
    except Exception:   # noqa: BLE001 - a chart without a plot item keeps its defaults
        logger.debug('plots: reverse X / grid not applied to the chart', exc_info=True)

    def remember():
        editor._chartStyle = chart.chartStyle()
        timer = getattr(editor, '_saveTimer', None)
        if timer is not None and getattr(editor, '_uuid', None) is not None:
            timer.start()

    chart.styleChanged.connect(remember)


# ====================================================================== #
# S6-5 a1: the editor's store writes and controls run the
# workspace.plot_editor operations (foamflow/commands/workspace/plot_ops.py).
# The old bodies stay as ``<name>Local``; they run when the editor is not the
# attached one, when its store is not the project's (``MemoryStore``), when no
# project is open, or inside one of these operations.
# ====================================================================== #
def _plotCommandErrors():
    from foamflow.commands import errors
    return errors


def _plotBad(field, code, message, **extra):
    errors = _plotCommandErrors()
    return errors.ValidationFailed(errors=[errors.FieldError(field, code, message, **extra)])


def _controlValue(widget):
    from PySide6.QtWidgets import QAbstractButton, QAbstractSpinBox, QTableWidget
    if isinstance(widget, QAbstractButton):
        return widget.isChecked() if widget.isCheckable() else None
    if isinstance(widget, QComboBox):
        data = widget.currentData()
        if data is None or (data == '' and widget.isEditable()):
            return widget.currentText()
        return data if isinstance(data, (str, int, float, bool)) else str(data)
    if isinstance(widget, QAbstractSpinBox):
        return widget.value() if hasattr(widget, 'value') else widget.text()
    if isinstance(widget, QTableWidget):
        return [[(widget.item(r, c).text() if widget.item(r, c) is not None else '')
                 for c in range(widget.columnCount())] for r in range(widget.rowCount())]
    if isinstance(widget, QLineEdit):
        return widget.text()
    return None


def _controlType(widget) -> str:
    from PySide6.QtWidgets import QAbstractButton, QAbstractSpinBox, QTableWidget
    if isinstance(widget, QAbstractButton):
        return 'toggle' if widget.isCheckable() else 'button'
    for cls, name in ((QComboBox, 'choice'), (QAbstractSpinBox, 'number'), (QTableWidget, 'table'),
                      (QLineEdit, 'text')):
        if isinstance(widget, cls):
            return name
    return 'other'


class PlotEditorCommandHost:
    """The Plots editor as the ``plot_editor`` part of the command layer: plain
    values in, plain values out. Every method runs the editor's own code."""

    def __init__(self, editor):
        self.editor = editor
        self._depth = 0

    def alive(self) -> bool:
        try:
            import shiboken6
            return shiboken6.isValid(self.editor)
        except Exception:   # noqa: BLE001
            return False

    def owns(self, widget) -> bool:
        return widget is self.editor

    # -- helpers
    def _definitionOf(self, plot):
        d = self.editor._definition(plot)
        if d is None:
            raise _plotCommandErrors().NotFound(f'no plot definition {plot}', reason='no_plot')
        return d

    def _switchKind(self, kind):
        ed = self.editor
        if kind and kind != ed.kind():
            ed._kindButtons[kind].click()          # the type chip, as the user clicks it

    def _controls(self):
        from PySide6.QtWidgets import QAbstractButton, QAbstractSpinBox, QTableWidget, QWidget
        ed = self.editor
        out = []
        for w in ed.findChildren(QWidget):
            if not w.objectName() or w is ed._list or ed._list.isAncestorOf(w):
                continue
            if isinstance(w, QLineEdit) and isinstance(w.parentWidget(), (QAbstractSpinBox, QComboBox)):
                continue
            if isinstance(w, (QAbstractButton, QComboBox, QAbstractSpinBox, QTableWidget, QLineEdit)):
                out.append(w)
        return out

    def _find(self, control, kind=None):
        from PySide6.QtWidgets import QAbstractSpinBox, QWidget
        errors = _plotCommandErrors()
        ed = self.editor
        self._switchKind(kind)
        found = []
        for w in ed.findChildren(QWidget, control):
            if w is ed._list or ed._list.isAncestorOf(w):
                continue
            parent = w.parentWidget()
            if isinstance(w, QLineEdit) and isinstance(parent, (QAbstractSpinBox, QComboBox)):
                w = parent                           # the text part of a number box or choice
            found.append(w)
        if not found:
            raise errors.NotFound(f'the Plots editor has no control {control}', reason='no_control')
        shown = [w for w in found if w.isVisibleTo(ed)]
        if not shown:
            raise errors.PreconditionFailed(f'{control} is not shown for a {ed.kind()} plot', reason='not_shown',
                                            kind=ed.kind())
        if not shown[0].isEnabled():
            raise errors.PreconditionFailed(f'{control} is disabled now', reason='disabled')
        return shown[0]

    def _refusal(self):
        """What the autosave would refuse (``editorRefusal``, the window's rule): (code, text) or None."""
        from foamflow.services.results_api import plots as api_plots
        from foamflow.view.results.plots.plot_editor_builder import editorRefusal
        ed = self.editor
        try:
            definition = ed.toDefinition()
            text = editorRefusal(ed, definition.options)
        except Exception as exc:   # noqa: BLE001 - the body's own refusal
            return 'refused', str(exc)
        if text is None:
            return None
        name = ed._name.text()
        if name and api_plots.name_conflict(name, list(ed._store.plots()), ed._uuid) is not None:
            return 'name_taken', text
        return 'refused', text

    def _flush(self):
        """The pending autosave, at once (None: nothing pending)."""
        ed = self.editor
        if not ed._saveTimer.isActive():
            return None
        ed._saveTimer.stop()
        refusal = self._refusal()
        PlotEditor.saveDefinitionLocal(ed)
        return refusal is None

    def _plots(self):
        return [{'plot': str(d.uuid), 'name': d.name, 'kind': d.kind} for d in self.editor._store.plots()]

    # -- queries
    def state(self, controls=False):
        ed = self.editor
        out = {'plot': str(ed._uuid) if ed._uuid is not None else None, 'name': ed._name.text(),
               'kind': ed.kind(), 'kinds': [k for k, _l in KIND_LABELS], 'plots': self._plots(),
               'status': ed._status.text()}
        if controls:
            out['controls'] = [{'control': w.objectName(), 'type': _controlType(w), 'value': _controlValue(w),
                                'shown': w.isVisibleTo(ed), 'enabled': w.isEnabled()} for w in self._controls()]
        return out

    def data(self, from_line=0, max_lines=500):
        from foamflow.commands.shell import kit
        from foamflow.view.results.plots.plot_p4_panels import frameText
        ed = self.editor
        frame = ed.currentData()
        if frame is None or frame.empty:
            ed._status.setText(ed.tr('Plot first: the table shows the plotted data.'))
            raise _plotCommandErrors().PreconditionFailed('nothing is plotted', reason='no_data')
        return kit.text_lines(frameText(frame).splitlines(), from_line, max_lines)

    # -- the cards and the autosave
    def select(self, plot):
        d = self._definitionOf(plot)
        self._depth += 1
        try:
            PlotEditor._selectPlotLocal(self.editor, d.uuid)
        finally:
            self._depth -= 1
        return self.state()

    def new(self, kind=None):
        self._depth += 1
        try:
            self._switchKind(kind)
            d = PlotEditor.newPlotLocal(self.editor)
        finally:
            self._depth -= 1
        return {'plot': str(d.uuid), 'name': d.name, 'kind': d.kind}

    def save(self):
        errors = _plotCommandErrors()
        ed = self.editor
        if ed._uuid is None:
            raise errors.PreconditionFailed('no plot is being edited', reason='no_plot')
        ed._saveTimer.stop()
        refusal = self._refusal()
        PlotEditor.saveDefinitionLocal(ed)
        if refusal is not None:
            if refusal[0] == 'name_taken':
                raise errors.Conflict(refusal[1], reason='name_taken')
            raise _plotBad('options', 'schema_refused', refusal[1], reason='refused')
        return {'plot': str(ed._uuid), 'name': ed._name.text(), 'status': ed._status.text()}

    def duplicate(self, plot):
        d = self._definitionOf(plot)
        self._depth += 1
        try:
            copy = PlotEditor.duplicatePlotLocal(self.editor, d.uuid)
        finally:
            self._depth -= 1
        return {'plot': str(copy.uuid), 'name': copy.name, 'kind': copy.kind}

    def delete(self, plot):
        from foamflow.base.plot import plot_builder as _pb
        from foamflow.coredb.user_function_objects_db import UserFunctionObjectsDB
        d = self._definitionOf(plot)
        try:
            held = bool(UserFunctionObjectsDB.functionObjects(owner=_pb.plotOwner(d.name)))
        except Exception:   # noqa: BLE001
            held = False
        self._depth += 1
        try:
            PlotEditor.deletePlotLocal(self.editor, d.uuid)
        finally:
            self._depth -= 1
        return {'removed': str(d.uuid), 'function_object': held}

    def addFunctionObject(self):
        from foamflow.base.plot import plot_builder as _pb
        ed = self.editor
        prefix = ed.tr('Added "{0}" to {1} functions: OpenFOAM writes this sample at every write time '
                       'of the next run.').split('{1}')[0].format(_pb.foName(ed._plotTitle()))
        PlotEditor._addFunctionObjectClickedLocal(ed)
        status = ed._status.text()
        if not status.startswith(prefix):
            raise _plotCommandErrors().ExecutionFailed(status, reason='refused')
        return {'status': status}

    async def saveLineSurface(self):
        ed = self.editor
        await PlotEditor._saveLineSurfaceLocal.__wrapped__(ed)   # the asyncSlot's own coroutine
        status = ed._status.text()
        head = ed.tr('Saved the line as surface {0}.').split('{0}')[0]
        if not status.startswith(head):
            raise _plotCommandErrors().ExecutionFailed(status, reason='refused')
        return {'surface': status[len(head):].rstrip('.'), 'status': status}

    # -- controls by name
    def controlSet(self, control, value, kind=None):
        from PySide6.QtWidgets import QAbstractButton, QAbstractSpinBox, QTableWidget, QTableWidgetItem
        from foamflow.commands.workspace.plot_ops import PATH_BOXES
        errors = _plotCommandErrors()
        ed = self.editor
        self._depth += 1
        try:
            w = self._find(control, kind)
            if isinstance(w, QAbstractButton):
                if not w.isCheckable():
                    raise errors.NotApplicable(f'{control} is a button: workspace.plot_editor.control.trigger',
                                               reason='button')
                if not isinstance(value, bool):
                    raise _plotBad('value', 'wrong_type', 'true or false')
                if control in PATH_BOXES and value and not ed._experimentFile:
                    raise _plotBad('value', 'not_applicable', f'it asks for a file: {PATH_BOXES[control]}')
                if w.isChecked() != value:
                    w.click()
            elif isinstance(w, QComboBox):
                if isinstance(value, bool) or not isinstance(value, (str, int, float)):
                    raise _plotBad('value', 'wrong_type', 'the data or text of an item')
                text = str(value)
                index = next((i for i in range(w.count()) if str(w.itemData(i)) == text), -1)
                if index < 0:
                    index = w.findText(text)
                if index >= 0:
                    w.setCurrentIndex(index)
                    w.activated.emit(index)
                elif w.isEditable():
                    w.setEditText(text)
                else:
                    raise errors.ValidationFailed(errors=[errors.FieldError(
                        'value', 'not_a_choice', f'{text!r} is not an item of {control}',
                        choices=[str(w.itemData(i)) for i in range(w.count())])])
            elif isinstance(w, QAbstractSpinBox):
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise _plotBad('value', 'not_a_number', f'{value!r} is not a number')
                if value < w.minimum() or value > w.maximum():
                    raise _plotBad('value', 'out_of_range', f'{value} is outside [{w.minimum()}, {w.maximum()}]')
                if isinstance(w, QSpinBox) and float(value) != int(value):
                    raise _plotBad('value', 'not_an_integer', f'{value} is not an integer')
                w.setValue(int(value) if isinstance(w, QSpinBox) else float(value))
            elif isinstance(w, QTableWidget):
                if w.editTriggers() == w.EditTrigger.NoEditTriggers:
                    raise errors.NotApplicable(f'{control} only shows values', reason='read_only')
                if not isinstance(value, list) or not all(isinstance(r, list) for r in value):
                    raise _plotBad('value', 'wrong_type', 'rows of cell texts')
                w.setRowCount(len(value))
                for r, row in enumerate(value):
                    for c, cell in enumerate(row[:w.columnCount()]):
                        item = w.item(r, c)
                        if item is None:
                            w.setItem(r, c, QTableWidgetItem(str(cell)))
                        else:
                            item.setText(str(cell))
            elif isinstance(w, QLineEdit):
                if w.isReadOnly():
                    raise errors.NotApplicable(f'{control} only shows a value', reason='read_only')
                if not isinstance(value, str):
                    raise _plotBad('value', 'wrong_type', 'a string')
                w.setText(value)
                w.textEdited.emit(value)
                w.editingFinished.emit()
            else:
                raise errors.NotApplicable(f'{control} takes no value', reason='no_value')
            saved = self._flush()
        finally:
            self._depth -= 1
        return {'control': control, 'value': _controlValue(w), 'saved': saved, 'status': ed._status.text()}

    def controlTrigger(self, control, kind=None):
        from PySide6.QtWidgets import QAbstractButton
        from foamflow.commands.workspace.plot_ops import PATH_BOXES, PATH_BUTTONS
        errors = _plotCommandErrors()
        ed = self.editor
        if control in PATH_BUTTONS:
            raise _plotBad('control', 'not_applicable', f'{control} asks for a file: {PATH_BUTTONS[control]}')
        from foamflow.commands.workspace.plot_ops import ASYNC_BUTTONS
        if control in ASYNC_BUTTONS:
            raise _plotBad('control', 'not_applicable',
                           f'{control} goes on after the click: workspace.plot_editor.control.run')
        self._depth += 1
        try:
            w = self._find(control, kind)
            if not isinstance(w, QAbstractButton):
                raise errors.NotApplicable(f'{control} is not a button: workspace.plot_editor.control.set',
                                           reason='not_a_button')
            if control in PATH_BOXES and not w.isChecked() and not ed._experimentFile:
                raise _plotBad('control', 'not_applicable', f'it asks for a file: {PATH_BOXES[control]}')
            w.click()
            self._flush()
        finally:
            self._depth -= 1
        return {'control': control, 'status': ed._status.text()}

    # -- the buttons that ask for a file, with the file given
    def exportCsv(self, path):
        """Export CSV with the file named (D-PLOT: the writer of export_data)."""
        return self.exportData(path, 'csv')

    def exportProfile(self, path):
        """OpenFOAM profile with the file named (D-PLOT: the writer of export_data)."""
        return self.exportData(path, 'profile')

    def exportData(self, path, fmt='csv'):
        """FF-0448 / FF-0474: the plotted data as csv, txt (tab-separated) or an
        OpenFOAM profile table -- plot_editor_exports.exportData, the window's
        writer. Nothing plotted: precondition_failed no_data; the file not
        written: execution_failed write_failed (the status line says why)."""
        from foamflow.commands.shell import kit
        from foamflow.view.results.plots import plot_editor_exports as _ex
        errors = _plotCommandErrors()
        if fmt not in _ex.DATA_SUFFIXES:
            raise _plotBad('fmt', 'not_a_choice', f'one of {sorted(_ex.DATA_SUFFIXES)}')
        target = str(kit.output_path(path, 'path', _ex.DATA_SUFFIXES[fmt]))
        try:
            written = _ex.exportData(self.editor, target, fmt)
        except _ex.NothingPlotted:
            raise errors.PreconditionFailed('nothing is plotted', reason='no_data') from None
        except OSError as exc:
            raise errors.ExecutionFailed(self.editor._status.text() or str(exc), reason='write_failed') from None
        return {'path': written, 'status': self.editor._status.text()}

    def importCurve(self, path):
        ed = self.editor
        self._depth += 1
        try:
            points = ed._importCurve(path)
            if points is None:
                raise _plotCommandErrors().ExecutionFailed(ed._status.text(), reason='refused')
            self._flush()
        finally:
            self._depth -= 1
        return {'points': len(points)}

    def experimentSet(self, on, path=None):
        ed = self.editor
        if on and not path and not ed._experimentFile:
            raise _plotBad('path', 'missing', 'turning it on needs the data file')
        self._depth += 1
        try:
            if on and path:
                ed._experimentFile = str(path)            # the dialog's answer
            if ed._experiment.isChecked() != bool(on):
                ed._experiment.click()
            elif on and path:
                ed._experimentToggled(True)
            self._flush()
        finally:
            self._depth -= 1
        return {'on': ed._experiment.isChecked(), 'file': ed._experimentFile}


def _editorCommands(editor) -> bool:
    """The editor's provider is the attached one, no editor operation runs, its
    store is the project's and a project is open."""
    from foamflow.commands.shell import host
    from foamflow.coredb import coredb
    from foamflow.view.results.plots.plot_sections import ManagerStore
    provider = getattr(editor, '_plotEditorCommandHost', None)
    return (provider is not None and provider._depth == 0 and host.attached('plot_editor') is provider
            and isinstance(editor._store, ManagerStore) and coredb.loaded())


def _runPlotEditor(opId, params):
    from foamflow.commands import execute
    res = execute(opId, params)
    if res['ok']:
        return res['result']
    _tellRefused(opId, res['error'], logger)   # the status line says why; the notice tells it too
    return None


async def _runPlotEditorAsync(opId, params):
    from foamflow.commands import session
    from foamflow.commands.errors import CommandError
    try:
        return await session().call_async(opId, params)
    except CommandError as exc:
        _tellRefused(opId, exc, logger)
        return None


def _selectPlotCommand(self, uid):
    if not _editorCommands(self):
        return PlotEditor._selectPlotLocal(self, uid)
    _runPlotEditor('workspace.plot_editor.select', {'plot': str(uid)})


def _saveDefinitionCommand(self, caseRoot=None):
    if caseRoot is not None or not _editorCommands(self):
        return PlotEditor.saveDefinitionLocal(self, caseRoot)
    _runPlotEditor('workspace.plot_editor.save', {})


def _newPlotCommand(self):
    if not _editorCommands(self):
        return PlotEditor.newPlotLocal(self)
    res = _runPlotEditor('workspace.plot_editor.new', {})
    return self._definition(res['plot']) if res else None


def _duplicatePlotCommand(self, uid):
    if not _editorCommands(self):
        return PlotEditor.duplicatePlotLocal(self, uid)
    res = _runPlotEditor('workspace.plot_editor.duplicate', {'plot': str(uid)})
    return self._definition(res['plot']) if res else None


def _deletePlotCommand(self, uid, caseRoot=None):
    if caseRoot is not None or not _editorCommands(self):
        return PlotEditor.deletePlotLocal(self, uid, caseRoot)
    _runPlotEditor('workspace.plot_editor.delete', {'plot': str(uid), 'confirm': True})


def _addFunctionObjectClickedCommand(self):
    if not _editorCommands(self):
        return PlotEditor._addFunctionObjectClickedLocal(self)
    _runPlotEditor('workspace.plot_editor.function_object.add', {})


def _saveLineSurfaceCommand(self, *_):
    if not _editorCommands(self):
        return PlotEditor._saveLineSurfaceLocal(self)
    from foamflow.core_utils import tasks
    return tasks.spawn(_runPlotEditorAsync('workspace.plot_editor.line.save_surface', {}), report=False)


for _name, _routed in (('_selectPlot', _selectPlotCommand),
                       ('saveDefinition', _saveDefinitionCommand), ('newPlot', _newPlotCommand),
                       ('duplicatePlot', _duplicatePlotCommand), ('deletePlot', _deletePlotCommand),
                       ('_addFunctionObjectClicked', _addFunctionObjectClickedCommand),
                       ('_saveLineSurface', _saveLineSurfaceCommand)):
    setattr(PlotEditor, _name + 'Local', getattr(PlotEditor, _name))
    _routed.__name__ = _name
    _routed.__qualname__ = f'PlotEditor.{_name}'
    _routed.__wrapped__ = getattr(PlotEditor, _name + 'Local')
    setattr(PlotEditor, _name, _routed)
del _name, _routed

_PlotEditorInitLocal = PlotEditor.__init__


def _plotEditorInit(self, workspace=None, parent=None, store=None):
    _PlotEditorInitLocal(self, workspace, parent, store)
    from foamflow.view.results.plots.plot_sections import ManagerStore
    if isinstance(self._store, ManagerStore):       # the Plots page's editor: the project's definitions
        from foamflow.commands.shell import host
        self._plotEditorCommandHost = PlotEditorCommandHost(self)
        host.attach('plot_editor', self._plotEditorCommandHost)


_plotEditorInit.__wrapped__ = _PlotEditorInitLocal
PlotEditor.__init__ = _plotEditorInit


# S6-5 a2: the buttons whose work goes on after the click, awaited by value
async def _plotEditorControlRun(self, control, kind=None):
    """``workspace.plot_editor.control.run``: Plot, Trace, Rescan patches, as
    their clicks run them (the same coroutines), awaited."""
    from foamflow.commands.workspace.plot_ops import ASYNC_BUTTONS
    errors = _plotCommandErrors()
    if control not in ASYNC_BUTTONS:
        raise errors.NotApplicable(f'{control} is done on the click: workspace.plot_editor.control.trigger',
                                   reason='not_long_running')
    ed = self.editor
    self._depth += 1
    try:
        self._find(control, kind)
        if control == 'results.plots.plot':
            await ed.plotNow()                                    # what the asyncSlot ``plot`` awaits
        elif control == 'results.plots.curve.pathline.trace':
            await ed._p4['pathline'].trace()                      # what ``_traceClicked`` awaits
        else:
            tab = ed._tabs['wall']
            await type(tab)._scanPatches.__wrapped__(tab)         # the asyncSlot's coroutine
        self._flush()
    finally:
        self._depth -= 1
    frame = ed.currentData()
    return {'control': control, 'status': ed._status.text(),
            'plotted': frame is not None and not getattr(frame, 'empty', True)}


PlotEditorCommandHost.controlRun = _plotEditorControlRun


# ----------------------------------------------------------------------------- D-PLOT (2026-11-18)
def _plotEditorExportImage(self, path):
    """FF-0449: ``workspace.plot_editor.export_image``: the plot image to the
    file named, in the export block's format (the file's suffix must be that
    format's), through plot_editor_exports.exportImageTo -- the writer of the
    window's Export image... and of Save image to Images."""
    from foamflow.commands.shell import kit
    from foamflow.view.results.plots import plot_editor_exports as _ex
    errors = _plotCommandErrors()
    ed = self.editor
    fmt = ed._format.currentData() or 'png'
    target = kit.output_path(path, 'path', tuple('.' + v for _l, v in IMAGE_FORMATS))
    if target.suffix.lower() != '.' + fmt:
        raise _plotBad('path', 'not_a_choice',
                       f'the export block\'s format is {fmt}: name the file .{fmt} '
                       f'(or set results.plots.export.format first)')
    try:
        written = _ex.exportImageTo(ed, str(target))
    except _ex.NothingPlotted:
        raise errors.PreconditionFailed('nothing is plotted', reason='no_data') from None
    except OSError as exc:
        raise errors.ExecutionFailed(ed._status.text() or str(exc), reason='write_failed') from None
    return {'path': written, 'format': fmt, 'status': ed._status.text()}


PlotEditorCommandHost.exportImage = _plotEditorExportImage

_PlotEditorInitDPlot = PlotEditor.__init__


def _plotEditorInitDPlot(self, workspace=None, parent=None, store=None):
    _PlotEditorInitDPlot(self, workspace, parent, store)
    from foamflow.view.results.plots import plot_editor_exports
    self._exportImageButton = plot_editor_exports.installExportImageButton(self)   # FF-0449


_plotEditorInitDPlot.__wrapped__ = _PlotEditorInitLocal   # the original body (it runs inside _plotEditorInit)
_plotEditorInitDPlot.__routed__ = _PlotEditorInitDPlot
PlotEditor.__init__ = _plotEditorInitDPlot


# ----------------------------------------------------------------------------- D-PLOT2 (2026-11-18)
# FF-0451 (the owner's yes): the "Point" marker of the old export dialog joins the editor's marker list
# (and the API's ``COMMON_ENUMS['exmk']``). Rebound here, at the tail, so the cited MARKERS line keeps
# its text; ``PlotEditor.__init__`` reads the name when it builds the combo.
MARKERS = MARKERS + (('Point', '.'),)


# ----------------------------------------------------------------- D-PLOT2 2a (FF-0491)
def _requestEditorPlot(tab):
    """Live refresh switched on before anything was plotted: the Plots editor that holds
    the History tab plots it (the tab's own Plot selected is removed, D-PLOT2 2a)."""
    holder = tab.parentWidget()
    while holder is not None and not isinstance(holder, PlotEditor):
        holder = holder.parentWidget()
    if holder is not None:
        holder.plot()


# ----------------------------------------------------------------- D-PLOT2 owner question 18 (yes 2026-11-19)
# "+ New plot" gives a clean plot: the default settings of the kind shown (those of an editor just built),
# whatever plot is current. "Duplicate" beside it copies the plot being edited: the old "+ New plot" body,
# unchanged, kept as ``duplicateCurrentPlotLocal``. Both run operations an API client calls
# (workspace.plot_editor.new; workspace.plot_editor.duplicate_current, commands/workspace/plot_new_ops.py).
# Appended so no register-cited line moves.
PlotEditor.duplicateCurrentPlotLocal = PlotEditor.newPlotLocal


def _newCleanPlotLocal(self):
    from foamflow.base.plot.plot_definition import PlotDefinition
    from foamflow.view.results.plots.plot_sections import MemoryStore
    kind = self.kind()
    fresh = PlotEditor(None, store=MemoryStore())
    try:
        fresh.setKind(kind)
        defaults = fresh.collectOptions()
    finally:
        fresh._saveTimer.stop()
        fresh.deleteLater()
    self.flushPending()          # FF-0473: the pending edit of the plot being left is written first
    self.loadDefinition(PlotDefinition.new(self._name.text() or 'plot', self.definitionKind(), defaults))
    self._chartStyle = {}
    return PlotEditor.duplicateCurrentPlotLocal(self)


def _duplicateCurrentPlotCommand(self):
    if not _editorCommands(self):
        return PlotEditor.duplicateCurrentPlotLocal(self)
    res = _runPlotEditor('workspace.plot_editor.duplicate_current', {})
    return self._definition(res['plot']) if res else None


def _hostDuplicateCurrent(self, kind=None):
    self._depth += 1
    try:
        self._switchKind(kind)
        d = PlotEditor.duplicateCurrentPlotLocal(self.editor)
    finally:
        self._depth -= 1
    return {'plot': str(d.uuid), 'name': d.name, 'kind': d.kind}


_newCleanPlotLocal.__name__ = 'newPlot'
PlotEditor.newPlotLocal = _newCleanPlotLocal
PlotEditor.newPlot.__wrapped__ = _newCleanPlotLocal
_duplicateCurrentPlotCommand.__name__ = 'duplicateCurrentPlot'
_duplicateCurrentPlotCommand.__qualname__ = 'PlotEditor.duplicateCurrentPlot'
_duplicateCurrentPlotCommand.__wrapped__ = PlotEditor.duplicateCurrentPlotLocal
PlotEditor.duplicateCurrentPlot = _duplicateCurrentPlotCommand
PlotEditorCommandHost.duplicateCurrent = _hostDuplicateCurrent
_PlotEditorInitQ18 = PlotEditor.__init__


def _plotEditorInitQ18(self, workspace=None, parent=None, store=None):
    _PlotEditorInitQ18(self, workspace, parent, store)
    self._list.onDuplicateCurrent = self.duplicateCurrentPlot


_plotEditorInitQ18.__wrapped__ = _PlotEditorInitLocal   # the original body (it runs inside the earlier wraps)
_plotEditorInitQ18.__routed__ = _PlotEditorInitQ18
PlotEditor.__init__ = _plotEditorInitQ18


# FF-0259 (owner's decision 2026-11-19): a chart drawn for a saved Results plot is
# named by that plot (``plot:<uuid>``): the same stable id each time the plot is
# drawn and after a reopen. A chart of a plot not saved yet gets a fresh id.
def _keyPlotChart(owner, dock) -> None:
    chart = getattr(dock, 'chart', None)
    chart = chart() if callable(chart) else None
    if chart is None or not hasattr(chart, 'setChartKey'):
        return
    from foamflow.base.plot import chart_ids
    uuid = getattr(owner, '_uuid', None)
    try:
        chart.setChartKey(chart_ids.plot_key(uuid) if uuid is not None else None)
    except Exception:   # noqa: BLE001 - the chart is drawn without its id stored
        logger.exception('plots: the chart id was not set')


_linkEditorChartUnkeyed = _linkEditorChart


def _linkEditorChart(editor, dock):      # noqa: F811
    out = _linkEditorChartUnkeyed(editor, dock)
    _keyPlotChart(editor, dock)
    return out


_linkEditorChart.__wrapped__ = _linkEditorChartUnkeyed


# FF-0511 (2026-11-21; module tail): a refusal of the routed slots above that call ``execute`` (or
# ``call_async``) themselves is told through the main window's one refusal notice
# (commands.shell.host.refused, FF-0468), which also logs it; it reached only the debug log.
# Appended so no cited line moves (FF-H712).
def _tellRefused(op, error, log=None):
    from foamflow.commands.shell import host as _refusalHost
    return _refusalHost.refused(op, error, log)


# T6-PS1 (Results round-trip probe, 2026-11-22): workspace.plot_editor.new(kind) clicked the type chip
# while the plot being left was still the editor's plot. The chip is a control of that plot (_onEdited
# starts its autosave), and newPlot's flushPending then wrote the new kind INTO the plot being left:
# every new plot of another kind converted the previous one, and its own controls came back from the
# reloaded project as the leftovers of the plot shown before. The plot being left now keeps its kind:
# its pending edit is written first, then the chip picks the kind of the new plot only.
# Appended so no cited line moves (FF-H712).
def _hostNewKeepsTheLeftPlot(self, kind=None):
    ed = self.editor
    held = ed._uuid
    if kind and kind != ed.kind() and held is not None:
        ed.flushPending()
        ed._uuid = None                # the chip below is not an edit of the plot being left
    self._depth += 1
    try:
        self._switchKind(kind)
        d = PlotEditor.newPlotLocal(ed)
    except BaseException:
        if ed._uuid is None:
            ed._uuid = held
        raise
    finally:
        self._depth -= 1
    return {'plot': str(d.uuid), 'name': d.name, 'kind': d.kind}


PlotEditorCommandHost.new = _hostNewKeepsTheLeftPlot


# The same for workspace.plot_editor.duplicate_current(kind): the copy takes the kind, the source keeps its own.
def _hostDuplicateKeepsTheSource(self, kind=None):
    ed = self.editor
    held = ed._uuid
    if kind and kind != ed.kind() and held is not None:
        ed.flushPending()
        ed._uuid = None
    self._depth += 1
    try:
        self._switchKind(kind)
        d = PlotEditor.duplicateCurrentPlotLocal(ed)
    except BaseException:
        if ed._uuid is None:
            ed._uuid = held
        raise
    finally:
        self._depth -= 1
    return {'plot': str(d.uuid), 'name': d.name, 'kind': d.kind}


PlotEditorCommandHost.duplicateCurrent = _hostDuplicateKeepsTheSource


# ====================================================================== #
# R11.14 A2 switch (FF-1116l): the Plots page asks volume_ops for its numbers.
# The volume is never read in the window: ``_plotVolume`` gives the volume
# volume_ops holds for a time (``_case_volume.volumeAt``: the time cache in
# local mode, the data server in server mode); ``_askVolume`` runs a request
# there with the plot region rule G9 (mode 'case': '' = every named region of
# the case, without the undivided default mesh).  Tests inject a grid or a
# reader block in place of the ref (``volumeOf`` holds it for one request).
# ====================================================================== #
def _latestTimeValue(caseRoot):
    """D-17: the latest written time of ``caseRoot`` (None when it has none)."""
    from foamflow.services.results.results_service import ResultsService
    values = list(ResultsService.instance().context(caseRoot).values())
    return max(values) if values else None


async def _plotVolume(time=None, region: str = ''):
    """The volume of the open case at ``time`` (None = the latest written time,
    never the reader's last) as volume_ops holds it: a ``VolumeRef``.  ``region``
    picks the time directory as the time cache does (G9)."""
    from foamflow.services.workflow_api_facade import WorkflowAPIFacade
    from foamflow.volume_ops._case_volume import volumeAt
    root = Path(WorkflowAPIFacade.caseRoot())
    value = _latestTimeValue(root) if time is None else time
    if value is None:
        raise ValueError('No result is written in this case yet')
    return await volumeAt(root, value, region or None)


async def _askVolume(kind: str, params: dict, volume, region: str = ''):
    """``volume_ops.request(kind)`` on ``volume`` (a ``VolumeRef``, or an injected
    grid / block held for this request) with the G9 region rule."""
    from foamflow.volume_ops import request
    from foamflow.volume_ops._case_volume import volumeOf
    async with volumeOf(volume) as ref:
        return await request(kind, dict(params, mode='case', region=region or ''), ref)


async def _probeVolume(volume, pts, x, xLabel, wanted=(), region: str = ''):
    """``_probeFrame`` where the volume is held (``probe.line``)."""
    from foamflow.services.results_api import _plot_frames
    res = await _askVolume('probe.line', {'points': np.asarray(pts, dtype=float), 'wanted': list(wanted)},
                           volume, region)
    columns = dict(zip(res.value['names'], res.value['columns']))
    return _plot_frames.probe_frame_of(res.value['valid'], columns, pts, x, xLabel)


async def _frameVolume(volume, params: dict, region: str = ''):
    """A ``plot.frame`` (hist, scatter, wall) where the volume is held; None when
    the field (or the wall cut) is absent."""
    from foamflow.volume_ops.number_ops import frameOf
    return frameOf((await _askVolume('plot.frame', params, volume, region)).value)


# R11.26 plots (RG-39 to RG-43, RG-73 to RG-78): plot_editor_layout arranges the page, its first
# settings and the large chart. Appended so no cited line moves (FF-H712).
from foamflow.base.plot import plot_labels  # noqa: E402
from foamflow.view.results.plots.plot_sections import KindStack  # noqa: E402

_PlotEditorInitR1126 = PlotEditor.__init__


def _plotEditorInitR1126(self, workspace=None, parent=None, store=None):
    _PlotEditorInitR1126(self, workspace, parent, store)
    from foamflow.view.results.plots import plot_editor_layout
    plot_editor_layout.install(self)


_plotEditorInitR1126.__wrapped__ = _PlotEditorInitLocal   # the original body (it runs inside the earlier wraps)
_plotEditorInitR1126.__routed__ = _PlotEditorInitR1126
PlotEditor.__init__ = _plotEditorInitR1126


def _shownNames(frame):
    return plot_labels.namedFrame(frame)
