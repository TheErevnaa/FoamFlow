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
                               QTabWidget, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from foamflow.base.render.plot_math import (arcLength, cumulativeAlong, fftAmplitude,
                                            histogramSeries, isUniformDt,
                                            writeOpenFoamTable)
from foamflow.openfoam.file_system import FileSystem
from foamflow.openfoam.openfoam_reader import OpenFOAMReader
from foamflow.openfoam.post_processing.post_file_reader import readPostFile
from foamflow.view.widgets.content_page import ContentPage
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
    try:
        parts = [float(x) for x in text.split(',')]
        return tuple(parts[:3]) if len(parts) >= 3 else default
    except ValueError:
        return default


class PlotExportDialog(QDialog):
    def __init__(self, parent, title):
        super().__init__(parent)
        self.setWindowTitle(title)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        pathRow = QHBoxLayout()
        self._path = QLineEdit()
        self._path.setObjectName('path')
        pathRow.addWidget(self._path, 1)
        browse = QPushButton(self.tr('Browse...'))
        browse.setObjectName('plotExportBrowse')
        browse.clicked.connect(self._browse)
        pathRow.addWidget(browse)
        form.addRow(self.tr('Destination'), pathRow)
        self._format = QComboBox()
        self._format.setObjectName('format')
        for label, value in (('CSV', 'csv'), ('Text', 'txt'), ('PNG image', 'png')):
            self._format.addItem(label, value)
        self._format.currentIndexChanged.connect(self._formatChanged)
        form.addRow(self.tr('Format'), self._format)
        self._width = QSpinBox(minimum=320, maximum=12000)
        self._width.setObjectName('width')
        self._width.setValue(1600)
        form.addRow(self.tr('Image width'), self._width)
        self._height = QSpinBox(minimum=240, maximum=12000)
        self._height.setObjectName('height')
        self._height.setValue(900)
        form.addRow(self.tr('Image height'), self._height)
        self._lineWidth = QDoubleSpinBox(decimals=1, minimum=0.1, maximum=20.0)
        self._lineWidth.setObjectName('lineWidth')
        self._lineWidth.setValue(2.0)
        form.addRow(self.tr('Line thickness'), self._lineWidth)
        self._marker = QComboBox()
        self._marker.setObjectName('marker')
        for label, value in ((self.tr('None'), ''), ('Circle', 'o'),
                             ('Square', 's'), ('Triangle', '^'), ('Point', '.')):
            self._marker.addItem(label, value)
        form.addRow(self.tr('Marker style'), self._marker)
        self._xRange = QLineEdit()
        self._xRange.setObjectName('xRange')
        self._xRange.setPlaceholderText(self.tr('min,max or empty'))
        form.addRow(self.tr('X axis range'), self._xRange)
        self._yRange = QLineEdit()
        self._yRange.setObjectName('yRange')
        self._yRange.setPlaceholderText(self.tr('min,max or empty'))
        form.addRow(self.tr('Y axis range'), self._yRange)
        self._legend = QCheckBox(self.tr('Show legend'))
        self._legend.setObjectName('legend')
        self._legend.setChecked(True)
        form.addRow('', self._legend)
        self._fontSize = QSpinBox(minimum=6, maximum=72)
        self._fontSize.setObjectName('fontSize')
        self._fontSize.setValue(11)
        form.addRow(self.tr('Font size'), self._fontSize)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._formatChanged()

    def _browse(self):
        suffix = '.' + self._format.currentData()
        fileName, _ = QFileDialog.getSaveFileName(
            self, self.tr('Export Plot'), self._path.text(),
            'CSV (*.csv);;Text (*.txt);;PNG image (*.png)')
        if fileName:
            self._path.setText(str(Path(fileName).with_suffix(suffix)))

    def _formatChanged(self):
        kind = self._format.currentData()
        text = self._path.text().strip()
        if text:
            self._path.setText(str(Path(text).with_suffix('.' + kind)))
        enabled = kind == 'png'
        for widget in (self._width, self._height, self._lineWidth, self._marker,
                       self._xRange, self._yRange, self._legend, self._fontSize):
            widget.setEnabled(enabled)

    def options(self):
        kind = self._format.currentData()
        text = self._path.text().strip()
        return {
            'kind': kind,
            'path': Path(text).with_suffix('.' + kind) if text else None,
            'width': self._width.value(),
            'height': self._height.value(),
            'lineWidth': self._lineWidth.value(),
            'marker': self._marker.currentData(),
            'xRange': self._xRange.text().strip(),
            'yRange': self._yRange.text().strip(),
            'legend': self._legend.isChecked(),
            'fontSize': self._fontSize.value(),
        }


def _range(text):
    if not text:
        return None
    try:
        lo, hi = [float(v.strip()) for v in text.split(',', 1)]
        return lo, hi
    except ValueError:
        return None


def _exportPlotData(parent, title, data: pd.DataFrame):
    if data is None or data.empty:
        return
    dialog = PlotExportDialog(parent, title)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return
    options = dialog.options()
    path = options['path']
    if path is None:
        return
    if options['kind'] == 'csv':
        data.to_csv(path)
    elif options['kind'] == 'txt':
        data.to_csv(path, sep='\t')
    else:
        try:
            import matplotlib.pyplot as plt
        except ImportError:
            QMessageBox.warning(parent, title,
                                parent.tr('matplotlib is required for PNG plot export.'))
            return
        dpi = 100
        fig, ax = plt.subplots(figsize=(options['width'] / dpi,
                                        options['height'] / dpi), dpi=dpi)
        data.plot(ax=ax, linewidth=options['lineWidth'],
                  marker=options['marker'] or None)
        xr = _range(options['xRange'])
        yr = _range(options['yRange'])
        if xr:
            ax.set_xlim(*xr)
        if yr:
            ax.set_ylim(*yr)
        if not options['legend']:
            legend = ax.get_legend()
            if legend is not None:
                legend.remove()
        ax.tick_params(labelsize=options['fontSize'])
        ax.xaxis.label.set_size(options['fontSize'])
        ax.yaxis.label.set_size(options['fontSize'])
        fig.tight_layout()
        fig.savefig(path)
        plt.close(fig)


async def _readInternalMesh(time: str = None):
    from foamflow_core.openfoam.polymesh import collectInternalMesh
    async with OpenFOAMReader() as reader:
        if time is not None:
            try:
                reader.setTimeValue(float(time))
            except (TypeError, ValueError):
                pass
        await reader.update()
        mBlock = reader.getOutput()
    return await collectInternalMesh(mBlock)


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
        self._n = QSpinBox(minimum=2, maximum=100000)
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
        self._cumulative = QCheckBox(self.tr('Cumulative sum along axis'))
        self._cumulative.setObjectName('cumulative')
        form.addRow(self._cumulative)
        self._logY = QCheckBox(self.tr('Log Y axis'))
        self._logY.setObjectName('logY')
        form.addRow(self._logY)
        layout.addWidget(box)

        buttons = QHBoxLayout()
        rakeButton = QPushButton(self.tr('From Rake...'))
        rakeButton.setObjectName('initRakeButton')
        rakeButton.clicked.connect(self._fromRake)
        buttons.addWidget(rakeButton)
        plotButton = QPushButton(self.tr('Plot'))
        plotButton.setObjectName('xyPlotButton')
        plotButton.clicked.connect(self._plot)
        buttons.addWidget(plotButton)
        exportButton = QPushButton(self.tr('Export Plot'))
        exportButton.setObjectName('xyExportButton')
        exportButton.clicked.connect(self._exportPlot)
        buttons.addWidget(exportButton)
        profileButton = QPushButton(self.tr('Export OpenFOAM Profile'))
        profileButton.setObjectName('initProfileButton')
        profileButton.clicked.connect(self._exportProfile)
        buttons.addWidget(profileButton)
        buttons.addStretch()
        layout.addLayout(buttons)

        self._hint = QLabel(self.tr('Define a line and press Plot. The line is probed '
                                    'through the latest time step of the case; the '
                                    'result opens as a new chart tab in the dock panel.'))
        self._hint.setWordWrap(True)
        layout.addWidget(self._hint)
        layout.addStretch(1)
        self._data: pd.DataFrame = None
        self._plotCount = 0

    def _fromRake(self):
        from foamflow.base.scaffold.line_scaffold import LineScaffold
        from foamflow.base.scaffold.rake_scaffold import RakeScaffold
        from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB

        rakes = [s for s in ScaffoldsDB().getScaffolds().values()
                 if isinstance(s, RakeScaffold)]
        legacyLines = [s for s in ScaffoldsDB().getScaffolds().values()
                       if isinstance(s, LineScaffold)
                       and not isinstance(s, RakeScaffold)]
        choices = rakes + legacyLines
        if not choices:
            QMessageBox.information(self, self.tr('Rake'),
                                    self.tr('No line/rake scaffolds are defined.'))
            return
        names = [s.name for s in choices]
        name, ok = QInputDialog.getItem(
            self, self.tr('Rake'), self.tr('Line/rake scaffold:'),
            names, 0, False)
        if not ok:
            return
        scaffold = choices[names.index(name)]
        self._p1.setText(','.join([scaffold.point1X, scaffold.point1Y,
                                   scaffold.point1Z]))
        self._p2.setText(','.join([scaffold.point2X, scaffold.point2Y,
                                   scaffold.point2Z]))
        self._n.setValue(scaffold.numberOfSamples)

    @qasync.asyncSlot()
    async def _plot(self):
        try:
            data = await self._probe()
        except Exception as exc:
            logger.exception('XY probe failed')
            QMessageBox.warning(self, self.tr('XY Plot'), str(exc))
            return
        if data is None or data.empty:
            QMessageBox.information(self, self.tr('XY Plot'),
                                    self.tr('No data sampled — check that the line '
                                            'crosses the domain.'))
            return
        self._data = data
        self._plotCount += 1
        _showPlot(self.tr('XY {0}').format(self._plotCount), data,
                  logY=self._logY.isChecked())

    async def _probe(self) -> pd.DataFrame:
        from vtkmodules.vtkCommonCore import vtkPoints
        from vtkmodules.vtkCommonDataModel import vtkPolyData
        from vtkmodules.vtkFiltersCore import vtkProbeFilter
        from vtkmodules.util.numpy_support import vtk_to_numpy

        internal = await _readInternalMesh()
        p1 = np.array(_vec3(self._p1.text()))
        p2 = np.array(_vec3(self._p2.text(), (1, 0, 0)))
        n = self._n.value()
        pts = p1[None, :] + (p2 - p1)[None, :] * np.linspace(0, 1, n)[:, None]

        vp = vtkPoints()
        for p in pts:
            vp.InsertNextPoint(*p)
        poly = vtkPolyData()
        poly.SetPoints(vp)

        probe = vtkProbeFilter()
        probe.SetInputData(poly)
        probe.SetSourceData(internal)
        probe.Update()
        out = probe.GetOutput()
        pd_ = out.GetPointData()
        valid = vtk_to_numpy(pd_.GetArray('vtkValidPointMask')).astype(bool) \
            if pd_.GetArray('vtkValidPointMask') is not None else np.ones(n, bool)

        axis = self._xAxis.currentData()
        if axis == 'arc':
            x = arcLength(pts)
            xLabel = 's'
        else:
            x = pts[:, {'x': 0, 'y': 1, 'z': 2}[axis]]
            xLabel = axis

        wanted = [f.strip() for f in self._fields.text().split(',') if f.strip()]
        columns = {}
        for i in range(pd_.GetNumberOfArrays()):
            name = pd_.GetArrayName(i)
            if name in ('vtkValidPointMask',) or (wanted and name not in wanted):
                continue
            arr = vtk_to_numpy(pd_.GetArray(i))
            if arr.ndim > 1:
                columns[f'mag({name})'] = np.linalg.norm(arr, axis=1)
                for c, suffix in enumerate('xyz'[:arr.shape[1]]):
                    if wanted:
                        columns[f'{name}_{suffix}'] = arr[:, c]
            else:
                columns[name] = arr

        data = pd.DataFrame(columns, index=pd.Index(x, name=xLabel))[valid]
        if self._cumulative.isChecked():
            for c in data.columns:
                xs, cum = cumulativeAlong(data.index.to_numpy(), data[c].to_numpy())
                data = data.copy()
                data[c] = pd.Series(cum, index=xs)
        return data

    def _exportPlot(self):
        _exportPlotData(self, self.tr('Export XY Plot'), self._data)

    def _exportProfile(self):
        """R6-T6: OpenFOAM #include-able table of the first column."""
        if self._data is None or self._data.empty:
            return
        fileName, _ = QFileDialog.getSaveFileName(self, self.tr('Export Profile'), '', '(*)')
        if fileName:
            col = self._data.columns[0]
            writeOpenFoamTable(fileName, self._data.index.to_numpy(),
                               self._data[col].to_numpy(),
                               comment=f'{col} profile exported by FOAMFlow')


# ====================================================================== #
# History tab (R6-T3)
# ====================================================================== #
class HistoryTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)

        left = QVBoxLayout()
        self._tree = QTreeWidget()
        self._tree.setHeaderLabel(self.tr('postProcessing'))
        self._tree.setSelectionMode(QTreeWidget.SelectionMode.ExtendedSelection)
        left.addWidget(self._tree)
        refreshButton = QPushButton(self.tr('Rescan'))
        refreshButton.setObjectName('initRefreshButton')
        refreshButton.clicked.connect(self._scan)
        left.addWidget(refreshButton)
        plotButton = QPushButton(self.tr('Plot selected'))
        plotButton.setObjectName('historyPlotButton')
        plotButton.clicked.connect(self._plot)
        left.addWidget(plotButton)
        exportButton = QPushButton(self.tr('Export Plot'))
        exportButton.setObjectName('historyExportButton')
        exportButton.clicked.connect(self._exportPlot)
        left.addWidget(exportButton)
        self._live = QCheckBox(self.tr('Live refresh (2 s)'))
        self._live.setObjectName('live')
        self._live.toggled.connect(self._toggleLive)
        left.addWidget(self._live)
        layout.addLayout(left, stretch=1)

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
        root = FileSystem.caseRoot() / 'postProcessing'
        if not root.is_dir():
            return
        for path in sorted(root.rglob('*')):
            if path.suffix in ('.dat', '.csv') or (path.is_file() and path.suffix == ''):
                if not path.is_file():
                    continue
                item = QTreeWidgetItem([str(path.relative_to(root))])
                item.setData(0, Qt.ItemDataRole.UserRole, str(path))
                self._tree.addTopLevelItem(item)

    def _buildData(self):
        paths = self.selectedPaths() or self._selectedPaths
        if not paths:
            return None
        self._selectedPaths = paths
        frames = []
        for p in paths:
            try:
                df = readPostFile(p)
                stem = Path(p).parent.parent.name
                df = df.add_prefix(f'{stem}/')
                frames.append(df)
            except Exception:
                logger.exception('failed reading %s', p)
        if not frames:
            return None
        return pd.concat(frames, axis=1)

    def _plot(self):
        data = self._buildData()
        if data is None:
            return
        self._plotCount += 1
        self._data = data
        self._dock = _showPlot(self.tr('History {0}').format(self._plotCount), data)

    def _refresh(self):
        """Live-mode tick: update the most recent History dock in place rather
        than spawning a fresh tab every two seconds."""
        if self._dock is None:
            return
        data = self._buildData()
        if data is None:
            return
        try:
            self._dock.updateData(data)
            self._data = data
        except RuntimeError:
            # The dock tab was closed by the user — stop refreshing it.
            self._dock = None
            self._timer.stop()
            self._live.setChecked(False)

    def _toggleLive(self, on):
        if on:
            if self._dock is None:
                self._plot()
            self._timer.start()
        else:
            self._timer.stop()

    def _exportPlot(self):
        if self._data is None:
            self._data = self._buildData()
        _exportPlotData(self, self.tr('Export History Plot'), self._data)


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
        self._bins = QSpinBox(minimum=2, maximum=1000)
        self._bins.setObjectName('bins')
        self._bins.setValue(32)
        form.addRow(self.tr('Bins'), self._bins)
        layout.addLayout(form)
        buttons = QHBoxLayout()
        plotButton = QPushButton(self.tr('Plot'))
        plotButton.setObjectName('histogramPlotButton')
        plotButton.clicked.connect(self._plot)
        buttons.addWidget(plotButton)
        exportButton = QPushButton(self.tr('Export Plot'))
        exportButton.setObjectName('histogramExportButton')
        exportButton.clicked.connect(self._exportPlot)
        buttons.addWidget(exportButton)
        buttons.addStretch()
        layout.addLayout(buttons)
        layout.addStretch(1)
        self._data = None
        self._plotCount = 0

    @qasync.asyncSlot()
    async def _plot(self):
        from vtkmodules.util.numpy_support import vtk_to_numpy
        try:
            internal = await _readInternalMesh()
        except Exception as exc:
            QMessageBox.warning(self, self.tr('Histogram'), str(exc))
            return
        name = self._field.text().strip()
        arr = internal.GetPointData().GetArray(name)
        if arr is None:
            arr = internal.GetCellData().GetArray(name)
        if arr is None:
            QMessageBox.information(self, self.tr('Histogram'),
                                    self.tr('Field "{}" not found.').format(name))
            return
        values = vtk_to_numpy(arr)
        if values.ndim > 1:
            values = np.linalg.norm(values, axis=1)
        centers, counts = histogramSeries(values, bins=self._bins.value())
        self._data = pd.DataFrame({f'count({name})': counts},
                                  index=pd.Index(centers, name=name))
        self._plotCount += 1
        _showPlot(self.tr('Histogram {0}').format(self._plotCount), self._data)

    def _exportPlot(self):
        _exportPlotData(self, self.tr('Export Histogram Plot'), self._data)


# ====================================================================== #
# FFT tab (R6-T5)
# ====================================================================== #
class FftTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        form = QFormLayout()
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
        layout.addLayout(form)
        plotButton = QPushButton(self.tr('Plot spectrum'))
        plotButton.setObjectName('fftPlotButton')
        plotButton.clicked.connect(self._plot)
        layout.addWidget(plotButton)
        exportButton = QPushButton(self.tr('Export Plot'))
        exportButton.setObjectName('fftExportButton')
        exportButton.clicked.connect(self._exportPlot)
        layout.addWidget(exportButton)
        layout.addStretch(1)
        self._data = None
        self._plotCount = 0

    def _browse(self):
        fileName, _ = QFileDialog.getOpenFileName(
            self, self.tr('Series file'), str(FileSystem.caseRoot() / 'postProcessing'),
            'Data (*.dat *.csv);;All (*)')
        if fileName:
            self._file.setText(fileName)

    def _plot(self):
        path = self._file.text().strip()
        if not path:
            return
        try:
            df = readPostFile(path)
        except Exception as exc:
            QMessageBox.warning(self, 'FFT', str(exc))
            return
        column = self._column.text().strip() or df.columns[0]
        if column not in df.columns:
            QMessageBox.information(self, 'FFT',
                                    self.tr('Column "{}" not found. Available: {}')
                                    .format(column, ', '.join(map(str, df.columns))))
            return
        times = df.index.to_numpy(dtype=float)
        values = df[column].to_numpy(dtype=float)
        if not isUniformDt(times):
            QMessageBox.information(self, 'FFT', self.tr(
                'Time step is not uniform — the series is resampled before the FFT.'))
        freq, amp = fftAmplitude(times, values, window=self._window.currentData())
        if len(freq) == 0:
            return
        if self._output.currentData() == 'period':
            with np.errstate(divide='ignore'):
                x = 1.0 / freq
            data = pd.DataFrame({f'amp({column})': amp[::-1]},
                                index=pd.Index(x[::-1], name='T (s)'))
        else:
            data = pd.DataFrame({f'amp({column})': amp},
                                index=pd.Index(freq, name='f (Hz)'))
        self._data = data
        self._plotCount += 1
        _showPlot(self.tr('FFT {0}').format(self._plotCount), data)

    def _exportPlot(self):
        _exportPlotData(self, self.tr('Export FFT Plot'), self._data)


# ====================================================================== #
class PlotsPage(ContentPage):
    def __init__(self, parent):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        tabs.setObjectName('initTabs')
        tabs.addTab(XyTab(), self.tr('XY'))
        tabs.addTab(HistoryTab(), self.tr('History'))
        tabs.addTab(HistogramTab(), self.tr('Histogram'))
        tabs.addTab(FftTab(), self.tr('FFT'))
        layout.addWidget(tabs)
