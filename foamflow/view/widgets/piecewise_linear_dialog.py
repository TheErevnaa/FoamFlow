#!/usr/bin/env python
# -*- coding: utf-8 -*-

from typing import Optional

from PySide6.QtWidgets import QDialog, QMessageBox

import pyqtgraph as pg

from foamflow.view.theming import chart_style
from .piecewise_linear_dialog_ui import Ui_PiecewiseLinearDialog


class PiecewiseLinearDialog(QDialog):
    def __init__(self, parent, chartTitle: str, indexName: str, indexUnit: str, dataNames: list[str], dataUnit: str, data: Optional[list[list[float]]] = None):
        super().__init__(parent)

        self._ui = Ui_PiecewiseLinearDialog()
        self._ui.setupUi(self)

        indexLabel = f'{indexName} ({indexUnit})' if indexUnit else indexName
        dataLabel  = f'{", ".join(dataNames)} ({dataUnit})' if dataUnit else f'{", ".join(dataNames)}'

        plotWidget = self._ui.plotWidget
        self._chartTitle = chartTitle
        self._indexLabel = indexLabel
        self._dataLabel = dataLabel
        plotWidget.setMinimumHeight(150)
        plotWidget.showGrid(x=True, y=True)

        self._plotDataItems: list[pg.PlotDataItem] = []
        for _ in range(len(dataNames)):
            # colours: _applyChartTheme (the theme's series cycle)
            self._plotDataItems.append(plotWidget.plot([], [], symbol='o', symbolSize=4))

        tableLabels = [indexLabel] + [f'{name} ({dataUnit})' if dataUnit else name for name in dataNames]
        self._ui.tableWidget.setup(tableLabels, data)

        self._connectSignalsSlots()

        # Room for the plot and for the data sheet (141 px = header + a few rows), and
        # both share the height; the buttons get a comfortable width.
        self.setMinimumWidth(460)
        self._ui.tableWidget.setMinimumHeight(141)
        self._ui.splitter.setStretchFactor(0, 1)
        self._ui.splitter.setStretchFactor(1, 1)
        self._ui.verticalLayout.setStretchFactor(self._ui.splitter, 1)
        for button in self._ui.buttonBox.buttons():
            button.setMinimumWidth(88)

        # Plot colours come from the chart style helper (LOOK-18) and are
        # re-read when the theme changes.
        chart_style.bindChart(self, self._applyChartTheme)

        self._updateChart()

    def _applyChartTheme(self):
        chart_style.stylePlotWidget(self._ui.plotWidget, title=self._chartTitle, xLabel=self._indexLabel,
                                    yLabel=self._dataLabel, gridAlpha=0.5)
        for i, item in enumerate(self._plotDataItems):
            color = chart_style.seriesColor(i)
            item.setPen(chart_style.seriesPen(i))
            item.setSymbolBrush(pg.mkBrush(color=color))
            item.setSymbolPen(pg.mkPen(color=color, width=1))

    def _connectSignalsSlots(self):
        self._ui.tableWidget.dataUpdated.connect(self._updateChart)

    def _updateChart(self):
        data = self._ui.tableWidget.getData()
        data = [list(x) for x in zip(*data)]  # transpose the data to use it in pyqtgraph
        for i in range(len(data)-1):
            self._plotDataItems[i].setData(data[0], data[i+1])

    def accept(self):
        if not self._ui.tableWidget.isDataComplete(ascendingFirstColumn=True):
            QMessageBox.warning(self,
                self.tr('Table value integrity error'),
                self.tr('Table values must conform to the rules below:<br/>'
                        '  - The values in the first column must be in ascending order.<br/>'
                        '  - Empty cells are not allowed within the data range.'))
            return

        super().accept()

    def getData(self):
        return self._ui.tableWidget.getData()
