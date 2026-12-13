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


def _micrometres(metres):
    return None if metres is None else metres * 1e6


class DPMSummaryDialog(QDialog):
    # GH U-2: units in the headers; d in µm as the Quantities particle report shows it
    HEADERS = ['Cloud', 'Time [s]', 'Count', 'd_min [µm]', 'd_mean [µm]', 'd_max [µm]',
               'Total mass [kg]', 'age_min [s]', 'age_max [s]', 'Notes']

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

        form = QFormLayout(); layout.addLayout(form)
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
        # 'form' joined its layout above, while still empty (layout_items.py)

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

        self._shownOnce = False  # first refresh runs in showEvent (FF-H650)

    def _refresh(self):
        saveReportDefinitionOptions(self)
        caseDir = result_files.case_root()
        self._rows = []
        if caseDir is None or not FileSystem.hasCase():
            self._fill()
            return
        # A case root that was set and has since been removed (a closed or
        # deleted case, or a test that deleted its temp dir) is no case, not
        # an exception out of showEvent (FF-H763, residual of FF-H650).
        try:
            clouds = _withConfiguredClouds(list(discoverAllClouds(caseDir)), self._includeEmpty.isChecked())
        except OSError:
            clouds = []
        cloudFilter = self._cloudFilter.text().strip()
        for cloud in clouds:
            if cloudFilter and cloudFilter not in cloud:
                continue
            dirs = lagrangianTimeDirs(caseDir, cloud)
            if not dirs:
                if self._includeEmpty.isChecked():
                    self._rows.append([cloud, '', 0, '', '', '', '', '', '', ''])
                continue
            selectedDirs = [dirs[-1]] if self._latestOnly.isChecked() else dirs
            for timeValue, timeDir in selectedDirs:
                data = self._readCloudOrRow(cloud, timeValue, timeDir)  # None: a row names why
                if data is None:
                    continue
                stats = computeStats(
                    data.scalarFields.get('d'),
                    rho=data.scalarFields.get('rho'),
                    ages=data.scalarFields.get('age'),
                    nParticles=data.scalarFields.get('nParticle'),
                    count=len(data.positions))
                self._rows.append([
                    cloud, f'{timeValue:g}',
                    stats.count,
                    self._fmt(_micrometres(stats.dMin)),
                    self._fmt(_micrometres(stats.dMean)),
                    self._fmt(_micrometres(stats.dMax)),
                    self._fmt(stats.totalMass),
                    self._fmt(stats.ageMin),
                    self._fmt(stats.ageMax), '; '.join(data.notes),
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
        self._latestOnly.setChecked(str(options.get('latestOnly', True)).strip().lower() in _TRUE)
        self._includeEmpty.setChecked(str(options.get('includeEmpty', False)).strip().lower() in _TRUE)
        self._refresh()

    def reportDefinitionOptions(self) -> dict:
        return {
            'cloudFilter': self._cloudFilter.text().strip(),
            'latestOnly': self._latestOnly.isChecked(),
            'includeEmpty': self._includeEmpty.isChecked(),
        }

    def showEvent(self, event):
        # Constructing the dialog must not read the filesystem (FF-H650);
        # the first scan happens when it is shown, later ones on Refresh.
        super().showEvent(event)
        if not self._shownOnce:
            self._shownOnce = True
            self._refresh()

    def _readCloudOrRow(self, cloud, timeValue, timeDir):
        """The cloud at ``timeDir`` (lagrangian/ or Lagrangian/, root or merged
        from processor*/), or None after appending a row that names why it
        cannot be read -- one unreadable cloud must not empty the whole report."""
        try:
            return readCloud(timeDir, cloud, wantedFields=('d', 'rho', 'age', 'nParticle'))
        except (ValueError, OSError) as exc:
            self._rows.append([cloud, f'{timeValue:g}', '', '', '', '', '', '', '', str(exc)])
            return None


from foamflow.services.results import result_files  # noqa: E402  W3-B

# Saved options come back as strings: bool('False') is True (WP-F integration).
_TRUE = ('true', '1', 'yes', 'on')


def _configuredCloudNames() -> list:
    """Names of the clouds the case's Discrete Phase Model defines (FA-RL3-3)."""
    try:
        from foamflow.base.model.DPM_model import DPMModelManager, DPMParticleType
        if DPMModelManager.particleType() == DPMParticleType.NONE:
            return []
        return [c.name for c in (DPMModelManager.properties().clouds or []) if getattr(c, 'name', '')]
    except Exception:  # noqa: BLE001 -- no project / no DPM model: no configured clouds
        return []


def _withConfiguredClouds(clouds: list, includeEmpty: bool) -> list:
    """FA-RL3-3: clouds are discovered from time dirs, so none was ever without time
    data; with "Show clouds with no time data" the configured clouds that wrote none
    are added."""
    if includeEmpty:
        clouds += [c for c in _configuredCloudNames() if c not in clouds]
    return clouds


# GW.6 lane E (widget audit 2026-12-07, results/07, owner approved): the regrouped layout.
# Appended so no register-cited line moves (FF-H712); see report_regroup.py.
from foamflow.view.results.reports import report_regroup as _gw6Regroup  # noqa: E402

_gw6Regroup.install(DPMSummaryDialog)
