#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""A one-off chart result hosted in the dock column.

Results > Plots spawns one PlotDock per "Plot" press, so each plotted chart
lands as its own tab next to Console / Mesh / Residuals / Monitor instead of
being crammed into the Plots content page. The framing (40px margin + chart
background) matches the Residuals dock (see chart_dock.ChartView).
"""

import pandas as pd
from PySide6.QtCore import QMargins
from PySide6.QtWidgets import QWidget, QVBoxLayout
from PySide6QtAds import CDockWidget

from foamflow.view.widgets.chart_wigdet import ChartWidget
from foamflow.view.theming import themeManager


class PlotView(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)

        self._chart = ChartWidget()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(QMargins(40, 40, 40, 40))
        layout.addWidget(self._chart)
        self._chart.showProperties(True)     # UI-E-012: every plot tab carries its properties panel

        self._applyThemeBackground()
        themeManager.themeChanged.connect(self._applyThemeBackground)

    def _applyThemeBackground(self, *_):
        # Match the chart plot background so the 40px margin blends in.
        self.setStyleSheet(f'background-color: {themeManager.colorHex("chart.bg")};')

    def setData(self, data: pd.DataFrame, title: str = None, logY: bool = False):
        self._chart.clear()
        if title:
            self._chart.setTitle(title)
        if logY:
            self._chart.logScaleOn()
        self._chart.dataUpdated(data)
        self._chart.fitChart()

    def updateData(self, data: pd.DataFrame):
        """In-place refresh (live History) without rebuilding the plot."""
        self._chart.dataUpdated(data)
        self._chart.fitChart()


class PlotDock(CDockWidget):
    def __init__(self, title: str, dockManager=None):
        super().__init__(*(() if dockManager is None else (dockManager,)), title)

        self._view = PlotView()
        self.setWidget(self._view)

    def setData(self, data: pd.DataFrame, title: str = None, logY: bool = False):
        self._view.setData(data, title, logY)

    def chart(self):
        return self._view._chart

    def updateData(self, data: pd.DataFrame):
        self._view.updateData(data)

    def close(self):
        self._view.close()
        super().close()
