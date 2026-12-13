#!/usr/bin/env python
# -*- coding: utf-8 -*-

from pathlib import Path
import asyncio
import logging

import pandas as pd
import qasync
import shiboken6
from PySide6.QtCore import QMargins, QCoreApplication, QEvent
import numpy as np
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QToolButton, QComboBox, QSpinBox,
                               QButtonGroup, QFrame, QGridLayout, QLabel)
from PySide6QtAds import CDockWidget
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap

from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb import coredb
from foamflow.coredb.coredb import requireResolved
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.project import Project, SolverStatus
from foamflow.coredb.run_calculation_db import RunCalculationDB, TimeSteppingMethod
from foamflow.openfoam.solver_info_manager import SolverInfoManager, readExistingResiduals, residualFunctionObjects
from foamflow.view.widgets.chart_wigdet import ChartWidget, SIDE_MARGIN
from foamflow.view.theming import chart_style, themeManager

logger = logging.getLogger(__name__)


class ChartView(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)

        self._solverInfoManager = SolverInfoManager()
        self._project = Project.instance()
        self._loadGeneration = 0        # FRZ-07: bumps drop a pending history read
        self._closed = False

        self._connectSignalsSlots()

        # GH UA: X is the solver's Time column: the iteration on a steady run,
        # the simulated time in seconds on a transient one
        self._transient = False
        if GeneralDB.isTimeTransient():
            self._transient = True
            # FF-0114, the same three reads as `calculateMaxX` on the
            # same two addresses. This constructor was NOT driven to the
            # failure -- only the expression shape was read -- and the
            # fix is applied on that reading.
            db = CoreDBReader()
            timeSteppingMethod = db.getValue(RunCalculationDB.RUN_CALCULATION_XPATH + '/runConditions/timeSteppingMethod')
            if timeSteppingMethod == TimeSteppingMethod.FIXED.value:
                # 50 Residual points
                timeStep = float(requireResolved(
                    db.getValue(RunCalculationDB.RUN_CALCULATION_XPATH + '/runConditions/timeStepSize')))
                self._width = timeStep * 50
            else:
                # 10% of total case time
                endTime = float(requireResolved(
                    db.getValue(RunCalculationDB.RUN_CALCULATION_XPATH + '/runConditions/endTime')))
                self._width = endTime / 10
        else:
            # 50 Residual points
            self._width = 50

        self._chart = ChartWidget(self._width)
        self._chart.setTitle('Residuals')
        self._chart.logScaleOn()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(QMargins(40, 40, 40, 40))

        # Residual tools (N-09)
        self._logAxis = True            # the chart starts in log mode
        self._windowLast = 0            # 0 = whole run, N = last N iterations
        self._hidden = set()
        self._fieldButtons = {}
        self._buildTools(layout)

        # mockup `.rp`: the chart, and beside it the latest value of each
        # field with its trend (`.rtab`); the legend column shows in the
        # modern shell only (setShellLayout)
        self._body = QWidget()
        body = QHBoxLayout(self._body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self._chart, 1)
        self._legend = _ResidualTable()
        self._legend.hide()
        body.addWidget(self._legend)
        layout.addWidget(self._body)
        self._shellLayout = False
        self._converge = None

        self._applyThemeBackground()
        themeManager.themeChanged.connect(self._applyThemeBackground)
        # connected after ChartWidget's own handler, so it sees the rebuilt plot
        themeManager.themeChanged.connect(self._reapplyTools)

    # ---- N-09 residual tools ------------------------------------------

    def _buildTools(self, layout):
        self._tools = QWidget()
        self._tools.setObjectName('shell.residuals.tools')
        row = QHBoxLayout(self._tools)
        row.setContentsMargins(QMargins(0, 0, 0, 0))
        row.setSpacing(4)

        self._logButton = QToolButton()
        self._logButton.setObjectName('shell.residuals.logAxis')
        self._logButton.setCheckable(True)
        self._logButton.setChecked(True)
        self._logButton.setText(self.tr('Log'))
        self._logButton.setToolTip(self.tr('Logarithmic y axis'))
        self._logButton.toggled.connect(self.setLogAxis)
        row.addWidget(self._logButton)

        self._windowCombo = QComboBox()
        self._windowCombo.setObjectName('shell.residuals.window')
        self._windowCombo.addItem(self.tr('Whole run'), 'all')
        self._windowCombo.addItem(self.tr('Last N'), 'last')
        self._windowCombo.currentIndexChanged.connect(self._windowChanged)
        row.addWidget(self._windowCombo)

        self._windowSpin = QSpinBox()
        self._windowSpin.setObjectName('shell.residuals.windowCount')
        self._windowSpin.setRange(2, 1000000)
        self._windowSpin.setValue(50)
        self._windowSpin.setEnabled(False)
        self._windowSpin.valueChanged.connect(self._windowChanged)
        row.addWidget(self._windowSpin)

        # mockup `resTools()`: [Whole run | Last 50], one chip per field,
        # the 1e-5 convergence line and "open in the chart viewer"
        self._seg = QFrame()
        self._seg.setObjectName('shell.residuals.span')
        seg = QHBoxLayout(self._seg)
        seg.setContentsMargins(2, 2, 2, 2)
        seg.setSpacing(2)
        self._segGroup = QButtonGroup(self._seg)
        for key, text, tip in (('all', self.tr('Whole run'), self.tr('Every iteration so far')),
                               ('follow', self.tr('Last 50'), self.tr('Follow the newest 50, as today'))):
            b = QToolButton()
            b.setObjectName('shell.residuals.span.' + key)
            b.setCheckable(True)
            b.setText(text)
            b.setToolTip(tip)
            self._segGroup.addButton(b)
            seg.addWidget(b)
        self._segGroup.buttons()[0].setChecked(True)
        self._segGroup.buttonClicked.connect(
            lambda b: self.setWindow(50 if b.objectName().endswith('follow') else 0))
        self._seg.hide()
        row.addWidget(self._seg)

        self._fieldRow = QHBoxLayout()
        self._fieldRow.setSpacing(4)
        row.addLayout(self._fieldRow)

        self._convButton = QToolButton()
        self._convButton.setObjectName('shell.residuals.converge')
        self._convButton.setCheckable(True)
        self._convButton.setText('1e-5')
        self._convButton.setChecked(True)      # mockup: the line is on
        self._convButton.setToolTip(self.tr('Convergence line'))
        self._convButton.toggled.connect(self._applyConverge)
        self._convButton.hide()
        row.addWidget(self._convButton)

        self._viewerButton = QToolButton()
        self._viewerButton.setObjectName('shell.residuals.viewer')
        self._viewerButton.setText('\u2922')
        self._viewerButton.setToolTip(self.tr('Open Residuals in the chart viewer'))
        self._viewerButton.setAutoRaise(True)
        self._viewerButton.hide()
        row.addWidget(self._viewerButton)
        row.addStretch(1)

        layout.addWidget(self._tools)

    def setShellLayout(self, on):
        """The modern shell's pane (mockup `residualHTML`): its tools ride in
        the pane header, no title, no 40 px frame, the value column beside
        the chart. Off is today's chart (Classic)."""
        on = bool(on)
        self._shellLayout = on
        self.layout().setContentsMargins(QMargins(6, 4, 0, 0) if on else QMargins(40, 40, 40, 40))
        self._chart.setTitle('' if on else 'Residuals')
        for w in (self._logButton, self._windowCombo, self._windowSpin):
            w.setVisible(not on)
        for w in (self._seg, self._convButton, self._viewerButton):
            w.setVisible(on)
        if on and not self._logAxis:
            self.setLogAxis(True)        # the mockup's chart is always logarithmic
        self._legend.setVisible(on)
        self._showPlotLegend()
        self._syncSpan()
        self._styleChips()
        self._applyConverge()
        self._legend.refresh(self._chart._data, self._hidden)

    def _showPlotLegend(self):
        """The in-plot legend box (the chart is rebuilt on a theme switch or a
        clear, so this is re-applied)."""
        try:
            item = self._chart._chart.getPlotItem()
            legend = item.legend
            if legend is not None:
                legend.setVisible(not self._shellLayout)
            # mockup: plain axes, no grid, "Iteration" (transient: "Time [s]") under the x axis
            item.showGrid(not self._shellLayout, not self._shellLayout)
            axis = item.getAxis('bottom')
            xLabel = self.tr('Time [s]') if self._transient else self.tr('Iteration')
            axis.setLabel(xLabel if self._shellLayout else '')
            axis.showLabel(self._shellLayout)
        except (AttributeError, RuntimeError):
            pass

    def shellLayout(self):
        return self._shellLayout

    def setNarrow(self, narrow):
        """Down the right side the value column steps aside (`.rp.narrow`)."""
        self._legend.setVisible(self._shellLayout and not narrow)

    def viewerButton(self):
        return self._viewerButton

    def _syncSpan(self):
        b = self._segGroup.buttons()
        want = b[1] if self._windowLast > 0 else b[0]
        if not want.isChecked():
            want.setChecked(True)

    def _styleChips(self):
        from foamflow.view.theming.colors import tokenHex
        bd = tokenHex('border')
        for i, (name, b) in enumerate(self._fieldButtons.items()):
            color = chart_style.seriesColor(i)
            if self._shellLayout:
                # `.sch`: a pill, a short bar of the line colour; off: faded, struck
                b.setIcon(_barIcon(color))
                b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
                b.setStyleSheet(
                    f'QToolButton {{ border: 1px solid {bd}; border-radius: 9px; padding: 0 7px;'
                    f' font-size: 11px; background: transparent; }}'
                    f'QToolButton:!checked {{ text-decoration: line-through; color: {bd}; }}')
            else:
                b.setIcon(QIcon())
                b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
                b.setStyleSheet(f'QToolButton:checked {{ border-bottom: 3px solid {color}; }}')

    def _applyConverge(self, *_):
        """The 1e-5 line across the chart (re-made when the chart is rebuilt)."""
        import pyqtgraph as pg
        plot = self._chart._chart
        line = self._converge
        try:
            if line is not None and line.scene() is not None:
                plot.removeItem(line)
        except RuntimeError:
            pass
        self._converge = None
        if not (self._shellLayout and self._convButton.isChecked()):
            return
        from foamflow.view.theming.colors import tokenHex
        pos = -5.0 if self._logAxis else 1e-5
        self._converge = pg.InfiniteLine(pos=pos, angle=0, movable=False,
                                         pen=pg.mkPen(tokenHex('status.ok'),
                                                      width=1, style=Qt.PenStyle.DashLine))
        plot.addItem(self._converge)

    def setLogAxis(self, on):
        self._logAxis = bool(on)
        if self._logButton.isChecked() != self._logAxis:
            self._logButton.setChecked(self._logAxis)
            return
        self._chart._logScale = self._logAxis       # ChartWidget has no public "off"
        self._chart._chart.setLogMode(False, self._logAxis)
        self._applyConverge()      # FF-0818: the 1e-5 line sits at log10 in log mode; InfiniteLine has no setLogMode
        self._applyRange()

    def logAxis(self):
        return self._logAxis

    def setWindow(self, last):
        """last = 0 shows the whole run, N > 0 the last N iterations."""
        self._windowLast = int(last)
        self._windowCombo.blockSignals(True)
        self._windowCombo.setCurrentIndex(1 if self._windowLast > 0 else 0)
        self._windowCombo.blockSignals(False)
        self._windowSpin.setEnabled(self._windowLast > 0)
        if self._windowLast > 0:
            self._windowSpin.blockSignals(True)
            self._windowSpin.setValue(self._windowLast)
            self._windowSpin.blockSignals(False)
        self._applyRange()

    def _windowChanged(self, *_):
        last = self._windowSpin.value() if self._windowCombo.currentData() == 'last' else 0
        self.setWindow(last)

    def setFieldHidden(self, name, hidden):
        if hidden:
            self._hidden.add(name)
        else:
            self._hidden.discard(name)
        btn = self._fieldButtons.get(name)
        if btn is not None and btn.isChecked() == bool(hidden):
            btn.setChecked(not hidden)      # its toggled signal re-enters here
            return
        self._applyRange()

    def hiddenFields(self):
        return set(self._hidden)

    def _syncFieldButtons(self):
        data = self._chart._data
        names = [] if data is None else [c for c in data.columns if data[c].notna().any()]
        if names == list(self._fieldButtons):
            return
        while self._fieldRow.count():
            w = self._fieldRow.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        self._fieldButtons = {}
        for i, name in enumerate(names):
            b = QToolButton()
            b.setObjectName('shell.residuals.field.' + name)
            b.setCheckable(True)
            b.setChecked(name not in self._hidden)
            b.setText(name)
            b.toggled.connect(lambda checked, n=name: self.setFieldHidden(n, not checked))
            self._fieldRow.addWidget(b)
            self._fieldButtons[name] = b
        self._styleChips()

    def _reapplyTools(self, *_):
        self._applyRange()
        self._styleChips()                # LOOK-18: chip colours follow the theme's series cycle
        if self._shellLayout:
            self._chart.setTitle('')
            self._converge = None         # the theme rebuilt the plot
            self._applyConverge()

    def _toolsActive(self):
        return self._windowLast > 0 or bool(self._hidden)

    def _applyRange(self):
        """Hide fields and window the x axis; y is fitted to what stays visible."""
        chart = self._chart
        if self._shellLayout:
            self._syncSpan()
            self._showPlotLegend()
            self._legend.refresh(chart._data, self._hidden)
        for name, line in chart._lines.items():
            line.setVisible(name not in self._hidden)
        if not self._toolsActive():
            chart.fitChart()
            return
        data = chart._data
        if data is None or data.empty:
            return
        data = data.replace([np.inf, -np.inf], np.nan)
        index = data.index.to_numpy(dtype=float)
        if self._windowLast > 0:
            index = index[-self._windowLast:]
        minX, maxX = float(index[0]), float(index[-1])
        if maxX <= minX:
            maxX = minX + 1
        margin = (maxX - minX) * SIDE_MARGIN / (1 - 2 * SIDE_MARGIN)
        cols = [c for c in data.columns if c not in self._hidden]
        win = data.loc[(data.index >= minX) & (data.index <= maxX), cols]
        chart._chart.setXRange(minX - margin, maxX + margin)
        if win.empty:
            return
        if self._logAxis:
            pos = win[win > 0]
            lo, hi = pos.min().min(), pos.max().max()
            if np.isnan(lo) or np.isnan(hi):
                return
            chart._chart.setYRange(float(np.log10(lo / 10)), float(np.log10(hi * 10)))
        else:
            lo, hi = win.min().min(), win.max().max()
            if np.isnan(lo) or np.isnan(hi):
                return
            pad = (hi - lo) * SIDE_MARGIN or max(abs(lo), 1.0) * 0.1
            chart._chart.setYRange(float(lo - pad), float(hi + pad))

    def _applyThemeBackground(self, *_):
        # Match the chart plot background so the 40px margin blends in.
        self.setStyleSheet(f'background-color: {themeManager.colorHex("chart.bg")};')

    def _connectSignalsSlots(self):
        self._solverInfoManager.residualsUpdated.connect(self._updated)
        self._solverInfoManager.flushed.connect(self._flushed)

        self._project.projectClosed.connect(self._projectClosed)
        self._project.solverStatusChanged.connect(self._solverStatusChanged)

        WorkflowAPIFacade.instance().case_loaded.connect(self._caseLoaded)
        WorkflowAPIFacade.instance().case_cleared.connect(self._clear)
        WorkflowAPIFacade.instance().result_cleared.connect(self._clear)

    def _disconnectSignalsSlots(self):
        self._solverInfoManager.residualsUpdated.disconnect(self._updated)
        self._solverInfoManager.flushed.disconnect(self._flushed)

        self._project.projectClosed.disconnect(self._projectClosed)
        self._project.solverStatusChanged.disconnect(self._solverStatusChanged)

        WorkflowAPIFacade.instance().case_loaded.disconnect(self._caseLoaded)
        WorkflowAPIFacade.instance().case_cleared.disconnect(self._clear)
        WorkflowAPIFacade.instance().result_cleared.disconnect(self._clear)

    def startDrawing(self):
        self._solverInfoManager.startCollecting(Path(WorkflowAPIFacade.caseRoot()).resolve(), coredb.CoreDB().getRegions(), residualFunctionObjects())

    def stopDrawing(self):
        self._solverInfoManager.stopCollecting()

    def loadExistingDrawing(self):
        """Returns an awaitable that draws the residual history (FRZ-07).

        The CoreDB reads happen here, on the GUI thread; the file parse runs in
        a worker thread and its result comes back through the event loop. A
        result that arrives after the case, the run or the dock changed is
        dropped."""
        case_root = WorkflowAPIFacade.caseRoot()
        if not case_root:
            return self._loadExisting(None, None)

        self._loadGeneration += 1
        args = (Path(case_root).resolve(), coredb.CoreDB().getRegions(), residualFunctionObjects())
        return self._loadExisting(self._loadGeneration, args)

    async def _loadExisting(self, generation, args):
        if args is None:
            return
        try:
            data = await asyncio.to_thread(readExistingResiduals, *args)
        except Exception:
            logger.warning('Reading the residual history failed', exc_info=True)
            return
        if generation != self._loadGeneration or self._closed or not shiboken6.isValid(self):
            return
        if data is None or data.empty:
            return

        self._chart.dataUpdated(data)
        self._syncFieldButtons()
        self._applyRange()

    def _dropPendingLoad(self):
        self._loadGeneration += 1

    @qasync.asyncSlot()
    async def _caseLoaded(self):
        self._dropPendingLoad()
        self._chart.clear()
        self._syncFieldButtons()  # FF-0848: no chips of the previous case
        if WorkflowAPIFacade.instance().is_solver_running():
            self.startDrawing()
        elif WorkflowAPIFacade.instance().is_solver_ended():
            await self.loadExistingDrawing()

    def _clear(self):
        self._dropPendingLoad()
        self._chart.clear()
        self._syncFieldButtons()

    def _projectClosed(self):
        self._dropPendingLoad()
        self.stopDrawing()

    @qasync.asyncSlot()
    async def _solverStatusChanged(self, status, name, liveStatusChanged):
        if status == SolverStatus.NONE:
            self._dropPendingLoad()
            self._chart.clear()
            self._syncFieldButtons()  # FF-0848
        elif status == SolverStatus.RUNNING:
            self._dropPendingLoad()
            self.startDrawing()
        else:
            self.stopDrawing()
            if status in (SolverStatus.ENDED, SolverStatus.ERROR):
                await asyncio.sleep(0.3)
                if not self._closed:
                    await self.loadExistingDrawing()

    def _updated(self, data: pd.DataFrame):
        self._chart.dataUpdated(data)
        self._syncFieldButtons()
        if self._toolsActive():
            self._applyRange()
        elif self._shellLayout:
            self._showPlotLegend()
            self._legend.refresh(self._chart._data, self._hidden)

    def _flushed(self):
        self._applyRange()

    def closeEvent(self, event):
        self._closed = True
        self._dropPendingLoad()
        themeManager.themeChanged.disconnect(self._reapplyTools)
        self._disconnectSignalsSlots()

        super().closeEvent(event)


class ChartDock(CDockWidget):
    def __init__(self, dockManager=None):
        super().__init__(*(() if dockManager is None else (dockManager,)), self._title())
        self.setObjectName('regionC.residuals')

        self._widget = ChartView()
        self.setWidget(self._widget)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.setWindowTitle(self._title())

        super().changeEvent(event)

    def _title(self):
        return QCoreApplication.translate('ChartDock', 'Residuals')


def _barIcon(color):
    """The `.sch i` swatch: a 10 x 3 bar of the line colour."""
    pm = QPixmap(20, 12)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawRoundedRect(0, 1.5, 10, 3, 1.5, 1.5)
    p.end()
    return QIcon(pm)


class _ResidualTable(QFrame):
    """Mockup `.rtab`: per field a swatch, the latest residual and its trend
    against 20 iterations back (down, up or flat; green under 1e-5), then
    "N iterations - arrows: last 20". 190 px, a hairline on its left."""

    BACK = 20

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('shell.residuals.table')
        self.setFixedWidth(190)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(0)
        self._grid = QGridLayout()
        self._grid.setHorizontalSpacing(4)
        self._grid.setVerticalSpacing(0)
        lay.addLayout(self._grid)
        self._foot = QLabel()
        self._foot.setObjectName('shell.residuals.table.foot')
        lay.addWidget(self._foot)
        lay.addStretch(1)
        self._rows = {}
        self._restyle()
        themeManager.themeChanged.connect(self._restyle)

    def _restyle(self, *_):
        from foamflow.view.theming.colors import tokenHex
        bd = tokenHex('border')
        mu = tokenHex('text.muted')
        tx = tokenHex('text.primary')
        self._ok = tokenHex('status.ok')     # LOOK-10: 'status.success' was no token
        self._tx = tx
        self.setStyleSheet(
            f'QFrame#shell\\.residuals\\.table {{ border: none; border-left: 1px solid {bd}; }}'
            f'QFrame#shell\\.residuals\\.table QLabel {{ font-size: 11px; color: {tx};'
            f' padding: 3px 2px; border-bottom: 1px solid {bd}; }}'
            f'QLabel#shell\\.residuals\\.table\\.foot {{ color: {mu}; border: none; padding-top: 6px; }}')
        for i, (name, (n, _v, _a)) in enumerate(self._rows.items()):
            n.setText(self._swatchText(i, name))   # LOOK-18: the theme's series cycle

    @staticmethod
    def _swatchText(index, name):
        return f'<span style="color:{chart_style.seriesColor(index)}">&#9632;</span>&nbsp;{name}'

    def rows(self):
        return {k: (v.text(), a.text()) for k, (_n, v, a) in self._rows.items()}

    def refresh(self, data, hidden=()):
        if data is None:
            data = pd.DataFrame()
        names = [c for c in data.columns if data[c].notna().any()]
        if list(self._rows) != names:
            for n, v, a in self._rows.values():
                for w in (n, v, a):
                    w.deleteLater()
            self._rows = {}
            for i, name in enumerate(names):
                n = QLabel(name)
                n.setText(self._swatchText(i, name))
                v, a = QLabel(), QLabel()
                v.setObjectName('shell.residuals.value.' + name)
                a.setObjectName('shell.residuals.trend.' + name)
                a.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                for c, w in enumerate((n, v, a)):
                    self._grid.addWidget(w, i, c)
                self._rows[name] = (n, v, a)
        count = 0
        for name, (n, v, a) in self._rows.items():
            col = data[name].dropna()
            count = max(count, len(col))
            if col.empty:
                continue
            now = float(col.iloc[-1])
            back = float(col.iloc[max(0, len(col) - self.BACK)])
            v.setText(f'{now:.2e}')
            a.setText('\u2193' if now < back * .98 else '\u2191' if now > back * 1.02 else '\u2192')
            a.setStyleSheet(f'color: {self._ok if now < 1e-5 else self._tx};')
            for w in (n, v, a):
                w.setEnabled(name not in hidden)
        self._foot.setText(self.tr('%d iterations \u00b7 arrows: last %d') % (count, self.BACK))


# --------------------------------------------------------------------------- command layer
# App API (S6-8): every residuals tool runs as an operation of the docks family
# (foamflow/commands/docks, ``docks.residuals.*``). The provider below is what
# those operations call; the ``...Local`` methods hold the bodies the slots had.

def _residualsProblem(reason, message):
    from foamflow.commands import PreconditionFailed
    return PreconditionFailed(message, reason=reason)


class ResidualsCommandHost:
    """The Residuals chart of one window, for the ``docks.residuals.*``
    operations. Plain values in and out; refusals are command errors."""

    def __init__(self, view: 'ChartView'):
        self._view = view

    def alive(self) -> bool:
        try:
            import shiboken6
            return shiboken6.isValid(self._view) and not self._view._closed
        except Exception:  # noqa: BLE001 - not a Qt object: alive while referenced
            return not self._view._closed

    def owns(self, obj) -> bool:
        return obj is self._view

    def state(self) -> dict:
        v = self._view
        data = v._chart._data
        fields = [] if data is None else [str(c) for c in data.columns if data[c].notna().any()]
        return {'log_axis': v.logAxis(), 'window_last': v._windowLast, 'hidden': sorted(v.hiddenFields()),
                'fields': fields, 'converge_line': bool(v._convButton.isChecked()),
                'converge_shown': v._converge is not None, 'shell_layout': v.shellLayout(),
                'transient': v._transient, 'x_label': 'Time [s]' if v._transient else 'Iteration',
                'points': 0 if data is None else int(len(data))}

    def data(self) -> dict:
        """The residuals as plotted: x (the solver's Time column) and one list
        per field (NaN and infinities are null)."""
        data = self._view._chart._data
        if data is None or data.empty:
            return {'x': [], 'series': {}}
        x = [float(t) for t in data.index.to_numpy(dtype=float)]
        series = {str(c): [float(y) for y in data[c].to_numpy(dtype=float, na_value=np.nan)]
                  for c in data.columns}
        return {'x': x, 'series': series}

    def setLogAxis(self, on) -> dict:
        self._view.setLogAxisLocal(on)
        return self.state()

    def setWindow(self, last) -> dict:
        self._view.setWindowLocal(last)
        return self.state()

    def setFieldHidden(self, name, hidden) -> dict:
        self._view.setFieldHiddenLocal(name, hidden)
        return self.state()

    def setConverge(self, on) -> dict:
        v = self._view
        if v._convButton.isChecked() != bool(on):
            v._convButton.setChecked(bool(on))     # its signal draws or removes the line
        else:
            v._applyConvergeLocal()
        return self.state()


def _viaResiduals(self, op, params, local):
    from foamflow.commands.shell import host
    return host.via('residuals', op, params, local, owner=self, log=logger)


def _initResiduals(self, *args, **kwargs):
    _residualsInit(self, *args, **kwargs)
    # the 1e-5 button: its toggle is the converge operation (the line itself is
    # re-made by _applyConverge from the other paths, as before)
    self._convButton.toggled.disconnect(self._applyConverge)
    self._convButton.toggled.connect(self._convergeToggled)
    from foamflow.commands.shell import host
    self._commandHost = ResidualsCommandHost(self)
    host.attach('residuals', self._commandHost)


def _convergeToggled(self, on):
    return _viaResiduals(self, 'docks.residuals.converge.set', {'on': bool(on)}, self._applyConvergeLocal)


def _setLogAxis(self, on):
    return _viaResiduals(self, 'docks.residuals.log_axis.set', {'on': bool(on)},
                         lambda: self.setLogAxisLocal(on))


def _setWindow(self, last):
    return _viaResiduals(self, 'docks.residuals.window.set', {'last': int(last)},
                         lambda: self.setWindowLocal(last))


def _setFieldHidden(self, name, hidden):
    return _viaResiduals(self, 'docks.residuals.field.set', {'name': str(name), 'hidden': bool(hidden)},
                         lambda: self.setFieldHiddenLocal(name, hidden))


_residualsInit = ChartView.__init__
for _slot, _new in (('setLogAxis', _setLogAxis), ('setWindow', _setWindow),
                    ('setFieldHidden', _setFieldHidden), ('_applyConverge', None)):
    setattr(ChartView, _slot + 'Local', getattr(ChartView, _slot))
    if _new is not None:
        _new.__name__ = _slot
        _new.__qualname__ = 'ChartView.' + _slot
        setattr(ChartView, _slot, _new)
_convergeToggled.__qualname__ = 'ChartView._convergeToggled'
ChartView._convergeToggled = _convergeToggled
_initResiduals.__name__ = '__init__'
_initResiduals.__qualname__ = 'ChartView.__init__'
_initResiduals.__wrapped__ = _residualsInit      # inspect.getsource still reads the body
ChartView.__init__ = _initResiduals
del _slot, _new


# FF-0259 (owner's decision 2026-11-19): the residual chart is named "residuals": the
# same stable id for the project, given on the first load and stored with it.
_residualsInitUnkeyed = ChartView.__init__


def _initResidualsKeyed(self, *args, **kwargs):
    _residualsInitUnkeyed(self, *args, **kwargs)
    from foamflow.base.plot import chart_ids
    self._chart.setChartKey(chart_ids.residuals_key())
    chart = self._chart

    def _assignOnLoad(*_):
        try:
            chart.chartId()
        except RuntimeError:        # the chart's widget is already deleted
            pass
        except Exception:   # noqa: BLE001 - the chart keeps working without its id stored
            import logging
            logging.getLogger(__name__).exception('residuals: the chart id was not stored')

    WorkflowAPIFacade.instance().case_loaded.connect(_assignOnLoad)
    self._assignChartIdOnLoad = _assignOnLoad


_initResidualsKeyed.__name__ = '__init__'
_initResidualsKeyed.__qualname__ = 'ChartView.__init__'
_initResidualsKeyed.__wrapped__ = _residualsInitUnkeyed
ChartView.__init__ = _initResidualsKeyed
