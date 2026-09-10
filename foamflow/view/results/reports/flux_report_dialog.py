#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Flux report (R6-T8, Fluent 'Flux Reports' parity).

One click computes the mass flux (phi surface sum) through EVERY boundary
via a surfaceFieldValue loop, shows a table with a net-imbalance row and
exports CSV / markdown / clipboard (R6-T9 export buttons).
"""
import os
import uuid
from pathlib import Path

import qasync
from PySide6.QtWidgets import (QCheckBox, QDialog, QFormLayout, QHBoxLayout,
                               QLineEdit, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from foamflow_core import utils
from foamflow_core.natural_name_uuid import uuidToNnstr
from foamflow_core.run import runPostProcessUtility
from widgets.async_message_box import AsyncMessageBox
from widgets.progress_dialog import ProgressDialog

from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.openfoam import parallel
from foamflow.openfoam.function_objects import FoDict
from foamflow.openfoam.function_objects.surface_field_value import (SurfaceReportType,
                                                                    foSurfaceFieldValueReport)
from foamflow.openfoam.post_processing.post_file_reader import readPostFile
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.view.results.reports.report_export import copyRows, exportRows
from foamflow.view.results.reports.report_definition_adapter import (
    saveReportDefinitionOptions)


class FluxReportDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Flux Report (all boundaries)'))
        self.resize(520, 420)

        layout = QVBoxLayout(self)
        self._table = QTableWidget(0, 3)
        self._table.setHorizontalHeaderLabels(
            [self.tr('Region'), self.tr('Boundary'), self.tr('Mass flux [kg/s]')])
        self._table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self._table)

        form = QFormLayout()
        self._field = QLineEdit('phi')
        self._field.setObjectName('field')
        form.addRow(self.tr('Flux field'), self._field)
        self._regionFilter = QLineEdit()
        self._regionFilter.setObjectName('regionFilter')
        self._regionFilter.setPlaceholderText(self.tr('empty = all regions'))
        form.addRow(self.tr('Region filter'), self._regionFilter)
        self._includeNet = QCheckBox(self.tr('Include net imbalance row'))
        self._includeNet.setObjectName('includeNet')
        self._includeNet.setChecked(True)
        form.addRow('', self._includeNet)
        layout.addLayout(form)

        buttons = QHBoxLayout()
        self._computeButton = QPushButton(self.tr('Compute'))
        self._computeButton.setObjectName('computeButton')
        self._computeButton.clicked.connect(self._compute)
        buttons.addWidget(self._computeButton)
        copyButton = QPushButton(self.tr('Copy'))
        copyButton.setObjectName('initCopyButton')
        copyButton.clicked.connect(self._copy)
        buttons.addWidget(copyButton)
        csvButton = QPushButton(self.tr('Export CSV'))
        csvButton.setObjectName('initCsvButton')
        csvButton.clicked.connect(lambda: self._export('csv'))
        buttons.addWidget(csvButton)
        mdButton = QPushButton(self.tr('Export Markdown'))
        mdButton.setObjectName('initMdButton')
        mdButton.clicked.connect(lambda: self._export('md'))
        buttons.addWidget(mdButton)
        buttons.addStretch()
        closeButton = QPushButton(self.tr('Close'))
        closeButton.setObjectName('initCloseButton')
        closeButton.clicked.connect(self.reject)
        buttons.addWidget(closeButton)
        layout.addLayout(buttons)

        self._rows = []     # (region, boundary, value)

    # ------------------------------------------------------------------ #
    @qasync.asyncSlot()
    async def _compute(self):
        saveReportDefinitionOptions(self)
        self._computeButton.setEnabled(False)
        seed = uuidToNnstr(uuid.uuid4())

        boundaries = []     # (bcid, rname, name); selector item.data is the bcid
        regionFilter = self._regionFilter.text().strip()
        for item in BoundaryDB.getBoundarySelectorItems():
            bcid = item.data
            rname = BoundaryDB.getBoundaryRegion(bcid)
            name = BoundaryDB.getBoundaryName(bcid)
            if regionFilter and rname != regionFilter:
                continue
            boundaries.append((bcid, rname, name))

        functions = {}
        names = {}
        for i, (bcid, rname, name) in enumerate(boundaries):
            foName = f'delete_me_{seed}_flux{i}'
            functions[foName] = foSurfaceFieldValueReport(
                name, self._field.text().strip() or 'phi',
                SurfaceReportType.MASS_FLOW_RATE, rname)
            names[foName] = (rname, name)

        if not functions:
            await AsyncMessageBox().information(self, self.tr('Flux Report'),
                                                self.tr('No boundaries found.'))
            self._computeButton.setEnabled(True)
            return

        progressDialog = ProgressDialog(self, self.tr('Flux Report'), openDelay=500)
        progressDialog.setLabelText(self.tr('Computing fluxes for {} boundaries...')
                                    .format(len(functions)))
        progressDialog.open()

        foDict = FoDict(f'delete_me_{seed}').build({'functions': functions})
        foDict.write()
        caseRoot = WorkflowAPIFacade.caseRoot()
        dictRelativePath = Path(os.path.relpath(foDict.fullPath(), caseRoot)).as_posix()
        proc = await runPostProcessUtility('-latestTime', '-dict', str(dictRelativePath),
                                           parallel=parallel.getEnvironment(), cwd=caseRoot)
        rc = await proc.wait()
        foDict.fullPath().unlink()

        if rc != 0:
            progressDialog.abort(self.tr('Computing failed'))
            self._computeButton.setEnabled(True)
            return

        self._rows = []
        for foName, (rname, name) in names.items():
            foPath = WorkflowAPIFacade.instance().get_post_processing_path(rname) / foName
            value = None
            files = list(foPath.glob('**/surfaceFieldValue.dat'))
            if files:
                try:
                    df = readPostFile(files[0])
                    value = float(df.iloc[0, 0])
                except Exception:
                    value = None
            utils.rmtree(foPath)
            self._rows.append((rname or 'default', name, value))

        self._fillTable()
        progressDialog.finish(self.tr('Calculation Completed'))
        self._computeButton.setEnabled(True)

    def _fillTable(self):
        rows = sorted(self._rows)
        net = sum(v for _, _, v in rows if v is not None)
        self._table.setRowCount(
            len(rows) + (1 if self._includeNet.isChecked() else 0))
        for r, (rname, name, value) in enumerate(rows):
            self._table.setItem(r, 0, QTableWidgetItem(rname))
            self._table.setItem(r, 1, QTableWidgetItem(name))
            self._table.setItem(r, 2, QTableWidgetItem(
                '—' if value is None else f'{value:.6g}'))
        if self._includeNet.isChecked():
            r = len(rows)
            self._table.setItem(r, 0, QTableWidgetItem(''))
            self._table.setItem(r, 1, QTableWidgetItem(self.tr('NET (imbalance)')))
            self._table.setItem(r, 2, QTableWidgetItem(f'{net:.6g}'))

    # ------------------------------------------------------------------ #
    def _asText(self, sep=',', header=True):
        lines = []
        if header:
            lines.append(sep.join(['region', 'boundary', 'massFlux']))
        net = 0.0
        for rname, name, value in sorted(self._rows):
            lines.append(sep.join([rname, name, '' if value is None else f'{value:.9g}']))
            net += value or 0.0
        if self._includeNet.isChecked():
            lines.append(sep.join(['', 'NET', f'{net:.9g}']))
        return '\n'.join(lines)

    def _exportRows(self):
        rows = []
        net = 0.0
        for rname, name, value in sorted(self._rows):
            rows.append([rname, name, '' if value is None else f'{value:.9g}'])
            net += value or 0.0
        if self._includeNet.isChecked():
            rows.append(['', 'NET', f'{net:.9g}'])
        return rows

    def _copy(self):
        copyRows(['region', 'boundary', 'massFlux'], self._exportRows())

    def _export(self, kind):
        if not self._rows:
            return
        exportRows(self, self.tr('Export Flux Report'),
                   ['Region', 'Boundary', 'Mass flux [kg/s]'],
                   self._exportRows(), kind)

    def applyReportDefinitionOptions(self, options: dict):
        self._field.setText(str(options.get('field', 'phi') or 'phi'))
        self._regionFilter.setText(str(options.get('region', '') or ''))
        self._includeNet.setChecked(bool(options.get('includeNet', True)))

    def reportDefinitionOptions(self) -> dict:
        return {
            'field': self._field.text().strip() or 'phi',
            'region': self._regionFilter.text().strip(),
            'includeNet': self._includeNet.isChecked(),
        }
