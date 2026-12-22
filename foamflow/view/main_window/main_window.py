#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging
import os
import platform
import subprocess
import inspect
from enum import Enum, auto
from logging.handlers import RotatingFileHandler
from pathlib import Path
from uuid import UUID

from PySide6.QtGui import QAction, QActionGroup
import qasync
import asyncio

from PySide6.QtWidgets import (QDialog, QMainWindow, QFileDialog, QMessageBox,
                               QLabel, QInputDialog, QLineEdit, QVBoxLayout,
                               QWidget)
from PySide6.QtCore import QCoreApplication, Qt, QEvent, QTimer

from analytics import Analytics
from app_properties import flowAppProperties
from foamflow_core.exception import CanceledException
from foamflow_core.openfoam.polymesh import removeVoidBoundaries
from foamflow_core.run import hasUtility, openTerminal
from foamflow_core.utils import getFit
from widgets.async_message_box import AsyncMessageBox
from widgets.new_project_dialog import NewProjectDialog
from widgets.progress_dialog import ProgressDialog
from widgets.parallel.parallel_environment_dialog import ParallelEnvironmentDialog
from foamflow.view.widgets.dialog_helper import DialogManagerMixin
from foamflow.view.widgets.loading_overlay import LoadingOverlay
from foamflow.view.main_window.title_row import TitleRowMixin
from foamflow.app import app
from foamflow.base.cache_manager import CacheManager
from foamflow.core_utils import tasks
from foamflow.core_utils.project_path_check import projectPathError
from foamflow.base.graphic.graphics_db import GraphicsDB
from foamflow.base.monitor.monitor import MonitorManager
from foamflow.base.model.model import ModelManager
from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
from foamflow.case_manager import LiveCase
from foamflow.coredb import coredb
from foamflow.coredb.app_settings import AppSettings
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.project import Project, removeTempProjectFolder, saveAsTargetError
from foamflow.mesh.mesh_manager import MeshManager, MeshType
from foamflow.openfoam import parallel
from foamflow.openfoam.boundary_conditions import boundary_condition as boundaryConditionNotices
from foamflow.openfoam.case_generator import generationActive
from foamflow.openfoam.constant.cell_zones_to_regions import CellZonesToRegions
from foamflow.openfoam.constant.region_properties import RegionProperties
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.openfoam.openfoam_reader import OpenFOAMReader
from foamflow.openfoam.polymesh.polymesh_loader import PolyMeshLoader
from foamflow.services.autosave import AutosaveService
from foamflow.services.parallel_workspace_service import ParallelWorkspaceService
from foamflow.services.workflow_state_service import WorkflowStateService
from foamflow.solver_status import SolverStatus
from foamflow.view.dock_widgets.chart_dock import ChartDock
from foamflow.view.dock_widgets.console_dock import ConsoleDock
from foamflow.services.environment_warmup import EnvironmentWarmup
from foamflow.view.dock_widgets.monitor_dock import MonitorDock
from foamflow.view.dock_widgets.plot_dock import PlotDock
from foamflow.view.dock_widgets.rendering_dock import RenderingDock
from foamflow.view.main_window.menu.mesh.poly_meshes_dialog import PolyMeshesDialog
from foamflow.view.main_window.menu.settings.settings_solver_environment_dialog import SettingsSolverEnvironmentDialog
from foamflow.view.main_window.menu.settings.viewport_quality_dialog import ViewportQualityDialog
from foamflow.view.widgets import notice
from foamflow.view.setup.general.general_page import GeneralPage
from foamflow.view.setup.materials.material_page import MaterialPage
from foamflow.view.setup.models.models_page import ModelsPage
from foamflow.view.setup.cell_zone_conditions.cell_zone_conditions_page import CellZoneConditionsPage
from foamflow.view.setup.boundary_conditions.boundary_conditions_page import BoundaryConditionsPage
from foamflow.view.setup.multi_region_coupling_page import MultiRegionCouplingPage
from foamflow.view.setup.dynamic_mesh.dynamic_mesh_page import DynamicMeshPage
from foamflow.view.setup.reference_values.reference_values_page import ReferenceValuesPage
from foamflow.view.solution.numerical_conditions.numerical_conditions_page import NumericalConditionsPage
from foamflow.view.solution.monitors.monitors_page import MonitorsPage
from foamflow.view.solution.initialization.initialization_page import InitializationPage
from foamflow.view.solution.run_conditions.run_conditions_page import RunConditionsPage
from foamflow.view.solution.run.process_information_page import ProcessInformationPage
from foamflow.view.solution.function_objects.function_objects_page import FunctionObjectsPage
from foamflow.view.solution.expressions.expressions_page import ExpressionsPage
from foamflow.view.results.workspace.results_object import ResultsCategory
from foamflow.view.results.workspace.results_workspace_page import ResultsWorkspacePage
from .content_view import ContentView
from .dock_view import DockView
from foamflow.view.shell.controller import ShellController
from foamflow.view.shell.status_widgets import StatusWidgets
from .fluent_regions_dialog import FluentRegionsDialog
from . import generation_lock
from .project_recovery import offerRestore, resolveProjectDirectory, showNotice
from .recent_projects import installRecentMenu, recordOpenedProject
from .main_window_ui import Ui_MainWindow
from .menu.mesh.mesh_info_dialog import MeshInfoDialog
from .navigator_view import NavigatorView, MenuItem
from .menu.mesh.mesh_scale_dialog import MeshScaleDialog
from .menu.mesh.mesh_translate_dialog import MeshTranslateDialog
from .menu.mesh.mesh_rotate_dialog import MeshRotateDialog
from .menu.help.about_dialog import AboutDialog
from .menu.help.capability_matrix_dialog import CapabilityMatrixDialog
from .menu.settings.v13_readiness_dialog import V13ReadinessDialog

logger = logging.getLogger(__name__)

CCM_TO_FOAM_URL = 'https://openfoamwiki.net/index.php/Ccm26ToFoam'


class CloseType(Enum):
    EXIT_APP = 0
    CLOSE_PROJECT = auto()


class CloseState(Enum):
    NONE   = auto()
    POSTED = auto()
    CLOSING   = auto()


class MenuPage:
    def __init__(self, pageClass=None):
        self._pageClass = pageClass
        self._widget = None

    @property
    def widget(self):
        return self._widget

    def createPage(self, parent):
        self._widget = self._pageClass(parent)
        return self._widget

    def removePage(self):
        self._widget = None

    def isCreated(self):
        return self._widget or not self._pageClass


def _sheetStandardWidth() -> int:
    """The one 420 px settings-panel width (layout_state.SHEET_STANDARD_W)."""
    try:
        from foamflow.view.shell.layout_state import SHEET_STANDARD_W
    except ImportError:   # branch cut before the constant landed
        return 420
    return SHEET_STANDARD_W


class MainWindow(TitleRowMixin, QMainWindow, DialogManagerMixin):
    def __init__(self):
        super().__init__()
        self._ui = Ui_MainWindow()
        self._ui.setupUi(self)

        self.setWindowIcon(flowAppProperties.icon())

        self._project = Project.instance()
        self._caseManager = WorkflowAPIFacade.instance().case_manager
        # self._caseManager.load()

        # 10MB(=10,485,760=1024*1024*10)
        self._handler = _projectLogHandler(self._project.path)  # STB-08
        self._handler.setFormatter(logging.Formatter("[%(asctime)s][%(name)s] ==> %(message)s"))
        logging.getLogger().addHandler(self._handler)

        # FF-0093: a 0/ field the parser cannot read used to be announced only
        # by a logger.exception, which the RotatingFileHandler installed just
        # above routes into <project>/log.txt and never to the user. The
        # openfoam layer publishes such notices through a sink; install one
        # that puts them in front of the user.
        self._fieldNotices = []
        boundaryConditionNotices.setFieldNoticeSink(self._queueFieldNotice)

        self._installNavigatorFilter()
        self._navigatorView = NavigatorView(self._ui.navigatorView)
        self._navigatorFilter.textChanged.connect(
            self._navigatorView.setFilterText)
        self._contentView = ContentView(self._ui.formView, self._ui)
        self._dockView = DockView(self._ui.menuView, self)
        self._ui.splitter.addWidget(self._dockView)
        # D-1: no fixed column minimums in any layout, Classic included; the
        # WP-11 solver owns the snap points and the viewport minimum.
        self._ui.splitter.widget(0).setMinimumWidth(0)
        self._ui.formView.setMinimumWidth(0)
        self._dockView.setMinimumWidth(0)

        self._consoleDock = ConsoleDock(self._dockView.manager)
        self._renderingDock = RenderingDock(self._dockView.manager)
        self._chartDock = ChartDock(self._dockView.manager)
        self._monitorDock = MonitorDock(self._dockView.manager)

        self._dockView.addCentralDockWidget(self._renderingDock)
        self._dockView.addDockWidget(self._consoleDock)
        self._dockView.addDockWidget(self._chartDock)
        self._dockView.addDockWidget(self._monitorDock)

        self._statusWidgets = StatusWidgets(self)
        self._shell = ShellController(
            self, self._ui, self._navigatorView, self._dockView,
            self._renderingDock, statusWidgets=self._statusWidgets,
            renderingViewGetter=self.renderingView)
        QTimer.singleShot(0, self._restoreShellLayout)

        visualResultsPage = MenuPage(ResultsWorkspacePage)
        self._visualResultsPage = visualResultsPage
        self._resultsMenuCategories = {
            MenuItem.MENU_RESULTS_SCAFFOLDS.value: ResultsCategory.SURFACES,
            MenuItem.MENU_RESULTS_GRAPHICS.value: ResultsCategory.GRAPHICS,
            MenuItem.MENU_RESULTS_SCENES.value: ResultsCategory.SCENES,
            MenuItem.MENU_RESULTS_IMAGES.value: ResultsCategory.IMAGES,
            MenuItem.MENU_RESULTS_REPORTS.value: ResultsCategory.REPORTS,
            MenuItem.MENU_RESULTS_PLOTS.value: ResultsCategory.PLOTS,
            MenuItem.MENU_RESULTS_DISPLAY_STATES.value: ResultsCategory.DISPLAY_STATES,
            MenuItem.MENU_RESULTS_VIEW_SETTINGS.value: ResultsCategory.VIEW_SETTINGS,
            MenuItem.MENU_RESULTS_ANIMATIONS.value: ResultsCategory.ANIMATIONS,
        }

        self._menuPages = {
            MenuItem.MENU_SETUP.value: MenuPage(),
            MenuItem.MENU_SOLUTION.value: MenuPage(),
            MenuItem.MENU_RESULTS.value: MenuPage(),

            MenuItem.MENU_SETUP_GENERAL.value: MenuPage(GeneralPage),
            MenuItem.MENU_SETUP_MATERIALS.value: MenuPage(MaterialPage),
            MenuItem.MENU_SETUP_MODELS.value: MenuPage(ModelsPage),
            MenuItem.MENU_SETUP_CELL_ZONE_CONDITIONS.value: MenuPage(CellZoneConditionsPage),
            MenuItem.MENU_SETUP_BOUNDARY_CONDITIONS.value: MenuPage(BoundaryConditionsPage),
            MenuItem.MENU_SETUP_MULTI_REGION_COUPLING.value: MenuPage(MultiRegionCouplingPage),
            MenuItem.MENU_SETUP_DYNAMIC_MESH.value: MenuPage(DynamicMeshPage),
            MenuItem.MENU_SETUP_REFERENCE_VALUES.value: MenuPage(ReferenceValuesPage),

            MenuItem.MENU_SOLUTION_NUMERICAL_CONDITIONS.value: MenuPage(NumericalConditionsPage),
            MenuItem.MENU_SOLUTION_MONITORS.value: MenuPage(MonitorsPage),
            MenuItem.MENU_SOLUTION_INITIALIZATION.value: MenuPage(InitializationPage),
            MenuItem.MENU_SOLUTION_RUN_CONDITIONS.value: MenuPage(RunConditionsPage),
            MenuItem.MENU_SOLUTION_RUN.value: MenuPage(ProcessInformationPage),
            MenuItem.MENU_SOLUTION_FUNCTION_OBJECTS.value: MenuPage(FunctionObjectsPage),
            MenuItem.MENU_SOLUTION_EXPRESSIONS.value: MenuPage(ExpressionsPage),

            MenuItem.MENU_RESULTS_SCAFFOLDS.value: visualResultsPage,
            MenuItem.MENU_RESULTS_GRAPHICS.value: visualResultsPage,
            MenuItem.MENU_RESULTS_SCENES.value: visualResultsPage,
            MenuItem.MENU_RESULTS_IMAGES.value: visualResultsPage,
            MenuItem.MENU_RESULTS_REPORTS.value: visualResultsPage,
            MenuItem.MENU_RESULTS_PLOTS.value: visualResultsPage,
            MenuItem.MENU_RESULTS_DISPLAY_STATES.value: visualResultsPage,
            MenuItem.MENU_RESULTS_VIEW_SETTINGS.value: visualResultsPage,
            MenuItem.MENU_RESULTS_ANIMATIONS.value: visualResultsPage,
        }

        self._dialog = None
        self._closeState = CloseState.NONE

        self._backgroundTasks = set()

        # STB-04: timed recovery copy of unsaved changes.
        self._autosave = AutosaveService(self, isBlocked=self._autosaveBlocked,
                                         notify=self._autosaveNotice)
        coredb.setListenerFailureHandler(self._transactionListenerFailed)
        # STB-17: no input while case files are built in a worker thread.
        generation_lock.install()

        # Solver-environment readiness (kept warm from startup so Run is instant).
        self._ofVersion = None
        self._ofWarm = False
        self._setupEnvironmentWarmup()

        # OEM variants with analytics disabled don't need this entry.
        self._ui.actionPrivacySettings.setVisible(Analytics().configured)

        self._setupShortcuts()

        self._connectSignalsSlots()

        # After the DockView toggles, so they stay under "Existing items".
        self._shell.installViewMenu(self._ui.menuView)

        geometry = AppSettings.getLastMainWindowGeometry()
        # Fit against the screen the saved geometry sits on, not the multi-monitor
        # union — see getFit(). Falls back to primary if the saved rect is off-screen.
        screen = app.qApplication.screenAt(geometry.center()) or app.qApplication.primaryScreen()
        display = screen.availableGeometry()
        fit = getFit(geometry, display)
        self.setGeometry(fit)
        if AppSettings.getLastMainWindowMaximized():
            # V-04: the first show() opens it maximised; the fitted rect is what
            # "restore down" goes back to
            self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)

        # One-off chart docks spawned by Results > Plots (one per "Plot" press).
        self._plotDocks: list[PlotDock] = []

        # Overlay shown over the content area while a project is swapped in
        # place, so the window stays put instead of being torn down and rebuilt.

    def _installNavigatorFilter(self):
        """Wrap the Designer tree with the Results-capable Outline filter."""
        tree = self._ui.navigatorView
        splitter = self._ui.splitter
        index = splitter.indexOf(tree)
        container = QWidget(splitter)
        container.setObjectName('navigatorContainer')
        layout = QVBoxLayout(container)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)
        self._navigatorFilter = QLineEdit(container)
        self._navigatorFilter.setObjectName('navigatorFilter')
        self._navigatorFilter.setPlaceholderText(self.tr('Filter outline...'))
        self._navigatorFilter.setClearButtonEnabled(True)
        layout.addWidget(self._navigatorFilter)
        tree.setParent(container)
        tree.setMinimumWidth(0)
        layout.addWidget(tree, 1)
        splitter.insertWidget(max(0, index), container)
        self._loadingOverlay = LoadingOverlay(self.centralWidget())

    def _restoreShellLayout(self):
        """Restore validated logical-pixel widths and Region C tab state."""
        width = max(self._ui.splitter.width(), self.width())
        preferred_b = 360 if width < 1600 else 420
        defaults = [220, preferred_b, max(420, width - 220 - preferred_b)]
        try:
            saved = AppSettings.getShellSplitterSizes()
        except Exception:
            saved = []
        if self._shell.isClassic():
            self._ui.splitter.setSizes(
                self._clampShellSizes(saved or defaults, width))
        self._dockView.restoreLayout()
        # Permanent Region-C outputs are shell chrome, not optional tool
        # windows.  Older/incomplete QtAds state must never leave one closed.
        for dock in (self._renderingDock,) + tuple(self.outputDocks()[:3]):
            dock.toggleView(True)
        if self._shell.isClassic():
            self._shell.frame().syncFromSplitter()
        else:
            # QtAds restored a Classic state; put the outputs where the
            # active layout wants them (I-11).
            QTimer.singleShot(30, self, lambda: _applyShellThenFocus(self))  # R11.24 S: own turn (module end)
        # Shell restoration also runs on the no-project launch screen.  Querying
        # CaseManager.isRunning() before a case exists dereferences None.
        if (self._caseManager.currentCaseName() is not None
                and self._caseManager.isRunning()):
            self.showResiduals()
        else:
            self.showRendering()

    @staticmethod
    def _clampShellSizes(values, available):
        """Classic splitter sizes from a saved row: three positive ints are
        kept (D-1: no column minimums; the WP-11 solver snaps a column under
        its snap point to minimised), only an overflow comes off the first two
        columns; anything else gives the standard sizes."""
        if len(values) != 3 or not all(
                isinstance(value, int) and value > 0 for value in values):
            sheet = _sheetStandardWidth()   # one fixed settings-panel width at every window size (PKG-01)
            values = [220, sheet, max(0, available - 220 - sheet)]
        sizes = [int(v) for v in values]
        overflow = sum(sizes) - available
        for index in (2, 1, 0):
            if overflow <= 0:
                break
            reduction = min(overflow, sizes[index])
            sizes[index] -= reduction
            overflow -= reduction
        surplus = available - sum(sizes)
        if surplus > 0:
            sizes[2] += surplus
        return sizes

    def showLoadingOverlay(self, text=None):
        self._loadingOverlay.start(text)
        self._setFileActionsEnabled(False)

    def hideLoadingOverlay(self):
        self._loadingOverlay.stop()
        self._setFileActionsEnabled(True)

    def _setFileActionsEnabled(self, enabled: bool):
        """A1-02 / A1-04: the overlay covers only the central widget, so the
        File menu and its shortcuts (Ctrl+S/O/N/Q...) are switched off while a
        project switch runs. Only the actions this turned off are turned back
        on, so an action disabled for its own reason stays disabled."""
        if not enabled:
            disabled = getattr(self, '_fileActionsDisabled', None) or []
            for action in self._ui.menuFile.actions():
                if action.isEnabled() and not action.isSeparator():
                    action.setEnabled(False)
                    disabled.append(action)
            self._fileActionsDisabled = disabled
            return
        disabled, self._fileActionsDisabled = getattr(self, '_fileActionsDisabled', None) or [], []
        for action in disabled:
            try:
                action.setEnabled(True)
            except RuntimeError:
                logger.debug('A File action was deleted during the switch', exc_info=True)

    def _swapLogHandler(self):
        """Point the rotating file log at the current project (its path may
        have changed after an in-place project switch)."""
        if self._handler is not None:
            logging.getLogger().removeHandler(self._handler)
            self._handler.close()
        self._handler = _projectLogHandler(  # STB-08: lazy, with a fallback
            self._project.path)
        self._handler.setFormatter(logging.Formatter("[%(asctime)s][%(name)s] ==> %(message)s"))
        logging.getLogger().addHandler(self._handler)

    def _resetForReload(self):
        """Drop per-project view state that the next project's load does not
        itself replace, so nothing keeps referencing the outgoing project's
        CoreDB/graphics while it is closed and the new project is opened.
        """
        try:
            self._caseManager.clear()
        except Exception:
            logger.debug('Failed to clear case manager during reload', exc_info=True)

        # Drop one-off plot docks too — they hold the old case's sampled data.
        for plotDock in list(self._plotDocks):
            self._shell.viewportTools().plotClosed(plotDock); self._dockView.removeDockWidget(plotDock)   # RG-81
            plotDock.close()
        self._plotDocks.clear(); self._shell.viewportTools().closeChartViewer()

        # Remove the previous mesh from the rendering view.
        app.hideMesh()
        from foamflow.services.mesh_dataset_provider import MeshDatasetProvider
        MeshDatasetProvider().clear()

        # Discard built page widgets so they are rebuilt against the new CoreDB.
        for page in self._menuPages.values():
            if page.isCreated():
                self._contentView.removePage(page)
                page.removePage()

    def consoleView(self):
        return self._consoleDock.widget()

    def showConsoleDock(self):
        self.showConsole()

    # -- plan 5.3.1 dock accessors and 5.5 facade (I-06) --------------------

    def shellFrame(self):
        return self._shell.frame()

    def shellController(self):
        return self._shell

    def setLayoutPreset(self, name):
        self._shell.setLayoutPreset(name)

    def outputHost(self):
        return self._shell.outputHost()

    def _showOutput(self, dock):
        if self._shell.revealOutput(dock.objectName()):
            return True
        return self._dockView.focusDock(dock)

    def showConsole(self):
        return self._showOutput(self._consoleDock)

    def showResiduals(self):
        return self._showOutput(self._chartDock)

    def showRendering(self):
        return self._dockView.focusDock(self._renderingDock)

    def appendConsole(self, text):
        self.consoleView().append(text)

    def outputDocks(self):
        """The standard output docks, then plot docks, in a stable order."""
        return (self._consoleDock, self._chartDock, self._monitorDock) + tuple(
            dock for dock in self._dockView.outputDocks()
            if dock not in (self._consoleDock, self._chartDock, self._monitorDock))

    def renderingView(self):
        return self._renderingDock.widget().ensureView()

    def resultsViewportHost(self):
        return self._renderingDock.widget()

    def focusMeshTab(self):
        return self.showRendering()

    def case(self):
        return self._caseManager

    def load(self):
        self._project.opened()

    def closeEvent(self, event):
        if self._closeState == CloseState.NONE:
            self._closeState = CloseState.POSTED
            event.ignore()

            task = asyncio.create_task(self._asyncClose())
            self._backgroundTasks.add(task)
            task.add_done_callback(self._backgroundTasks.discard)

        elif self._closeState == CloseState.POSTED:
            event.ignore()

        elif self._closeState == CloseState.CLOSING:
            self._closeState = CloseState.NONE
            super().closeEvent(event)

        else:
            raise AssertionError

    def _ensureOnScreen(self):
        """Safety net: if the restored window's frame still overflows its screen
        (e.g. unusual frame metrics or a theme with a taller title bar), pull it
        fully back on-screen once, after show() — when real frame margins are known.
        Skipped while maximized/fullscreen so we never fight those states.
        """
        if self.isMaximized() or self.isFullScreen():
            return
        screen = self.screen() or app.qApplication.primaryScreen()
        avail = screen.availableGeometry()
        frame = self.frameGeometry()
        if avail.contains(frame):
            return
        g = self.geometry()
        mL, mT = g.left() - frame.left(), g.top() - frame.top()
        mR, mB = frame.right() - g.right(), frame.bottom() - g.bottom()
        w = min(g.width(), avail.width() - mL - mR)
        h = min(g.height(), avail.height() - mT - mB)
        x = min(max(g.left(), avail.left() + mL), avail.right() - mR - w + 1)
        y = min(max(g.top(), avail.top() + mT), avail.bottom() - mB - h + 1)
        self.setGeometry(x, y, w, h)

    def _auditPages(self):
        # Temporary verification: visit every page and report whether its scroll area
        # needs a vertical scrollbar and how wide the form pane must be. Gated by
        # FOAMFLOW_PAGE_AUDIT.
        from PySide6.QtWidgets import QApplication
        from foamflow.view.widgets.layout_sizing import VScrollArea
        scr = self.screen()
        availH = scr.availableGeometry().height() if scr else 0
        print(f'==== PAGE AUDIT (screen availH={availH}) ====', flush=True)
        for item in MenuItem:
            if item.value not in self._menuPages:
                continue
            try:
                self._navigatorView.setCurrentMenu(item.value)
                QApplication.processEvents()
                sa = self._ui.formView.currentWidget()
                if isinstance(sa, VScrollArea):
                    inner = sa.widget()
                    capped = inner.maximumWidth()
                    inner.setMaximumWidth(16777215)
                    naturalW = inner.sizeHint().width()
                    minW = inner.minimumSizeHint().width()
                    inner.setMaximumWidth(capped)
                    vbar = sa.verticalScrollBar().isVisible()
                    print(f'{item.name:34} vbar={vbar!s:5} '
                          f'pageH={inner.sizeHint().height():5} viewportH={sa.viewport().height():5} '
                          f'naturalW={naturalW:4} minW={minW:4} cappedAt={capped}', flush=True)
            except Exception as e:
                print(f'{item.name:34} ERROR {type(e).__name__}: {e}', flush=True)
        print(f'window.minWidth={self.minimumSizeHint().width()}', flush=True)
        print('==== END AUDIT ====', flush=True)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.WindowStateChange:
            # Bug A: after restoring from maximized, pull the window back on-screen if
            # its remembered geometry overflows. Deferred so frame metrics have settled.
            QTimer.singleShot(0, self._ensureOnScreen)
        if event.type() == QEvent.Type.LanguageChange:
            self._ui.retranslateUi(self)
            self._navigatorView.translate()
            self._shell.refreshOutline()
            self._retranslateUi()

            for page in self._menuPages.values():
                if page.isCreated():
                    self._contentView.removePage(page)
                    page.removePage()

            self._loadForm(self._navigatorView.currentMenu())

        super().changeEvent(event)

    def _setupShortcuts(self):
        self._ui.actionNewProject = QAction(self.tr('New Project...'), self)
        self._ui.actionOpenProject = QAction(self.tr('Open Project...'), self)
        self._ui.actionNewProject.setShortcut('Ctrl+N')
        self._ui.actionOpenProject.setShortcut('Ctrl+O')
        self._ui.actionSave.setShortcut('Ctrl+S')
        self._ui.actionCloseProject.setShortcut('Ctrl+E')
        self._ui.actionExit.setShortcut('Ctrl+Q')
        self._ui.actionParallelEnvironment.setShortcut('Ctrl+P')

    def _connectSignalsSlots(self):
        self._ui.actionNewProject.triggered.connect(self._newProject)
        self._ui.actionOpenProject.triggered.connect(self._openProject)
        self._ui.menuFile.insertAction(self._ui.actionSave, self._ui.actionOpenProject)
        self._ui.menuFile.insertAction(self._ui.actionOpenProject, self._ui.actionNewProject)
        # LOOK-16: New, Open, Open Recent, separator, Save.
        self._recentMenu = installRecentMenu(self._ui.menuFile, self._ui.actionSave, self._openRecentProject)
        self._ui.menuFile.insertSeparator(self._ui.actionSave)

        self._ui.actionSave.triggered.connect(self._save)
        self._ui.actionSaveAs.triggered.connect(self._saveAs)
        self._ui.actionSaveProjectAs = QAction(self.tr('Save Project As...'), self)
        self._ui.actionSaveProjectAs.setShortcut('Ctrl+Shift+S')
        self._ui.actionSaveProjectAs.triggered.connect(self._saveProjectAsAction)
        # Insert after Save As
        self._ui.menuFile.insertAction(self._ui.menuLoadMesh.menuAction(), self._ui.actionSaveProjectAs)
        self._ui.actionOpenFoam.triggered.connect(self._importOpenFOAMMesh)
        self._ui.actionMultiplePolyMesh.triggered.connect(self._importMultiplePolyMesh)
        self._ui.actionFluent.triggered.connect(self._importFluentMesh)
        self._ui.actionStarCCM.triggered.connect(self._importStarCcmPlus)
        self._ui.actionGmsh.triggered.connect(self._importGmsh)
        self._ui.actionIdeas.triggered.connect(self._importIdeas)
        self._ui.actionNasaPlot3d.triggered.connect(self._importNasaPlot3D)
        self._ui.actionCloseProject.triggered.connect(self._closeProjectActionHandler)
        self._ui.actionExit.triggered.connect(self._exitActionHandler)

        self._ui.actionMeshInfo.triggered.connect(self._openMeshInfoDialog)
        self._ui.actionMeshScale.triggered.connect(self._openMeshScaleDialog)
        self._ui.actionMeshTranslate.triggered.connect(self._openMeshTranslateDialog)
        self._ui.actionMeshRotate.triggered.connect(self._openMeshRotateDialog)
        self._ui.menuMesh.aboutToShow.connect(self._updateMeshTransformActions)

        self._ui.actionParallelEnvironment.triggered.connect(self._openParallelEnvironmentDialog)

        self._setupThemeMenu()
        self._ui.actionSolverEnvironment.triggered.connect(self._openSolverEnvironmentDialog)
        # LOOK-04: 3D view quality (anti-aliasing, transparency, graphics processor).
        self._ui.actionViewportQuality = QAction(self.tr('3D view quality...'), self)
        self._ui.actionViewportQuality.setObjectName('actionViewportQuality')
        self._ui.actionViewportQuality.triggered.connect(self._openViewportQualityDialog)
        self._ui.menuSetting.insertAction(self._ui.actionSolverEnvironment, self._ui.actionViewportQuality)
        self._ui.actionTerminal.triggered.connect(self._actionTerminalTriggered)

        self._ui.actionAbout.triggered.connect(self._showAboutDialog)
        self._ui.actionTutorials.triggered.connect(self._openTutorials)
        self._ui.actionPrivacySettings.triggered.connect(self._openPrivacySettings)
        self._ui.actionCapabilityMatrix.triggered.connect(self._showCapabilityMatrix)

        # v13 Readiness
        self._ui.actionV13Readiness.triggered.connect(self._openV13ReadinessDialog)

        # Case Tools
        self._ui.actionCheckMesh.triggered.connect(self._runCheckMesh)
        self._ui.actionCleanTimeDirs.triggered.connect(self._cleanTimeDirs)
        self._ui.actionCleanPostProcessing.triggered.connect(self._cleanPostProcessing)
        self._ui.actionCreateFoamFile.triggered.connect(self._createFoamFile)
        self._ui.actionOpenCaseFolder.triggered.connect(self._openCaseFolder)
        self._ui.actionValidateCase.triggered.connect(self._validateCase)
        self._ui.actionDictPreview.triggered.connect(self._openDictPreview)

        self._navigatorView.currentMenuChanged.connect(self._changeForm)
        self._navigatorView.resultObjectSelected.connect(
            self._resultObjectSelected)
        self._navigatorView.resultObjectActivated.connect(
            self._resultObjectActivated)
        self._navigatorView.resultVisibilityChanged.connect(
            self._resultVisibilityChanged)
        self._navigatorView.resultContextRequested.connect(
            self._resultContextRequested)

        self._project.projectOpened.connect(self._projectOpened)
        self._project.projectClosed.connect(self._projectClosed)
        self._project.solverStatusChanged.connect(self._solverStatusChanged)

        self._caseManager.caseLoaded.connect(self._caseLoaded)

        GraphicsDB().reportAdded.asyncConnect(self._reportAdded)
        GraphicsDB().reportUpdated.asyncConnect(self._reportUpdated)
        GraphicsDB().removingReport.asyncConnect(self._reportRemoving)


    def _queueFieldNotice(self, message):
        """Sink for foamflow.openfoam.boundary_conditions field notices.

        Called from case generation, which may not be on the GUI thread, so the
        dialog is deferred onto the event loop and several notices from one
        generation collapse into a single message box."""
        self._fieldNotices.append(message)
        QTimer.singleShot(0, self._showFieldNotices)

    def _showFieldNotices(self):
        if not self._fieldNotices:
            return
        messages, self._fieldNotices = self._fieldNotices, []
        QMessageBox.warning(
            self,
            self.tr('Initial Field Could Not Be Read'),
            '\n\n'.join(messages))

    def _disconnectSignalsSlots(self):
        boundaryConditionNotices.setFieldNoticeSink(None)
        self._project.projectOpened.disconnect(self._projectOpened)
        self._project.projectClosed.disconnect(self._projectClosed)
        self._project.solverStatusChanged.disconnect(self._solverStatusChanged)

        self._caseManager.caseLoaded.disconnect(self._caseLoaded)

        GraphicsDB().reportAdded.disconnect(self._reportAdded)
        GraphicsDB().reportUpdated.disconnect(self._reportUpdated)
        GraphicsDB().removingReport.disconnect(self._reportRemoving)

    @qasync.asyncSlot()
    async def _save(self):
        if getattr(self._project, 'isTempProject', False):
            # A1 P3: a temp project lives in the system temp folder; Save asks
            # where to keep it instead of writing there quietly.
            return await self._saveProjectAsAction()
        saved = await self._saveCurrentPage() and await self._saveProject()
        return saved  # STB-02: False when the page or the project write failed

    @qasync.asyncSlot()
    async def _saveAs(self):
        await AsyncMessageBox().information(
            self, self.tr('Save as a new project'),
            self.tr('Only configuration and mesh are saved. (Calculation results are not copied)'))

        self._dialog = NewProjectDialog(self, self.tr('Save as new project'),
                                        Path(AppSettings.getRecentLocation()).resolve(), flowAppProperties.projectSuffix)
        self._dialog.pathSelected.connect(self._saveAsDirectorySelected)
        self._dialog.open()

    async def _saveCurrentPage(self):
        currentPage = self._contentView.currentPage()
        if currentPage is not None:
            save = getattr(currentPage, 'save', None)
            if save is None:
                logger.warning(
                    'Ignoring save request for non-ContentPage widget %s',
                    type(currentPage).__name__)
                return True
            return await save()

        return True

    def resultsDockVisible(self) -> bool:
        host = self.outputHost()
        if host is not None and not self._shell.isClassic():
            return not host.isMinimised()
        return self._dockView.outputVisible()

    def setResultsDockVisible(self, visible: bool) -> bool:
        """Show/hide the sibling output tabs in Region C; outside Classic
        this is the output area's minimise / restore (CON)."""
        host = self.outputHost()
        if host is not None and not self._shell.isClassic():
            host.restore() if visible else host.minimise()
            return not host.isMinimised()
        return self._dockView.setOutputVisible(bool(visible))

    def toggleResultsDock(self) -> bool:
        return self.setResultsDockVisible(not self.resultsDockVisible())

    def _importOpenFOAMMesh(self):
        self._dialog = QFileDialog(self, self.tr('Select Mesh Directory'), AppSettings.getRecentMeshDirectory())
        self._dialog.setFileMode(QFileDialog.FileMode.Directory)
        self._dialog.fileSelected.connect(self._openFOAMMeshSelected)
        # On Windows, finishing a dialog opened with the open method does not redraw the menu bar. Force repaint.
        self._dialog.finished.connect(self._ui.menubar.repaint)
        self._dialog.open()

    @qasync.asyncSlot()
    async def _importMultiplePolyMesh(self):
        if not await self._checkMultiRegionAvailability():
            return

        self._dialog = PolyMeshesDialog(self)
        self._dialog.accepted.connect(self._polyMeshesSelected)
        # On Windows, finishing a dialog opened with the open method does not redraw the menu bar. Force repaint.
        self._dialog.finished.connect(self._ui.menubar.repaint)
        self._dialog.open()

    def _importFluentMesh(self):
        self._openMeshSelectionDialog(MeshType.FLUENT, self.tr('Fluent (*.cas *.msh)'))

    def _importStarCcmPlus(self):
        if hasUtility(MeshManager.convertUtility(MeshType.STAR_CCM)):
            self._openMeshSelectionDialog(MeshType.STAR_CCM, self.tr('StarCCM+ (*.ccm)'))
        else:
            QMessageBox.information(
                self, self.tr('Mesh Convert'),
                self.tr('Converter not found.<br>'
                        'Install <a href="{0}">ccmToFoam</a> to convert StarCCM+ Mesh.'
                        '(Linux only)</a>').format(CCM_TO_FOAM_URL))

    def _importGmsh(self):
        self._openMeshSelectionDialog(MeshType.GMSH, self.tr('Gmsh (*.msh)'))

    def _importIdeas(self):
        self._openMeshSelectionDialog(MeshType.IDEAS, self.tr('Ideas (*.unv)'))

    def _importNasaPlot3D(self):
        # A5-03: plot3dToFoam reads Plot3D grid files, not I-DEAS (*.unv).
        self._openMeshSelectionDialog(MeshType.NAMS_PLOT3D, self.tr('Plot3d (*.p3d *.xyz *.x *.g *.grd)'))

    @qasync.asyncSlot()
    async def _closeProjectActionHandler(self):
        await self._asyncClose(CloseType.CLOSE_PROJECT)

    @qasync.asyncSlot()
    async def _exitActionHandler(self):
        await self._asyncClose(CloseType.EXIT_APP)

    @qasync.asyncSlot()
    async def _newProject(self):
        if (request := await self._askNewProject()) is None:
            return   # LF: a cancelled wizard leaves the open project exactly as it was
        app.pending_new_project, app.pending_project_path = request, None
        await self._closeForNewProject(request)

    @qasync.asyncSlot()
    async def _openProject(self):
        async def selectProjectDirectory():
            directory = await self._selectProjectDirectory()
            if not directory:
                return False

            projectPath = self._resolveProjectDirectory(Path(directory))
            if projectPath is None:
                QMessageBox.warning(
                    self,
                    self.tr('Project Open Error'),
                    self.tr('Select a FoamFlow project folder containing local.cfg and configuration.h5.'))
                return False

            if (problem := projectPathError(projectPath)) is not None:  # STB-20
                QMessageBox.warning(self, self.tr('Project Open Error'), problem)
                return False

            # STB-03: ask before the current project is closed, so Cancel
            # keeps it open.
            if not await offerRestore(self, projectPath):
                return False

            app.pending_project_path = projectPath
            app.pending_new_project = False
            return True

        if not await self._asyncClose(CloseType.CLOSE_PROJECT, selectProjectDirectory):
            app.clearPendingProjectAction()

    @qasync.asyncSlot()
    async def _openRecentProject(self, directory):
        """LOOK-16: File > Open Recent. Same checks as Open, without the folder dialog."""
        async def selectRecent():
            projectPath = self._resolveProjectDirectory(Path(directory))
            if projectPath is None:
                QMessageBox.warning(
                    self,
                    self.tr('Project Open Error'),
                    self.tr('Select a FoamFlow project folder containing local.cfg and configuration.h5.'))
                return False

            if (problem := projectPathError(projectPath)) is not None:  # STB-20
                QMessageBox.warning(self, self.tr('Project Open Error'), problem)
                return False

            if not await offerRestore(self, projectPath):
                return False

            app.pending_project_path = projectPath
            app.pending_new_project = False
            return True

        if not await self._asyncClose(CloseType.CLOSE_PROJECT, selectRecent):
            app.clearPendingProjectAction()

    async def _selectProjectDirectory(self):
        """Return a project directory without nesting a native Qt event loop.

        ``QFileDialog.getExistingDirectory`` is modal and runs its own event
        loop. Calling it from a qasync slot can re-enter asyncio callbacks on
        Windows, leaving background tasks pending or raising ``Cannot enter
        into task``. This non-blocking dialog keeps Qt and asyncio on the same
        event-loop turn.
        """
        dialog = QFileDialog(
            self,
            self.tr('Open FoamFlow Project'),
            AppSettings.getRecentLocation(),
        )
        dialog.setFileMode(QFileDialog.FileMode.Directory)
        dialog.setOption(QFileDialog.Option.ShowDirsOnly, True)
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptOpen)
        self._dialog = dialog

        loop = asyncio.get_running_loop()
        selected = loop.create_future()

        def finished(result):
            if selected.done():
                return
            files = dialog.selectedFiles() if result == QDialog.Accepted else []
            selected.set_result(files[0] if files else '')

        dialog.finished.connect(finished)
        dialog.open()
        try:
            return await selected
        finally:
            try:
                dialog.finished.disconnect(finished)
            except (RuntimeError, TypeError):
                pass

    def _resolveProjectDirectory(self, directory: Path):
        return resolveProjectDirectory(directory)

    def _tempProjectHasWorkToSave(self):
        try:
            if coredb.loaded() and coredb.CoreDB().hasMesh():
                return True
        except Exception:
            logger.debug('Unable to inspect temp project CoreDB mesh state', exc_info=True)

        facade = WorkflowAPIFacade.instance()
        return facade.has_poly_mesh() or facade.has_calculation_results()

    async def _asyncCloseSteps(self, closeType=CloseType.EXIT_APP, beforeClose=None):
        if not await self._saveCurrentPage():
            self._closeState = CloseState.NONE
            return False

        # Handle unsaved temp projects
        if self._project.isTempProject:
            # A1-03: settings edited without a mesh are work to save too.
            if not self._project.isModified and not self._tempProjectHasWorkToSave():
                self._cleanupTempOnClose = True
            else:
                reply = await _closeQuestion(self)(
                    self,
                    self.tr('Unsaved Project'),
                    self.tr('This project has not been saved. What would you like to do?'),
                    QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
                    QMessageBox.Cancel
                )

                if reply == QMessageBox.Cancel:
                    self._closeState = CloseState.NONE
                    return False  # Stay open

                if reply == QMessageBox.Save:
                    saved = await self._saveProjectAs(closing=True)   # A1-06
                    if not saved:
                        self._closeState = CloseState.NONE
                        return False  # Save cancelled - stay open

                if reply == QMessageBox.Discard:
                    # Clean up temp directory after close
                    self._cleanupTempOnClose = True
                else:
                    self._cleanupTempOnClose = False

        elif self._project.isModified:
            confirm = await _closeQuestion(self)(self, self.tr('Save Changed'),
                                                       self.tr('Do you want to save your changes?'),
                                                       QMessageBox.StandardButton.Ok
                                                       | QMessageBox.StandardButton.Cancel
                                                       | QMessageBox.StandardButton.Discard)
            if confirm == QMessageBox.StandardButton.Ok:
                await self._saveOrKeepOpen()
            elif confirm == QMessageBox.StandardButton.Cancel:
                self._closeState = CloseState.NONE
                return False

        if beforeClose is not None:
            beforeCloseResult = beforeClose()
            if inspect.isawaitable(beforeCloseResult):
                beforeCloseResult = await beforeCloseResult
            if not beforeCloseResult:
                if hasattr(self, '_cleanupTempOnClose'):
                    self._cleanupTempOnClose = False
                self._closeState = CloseState.NONE
                return False

        # STB-04: a clean close (saved, or changes discarded); the recovery
        # copy goes, and no further copy is written before the project closes.
        autosave = getattr(self, '_autosave', None)
        if autosave is not None:
            autosave.discard(self._project)

        # Clean up temp directory if discarding
        temp_path = None
        if hasattr(self, '_cleanupTempOnClose') and self._cleanupTempOnClose:
            temp_path = self._project.path  # save before close
            self._cleanupTempOnClose = False

        if closeType == CloseType.CLOSE_PROJECT:
            # Switch projects in place: keep this window (and its connection to
            # the Project singleton) alive while the project is swapped, so the
            # GUI never disappears. The reopen itself happens in Baram._restart;
            # _projectOpened then reloads this window and hides the overlay.
            #
            # The old temp dir (if any) can only be removed after its lock is
            # released by the in-place close, which happens during the reopen,
            # so defer the removal to Baram.
            app.pending_cleanup_temp_path = temp_path
            self.showLoadingOverlay()
            self._resetForReload()
            self._closeState = CloseState.NONE
            app.restart()
            return True

        # EXIT_APP: tear the window and project down for real.
        logging.getLogger().removeHandler(self._handler)
        self._handler.close()

        # V-04: a maximised window keeps its normal rect and remembers the state
        maximized = self.isMaximized()
        _windowLayoutSetFF0462({'geometry': _rectFF0462(self.normalGeometry() if maximized else self.geometry())})
        _windowLayoutSetFF0462({'maximized': maximized})  # FF-0462: app_settings.main_window_layout.set

        self._disconnectSignalsSlots()

        self._caseManager.clear()
        await Project.close()

        # Remove temp directory after project is closed; A1-01: only a folder
        # that provably is a temp project folder.
        if temp_path:
            try:
                removeTempProjectFolder(temp_path)
            except Exception:
                logger.exception('Failed to remove temp project directory: %s', temp_path)

        # 5.3.1: LayoutState first, then QtAds' own state as a Classic one so
        # region_c_dock_state_v2 stays readable by older builds.
        self._shell.close()
        if not self._shell.isClassic():
            self._dockView.placeOutput('classic', 'bottom', {})
        else:
            try:
                _windowLayoutSetFF0462({'shell_splitter_sizes': list(self._ui.splitter.sizes())}, quiet=True)
            except Exception:
                logger.debug('Could not persist shell splitter sizes', exc_info=True)
        self._dockView.close()

        self._closeState = CloseState.CLOSING

        app.quit()

        return True

    def _updateMeshTransformActions(self):
        """Scale, Translate and Rotate need a loaded mesh: they are offered only then."""
        loaded = bool(coredb.CoreDB().getRegions())
        for action in (self._ui.actionMeshScale, self._ui.actionMeshTranslate, self._ui.actionMeshRotate):
            action.setEnabled(loaded)

    def _openMeshInfoDialog(self):
        self._dialog = MeshInfoDialog(self)
        self._dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
        self._dialog.show()  # Call "show()" for "ApplicationModal"

    def _openMeshScaleDialog(self):
        self._dialog = MeshScaleDialog(self)
        self._dialog.accepted.connect(self._scaleMesh)
        self._dialog.open()

    def _openMeshTranslateDialog(self):
        self._dialog = MeshTranslateDialog(self)
        self._dialog.accepted.connect(self._translateMesh)
        self._dialog.open()

    def _openMeshRotateDialog(self):
        self._dialog = MeshRotateDialog(self)
        self._dialog.accepted.connect(self._rotateMesh)
        self._dialog.open()

    def _openParallelEnvironmentDialog(self):
        """Open V1 local execution settings from a menu QAction.

        This slot is intentionally synchronous: QAction.triggered is a regular
        Qt signal and the dialog construction itself performs no async work.
        The former async wrapper could consume the menu activation without
        ever presenting the non-blocking dialog on some qasync/Qt builds.
        """
        self._dialog = ParallelEnvironmentDialog(self, parallel.getEnvironment(), parallel.getDecomposition())
        self._dialog.accepted.connect(self._updateParallelEnvironment)
        self._dialog.show()
        self._dialog.raise_()
        self._dialog.activateWindow()

    @qasync.asyncSlot()
    async def _scaleMesh(self):
        from foamflow.commands.mesh import rules as mt  # AJ MT P0-01; S5-4: the mesh family's rules
        try:
            transformation = mt.transformation('scale', self._dialog.values())
        except mt.TransformInputError as ex:
            await AsyncMessageBox().information(self, self.tr('Mesh Scaling'), str(ex))
            return
        if not await self._confirmToReplaceMesh(self.tr('Mesh Scaling'), self._transformConfirmText()):
            return

        progressDialog = ProgressDialog(self, self.tr('Mesh Scaling'), cancelable=True, autoCloseOnCancel=False)
        progressDialog.open()

        try:
            progressDialog.setLabelText(self.tr('Scaling the mesh.'))
            # The results are removed only after transformPoints succeeded; a failure or a
            # cancel puts the original points back and keeps the fields and monitor history.
            outcome = await mt.apply_transform(transformation, self._caseManager.deleteCalculationResults,
                                             progress=progressDialog)
            if not outcome.ok:
                failed = '' if outcome.cancelled else self.tr('Mesh scaling failed.') + '\n'
                progressDialog.finish(failed + outcome.message)
                return
            await asyncio.sleep(0.1)  # give Qt time to set up its timer / event loop

            loader = PolyMeshLoader()
            loader.progress.connect(progressDialog.setLabelText)
            await loader.loadVtk()

            progressDialog.finish(self.tr('Mesh scaling is complete') + self._storedPointsNote())
        except Exception as ex:
            logger.info(ex, exc_info=True)
            progressDialog.finish(self.tr('Error occurred:\n' + str(ex)))

    @qasync.asyncSlot()
    async def _translateMesh(self):
        from foamflow.commands.mesh import rules as mt  # AJ MT P0-01; S5-4: the mesh family's rules
        try:
            transformation = mt.transformation('translate', self._dialog.values())
        except mt.TransformInputError as ex:
            await AsyncMessageBox().information(self, self.tr('Mesh Translation'), str(ex))
            return
        if not await self._confirmToReplaceMesh(self.tr('Mesh Translation'), self._transformConfirmText()):
            return

        progressDialog = ProgressDialog(self, self.tr('Mesh Translation'), cancelable=True, autoCloseOnCancel=False)
        progressDialog.open()

        try:
            progressDialog.setLabelText(self.tr('Translating the mesh.'))
            # The results are removed only after transformPoints succeeded; a failure or a
            # cancel puts the original points back and keeps the fields and monitor history.
            outcome = await mt.apply_transform(transformation, self._caseManager.deleteCalculationResults,
                                             progress=progressDialog)
            if not outcome.ok:
                failed = '' if outcome.cancelled else self.tr('Mesh translation failed.') + '\n'
                progressDialog.finish(failed + outcome.message)
                return
            await asyncio.sleep(0.1)  # give Qt time to set up its timer / event loop

            loader = PolyMeshLoader()
            loader.progress.connect(progressDialog.setLabelText)
            await loader.loadVtk()

            progressDialog.finish(self.tr('Mesh translation is complete') + self._storedPointsNote())
        except Exception as ex:
            logger.info(ex, exc_info=True)
            progressDialog.finish(self.tr('Error occurred:\n' + str(ex)))

    @qasync.asyncSlot()
    async def _rotateMesh(self):
        from foamflow.commands.mesh import rules as mt  # AJ MT P0-01; S5-4: the mesh family's rules
        try:
            transformation = mt.transformation('rotate', self._dialog.values())
        except mt.TransformInputError as ex:
            await AsyncMessageBox().information(self, self.tr('Mesh Rotation'), str(ex))
            return
        if not await self._confirmToReplaceMesh(self.tr('Mesh Rotation'), self._transformConfirmText()):
            return

        progressDialog = ProgressDialog(self, self.tr('Mesh Rotation'), cancelable=True, autoCloseOnCancel=False)
        progressDialog.open()

        try:
            progressDialog.setLabelText(self.tr('Rotating the mesh.'))
            # The results are removed only after transformPoints succeeded; a failure or a
            # cancel puts the original points back and keeps the fields and monitor history.
            outcome = await mt.apply_transform(transformation, self._caseManager.deleteCalculationResults,
                                             progress=progressDialog)
            if not outcome.ok:
                failed = '' if outcome.cancelled else self.tr('Mesh rotation failed.') + '\n'
                progressDialog.finish(failed + outcome.message)
                return
            await asyncio.sleep(0.1)  # give Qt time to set up its timer / event loop

            loader = PolyMeshLoader()
            loader.progress.connect(progressDialog.setLabelText)
            await loader.loadVtk()

            progressDialog.finish(self.tr('Mesh rotation is complete') + self._storedPointsNote())
        except Exception as ex:
            logger.info(ex, exc_info=True)
            progressDialog.finish(self.tr('Error occurred:\n' + str(ex)))

    @qasync.asyncSlot()
    async def _updateParallelEnvironment(self):
        """Apply the Parallel Environment dialog.

        LWB-131: before Generate there are no initial fields to decompose, and
        decomposePar failed, rolled the settings back and left decomposeParDict
        behind. The settings are now kept and the solver launch prepares the
        workspace (case_manager refreshes when needs_refresh()); a failed Apply
        logs its reason and restores decomposeParDict.

        S5-6 part B3: the apply is the rule of the family ``parallel``
        (``foamflow/commands/parallel/rules.apply``), which the operation
        parallel.environment.set runs too; the window shows its progress and
        its outcome.
        """
        from foamflow.commands.parallel import rules as parallelRules
        environment = self._dialog.environment()
        decomposition = self._dialog.decomposition()

        progressDialog = ProgressDialog(self._dialog, self.tr('Case Redistribution'))
        progressDialog.open()
        outcome = await parallelRules.apply(environment, decomposition,
                                            label=lambda text: progressDialog.setLabelText(self.tr(text)))
        if outcome['kind'] == 'applied_not_generated':
            progressDialog.finish(self.tr(
                'Local execution settings were applied. The case has not been generated yet, '
                'so it will be decomposed when the calculation starts.'))
        elif outcome['kind'] == 'applied':
            progressDialog.finish(self.tr('Local execution settings were applied.'))
        else:
            progressDialog.finish(self.tr('Local execution settings were not applied:')
                                  + '\n' + outcome['error'])

    # The apply's case-folder helpers are the rule's (S5-6 part B3); the names stay for their callers.
    from foamflow.commands.parallel import rules as _parallelRules  # noqa: E402
    _caseFieldsGenerated = staticmethod(_parallelRules.caseFieldsGenerated)
    _snapshotDecomposeParDicts = staticmethod(_parallelRules.snapshotDecomposeParDicts)
    _restoreDecomposeParDicts = staticmethod(_parallelRules.restoreDecomposeParDicts)
    del _parallelRules

    def _openSolverEnvironmentDialog(self):
        self._dialog = SettingsSolverEnvironmentDialog(self)
        self._dialog.open()

    def _openViewportQualityDialog(self):
        self._dialog = ViewportQualityDialog(self)
        self._dialog.open()

    @qasync.asyncSlot()
    async def _saveAsDirectorySelected(self, path):
        if await self._saveCurrentPage():
            progressDialog = ProgressDialog(self, self.tr('Save As'))
            progressDialog.open()

            progressDialog.setLabelText(self.tr('Saving project'))

            if not await self._writeProjectAs(path, progressDialog):  # STB-02
                return self._copySaved(False)
            recordOpenedProject(path)   # LOOK-16
            progressDialog.close()
            return self._copySaved(True)
        return self._copySaved(False)

    def _openMeshSelectionDialog(self, meshType, fileFilter=None):
        self._dialog = QFileDialog(self, self.tr('Select Mesh Directory'),
                                   AppSettings.getRecentMeshDirectory(), fileFilter)
        self._dialog.fileSelected.connect(lambda file: self._meshFileSelected(file, meshType))
        # On Windows, finishing a dialog opened with the open method does not redraw the menu bar. Force repaint.
        self._dialog.finished.connect(self._ui.menubar.repaint)
        self._dialog.open()

    def _openPrivacySettings(self):
        Analytics().editConsent(parent=self)

    # ── v13 Readiness & Capability Matrix ──

    def _openV13ReadinessDialog(self):
        self._dialog = V13ReadinessDialog(self)
        self._dialog.open()

    def _showCapabilityMatrix(self):
        self._dialog = CapabilityMatrixDialog(self)
        self._dialog.open()

    @qasync.asyncSlot()
    async def _changeForm(self, currentMenu, previousMenu=-1):
        if previousMenu > -1:
            previousPage = self._menuPages[previousMenu]
            if previousPage.widget and previousPage.widget == self._contentView.currentPage():
                if not await previousPage.widget.save() or not previousPage.widget.checkToQuit():
                    QTimer.singleShot(0, lambda: self._navigatorView.setCurrentMenu(previousMenu))
                    return

        self._loadForm(currentMenu)

    def _loadForm(self, currentMenu):
        page = self._menuPages[currentMenu]
        if not page.isCreated():
            page.createPage(self._ui.formView)
            self._contentView.addPage(page)

        category = self._resultsMenuCategories.get(currentMenu)
        if category is not None and hasattr(page.widget, 'setActiveCategory'):
            page.widget.setActiveCategory(category)

        self._contentView.changePane(page)
        try:
            self._shell.onPageChanged(MenuItem(currentMenu))
        except ValueError:
            pass

    def _resultsController(self, category=None):
        """Return the shared Results controller without routing an object row
        through the MenuItem/page-change signal path."""
        page = self._visualResultsPage
        if not page.isCreated():
            page.createPage(self._ui.formView)
            self._contentView.addPage(page)
        if category is not None:
            page.widget.setActiveCategory(category)
        self._contentView.changePane(page)
        return page.widget

    def _resultObjectSelected(self, ref):
        controller = self._resultsController(ref.category)
        controller.selectOutlineRef(ref)

    def _resultObjectActivated(self, ref):
        controller = self._resultsController(ref.category)
        controller.activateOutlineRef(ref)

    def _resultVisibilityChanged(self, ref, visible):
        controller = self._resultsController(ref.category)
        controller.visibilityOutlineRef(ref, visible)

    def _resultContextRequested(self, ref, globalPos):
        if ref is None or isinstance(ref, str):
            return
        controller = self._resultsController(ref.category)
        controller.contextOutlineRef(ref, globalPos)

    def _showAboutDialog(self):
        self._dialog = AboutDialog(self)
        self._dialog.open()

    def _openTutorials(self):
        # Tutorial link disabled until FoamFlow documentation is available
        pass

    def meshUpdated(self):
        if RegionDB.isMultiRegion():
            with coredb.CoreDB() as db:
                ModelManager.energyModelOn(db)

        # Opening/rebuilding an already-saved project must not rewrite its
        # original config; that auto-save is what silently mutated originals on
        # open. Persist only when not suppressed (i.e. explicit mesh import, or a
        # temp/new project where there is no original to protect).
        if not getattr(self, '_suppressOriginalWrite', False):
            self._project.saveInBackground()  # WB3: save worker writes; a failure shows a notice, project stays modified
        # self._ui.menuMesh.setEnabled(True)
        # self._ui.menuParallel.setEnabled(True)
        self._navigatorView.updateEnabled()
        self._shell.refreshOutline()

        targets = [
            MenuItem.MENU_SETUP_MODELS.value,
            MenuItem.MENU_SETUP_CELL_ZONE_CONDITIONS.value,
            MenuItem.MENU_SETUP_BOUNDARY_CONDITIONS.value,
            MenuItem.MENU_SETUP_MULTI_REGION_COUPLING.value,
            MenuItem.MENU_SETUP_DYNAMIC_MESH.value,
            MenuItem.MENU_SOLUTION_NUMERICAL_CONDITIONS.value,
            MenuItem.MENU_SOLUTION_MONITORS.value,
            MenuItem.MENU_SOLUTION_INITIALIZATION.value,
        ]

        for page in [self._menuPages[menu] for menu in targets]:
            if page.isCreated():
                self._contentView.removePage(page)
                page.removePage()

        currentMenu = self._navigatorView.currentMenu()
        if currentMenu in targets:
            self._loadForm(currentMenu)

    @qasync.asyncSlot()
    async def _solverStatusChanged(self, status, name, liveStatusChanged=False):
        batchRunning = WorkflowAPIFacade.instance().is_batch_running()
        solverRunning = status == SolverStatus.RUNNING or batchRunning

        self._ui.actionNewProject.setDisabled(batchRunning)
        self._ui.actionOpenProject.setDisabled(batchRunning)
        self._ui.actionSaveAs.setDisabled(solverRunning)
        self._ui.menuLoadMesh.setDisabled(solverRunning)
        self._ui.menuMesh.setDisabled(solverRunning)
        self._ui.menuParallel.setDisabled(solverRunning)
        self._ui.actionCloseProject.setDisabled(batchRunning)

        self._navigatorView.updateEnabled()
        self._shell.refreshOutline()
        self._shell.onSolverStatus(SolverStatus.RUNNING if batchRunning else status)
        if status == SolverStatus.ENDED and liveStatusChanged:
            await AsyncMessageBox().information(self, self.tr('Calculation Terminated'),
                                                self.tr('Calculation is terminated.'))

    @qasync.asyncSlot()
    async def _projectOpened(self):
        if not self._project.isTempProject:
            recordOpenedProject(self._project.path)   # LOOK-16
        self._setTerminalCaseAvailable(True)
        self._autosave.start(self._project)   # STB-04
        # The project may have changed location (in-place switch); re-point the
        # rotating file log at the now-current project before anything logs.
        self._swapLogHandler()

        self._caseManager.load(LiveCase())

        # An already-saved (non-temp) project must NOT have its original
        # configuration.h5 rewritten just by being opened. Loading, migrating and
        # any mesh rebuild stay in-memory; they are persisted only on an explicit
        # Save. (Temp/new/recovery projects still persist — there is no original
        # to protect, and recovery needs to write its fresh config.)
        self._suppressOriginalWrite = not self._project.isTempProject

        if self._caseManager.isRunning():
            targetMenu = MenuItem.MENU_SOLUTION_RUN.value
            self._navigatorView.setCurrentMenu(targetMenu)
            self.showResiduals()
        else:
            targetMenu = MenuItem.MENU_SETUP_GENERAL.value
            self._navigatorView.setCurrentMenu(targetMenu)
            self.focusMeshTab()

        # 5.3.1: docks re-created by the load land in the active arrangement.
        if not self._shell.isClassic():
            self._shell.apply(self._shell.state())

        # During an in-place project switch _resetForReload removes every
        # project-backed page. If the new project's target menu is the same as
        # the old selection, QTreeWidget does not emit currentItemChanged and
        # the content view would remain on its empty placeholder ("TextLabel").
        # Loading explicitly is safe when the signal did fire too: MenuPage
        # creation is idempotent and ContentView simply selects the same page.
        self._loadForm(targetMenu)

        # Bug A safety net: once the window is shown and real frame metrics exist,
        # guarantee it sits fully on its screen.
        QTimer.singleShot(0, self._ensureOnScreen)

        import os
        if os.environ.get('FOAMFLOW_PAGE_AUDIT'):
            QTimer.singleShot(1500, self._auditPages)

        progressDialog = ProgressDialog(self, self.tr('Case Loading'), cancelable=True)
        progressDialog.showCancelButton()
        progressDialog.open()

        # Wrap the whole load so any failure closes the dialog and surfaces an
        # error, instead of stranding the "Case Loading" dialog (which looks like
        # a hang) when a step raises before the first progress update.
        try:
            CacheManager.load()

            db = coredb.CoreDB()
            if db.hasMesh():
                # Workaround to give some time for QT to set up timer or event loop.
                # This workaround is not necessary on Windows because BARAM for Windows
                #     uses custom-built VTK that is compiled with VTK_ALLOWTHREADS
                await asyncio.sleep(0.1)

                async with OpenFOAMReader() as reader:
                    await reader.setupReader()

                ScaffoldsDB().load()
                # FF-1114b: read once at open, boundary first (PolyMeshLoader.loadAtOpen).
                loader = PolyMeshLoader()
                loader.progress.connect(progressDialog.setLabelText)
                await loader.loadAtOpen(GraphicsDB().load,
                                        lambda coro: self._runCancelableLoad(progressDialog, coro))

            elif WorkflowAPIFacade.instance().has_poly_mesh():
                # polyMesh exists but no CoreDB data yet — load mesh and save DB

                # Workaround to give some time for QT to set up timer or event loop.
                # This workaround is not necessary on Windows because BARAM for Windows
                #     uses custom-built VTK that is compiled with VTK_ALLOWTHREADS
                await asyncio.sleep(0.1)

                loader = PolyMeshLoader()
                loader.progress.connect(progressDialog.setLabelText)
                # loadMesh rebuilds the CoreDB topology (clearMonitors, RegionService,
                # etc.), so it must run inside a transaction. Only persist if it
                # actually completed — a cancelled or failed load must not be saved.
                if await self._runCancelableLoad(progressDialog, loader, transactional=True):  # FF-0462: loader
                    # Persist the rebuilt mesh only for temp/new/recovery projects;
                    # never write an already-saved project's original on open.
                    if not self._suppressOriginalWrite:
                        await self._saveRebuiltMesh()   # LF: the atomic save, not an in-place write

            if not progressDialog.isCanceled():
                progressDialog.setLabelText(self.tr('Building Graphics Reports'))
        except Exception as ex:
            logger.exception('Case loading failed during project open')
            await AsyncMessageBox().warning(
                self, self.tr('Case Loading Error'),
                self.tr('Failed to load the case:\n' + str(ex)))
        finally:
            self._suppressOriginalWrite = False
            self._navigatorView.updateEnabled()
            self._shell.refreshOutline()
            progressDialog.close()
            # The new project is loaded — reveal the window again.
            self.hideLoadingOverlay()

    # Last-resort watchdog: a typical mesh load is well under a second, so if a
    # load is still running after this long something is wedged. Abort it rather
    # than letting the GUI hang indefinitely. The user can also Cancel sooner.
    MESH_LOAD_TIMEOUT_SECONDS = 180

    async def _runCancelableLoad(self, progressDialog, coro, transactional=False) -> bool:
        """Await a mesh-load coroutine while letting the user cancel it.

        Runs the coroutine as a task so the Cancel button can request its
        cancellation. Returns True only if the load completed; False if the user
        cancelled, it timed out, or it raised. Never lets the load wedge the app.

        When ``transactional`` is set, the load runs inside a CoreDB transaction
        (required by loadMesh's DB writes); a cancel, timeout or failure rolls it
        back so the project is never left with a half-built mesh.
        """
        task = asyncio.ensure_future(coro)
        progressDialog.cancelClicked.connect(task.cancel)
        try:
            if transactional:
                with coredb.CoreDB():
                    await asyncio.wait_for(task, timeout := self._meshLoadTimeoutSeconds())
            else:
                await asyncio.wait_for(task, timeout := self._meshLoadTimeoutSeconds())
            return True
        except asyncio.TimeoutError:
            logger.error('Case loading timed out after %ss; aborting to avoid a hang',
                         timeout)
            progressDialog.finish(self.tr('Mesh loading took too long and was aborted.'))
            return False
        except asyncio.CancelledError:
            logger.info('Case loading cancelled by user')
            return False
        except Exception as ex:
            logger.exception('Case loading failed')
            progressDialog.finish(self.tr('Error occurred:\n' + str(ex)))
            return False
        finally:
            try:
                progressDialog.cancelClicked.disconnect(task.cancel)
            except (RuntimeError, TypeError):
                pass

    @qasync.asyncSlot()
    async def _caseLoaded(self, name=None):
        self._updateWindowTitle(name)
        self._refreshSolverEnvStatus()

    def _refreshSolverEnvStatus(self):
        # Status-bar v13 indicator. Reflects warm-up state: a hollow dot until the
        # environment is confirmed warm, a filled green dot (with version) once it is.
        mode = AppSettings.getV13ExecMode() if hasattr(AppSettings, 'getV13ExecMode') else 'WSL'
        self.statusBar().clearMessage()
        for child in self.statusBar().findChildren(QLabel):
            self.statusBar().removeWidget(child)
        mode_text = mode.upper() if mode else 'WSL'
        version = self._ofVersion or '13'
        if self._ofWarm:
            text = f'● OpenFOAM v{version} ({mode_text}) — ready'
            tone = 'success'
        else:
            text = f'● OpenFOAM v13 ({mode_text}) — warming…'
            tone = 'warning'
        statusLabel = QLabel(text)
        # The colour comes from base.qss.tmpl (QLabel[tone=...]) so it follows a live theme switch.
        statusLabel.setProperty('tone', tone)
        statusLabel.setStyleSheet('QLabel { padding: 0 8px; }')  # mockup: plain, at the left
        statusLabel.setCursor(Qt.CursorShape.PointingHandCursor)
        statusLabel.setToolTip('Click to open Solver Environment settings')
        statusLabel.mousePressEvent = lambda _: self._openSolverEnvironmentDialog()
        self.statusBar().insertWidget(0, statusLabel)
        self._statusWidgets.install(self.statusBar())

    def _setupEnvironmentWarmup(self):
        warmup = EnvironmentWarmup.instance()
        warmup.warmed.connect(self._onEnvWarmed)
        warmup.warmupFailed.connect(self._onEnvWarmupFailed)
        warmup.banner.connect(self._onEnvBanner)
        warmup.start()

    def _onEnvWarmed(self, version: str):
        self._ofVersion = version
        self._ofWarm = True
        self._refreshSolverEnvStatus()

    def _onEnvWarmupFailed(self, message: str):
        # Non-intrusive: warm-up is an optimization, not a gate. Leave the status
        # showing "warming…"; Run still performs its own readiness checks.
        logger.debug('Environment warm-up failed: %s', message)

    def _onEnvBanner(self, text: str):
        try:
            self.appendConsole(f'── {text}')
        except Exception:
            logger.debug('Unable to append environment banner to console dock', exc_info=True)

    @staticmethod
    def _codeBuildStamp():
        """Newest source mtime under foamflow/view \u2014 proves WHICH code tree is running.

        Shown in the window title so 'the GUI looks the same' can be checked
        against the actual files on disk in one glance.
        """
        import datetime
        from pathlib import Path
        try:
            view_dir = Path(__file__).resolve().parents[1]   # foamflow/view
            newest = max(p.stat().st_mtime for p in view_dir.glob('**/*.py')
                         if '__pycache__' not in p.parts)
            return datetime.datetime.fromtimestamp(newest).strftime('build %Y-%m-%d %H:%M')
        except (ValueError, OSError):
            return 'build unknown'

    def _updateWindowTitle(self, name=None):
        """Update the window title based on project state."""
        app_name = f'{flowAppProperties.fullName} [{self._codeBuildStamp()}]'

        if self._project.isTempProject:
            self.setWindowTitle(f'{app_name} \u2014 Unsaved Project')
        else:
            if name:
                self.setWindowTitle(f'{app_name} \u2014 {name} ({self._project.path})')
            else:
                self.setWindowTitle(f'{app_name} \u2014 {self._project.path}')

    @qasync.asyncSlot()
    async def _saveProjectAsAction(self):
        """File > Save Project As (Ctrl+Shift+S). T3-08: the current page's
        pending edits are applied first, as File > Save does."""
        if not await self._saveCurrentPage():
            return False
        return await self._saveProjectAs()

    async def _awaitDialog(self, dialog, resultOf):
        """A1-10: open *dialog* without a nested event loop and return
        resultOf(accepted) once it closes."""
        self._dialog = dialog
        future = asyncio.get_running_loop().create_future()

        def finished(result):
            if not future.done():
                future.set_result(resultOf(result == QDialog.DialogCode.Accepted))

        dialog.finished.connect(finished)
        dialog.open()
        try:
            return await future
        finally:
            try:
                dialog.finished.disconnect(finished)
            except (RuntimeError, TypeError):
                pass

    async def _askSaveProjectLocation(self) -> str:
        dialog = QFileDialog(self, self.tr('Choose Location for FoamFlow Project'),
                             AppSettings.getRecentLocation() or str(Path.home()))
        dialog.setFileMode(QFileDialog.FileMode.Directory)
        dialog.setOption(QFileDialog.Option.ShowDirsOnly, True)
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptOpen)
        files = await self._awaitDialog(dialog, lambda accepted: dialog.selectedFiles() if accepted else [])
        return files[0] if files else ''

    async def _askProjectName(self) -> str:
        dialog = QInputDialog(self)
        dialog.setWindowTitle(self.tr('Project Name'))
        dialog.setLabelText(self.tr('Enter project name:'))
        dialog.setTextValue('MyProject')
        return await self._awaitDialog(dialog, lambda accepted: dialog.textValue() if accepted else '')

    async def _saveProjectAs(self, closing=False):
        """
        Show Save Project dialog and promote temp/copy project.
        Returns True if save succeeded, False if cancelled or failed.
        *closing*: called from the close steps, which close the project next
        (A1-06: the saved copy is not loaded into the window).
        """
        _flushPendingPageEdits()   # P1-14
        directory = await self._askSaveProjectLocation()

        if not directory:
            return False  # User cancelled

        project_name = await self._askProjectName()

        if not project_name:
            return False  # User cancelled

        # Build project path with .foamflow suffix
        suffix = flowAppProperties.projectSuffix
        project_path = Path(directory) / f'{project_name}{suffix}'

        if (problem := projectPathError(project_path)) is not None:  # STB-20
            await AsyncMessageBox().warning(self, self.tr('Cannot save here'), problem)
            return False

        # T3-01: never inside (or onto) the project being saved.
        if (problem := saveAsTargetError(self._project.path, project_path)) is not None:
            await AsyncMessageBox().warning(self, self.tr('Cannot save here'), problem)
            return False

        # Safety: block overwrite of non-empty existing directories
        if project_path.exists():
            contents = list(project_path.iterdir())
            if contents:
                await AsyncMessageBox().warning(
                    self,
                    self.tr('Directory Not Empty'),
                    self.tr(
                        'The directory "{0}" already exists '
                        'and is not empty.\n\n'
                        'Please choose a different name or location.'
                    ).format(project_path.name)
                )
                return False  # Block overwrite

        # Perform save
        success = await self._project.promoteToSaved(project_path, reload=not closing)

        if success:
            recordOpenedProject(project_path)   # LOOK-16
            self._updateWindowTitle()
            # LOOK-19: a success needs no decision, so no modal box.
            notice.showNotice(self, self.tr('Project saved'), self.tr('Project saved to {0}').format(project_path))
            return True
        else:
            reason = getattr(self._project, 'lastSaveError', None)
            await AsyncMessageBox().critical(
                self,
                self.tr('Save Failed'),
                self.tr('The project could not be saved.\n\n{0}').format(reason) if reason
                else self.tr('Failed to save the project. Check permissions and disk space.')
            )
            return False

    def _setupThemeMenu(self):
        from foamflow.view.theming import Theme, themeManager

        menu = self._ui.menuSetting.addMenu(self.tr('&Theme'))
        self._ui.menuSetting.insertMenu(self._ui.actionSolverEnvironment, menu)
        group = QActionGroup(self)
        group.setExclusive(True)

        configured = themeManager.configured()
        for theme, label in ((Theme.SYSTEM, self.tr('Follow System')),
                             (Theme.LIGHT, self.tr('Light')),
                             (Theme.DARK, self.tr('Dark'))):
            action = QAction(label, self, checkable=True)
            action.setChecked(theme is configured)
            action.triggered.connect(lambda _checked=False, t=theme: themeManager.setTheme(t))
            group.addAction(action)
            menu.addAction(action)

        self._themeMenu = menu

    @qasync.asyncSlot()
    async def _openFOAMMeshSelected(self, directory):
        AppSettings.updateRecentMeshDirectory(str(directory))
        await self._runMeshImport({'format': 'openfoam', 'path': str(directory)}, WindowImportAnswers(self))

    @qasync.asyncSlot()
    async def _polyMeshesSelected(self):
        # The multi-region check ran before the list dialog opened (_importMultiplePolyMesh).
        meshes = [{'name': name, 'path': str(path)} for name, path in self._dialog.data()]
        await self._runMeshImport({'format': 'polymeshes', 'meshes': meshes},
                                  WindowImportAnswers(self, multiRegionChecked=True))

    @qasync.asyncSlot()
    async def _meshFileSelected(self, file, meshType):
        AppSettings.updateRecentMeshDirectory(str(file))
        await self._runMeshImport({'format': meshImporting.format_of(meshType.name), 'path': str(file)},
                                  WindowImportAnswers(self))

    # ---- S5-4 part B: one mesh import path for the menu and for mesh.import.run.
    # ``answers`` stands for the questions the import asks: the window's own boxes
    # and dialogs (WindowImportAnswers) or the values a command gave
    # (mesh_import_host.GivenImportAnswers). Each step returns how it ended:
    # 'imported', 'refused', 'failed', 'cancelled' or 'waiting' (the Fluent
    # regions dialog is open; its OK or Cancel finishes the import).

    async def _runMeshImport(self, request, answers):
        self._meshImportBusy = True
        try:
            fmt = request['format']
            if fmt == 'openfoam':
                return await self._importOpenFOAMFolder(Path(request['path']), answers)
            if fmt == 'polymeshes':
                return await self._importPolyMeshList(
                    [(m['name'], Path(m['path'])) for m in request['meshes']], answers)
            meshType = getattr(MeshType, meshImporting.FORMATS[fmt]['mesh_type'])
            return await self._importMeshFile(Path(request['path']), meshType, answers)
        finally:
            self._meshImportBusy = False

    async def _importOpenFOAMFolder(self, path, answers):
        if len(RegionProperties.loadRegions(path)) > 1 and not await answers.multiRegionAllowed():
            return 'refused'

        if not await answers.confirmAndClear():
            return 'refused'

        meshManager = MeshManager()
        progressDialog = ProgressDialog(self, self.tr('Mesh Importing'))

        try:
            progressDialog.open()

            progressDialog.setLabelText(self.tr('Copying files.'))
            handoffCheck = await meshManager.importMeshFiles(path)
            handoff = handoffCheck.handoff if handoffCheck is not None else None

            # FoamMesh's zero-face coupling patches ARE the coupling; keep them.
            removeVoidBoundaries(WorkflowAPIFacade.caseRoot(),
                                 keep=(lambda r, b, t: handoff.keepsPatch(r, b, t)) if handoff else None)

            progressDialog.close()

            if handoffCheck is not None and handoffCheck.messages:
                if handoffCheck.failures:
                    if not await answers.acceptHandoffFailures('\n\n'.join(handoffCheck.messages)):
                        await self._restoreReplacedCase()
                        return 'refused'
                else:
                    await answers.tell(self.tr('FoamMesh hand-off'), '\n\n'.join(handoffCheck.messages))

            if not await self._loadMesh():
                await self._restoreReplacedCase()
                return answers.failed(self.tr('The mesh did not load.'))
            await self._discardReplacedCase()

            if handoff is not None:
                await answers.handoffImported(handoff)
            return 'imported'
        except Exception as ex:
            await self._restoreReplacedCase()
            progressDialog.finish(self.tr('Mesh import failed:\n' + str(ex)))
            return answers.failed(self.tr('Mesh import failed:\n' + str(ex)))

    async def _importPolyMeshList(self, polyMeshes, answers):
        if not await answers.multiRegionAllowed():
            return 'refused'

        if not await answers.confirmAndClear():
            return 'refused'

        progressDialog = ProgressDialog(self, self.tr('Mesh Importing'))

        try:
            progressDialog.open()

            progressDialog.setLabelText(self.tr('Copying files.'))
            await MeshManager().importPolyMeshes(polyMeshes)

            removeVoidBoundaries(WorkflowAPIFacade.caseRoot())

            progressDialog.close()

            if not await self._loadMesh():
                await self._restoreReplacedCase()
                return answers.failed(self.tr('The mesh did not load.'))
            await self._discardReplacedCase()
            return 'imported'
        except Exception as ex:
            await self._restoreReplacedCase()
            progressDialog.finish(self.tr('Mesh import failed:\n' + str(ex)))
            return answers.failed(self.tr('Mesh import failed:\n' + str(ex)))

    async def _importMeshFile(self, path, meshType, answers):
        if not await answers.confirmAndClear():
            return 'refused'

        meshManager = MeshManager()
        answers.meshManager = meshManager
        progressDialog = ProgressDialog(self, self.tr('Mesh Importing'))

        try:
            progressDialog.open()

            progressDialog.setLabelText(self.tr('Converting the mesh.'))
            progressDialog.cancelClicked.connect(meshManager.cancel)
            progressDialog.showCancelButton()
            if meshType == MeshType.FLUENT:
                if await meshManager.waitCellZonesInfo(path):
                    progressDialog.close()

                    cellZones = CellZonesToRegions().loadCellZones()
                    if len(cellZones) > 1 or 'solid' in cellZones.values():
                        return await answers.fluentRegions(meshManager, cellZones)
                    CellZonesToRegions().setSingleCellZone(next(iter(cellZones))).write()
                    return await self._convertCellZones(meshManager, answers)
                await self._restoreReplacedCase()
                progressDialog.finish(self.tr('Failed to extract cell zones.'))
                return answers.failed(self.tr('Failed to extract cell zones.'))
            await meshManager.convertMesh(path, meshType)
            removeVoidBoundaries(WorkflowAPIFacade.caseRoot())
            progressDialog.close()
            if not await self._loadMesh():
                await self._restoreReplacedCase()
                return answers.failed(self.tr('The mesh did not load.'))
            await self._discardReplacedCase()
            return 'imported'
        except CanceledException:
            await self._restoreReplacedCase()
            progressDialog.close()
            return 'cancelled'
        except Exception as ex:
            await self._restoreReplacedCase()
            progressDialog.finish(self.tr('Mesh import failed:\n' + str(ex)))
            return answers.failed(self.tr('Mesh import failed:\n' + str(ex)))

    @qasync.asyncSlot()
    async def _fluentRegionsRejected(self, meshManager):
        # The mesh is already converted when the dialog opens (fluentMeshToFoam),
        # so cancelling must remove it and put the replaced case back (P0-01).
        meshManager.cancel()
        await self._restoreReplacedCase()

    @qasync.asyncSlot()
    async def _cellZonesToRegions(self, meshManager):
        await self._convertCellZones(meshManager, WindowImportAnswers(self))

    async def _convertCellZones(self, meshManager, answers):
        """Split the converted Fluent mesh into the regions of constant/cellZonesToRegions."""
        progressDialog = ProgressDialog(self, self.tr('Mesh Converting'))
        progressDialog.setLabelText(self.tr('Converting the mesh'))
        progressDialog.showCancelButton()
        progressDialog.cancelClicked.connect(meshManager.cancel)
        progressDialog.open()

        outcome = 'cancelled'
        try:
            result = await meshManager.fulentCellZonesToRegions()
            if result == 0:
                removeVoidBoundaries(WorkflowAPIFacade.caseRoot())
                progressDialog.close()
                if await self._loadMesh():
                    await self._discardReplacedCase()
                    return 'imported'
                await self._restoreReplacedCase()
                return answers.failed(self.tr('The mesh did not load.'))

            progressDialog.finish(self.tr('Failed to convert mesh.'))
            outcome = answers.failed(self.tr('Failed to convert mesh.'))
        except CanceledException:
            pass
        except Exception as ex:
            progressDialog.finish(self.tr('Mesh Convert failed:\n' + str(ex)))
            outcome = answers.failed(self.tr('Mesh Convert failed:\n' + str(ex)))

        await self._restoreReplacedCase()
        return outcome

    async def _loadMesh(self) -> bool:
        """Load the case's mesh. True when it loaded (P0-01: an import
        switches to the new mesh only then)."""
        loaded = False
        progressDialog = ProgressDialog(self, self.tr('Mesh Loading'))
        progressDialog.open()

        # Workaround to give some time for QT to set up timer or event loop.
        # This workaround is not necessary on Windows because BARAM for Windows
        #     uses custom-built VTK that is compiled with VTK_ALLOWTHREADS
        await asyncio.sleep(0.1)

        try:
            loader = PolyMeshLoader()
            self._lastMeshLoader = loader
            loader.progress.connect(progressDialog.setLabelText)
            # loadMesh rebuilds CoreDB topology, so it must run in a transaction.
            with coredb.CoreDB():
                await loader.loadMesh()

            ParallelWorkspaceService.invalidate(self.tr('Mesh was loaded or replaced.'))
            loaded = True
            # np > 1: the workspace is prepared here; a fresh import has no time folder yet, so a failed
            # preparation no longer fails the load (that deleted the new mesh and greyed Boundary
            # Conditions); Run prepares it again.
            await _prepareParallelAfterMeshLoad()
        except Exception as ex:
            progressDialog.finish(self.tr('Error occurred:\n' + str(ex)))

        progressDialog.close()
        return loaded

    async def _tellHandoffImported(self, handoff):
        """Say what the FoamMesh hand-off file decided and what the user still has to decide."""
        from foamflow.base.boundary import handoff_values
        from foamflow.coredb.material_db import MaterialDB
        from foamflow.coredb.region_db import RegionDB

        lines = [self.tr('The mesh came with a FoamMesh {} hand-off file ({} route).').format(
            handoff.producerVersion, handoff.route)]
        regionLines = []
        for rname in handoff.regionNames():
            fs = handoff.fluidSolid(rname)
            try:
                material = MaterialDB.getName(RegionDB.getMaterial(rname))
            except Exception:
                material = '?'
            label = rname or self.tr('(single region)')
            if fs == 'unknown':
                regionLines.append(self.tr('  - {}: fluid or solid not given; material now "{}"').format(label, material))
            else:
                regionLines.append(self.tr('  - {}: {}; material now "{}"').format(label, fs, material))
        lines.append(self.tr('Regions (set and confirm each region\'s material; none is chosen for you):'))
        lines.extend(regionLines)

        record = handoff_values.for_case()   # filled types are ordinary editable fields (Q-F6, 2026-12-06)
        if record is not None and not record.isEmpty():
            lines.append(self.tr("{} boundary types were filled from FoamMesh's patch purposes; change any of them "
                                 'in Boundary Conditions, and give each boundary its values.').format(len(record.stableIds())))

        loader = getattr(self, '_lastMeshLoader', None)
        if loader is not None:
            lines.extend(loader.handoffNotices())

        await AsyncMessageBox().information(self, self.tr('FoamMesh hand-off'), '\n'.join(lines))

    def _storedPointsNote(self):
        return self.tr('\n\nPoints stored in the project (monitor points, probe locations, seed points) are not moved with the mesh. Check them.')

    def _transactionListenerFailed(self, hook, error):
        self.statusBar().showMessage(
            self.tr('A save or update step failed after a change (%s): %s') % (hook, error), 10000)

    def _transformConfirmText(self):
        return self.tr('This action will transform the points of the current mesh and delete the calculation data.\n'
                       'It cannot be recovered.')

    async def _confirmToReplaceMesh(self, title=None, text=None):
        if coredb.CoreDB().getRegions():
            confirm = await AsyncMessageBox().question(
                self, title or self.tr('Load Mesh'),
                text or self.tr('This action will overwrite current mesh, related configurations, and calculation data.\n'
                             'It cannot be recovered, and changed configurations will be saved automatically.'))

            if confirm != QMessageBox.StandardButton.Yes:
                return False

        return True

    async def _confirmAndClearMeshFiles(self, confirmed=False, tell=None):
        """``confirmed``: the replace question was answered already (mesh.import.run's
        confirm); ``tell(title, text)``: where a refusal goes instead of a box."""
        try:
            if confirmed or await self._confirmToReplaceMesh():
                # P0-01: the old case is moved aside, not deleted, until the
                # new mesh is in; a failed or cancelled import puts it back.
                self._setAsideLiveCase()
                try:
                    self._caseManager.clearCases()
                except BaseException:
                    await self._restoreReplacedCase()
                    raise

                return True
        except PermissionError:
            await (tell or (lambda title, text: AsyncMessageBox().information(self, title, text)))(
                self.tr('Permission Denied'), self.tr('The project directory is open by another program.'))

        return False

    async def _checkMultiRegionAvailability(self):
        # MRMP lane Z (FF-0841) lifted FF-H1335: a multi-region mesh is
        # accepted under a multiphase model; each region keeps its own
        # model and module (region_solver_rule.region_solver_module).
        #
        #
        #

        return True

    def _deleteMeshFilesAndData(self):
        db = coredb.CoreDB()
        with db:
            db.clearRegions()
            MonitorManager.clearMonitors()  # writes CoreDB via the same singleton transaction
        WorkflowAPIFacade.instance().delete_mesh()
        self.meshUpdated()

    def openPlotDock(self, title, data, logY=False):
        """Spawn a new chart dock tab (one per Results > Plots "Plot" press)
        in the dock column, next to Console/Mesh/Residuals/Monitor, and bring
        it to the front. Returns the dock so callers can refresh it in place
        (e.g. History live mode)."""
        dock = PlotDock(title, self._dockView.manager)
        dock.setObjectName(f'regionC.plot.{len(self._plotDocks) + 1}')
        dock.setData(data, title, logY)
        self._dockView.addDockWidget(dock)
        self._shell.placeOutputDock(dock); dock.viewer = self._shell.viewportTools()   # RG-41: shows it large
        self._plotDocks.append(dock)
        dock.destroyed.connect(
            lambda _obj=None, item=dock: self._prunePlotDock(item))
        try:
            dock.setAsCurrentTab()
        except Exception:
            dock.raise_()
        return dock

    def _prunePlotDock(self, dock) -> None:
        try:
            self._plotDocks.remove(dock)
        except ValueError:
            pass

    async def _reportAdded(self, uuid: UUID):
        page = self._visualResultsPage.widget
        if page is not None:
            page._populate(selectUid=uuid)

    async def _reportUpdated(self, uuid: UUID):
        page = self._visualResultsPage.widget
        if page is not None:
            page._populate()   # RG-96: an update (each played time is one) leaves the selection alone

    async def _reportRemoving(self, uuid: UUID):
        page = self._visualResultsPage.widget
        if page is not None and page._viewport.currentGraphicUid == uuid:
            page._viewport.clear()

    def _projectClosed(self):
        tasks.cancel_project()   # STB-14: nothing may run on against the closed project
        self._setTerminalCaseAvailable(False)
        autosave = getattr(self, '_autosave', None)   # STB-04
        if autosave is not None:
            autosave.stop()
        # A case switch reuses this window: the Results viewport must not keep the closed
        # case's graphics in its display list (Save Scene / Display State would store them).
        # The host lives in the Mesh/rendering dock (shared with the Results workspace page,
        # which _resetForReload has already discarded by the time the project closes).
        dock = getattr(self, '_renderingDock', None)
        host = dock.widget() if dock is not None else None
        if host is not None and hasattr(host, 'clear'):
            host.clear()
        view = host.currentView() if hasattr(host, 'currentView') else None
        if hasattr(view, 'resetForClosedProject'):
            view.resetForClosedProject()
        visualResults = getattr(self, '_visualResultsPage', None)
        shown = getattr(getattr(visualResults, 'widget', None), '_shownObjects', None)
        if shown is not None:
            shown.forgetCaseMesh()

    def _setTerminalCaseAvailable(self, available: bool):
        self._ui.actionTerminal.setEnabled(bool(available))
        self._ui.actionTerminal.setToolTip(
            "" if available else self.tr("Open a case to use the terminal."))

    @qasync.asyncSlot()
    async def _actionTerminalTriggered(self):
        path = WorkflowAPIFacade.caseRoot()
        if path is None or not path.is_dir():
            self._projectClosed()
            return
        try:
            await openTerminal(path)
        except Exception as exc:
            logger.exception("Terminal launch failed")
            await AsyncMessageBox().critical(
                self, self.tr("Terminal Launch Failed"), str(exc))

    def _retranslateUi(self):
        self._ui.actionNewProject.setText(QCoreApplication.translate("MainWindow", u"New Project...", None))
        self._ui.actionOpenProject.setText(QCoreApplication.translate("MainWindow", u"Open Project...", None))
        self._ui.actionTerminal.setText(QCoreApplication.translate("MainWindow", u"&Terminal", None))

    # ── Case Tools ──

    @qasync.asyncSlot()
    async def _runCheckMesh(self):
        if not WorkflowAPIFacade.instance().has_poly_mesh():
            await AsyncMessageBox().information(self, self.tr('Check Mesh'), self.tr('No mesh loaded.'))
            return
        from foamflow.view.main_window.menu.mesh.mesh_quality_dialog import openMeshQualityDialog; openMeshQualityDialog(self, autorun=True)  # noqa: E702,E501  WP-35

    @qasync.asyncSlot()
    async def _cleanTimeDirs(self):
        caseRoot = WorkflowAPIFacade.caseRoot()
        if caseRoot is None:
            await AsyncMessageBox().information(self, self.tr('Clean'), self.tr('No case loaded.'))
            return

        facade = WorkflowAPIFacade.instance()   # FA-A57-1: never delete under a live run
        if facade.is_solver_running() or facade.is_batch_running():
            await AsyncMessageBox().information(
                self, self.tr('Clean Time Directories'),
                self.tr('Stop the calculation before cleaning time directories.'))
            return

        confirm = await AsyncMessageBox().question(
            self, self.tr('Clean Time Directories'),
            self.tr('Remove the intermediate time directories?\n'
                    'The start time and the latest time are kept. This cannot be undone.'))
        if confirm != QMessageBox.StandardButton.Yes:
            return

        # FA-A57-1 / FA-A57-6: keep the start and latest times, include processorN, off the GUI thread
        from foamflow.commands.case_tools import rules as caseTools
        count = await asyncio.to_thread(caseTools.clean_time_dirs, caseRoot)
        self.statusBar().showMessage(self.tr('Removed {0} time directories').format(count), 5000)

    @qasync.asyncSlot()
    async def _cleanPostProcessing(self):
        caseRoot = WorkflowAPIFacade.caseRoot()
        if caseRoot is None:
            await AsyncMessageBox().information(self, self.tr('Clean'), self.tr('No case loaded.'))
            return

        from foamflow.commands.case_tools import rules as caseTools
        if not caseTools.post_processing_dir(caseRoot).exists():
            await AsyncMessageBox().information(
                self, self.tr('Clean Post-Processing'), self.tr('No postProcessing directory found.'))
            return

        confirm = await AsyncMessageBox().question(
            self, self.tr('Clean Post-Processing'),
            self.tr('Remove the entire postProcessing directory?\nThis cannot be undone.'))
        if confirm != QMessageBox.StandardButton.Yes:
            return

        await asyncio.to_thread(caseTools.clean_post_processing, caseRoot)   # FA-A57-6: off the GUI thread
        self.statusBar().showMessage(self.tr('Post-processing data removed'), 5000)

    def _createFoamFile(self):
        caseRoot = WorkflowAPIFacade.caseRoot()
        if caseRoot is None:
            QMessageBox.information(self, self.tr('Create .foam'), self.tr('No case loaded.'))
            return

        from foamflow.commands.case_tools import rules as caseTools
        foamFile = caseTools.create_foam_file()
        self.statusBar().showMessage(self.tr('Created {0}').format(foamFile.name), 5000)

    def _openCaseFolder(self):
        caseRoot = WorkflowAPIFacade.caseRoot()
        if caseRoot is None or not caseRoot.is_dir():
            QMessageBox.information(self, self.tr('Open Folder'), self.tr('No case loaded.'))
            return

        from foamflow.commands.case_tools import rules as caseTools
        caseTools.open_folder(caseRoot)

    @qasync.asyncSlot()
    async def _validateCase(self):
        caseRoot = WorkflowAPIFacade.caseRoot()
        if caseRoot is None:
            await AsyncMessageBox().information(self, self.tr('Validate'), self.tr('No case loaded.'))
            return

        from foamflow.commands.case_tools import rules as caseTools
        issues = caseTools.validate_case(caseRoot, logger)

        if not issues:
            await AsyncMessageBox().information(
                self, self.tr('Validation Passed'),
                self.tr('✅ No issues found. Case appears valid for OpenFOAM v13.'))
        else:
            msg = '\n'.join(issues)
            await AsyncMessageBox().warning(
                self, self.tr('Validation Issues'),
                self.tr('Found {0} issue(s):\n\n{1}').format(len(issues), msg))

    def _openDictPreview(self):
        caseRoot = WorkflowAPIFacade.caseRoot()
        if caseRoot is None:
            QMessageBox.information(self, self.tr('Preview'), self.tr('No case loaded.'))
            return

        try:
            from foamflow.view.main_window.menu.dict_preview_dialog import DictPreviewDialog
            self._dialog = DictPreviewDialog(self, caseRoot)
            self._dialog.open()
        except ImportError:
            self.statusBar().showMessage(self.tr('Dictionary preview not yet available'), 5000)

    def navigateToMenu(self, menuName: str) -> bool:
        """W3-B (GFX-B-24): the public way for another view to switch the
        navigator to ``MenuItem.<menuName>``; results views no longer reach
        into ``_navigatorView``.  Returns False for an unknown name."""
        item = getattr(MenuItem, menuName, None)
        if item is None:
            return False
        self._navigatorView.setCurrentMenu(item.value)
        return True

    def publishResultsObjects(self, refs) -> None:
        """W3-B (GFX-B-24): the Results workspace publishes its object outline
        here instead of reaching into ``_navigatorView``."""
        navigator = getattr(self, '_navigatorView', None)
        if navigator is not None and hasattr(navigator, 'replaceResultsObjects'):
            navigator.replaceResultsObjects(refs)

    # ------------------------------------------------------------------
    # GH S3 (STB-01, STB-02, STB-18, FRZ-03). Kept at the class end so the
    # lines that register entries cite above do not move.

    async def _asyncClose(self, closeType=CloseType.EXIT_APP, beforeClose=None):
        """STB-01: run the close steps so that the close state always
        recovers. An unexpected error is logged, the state is reset and, on
        exit, the user may close anyway instead of being left with a window
        that ignores every later close request."""
        # P1-14: before the steps ask whether the project has unsaved changes.
        _flushPendingPageEdits()
        try:
            # app.quit (quitFromCommand) asks nothing: the solver keeps running, as the box's default
            if (closeType == CloseType.EXIT_APP and self._solverRunning()
                    and getattr(self, '_commandQuit', None) is None
                    and not await self._confirmExitWithRunningSolver()):
                self._closeState = CloseState.NONE
                return False
            return await self._asyncCloseSteps(closeType, beforeClose)
        except _CloseAborted:
            # The save failed and already told the user why; stay open.
            self._closeState = CloseState.NONE
            return False
        except asyncio.CancelledError:
            self._closeState = CloseState.NONE
            raise
        except Exception as e:
            logger.exception('Closing failed')
            self._closeState = CloseState.NONE
            if closeType != CloseType.EXIT_APP:
                if getattr(self, '_commandQuit', None) is None:   # S5-6 B3: a command's close asks nothing
                    await AsyncMessageBox().critical(
                        self, self.tr('Close Failed'),
                        self.tr('Closing the project failed: {0}').format(_errorText(e)))
                return False
            if getattr(self, '_commandQuit', None) is not None:
                # app.quit asks nothing: as "Close anyway"
                await self._forceClose()
                return True
            choice = await self._askButtons(
                QMessageBox.Icon.Critical, self.tr('Close Failed'),
                self.tr('Closing failed: {0}. Close anyway?').format(_errorText(e)),
                [(QMessageBox.StandardButton.Yes, self.tr('Close anyway')),
                 (QMessageBox.StandardButton.Cancel, self.tr('Cancel'))],
                QMessageBox.StandardButton.Cancel)
            if choice != QMessageBox.StandardButton.Yes:
                return False
            await self._forceClose()
            return True

    async def _forceClose(self):
        """STB-01 "Close anyway": best-effort teardown. Every step is guarded
        on its own so one failure does not stop the rest; the app always
        quits."""
        async def step(name, fn):
            try:
                result = fn()
                if inspect.isawaitable(result):
                    await result
            except Exception:
                logger.warning('Close anyway: %s failed', name, exc_info=True)

        def removeHandler():
            logging.getLogger().removeHandler(self._handler)
            self._handler.close()

        await step('log handler', removeHandler)
        await step('window geometry', lambda: _windowLayoutSetFF0462({'geometry': _rectFF0462(self.geometry())}))
        await step('signals', self._disconnectSignalsSlots)
        await step('case manager', self._caseManager.clear)
        await step('project', Project.close)
        await step('shell', self._shell.close)
        await step('docks', self._dockView.close)
        self._closeState = CloseState.CLOSING
        app.quit()

    async def _askButtons(self, icon, title, text, buttons, defaultButton):
        """A non-blocking message box whose standard buttons carry custom
        labels. ``buttons`` is a list of (StandardButton, label). Returns the
        StandardButton chosen (Escape or the close box gives Cancel)."""
        box = QMessageBox(icon, title, text, parent=self)
        for standard, label in buttons:
            box.addButton(standard)
            box.button(standard).setText(label)
        box.setDefaultButton(defaultButton)
        box.setWindowModality(Qt.WindowModality.ApplicationModal)
        future = asyncio.get_running_loop().create_future()

        def finished(_result):
            if not future.done():
                clicked = box.clickedButton()
                future.set_result(box.standardButton(clicked) if clicked is not None
                                  else QMessageBox.StandardButton.Cancel)

        box.finished.connect(finished)
        box.open()
        return await future

    def _autosaveBlocked(self) -> bool:
        """STB-04: no recovery copy while the window closes or a case is
        being generated (a save is checked by the service itself)."""
        return self._closeState != CloseState.NONE or generationActive()

    def _autosaveNotice(self, text):
        showNotice(self, self.tr('Autosave'), text)

    def _solverRunning(self) -> bool:
        # A3-03: the live case has no name (only batch cases do), so the name
        # is not part of the test; a running live or batch case both count.
        try:
            return bool(self._caseManager.isRunning())
        except Exception:
            logger.warning('Could not read the solver state on exit', exc_info=True)
            return True  # FA-A65-3: an unreadable state is treated as running, so the exit asks

    async def _confirmExitWithRunningSolver(self) -> bool:
        """STB-18: exit while the solver runs. Keep running (default, the
        old behaviour), Stop solver (the Run page's save-and-stop path), or
        Cancel. Returns False to stay open."""
        choice = await self._askButtons(
            QMessageBox.Icon.Question, self.tr('Exit'),
            self.tr('The solver is still running.'),
            [(QMessageBox.StandardButton.Yes, self.tr('Keep running')),
             (QMessageBox.StandardButton.No, self.tr('Stop solver')),
             (QMessageBox.StandardButton.Cancel, self.tr('Cancel'))],
            QMessageBox.StandardButton.Yes)
        if choice == QMessageBox.StandardButton.Cancel:
            return False
        if choice == QMessageBox.StandardButton.No:
            facade = WorkflowAPIFacade.instance()
            batch = self._caseManager.isBatchRunning()
            await facade.stop_solver(write_now=True)
            if batch:
                from widgets.async_message_box import showWarning
                showWarning(self, self.tr('Stop'), facade.stop_batch_run())  # FA-A64-7
        return True

    async def _saveProject(self) -> bool:
        """STB-02: a failed write (disk full, locked file) must not look like
        success. The modified flag stays set because FileDB clears it only
        after a completed write."""
        try:
            await self._saveProjectAtomically()   # LF: on the save worker; waits for the write
        except Exception as e:
            logger.exception('Project save failed')
            await AsyncMessageBox().critical(
                self, self.tr('Save Failed'),
                self.tr('The project could not be saved.\n\n{0}').format(_errorText(e)))
            return False
        return True

    async def _saveOrKeepOpen(self):
        """STB-02 on close: a failed save keeps the window open."""
        if not await self._save():
            raise _CloseAborted()

    async def _writeProjectAs(self, path, progressDialog) -> bool:
        """STB-02 for Save as: show the error and close the progress dialog
        instead of leaving it up over a failure."""
        _flushPendingPageEdits()   # P1-14
        if (problem := saveAsTargetError(self._project.path, path)) is not None:   # T3-01
            progressDialog.close()
            await AsyncMessageBox().warning(self, self.tr('Cannot save here'), problem)
            return False
        try:
            await WorkflowAPIFacade.instance().save_as(self._project.path, path, coredb.CoreDB().getRegions())
            await self._project.saveAs(path)
        except Exception as e:
            logger.exception('Project save as failed')
            progressDialog.close()
            await AsyncMessageBox().critical(
                self, self.tr('Save Failed'),
                self.tr('The project could not be saved.\n\n{0}').format(_errorText(e)))
            return False
        return True

    # FRZ-03: the mesh-load watchdog grows with the mesh. 60 s per million
    # cells is generous: a 1 M cell load takes a few seconds even over the
    # WSL share, so only a wedged load reaches it, while a 10-100 M cell case
    # gets 10-100 min instead of being rolled back at 3 min. The floor stays
    # MESH_LOAD_TIMEOUT_SECONDS, and Cancel is the user's way out any time.
    MESH_LOAD_SECONDS_PER_MILLION_CELLS = 60

    def _meshLoadTimeoutSeconds(self, case=None) -> float:
        """max(180 s, 60 s per million cells) from the owner headers of the
        case (single region, else the sum over regions); 180 s if they cannot
        be read."""
        try:
            if case is None:
                case = WorkflowAPIFacade.caseRoot()
            if case is None:
                return self.MESH_LOAD_TIMEOUT_SECONDS
            from foamflow.view.main_window.menu.mesh.check_mesh_parser import readPolyMeshSummary
            cells = readPolyMeshSummary(case).get('cells') or 0
            if not cells:
                # Multi-region: constant/<region>/polyMesh/owner, which the
                # case-level summary reader does not look at.
                for owner in (Path(case) / 'constant').glob('*/polyMesh/owner'):
                    cells += _ownerHeaderCells(owner)
        except Exception:
            logger.warning('Could not size the mesh load watchdog', exc_info=True)
            return self.MESH_LOAD_TIMEOUT_SECONDS
        return max(self.MESH_LOAD_TIMEOUT_SECONDS,
                   self.MESH_LOAD_SECONDS_PER_MILLION_CELLS * cells / 1e6)

    async def _askNewProject(self):
        """LF: File > New Project runs the case wizard over the open project,
        which the wizard does not touch. Returns the switch request once it is
        accepted (the project folder made), None on Cancel or when the folder
        cannot be made, or True when no CoreDB is open (the wizard then runs
        after the close, as before)."""
        if not coredb.loaded():
            return True
        from foamflow.view.case_wizard.case_wizard import CaseWizard
        wizard = CaseWizard(self)
        if not await self._awaitDialog(wizard, lambda accepted: accepted):
            return None
        request = wizard.newProjectRequest()
        try:
            request.createFolder()
        except OSError as e:
            logger.warning('Could not create the project folder %s', request.path, exc_info=True)
            await AsyncMessageBox().warning(
                self, self.tr('New Project'),
                self.tr('The project folder could not be created.\n\n{0}').format(_errorText(e)))
            return None
        return request

    async def _closeForNewProject(self, request):
        """LF: the close flow of an accepted New Project. If it stops (Cancel
        at the save question, a failed save), nothing is switched: the request
        is dropped and the empty folder it made is removed."""
        if not await self._asyncClose(CloseType.CLOSE_PROJECT):
            app.clearPendingProjectAction()
            if request is not True:
                request.forgetFolder()

    # A save that a newer one replaced before it started is asked again, so the
    # caller waits for a write of its own; this many times, then for the newer.
    SAVE_SUPERSEDED_RETRIES = 3

    async def _saveProjectAtomically(self):
        """LF: write the project through the atomic save (Project.saveInBackground:
        .tmp, fsync, .bak, os.replace on the save worker) and return once the
        current settings are on disk. Raises the save's error, which the caller
        shows; the task does not also report it."""
        _flushPendingPageEdits()   # P1-14: File Save, save on close, the rebuilt-mesh save
        for _ in range(self.SAVE_SUPERSEDED_RETRIES):
            if await self._project.saveInBackground(report=False):
                return
        await self._project.waitForBackgroundSaves()

    async def _saveRebuiltMesh(self) -> bool:
        """LF: persist a mesh rebuilt while the project opens, through the atomic
        save instead of FileDB.saveCoreDB's in-place write, which also replaced
        the working copy. A failure is shown; the project stays modified."""
        try:
            await self._saveProjectAtomically()
        except Exception as e:
            logger.exception('Saving the loaded mesh failed')
            await AsyncMessageBox().warning(
                self, self.tr('Save Failed'),
                self.tr('The mesh is loaded, but the project could not be saved. '
                        'Save it again before closing.\n\n{0}').format(_errorText(e)))
            return False
        return True

    # ---- P0-01: mesh replacement keeps the old case until the new mesh is in

    def _setAsideLiveCase(self):
        """Move the live case (mesh, fields, results, processor folders) and
        the configuration aside before an import clears the case. Raises
        PermissionError, changing nothing, when the case folder is in use."""
        from foamflow_core.openfoam.constants import CASE_DIRECTORY_NAME
        from foamflow.view.main_window.mesh_replacement import CaseBackup
        self._caseBackup = CaseBackup.take(self._project.path / CASE_DIRECTORY_NAME, self._project)
        return self._caseBackup

    async def _discardReplacedCase(self):
        """The new mesh loaded: delete the set-aside case."""
        backup, self._caseBackup = getattr(self, '_caseBackup', None), None
        if backup is not None:
            await backup.discardAsync()

    async def _restoreReplacedCase(self):
        """A mesh import failed or was cancelled: remove what it wrote and put
        the old case and configuration back. Without a set-aside case (no
        import is running) this does nothing."""
        backup, self._caseBackup = getattr(self, '_caseBackup', None), None
        if backup is None:
            return
        if backup.holder is None:
            # There was no case folder to keep: remove the partial mesh only.
            await backup.restoreAsync(self._project)
            self._deleteMeshFilesAndData()
            return
        try:
            await backup.restoreAsync(self._project)
        except Exception as e:
            logger.exception('The replaced case could not be put back')
            await AsyncMessageBox().warning(
                self, self.tr('Mesh Import'),
                self.tr('The mesh import stopped, and the previous case could not be put back '
                        'automatically. It is kept unchanged in\n{0}\n\n{1}').format(
                    backup.savedCase, _errorText(e)))
            return
        await self._reloadRestoredMesh()
        self.meshUpdated()

    async def _reloadRestoredMesh(self):
        """Show the restored case's mesh again, as a project open does."""
        try:
            if not coredb.CoreDB().getRegions():
                return
            from foamflow.services.results.results_service import ResultsService
            await ResultsService.instance().ainvalidate('mesh import rolled back', 'MESH')
            async with OpenFOAMReader() as reader:
                await reader.setupReader()
            await PolyMeshLoader().loadVtk()
        except Exception:
            logger.warning('The restored mesh could not be shown again', exc_info=True)


class _CloseAborted(Exception):
    """A close step already told the user why the window stays open."""


def _projectLogHandler(projectPath) -> RotatingFileHandler:
    """STB-08: the per-project rotating log (10 MB x 5). It opens lazily
    (delay=True), and a project folder that cannot be written (read-only,
    full, locked) falls back to a temp log folder instead of blocking the
    project open."""
    import tempfile
    target = Path(projectPath) / 'log.txt'
    try:
        with open(target, 'a'):
            pass
    except OSError as e:
        fallbackDir = Path(tempfile.gettempdir()) / 'FoamFlow' / 'logs'
        fallback = fallbackDir / f'{Path(projectPath).name or "project"}_log.txt'
        logger.warning('Cannot write the project log %s (%s); logging to %s instead',
                       target, e, fallback)
        try:
            fallbackDir.mkdir(parents=True, exist_ok=True)
        except OSError:
            logger.warning('Cannot create the fallback log folder %s', fallbackDir, exc_info=True)
        target = fallback
    return RotatingFileHandler(target, maxBytes=10485760, backupCount=5, delay=True)


def _ownerHeaderCells(owner: Path) -> int:
    """nCells from the ASCII note of a polyMesh owner header (binary too); 0 if absent, as readPolyMeshSummary."""
    import re
    from foamflow.commands.mesh.check_mesh import readHead
    try:
        head = readHead(owner, 4096)
    except OSError:
        return 0
    match = re.search(r'nCells:\s*(\d+)', head)
    return int(match.group(1)) if match else 0


def _errorText(e: BaseException) -> str:
    """A short user-facing reason: the OS error text where there is one."""
    if isinstance(e, OSError) and e.strerror:
        return f'{e.strerror}: {e.filename}' if e.filename else e.strerror
    return str(e) or type(e).__name__


def _flushPendingPageEdits():
    """P1-14: write the edits that open pages hold on a debounce timer before
    a save takes its snapshot of the project. Results Animations saves its
    recipes 300 ms after an edit (saveRecipes) and Scenes coalesces tool
    edits (flushPending); a save inside that window missed them. A page whose
    recipe timer is idle is left alone, so a save does not mark an unchanged
    project modified."""
    from PySide6.QtWidgets import QApplication
    try:
        widgets = QApplication.allWidgets()
    except Exception:
        logger.debug('No widgets to flush before the save', exc_info=True)
        return
    for widget in widgets:
        try:
            flush = getattr(widget, 'flushPending', None)
            if callable(flush):
                flush()
            saveRecipes = getattr(widget, 'saveRecipes', None)
            if callable(saveRecipes):
                timer = getattr(widget, '_saveTimer', None)
                if timer is None or timer.isActive():
                    saveRecipes()
        except RuntimeError:
            pass   # a widget whose C++ side is already gone
        except Exception:
            logger.warning('A pending page edit could not be written before the save', exc_info=True)


# ---- S5-4 part B: the window's answers to the questions of a mesh import --------------------
from foamflow.commands.mesh import importing as meshImporting  # noqa: E402


class WindowImportAnswers:
    """The menu's import: each question is the window's own box or dialog."""

    def __init__(self, window, multiRegionChecked=False):
        self._window = window
        self._multiRegionChecked = multiRegionChecked
        self.meshManager = None

    async def multiRegionAllowed(self):
        return self._multiRegionChecked or await self._window._checkMultiRegionAvailability()

    async def confirmAndClear(self):
        return await self._window._confirmAndClearMeshFiles()

    async def acceptHandoffFailures(self, text):
        w = self._window
        confirm = await AsyncMessageBox().question(
            w, w.tr('FoamMesh hand-off'), text + '\n\n' + w.tr('Import this mesh anyway?'))
        return confirm == QMessageBox.StandardButton.Yes

    async def tell(self, title, text):
        await AsyncMessageBox().information(self._window, title, text)

    async def handoffImported(self, handoff):
        await self._window._tellHandoffImported(handoff)

    async def fluentRegions(self, meshManager, cellZones):
        w = self._window
        w._dialog = FluentRegionsDialog(w, cellZones)
        w._dialog.accepted.connect(lambda: w._cellZonesToRegions(meshManager))
        w._dialog.rejected.connect(lambda: w._fluentRegionsRejected(meshManager))
        w._dialog.open()
        return 'waiting'

    def failed(self, text):
        return 'failed'


def _attachCommandHosts(init):
    """Once the window exists, it lends its parts to the commands and shows the
    local API (planning/app_api/W2_WIRING_TODO.md):

    * S5-4 part B: the mesh import (mesh.import.*, the ``mesh_import`` part of
      commands.shell.host);
    * S5-6 part B3: the File menu, the Outline, View > Terminal and Settings >
      Theme (window.*, the ``project_window`` part);
    * S5-6: the local API status light in the status bar, Settings > Local API...
      (the on/off switch; the API stays off by default) and app.quit / app.state
      (``set_app_host``)."""
    import functools

    @functools.wraps(init)
    def __init__(self, *args, **kwargs):
        init(self, *args, **kwargs)
        from foamflow.view.main_window import mesh_import_host, window_host
        mesh_import_host.attach(self)
        window_host.attach(self)        # S5-6 part B3: window.* (project, pages, outline, terminal, theme)
        _attachLocalApi(self)
    return __init__


MainWindow.__init__ = _attachCommandHosts(MainWindow.__init__)


def _attachLocalApi(window):
    from foamflow.commands.core.app_ops import set_app_host
    from foamflow.view.widgets_local_api.status_light import LocalApiLight

    # a QToolButton, not a QLabel: _refreshSolverEnvStatus removes the bar's labels
    window._localApiLight = LocalApiLight(window.statusBar())
    window.statusBar().addPermanentWidget(window._localApiLight)

    window._ui.actionLocalApi = QAction(window.tr('Local API...'), window)
    window._ui.actionLocalApi.setObjectName('actionLocalApi')
    window._ui.actionLocalApi.triggered.connect(window._openLocalApiDialog)
    window._ui.menuSetting.insertAction(window._ui.actionSolverEnvironment, window._ui.actionLocalApi)

    set_app_host(quit=window.quitFromCommand, unsaved=window._unsavedForCommands)


def _openLocalApiDialog(self):
    from foamflow.view.main_window.menu.settings.local_api_dialog import LocalApiDialog
    self._dialog = LocalApiDialog(self)
    self._dialog.open()


def _unsavedForCommands(self) -> bool:
    """app.state's unsaved_changes and app.quit's check: what the close path asks
    about (a changed project; an unsaved temp project with a mesh, results or
    changed settings)."""
    if self._project.isModified:
        return True
    return bool(self._project.isTempProject and self._tempProjectHasWorkToSave())


def _copySaved(self, saved: bool) -> None:
    """File > Save As's outcome for window.project.save_copy (the slot itself
    returns nothing, as before)."""
    self._lastCopySaved = bool(saved)


async def quitFromCommand(self, discard_unsaved: bool = False) -> bool:
    """app.quit: File > Exit with every question answered and no box shown.
    Unsaved changes are dropped when ``discard_unsaved`` (app.quit refused
    otherwise); a running solver keeps running (the exit box's default)."""
    self._commandQuit = bool(discard_unsaved)
    closed = False
    try:
        closed = bool(await self._asyncClose(CloseType.EXIT_APP))
    finally:
        if not closed:
            self._commandQuit = None
    return closed


def _closeQuestion(window):
    """The close path's save question: the box, or during app.quit the given
    answer (Discard when discard_unsaved, else Cancel: the window stays open)."""
    given = getattr(window, '_commandQuit', None)
    if given is None:
        return AsyncMessageBox().question

    async def answer(*args, **kwargs):
        return QMessageBox.StandardButton.Discard if given else QMessageBox.StandardButton.Cancel
    return answer


def _stopLocalApiLightFirst(disconnect):
    import functools

    @functools.wraps(disconnect)
    def _disconnectSignalsSlots(self, *args, **kwargs):
        light = getattr(self, '_localApiLight', None)
        if light is not None:
            light.stop()         # before the window goes and the API stops
        return disconnect(self, *args, **kwargs)
    return _disconnectSignalsSlots


MainWindow._openLocalApiDialog = _openLocalApiDialog
MainWindow._unsavedForCommands = _unsavedForCommands
MainWindow._copySaved = _copySaved
MainWindow.quitFromCommand = quitFromCommand
MainWindow._disconnectSignalsSlots = _stopLocalApiLightFirst(MainWindow._disconnectSignalsSlots)


# ==== VF4 (F6) tail block: the mesh import, load and delete write through operations ====================
# File > Load Mesh runs mesh.import.run with the window's own answers (boxes and dialogs); each step of
# the import path that changes the case or the store is an operation of
# foamflow/commands/mesh/window_steps_vf4.py, which the window calls. With no project open (or another
# window's provider attached) the old bodies run, as before the operations (the ...Local slots).
# Shown texts, progress steps and the saved values are the old ones; a step's own exception reaches the
# window unchanged (CommandError.cause), so its messages stay as they were.

def _meshCommandsVF4(window) -> bool:
    """The window's own mesh_import provider is the attached one and a project is open."""
    from foamflow.commands.shell import host
    provider = host.attached('mesh_import')
    owns = getattr(provider, 'owns', None)
    return provider is not None and callable(owns) and owns(window) and coredb.loaded()


def _unwrapVF4(err):
    return err.cause if getattr(err, 'cause', None) is not None else err


def _meshStepVF4(opId, params=None):
    """Run one import step operation (sync) for the window."""
    from foamflow.commands import CommandError, session
    from foamflow.commands.mesh import window_steps_vf4 as steps
    with steps.window_step():
        try:
            return session().call(opId, dict(params or {}), raw=True)
        except CommandError as err:
            raise _unwrapVF4(err) from None


async def _meshStepAsyncVF4(opId, params=None):
    """Run one import step operation (awaited to its end) for the window."""
    from foamflow.commands import CommandError, session
    from foamflow.commands.mesh import window_steps_vf4 as steps
    with steps.window_step():
        try:
            return await session().call_async(opId, dict(params or {}), raw=True)
        except CommandError as err:
            raise _unwrapVF4(err) from None


def _importParamsVF4(request) -> dict:
    """The window's request as mesh.import.run's parameters."""
    if request['format'] == 'polymeshes':
        return {'format': 'polymeshes', 'meshes': [m['path'] for m in request['meshes']],
                'region_names': [m['name'] for m in request['meshes']]}
    return {'format': request['format'], 'path': request['path']}


async def _runMeshImportRoutedVF4(self, request, answers):
    """The menu's import: mesh.import.run, its questions answered by the window's boxes and dialogs.
    A refusal of the operation (a request it does not take, an import already running) runs the
    window's own path, as before; its steps still go through their operations."""
    if not _meshCommandsVF4(self):
        return await self._runMeshImport(request, answers)
    from foamflow.commands import execute
    from foamflow.view.main_window import mesh_import_host
    token = mesh_import_host.WINDOW_ANSWERS.set(answers)
    try:
        res = execute('mesh.import.run', dict(_importParamsVF4(request), confirm=True))
    finally:
        mesh_import_host.WINDOW_ANSWERS.reset(token)
    if not res['ok']:
        logger.info('mesh.import.run refused the window\'s import (%s); the window runs it',
                    res['error'].get('code'))
        return await self._runMeshImport(request, answers)
    hostPart = self._meshImportHost
    task = getattr(hostPart, '_task', None)
    outcome = (await task) if task is not None else None
    if outcome == 'failed' and getattr(answers, 'waitingVF4', False):
        mesh_import_host.markWaitingForRegions(self, hostPart)   # FF-0268: OK or Cancel of the dialog ends it
    return outcome


class _RoutedWindowAnswersVF4(WindowImportAnswers):
    """The window's answers, with what MeshImportHost.run reads of a command's answers (the window
    showed its messages itself)."""
    reason = ''
    messages = ()
    cellZones = None
    waitingVF4 = False

    async def fluentRegions(self, meshManager, cellZones):
        outcome = await super().fluentRegions(meshManager, cellZones)
        self.waitingVF4 = outcome == 'waiting'
        return outcome


async def _openFOAMMeshSelectedVF4(self, directory):
    _recentMeshDirectorySetFF0462(str(directory))  # FF-0462: app_settings.recent_mesh_directory.set
    await _runMeshImportRoutedVF4(self, {'format': 'openfoam', 'path': str(directory)},
                                  _RoutedWindowAnswersVF4(self))


async def _polyMeshesSelectedVF4(self):
    # The multi-region check ran before the list dialog opened (_importMultiplePolyMesh).
    meshes = [{'name': name, 'path': str(path)} for name, path in self._dialog.data()]
    await _runMeshImportRoutedVF4(self, {'format': 'polymeshes', 'meshes': meshes},
                                  _RoutedWindowAnswersVF4(self, multiRegionChecked=True))


async def _meshFileSelectedVF4(self, file, meshType):
    _recentMeshDirectorySetFF0462(str(file))  # FF-0462: app_settings.recent_mesh_directory.set
    await _runMeshImportRoutedVF4(self, {'format': meshImporting.format_of(meshType.name), 'path': str(file)},
                                  _RoutedWindowAnswersVF4(self))


async def _importOpenFOAMFolderVF4(self, path, answers):
    if not _meshCommandsVF4(self):
        return await _LOCAL_VF4['_importOpenFOAMFolder'](self, path, answers)
    if len(RegionProperties.loadRegions(path)) > 1 and not await answers.multiRegionAllowed():
        return 'refused'

    if not await answers.confirmAndClear():
        return 'refused'

    progressDialog = ProgressDialog(self, self.tr('Mesh Importing'))

    try:
        progressDialog.open()

        progressDialog.setLabelText(self.tr('Copying files.'))
        handoffCheck = (await _meshStepAsyncVF4('mesh.import.copy_folder', {'path': str(path)}))['check']
        handoff = handoffCheck.handoff if handoffCheck is not None else None

        # FoamMesh's zero-face coupling patches ARE the coupling; keep them.
        removeVoidBoundaries(WorkflowAPIFacade.caseRoot(),
                             keep=(lambda r, b, t: handoff.keepsPatch(r, b, t)) if handoff else None)

        progressDialog.close()

        if handoffCheck is not None and handoffCheck.messages:
            if handoffCheck.failures:
                if not await answers.acceptHandoffFailures('\n\n'.join(handoffCheck.messages)):
                    await self._restoreReplacedCase()
                    return 'refused'
            else:
                await answers.tell(self.tr('FoamMesh hand-off'), '\n\n'.join(handoffCheck.messages))

        if not await self._loadMesh():
            await self._restoreReplacedCase()
            return answers.failed(self.tr('The mesh did not load.'))
        await self._discardReplacedCase()

        if handoff is not None:
            await answers.handoffImported(handoff)
        return 'imported'
    except Exception as ex:
        await self._restoreReplacedCase()
        progressDialog.finish(self.tr('Mesh import failed:\n' + str(ex)))
        return answers.failed(self.tr('Mesh import failed:\n' + str(ex)))


async def _importPolyMeshListVF4(self, polyMeshes, answers):
    if not _meshCommandsVF4(self):
        return await _LOCAL_VF4['_importPolyMeshList'](self, polyMeshes, answers)
    if not await answers.multiRegionAllowed():
        return 'refused'

    if not await answers.confirmAndClear():
        return 'refused'

    progressDialog = ProgressDialog(self, self.tr('Mesh Importing'))

    try:
        progressDialog.open()

        progressDialog.setLabelText(self.tr('Copying files.'))
        await _meshStepAsyncVF4('mesh.import.copy_polymeshes',
                                {'meshes': [{'name': name, 'path': str(p)} for name, p in polyMeshes]})

        removeVoidBoundaries(WorkflowAPIFacade.caseRoot())

        progressDialog.close()

        if not await self._loadMesh():
            await self._restoreReplacedCase()
            return answers.failed(self.tr('The mesh did not load.'))
        await self._discardReplacedCase()
        return 'imported'
    except Exception as ex:
        await self._restoreReplacedCase()
        progressDialog.finish(self.tr('Mesh import failed:\n' + str(ex)))
        return answers.failed(self.tr('Mesh import failed:\n' + str(ex)))


async def _importMeshFileVF4(self, path, meshType, answers):
    if not _meshCommandsVF4(self):
        return await _LOCAL_VF4['_importMeshFile'](self, path, meshType, answers)
    if not await answers.confirmAndClear():
        return 'refused'

    meshManager = MeshManager()
    answers.meshManager = meshManager
    progressDialog = ProgressDialog(self, self.tr('Mesh Importing'))

    try:
        progressDialog.open()

        progressDialog.setLabelText(self.tr('Converting the mesh.'))
        progressDialog.cancelClicked.connect(meshManager.cancel)
        progressDialog.showCancelButton()
        if meshType == MeshType.FLUENT:
            if await meshManager.waitCellZonesInfo(path):
                progressDialog.close()

                cellZones = CellZonesToRegions().loadCellZones()
                if len(cellZones) > 1 or 'solid' in cellZones.values():
                    return await answers.fluentRegions(meshManager, cellZones)
                _meshStepVF4('mesh.import.fluent_single_zone', {'cell_zone': next(iter(cellZones))})
                return await self._convertCellZones(meshManager, answers)
            await self._restoreReplacedCase()
            progressDialog.finish(self.tr('Failed to extract cell zones.'))
            return answers.failed(self.tr('Failed to extract cell zones.'))
        # FF-0428: the conversion is the import step operation mesh.import.convert
        await _meshStepAsyncVF4('mesh.import.convert', {'path': str(path), 'mesh_type': meshType.name.lower(),
                                                        'manager': meshManager})
        removeVoidBoundaries(WorkflowAPIFacade.caseRoot())
        progressDialog.close()
        if not await self._loadMesh():
            await self._restoreReplacedCase()
            return answers.failed(self.tr('The mesh did not load.'))
        await self._discardReplacedCase()
        return 'imported'
    except CanceledException:
        await self._restoreReplacedCase()
        progressDialog.close()
        return 'cancelled'
    except Exception as ex:
        await self._restoreReplacedCase()
        progressDialog.finish(self.tr('Mesh import failed:\n' + str(ex)))
        return answers.failed(self.tr('Mesh import failed:\n' + str(ex)))


async def _loadMeshVF4(self) -> bool:
    """Load the case's mesh (mesh.import.load). True when it loaded (P0-01: an import
    switches to the new mesh only then)."""
    if not _meshCommandsVF4(self):
        return await _LOCAL_VF4['_loadMesh'](self)
    loaded = False
    progressDialog = ProgressDialog(self, self.tr('Mesh Loading'))
    progressDialog.open()

    # Workaround to give some time for QT to set up timer or event loop.
    await asyncio.sleep(0.1)

    try:
        loader = PolyMeshLoader()
        self._lastMeshLoader = loader
        loader.progress.connect(progressDialog.setLabelText)
        # mesh.import.load runs loadMesh in one store transaction (it rebuilds the topology)
        await _meshStepAsyncVF4('mesh.import.load', {'loader': loader})

        ParallelWorkspaceService.invalidate(self.tr('Mesh was loaded or replaced.'))
        loaded = True
        # np > 1: the workspace is prepared here; a fresh import has no time folder yet, so a failed
        # preparation no longer fails the load (that deleted the new mesh and greyed Boundary
        # Conditions); Run prepares it again.
        await _prepareParallelAfterMeshLoad()
    except Exception as ex:
        progressDialog.finish(self.tr('Error occurred:\n' + str(ex)))

    progressDialog.close()
    return loaded


def _deleteMeshFilesAndDataVF4(self):
    if not _meshCommandsVF4(self):
        return _LOCAL_VF4['_deleteMeshFilesAndData'](self)
    _meshStepVF4('mesh.import.clear_partial', {'confirm': True})
    self.meshUpdated()


def _energyOnWarningsVF4(self, result):
    """FF-0859: the save-rule texts the forced energy switch introduced, in a non-modal notice
    (accepted, never refused; Generate refuses them until fixed)."""
    warnings = (result or {}).get('warnings') if isinstance(result, dict) else None
    if not warnings:
        return None
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMessageBox
    text = '\n\n'.join(str(w.get('message') if isinstance(w, dict) else w) for w in warnings)
    box = QMessageBox(QMessageBox.Icon.Warning, self.tr('Energy turned on with warnings'),
                      self.tr('The multi-region mesh needs the energy model, so it was turned on. '
                              'Generate refuses the case until these are fixed:') + '\n\n' + text,
                      QMessageBox.StandardButton.Ok, self)
    box.setModal(False)
    box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    box.show()
    self._energyOnNotice = box
    return box


def _meshUpdatedVF4(self):
    if not _meshCommandsVF4(self):
        return _LOCAL_VF4['meshUpdated'](self)
    from foamflow.commands import CommandError, session
    try:
        result = session().call('mesh.multi_region.energy_on', {}, raw=True)
    except CommandError as err:
        raise _unwrapVF4(err) from None
    _energyOnWarningsVF4(self, result)

    # Opening/rebuilding an already-saved project must not rewrite its
    # original config; that auto-save is what silently mutated originals on
    # open. Persist only when not suppressed (i.e. explicit mesh import, or a
    # temp/new project where there is no original to protect).
    if not getattr(self, '_suppressOriginalWrite', False):
        self._project.saveInBackground()  # WB3: save worker writes; a failure shows a notice, project stays modified
    self._navigatorView.updateEnabled()
    self._shell.refreshOutline()

    targets = [
        MenuItem.MENU_SETUP_MODELS.value,
        MenuItem.MENU_SETUP_CELL_ZONE_CONDITIONS.value,
        MenuItem.MENU_SETUP_BOUNDARY_CONDITIONS.value,
        MenuItem.MENU_SETUP_MULTI_REGION_COUPLING.value,
        MenuItem.MENU_SETUP_DYNAMIC_MESH.value,
        MenuItem.MENU_SOLUTION_NUMERICAL_CONDITIONS.value,
        MenuItem.MENU_SOLUTION_MONITORS.value,
        MenuItem.MENU_SOLUTION_INITIALIZATION.value,
    ]

    for page in [self._menuPages[menu] for menu in targets]:
        if page.isCreated():
            self._contentView.removePage(page)
            page.removePage()

    currentMenu = self._navigatorView.currentMenu()
    if currentMenu in targets:
        self._loadForm(currentMenu)


_LOCAL_VF4 = {}   # the old bodies, called when the operations do not apply (no project, a stand-in window)


def _bindMeshStepsVF4():
    for _slot, _new, _isSlot in (('_openFOAMMeshSelected', _openFOAMMeshSelectedVF4, True),
                                 ('_polyMeshesSelected', _polyMeshesSelectedVF4, True),
                                 ('_meshFileSelected', _meshFileSelectedVF4, True),
                                 ('_importOpenFOAMFolder', _importOpenFOAMFolderVF4, False),
                                 ('_importPolyMeshList', _importPolyMeshListVF4, False),
                                 ('_importMeshFile', _importMeshFileVF4, False),
                                 ('_loadMesh', _loadMeshVF4, False),
                                 ('_deleteMeshFilesAndData', _deleteMeshFilesAndDataVF4, False),
                                 ('meshUpdated', _meshUpdatedVF4, False)):
        old = getattr(MainWindow, _slot)
        _LOCAL_VF4[_slot] = getattr(old, '__wrapped__', old)
        setattr(MainWindow, _slot + 'Local', _LOCAL_VF4[_slot])
        _new.__name__ = _slot
        _new.__qualname__ = 'MainWindow.' + _slot
        if _isSlot:
            _new = qasync.asyncSlot()(_new)
        setattr(MainWindow, _slot, _new)


_bindMeshStepsVF4()
# ==== end of the VF4 (F6) tail block ==================================================================

# S6Bc: Settings > Theme runs window.theme.set when a project is open and the
# window is the one whose project_window provider is attached; otherwise (and
# when the operation is refused) the theme manager is set directly, as before.
def _themeChosen(window, theme):
    from foamflow.commands import execute, session
    from foamflow.commands.shell import host
    from foamflow.coredb import coredb
    from foamflow.view.theming import themeManager
    provider = host.attached('project_window')
    try:
        routed = bool(coredb.loaded()) and not session().depth and provider is not None and provider.owns(window)
    except Exception:       # noqa: BLE001
        routed = False
    if routed:
        res = execute('window.theme.set', {'theme': theme.value})
        if res['ok']:
            return
        _tellRefused('window.theme.set', res['error'], logger)
    themeManager.setTheme(theme)


def _setupThemeMenuRouted(self):
    """``_setupThemeMenu`` with each action's click through ``_themeChosen``."""
    from foamflow.view.theming import Theme, themeManager

    menu = self._ui.menuSetting.addMenu(self.tr('&Theme'))
    self._ui.menuSetting.insertMenu(self._ui.actionSolverEnvironment, menu)
    group = QActionGroup(self)
    group.setExclusive(True)

    configured = themeManager.configured()
    for theme, label in ((Theme.SYSTEM, self.tr('Follow System')),
                         (Theme.LIGHT, self.tr('Light')),
                         (Theme.DARK, self.tr('Dark'))):
        action = QAction(label, self, checkable=True)
        action.setChecked(theme is configured)
        action.triggered.connect(lambda _checked=False, t=theme: _themeChosen(self, t))
        group.addAction(action)
        menu.addAction(action)

    self._themeMenu = menu


MainWindow._setupThemeMenuLocal = MainWindow._setupThemeMenu
_setupThemeMenuRouted.__name__ = '_setupThemeMenu'
_setupThemeMenuRouted.__qualname__ = 'MainWindow._setupThemeMenu'
_setupThemeMenuRouted.__wrapped__ = MainWindow._setupThemeMenuLocal
MainWindow._setupThemeMenu = _setupThemeMenuRouted


# FF-0268: the conversion the Fluent regions dialog's OK starts ends the status of the import that
# opened the dialog (mesh_import_host.conversionEnded). Appended so no register-cited line moves.
_CONVERT_LOCAL_FF0268 = [MainWindow._convertCellZones]


async def _convertCellZonesFF0268(self, meshManager, answers):
    outcome = await _CONVERT_LOCAL_FF0268[0](self, meshManager, answers)
    from foamflow.view.main_window import mesh_import_host
    part = getattr(self, '_meshImportHost', None)
    if part is not None:
        mesh_import_host.conversionEnded(self, part, outcome)
    return outcome


_convertCellZonesFF0268.__name__ = '_convertCellZones'
_convertCellZonesFF0268.__qualname__ = 'MainWindow._convertCellZones'
_convertCellZonesFF0268.__wrapped__ = _CONVERT_LOCAL_FF0268[0]
MainWindow._convertCellZones = _convertCellZonesFF0268


# FF-0278 (the window half): the window subscribes to ``mesh.changed`` (foamflow/commands/events.py) and
# reloads the case's mesh after an operation flagged ``changes_mesh`` succeeded. Skipped: the window's own
# paths (source 'window': they load the mesh themselves), mesh.import.load (it is the load), a reload
# while an import or another reload runs, no case. Events close together give one reload (the next
# turn of the event loop). Appended so no register-cited line moves.
_MESH_RELOAD_SKIP_OPS = frozenset({'mesh.import.load'})


def _meshReloadCaseOpenFF0278() -> bool:
    try:
        return bool(coredb.loaded())
    except Exception:  # noqa: BLE001
        return False


def _windowValidFF0278(window) -> bool:
    try:
        import shiboken6
        return shiboken6.isValid(window)
    except Exception:  # noqa: BLE001 - not a Qt object: valid while referenced
        return True


def subscribeMeshChanged(window, pub=None) -> int:
    """Subscribe ``window`` to ``mesh.changed``; the token (unsubscribed when the window is destroyed)."""
    import weakref
    from foamflow.commands.events import publisher
    pub = pub or publisher()
    ref = weakref.ref(window)

    def onMeshChanged(event):
        w = ref()
        if w is None or not _windowValidFF0278(w):
            return
        data = event.get('data') or {}
        if data.get('source') == 'window' or data.get('op') in _MESH_RELOAD_SKIP_OPS:
            return
        if getattr(w, '_meshReloadPendingFF0278', False):
            return
        w._meshReloadPendingFF0278 = True
        QTimer.singleShot(0, lambda: (lambda x: x is not None and _meshReloadFireFF0278(x))(ref()))

    token = pub.subscribe(onMeshChanged, topics=('mesh.changed',))
    window.destroyed.connect(lambda *_: pub.unsubscribe(token))
    window._meshChangedTokenFF0278 = token
    return token


def _meshReloadFireFF0278(window) -> None:
    if not _windowValidFF0278(window) or not getattr(window, '_meshReloadPendingFF0278', False):
        return
    window._meshReloadPendingFF0278 = False
    busy = getattr(window, '_meshImportBusy', False) or getattr(window, '_meshReloadingFF0278', False)
    if busy or not _meshReloadCaseOpenFF0278():
        return
    _meshReloadStartFF0278(window)


def _meshReloadStartFF0278(window) -> None:
    tasks.spawn(_meshReloadRunFF0278(window), name='mesh reload (mesh.changed)')


async def _meshReloadRunFF0278(window):
    window._meshReloadingFF0278 = True
    try:
        return await window._loadMesh()
    finally:
        window._meshReloadingFF0278 = False


_MainWindowInitFF0278 = MainWindow.__init__


def _mainWindowInitFF0278(self, *args, **kwargs):
    _MainWindowInitFF0278(self, *args, **kwargs)
    subscribeMeshChanged(self)     # FF-0278: mesh.changed reloads the mesh


_mainWindowInitFF0278.__name__ = '__init__'
_mainWindowInitFF0278.__qualname__ = 'MainWindow.__init__'
_mainWindowInitFF0278.__wrapped__ = _MainWindowInitFF0278
MainWindow.__init__ = _mainWindowInitFF0278


# --------------------------------------------------------------------------- #
# R-MW (one code path, 2026-11-18): Case Tools > Create OpenFOAM Marker File calls
# case_tools.foam_file.create, the operation an API client calls. With no case the
# window keeps its own message; a window whose case is not the open case folder
# keeps the former body (_createFoamFileLocal). EOF override; no line above moves.
# --------------------------------------------------------------------------- #
def _onOpenCaseRMW(caseRoot) -> bool:
    from foamflow.openfoam.file_system import FileSystem
    try:
        open_root = FileSystem.caseRoot()
        return open_root is not None and Path(open_root).resolve() == Path(caseRoot).resolve()
    except Exception:
        return False


def _MainWindow_createFoamFile_routed(self):
    caseRoot = WorkflowAPIFacade.caseRoot()
    if caseRoot is None:
        QMessageBox.information(self, self.tr('Create .foam'), self.tr('No case loaded.'))
        return
    if not _onOpenCaseRMW(caseRoot):
        return self._createFoamFileLocal()
    from foamflow.commands import session
    from foamflow.commands.errors import CommandError
    try:
        result = session().call('case_tools.foam_file.create')
    except CommandError as exc:
        QMessageBox.information(self, self.tr('Create .foam'), exc.message)
        return
    self.statusBar().showMessage(self.tr('Created {0}').format(result["name"]), 5000)


MainWindow._createFoamFileLocal = MainWindow._createFoamFile
MainWindow._createFoamFile = _MainWindow_createFoamFile_routed


# --------------------------------------------------------------------------- #
# R-MW (one code path, 2026-11-18): a window path that now calls an operation flagged
# changes_mesh and then reloads the mesh itself (Mesh > Repair's Run and Restore) would
# get a second, simultaneous reload from that operation's mesh.changed (FF-0278 above).
# Around such a call the window counts as reloading (the FF-0278 skip "a reload is
# running"); the mark is lifted on the next turn of the event loop, after the reload the
# event queued has been skipped. An API call (no window path around it) still reloads.
# --------------------------------------------------------------------------- #
class windowReloadsTheMesh:
    def __enter__(self):
        self.window = None
        try:
            from foamflow.app import app
            window = getattr(app, 'window', None)
        except Exception:   # noqa: BLE001 - no application window: nothing to skip
            window = None
        if window is not None and not getattr(window, '_meshReloadingFF0278', False):
            self.window = window
            window._meshReloadingFF0278 = True
        return self

    def __exit__(self, *exc):
        window = self.window
        if window is not None:
            QTimer.singleShot(0, lambda: _meshReloadLiftRMW(window))
        return False


def _meshReloadLiftRMW(window) -> None:
    window._meshReloadingFF0278 = False


# --------------------------------------------------------------------------- #
# R-MW (one code path, 2026-11-18): Mesh > Scale / Translate / Rotate call
# mesh.transform.apply, the operation an API client calls. The window keeps its
# question, its progress dialog (passed to the operation through
# mesh.ops.transform_window_seam, so Cancel still stops transformPoints) and its VTK
# reload; the operation's mesh.changed does not reload the mesh a second time
# (windowReloadsTheMesh). With no project open the former bodies run
# (_scaleMeshLocal, _translateMeshLocal, _rotateMeshLocal). EOF override; no line above moves.
# --------------------------------------------------------------------------- #
_TRANSFORM_TEXTS_RMW = {
    'scale': ('Mesh Scaling', 'Scaling the mesh.', 'Mesh scaling failed.', 'Mesh scaling is complete'),
    'translate': ('Mesh Translation', 'Translating the mesh.', 'Mesh translation failed.',
                  'Mesh translation is complete'),
    'rotate': ('Mesh Rotation', 'Rotating the mesh.', 'Mesh rotation failed.', 'Mesh rotation is complete'),
}


async def _transformMeshRMW(self, kind):
    from foamflow.commands import session
    from foamflow.commands.errors import CommandError
    from foamflow.commands.mesh import ops as meshOps
    from foamflow.commands.mesh import rules as meshRules
    title, label, failedText, doneText = (self.tr(t) for t in _TRANSFORM_TEXTS_RMW[kind])
    values = self._dialog.values()
    try:
        meshRules.transformation(kind, values)
    except meshRules.TransformInputError as ex:
        await AsyncMessageBox().information(self, title, str(ex))
        return
    if not await self._confirmToReplaceMesh(title, self._transformConfirmText()):
        return

    progressDialog = ProgressDialog(self, title, cancelable=True, autoCloseOnCancel=False)
    progressDialog.open()

    try:
        progressDialog.setLabelText(label)
        try:
            with meshOps.transform_window_seam(progressDialog), windowReloadsTheMesh():
                outcome = await session().call_async('mesh.transform.apply',
                                                     {'kind': kind, 'values': values, 'confirm': True})
        except CommandError as exc:
            progressDialog.finish(failedText + '\n' + exc.message)
            return
        if not outcome['ok']:
            failed = '' if outcome['cancelled'] else failedText + '\n'
            progressDialog.finish(failed + outcome['message'])
            return
        await asyncio.sleep(0.1)  # give Qt time to set up its timer / event loop

        loader = PolyMeshLoader()
        loader.progress.connect(progressDialog.setLabelText)
        await loader.loadVtk()

        progressDialog.finish(doneText + self._storedPointsNote())
    except Exception as ex:
        logger.info(ex, exc_info=True)
        progressDialog.finish(self.tr('Error occurred:\n' + str(ex)))


_TRANSFORM_LOCAL_RMW = {name: getattr(getattr(MainWindow, name), '__wrapped__', getattr(MainWindow, name))
                        for name in ('_scaleMesh', '_translateMesh', '_rotateMesh')}


@qasync.asyncSlot()
async def _MainWindow_scaleMesh_routed(self):
    if not coredb.loaded():
        return await _TRANSFORM_LOCAL_RMW['_scaleMesh'](self)
    return await _transformMeshRMW(self, 'scale')


@qasync.asyncSlot()
async def _MainWindow_translateMesh_routed(self):
    if not coredb.loaded():
        return await _TRANSFORM_LOCAL_RMW['_translateMesh'](self)
    return await _transformMeshRMW(self, 'translate')


@qasync.asyncSlot()
async def _MainWindow_rotateMesh_routed(self):
    if not coredb.loaded():
        return await _TRANSFORM_LOCAL_RMW['_rotateMesh'](self)
    return await _transformMeshRMW(self, 'rotate')


MainWindow._scaleMeshLocal = MainWindow._scaleMesh
MainWindow._translateMeshLocal = MainWindow._translateMesh
MainWindow._rotateMeshLocal = MainWindow._rotateMesh
MainWindow._scaleMesh = MainWindow._MainWindow_scaleMesh_routed = _MainWindow_scaleMesh_routed
MainWindow._translateMesh = MainWindow._MainWindow_translateMesh_routed = _MainWindow_translateMesh_routed
MainWindow._rotateMesh = MainWindow._MainWindow_rotateMesh_routed = _MainWindow_rotateMesh_routed


# R-MW Q1 (owner decision 2026-11-19): Parallel > Environment Apply runs parallel.environment.set,
# whose preflight is the only one (the dialog's Apply no longer runs its own). The dialog shows the
# preflight (commands/parallel/ops.WINDOW_SEAM -> dialog.showPreflight); the window opens its
# progress dialog once the preflight passed and shows the apply's stages and outcome, as before. A
# dialog that ran its former Apply (no project open: applyLocal, its own preflight) gets the former
# slot. Appended so no register-cited line moves.
_PARALLEL_LOCAL_RMW = getattr(MainWindow._updateParallelEnvironment, '__wrapped__',
                              MainWindow._updateParallelEnvironment)


@qasync.asyncSlot()
async def _MainWindow_updateParallelEnvironment_routed(self):
    dialog = self._dialog
    pending = getattr(dialog, '_pendingApply', None)
    if not pending or not coredb.loaded():
        return await _PARALLEL_LOCAL_RMW(self)
    from foamflow.commands import CommandError, session
    from foamflow.commands.parallel import ops as parallelOps
    shown = {}

    def onPreflight(preflight):
        if dialog.showPreflight(preflight):
            progressDialog = ProgressDialog(dialog, self.tr('Case Redistribution'))
            progressDialog.open()
            shown['progress'] = progressDialog

    def label(text):
        if 'progress' in shown:
            shown['progress'].setLabelText(self.tr(text))

    dialog.setApplying(True)
    token = parallelOps.WINDOW_SEAM.set({'on_preflight': onPreflight, 'label': label})
    try:
        result = await session().call_async('parallel.environment.set', pending['values'])
    except CommandError as exc:
        reason = exc.details.get('reason')
        if reason == 'preflight_failed':
            return                                      # the dialog showed it
        if reason == 'not_applied':
            text = self.tr('Local execution settings were not applied:') + '\n' + \
                str(exc.details.get('error') or exc.message.partition('\n')[2])
        else:                                           # refused before the preflight (busy, input)
            text = self.tr('Local execution settings were not applied:') + '\n' + exc.message
        if 'progress' in shown:
            shown['progress'].finish(text)
        else:
            await AsyncMessageBox().information(dialog, self.tr('Case Redistribution'), text)
        return
    finally:
        parallelOps.WINDOW_SEAM.reset(token)
        dialog._pendingApply = None
        dialog.setApplying(False)
    progressDialog = shown['progress']
    if result['outcome'] == 'applied_not_generated':
        progressDialog.finish(self.tr(
            'Local execution settings were applied. The case has not been generated yet, '
            'so it will be decomposed when the calculation starts.'))
    else:
        progressDialog.finish(self.tr('Local execution settings were applied.'))


MainWindow._updateParallelEnvironmentLocal = MainWindow._updateParallelEnvironment
MainWindow._updateParallelEnvironment = MainWindow._MainWindow_updateParallelEnvironment_routed = _MainWindow_updateParallelEnvironment_routed


# R-MW Q4 (owner decision 2026-11-19): the regions dialog of the window's routed Fluent import
# continues the import through mesh.import.continue (its OK calls the operation, which writes
# constant/cellZonesToRegions and runs the conversion). The window's answers open the dialog as before
# (fluentRegionsLocal); the import keeps what the conversion needs on the host
# (mesh_import_host._waitingImport), and the dialog's accepted signal runs the conversion only when OK
# took the former path (no waiting import on the host); a dialog continued through the operation does
# not run it twice. Cancel is unchanged. Appended so no register-cited line moves.
_FLUENT_REGIONS_LOCAL_RMW = _RoutedWindowAnswersVF4.fluentRegions


async def _RoutedWindowAnswers_fluentRegions_rmw(self, meshManager, cellZones):
    outcome = await _FLUENT_REGIONS_LOCAL_RMW(self, meshManager, cellZones)
    w = self._window
    part = getattr(w, '_meshImportHost', None)
    dialog = getattr(w, '_dialog', None)
    if outcome != 'waiting' or part is None or dialog is None or not _meshCommandsVF4(w):
        return outcome
    dialog.accepted.disconnect()            # the former lambda: w._cellZonesToRegions(meshManager)

    def accepted():
        if not getattr(dialog, '_continuedByOperation', False):
            w._cellZonesToRegions(meshManager)

    dialog.accepted.connect(accepted)
    part._waitingImport = (meshManager, dict(cellZones))
    return outcome


_RoutedWindowAnswers_fluentRegions_rmw.__wrapped__ = _FLUENT_REGIONS_LOCAL_RMW
_RoutedWindowAnswersVF4.fluentRegionsLocal = _FLUENT_REGIONS_LOCAL_RMW
_RoutedWindowAnswersVF4.fluentRegions = _RoutedWindowAnswers_fluentRegions_rmw


# DMPHYS A1 (owner rule 2026-11-19), at the tail so no cited line moves (FF-H712): when a project
# opens, a stored rigid-body Newmark beta OpenFOAM 13 would silently replace (Newmark.C:51-57) is
# flagged in a non-modal notice with the value v13 would use; every other stored value loads and
# saves unchanged (view/setup/dynamic_mesh/physics_notice.py).
_MainWindow_projectOpened_unflagged = MainWindow._projectOpened


def _flagStoredDynamicMesh(window):
    try:
        from foamflow.view.setup.dynamic_mesh.physics_notice import flag_stored_refusals
        flag_stored_refusals(window)
    except Exception:
        logger.debug('dynamic-mesh open notice failed', exc_info=True)


def _projectOpenedFlagged(self):
    out = _MainWindow_projectOpened_unflagged(self)
    QTimer.singleShot(0, self, lambda: _flagStoredDynamicMesh(self))
    return out


_projectOpenedFlagged.__wrapped__ = _MainWindow_projectOpened_unflagged
MainWindow._projectOpened = _projectOpenedFlagged


# LS-2 (owner answer 2026-11-19), at the tail so no cited line moves (FF-H712): a stored linear
# solver / preconditioner pair OpenFOAM 13 does not run for the group's matrix in this case is
# flagged when a project opens (a non-modal notice naming the group, why and what to pick) and
# refused at Save until it is changed by hand; Run refuses it at generation
# (services/setup_api/rules.generation_refusals). The pair is never converted.
_MainWindow_projectOpened_beforeLinearSolverPairs = MainWindow._projectOpened


def _flagStoredLinearSolverPairs(window):
    try:
        from foamflow.view.solution.numerical_conditions.linear_solver_notice import flag_stored_pairs
        flag_stored_pairs(window)
    except Exception:
        logger.debug('linear solver pair open notice failed', exc_info=True)


def _projectOpenedFlaggingPairs(self):
    out = _MainWindow_projectOpened_beforeLinearSolverPairs(self)
    QTimer.singleShot(0, self, lambda: _flagStoredLinearSolverPairs(self))
    return out


_projectOpenedFlaggingPairs.__wrapped__ = _MainWindow_projectOpened_beforeLinearSolverPairs
MainWindow._projectOpened = _projectOpenedFlaggingPairs

_MainWindow_saveProject_beforeLinearSolverPairs = MainWindow._saveProject


async def _saveProjectRefusingPairs(self) -> bool:
    try:
        from foamflow.view.solution.numerical_conditions.linear_solver_notice import (
            STORED_PAIR_SAVE_REFUSED, stored_pair_text)
        text = stored_pair_text(STORED_PAIR_SAVE_REFUSED)
    except Exception:
        logger.debug('linear solver pairs could not be checked before Save', exc_info=True)
        text = ''
    if text:
        await AsyncMessageBox().critical(self, self.tr('Save Refused'), text)
        return False
    return await _MainWindow_saveProject_beforeLinearSolverPairs(self)


_saveProjectRefusingPairs.__wrapped__ = _MainWindow_saveProject_beforeLinearSolverPairs
MainWindow._saveProject = _saveProjectRefusingPairs


# LS-3 (2026-11-19): Save As (File > Save Project As, the temp project's Save, the
# save-as when the window closes, File > Save As's copy) refuses a stored linear
# solver / preconditioner / smoother OpenFOAM 13 does not run, with the Save
# refusal's text and check (linear_solver_notice.stored_pair_text).
async def _refuseStoredLinearSolverPairs(window) -> bool:
    """True when a stored pair was refused (the box has been shown)."""
    try:
        from foamflow.view.solution.numerical_conditions.linear_solver_notice import (
            STORED_PAIR_SAVE_REFUSED, stored_pair_text)
        text = stored_pair_text(STORED_PAIR_SAVE_REFUSED)
    except Exception:
        logger.debug('linear solver pairs could not be checked before Save As', exc_info=True)
        text = ''
    if text:
        await AsyncMessageBox().critical(window, window.tr('Save Refused'), text)
        return True
    return False


_MainWindow_saveProjectAs_beforeLinearSolverPairs = MainWindow._saveProjectAs


async def _saveProjectAsRefusingPairs(self, closing=False):
    if await _refuseStoredLinearSolverPairs(self):
        return False
    return await _MainWindow_saveProjectAs_beforeLinearSolverPairs(self, closing)


_saveProjectAsRefusingPairs.__wrapped__ = _MainWindow_saveProjectAs_beforeLinearSolverPairs
MainWindow._saveProjectAs = _saveProjectAsRefusingPairs

_MainWindow_writeProjectAs_beforeLinearSolverPairs = MainWindow._writeProjectAs


async def _writeProjectAsRefusingPairs(self, path, progressDialog) -> bool:
    if await _refuseStoredLinearSolverPairs(self):
        progressDialog.close()
        return False
    return await _MainWindow_writeProjectAs_beforeLinearSolverPairs(self, path, progressDialog)


_writeProjectAsRefusingPairs.__wrapped__ = _MainWindow_writeProjectAs_beforeLinearSolverPairs
MainWindow._writeProjectAs = _writeProjectAsRefusingPairs


# FF-H1199 (step 4 S5): the status bar's solver label opens Solver Environment the way the menu does.
# Its click triggers Settings > Solver Environment (actionSolverEnvironment), so the label and the menu
# item take one path. Appended so the register-cited lines above do not move.
_MainWindow_refreshSolverEnvStatus_beforeMenuRoute = MainWindow._refreshSolverEnvStatus


def _refreshSolverEnvStatusRoutedToMenu(self):
    _MainWindow_refreshSolverEnvStatus_beforeMenuRoute(self)
    action = getattr(getattr(self, '_ui', None), 'actionSolverEnvironment', None)
    if action is None:
        return
    for label in self.statusBar().findChildren(QLabel):
        if label.text().startswith('\u25cf OpenFOAM'):
            label.mousePressEvent = lambda _event, a=action: a.trigger()


_refreshSolverEnvStatusRoutedToMenu.__wrapped__ = _MainWindow_refreshSolverEnvStatus_beforeMenuRoute
MainWindow._refreshSolverEnvStatus = _refreshSolverEnvStatusRoutedToMenu


# FF-0462 (one code path, 2026-11-20): the window's own settings and the mesh load of a project open go
# through their operations. Closing the window stores its rectangle, maximised state and Classic splitter
# sizes with app_settings.main_window_layout.set; choosing a mesh folder or file stores it with
# app_settings.recent_mesh_directory.set; a project that opens with a polyMesh and no mesh in the store
# loads it with mesh.import.load (one store transaction, as the import's load step), the progress dialog's
# Cancel and the timeout as before. The call lines above changed in place (FF-H712: no cited line moves).
def _rectFF0462(rect) -> dict:
    return {'x': int(rect.x()), 'y': int(rect.y()), 'width': int(rect.width()), 'height': int(rect.height())}


def _windowLayoutSetFF0462(values, quiet=False):
    """app_settings.main_window_layout.set; a refusal is logged, never stops the close."""
    from foamflow.commands import CommandError, session
    try:
        return session().call('app_settings.main_window_layout.set', {'values': dict(values)})
    except CommandError as err:
        (logger.debug if quiet else logger.warning)('Window layout not stored: %s', err.message)
        return None


def _recentMeshDirectorySetFF0462(path):
    """app_settings.recent_mesh_directory.set; a refusal is logged, the import goes on."""
    from foamflow.commands import CommandError, session
    try:
        return session().call('app_settings.recent_mesh_directory.set', {'path': str(path)})
    except CommandError as err:
        logger.warning('Recent mesh folder not stored: %s', err.message)
        return None


async def _meshLoadStepFF0462(loader):
    """mesh.import.load with the window's loader (its progress dialog shows the loader's steps).
    A cancel of the step is the asyncio cancel _runCancelableLoad waits for."""
    from foamflow.commands import CommandError
    try:
        return await _meshStepAsyncVF4('mesh.import.load', {'loader': loader})
    except CommandError as err:
        if err.code == 'cancelled':
            raise asyncio.CancelledError() from None
        raise


_MainWindow_runCancelableLoadLocal = MainWindow._runCancelableLoad


async def _runCancelableLoadFF0462(self, progressDialog, coro, transactional=False) -> bool:
    """``transactional``: ``coro`` is the PolyMeshLoader whose loadMesh rebuilds the store; it runs as
    mesh.import.load (the operation holds the transaction). Otherwise as before."""
    if not transactional:
        return await _MainWindow_runCancelableLoadLocal(self, progressDialog, coro)
    loader = coro
    if not _meshCommandsVF4(self):
        return await _MainWindow_runCancelableLoadLocal(self, progressDialog, loader.loadMesh(), True)
    return await _MainWindow_runCancelableLoadLocal(self, progressDialog, _meshLoadStepFF0462(loader))


_runCancelableLoadFF0462.__wrapped__ = _MainWindow_runCancelableLoadLocal
MainWindow._runCancelableLoadLocal = _MainWindow_runCancelableLoadLocal
MainWindow._runCancelableLoad = _runCancelableLoadFF0462


# FF-0511 (2026-11-21; module tail): a refusal of the routed slots above that call ``execute`` (or
# ``call_async``) themselves is told through the main window's one refusal notice
# (commands.shell.host.refused, FF-0468), which also logs it; it reached only the debug log.
# Appended so no cited line moves (FF-H712).
def _tellRefused(op, error, log=None):
    from foamflow.commands.shell import host as _refusalHost
    return _refusalHost.refused(op, error, log)


# HO3 G2/G8/G9 (2026-12-06; module tail, so no cited line moves, FF-H712): the FoamMesh file (.foammesh)
# import -- File > Load Mesh > FoamMesh file (first entry), a drop on the window, the command line and
# Mesh > FoamMesh Import Summary. The other formats keep their path (_runMeshImport hands them on).
from foamflow.view.main_window import foammesh_import_window as _foammeshImportWindow  # noqa: E402

_foammeshImportWindow.install(MainWindow, WindowImportAnswers)


# R11.8 F4 (MCP pass on 1.1.0, 2026-12-13; module tail, so no cited line moves, FF-H712): the end of a run a
# command started (services/run_starter.py: a job of the command session -- local API, MCP) shows no modal
# "Calculation Terminated" box. That box held every later API call (busy, modal_dialog) although the run had
# ended; the caller reads the end from the run's job and run.page.status. The window still shows the end:
# the same sentence in its status bar. A person's run keeps the modal message.
# The slot itself (MainWindow._solverStatusChanged) is left as the class body made it: a slot assigned after
# the class is built is not in the window's meta-object, and the window did not start with it (the live API
# test stalled). The box this module opens is chosen here instead: its AsyncMessageBox answers the
# 'Calculation Terminated' box of a command run in the status bar.
END_MESSAGE_MS = 15000
RUN_END_TITLE = 'Calculation Terminated'


class _RunEndMessageBox(AsyncMessageBox):
    """main_window's message box: the run-end box of a run a command started goes to the status bar."""

    def information(self, parent, title, text, *args, **kwargs):
        from foamflow.services import run_starter
        tr = getattr(parent, 'tr', None)
        if (callable(tr) and title == tr(RUN_END_TITLE) and hasattr(parent, 'statusBar')
                and run_starter.by_command()):
            parent.statusBar().showMessage(text, END_MESSAGE_MS)
            answered = asyncio.get_running_loop().create_future()
            answered.set_result(QMessageBox.StandardButton.Ok)
            return answered
        return super().information(parent, title, text, *args, **kwargs)


AsyncMessageBox = _RunEndMessageBox


# ==== R11.8 FF-0984 (2026-12-13; module tail, FF-H712) ===================================================
# The loading overlay hides at the end of every in-place project switch (_projectOpened's finally):
# the window's command host learns there that the switch a command started has ended.
_hideLoadingOverlayWithoutHost = MainWindow.hideLoadingOverlay


def _hideLoadingOverlayEndsSwitch(self):
    _hideLoadingOverlayWithoutHost(self)
    hostObject = getattr(self, '_windowCommandHost', None)
    if hostObject is not None:
        try:
            hostObject.switchEnded()
        except Exception:  # noqa: BLE001 - the window is loaded; the status keeps 'switching'
            logger.warning('the project switch status could not be updated', exc_info=True)


_hideLoadingOverlayEndsSwitch.__wrapped__ = _hideLoadingOverlayWithoutHost
MainWindow.hideLoadingOverlay = _hideLoadingOverlayEndsSwitch
# ==== end of the R11.8 FF-0984 block ======================================================================


# R11.8 FF-0985 (2026-12-13; module tail, FF-H712): the warning and critical boxes of a project action a
# command started (Save Failed, Cannot save here, Directory Not Empty, a load's Save Failed) go to the
# status bar and window.project.status instead of a modal (window_host.commandErrorBox). A person's action
# and every question box are unchanged.
from foamflow.view.main_window import window_host as _windowHostFF0985  # noqa: E402

AsyncMessageBox = _windowHostFF0985.commandErrorBox(AsyncMessageBox)


# R11.19 D-MODAL (r1119-c, 2026-12-17; module tail, FF-H712, so no cited line moves): the field notices
# ("Initial Field Could Not Be Read") are informational -- phase_properties_euler.py
# `_noticePopulationBalanceGoverns` calls them "a queued notice, not a dialog" -- but `_showFieldNotices`
# showed a MODAL QMessageBox.warning, so the window had an active modal widget and every API/MCP call
# answered busy until a person closed it (titaniaSynthesis, titaniaSynthesisSurface). The notice is now ONE
# non-modal box (project_recovery.showNotice) that later notices extend; a message it already shows is not
# repeated (one Generate builds phaseProperties several times) and every text is logged.
def _showFieldNoticesNonModal(self):
    if not self._fieldNotices:
        return
    messages, self._fieldNotices = self._fieldNotices, []
    box = getattr(self, '_fieldNoticeBox', None)
    shown = getattr(self, '_fieldNoticeShown', None)
    if box is None or not box.isVisible() or shown is None:
        shown = []
    fresh = []
    for message in messages:
        if message not in shown and message not in fresh:
            fresh.append(message)
    if not fresh:
        return
    for message in fresh:
        logger.warning('Field notice shown (non-modal): %s', message)
    shown.extend(fresh)
    self._fieldNoticeShown = shown
    text = '\n\n'.join(shown)
    if box is not None and box.isVisible():
        box.setText(text)
        return
    self._fieldNoticeBox = showNotice(self, self.tr('Initial Field Could Not Be Read'), text)


MainWindow._showFieldNotices = _showFieldNoticesNonModal


async def _prepareParallelAfterMeshLoad():
    """With np > 1 the local MPI workspace is prepared after a mesh load. A fresh import has no time folder
    yet (the fields come at Initialize), so the decomposition cannot be verified then; a failed preparation
    no longer fails the load (that deleted the new mesh and left Boundary Conditions greyed). The workspace
    stays stale and Run prepares it again."""
    if Project.instance().np <= 1:
        return
    try:
        result = await ParallelWorkspaceService.refresh()
    except Exception:
        logger.exception('Parallel workspace preparation after the mesh load failed; Run prepares it again')
        return
    if not result.success:
        logger.warning('Parallel workspace not prepared after the mesh load (%s); Run prepares it again',
                       result.message)
        ParallelWorkspaceService.invalidate('Mesh was loaded; the parallel workspace is prepared at Run.')


# The CPU and RAM meters (2026-12-19; module tail, FF-H712, so no cited line moves): FoamMesh's title-bar
# meters, ported. MainWindow builds them at the end of __init__ (view/main_window/resource_meters.py) with
# View > Show resource usage; the title row places them left of the minimise button, or under the native
# caption in the menu bar's right-hand corner. The local API reads them through window.resource_usage.
_initWithoutResourceMeters = MainWindow.__init__


def _initWithResourceMeters(self, *args, **kwargs):
    _initWithoutResourceMeters(self, *args, **kwargs)
    try:
        from foamflow.view.main_window import resource_meters as _resourceMeters
        _resourceMeters.install(self)
    except Exception:  # noqa: BLE001 - the window works without its meters
        logger.exception('the CPU and RAM meters were not installed')


def _resourceMetersOf(self):
    """The CPU and RAM meters, or None."""
    return getattr(self, '_resourceMeters', None)


_initWithResourceMeters.__wrapped__ = _initWithoutResourceMeters
MainWindow.__init__ = _initWithResourceMeters
MainWindow.resourceMeters = _resourceMetersOf


# Inside an Erevnaa.AI tab (handover "one tab behaviour", 2026-12-19; module tail, no cited line moves):
# with EREVNAA_HOSTED set the window starts neither minimised nor maximised, on the tab's rectangle
# (EREVNAA_HOST_RECT) or at the default size on the primary screen, never at the saved standalone
# geometry; closing stores no rectangle and no maximised state (the standalone ones stay as they were),
# the splitter sizes still. Without the variable nothing changes.
#: The size a hosted window starts at when the tab's rectangle is not known (the settings' default).
HOSTED_DEFAULT_SIZE = (1280, 770)


def hostedStartGeometry(window) -> None:
    """Drop the saved maximised state and put the window on the tab (or centred on the primary screen)."""
    from PySide6.QtCore import QRect
    from foamflow.core_utils import hosting
    window.setWindowState(window.windowState()
                          & ~(Qt.WindowState.WindowMaximized | Qt.WindowState.WindowMinimized))
    found = hosting.hostAreaLogical()
    if found is None:
        return
    area, screen = found
    if hosting.hostRect() is not None:
        window.setGeometry(area)
        return
    display = screen.availableGeometry() if screen is not None else area
    width = min(HOSTED_DEFAULT_SIZE[0], display.width())
    height = min(HOSTED_DEFAULT_SIZE[1], display.height())
    x, y = hosting.centredTopLeft((display.x(), display.y(), display.width(), display.height()),
                                  (width, height))
    window.setGeometry(QRect(x, y, width, height))


_initUnhosted = MainWindow.__init__


def _initHosted(self, *args, **kwargs):
    _initUnhosted(self, *args, **kwargs)
    from foamflow.core_utils.hosting import isHosted
    if isHosted():
        try:
            hostedStartGeometry(self)
        except Exception:  # noqa: BLE001 - Erevnaa.AI sizes the window into its tab anyway
            logger.exception('the hosted start geometry was not set')


_windowLayoutSetUnhosted = _windowLayoutSetFF0462


def _windowLayoutSetFF0462(values, quiet=False):  # noqa: F811
    """As before; inside an Erevnaa.AI tab without the window's rectangle and maximised state."""
    from foamflow.core_utils.hosting import isHosted
    if isHosted():
        values = {k: v for k, v in dict(values).items() if k not in ('geometry', 'maximized')}
        if not values:
            return None
    return _windowLayoutSetUnhosted(values, quiet=quiet)


_initHosted.__wrapped__ = _initUnhosted
_windowLayoutSetFF0462.__wrapped__ = _windowLayoutSetUnhosted
MainWindow.__init__ = _initHosted


# R11.24 S (start-up "Not Responding"), at the tail so no cited line moves (FF-H712): in a
# non-Classic layout _restoreShellLayout restored the QtAds state (1.5 s measured) and then
# re-placed the Region-C outputs with ShellController.apply (1.5-2.3 s) in the same timer
# callback, a 3-4 s stretch with no window message pumped. apply now runs in its own turn,
# 30 ms later, and the Region-C focus (residuals while a case runs, else the mesh view) is
# set again after it, as it was when both ran together.
def _applyShellThenFocus(window):
    window._shell.apply(window._shell.state())
    if (window._caseManager.currentCaseName() is not None
            and window._caseManager.isRunning()):
        window.showResiduals()
    else:
        window.showRendering()


# Show the steps a connected program makes (2026-12-20; module tail, FF-H712, so no cited line moves):
# planning/MCP_SHOW_STEPS_PLAN_2026-12-20.md. MainWindow installs the show-steps controller the local API's
# runner hands its calls to (view/main_window/show_steps/controller.py) and View > Show steps made by a connected
# program (show_steps/menu.py) at the end of __init__.
_initWithoutShowSteps = MainWindow.__init__


def _initWithShowSteps(self, *args, **kwargs):
    _initWithoutShowSteps(self, *args, **kwargs)
    try:
        from foamflow.view.main_window.show_steps import controller as _showStepsController
        from foamflow.view.main_window.show_steps import menu as _showStepsMenu
        _showStepsController.install(self)
        _showStepsMenu.install(self)
    except Exception:  # noqa: BLE001 - the window works without the show
        logger.exception('the show-steps controller was not installed')


_initWithShowSteps.__wrapped__ = _initWithoutShowSteps
MainWindow.__init__ = _initWithShowSteps


# R11.26 (live check 2026-12-20; module tail, FF-H712): the Results outline follows the stores. A surface made,
# changed or removed, or a graphic removed, by the local API stayed out of (or in) the outline until its next
# refresh: only GraphicsDB's added / updated were heard. Queued and coalesced, so a delete that is announced
# before the store drops the object, and a change of many surfaces, end in one refresh.
_RESULTS_REFRESH_MS = 50
_connectWithoutResultsStores = MainWindow._connectSignalsSlots
_disconnectWithoutResultsStores = MainWindow._disconnectSignalsSlots


def _resultsStoreSignals():
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    db = ScaffoldsDB()
    return db.scaffoldAdded, db.scaffoldUpdated, db.removingScaffold, GraphicsDB().removingReport


def _connectWithResultsStores(self):
    _connectWithoutResultsStores(self)
    for signal in _resultsStoreSignals():
        signal.asyncConnect(self._resultsStoreChanged)


def _disconnectWithResultsStores(self):
    _disconnectWithoutResultsStores(self)
    for signal in _resultsStoreSignals():
        signal.disconnect(self._resultsStoreChanged)


async def _resultsStoreChanged(self, _uuid):
    if getattr(self, '_resultsRefreshQueued', False):
        return
    self._resultsRefreshQueued = True
    QTimer.singleShot(_RESULTS_REFRESH_MS, self, self._refreshResultsOutline)


def _refreshResultsOutline(self):
    self._resultsRefreshQueued = False
    page = self._visualResultsPage.widget
    if page is not None and not getattr(page, '_disposed', False):
        page._populate()


_connectWithResultsStores.__wrapped__ = getattr(_connectWithoutResultsStores, '__wrapped__', _connectWithoutResultsStores)
_disconnectWithResultsStores.__wrapped__ = getattr(_disconnectWithoutResultsStores, '__wrapped__', _disconnectWithoutResultsStores)
MainWindow._connectSignalsSlots = _connectWithResultsStores
MainWindow._disconnectSignalsSlots = _disconnectWithResultsStores
MainWindow._resultsStoreChanged = _resultsStoreChanged
MainWindow._refreshResultsOutline = _refreshResultsOutline
