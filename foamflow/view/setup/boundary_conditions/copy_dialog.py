#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QDialog, QListWidgetItem, QWidget, QListWidget

from widgets.async_message_box import AsyncMessageBox

from foamflow.base.region.region_data import BoundaryModel
from foamflow.commands.session import session
from foamflow.services.boundary.boundary_service import BoundaryService
from .copy_dialog_ui import Ui_CopyDialog


class BoundaryListItem(QListWidgetItem):
    def __init__(self, parent: QListWidget, boundary: BoundaryModel):
        super().__init__(parent)

        self._bcid: str = boundary.bcid
        self._textForFiltering: str = boundary.name.lower()

        self.setText(boundary.scopedName)

    def bcid(self):
        return self._bcid

    def applyFilter(self, filterText):
        self.setHidden(filterText not in self._textForFiltering and not self.isSelected())


class Filter:
    def __init__(self, filter, list):
        self._filter = filter
        self._list = list

        self._filter.textChanged.connect(self._apply)

    def _apply(self, text):
        for i in range(self._list.count()):
            item = self._list.item(i)
            item.applyFilter(text.lower())


class CopyDialog(QDialog):
    boundariesCopied = Signal(set)

    def __init__(self, parent: QWidget, bcid: str):
        super().__init__(parent)
        self._ui = Ui_CopyDialog()
        self._ui.setupUi(self)

        self._items: dict[str: BoundaryListItem] = {}
        self._sourceId: str = bcid
        self._copied: set[str] = set()

        self._targetFilter = Filter(self._ui.targetFilter, self._ui.targets)

        self._load()
        self._connectSignalsSlots()

    def _connectSignalsSlots(self):
        self._ui.copy.clicked.connect(self._copy)
        self._ui.close.clicked.connect(self._close)

    def _load(self):
        self._ui.source.setText(BoundaryService.getBoundary(self._sourceId).scopedName)

        for boundary in BoundaryService.getBoundaries():
            if boundary.bcid != self._sourceId:
                self._items[boundary.bcid] = BoundaryListItem(self._ui.targets, boundary)
    #
    # def _sourceChanged(self, item):
    #     if self._sourceId is not None:
    #         self._items[self._sourceId].setFlags(self._items[self._sourceId].flags() | Qt.ItemFlag.ItemIsEnabled)
    #
    #     self._sourceId = item.bcid()
    #     self._items[self._sourceId].setFlags(self._items[self._sourceId].flags() & ~Qt.ItemFlag.ItemIsEnabled)

    @qasync.asyncSlot()
    async def _copy(self):
        targets = self._ui.targets.selectedItems()
        if not targets:
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr('Select Target Boundaries'))
            return

        if not await AsyncMessageBox().confirm(
                self, self.tr('Copy Boundary Conditions'),
                self.tr('Copy {0} to ({1})?'.format(
                    self._ui.source.text(),
                    ', '.join([item.text() for item in self._ui.targets.selectedItems()])))):
            return

        # boundary.copy: one transaction; the question above is the confirmation.
        result = session().call('boundary.copy', {'source': int(self._sourceId), 'confirm': True,
                                                  'targets': [int(item.bcid()) for item in targets]})
        self._copied.update(str(bcid) for bcid in result['copied'])


    def _close(self):
        self.boundariesCopied.emit(self._copied)
        self.close()


# BND2 Q4 (owner, 2026-11-19): boundary.copy refuses a thermal baffle pair half as source or target,
# and a target that is one half of a pair whose partner is not a target. The dialog asks
# boundary.copy.plan first, so a refusal is shown with the operation's reason (and what makes the
# copy accepted) before the question; a refusal of the copy itself is shown too (before, the
# CommandError was lost in the async slot).
async def _CopyDialog_copyShowingRefusals(self):
    from foamflow.commands.boundary import window_save
    from foamflow.commands.errors import CommandError
    targets = self._ui.targets.selectedItems()
    if not targets:
        await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr('Select Target Boundaries'))
        return
    params = {'source': int(self._sourceId), 'targets': [int(item.bcid()) for item in targets]}
    try:
        session().call('boundary.copy.plan', params)
    except CommandError as err:
        await AsyncMessageBox().information(self, self.tr('Input Error'), window_save.refusal_text(err))
        return

    if not await AsyncMessageBox().confirm(
            self, self.tr('Copy Boundary Conditions'),
            self.tr('Copy {0} to ({1})?'.format(
                self._ui.source.text(), ', '.join([item.text() for item in targets])))):
        return

    try:  # boundary.copy: one transaction; the question above is the confirmation
        result = session().call('boundary.copy', dict(params, confirm=True))
    except CommandError as err:
        await AsyncMessageBox().information(self, self.tr('Input Error'), window_save.refusal_text(err))
        return
    self._copied.update(str(bcid) for bcid in result['copied'])


import inspect as _inspect  # noqa: E402 - module tail

_copy_unchecked = _inspect.unwrap(CopyDialog._copy)
# (no __wrapped__: inspect.unwrap of the slot must reach this coroutine, not the one it replaces)
CopyDialog._copy = CopyDialog._CopyDialog_copyShowingRefusals = qasync.asyncSlot()(_CopyDialog_copyShowingRefusals)
