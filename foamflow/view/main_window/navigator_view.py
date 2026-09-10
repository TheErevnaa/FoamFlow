#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import Enum, IntEnum, auto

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

        resultsMenu = self._addTopMenu(MenuItem.MENU_RESULTS)
        self._addMenu(MenuItem.MENU_RESULTS_SCAFFOLDS, resultsMenu)
        self._addMenu(MenuItem.MENU_RESULTS_GRAPHICS, resultsMenu)
        self._addMenu(MenuItem.MENU_RESULTS_SCENES, resultsMenu)
        self._addMenu(MenuItem.MENU_RESULTS_IMAGES, resultsMenu)
        self._addMenu(MenuItem.MENU_RESULTS_REPORTS, resultsMenu)
        self._addMenu(MenuItem.MENU_RESULTS_PLOTS, resultsMenu)
        self._addMenu(MenuItem.MENU_RESULTS_DISPLAY_STATES, resultsMenu)
        self._addMenu(MenuItem.MENU_RESULTS_VIEW_SETTINGS, resultsMenu)
        self._addMenu(MenuItem.MENU_RESULTS_ANIMATIONS, resultsMenu)

        self._resultsCategoryMenus = {
            ResultsCategory.SURFACES: MenuItem.MENU_RESULTS_SCAFFOLDS,
            ResultsCategory.GRAPHICS: MenuItem.MENU_RESULTS_GRAPHICS,
            ResultsCategory.SCENES: MenuItem.MENU_RESULTS_SCENES,
            ResultsCategory.IMAGES: MenuItem.MENU_RESULTS_IMAGES,
            ResultsCategory.REPORTS: MenuItem.MENU_RESULTS_REPORTS,
            ResultsCategory.PLOTS: MenuItem.MENU_RESULTS_PLOTS,
            ResultsCategory.DISPLAY_STATES: MenuItem.MENU_RESULTS_DISPLAY_STATES,
            ResultsCategory.VIEW_SETTINGS: MenuItem.MENU_RESULTS_VIEW_SETTINGS,
            ResultsCategory.ANIMATIONS: MenuItem.MENU_RESULTS_ANIMATIONS,
        }

        self._connectSignalsSlots()

        # self._menu[MenuItem.MENU_SETUP_CELL_ZONE_CONDITIONS.value].setDisabled(True)
        # self._menu[MenuItem.MENU_SETUP_BOUNDARY_CONDITIONS.value].setDisabled(True)
        # self.updateMenu()

    def currentMenu(self):
        current = self._view.currentItem()
        if current is not None and self._nodeKind(current) is NavigatorNodeKind.MENU_PAGE:
            return current.type()
        return self._lastMenuType

    def setCurrentMenu(self, value):
        self._view.setCurrentItem(self._menu[value])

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

        for item in (MenuItem.MENU_RESULTS_SCAFFOLDS,
                     MenuItem.MENU_RESULTS_GRAPHICS,
                     MenuItem.MENU_RESULTS_SCENES,
                     MenuItem.MENU_RESULTS_IMAGES,
                     MenuItem.MENU_RESULTS_REPORTS,
                     MenuItem.MENU_RESULTS_PLOTS,
                     MenuItem.MENU_RESULTS_DISPLAY_STATES,
                     MenuItem.MENU_RESULTS_VIEW_SETTINGS,
                     MenuItem.MENU_RESULTS_ANIMATIONS):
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
        self._view.itemActivated.connect(self._resultActivated)
        self._view.itemChanged.connect(self._resultItemChanged)
        self._view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._view.customContextMenuRequested.connect(self._resultContextMenu)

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
            previousMenu = self._lastMenuType
            self._lastMenuType = current.type()
            self.currentMenuChanged.emit(current.type(), previousMenu)
        elif kind is NavigatorNodeKind.RESULT_OBJECT:
            ref = current.data(0, _RESULT_REF_ROLE)
            if ref is not None:
                self.resultObjectSelected.emit(ref)

    @staticmethod
    def _nodeKind(item) -> NavigatorNodeKind:
        value = item.data(0, _NODE_KIND_ROLE)
        try:
            return NavigatorNodeKind(value)
        except (TypeError, ValueError):
            return NavigatorNodeKind.MENU_PAGE

    def replaceResultsObjects(self, refs) -> None:
        """Incrementally mirror Results objects below their main categories."""
        refs = list(refs or ())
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
