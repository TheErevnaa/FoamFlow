#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync

from foamflow_core.pfloat import PFloat
from widgets.async_message_box import AsyncMessageBox

from foamflow.base.boundary.boundary_patch import OpenChannelInletPatch
from foamflow.base.boundary.open_channel_port import OpenChannelInlet
from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import CoreDBWriter
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.region_db import RegionDB
from foamflow.services.boundary.boundary_service import BoundaryService
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from .open_channel_inlet_dialog_ui import Ui_OpenChannelInletDialog
from .conditional_widget_helper import ConditionalWidgetHelper


class OpenChannelInletDialog(ResizableDialog):
    RELATIVE_XPATH = '/openChannelInlet'

    def __init__(self, parent, bcid):
        super().__init__(parent)
        self._ui = Ui_OpenChannelInletDialog()
        self._ui.setupUi(self)

        # P3-C: Enforce minimum boundaries
        self.setMinimumSize(500, 400)

        # P1-E: Programmatic QScrollArea wrapping
        from PySide6.QtWidgets import QScrollArea
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        self.layout().removeWidget(self._ui.dialogContents)
        scroll.setWidget(self._ui.dialogContents)
        self.layout().insertWidget(0, scroll)

        self._bcid = bcid
        self._xpath = BoundaryDB.getXPath(bcid)

        # Apply numeric validators with live feedback
        from foamflow.view.widgets.numeric_validators import apply_numeric_validator_with_feedback
        apply_numeric_validator_with_feedback(self._ui.volumeFlowRate, 'volumeFlowRate', self.tr('Volume Flow Rate'), xpath=self._xpath + '/flowRate/volumeFlowRate')

        self._turbulenceWidget = None
        self._scalarsWidget = None
        self._speciesWidget = None

        layout = self._ui.dialogContents.layout()
        rname = BoundaryDB.getBoundaryRegion(bcid)
        self._turbulenceWidget = ConditionalWidgetHelper.turbulenceWidget(self._xpath, layout)
        self._scalarsWidget = ConditionalWidgetHelper.userDefinedScalarsWidget(rname, layout)
        self._speciesWidget = ConditionalWidgetHelper.speciesWidget(RegionDB.getMaterial(rname), layout)

        self._connectSignalsSlots()
        self._load()

    @qasync.asyncSlot()
    async def _accept(self):
        try:
            writer = CoreDBWriter()

            if not self._turbulenceWidget.appendToWriter(writer):
                return

            if not self._scalarsWidget.appendToWriter(writer, self._xpath + '/userDefinedScalars'):
                return

            if not await self._speciesWidget.appendToWriter(writer, self._xpath + '/species'):
                return

            data = OpenChannelInletPatch(
                openChannelInlet=OpenChannelInlet(
                    volumeFlowRate=str(PFloat(self._ui.volumeFlowRate.text(), self.tr("Volume Flow Rate")))),
                turbulence=self._turbulenceWidget.data())

            BoundaryService.updateBoundaryCondition(self._bcid, data, writer)
        except ValueError as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
            return

        self.accept()

    def _load(self):
        db = coredb.CoreDB()
        path = self._xpath + self.RELATIVE_XPATH

        self._ui.volumeFlowRate.setText(db.getValue(path + '/volumeFlowRate'))

        self._turbulenceWidget.load()
        self._scalarsWidget.load(self._xpath + '/userDefinedScalars')
        self._speciesWidget.load(self._xpath + '/species')

    def _connectSignalsSlots(self):
        self._ui.ok.clicked.connect(self._accept)
