#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import Enum, IntEnum, auto
import logging
from PySide6.QtWidgets import QTreeWidgetItem
from PySide6.QtCore import QObject, Qt, Signal

from foamflow.coredb import coredb
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.view.results.workspace.results_object import (
    ResultsCategory, ResultsObjectRef)


class NavigatorNodeKind(IntEnum):
    MENU_PAGE = 1
    RESULT_GROUP = 2
    RESULT_OBJECT = 3


_NODE_KIND_ROLE = Qt.ItemDataRole.UserRole
_RESULT_REF_ROLE = Qt.ItemDataRole.UserRole + 1
_RESULT_GROUP_ROLE = Qt.ItemDataRole.UserRole + 2


class MenuItem(Enum):
    MENU_SETUP = QTreeWidgetItem.UserType
    MENU_SOLUTION = auto()
    MENU_RESULTS = auto()

    # Setup
    MENU_SETUP_GENERAL = auto()
    MENU_SETUP_MODELS = auto()
    MENU_SETUP_MATERIALS = auto()
    MENU_SETUP_CELL_ZONE_CONDITIONS = auto()
    MENU_SETUP_BOUNDARY_CONDITIONS = auto()
    MENU_SETUP_MULTI_REGION_COUPLING = auto()
    MENU_SETUP_DYNAMIC_MESH = auto()
    MENU_SETUP_REFERENCE_VALUES = auto()

    # Solution
    MENU_SOLUTION_NUMERICAL_CONDITIONS = auto()
    MENU_SOLUTION_MONITORS = auto()
    MENU_SOLUTION_FUNCTION_OBJECTS = auto()
    MENU_SOLUTION_EXPRESSIONS = auto()
    MENU_SOLUTION_INITIALIZATION = auto()
    MENU_SOLUTION_RUN_CONDITIONS = auto()
    MENU_SOLUTION_RUN = auto()

    # Results
    MENU_RESULTS_SCAFFOLDS = auto()
    MENU_RESULTS_GRAPHICS = auto()
    MENU_RESULTS_SCENES = auto()
    MENU_RESULTS_IMAGES = auto()
    MENU_RESULTS_REPORTS = auto()
    MENU_RESULTS_PLOTS = auto()
    MENU_RESULTS_DISPLAY_STATES = auto()
    MENU_RESULTS_VIEW_SETTINGS = auto()
    MENU_RESULTS_ANIMATIONS = auto()


class NavigatorView(QObject):
    currentMenuChanged = Signal(int, int)
    resultObjectSelected = Signal(object)
    resultObjectActivated = Signal(object)
    resultVisibilityChanged = Signal(object, bool)
    resultContextRequested = Signal(object, object)
    viewSettingsRequested = Signal()   # the old View Settings page -> viewport View menu

    def __init__(self, tree):
        super().__init__()

        self._view = tree

        self._menuTexts = {
            MenuItem.MENU_SETUP.value: lambda: self.tr('Setup'),
            MenuItem.MENU_SOLUTION.value: lambda: self.tr('Solution'),
            MenuItem.MENU_RESULTS.value: lambda: self.tr('Results'),

            # Setup
            MenuItem.MENU_SETUP_GENERAL.value: lambda: self.tr('General'),
            MenuItem.MENU_SETUP_MODELS.value: lambda: self.tr('Models'),
            MenuItem.MENU_SETUP_MATERIALS.value: lambda: self.tr('Materials'),
            MenuItem.MENU_SETUP_CELL_ZONE_CONDITIONS.value: lambda: self.tr('Cell Zone Conditions'),
            MenuItem.MENU_SETUP_BOUNDARY_CONDITIONS.value: lambda: self.tr('Boundary Conditions'),
            MenuItem.MENU_SETUP_MULTI_REGION_COUPLING.value: lambda: self.tr('Multi-Region Coupling'),
            MenuItem.MENU_SETUP_DYNAMIC_MESH.value: lambda: self.tr('Dynamic Mesh'),
            MenuItem.MENU_SETUP_REFERENCE_VALUES.value: lambda: self.tr('Reference Values'),

            # Solution
            MenuItem.MENU_SOLUTION_NUMERICAL_CONDITIONS.value: lambda: self.tr('Numerical Conditions'),
            MenuItem.MENU_SOLUTION_MONITORS.value: lambda: self.tr('Monitors'),
            MenuItem.MENU_SOLUTION_FUNCTION_OBJECTS.value: lambda: self.tr('Function Objects'),
            MenuItem.MENU_SOLUTION_EXPRESSIONS.value: lambda: self.tr('Expressions'),
            MenuItem.MENU_SOLUTION_INITIALIZATION.value: lambda: self.tr('Initialization'),
            MenuItem.MENU_SOLUTION_RUN_CONDITIONS.value: lambda: self.tr('Run Conditions'),
            MenuItem.MENU_SOLUTION_RUN.value: lambda: self.tr('Run'),

            # Results
            MenuItem.MENU_RESULTS_SCAFFOLDS.value: lambda: self.tr('Surfaces'),
            MenuItem.MENU_RESULTS_GRAPHICS.value: lambda: self.tr('Graphics'),
            MenuItem.MENU_RESULTS_SCENES.value: lambda: self.tr('Scenes'),
            MenuItem.MENU_RESULTS_IMAGES.value: lambda: self.tr('Images'),
            MenuItem.MENU_RESULTS_PLOTS.value: lambda: self.tr('Plots'),
            MenuItem.MENU_RESULTS_REPORTS.value: lambda: self.tr('Reports'),
            MenuItem.MENU_RESULTS_DISPLAY_STATES.value: lambda: self.tr('Display States'),
            MenuItem.MENU_RESULTS_VIEW_SETTINGS.value: lambda: self.tr('View Settings'),
            MenuItem.MENU_RESULTS_ANIMATIONS.value: lambda: self.tr('Animations'),
        }

        self._menu = {}
        self._suppressMenuEmit = False
        self._suppressResultChange = False
        self._resultItems = {}
        self._resultGroups = {}
        self._lastMenuType = -1

        setupMenu = self._addTopMenu(MenuItem.MENU_SETUP)
        self._addMenu(MenuItem.MENU_SETUP_GENERAL, setupMenu)
        self._addMenu(MenuItem.MENU_SETUP_MODELS, setupMenu)
        self._addMenu(MenuItem.MENU_SETUP_MATERIALS, setupMenu)
        self._addMenu(MenuItem.MENU_SETUP_CELL_ZONE_CONDITIONS, setupMenu)
        self._addMenu(MenuItem.MENU_SETUP_BOUNDARY_CONDITIONS, setupMenu)
        self._addMenu(MenuItem.MENU_SETUP_MULTI_REGION_COUPLING, setupMenu)
        self._addMenu(MenuItem.MENU_SETUP_DYNAMIC_MESH, setupMenu)
        self._addMenu(MenuItem.MENU_SETUP_REFERENCE_VALUES, setupMenu)

        solutionMenu = self._addTopMenu(MenuItem.MENU_SOLUTION)
        self._addMenu(MenuItem.MENU_SOLUTION_NUMERICAL_CONDITIONS, solutionMenu)
        self._addMenu(MenuItem.MENU_SOLUTION_MONITORS, solutionMenu)
        self._addMenu(MenuItem.MENU_SOLUTION_FUNCTION_OBJECTS, solutionMenu)
        self._addMenu(MenuItem.MENU_SOLUTION_EXPRESSIONS, solutionMenu)
        self._addMenu(MenuItem.MENU_SOLUTION_INITIALIZATION, solutionMenu)
        self._addMenu(MenuItem.MENU_SOLUTION_RUN_CONDITIONS, solutionMenu)
        self._addMenu(MenuItem.MENU_SOLUTION_RUN, solutionMenu)
        # NOTE (2026-06-10): Reduced Order Model menu removed — feature
        # depended on BARAM-only binaries not present in OpenFOAM 13.

        # The mockup's proposed Results tree (RT_NEW): seven pages. Display
        # States and View Settings are no longer rows; their MenuItem values
        # stay (saved projects and old routes still name them) and are routed
        # by setCurrentMenu(): Display States -> Scenes, View Settings -> the
        # viewport View menu (see RESULTS_FOLDED_MENUS).
        resultsMenu = self._addTopMenu(MenuItem.MENU_RESULTS)
        for item in RESULTS_PAGE_MENUS:
            self._addMenu(item, resultsMenu)
        self._routedMenu = -1

        # Folded categories mirror their objects under the page they fold
        # into; View Settings rows are viewport tools, not outline objects.
        self._resultsCategoryMenus = {
            ResultsCategory.SURFACES: MenuItem.MENU_RESULTS_SCAFFOLDS,
            ResultsCategory.GRAPHICS: MenuItem.MENU_RESULTS_GRAPHICS,
            ResultsCategory.SCENES: MenuItem.MENU_RESULTS_SCENES,
            ResultsCategory.IMAGES: MenuItem.MENU_RESULTS_IMAGES,
            ResultsCategory.REPORTS: MenuItem.MENU_RESULTS_REPORTS,
            ResultsCategory.PLOTS: MenuItem.MENU_RESULTS_PLOTS,
            ResultsCategory.DISPLAY_STATES: MenuItem.MENU_RESULTS_SCENES,
            ResultsCategory.ANIMATIONS: MenuItem.MENU_RESULTS_ANIMATIONS,
        }

        self._connectSignalsSlots()
        self._styleSections()
        from foamflow.view.theming import themeManager
        themeManager.themeChanged.connect(self._styleSections)  # bound: dies with the view

        # self._menu[MenuItem.MENU_SETUP_CELL_ZONE_CONDITIONS.value].setDisabled(True)
        # self._menu[MenuItem.MENU_SETUP_BOUNDARY_CONDITIONS.value].setDisabled(True)
        # self.updateMenu()

    def currentMenu(self):
        current = self._view.currentItem()
        if current is not None and self._nodeKind(current) is NavigatorNodeKind.MENU_PAGE:
            return current.type()
        return self._lastMenuType

    def setCurrentMenu(self, value):
        if value in self._menu:
            self._view.setCurrentItem(self._menu[value])
            return
        folded = RESULTS_FOLDED_MENUS.get(value)
        if folded is None:
            raise KeyError(value)
        if value == MenuItem.MENU_RESULTS_VIEW_SETTINGS.value:
            self.viewSettingsRequested.emit()
            if self._openViewportViewMenu():
                return
        self._routeFolded(value, folded)

    def _routeFolded(self, value, target):
        """Highlight the page ``value`` folds into, then route ``value`` itself
        (the Results page opens Scenes on the matching tab)."""
        self._suppressMenuEmit = True
        try:
            self._view.setCurrentItem(self._menu[target.value])
        finally:
            self._suppressMenuEmit = False
        previous = self._lastMenuType
        self._lastMenuType = value
        self._routedMenu = value
        self.currentMenuChanged.emit(value, previous)

    def _openViewportViewMenu(self) -> bool:
        """View Settings moved to the viewport toolbar: open its View menu
        (the existing `shell.tool.view` button) when it is on screen."""
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QToolButton
        window = self._view.window()
        button = window.findChild(QToolButton, 'shell.tool.view') if window is not None else None
        if button is None or not button.isVisible() or not button.isEnabled():
            return False
        QTimer.singleShot(0, button.showMenu)
        return True

    def updateEnabled(self):
        noMesh = not coredb.CoreDB().hasMesh()
        solverActivated = WorkflowAPIFacade.instance().is_solver_active()
        #
        # self._menu[MenuItem.MENU_SETUP_GENERAL.value].setDisabled(solverActivated)
        # self._menu[MenuItem.MENU_SETUP_MODELS.value].setDisabled(solverActivated)
        # self._menu[MenuItem.MENU_SETUP_MATERIALS.value].setDisabled(solverActivated)
        self._menu[MenuItem.MENU_SETUP_CELL_ZONE_CONDITIONS.value].setDisabled(noMesh)
        self._menu[MenuItem.MENU_SETUP_BOUNDARY_CONDITIONS.value].setDisabled(noMesh)
        # This is the Fluent "Mesh Interfaces" slot. It carries the inter-region
        # fvModels editors AND single-region mesh interfaces (createBaffles), so
        # it follows the mesh, not the region count. The inter-region editors
        # hide themselves when the case has only one region.
        multi_region_item = self._menu[MenuItem.MENU_SETUP_MULTI_REGION_COUPLING.value]
        multi_region_item.setDisabled(noMesh)
        multi_region_item.setToolTip(
            0, self.tr('Requires a mesh') if multi_region_item.isDisabled() else '')
        # self._menu[MenuItem.MENU_SETUP_REFERENCE_VALUES.value].setDisabled(solverActivated)

        # self._menu[MenuItem.MENU_SOLUTION_INITIALIZATION.value].setDisabled(solverActivated)
        self._menu[MenuItem.MENU_SOLUTION_RUN.value].setDisabled(noMesh)

        for item in RESULTS_PAGE_MENUS:
            self._menu[item.value].setDisabled(noMesh)

    def translate(self):
        for key, menu in self._menu.items():
            menu.setText(0, self._menuTexts[key]())

    def setFilterText(self, text: str) -> None:
        """Filter the Outline without changing selection or node identity."""
        needle = str(text or '').strip().casefold()

        def apply(item):
            childMatch = False
            for index in range(item.childCount()):
                childMatch = apply(item.child(index)) or childMatch
            ownMatch = not needle or needle in item.text(0).casefold()
            visible = ownMatch or childMatch
            item.setHidden(not visible)
            if needle and childMatch:
                item.setExpanded(True)
            return visible

        root = self._view.invisibleRootItem()
        for index in range(root.childCount()):
            apply(root.child(index))

    def _connectSignalsSlots(self):
        self._view.currentItemChanged.connect(self._currentMenuChanged)
        self._view.itemClicked.connect(self._pageClicked)
        self._view.itemActivated.connect(self._resultActivated)
        self._view.itemChanged.connect(self._resultItemChanged)
        self._view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._view.customContextMenuRequested.connect(self._resultContextMenu)

    _SECTION_ICONS = {
        MenuItem.MENU_SETUP.value: 'settings-outline',
        MenuItem.MENU_SOLUTION.value: 'calculator-outline',
        MenuItem.MENU_RESULTS.value: 'bar-chart-outline',
    }

    def _styleSections(self):
        """Mockup outline: Setup / Solution / Results are small-caps section
        headers with an icon over a flat page list, not bold tree roots."""
        from PySide6.QtGui import QBrush, QFont
        from foamflow.view.theming import themeManager
        from foamflow.view.theming.icons import themedIcon
        self._view.setRootIsDecorated(False)
        self._view.setIndentation(0)          # the delegate places every row
        if not isinstance(self._view.itemDelegate(), NavDelegate):
            self._view.setItemDelegate(NavDelegate(self._view))
        muted = themeManager.color('text.muted')
        for value, name in self._SECTION_ICONS.items():
            item = self._menu.get(value)
            if item is None:
                continue
            font = QFont(self._view.font())
            font.setPixelSize(11)
            font.setWeight(QFont.Weight.Normal)
            font.setCapitalization(QFont.Capitalization.AllUppercase)
            font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 108)
            item.setFont(0, font)
            if muted.isValid():
                item.setForeground(0, QBrush(muted))
            try:
                item.setIcon(0, themedIcon(name))
            except Exception:
                logging.getLogger(__name__).debug('_styleSections: ignored', exc_info=True)

    def _addTopMenu(self, menuItem):
        self._menu[menuItem.value] = QTreeWidgetItem(self._view, [self._menuTexts[menuItem.value]()], menuItem.value)
        self._menu[menuItem.value].setData(0, _NODE_KIND_ROLE,
                                           NavigatorNodeKind.MENU_PAGE.value)
        self._menu[menuItem.value].setExpanded(True)

        return self._menu[menuItem.value]

    def _addMenu(self, menuItem, parent):
        self._menu[menuItem.value] = QTreeWidgetItem(parent, [self._menuTexts[menuItem.value]()], menuItem.value)
        self._menu[menuItem.value].setData(0, _NODE_KIND_ROLE,
                                           NavigatorNodeKind.MENU_PAGE.value)

    def _currentMenuChanged(self, current, previous):
        if current is None:
            return
        kind = self._nodeKind(current)
        if kind is NavigatorNodeKind.MENU_PAGE:
            if self._suppressMenuEmit:
                return
            previousMenu = self._lastMenuType
            self._lastMenuType = current.type()
            self._routedMenu = current.type()
            self.currentMenuChanged.emit(current.type(), previousMenu)
        elif kind is NavigatorNodeKind.RESULT_OBJECT:
            ref = current.data(0, _RESULT_REF_ROLE)
            if ref is not None:
                self.resultObjectSelected.emit(ref)

    def _pageClicked(self, item, _column):
        """A click on the already-current Scenes row after a folded route
        (Display States / View Settings) routes back to Scenes itself."""
        if item is None or self._nodeKind(item) is not NavigatorNodeKind.MENU_PAGE:
            return
        if item is not self._view.currentItem() or self._routedMenu == item.type():
            return
        previous = self._lastMenuType
        self._lastMenuType = item.type()
        self._routedMenu = item.type()
        self.currentMenuChanged.emit(item.type(), previous)

    @staticmethod
    def _nodeKind(item) -> NavigatorNodeKind:
        value = item.data(0, _NODE_KIND_ROLE)
        try:
            return NavigatorNodeKind(value)
        except (TypeError, ValueError):
            return NavigatorNodeKind.MENU_PAGE

    def replaceResultsObjects(self, refs) -> None:
        """Incrementally mirror Results objects below their main categories."""
        refs = [ref for ref in (refs or ())
                if ref.category in self._resultsCategoryMenus]   # View Settings: viewport tools
        wanted = {str(ref.uid): ref for ref in refs}
        selected = self.selectedResultRef()
        expanded = {
            key for key, item in self._resultGroups.items() if item.isExpanded()
        }
        scroll = self._view.verticalScrollBar().value()
        self._suppressResultChange = True
        try:
            for uid, item in list(self._resultItems.items()):
                if uid in wanted:
                    continue
                parent = item.parent()
                if parent is not None:
                    parent.removeChild(item)
                self._resultItems.pop(uid, None)
            for uid, ref in wanted.items():
                item = self._resultItems.get(uid)
                parent = self._resultParent(ref)
                if item is None:
                    item = QTreeWidgetItem(parent)
                    self._resultItems[uid] = item
                elif item.parent() is not parent:
                    old = item.parent()
                    if old is not None:
                        old.removeChild(item)
                    parent.addChild(item)
                self._applyResultRef(item, ref)
            for key, item in self._resultGroups.items():
                item.setExpanded(key in expanded or not expanded)
            if selected is not None and str(selected.uid) in self._resultItems:
                self._view.setCurrentItem(self._resultItems[str(selected.uid)])
            self._view.verticalScrollBar().setValue(scroll)
        finally:
            self._suppressResultChange = False

    def updateResultObject(self, ref: ResultsObjectRef) -> None:
        item = self._resultItems.get(str(ref.uid))
        if ref.category not in self._resultsCategoryMenus:
            return
        if item is None:
            self.replaceResultsObjects([
                *(i.data(0, _RESULT_REF_ROLE) for i in self._resultItems.values()),
                ref,
            ])
            return
        self._suppressResultChange = True
        try:
            self._applyResultRef(item, ref)
        finally:
            self._suppressResultChange = False

    def selectedResultRef(self):
        current = self._view.currentItem()
        if current is None or self._nodeKind(current) is not NavigatorNodeKind.RESULT_OBJECT:
            return None
        return current.data(0, _RESULT_REF_ROLE)

    def selectResultObject(self, uid) -> bool:
        item = self._resultItems.get(str(uid))
        if item is None:
            return False
        self._view.setCurrentItem(item)
        return True

    def _resultParent(self, ref: ResultsObjectRef):
        menu = self._resultsCategoryMenus[ref.category]
        parent = self._menu[menu.value]
        group = str(ref.subcategory or '')
        if not group:
            return parent
        key = (ref.category, group)
        item = self._resultGroups.get(key)
        if item is None:
            titles = {
                'mesh': self.tr('Mesh'), 'contours': self.tr('Contours'),
                'vectors': self.tr('Vectors'), 'pathlines': self.tr('Pathlines'),
                'particleTracks': self.tr('Particle Tracks'),
                'more': self.tr('More Graphics'),
            }
            item = QTreeWidgetItem(parent, [titles.get(group, group)])
            item.setData(0, _NODE_KIND_ROLE,
                         NavigatorNodeKind.RESULT_GROUP.value)
            item.setData(0, _RESULT_GROUP_ROLE, group)
            item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            item.setExpanded(True)
            self._resultGroups[key] = item
        return item

    @staticmethod
    def _applyResultRef(item, ref: ResultsObjectRef) -> None:
        item.setText(0, ref.label())
        item.setData(0, _NODE_KIND_ROLE, NavigatorNodeKind.RESULT_OBJECT.value)
        item.setData(0, _RESULT_REF_ROLE, ref)
        flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if ref.checkable:
            flags |= Qt.ItemFlag.ItemIsUserCheckable
            item.setCheckState(0, Qt.CheckState.Checked if ref.visible
                               else Qt.CheckState.Unchecked)
        item.setFlags(flags)

    def _resultActivated(self, item, _column):
        if self._nodeKind(item) is NavigatorNodeKind.RESULT_OBJECT:
            ref = item.data(0, _RESULT_REF_ROLE)
            if ref is not None:
                self.resultObjectActivated.emit(ref)

    def _resultItemChanged(self, item, _column):
        if self._suppressResultChange \
                or self._nodeKind(item) is not NavigatorNodeKind.RESULT_OBJECT:
            return
        ref = item.data(0, _RESULT_REF_ROLE)
        if ref is None or not ref.checkable:
            return
        visible = item.checkState(0) == Qt.CheckState.Checked
        if visible != ref.visible:
            ref.visible = visible
            self.resultVisibilityChanged.emit(ref, visible)

    def _resultContextMenu(self, pos):
        item = self._view.itemAt(pos)
        if item is None:
            return
        kind = self._nodeKind(item)
        if kind is NavigatorNodeKind.RESULT_OBJECT:
            payload = item.data(0, _RESULT_REF_ROLE)
        elif kind is NavigatorNodeKind.RESULT_GROUP:
            payload = item.data(0, _RESULT_GROUP_ROLE)
        else:
            payload = None
        self.resultContextRequested.emit(
            payload, self._view.viewport().mapToGlobal(pos))

from PySide6.QtCore import QRect, QRectF, QSize  # noqa: E402  (kept below: cited lines above stay put)
from PySide6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionViewItem  # noqa: E402


class NavDelegate(QStyledItemDelegate):
    """The mockup's `.nav` rows, painted to its metrics: sections (`.g`) at
    8 px with an icon, 11 px caps, muted; pages (`.lf`) with text at 22 px,
    a rounded 20 % accent fill and a 3 px bar 8 px in when current. Rows
    below a page (Results objects) keep Qt's painting, indented."""

    SECTION_H = 26
    LEAF_H = 25
    STEP = 14

    def _depth(self, index):
        d = 0
        while index.parent().isValid():
            index = index.parent()
            d += 1
        return d

    def sizeHint(self, option, index):
        sh = super().sizeHint(option, index)
        d = self._depth(index)
        if d == 0:
            return QSize(sh.width(), self.SECTION_H)
        if d == 1:
            return QSize(sh.width(), self.LEAF_H)
        return sh

    def paint(self, painter, option, index):
        from PySide6.QtGui import QColor, QPen
        from foamflow.view.theming.colors import tokenColor
        d = self._depth(index)
        r = option.rect
        if d >= 2:
            opt = QStyleOptionViewItem(option)
            opt.rect = r.adjusted(22 + (d - 1) * self.STEP, 0, 0, 0)
            super().paint(painter, opt, index)
            return

        def col(key):
            return tokenColor(key)      # LOOK-10: the light theme's value before a theme is applied

        painter.save()
        # one flat column (mockup .nav): cover the row panel the view paints
        # per enabled state, which read as grey blocks behind groups of rows
        painter.fillRect(option.rect, col('outline.bg'))
        painter.setRenderHint(painter.RenderHint.Antialiasing, True)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        enabled = bool(option.state & QStyle.StateFlag.State_Enabled)
        font = index.data(Qt.ItemDataRole.FontRole) or option.font
        painter.setFont(font)
        text = index.data(Qt.ItemDataRole.DisplayRole) or ''
        if d == 0:
            icon = index.data(Qt.ItemDataRole.DecorationRole)
            top = r.top() + 8
            x = r.left() + 8
            if icon is not None and hasattr(icon, 'paint'):
                icon.paint(painter, QRect(x, top + 1, 11, 11))
                x += 11 + 6
            painter.setPen(col('text.muted'))
            painter.drawText(QRect(x, top, r.right() - x, r.bottom() - top - 2),
                             int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), text)
        else:
            box = r.adjusted(0, 0, -4, 0)
            if selected:
                fill = QColor(col('selection.bg'))
            elif hover and enabled:
                fill = col('bg.hover')
            else:
                fill = None
            if fill is not None:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(fill)
                painter.drawRoundedRect(QRectF(box), 6, 6)
            if selected:
                painter.setBrush(col('accent'))
                painter.drawRoundedRect(QRectF(box.left() + 8, box.top() + 7, 3, box.height() - 14), 1.5, 1.5)
            painter.setPen(QPen(col('text.primary' if enabled else 'text.muted')))
            painter.drawText(box.adjusted(22, 0, -10, 0),
                             int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), text)
        painter.restore()


#: The Results pages of the outline, in the mockup's RT_NEW order.
RESULTS_PAGE_MENUS = (
    MenuItem.MENU_RESULTS_SCAFFOLDS,
    MenuItem.MENU_RESULTS_GRAPHICS,
    MenuItem.MENU_RESULTS_PLOTS,
    MenuItem.MENU_RESULTS_REPORTS,
    MenuItem.MENU_RESULTS_SCENES,
    MenuItem.MENU_RESULTS_ANIMATIONS,
    MenuItem.MENU_RESULTS_IMAGES,
)

#: Former Results pages that are no longer outline rows -> the row they fold
#: into. View Settings opens the viewport View menu first and falls back here.
RESULTS_FOLDED_MENUS = {
    MenuItem.MENU_RESULTS_DISPLAY_STATES.value: MenuItem.MENU_RESULTS_SCENES,
    MenuItem.MENU_RESULTS_VIEW_SETTINGS.value: MenuItem.MENU_RESULTS_SCENES,
}



# S6Bc: with a project open, the Outline of the window whose project_window
# provider is attached runs operations: a page click window.page.open, the
# filter box (typing, its clear button) window.outline.filter. While an
# operation runs (the provider's own setCurrentMenu / setText re-enter these
# slots), and for an Outline outside such a window, the slots run as before.
def _outlineWindow(nav):
    from foamflow.commands import session
    from foamflow.commands.shell import host
    try:
        if not coredb.loaded() or session().depth:
            return None
        window = nav._view.window()
        provider = host.attached('project_window')
        if provider is None or not provider.owns(window) or getattr(window, '_navigatorView', None) is not nav:
            return None
        return window
    except Exception:       # noqa: BLE001 - no addressable window
        return None


def _outlinePage(nav, current, previous):
    """The page name a change to ``current`` opens through window.page.open, else None."""
    from foamflow.commands.window.ops import PAGES
    if (current is None or previous is None or nav._suppressMenuEmit or current.isDisabled()
            or nav._nodeKind(current) is not NavigatorNodeKind.MENU_PAGE):
        return None
    try:
        page = MenuItem(current.type()).name
    except ValueError:
        return None
    return page if page in PAGES else None


def _currentMenuChangedRouted(self, current, previous):
    page = _outlinePage(self, current, previous) if _outlineWindow(self) is not None else None
    if page is None:
        return NavigatorView._currentMenuChangedLocal(self, current, previous)
    from foamflow.commands import execute
    # the click hands the page to the operation: the row it left is current
    # again (silently) until the operation opens the page
    self._view.blockSignals(True)
    try:
        self._view.setCurrentItem(previous)
    finally:
        self._view.blockSignals(False)
    res = execute('window.page.open', {'page': page})
    if not res['ok']:
        _tellRefused('window.page.open', res['error'], logging.getLogger(__name__))
        self._view.blockSignals(True)
        try:
            self._view.setCurrentItem(current)
        finally:
            self._view.blockSignals(False)
        return NavigatorView._currentMenuChangedLocal(self, current, previous)


def _setFilterTextRouted(self, text):
    """The filter box's text: window.outline.filter with it (the box already
    shows it, so the operation's own setText changes nothing), then the
    Outline filtered by it."""
    if _outlineWindow(self) is not None:
        from foamflow.commands import execute
        res = execute('window.outline.filter', {'text': str(text or '')})
        if not res['ok']:
            _tellRefused('window.outline.filter', res['error'], logging.getLogger(__name__))
    return NavigatorView.setFilterTextLocal(self, text)


for _name, _routed in (('_currentMenuChanged', _currentMenuChangedRouted), ('setFilterText', _setFilterTextRouted)):
    setattr(NavigatorView, _name + 'Local', getattr(NavigatorView, _name))
    _routed.__name__ = _name
    _routed.__qualname__ = f'NavigatorView.{_name}'
    _routed.__wrapped__ = getattr(NavigatorView, _name + 'Local')
    setattr(NavigatorView, _name, _routed)
del _name, _routed


# FF-0511 (2026-11-21; module tail): a refusal of the routed slots above that call ``execute`` (or
# ``call_async``) themselves is told through the main window's one refusal notice
# (commands.shell.host.refused, FF-0468), which also logs it; it reached only the debug log.
# Appended so no cited line moves (FF-H712).
def _tellRefused(op, error, log=None):
    from foamflow.commands.shell import host as _refusalHost
    return _refusalHost.refused(op, error, log)
