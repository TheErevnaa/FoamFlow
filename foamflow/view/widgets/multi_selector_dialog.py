#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass
from enum import Enum, auto

from PySide6.QtWidgets import QDialog, QListWidgetItem
from PySide6.QtCore import Qt

from .multi_selector_dialog_ui import Ui_MultiSelectorDialog


class ListDataRole(Enum):
    USER_DATA = Qt.UserRole
    FILTERING_TEXT = auto()
    SELECTION_FLAG = auto()


from foamflow.base.selector_item import SelectorItem  # noqa: F401  (moved Qt-free; FF-0201)






class MultiSelectorDialog(QDialog):
    def __init__(self, parent, title, items, selectedItems):
        """Constructs a new SelectorDialog

        Args:
            title: Window title of the dialog
            items: List of items
            selectedItems: List of ids of selected items
        """
        super().__init__(parent)
        self._ui = Ui_MultiSelectorDialog()
        self._ui.setupUi(self)

        self.setWindowTitle(title)
        for data in items:
            item = QListWidgetItem(data.label)
            item.setData(ListDataRole.USER_DATA.value, data.data)
            item.setData(ListDataRole.FILTERING_TEXT.value, data.text.lower())
            item.setData(ListDataRole.SELECTION_FLAG.value, False)

            self._ui.list.addItem(item)
            if data.data in selectedItems:
                self._addSelectedItem(item)

        self._connectSignalsSlots()

    def showEvent(self, event) -> None:
        """R11.26 RG-58: Qt centres the window on its parent; over a narrow side panel that put its left part off
        the screen."""
        super().showEvent(event)
        screen = self.screen()
        if screen is not None:
            room, frame = screen.availableGeometry(), self.frameGeometry()
            x = max(room.left(), min(frame.left(), room.right() - frame.width()))
            y = max(room.top(), min(frame.top(), room.bottom() - frame.height()))
            if (x, y) != (frame.left(), frame.top()):
                self.move(x, y)

    def selectedItems(self):
        return [self._ui.list.item(self._ui.selectedList.item(i).data(Qt.UserRole)).data(ListDataRole.USER_DATA.value)
                for i in range(self._ui.selectedList.count())]

    def _connectSignalsSlots(self):
        self._ui.filter.textChanged.connect(self._filterChanged)
        self._ui.list.itemDoubleClicked.connect(self._addClicked)
        self._ui.add.clicked.connect(self._addClicked)
        self._ui.remove.clicked.connect(self._removeClicked)
        self._ui.selectedList.itemDoubleClicked.connect(self._removeClicked)

    def _filterChanged(self):
        text = self._ui.filter.text().lower()
        for i in range(self._ui.list.count()):
            item = self._ui.list.item(i)
            item.setHidden(text not in item.data(ListDataRole.FILTERING_TEXT.value)
                           or item.data(ListDataRole.SELECTION_FLAG.value))

    def _addClicked(self):
        for item in self._ui.list.selectedItems():
            self._addSelectedItem(item)

    def _removeClicked(self):
        for item in self._ui.selectedList.selectedItems():
            i = self._ui.list.item(item.data(Qt.UserRole))
            i.setData(ListDataRole.SELECTION_FLAG.value, False)
            i.setHidden(False)
            self._ui.selectedList.takeItem(self._ui.selectedList.row(item))

    def _addSelectedItem(self, item):
        item.setData(ListDataRole.SELECTION_FLAG.value, True)
        item.setHidden(True)
        item.setSelected(False)

        itemToAdd = QListWidgetItem(item.text())
        itemToAdd.setData(Qt.UserRole, self._ui.list.row(item))
        self._ui.selectedList.addItem(itemToAdd)
