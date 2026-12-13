#!/usr/bin/env python
# -*- coding: utf-8 -*-

from copy import deepcopy
from uuid import uuid4

import qasync

from PySide6.QtWidgets import QDialog, QListWidgetItem, QMenu

from foamflow.base.dynamic_mesh.motion_function import MotionFunction, MotionFunctionType
from foamflow.base.event_bus import EventBus
from foamflow.coredb.cell_zone_db import CellZoneDB
from foamflow.view.setup.dynamic_mesh.motion_functions.motion_function_widget import MotionFunctionWidget, FUNCTION_TYPE_NAMES
from foamflow.view.setup.dynamic_mesh.motion_functions.motion_function_dialogs import MOTION_FUNCTION_DIALOGS
from foamflow.view.widgets.multi_selector_dialog import MultiSelectorDialog
from widgets.async_message_box import AsyncMessageBox

from .motion_definition_dialog_ui import Ui_MotionDefinitionDialog
from foamflow.view.setup.themed_style import mutedStyle
from foamflow.commands.dynamic_mesh import motion_rules
from foamflow.view.setup.dynamic_mesh.drop_down_button import styleAsDropDown


class MotionDefinitionDialog(QDialog):
    def __init__(self, parent, motionDefinition, existingNames=None):
        super().__init__(parent)

        self._ui = Ui_MotionDefinitionDialog()
        self._ui.setupUi(self)
        # the entire-domain hint is part of bottomNote (the hidden cellZonesNote label is gone)
        mutedStyle(self._ui.bottomNote)
        mutedStyle(self._ui.mfEmptyHint, 'font-style: italic;')

        self._motionDefinition = motionDefinition
        self._motionFunctions = [deepcopy(mf) for mf in motionDefinition.motionFunctions]
        self._existingNames = existingNames or set()

        self._ui.name.setText(motionDefinition.name)

        self._addMenu = QMenu(self._ui.addButton)
        for ft in [MotionFunctionType.ROTATION, MotionFunctionType.ROTATING_OSCILLATION,
                    MotionFunctionType.LINEAR_TRANSLATION, MotionFunctionType.LINEAR_OSCILLATION,
                    MotionFunctionType.MANUAL_POSITION, MotionFunctionType.SDA,
                    MotionFunctionType.SIX_DOF_MOTION, MotionFunctionType.AXIS_ROTATION]:
            action = self._addMenu.addAction(FUNCTION_TYPE_NAMES[ft])
            action.setData(ft)
            action.triggered.connect(lambda checked=False, ftype=ft: self._addMotionFunction(ftype))
        self._ui.addButton.setMenu(self._addMenu)
        styleAsDropDown(self._ui.addButton)     # GW.6 28: a real drop-down button, not text

        self._connectSignalsSlots()

        self._loadMotionFunctions()
        self._setCellZones(motionDefinition.cellZones)

    def _connectSignalsSlots(self):
        self._ui.selectButton.clicked.connect(self._selectCellZones)
        self._ui.mfList.customContextMenuRequested.connect(self._showContextMenu)
        self._ui.ok.clicked.connect(self._accept)
        self._ui.cancel.clicked.connect(self.reject)

    def _loadMotionFunctions(self):
        self._ui.mfList.clear()
        for mf in self._motionFunctions:
            widget = MotionFunctionWidget(mf)
            item = QListWidgetItem()
            item.setSizeHint(widget.size())
            self._ui.mfList.addItem(item)
            self._ui.mfList.setItemWidget(item, widget)
        self._refreshEmptyHint()

    def _refreshEmptyHint(self):
        """GW.6 28: '(none - add at least one motion function)' while the list is empty."""
        self._ui.mfEmptyHint.setVisible(not self._motionFunctions)

    def _setCellZones(self, cellZones):
        self._pendingCellZones = list(cellZones)  # FA-A33-2: written in _accept, not on Select

        self._ui.cellZones.clear()
        for czid in cellZones:
            self._ui.cellZones.addItem(CellZoneDB.getCellZoneText(czid))

    def _addMotionFunction(self, functionType: MotionFunctionType):
        mf = motion_rules.new_motion_function(functionType.value, len(self._motionFunctions) + 1)
        self._dialog = MOTION_FUNCTION_DIALOGS[functionType](self, mf)
        self._dialog.accepted.connect(lambda: self._motionFunctionAdded(mf))
        self._dialog.open()

    def _motionFunctionAdded(self, mf):
        self._motionFunctions.append(mf)
        widget = MotionFunctionWidget(mf)
        item = QListWidgetItem()
        item.setSizeHint(widget.size())
        self._ui.mfList.addItem(item)
        self._ui.mfList.setItemWidget(item, widget)
        self._refreshEmptyHint()

    def _showContextMenu(self, pos):
        row = self._ui.mfList.currentRow()
        if row < 0:
            return

        menu = QMenu(self)
        if row > 0:
            menu.addAction(self.tr('Move Up')).triggered.connect(lambda: self._moveItem(row, row - 1))
        if row < self._ui.mfList.count() - 1:
            menu.addAction(self.tr('Move Down')).triggered.connect(lambda: self._moveItem(row, row + 1))

        menu.addAction(self.tr('Edit')).triggered.connect(self._editCurrentMotionFunction)
        menu.addAction(self.tr('Remove')).triggered.connect(self._removeCurrentMotionFunction)

        menu.exec(self._ui.mfList.mapToGlobal(pos))

    def _moveItem(self, fromRow, toRow):
        self._motionFunctions[fromRow], self._motionFunctions[toRow] = \
            self._motionFunctions[toRow], self._motionFunctions[fromRow]
        self._loadMotionFunctions()
        self._ui.mfList.setCurrentRow(toRow)

    def _editCurrentMotionFunction(self):
        row = self._ui.mfList.currentRow()
        if row < 0:
            return
        mf = self._motionFunctions[row]
        dialogClass = MOTION_FUNCTION_DIALOGS.get(mf.functionType)
        if dialogClass:
            self._dialog = dialogClass(self, mf)
            self._dialog.accepted.connect(lambda: self._motionFunctionEdited(row))
            self._dialog.open()

    def _motionFunctionEdited(self, row):
        widget = self._ui.mfList.itemWidget(self._ui.mfList.item(row))
        if isinstance(widget, MotionFunctionWidget):
            widget.load()

    def _removeCurrentMotionFunction(self):
        row = self._ui.mfList.currentRow()
        if row < 0:
            return
        del self._motionFunctions[row]
        self._ui.mfList.takeItem(row)
        self._refreshEmptyHint()

    def _selectCellZones(self):
        self._dialog = MultiSelectorDialog(
            self, self.tr('Select Cell Zones'),
            CellZoneDB.getCellZoneOnlySelectorItems(),
            self._pendingCellZones)
        self._dialog.accepted.connect(self._cellZonesChanged)
        self._dialog.open()

    def _cellZonesChanged(self):
        self._setCellZones(list(self._dialog.selectedItems()))

    def values(self) -> dict:
        """The dialog as a plain dict (dynamic_mesh.motion_definition.add / .update values)."""
        return {'name': self._ui.name.text(), 'cell_zones': list(self._pendingCellZones),
                'functions': [motion_rules.motion_function_values(mf) for mf in self._motionFunctions]}

    @qasync.asyncSlot()
    async def _accept(self):
        """The rule the motion_definition commands use (motion_rules.apply_motion_definition);
        the cell zones are written here, not on Select (FA-A33-2)."""
        try:
            motion_rules.apply_motion_definition(self._motionDefinition, self._ui.name.text(),
                                                 self._pendingCellZones, self._motionFunctions,
                                                 self._existingNames)
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return

        EventBus().onConfigChanged.emit()

        self.accept()
