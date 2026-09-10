#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
import logging

from PySide6.QtWidgets import (QGroupBox, QHBoxLayout, QListWidget,
                               QListWidgetItem, QPushButton, QVBoxLayout)

from foamflow.base.report.report import (FunctionObjectReportConfiguration,
                                         ReportManager)
from foamflow.openfoam.function_objects.registry import get_function_object_registry
from foamflow.view.widgets.content_page import ContentPage

from .collateral_fields_report_dialog import CollateralFieldsReportDialog
from .dpm_summary_dialog import DPMSummaryDialog
from .force_report_dialog import ForceReportDialog
from .function_object_report_dialog import FunctionObjectReportDialog
from .point_report_dialog import PointReportDialog
from .surface_report_dialog import SurfaceReportDialog
from .flux_report_dialog import FluxReportDialog
from .volume_report_dialog import VolumeReportDialog

from .reports_page_ui import Ui_ReportsPage


logger = logging.getLogger(__name__)


class ReportsPage(ContentPage):
    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_ReportsPage()
        self._ui.setupUi(self)
        self._functionObjectReport = QPushButton(self.tr('Function Object'), self)
        self._functionObjectReport.setObjectName('functionObjectReport')
        self._functionObjectReport.setMinimumSize(0, 48)
        self._ui.verticalLayout_6.addWidget(self._functionObjectReport)

        # R6-T8: one-click mass-flux table over all boundaries
        self._fluxReport = QPushButton(self.tr('Flux Report (All Boundaries)'), self)
        self._fluxReport.setObjectName('fluxReport')
        self._fluxReport.setMinimumSize(0, 48)
        self._ui.verticalLayout_6.addWidget(self._fluxReport)

        self._dpmSummary = QPushButton(self.tr('DPM Summary'), self)
        self._dpmSummary.setObjectName('dpmSummary')
        self._dpmSummary.setMinimumSize(0, 48)
        self._ui.verticalLayout_6.addWidget(self._dpmSummary)

        self._buildSavedReportsWorkspace()
        self._applyRegistryMetadata()
        self._connectSignalsSlots()
        self._load()

    def _buildSavedReportsWorkspace(self):
        # Plan R1: surface saved report definitions / function-object reports
        # as a workspace list on the page itself (previously _load() was empty
        # and saved reports were only reachable from inside the FO dialog).
        group = QGroupBox(self.tr('Saved Reports'), self)
        layout = QVBoxLayout(group)
        self._savedList = QListWidget(group)
        self._savedList.setObjectName('savedList')
        self._savedList.itemDoubleClicked.connect(lambda _i: self._openSelected())
        layout.addWidget(self._savedList)

        actions = QHBoxLayout()
        self._openButton = QPushButton(self.tr('Open / Edit'), group)
        self._openButton.setObjectName('openButton')
        self._duplicateButton = QPushButton(self.tr('Duplicate'), group)
        self._duplicateButton.setObjectName('duplicateButton')
        self._deleteButton = QPushButton(self.tr('Delete'), group)
        self._deleteButton.setObjectName('deleteButton')
        self._openButton.clicked.connect(self._openSelected)
        self._duplicateButton.clicked.connect(self._duplicateSelected)
        self._deleteButton.clicked.connect(self._deleteSelected)
        actions.addWidget(self._openButton)
        actions.addWidget(self._duplicateButton)
        actions.addWidget(self._deleteButton)
        actions.addStretch(1)
        layout.addLayout(actions)

        # Insert before the trailing vertical spacer.
        self._ui.verticalLayout_4.insertWidget(
            self._ui.verticalLayout_4.count() - 1, group)

    def showEvent(self, ev):
        if not ev.spontaneous():
            self._load()

        return super().showEvent(ev)

    def _load(self):
        if not hasattr(self, '_savedList'):
            return
        self._savedList.clear()
        for report in ReportManager.getFunctionObjectReports():
            item = QListWidgetItem(
                self.tr('{0}  [{1}]').format(report.name, report.functionObjectKey))
            item.setData(256, ('function', report))
            self._savedList.addItem(item)
        for definition in ReportManager.getReportDefinitions():
            item = QListWidgetItem(
                self.tr('{0}  [{1}]').format(definition.name, definition.kind))
            item.setData(256, ('definition', definition))
            self._savedList.addItem(item)

    def _selectedSaved(self):
        item = self._savedList.currentItem()
        return item.data(256) if item is not None else (None, None)

    @qasync.asyncSlot()
    async def _openSelected(self):
        kind, obj = self._selectedSaved()
        if kind == 'function':
            self._dialog = FunctionObjectReportDialog(self)
            index = self._dialog._savedReports.findText(obj.name)
            if index >= 0:
                self._dialog._savedReports.setCurrentIndex(index)
            self._dialog.open()

    def _duplicateSelected(self):
        kind, obj = self._selectedSaved()
        if kind != 'function':
            return
        copy = FunctionObjectReportConfiguration.new(obj.functionObjectKey)
        copy.name = ReportManager.newName()
        copy.region = obj.region
        copy.patches = list(obj.patches)
        copy.fields = list(obj.fields)
        copy.expressionRefs = list(obj.expressionRefs)
        copy.direction = obj.direction
        copy.layerCount = obj.layerCount
        ReportManager.addFunctionObjectReport(copy)
        self._load()

    def _deleteSelected(self):
        kind, obj = self._selectedSaved()
        if kind == 'function':
            ReportManager.removeFunctionObjectReport(obj.uuid)
        elif kind == 'definition':
            ReportManager.removeReportDefinition(obj.uuid)
        self._load()

    def _applyRegistryMetadata(self):
        registry = get_function_object_registry()
        buttons = registry.report_buttons()
        for button_name, specs in buttons.items():
            button = getattr(self._ui, button_name, None)
            if button is None:
                continue
            names = ', '.join(sorted(spec.display_name for spec in specs))
            button.setToolTip(self.tr('Creates report function objects: {0}').format(names))

    def _connectSignalsSlots(self):
        self._ui.forceReport.clicked.connect(self._forceReportClicked)
        self._ui.pointReport.clicked.connect(self._pointReportClicked)
        self._ui.surfaceReport.clicked.connect(self._surfaceReportClicked)
        self._ui.volumeReport.clicked.connect(self._volumeReportClicked)
        self._ui.collateralFieldsReprot.clicked.connect(self._collateralFieldsReportClicked)
        self._functionObjectReport.clicked.connect(self._functionObjectReportClicked)
        self._fluxReport.clicked.connect(self._fluxReportClicked)
        self._dpmSummary.clicked.connect(self._dpmSummaryClicked)

    @qasync.asyncSlot()
    async def _forceReportClicked(self):
        self._dialog = ForceReportDialog(self)
        self._dialog.open()

    @qasync.asyncSlot()
    async def _pointReportClicked(self):
        self._dialog = PointReportDialog(self)
        self._dialog.open()

    @qasync.asyncSlot()
    async def _surfaceReportClicked(self):
        self._dialog = SurfaceReportDialog(self)
        self._dialog.open()

    @qasync.asyncSlot()
    async def _volumeReportClicked(self):
        self._dialog = VolumeReportDialog(self)
        self._dialog.open()

    @qasync.asyncSlot()
    async def _collateralFieldsReportClicked(self):
        self._dialog = CollateralFieldsReportDialog(self)
        self._dialog.open()

    @qasync.asyncSlot()
    async def _fluxReportClicked(self):
        self._dialog = FluxReportDialog(self)
        self._dialog.open()

    @qasync.asyncSlot()
    async def _functionObjectReportClicked(self):
        self._dialog = FunctionObjectReportDialog(self)
        self._dialog.open()

    @qasync.asyncSlot()
    async def _dpmSummaryClicked(self):
        self._dialog = DPMSummaryDialog(self)
        self._dialog.open()
