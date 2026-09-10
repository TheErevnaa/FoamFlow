#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Unified Results object tree (Fluent-style).

Fixed top-level category nodes (Graphics / Plots / Reports / Scene /
Animations) with object rows beneath. The widget holds no business logic: it
maps :class:`ResultsObjectRef` rows to tree items and emits high-level signals
(select / activate / context-menu / visibility-toggle) that the workspace wires
to the real models and property panels.
"""
from __future__ import annotations

from fnmatch import fnmatch
from typing import Optional
from uuid import UUID

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QStyle, QTreeWidget, QTreeWidgetItem

from .results_object import (CATEGORY_ORDER, CATEGORY_TITLES, ResultsCategory,
                             ResultsObjectRef)

_UID_ROLE = Qt.ItemDataRole.UserRole
_REF_ROLE = Qt.ItemDataRole.UserRole + 1
_GROUP_ROLE = Qt.ItemDataRole.UserRole + 2

GRAPHICS_GROUPS: tuple[tuple[str, str], ...] = (
    ('mesh', 'Mesh'),
    ('contours', 'Contours'),
    ('vectors', 'Vectors'),
    ('pathlines', 'Pathlines'),
    ('particleTracks', 'Particle Tracks'),
    ('more', 'More Graphics'),
)


class ResultsTree(QTreeWidget):
    objectActivated = Signal(object)          # ResultsObjectRef (double-click / Enter)
    objectSelected = Signal(object)           # ResultsObjectRef or None
    contextRequested = Signal(object, object)  # (ResultsObjectRef | None, QPoint global)
    visibilityToggled = Signal(object, bool)   # (ResultsObjectRef, visible)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setHeaderHidden(True)
        self.setColumnCount(1)
        self.setExpandsOnDoubleClick(False)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

        self._suppressItemChanged = False
        self._categoryItems: dict[ResultsCategory, QTreeWidgetItem] = {}
        self._groupItems: dict[tuple[ResultsCategory, str], QTreeWidgetItem] = {}
        self._objectItems: dict[str, QTreeWidgetItem] = {}
        self._reconciling = False
        self._seenObjectUids: set[str] = set()
        for category in CATEGORY_ORDER:
            item = QTreeWidgetItem(self, [self.tr(CATEGORY_TITLES[category])])
            # Category rows are headers: visible/expandable but not selectable.
            item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            item.setFirstColumnSpanned(True)
            item.setExpanded(True)
            self._categoryItems[category] = item

        self.itemDoubleClicked.connect(self._onDoubleClicked)
        self.itemSelectionChanged.connect(self._onSelectionChanged)
        self.itemChanged.connect(self._onItemChanged)
        self.customContextMenuRequested.connect(self._onContextMenu)

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #
    def ensureGroup(self, category: ResultsCategory, key: str,
                    title: str | None = None) -> QTreeWidgetItem:
        groupKey = (category, key)
        existing = self._groupItems.get(groupKey)
        if existing is not None:
            return existing
        parent = self._categoryItems[category]
        item = QTreeWidgetItem(parent, [self.tr(title or key)])
        item.setData(0, _GROUP_ROLE, key)
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        item.setExpanded(True)
        self._groupItems[groupKey] = item
        parent.setExpanded(True)
        return item

    def ensureDefaultGroups(self) -> None:
        for key, title in GRAPHICS_GROUPS:
            self.ensureGroup(ResultsCategory.GRAPHICS, key, title)

    def addObject(self, ref: ResultsObjectRef,
                  parentCategory: ResultsCategory | None = None,
                  subcategory: str | None = None) -> QTreeWidgetItem:
        category = parentCategory or ref.category
        group = subcategory or ref.subcategory
        parent = (self.ensureGroup(category, group)
                  if group else self._categoryItems[category])
        uid = str(ref.uid)
        item = self._objectItems.get(uid)
        if item is None:
            item = QTreeWidgetItem(parent)
            self._objectItems[uid] = item
        elif item.parent() is not parent:
            oldParent = item.parent()
            if oldParent is not None:
                oldParent.removeChild(item)
            parent.addChild(item)
        self._applyRef(item, ref)
        if self._reconciling:
            self._seenObjectUids.add(uid)
        parent.setExpanded(True)
        return item

    def beginReconcile(self) -> None:
        """Start an incremental population pass without rebuilding the tree."""
        self._reconciling = True
        self._seenObjectUids.clear()

    def endReconcile(self) -> None:
        """Remove rows absent from the completed incremental population pass."""
        if not self._reconciling:
            return
        for uid in tuple(self._objectItems):
            if uid not in self._seenObjectUids:
                self.removeObject(UUID(uid))
        self._seenObjectUids.clear()
        self._reconciling = False

    def updateObject(self, ref: ResultsObjectRef) -> None:
        item = self._findItem(ref.uid)
        if item is not None:
            self._applyRef(item, ref)

    def removeObject(self, uid: UUID) -> None:
        item = self._objectItems.pop(str(uid), None)
        if item is None:
            return
        parent = item.parent()
        if parent is not None:
            parent.removeChild(item)

    def clearObjects(self) -> None:
        self._suppressItemChanged = True
        try:
            for parent in self._categoryItems.values():
                while parent.childCount():
                    parent.removeChild(parent.child(0))
            self._groupItems.clear()
            self._objectItems.clear()
        finally:
            self._suppressItemChanged = False

    def objectCount(self, category: Optional[ResultsCategory] = None) -> int:
        if category is not None:
            return self._objectCountRecursive(self._categoryItems[category])
        return sum(self._objectCountRecursive(p)
                   for p in self._categoryItems.values())

    def selectedRef(self) -> Optional[ResultsObjectRef]:
        items = self.selectedItems()
        return self._refOf(items[0]) if items else None

    def refs(self, category: Optional[ResultsCategory] = None) -> tuple[ResultsObjectRef, ...]:
        values = []
        parents = ([self._categoryItems[category]] if category is not None
                   else list(self._categoryItems.values()))
        for parent in parents:
            self._collectRefs(parent, values)
        return tuple(values)

    def selectObject(self, uid: UUID) -> None:
        item = self._findItem(uid)
        if item is not None:
            self.setCurrentItem(item)

    def saveState(self) -> dict:
        selected = self.selectedRef()
        return {
            'selected': str(selected.uid) if selected is not None else '',
            'expanded': self._expandedPaths(),
            'scroll': self.verticalScrollBar().value(),
        }

    def restoreState(self, state: dict | None) -> None:
        if not state:
            return
        expanded = set(state.get('expanded', []))
        for i in range(self.topLevelItemCount()):
            self._restoreExpanded(self.topLevelItem(i), expanded)
        selected = state.get('selected')
        if selected:
            try:
                self.selectObject(UUID(selected))
            except (TypeError, ValueError):
                pass
        self.verticalScrollBar().setValue(int(state.get('scroll', 0) or 0))

    def setFilterText(self, text: str) -> None:
        pattern = (text or '').strip().lower()
        if pattern and '*' not in pattern:
            pattern = f'*{pattern}*'
        for i in range(self.topLevelItemCount()):
            self._applyFilter(self.topLevelItem(i), pattern)

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #
    def _applyRef(self, item: QTreeWidgetItem, ref: ResultsObjectRef) -> None:
        self._suppressItemChanged = True
        try:
            item.setText(0, ref.label())
            item.setData(0, _UID_ROLE, str(ref.uid))
            item.setData(0, _REF_ROLE, ref)
            if ref.category is ResultsCategory.IMAGES and ref.payload is not None:
                entry = ref.payload
                if (getattr(entry, 'valid', False)
                        and str(getattr(entry, 'kind', '')).startswith('image/')
                        and getattr(entry, 'path', None) is not None):
                    item.setIcon(0, QIcon(str(entry.path)))
                else:
                    standard = (QStyle.StandardPixmap.SP_FileIcon
                                if getattr(entry, 'valid', False)
                                else QStyle.StandardPixmap.SP_MessageBoxWarning)
                    item.setIcon(0, self.style().standardIcon(standard))
            flags = (Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            if ref.checkable:
                flags |= Qt.ItemFlag.ItemIsUserCheckable
                item.setCheckState(0, Qt.CheckState.Checked if ref.visible
                                    else Qt.CheckState.Unchecked)
            item.setFlags(flags)
        finally:
            self._suppressItemChanged = False

    def _refOf(self, item: Optional[QTreeWidgetItem]) -> Optional[ResultsObjectRef]:
        if item is None:
            return None
        return item.data(0, _REF_ROLE)

    def _objectCountRecursive(self, item: QTreeWidgetItem) -> int:
        count = 1 if self._refOf(item) is not None else 0
        for i in range(item.childCount()):
            count += self._objectCountRecursive(item.child(i))
        return count

    def _collectRefs(self, item: QTreeWidgetItem,
                     values: list[ResultsObjectRef]) -> None:
        ref = self._refOf(item)
        if ref is not None:
            values.append(ref)
        for index in range(item.childCount()):
            self._collectRefs(item.child(index), values)

    def _findItem(self, uid: UUID) -> Optional[QTreeWidgetItem]:
        target = str(uid)
        cached = self._objectItems.get(target)
        if cached is not None:
            return cached
        for i in range(self.topLevelItemCount()):
            found = self._findItemRecursive(self.topLevelItem(i), target)
            if found is not None:
                return found
        return None

    def _findItemRecursive(self, item: QTreeWidgetItem,
                           target: str) -> Optional[QTreeWidgetItem]:
        if item.data(0, _UID_ROLE) == target:
            return item
        for i in range(item.childCount()):
            found = self._findItemRecursive(item.child(i), target)
            if found is not None:
                return found
        return None

    def _expandedPaths(self) -> list[str]:
        paths = []
        for i in range(self.topLevelItemCount()):
            self._collectExpanded(self.topLevelItem(i), [], paths)
        return paths

    def _collectExpanded(self, item: QTreeWidgetItem, prefix: list[str],
                         paths: list[str]) -> None:
        path = [*prefix, item.text(0)]
        if item.isExpanded():
            paths.append('/'.join(path))
        for i in range(item.childCount()):
            self._collectExpanded(item.child(i), path, paths)

    def _restoreExpanded(self, item: QTreeWidgetItem, expanded: set[str],
                         prefix: list[str] | None = None) -> None:
        path = [*(prefix or []), item.text(0)]
        item.setExpanded('/'.join(path) in expanded)
        for i in range(item.childCount()):
            self._restoreExpanded(item.child(i), expanded, path)

    def _applyFilter(self, item: QTreeWidgetItem, pattern: str) -> bool:
        if not pattern:
            item.setHidden(False)
            for i in range(item.childCount()):
                self._applyFilter(item.child(i), pattern)
            return True

        ownText = item.text(0).lower()
        ownMatch = fnmatch(ownText, pattern)
        childMatch = False
        for i in range(item.childCount()):
            childMatch = self._applyFilter(item.child(i), pattern) or childMatch
        visible = ownMatch or childMatch
        item.setHidden(not visible)
        return visible

    def _onDoubleClicked(self, item: QTreeWidgetItem, _column: int) -> None:
        ref = self._refOf(item)
        if ref is not None:
            self.objectActivated.emit(ref)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            ref = self.selectedRef()
            if ref is not None:
                self.objectActivated.emit(ref)
                event.accept()
                return
        super().keyPressEvent(event)

    def _onSelectionChanged(self) -> None:
        self.objectSelected.emit(self.selectedRef())

    def _onItemChanged(self, item: QTreeWidgetItem, _column: int) -> None:
        if self._suppressItemChanged:
            return
        ref = self._refOf(item)
        if ref is None or not ref.checkable:
            return
        visible = item.checkState(0) == Qt.CheckState.Checked
        if visible != ref.visible:
            ref.visible = visible
            self.visibilityToggled.emit(ref, visible)

    def _onContextMenu(self, pos) -> None:
        item = self.itemAt(pos)
        self.contextRequested.emit(self._refOf(item),
                                   self.viewport().mapToGlobal(pos))
