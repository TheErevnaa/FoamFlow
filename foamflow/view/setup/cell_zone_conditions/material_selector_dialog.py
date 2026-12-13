#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass
from enum import Enum, auto

import qasync
from PySide6.QtWidgets import QDialog, QListWidgetItem
from PySide6.QtCore import Qt

from widgets.async_message_box import AsyncMessageBox

from foamflow.base.material import phase_order
from foamflow.base.material.material import Phase
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB
from .materials_selector_dialog_ui import Ui_MaterialsSelectorDialog


class ItemDataRole(Enum):
    USER_DATA = Qt.UserRole
    FILTERING_TEXT = auto()
    SELECTION_FLAG = auto()
    LIST_INDEX = auto()


@dataclass
class SelectorItem:
    label: str
    text: str
    data: str


class MaterialSectorDialog(QDialog):
    def __init__(self, parent, primary: str, secondaries: list[str], cavitationConfigured, rname=None):
        super().__init__(parent)
        self._ui = Ui_MaterialsSelectorDialog()
        self._ui.setupUi(self)

        self._cavitationConfigured = cavitationConfigured
        self._primary = None
        self._secondaries = None

        # GG-266: shown in phaseProperties order -- "Primary" is the phase written
        # first, the list the phases after it. Storage is unchanged; _accept
        # converts back (foamflow/base/material/phase_order.py).
        self._family = phase_order.currentFamily(rname=rname); self._rname = rname  # MRMP: the region's family
        shown = phase_order.writtenOrder(primary, secondaries, self._family)
        primary, secondaries = (shown[0] if shown else primary), shown[1:]
        self._ui.label.setText(self.tr('Primary Material (first in phaseProperties phases)'))
        self._ui.secondariesSelector.setTitle(self.tr('Secondary Materials (listed after it, in this order)'))
        selected = {}

        for mid, name, type_, phase in MaterialDB.getMaterials():
            index = self._ui.primary.count()
            self._ui.primary.addItem(name, mid)

            item = None
            if phase != Phase.SOLID.value or self._eulerRegion():  # GG-310: Euler packed bed
                item = QListWidgetItem(name)
                item.setData(ItemDataRole.USER_DATA.value, mid)
                item.setData(ItemDataRole.FILTERING_TEXT.value, name.lower())
                item.setData(ItemDataRole.SELECTION_FLAG.value, False)

                self._ui.list.addItem(item)
                self._ui.primary.setItemData(index, self._ui.list.row(item), ItemDataRole.LIST_INDEX.value)

                if secondaries and mid in secondaries:
                    selected[mid] = item

                self._ui.secondariesSelector.setEnabled(True)

            if mid == primary:
                self._ui.primary.setCurrentText(name)
                if item:
                    self._hideItemFromList(item)

        for mid in secondaries:     # in their written order, not the database order
            if mid in selected:
                self._addSelectedItem(selected[mid])

        self._connectSignalsSlots()

    def getPrimaryMaterial(self):
        return self._primary

    def getSecondaries(self):
        return self._secondaries

    def _connectSignalsSlots(self):
        self._ui.primary.currentIndexChanged.connect(self._primaryChanged)
        self._ui.filter.textChanged.connect(self._filterChanged)
        self._ui.list.itemDoubleClicked.connect(self._addClicked)
        self._ui.add.clicked.connect(self._addClicked)
        self._ui.remove.clicked.connect(self._removeClicked)
        self._ui.secondaries.itemDoubleClicked.connect(self._removeClicked)
        self._ui.ok.clicked.connect(self._accept)

    def _primaryChanged(self):
        for i in range(self._ui.list.count()):
            item = self._ui.list.item(i)
            self._showItemInList(item)
        self._ui.secondaries.clear()
        self._ui.list.clearSelection()

        primaryIndex = self._ui.primary.currentData(ItemDataRole.LIST_INDEX.value)
        if primaryIndex is None:
            self._ui.secondariesSelector.setEnabled(False)
        else:
            item = self._ui.list.item(primaryIndex)
            self._hideItemFromList(item)
            self._ui.secondariesSelector.setEnabled(True)

    def _filterChanged(self):
        text = self._ui.filter.text().lower()
        for i in range(self._ui.list.count()):
            item = self._ui.list.item(i)
            item.setHidden(text not in item.data(ItemDataRole.FILTERING_TEXT.value)
                           or item.data(ItemDataRole.SELECTION_FLAG.value))

    def _addClicked(self):
        for item in self._ui.list.selectedItems():
            self._addSelectedItem(item)

    def _removeClicked(self):
        for item in self._ui.secondaries.selectedItems():
            self._showItemInList(self._ui.list.item(item.data(ItemDataRole.LIST_INDEX.value)))
            self._ui.secondaries.takeItem(self._ui.secondaries.row(item))

    @qasync.asyncSlot()
    async def _accept(self):
        count = self._ui.secondaries.count()
        if count < 1:
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr('Select Secondary Materials'))
            return

        first = self._ui.primary.currentData(ItemDataRole.USER_DATA.value)
        following = [
            str(self._ui.list.item(
                self._ui.secondaries.item(i).data(ItemDataRole.LIST_INDEX.value)).data(ItemDataRole.USER_DATA.value))
            for i in range(self._ui.secondaries.count())]
        primary, secondaries = phase_order.storageFromWritten([first] + following, self._family)

        if self._cavitationConfigured:
            if (count > 1
                    and not await AsyncMessageBox().confirm(
                        self, self.tr('Change Materials'),
                        self.tr('Mass Transfer can be simulated only for two phases.'
                                'Mass transfer setting is going to become inactive. Proceed?'))):
                return

            # Checked in stored terms (stored primary gas, stored secondary liquid),
            # which two-phase VoF writes as (liquid gas): cavitatingBullet's
            # phases (water vapour).
            if count == 1 and (MaterialDB.getPhase(primary) != Phase.GAS
                               or MaterialDB.getPhase(secondaries[0]) != Phase.LIQUID):
                await AsyncMessageBox().information(
                    self, self.tr('Input Error'),
                    self.tr('With mass transfer, the Primary (first) material should be the liquid '
                            'and the Secondary material the gas.'))
                return

        self._primary = primary
        self._secondaries = secondaries

        self.accept()

    def _addSelectedItem(self, item):
        self._hideItemFromList(item)
        item.setSelected(False)

        itemToAdd = QListWidgetItem(item.text())
        itemToAdd.setData(ItemDataRole.LIST_INDEX.value, self._ui.list.row(item))
        self._ui.secondaries.addItem(itemToAdd)

    def _hideItemFromList(self, item):
        item.setData(ItemDataRole.SELECTION_FLAG.value, True)
        item.setHidden(True)

    def _showItemInList(self, item):
        item.setData(ItemDataRole.SELECTION_FLAG.value, False)
        item.setHidden(self._ui.filter.text().lower() not in item.data(ItemDataRole.FILTERING_TEXT.value))


def _materialSelectorEulerRegion(self) -> bool:
    """MRMP: the region the selector edits runs Euler-Euler (any region when the caller names none)."""
    from foamflow.coredb.region_db import RegionDB
    return RegionDB.isEulerEulerRegion(self._rname) if self._rname else ModelsDB.anyEulerEulerRegion()


MaterialSectorDialog._eulerRegion = _materialSelectorEulerRegion


# ---- GW.6 lane A (cellzones/03_material_selector, owner-approved widget decision 2026-12-07) --------------------
# 'Primary material' on a short label with the phaseProperties order as a one-line note under it; the secondary
# lists captioned 'Available' (filter placeholder 'Filter materials') and 'Selected (in order)', with Up / Down
# beside the Selected list to set the phase order (before: only remove and re-add). The add arrow is no longer
# the default (blue) button; OK is. Only widgets move or gain captions: the lists, objectNames and _accept are as
# before (Up / Down reorder the Selected list _accept reads). Appended so no cited line moves.
_gw6_msel_init_before = MaterialSectorDialog.__init__


def _gw6MselMove(self, step):
    lst = self._ui.secondaries
    row = lst.currentRow()
    target = row + step
    if row < 0 or not 0 <= target < lst.count():
        return
    item = lst.takeItem(row)
    lst.insertItem(target, item)
    lst.setCurrentRow(target)


def _gw6MselUpdateMoves(self):
    lst = self._ui.secondaries
    row = lst.currentRow()
    self._ui.moveUp.setEnabled(row > 0)
    self._ui.moveDown.setEnabled(0 <= row < lst.count() - 1)


def _gw6MselInit(self, *args, **kwargs):
    _gw6_msel_init_before(self, *args, **kwargs)
    from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget
    ui = self._ui
    ui.label.setText(self.tr('Primary material'))
    note = QLabel(self.tr('Written first in phaseProperties phases; Selected follow in order.'),
                  self)
    note.setObjectName('primaryNote')
    note.setWordWrap(True)
    from foamflow.view.theming.live import setRole
    setRole(note, 'hint')                                # drawn muted, as the other notes
    outer = self.layout()
    outer.insertWidget(outer.indexOf(ui.widget_4) + 1, note)
    ui.primaryNote = note
    ui.secondariesSelector.setTitle(self.tr('Secondary materials'))

    available = QLabel(self.tr('Available'), ui.widget)
    available.setObjectName('availableCaption')
    ui.verticalLayout.insertWidget(0, available)
    ui.availableCaption = available
    ui.filter.setPlaceholderText(self.tr('Filter materials'))

    row = ui.horizontalLayout_2
    index = row.indexOf(ui.secondaries)
    row.removeWidget(ui.secondaries)
    column = QWidget(ui.secondariesSelector)
    column.setObjectName('selectedColumn')
    columnLayout = QVBoxLayout(column)
    columnLayout.setContentsMargins(0, 0, 0, 0)
    selected = QLabel(self.tr('Selected (in order)'), column)
    selected.setObjectName('selectedCaption')
    columnLayout.addWidget(selected)
    listRow = QHBoxLayout()
    listRow.addWidget(ui.secondaries)
    moves = QVBoxLayout()
    ui.moveUp = QPushButton(self.tr('Up'), column)
    ui.moveUp.setObjectName('moveUp')
    ui.moveUp.setToolTip(self.tr('Move the selected material one place earlier in the phase order'))
    ui.moveDown = QPushButton(self.tr('Down'), column)
    ui.moveDown.setObjectName('moveDown')
    ui.moveDown.setToolTip(self.tr('Move the selected material one place later in the phase order'))
    moves.addStretch()
    moves.addWidget(ui.moveUp)
    moves.addWidget(ui.moveDown)
    moves.addStretch()
    listRow.addLayout(moves)
    columnLayout.addLayout(listRow)
    row.insertWidget(index, column)
    ui.selectedCaption = selected
    ui.moveUp.clicked.connect(lambda: _gw6MselMove(self, -1))
    ui.moveDown.clicked.connect(lambda: _gw6MselMove(self, 1))
    ui.secondaries.currentRowChanged.connect(lambda _r: _gw6MselUpdateMoves(self))
    ui.secondaries.model().rowsInserted.connect(lambda *_a: _gw6MselUpdateMoves(self))
    ui.secondaries.model().rowsRemoved.connect(lambda *_a: _gw6MselUpdateMoves(self))
    _gw6MselUpdateMoves(self)

    for button in (ui.add, ui.remove, ui.moveUp, ui.moveDown, ui.cancel):
        button.setAutoDefault(False)
        button.setDefault(False)
    ui.ok.setDefault(True)


_gw6MselInit.__wrapped__ = _gw6_msel_init_before
MaterialSectorDialog.__init__ = _gw6MselInit

# GW.7 t5: keep the wrapped __init__'s annotations, which typing.get_type_hints reads (FF-0770, as panel_layout.wrapInit).
import functools  # noqa: E402
functools.update_wrapper(_gw6MselInit, _gw6_msel_init_before)
