# -*- coding: utf-8 -*-
"""DPM cloud summary report."""
from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QDialog, QFormLayout, QHBoxLayout,
                               QLineEdit, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from foamflow.base.render.lagrangian_core import (computeStats, discoverAllClouds,
                                                  lagrangianTimeDirs)
from foamflow.base.render.sources import readCloud
from foamflow.openfoam.file_system import FileSystem
from foamflow.view.results.reports.report_export import copyRows, exportRows
from foamflow.view.results.reports.report_definition_adapter import (
    saveReportDefinitionOptions)


class DPMSummaryDialog(QDialog):
    HEADERS = ['Cloud', 'Time', 'Count', 'd_min', 'd_mean', 'd_max',
               'Total mass', 'age_min', 'age_max']

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle(self.tr('DPM Summary'))
        self.resize(760, 360)
        self._rows = []

        layout = QVBoxLayout(self)
        self._table = QTableWidget(0, len(self.HEADERS))
        self._table.setHorizontalHeaderLabels(self.HEADERS)
        self._table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self._table)

        form = QFormLayout()
        self._cloudFilter = QLineEdit()
        self._cloudFilter.setObjectName('cloudFilter')
        self._cloudFilter.setPlaceholderText(self.tr('empty = all clouds'))
        form.addRow(self.tr('Cloud filter'), self._cloudFilter)
        self._latestOnly = QCheckBox(self.tr('Latest time only'))
        self._latestOnly.setObjectName('latestOnly')
        self._latestOnly.setChecked(True)
        form.addRow('', self._latestOnly)
        self._includeEmpty = QCheckBox(self.tr('Show clouds with no time data'))
        self._includeEmpty.setObjectName('includeEmpty')
        form.addRow('', self._includeEmpty)
        layout.addLayout(form)

        buttons = QHBoxLayout()
        refresh = QPushButton(self.tr('Refresh'))
        refresh.setObjectName('initRefresh')
        refresh.clicked.connect(self._refresh)
        buttons.addWidget(refresh)
        copy = QPushButton(self.tr('Copy'))
        copy.setObjectName('initCopy')
        copy.clicked.connect(lambda: copyRows(self.HEADERS, self._rows))
        buttons.addWidget(copy)
        csv = QPushButton(self.tr('Export CSV'))
        csv.setObjectName('initCsv')
        csv.clicked.connect(lambda: exportRows(
            self, self.tr('Export DPM Summary'), self.HEADERS, self._rows, 'csv'))
        buttons.addWidget(csv)
        md = QPushButton(self.tr('Export Markdown'))
        md.setObjectName('initMd')
        md.clicked.connect(lambda: exportRows(
            self, self.tr('Export DPM Summary'), self.HEADERS, self._rows, 'md'))
        buttons.addWidget(md)
        buttons.addStretch()
        close = QPushButton(self.tr('Close'))
        close.setObjectName('initClose')
        close.clicked.connect(self.reject)
        buttons.addWidget(close)
        layout.addLayout(buttons)

        self._refresh()

    def _refresh(self):
        saveReportDefinitionOptions(self)
        caseDir = FileSystem.caseRoot()
        self._rows = []
        if caseDir is None:
            self._fill()
            return
        cloudFilter = self._cloudFilter.text().strip()
        for cloud in discoverAllClouds(caseDir):
            if cloudFilter and cloudFilter not in cloud:
                continue
            dirs = lagrangianTimeDirs(caseDir, cloud)
            if not dirs:
                if self._includeEmpty.isChecked():
                    self._rows.append([cloud, '', 0, '', '', '', '', '', ''])
                continue
            selectedDirs = [dirs[-1]] if self._latestOnly.isChecked() else dirs
            for timeValue, timeDir in selectedDirs:
                data = readCloud(timeDir, cloud,
                                 wantedFields=('d', 'rho', 'age', 'nParticle'))
                stats = computeStats(
                    data.scalarFields.get('d'),
                    rho=data.scalarFields.get('rho'),
                    ages=data.scalarFields.get('age'),
                    nParticles=data.scalarFields.get('nParticle'),
                    count=len(data.positions))
                self._rows.append([
                    cloud,
                    f'{timeValue:g}',
                    stats.count,
                    self._fmt(stats.dMin),
                    self._fmt(stats.dMean),
                    self._fmt(stats.dMax),
                    self._fmt(stats.totalMass),
                    self._fmt(stats.ageMin),
                    self._fmt(stats.ageMax),
                ])
        self._fill()

    @staticmethod
    def _fmt(value):
        return '' if value is None else f'{value:.9g}'

    def _fill(self):
        self._table.setRowCount(len(self._rows))
        for row, values in enumerate(self._rows):
            for col, value in enumerate(values):
                self._table.setItem(row, col, QTableWidgetItem(str(value)))

    def applyReportDefinitionOptions(self, options: dict):
        self._cloudFilter.setText(str(options.get('cloudFilter', '') or ''))
        self._latestOnly.setChecked(bool(options.get('latestOnly', True)))
        self._includeEmpty.setChecked(bool(options.get('includeEmpty', False)))
        self._refresh()

    def reportDefinitionOptions(self) -> dict:
        return {
            'cloudFilter': self._cloudFilter.text().strip(),
            'latestOnly': self._latestOnly.isChecked(),
            'includeEmpty': self._includeEmpty.isChecked(),
        }
