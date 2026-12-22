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
from pathlib import Path
from typing import Optional
from uuid import UUID

from PySide6.QtCore import QEvent, QPointF, QSize, Qt, Signal
from PySide6.QtGui import (QColor, QIcon, QPainter, QPainterPath, QPalette,
                           QPen, QPixmap)
from PySide6.QtWidgets import (QHeaderView, QMenu, QStyle, QTreeWidget,
                               QTreeWidgetItem)

from . import saved_thumbs
from .results_object import (CATEGORY_ORDER, CATEGORY_TITLES, ResultsCategory,
                             ResultsObjectRef)
from .visibility_model import VisibilityModel

_UID_ROLE = Qt.ItemDataRole.UserRole
_REF_ROLE = Qt.ItemDataRole.UserRole + 1
_GROUP_ROLE = Qt.ItemDataRole.UserRole + 2
_SECTION_ROLE = Qt.ItemDataRole.UserRole + 3
_EYE_ROLE = Qt.ItemDataRole.UserRole + 4

#: saved pictures, scenes and recordings show a real thumbnail in the tree (UI-E-001)
_TREE_ICON_SIZE = QSize(saved_thumbs.TREE_ICON_PX, saved_thumbs.TREE_ICON_PX)

EYE_COLUMN = 1
ACTION_COLUMN = 2
_EYE_TIP = 'Show or hide. Alt+click: show only this'

# Section headers (WP-21). Each section lists the group keys it holds; the
# surface group keys are the ``kind`` strings of scaffold_actions.SCAFFOLD_MENU.
SURFACE_SECTIONS: tuple[tuple[str, str, tuple[tuple[str, str], ...]], ...] = (
    ('cuts', 'Cuts', (('plane', 'Planes'), ('disk', 'Disks'),
                      ('parallelogram', 'Parallelograms'),
                      ('sphere', 'Spheres'))),
    ('values', 'From values', (('isoSurface', 'Iso-surfaces'),
                               ('isoClip', 'Iso-clips'),
                               ('region', 'Regions'))),
    ('lines', 'Lines and points', (('line', 'Lines'), ('rake', 'Rakes'),
                                   ('point', 'Points'),
                                   ('curve', 'Curves'))),
    ('boundaries', 'Boundaries', (('boundary', 'Boundaries'),)),
)
GRAPHICS_SECTIONS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ('onSurfaces', 'On surfaces', ('contours', 'vectors')),
    ('linesParticles', 'Lines and particles', ('pathlines', 'particleTracks')),
    ('other', 'Other', ('mesh', 'more')),
)
# New-graphic preset per group key (same table the page's group menu uses).
GRAPHIC_PRESETS = {'mesh': 'mesh', 'contours': 'contour', 'vectors': 'vectors',
                   'pathlines': 'pathlines', 'particleTracks': 'particleTracks',
                   'more': 'custom'}
_SURFACE_CLASS_GROUP = (
    ('isoclip', 'isoClip'), ('isosurface', 'isoSurface'),
    ('parallelogram', 'parallelogram'), ('boundary', 'boundary'),
    ('plane', 'plane'), ('disk', 'disk'), ('sphere', 'sphere'),
    ('rake', 'rake'), ('line', 'line'), ('point', 'point'),
    ('regionscaffold', 'region'), ('curvescaffold', 'curve'),
)

GRAPHICS_GROUPS: tuple[tuple[str, str], ...] = (
    ('mesh', 'Mesh'),
    ('contours', 'Contours'),
    ('vectors', 'Vectors'),
    ('pathlines', 'Streamlines'),
    ('particleTracks', 'Particle tracks'),
    ('more', 'More graphics'),
)


class ResultsTree(QTreeWidget):
    objectActivated = Signal(object)          # ResultsObjectRef (double-click / Enter)
    objectSelected = Signal(object)           # ResultsObjectRef or None
    contextRequested = Signal(object, object)  # (ResultsObjectRef | None, QPoint global)
    visibilityToggled = Signal(object, bool)   # (ResultsObjectRef, visible)
    newRequested = Signal(object, str)         # (ResultsCategory, group key or '')
    duplicateRequested = Signal(object)        # owner uid of a graphic row
    renameRequested = Signal(object)           # ResultsObjectRef (Rename entry of every item menu)

    def __init__(self, parent=None, model: VisibilityModel | None = None):
        super().__init__(parent)
        self.setHeaderHidden(True)
        self.setIconSize(_TREE_ICON_SIZE)
        self.setColumnCount(3)
        header = self.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in (EYE_COLUMN, ACTION_COLUMN):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            header.resizeSection(column, 26)
        self._model = model or VisibilityModel(self)
        self._model.applyRequested.connect(self.visibilityToggled)
        self._model.changed.connect(self._onModelChanged)
        self._sectionItems: dict[tuple[ResultsCategory, str], QTreeWidgetItem] = {}
        self._groupSection: dict[tuple[ResultsCategory, str], str] = {}
        self._actions: dict[str, object] = {}
        self._iconCache: dict[tuple, QIcon] = {}
        self.newRequested.connect(self._dispatchNew)
        self.duplicateRequested.connect(self._dispatchDuplicate)
        self.setExpandsOnDoubleClick(False)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.setSelectionMode(QTreeWidget.SelectionMode.ExtendedSelection)   # RG D1: several graphics, one colour scale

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
            item.setExpanded(True)
            self._categoryItems[category] = item
        self._buildSections()

        self.itemDoubleClicked.connect(self._onDoubleClicked)
        self.itemSelectionChanged.connect(self._onSelectionChanged)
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
        section = self._groupSection.get(groupKey)
        parent = (self._sectionItems[(category, section)] if section
                  else self._categoryItems[category])
        item = QTreeWidgetItem(parent, [self.tr(title or key)])
        item.setData(0, _GROUP_ROLE, key)
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        item.setExpanded(True)
        self._groupItems[groupKey] = item
        parent.setExpanded(True)
        if section:
            self._categoryItems[category].setExpanded(True)
        self._refreshEyes()
        return item

    def ensureDefaultGroups(self) -> None:
        for key, title in GRAPHICS_GROUPS:
            self.ensureGroup(ResultsCategory.GRAPHICS, key, title)

    def addObject(self, ref: ResultsObjectRef,
                  parentCategory: ResultsCategory | None = None,
                  subcategory: str | None = None) -> QTreeWidgetItem:
        category = parentCategory or ref.category
        group = subcategory or ref.subcategory
        title = None
        if not group and category is ResultsCategory.SURFACES:
            group, title = self._surfaceGroupOf(ref)
        parent = (self.ensureGroup(category, group, title)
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
        self._model.track(ref)
        if self._reconciling:
            self._seenObjectUids.add(uid)
        else:
            self._refreshEyes()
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
        self._refreshEyes()

    def updateObject(self, ref: ResultsObjectRef) -> None:
        item = self._findItem(ref.uid)
        if item is not None:
            self._applyRef(item, ref)
            self._model.track(ref)
            self._refreshEyes()

    def removeObject(self, uid: UUID) -> None:
        item = self._objectItems.pop(str(uid), None)
        if item is None:
            return
        self._model.untrack(uid)
        parent = item.parent()
        if parent is not None:
            parent.removeChild(item)
        if not self._reconciling:
            self._refreshEyes()

    def clearObjects(self) -> None:
        self._suppressItemChanged = True
        try:
            for parent in self._categoryItems.values():
                while parent.childCount():
                    parent.removeChild(parent.child(0))
            self._groupItems.clear()
            self._sectionItems.clear()
            self._objectItems.clear()
            self._model.clear()
            self._buildSections()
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

    def selectedGraphicUids(self) -> list:
        """The graphics selected in the list, in its order (Ctrl or Shift + click selects several)."""
        chosen = {r.owner_uid for r in map(self._refOf, self.selectedItems())
                  if r is not None and r.category is ResultsCategory.GRAPHICS and r.owner_uid is not None}
        return [r.owner_uid for r in self.refs(ResultsCategory.GRAPHICS) if r.owner_uid in chosen]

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
                thumb = self._savedThumb(entry)
                if thumb is not None:
                    item.setIcon(0, thumb)
                else:
                    standard = (QStyle.StandardPixmap.SP_FileIcon
                                if getattr(entry, 'valid', False)
                                else QStyle.StandardPixmap.SP_MessageBoxWarning)
                    item.setIcon(0, self.style().standardIcon(standard))
            elif ref.category is ResultsCategory.SCENES:
                image = saved_thumbs.loadThumb(saved_thumbs.sceneKey(ref.uid))
                if image is not None:
                    item.setIcon(0, QIcon(QPixmap.fromImage(image)))
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        finally:
            self._suppressItemChanged = False

    @staticmethod
    def _savedThumb(entry) -> QIcon | None:
        """A saved picture, decoded scaled to the tree's 48 px icon; None when it
        cannot be read (the caller then shows the generic file icon)."""
        path = getattr(entry, 'path', None)
        if not getattr(entry, 'valid', False) or path is None:
            return None
        kind = str(getattr(entry, 'kind', ''))
        if kind.startswith('image/') or Path(path).suffix.lower() == '.gif':
            image = saved_thumbs.decodeScaled(path, _TREE_ICON_SIZE)
        else:
            image = saved_thumbs.loadThumb(saved_thumbs.animationKey(path))
        return None if image is None else QIcon(QPixmap.fromImage(image))

    # ------------------------------------------------------------------ #
    # WP-21: sections, eyes, "+" and duplicate
    # ------------------------------------------------------------------ #
    def visibilityModel(self) -> VisibilityModel:
        """The ONE VisibilityModel this tree, the display list and the viewport share."""
        return self._model

    def bindActions(self, addSurface=None, newGraphic=None,
                    duplicateGraphic=None) -> None:
        """Connect the "+" / duplicate buttons to the page's EXISTING actions:
        ``addSurface(kind)``, ``newGraphic(preset)`` and ``duplicateGraphic(ownerUid)``
        (``_addSurface``, ``_queueNewGraphic``, ``_queueDuplicateGraphic``)."""
        self._actions = {'addSurface': addSurface, 'newGraphic': newGraphic,
                         'duplicateGraphic': duplicateGraphic}

    def eyeState(self, target) -> Optional[str]:
        """'on' / 'off' / 'mix' shown by the eye of a QTreeWidgetItem, a
        ResultsObjectRef or a uid; ``None`` when the row has no eye."""
        item = target
        if isinstance(target, ResultsObjectRef):
            item = self._findItem(target.uid)
        elif not isinstance(target, QTreeWidgetItem):
            item = self._findItem(target)
        return item.data(EYE_COLUMN, _EYE_ROLE) if item is not None else None

    def sectionItem(self, category: ResultsCategory, key: str):
        return self._sectionItems.get((category, key))

    def groupItem(self, category: ResultsCategory, key: str):
        return self._groupItems.get((category, key))

    def eyeRect(self, item: QTreeWidgetItem):
        """Viewport rectangle of ``item``'s eye cell."""
        return self.visualRect(self.indexFromItem(item, EYE_COLUMN))

    def actionRect(self, item: QTreeWidgetItem):
        return self.visualRect(self.indexFromItem(item, ACTION_COLUMN))

    def _buildSections(self) -> None:
        surfaces = self._categoryItems[ResultsCategory.SURFACES]
        for key, title, groups in SURFACE_SECTIONS:
            self._makeSection(ResultsCategory.SURFACES, surfaces, key, title)
            for groupKey, _title in groups:
                self._groupSection[(ResultsCategory.SURFACES, groupKey)] = key
        graphics = self._categoryItems[ResultsCategory.GRAPHICS]
        for key, title, groups in GRAPHICS_SECTIONS:
            self._makeSection(ResultsCategory.GRAPHICS, graphics, key, title)
            for groupKey in groups:
                self._groupSection[(ResultsCategory.GRAPHICS, groupKey)] = key

    def _makeSection(self, category, parent, key, title) -> None:
        item = QTreeWidgetItem(parent, [self.tr(title)])
        item.setData(0, _SECTION_ROLE, key)
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        item.setExpanded(True)
        self._sectionItems[(category, key)] = item

    def _surfaceGroupOf(self, ref) -> tuple[str, Optional[str]]:
        name = type(ref.payload).__name__.lower() if ref.payload is not None else ''
        for needle, key in _SURFACE_CLASS_GROUP:
            if needle in name:
                for _sk, _st, groups in SURFACE_SECTIONS:
                    for groupKey, title in groups:
                        if groupKey == key:
                            return key, title
        return '', None

    # ---- eye state ---------------------------------------------------- #
    def _descendantEyeRefs(self, item: QTreeWidgetItem) -> list:
        found = []
        ref = self._refOf(item)
        if ref is not None and self._model.hasEye(ref):
            found.append(ref)
        for i in range(item.childCount()):
            found.extend(self._descendantEyeRefs(item.child(i)))
        return found

    def _eyeIcon(self, state: str) -> QIcon:
        color = self.palette().color(QPalette.ColorRole.Text)
        key = (state, color.rgba())
        icon = self._iconCache.get(key)
        if icon is None:
            icon = self._iconCache[key] = QIcon(self._drawEye(state, color))
        return icon

    @staticmethod
    def _drawEye(state: str, color: QColor) -> QPixmap:
        size = 16
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        tone = QColor(color)
        if state == 'off':
            tone.setAlphaF(0.55)
        pen = QPen(tone)
        pen.setWidthF(1.4)
        painter.setPen(pen)
        outline = QPainterPath()
        outline.moveTo(1.5, 8)
        outline.quadTo(8, 1.0, 14.5, 8)
        outline.quadTo(8, 15.0, 1.5, 8)
        painter.drawPath(outline)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(tone)
        if state == 'on':
            painter.drawEllipse(QPointF(8, 8), 2.2, 2.2)
        elif state == 'mix':
            painter.drawPie(5, 5, 6, 6, 90 * 16, 180 * 16)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(pen)
            painter.drawEllipse(QPointF(8, 8), 2.2, 2.2)
        else:
            painter.setPen(pen)
            painter.drawLine(QPointF(2.5, 13.5), QPointF(13.5, 2.5))
        painter.end()
        return pixmap

    def _refreshEyes(self) -> None:
        if self._reconciling:
            return
        for i in range(self.topLevelItemCount()):
            top = self.topLevelItem(i)
            category = next((c for c, it in self._categoryItems.items()
                             if it is top), None)
            self._decorate(top, category)

    def _decorate(self, item: QTreeWidgetItem, category) -> None:
        ref = self._refOf(item)
        if ref is not None and self._model.hasEye(ref):
            state = 'on' if self._model.isVisible(ref) else 'off'
        else:
            state = self._model.state(self._descendantEyeRefs(item))
        item.setData(EYE_COLUMN, _EYE_ROLE, state)
        item.setIcon(EYE_COLUMN, self._eyeIcon(state) if state else QIcon())
        item.setToolTip(EYE_COLUMN, self.tr(_EYE_TIP) if state else '')
        item.setTextAlignment(ACTION_COLUMN, Qt.AlignmentFlag.AlignCenter)
        glyph, tip = '', ''
        newable = category in (ResultsCategory.SURFACES, ResultsCategory.GRAPHICS)
        isGroup = item.data(0, _GROUP_ROLE) is not None
        if ref is not None:
            if category is ResultsCategory.GRAPHICS and ref.owner_uid is not None:
                glyph, tip = '⧉', self.tr('Duplicate')
        elif newable and (isGroup or item is self._categoryItems.get(category)):
            glyph, tip = '+', self.tr('New')
        item.setText(ACTION_COLUMN, glyph)
        item.setToolTip(ACTION_COLUMN, tip)
        if item.data(0, _SECTION_ROLE) is not None:
            item.setHidden(item.childCount() == 0)
        for i in range(item.childCount()):
            self._decorate(item.child(i), category)

    def _onModelChanged(self, _ref) -> None:
        self._refreshEyes()

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.PaletteChange:
            self._iconCache.clear()
            self._refreshEyes()
        super().changeEvent(event)

    # ---- mouse ---------------------------------------------------------- #
    def mousePressEvent(self, event) -> None:
        if self._handleCellPress(event):
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if self._handleCellPress(event):
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def _handleCellPress(self, event) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        index = self.indexAt(event.position().toPoint())
        if not index.isValid() or index.column() not in (EYE_COLUMN, ACTION_COLUMN):
            return False
        item = self.itemFromIndex(index)
        if index.column() == EYE_COLUMN:
            alt = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
            return self.clickEye(item, isolate=alt)
        return self.clickAction(item)

    def clickEye(self, item: QTreeWidgetItem, isolate: bool = False) -> bool:
        """What a click on ``item``'s eye does. False for rows without an eye."""
        if item.data(EYE_COLUMN, _EYE_ROLE) is None:
            return False
        model = self._model
        ref = self._refOf(item)
        refs = ([ref] if ref is not None and model.hasEye(ref)
                else self._descendantEyeRefs(item))
        if not refs:
            return False
        if isolate:
            if model.isIsolated(refs):
                model.showAll()                  # Alt+click again brings everything back
            else:
                model.isolateMany(refs)
        else:
            model.setVisibleMany(refs, model.state(refs) != 'on')
        return True

    def clickAction(self, item: QTreeWidgetItem) -> bool:
        if not item.text(ACTION_COLUMN):
            return False
        ref = self._refOf(item)
        if ref is not None:
            self.duplicateRequested.emit(ref.owner_uid)
            return True
        category = next((c for c, it in self._categoryItems.items()
                         if it is item), None)
        if category is not None:
            self._showNewMenu(category)
            return True
        key = item.data(0, _GROUP_ROLE)
        top = item
        while top.parent() is not None:
            top = top.parent()
        category = next((c for c, it in self._categoryItems.items()
                         if it is top), None)
        if key is not None and category is not None:
            self.newRequested.emit(category, key)
            return True
        return False

    def _showNewMenu(self, category: ResultsCategory) -> None:
        menu = QMenu(self)
        if category is ResultsCategory.SURFACES:
            # WP-B: the grouped RNEW.Surfaces menu (the action bar reads the same table).
            from .scaffold_actions import populateNewSurfaceMenu
            populateNewSurfaceMenu(menu, lambda k: self.newRequested.emit(category, k), self.tr)
            entries = []
        else:
            entries = [(title, key) for key, title in GRAPHICS_GROUPS]
        for label, key in entries:
            menu.addAction(self.tr(label),
                           lambda _c=False, k=key: self.newRequested.emit(category, k))
        self._execMenu(menu)

    def _execMenu(self, menu) -> None:
        from PySide6.QtGui import QCursor
        menu.exec(QCursor.pos())

    def _dispatchNew(self, category, key: str) -> None:
        if category is ResultsCategory.SURFACES:
            action = self._actions.get('addSurface')
            if action is not None:
                action(key or 'plane')
        elif category is ResultsCategory.GRAPHICS:
            action = self._actions.get('newGraphic')
            if action is not None:
                action(GRAPHIC_PRESETS.get(key, 'custom'))

    def _dispatchDuplicate(self, ownerUid) -> None:
        action = self._actions.get('duplicateGraphic')
        if action is not None:
            action(ownerUid)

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

    def _connected(self, signal) -> bool:
        from PySide6.QtCore import QMetaMethod
        return self.isSignalConnected(QMetaMethod.fromSignal(signal))

    @staticmethod
    def _canRename(ref) -> bool:
        """Images (a saved file) and Scenes are the items the page can rename."""
        if ref.category is ResultsCategory.IMAGES:
            return ref.payload is not None
        if ref.category is ResultsCategory.SCENES:
            return getattr(ref.payload, 'name', None) is not None
        return False

    def addCommonActions(self, menu, ref) -> None:
        """UI-E-009 / PKG-14: the entries every item's menu shares, in the
        same order: Show or Hide (the eye), Rename, Duplicate. The page adds
        its category entries after a separator. Rename and Duplicate emit
        the tree's signals; an entry the page has not connected stays
        disabled instead of missing."""
        if ref is None:
            return
        model = self._model
        hasEye = bool(model.hasEye(ref))
        shown = bool(model.isVisible(ref)) if hasEye else False
        eye = menu.addAction(self.tr('Hide') if shown else self.tr('Show'))
        eye.setEnabled(hasEye)
        eye.triggered.connect(lambda _c=False: model.setVisible(ref, not shown))
        if self._canRename(ref):      # FA-A49-1: only where the page's _renameRef renames
            rename = menu.addAction(self.tr('Rename...'))
            rename.setEnabled(self._connected(self.renameRequested))
            rename.triggered.connect(lambda _c=False: self.renameRequested.emit(ref))
        dup = menu.addAction(self.tr('Duplicate'))
        owner = getattr(ref, 'owner_uid', None)
        dup.setEnabled(owner is not None and self._connected(self.duplicateRequested))
        dup.triggered.connect(lambda _c=False: self.duplicateRequested.emit(owner))
        menu.addSeparator()

    def _onContextMenu(self, pos) -> None:
        item = self.itemAt(pos)
        self.contextRequested.emit(self._refOf(item),
                                   self.viewport().mapToGlobal(pos))

# ---------------------------------------------------------------------------
# P4 surf (SURF-03..25): the "Derived" section of the + New menu, and the
# duplicate glyph on surface rows (SURF-16).  Appended, not moved (FF-H712).
_P4SurfShowNewMenu = ResultsTree._showNewMenu
_P4SurfDecorate = ResultsTree._decorate
_P4SurfClickAction = ResultsTree.clickAction
_P4SurfBindActions = ResultsTree.bindActions


def _p4SurfShowNewMenu(self, category) -> None:
    if category is not ResultsCategory.SURFACES:
        _P4SurfShowNewMenu(self, category)
        return
    from .scaffold_actions import SURFACE_NEW_MENU, addTitledSection, orderedSections
    from .surface_editor_derived import DERIVED_NEW_MENU
    menu = QMenu(self)
    emit = lambda k: self.newRequested.emit(category, k)   # noqa: E731

    for section, entries in orderedSections(SURFACE_NEW_MENU, DERIVED_NEW_MENU):      # RG-112
        header = addTitledSection(menu, self.tr(section))
        header.setObjectName(f'results.newSurface.section.{section}')
        for label, kind in entries:
            action = menu.addAction(self.tr(label))
            action.setObjectName(f'results.newSurface.{kind}')
            action.triggered.connect(lambda _checked=False, k=kind: emit(k))
    self._execMenu(menu)


def _p4SurfDecorate(self, item, category) -> None:
    _P4SurfDecorate(self, item, category)
    ref = self._refOf(item)
    if (category is ResultsCategory.SURFACES and ref is not None
            and ref.kind == 'scaffold' and ref.payload is not None):
        item.setText(ACTION_COLUMN, '\u29c9')
        item.setToolTip(ACTION_COLUMN, self.tr('Duplicate'))


def _p4SurfClickAction(self, item) -> bool:
    ref = self._refOf(item)
    if (ref is not None and ref.category is ResultsCategory.SURFACES
            and ref.payload is not None and item.text(ACTION_COLUMN)):
        action = getattr(self, '_actions', {}).get('duplicateSurface')
        if action is not None:
            action(ref.payload)
        return True
    return _P4SurfClickAction(self, item)


def _p4SurfBindActions(self, addSurface=None, newGraphic=None, duplicateGraphic=None,
                       duplicateSurface=None) -> None:
    _P4SurfBindActions(self, addSurface=addSurface, newGraphic=newGraphic,
                       duplicateGraphic=duplicateGraphic)
    if duplicateSurface is None:       # the page that owns addSurface duplicates surfaces too
        duplicateSurface = getattr(getattr(addSurface, '__self__', None), '_duplicateSurface', None)
    self._actions['duplicateSurface'] = duplicateSurface


ResultsTree._showNewMenu = _p4SurfShowNewMenu
ResultsTree._decorate = _p4SurfDecorate
ResultsTree.clickAction = _p4SurfClickAction
ResultsTree.bindActions = _p4SurfBindActions


# CS (cell selection): saved selections in a "Cell selections" group under
# Surfaces.  Appended, not moved (FF-H712).
from . import cell_selection_install as _cellSelectionInstall  # noqa: E402

_cellSelectionInstall.installTree(ResultsTree)


# ---------------------------------------------------------------------------
# App API (S6-unlisted part 3): an eye click and the "+" (group row, or an
# item of a category row's menu) run the workspace family's operations
# (foamflow/commands/workspace/tree_ops: workspace.tree.eye.click,
# workspace.tree.new) when the tree is the page's whose provider is attached;
# the old bodies stay as ``clickEyeLocal`` / ``_dispatchNewLocal`` (a tree
# without that page, or a call made while one of the page's operations runs).
# The duplicate glyph of a surface row runs the page's ``_duplicateSurface``
# (workspace.surface.duplicate). Appended, not moved (FF-H712).

def _treePage(tree):
    """The page whose provider is attached and owns ``tree``, else None."""
    from foamflow.commands.shell import host
    provider = host.attached('workspace')
    page = getattr(provider, '_page', None)
    if page is None or getattr(page, '_tree', None) is not tree or getattr(page, '_windowOpDepth', 0):
        return None
    return page


def _categoryOfItem(tree, item):
    top = item
    while top.parent() is not None:
        top = top.parent()
    return next((c for c, it in tree._categoryItems.items() if it is top), None)


def rowKey(tree, item):
    """(category value, key) of a row: '' the category row, a group or section
    key, or an object id (the workspace operations' id); None when the row
    cannot be named."""
    category = _categoryOfItem(tree, item)
    if category is None:
        return None
    if item is tree._categoryItems.get(category):
        return category.value, ''
    for role in (_GROUP_ROLE, _SECTION_ROLE):
        key = item.data(0, role)
        if key is not None:
            return category.value, str(key)
    ref = tree._refOf(item)
    if ref is None:
        return None
    from .results_workspace_page import _windowRefKey
    key = _windowRefKey(ref)
    return (category.value, key[1]) if key else None


def rowItem(tree, category, key):
    """The row named by :func:`rowKey`'s values, else None."""
    cat = ResultsCategory(category)
    if not key:
        return tree._categoryItems.get(cat)
    found = tree._groupItems.get((cat, key)) or tree._sectionItems.get((cat, key))
    if found is not None:
        return found
    from .results_workspace_page import _windowRefKey
    for ref in tree.refs(cat):
        if _windowRefKey(ref) == (category, key):
            return tree._findItem(ref.uid)
    return None


ResultsTree.clickEyeLocal = ResultsTree.clickEye
ResultsTree._dispatchNewLocal = ResultsTree._dispatchNew


def _clickEyeCommand(self, item, isolate: bool = False) -> bool:
    page = _treePage(self)
    key = rowKey(self, item) if page is not None else None
    if key is None or item.data(EYE_COLUMN, _EYE_ROLE) is None:
        return ResultsTree.clickEyeLocal(self, item, isolate=isolate)
    from .results_workspace_page import _runWorkspace
    out = _runWorkspace(page, 'workspace.tree.eye.click',
                        {'category': key[0], 'key': key[1], 'isolate': bool(isolate)})
    return out is not None


def _dispatchNewCommand(self, category, key: str) -> None:
    page = _treePage(self)
    if page is None or category not in (ResultsCategory.SURFACES, ResultsCategory.GRAPHICS):
        return ResultsTree._dispatchNewLocal(self, category, key)
    from .results_workspace_page import _runWorkspace
    _runWorkspace(page, 'workspace.tree.new', {'category': category.value, 'key': key or ''})
    return None


for _name, _fn in (('clickEye', _clickEyeCommand), ('_dispatchNew', _dispatchNewCommand)):
    _fn.__name__ = _name
    _fn.__qualname__ = 'ResultsTree.' + _name
    _fn.__wrapped__ = getattr(ResultsTree, _name + 'Local')
    setattr(ResultsTree, _name, _fn)
del _name, _fn


def _newKeys():
    """The keys ``workspace.tree.new`` takes, per category."""
    from .scaffold_actions import NEW_SURFACE_KINDS, SURFACE_NEW_MENU
    from .surface_editor_derived import DERIVED_NEW_MENU
    surfaces = {g for _k, _t, groups in SURFACE_SECTIONS for g, _title in groups}
    surfaces |= {k for _s, entries in tuple(SURFACE_NEW_MENU) + tuple(DERIVED_NEW_MENU) for _l, k in entries}
    surfaces |= {k for _l, k in NEW_SURFACE_KINDS}
    return {ResultsCategory.SURFACES: surfaces, ResultsCategory.GRAPHICS: set(GRAPHIC_PRESETS)}


def hostTreeEyeClick(host, category, key='', isolate=False) -> dict:
    page = host._page
    tree = page._tree
    item = rowItem(tree, category, key)
    if item is None:
        from .results_workspace_page import _notFound
        raise _notFound(f'{category} row', key)
    from .results_workspace_page import _WindowOp
    with _WindowOp(page):
        done = ResultsTree.clickEyeLocal(tree, item, isolate=bool(isolate))
    if not done:
        from foamflow.commands.errors import NotApplicable
        raise NotApplicable(f'the {category} row {key!r} has no eye', reason='no_eye')
    return {'category': category, 'key': key, 'eye': tree.eyeState(item)}


def hostTreeNew(host, category, key) -> dict:
    page = host._page
    cat = ResultsCategory(category)
    if key not in _newKeys()[cat]:
        from foamflow.commands.shell import kit
        raise kit.bad('key', 'not_a_choice', f'one of {sorted(_newKeys()[cat])}')
    from .results_workspace_page import _WindowOp
    with _WindowOp(page):
        ResultsTree._dispatchNewLocal(page._tree, cat, key)
    return {'category': category, 'key': key}


# ---------------------------------------------------------------------------
# FF-0402 (step 4 S4, 2026-11-20): the navigator isolates one category
# (ResultsWorkspacePage.setActiveCategory hides the other top-level rows); the
# filter, an empty one included, keeps that isolation instead of showing every
# top-level row again.  Appended: the lines above are register-cited (FF-H712).
def isolateCategory(self, category) -> None:
    """Only ``category``'s top-level row is shown (None: every row)."""
    self._isolatedCategory = category
    for candidate, item in self._categoryItems.items():
        item.setHidden(category is not None and candidate is not category)


_setFilterTextShowingEveryCategory = ResultsTree.setFilterText


def _setFilterTextIsolated(self, text: str) -> None:
    _setFilterTextShowingEveryCategory(self, text)
    category = self.__dict__.get('_isolatedCategory')
    if category is not None:
        for candidate, item in self._categoryItems.items():
            if candidate is not category:
                item.setHidden(True)


_setFilterTextIsolated.__name__ = 'setFilterText'
_setFilterTextIsolated.__qualname__ = 'ResultsTree.setFilterText'
_setFilterTextIsolated.__wrapped__ = _setFilterTextShowingEveryCategory
ResultsTree.isolateCategory = isolateCategory
ResultsTree.setFilterText = _setFilterTextIsolated


# RG-133: a derived surface (offset from walls, streamlines, merged...) stood loose under Surfaces; its kinds have
# groups like the others.  The section comes after "From values".
_DERIVED_GROUPS = (('slices', 'Parallel planes'), ('implicit', 'Cylinders and cones'),
                   ('surfaceThreshold', 'Thresholds'), ('surfaceSlice', 'Slices of a surface'),
                   ('merge', 'Merged surfaces'), ('wallOffset', 'Offsets from walls'),
                   ('wallLayer', 'Wall-adjacent cells'), ('streamline', 'Streamlines'),
                   ('resample', 'Voxel grids'), ('cellSelection', 'Cell selections'))
SURFACE_SECTIONS = tuple(entry for key in ('cuts', 'boundaries', 'values', 'derived', 'lines')     # RG-112
                         for entry in (*SURFACE_SECTIONS, ('derived', 'Derived', _DERIVED_GROUPS)) if entry[0] == key)
_surfaceGroupOfPlain = ResultsTree._surfaceGroupOf


def _surfaceGroupOfAll(self, ref):
    operation = getattr(ref.payload, 'operation', None)
    title = dict(_DERIVED_GROUPS).get(operation)
    return (operation, title) if title else _surfaceGroupOfPlain(self, ref)


ResultsTree._surfaceGroupOf = _surfaceGroupOfAll
