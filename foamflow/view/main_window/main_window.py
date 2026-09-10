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

from foamflow.app import app
from foamflow.base.cache_manager import CacheManager
from foamflow.base.graphic.graphics_db import GraphicsDB
from foamflow.base.monitor.monitor import MonitorManager
from foamflow.base.model.model import ModelManager
from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
from foamflow.case_manager import LiveCase
from foamflow.coredb import coredb
from foamflow.coredb.app_settings import AppSettings
from foamflow.coredb.filedb import FileDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.project import Project
from foamflow.mesh.mesh_manager import MeshManager, MeshType
from foamflow.openfoam import parallel
from foamflow.openfoam.boundary_conditions import boundary_condition as boundaryConditionNotices
from foamflow.openfoam.constant.cell_zones_to_regions import CellZonesToRegions
from foamflow.openfoam.constant.region_properties import RegionProperties
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.openfoam.openfoam_reader import OpenFOAMReader
from foamflow.openfoam.polymesh.polymesh_loader import PolyMeshLoader
from foamflow.services.parallel_workspace_service import ParallelWorkspaceService
from foamflow.services.workflow_state_service import WorkflowStateService
from foamflow.solver_status import SolverStatus
from foamflow.view.dock_widgets.chart_dock import ChartDock
from foamflow.view.dock_widgets.console_dock import ConsoleDock
from foamflow.services.environment_warmup import EnvironmentWarmup
from foamflow.view.theming import status_colors
from foamflow.view.dock_widgets.monitor_dock import MonitorDock
from foamflow.view.dock_widgets.plot_dock import PlotDock
from foamflow.view.dock_widgets.rendering_dock import RenderingDock
from foamflow.view.main_window.menu.mesh.poly_meshes_dialog import PolyMeshesDialog
from foamflow.view.main_window.menu.settings.settings_solver_environment_dialog import SettingsSolverEnvironmentDialog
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
from .fluent_regions_dialog import FluentRegionsDialog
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


class MainWindow(QMainWindow, DialogManagerMixin):
    def __init__(self):
        super().__init__()
        self._ui = Ui_MainWindow()
        self._ui.setupUi(self)

        self.setWindowIcon(flowAppProperties.icon())

        self._project = Project.instance()
        self._caseManager = WorkflowAPIFacade.instance().case_manager
        # self._caseManager.load()

        # 10MB(=10,485,760=1024*1024*10)
        self._handler = RotatingFileHandler(self._project.path/'log.txt', maxBytes=10485760, backupCount=5)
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
        self._ui.splitter.setChildrenCollapsible(False)
        self._ui.splitter.widget(0).setMinimumWidth(190)
        self._ui.formView.setMinimumWidth(340)
        self._dockView.setMinimumWidth(420)
        self._ui.splitter.setStretchFactor(0, 0)
        self._ui.splitter.setStretchFactor(1, 0)
        self._ui.splitter.setStretchFactor(2, 1)

        self._consoleDock = ConsoleDock()
        self._renderingDock = RenderingDock()
        self._chartDock = ChartDock()
        self._monitorDock = MonitorDock()

        self._dockView.addCentralDockWidget(self._renderingDock)
        self._dockView.addDockWidget(self._consoleDock)
        self._dockView.addDockWidget(self._chartDock)
        self._dockView.addDockWidget(self._monitorDock)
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

        # Solver-environment readiness (kept warm from startup so Run is instant).
        self._ofVersion = None
        self._ofWarm = False
        self._setupEnvironmentWarmup()

        # OEM variants with analytics disabled don't need this entry.
        self._ui.actionPrivacySettings.setVisible(Analytics().configured)

        self._setupShortcuts()

        self._connectSignalsSlots()

        geometry = AppSettings.getLastMainWindowGeometry()
        # Fit against the screen the saved geometry sits on, not the multi-monitor
        # union — see getFit(). Falls back to primary if the saved rect is off-screen.
        screen = app.qApplication.screenAt(geometry.center()) or app.qApplication.primaryScreen()
        display = screen.availableGeometry()
        fit = getFit(geometry, display)
        self.setGeometry(fit)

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
        container.setMinimumWidth(190)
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
        self._ui.splitter.setSizes(
            self._clampShellSizes(saved or defaults, width))
        self._dockView.restoreLayout()
        # Permanent Region-C outputs are shell chrome, not optional tool
        # windows.  Older/incomplete QtAds state must never leave one closed.
        for dock in (
                self._renderingDock,
                self._consoleDock,
                self._chartDock,
                self._monitorDock):
            dock.toggleView(True)
        # Shell restoration also runs on the no-project launch screen.  Querying
        # CaseManager.isRunning() before a case exists dereferences None.
        if (self._caseManager.currentCaseName() is not None
                and self._caseManager.isRunning()):
            self._dockView.focusDock(self._chartDock)
        else:
            self.focusMeshTab()

    @staticmethod
    def _clampShellSizes(values, available):
        minimums = (190, 340, 420)
        if len(values) != 3 or not all(
                isinstance(value, int) and value > 0 for value in values):
            values = [220, 360 if available < 1600 else 420,
                      max(420, available - 640)]
        sizes = [max(minimums[i], int(values[i])) for i in range(3)]
        overflow = sum(sizes) - max(sum(minimums), available)
        for index in (0, 1):
            if overflow <= 0:
                break
            reduction = min(overflow, sizes[index] - minimums[index])
            sizes[index] -= reduction
            overflow -= reduction
        if overflow > 0:
            sizes[2] = max(minimums[2], sizes[2] - overflow)
        surplus = available - sum(sizes)
        if surplus > 0:
            sizes[2] += surplus
        return sizes

    def showLoadingOverlay(self, text=None):
        self._loadingOverlay.start(text)

    def hideLoadingOverlay(self):
        self._loadingOverlay.stop()

    def _swapLogHandler(self):
        """Point the rotating file log at the current project (its path may
        have changed after an in-place project switch)."""
        if self._handler is not None:
            logging.getLogger().removeHandler(self._handler)
            self._handler.close()
        self._handler = RotatingFileHandler(self._project.path / 'log.txt',
                                            maxBytes=10485760, backupCount=5)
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
            self._dockView.removeDockWidget(plotDock)
            plotDock.close()
        self._plotDocks.clear()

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
        self._dockView.focusDock(self._consoleDock)

    def renderingView(self):
        return self._renderingDock.widget().ensureView()

    def resultsViewportHost(self):
        return self._renderingDock.widget()

    def focusMeshTab(self):
        return self._dockView.focusDock(self._renderingDock)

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
        self._ui.menuFile.insertSeparator(self._ui.actionSave)

        self._ui.actionSave.triggered.connect(self._save)
        self._ui.actionSaveAs.triggered.connect(self._saveAs)
        self._ui.actionSaveProjectAs = QAction(self.tr('Save Project As...'), self)
        self._ui.actionSaveProjectAs.setShortcut('Ctrl+Shift+S')
        self._ui.actionSaveProjectAs.triggered.connect(self._saveProjectAs)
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

        self._ui.actionParallelEnvironment.triggered.connect(self._openParallelEnvironmentDialog)

        self._setupThemeMenu()
        self._ui.actionSolverEnvironment.triggered.connect(self._openSolverEnvironmentDialog)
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
        if await self._saveCurrentPage():
            self._project.save()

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
        return self._dockView.outputVisible()

    def setResultsDockVisible(self, visible: bool) -> bool:
        """Show/hide the sibling output tabs in Region C."""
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
                self.tr(f'Converter not found.<br>'
                        f'Install <a href="{CCM_TO_FOAM_URL}">ccmToFoam</a> to convert StarCCM+ Mesh.'
                        f'(Linux only)</a>'))

    def _importGmsh(self):
        self._openMeshSelectionDialog(MeshType.GMSH, self.tr('Gmsh (*.msh)'))

    def _importIdeas(self):
        self._openMeshSelectionDialog(MeshType.IDEAS, self.tr('Ideas (*.unv)'))

    def _importNasaPlot3D(self):
        self._openMeshSelectionDialog(MeshType.NAMS_PLOT3D, self.tr('Plot3d (*.unv)'))

    @qasync.asyncSlot()
    async def _closeProjectActionHandler(self):
        await self._asyncClose(CloseType.CLOSE_PROJECT)

    @qasync.asyncSlot()
    async def _exitActionHandler(self):
        await self._asyncClose(CloseType.EXIT_APP)

    @qasync.asyncSlot()
    async def _newProject(self):
        app.pending_new_project = True
        app.pending_project_path = None
        if not await self._asyncClose(CloseType.CLOSE_PROJECT):
            app.clearPendingProjectAction()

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

            app.pending_project_path = projectPath
            app.pending_new_project = False
            return True

        if not await self._asyncClose(CloseType.CLOSE_PROJECT, selectProjectDirectory):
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
        for candidate in [directory, *directory.parents]:
            if FileDB.exists(candidate) and (candidate / 'local.cfg').is_file():
                return candidate
        return None

    def _tempProjectHasWorkToSave(self):
        try:
            if coredb.loaded() and coredb.CoreDB().hasMesh():
                return True
        except Exception:
            logger.debug('Unable to inspect temp project CoreDB mesh state', exc_info=True)

        facade = WorkflowAPIFacade.instance()
        return facade.has_poly_mesh() or facade.has_calculation_results()

    async def _asyncClose(self, closeType=CloseType.EXIT_APP, beforeClose=None):
        if not await self._saveCurrentPage():
            self._closeState = CloseState.NONE
            return False

        # Handle unsaved temp projects
        if self._project.isTempProject:
            if not self._tempProjectHasWorkToSave():
                self._cleanupTempOnClose = True
            else:
                reply = await AsyncMessageBox().question(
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
                    saved = await self._saveProjectAs()
                    if not saved:
                        self._closeState = CloseState.NONE
                        return False  # Save cancelled - stay open

                if reply == QMessageBox.Discard:
                    # Clean up temp directory after close
                    self._cleanupTempOnClose = True
                else:
                    self._cleanupTempOnClose = False

        elif self._project.isModified:
            confirm = await AsyncMessageBox().question(self, self.tr('Save Changed'),
                                                       self.tr('Do you want to save your changes?'),
                                                       QMessageBox.StandardButton.Ok
                                                       | QMessageBox.StandardButton.Cancel
                                                       | QMessageBox.StandardButton.Discard)
            if confirm == QMessageBox.StandardButton.Ok:
                await self._save()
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

        # Clean up temp directory if discarding
        import shutil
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

        AppSettings.updateLastMainWindowGeometry(self.geometry())

        self._disconnectSignalsSlots()

        self._caseManager.clear()
        await Project.close()

        # Remove temp directory after project is closed
        if temp_path:
            try:
                shutil.rmtree(temp_path, ignore_errors=True)
            except Exception:
                logger.exception('Failed to remove temp project directory: %s', temp_path)

        try:
            AppSettings.setShellSplitterSizes(self._ui.splitter.sizes())
        except Exception:
            logger.debug('Could not persist shell splitter sizes', exc_info=True)
        self._dockView.close()

        self._closeState = CloseState.CLOSING

        app.quit()

        return True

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
        self._dialog = ParallelEnvironmentDialog(self, parallel.getEnvironment())
        self._dialog.accepted.connect(self._updateParallelEnvironment)
        self._dialog.show()
        self._dialog.raise_()
        self._dialog.activateWindow()

    @qasync.asyncSlot()
    async def _scaleMesh(self):
        if not await self._confirmToReplaceMesh():
            return

        try:
            self._caseManager.deleteCalculationResults()
        except PermissionError:
            await AsyncMessageBox().information(self, self.tr('Permission Denied'),
                                                self.tr('The project directory is open by another program.'))
            return

        progressDialog = ProgressDialog(self, self.tr('Mesh Scaling'))
        progressDialog.open()

        try:
            progressDialog.setLabelText(self.tr('Scaling the mesh.'))
            if await MeshManager().scale(*self._dialog.data()):
                progressDialog.finish(self.tr('Mesh scaling failed.'))
                return

            # Workaround to give some time for QT to set up timer or event loop.
            # This workaround is not necessary on Windows because BARAM for Windows
            #     uses custom-built VTK that is compiled with VTK_ALLOWTHREADS
            await asyncio.sleep(0.1)

            loader = PolyMeshLoader()
            loader.progress.connect(progressDialog.setLabelText)
            await loader.loadVtk()

            progressDialog.finish(self.tr('Mesh scaling is complete'))
        except Exception as ex:
            logger.info(ex, exc_info=True)
            progressDialog.finish(self.tr('Error occurred:\n' + str(ex)))

    @qasync.asyncSlot()
    async def _translateMesh(self):
        if not await self._confirmToReplaceMesh():
            return

        try:
            self._caseManager.deleteCalculationResults()
        except PermissionError:
            await AsyncMessageBox().information(self, self.tr('Permission Denied'),
                                                self.tr('The project directory is open by another program.'))
            return

        progressDialog = ProgressDialog(self, self.tr('Mesh Translation'))
        progressDialog.open()

        try:
            progressDialog.setLabelText(self.tr('Translating the mesh.'))
            if await MeshManager().translate(*self._dialog.data()):
                progressDialog.finish(self.tr('Mesh translation failed.'))
                return

            # Workaround to give some time for QT to set up timer or event loop.
            # This workaround is not necessary on Windows because BARAM for Windows
            #     uses custom-built VTK that is compiled with VTK_ALLOWTHREADS
            await asyncio.sleep(0.1)

            loader = PolyMeshLoader()
            loader.progress.connect(progressDialog.setLabelText)
            await loader.loadVtk()

            progressDialog.finish(self.tr('Mesh translation is complete'))
        except Exception as ex:
            logger.info(ex, exc_info=True)
            progressDialog.finish(self.tr('Error occurred:\n' + str(ex)))

    @qasync.asyncSlot()
    async def _rotateMesh(self):
        if not await self._confirmToReplaceMesh():
            return

        try:
            self._caseManager.deleteCalculationResults()
        except PermissionError:
            await AsyncMessageBox().information(self, self.tr('Permission Denied'),
                                                self.tr('The project directory is open by another program.'))
            return

        progressDialog = ProgressDialog(self, self.tr('Mesh Rotation'))
        progressDialog.open()

        try:
            progressDialog.setLabelText(self.tr('Rotating the mesh.'))
            if await MeshManager().rotate(*self._dialog.data()):
                progressDialog.finish(self.tr('Mesh rotation failed.'))
                return

            # Workaround to give some time for QT to set up timer or event loop.
            # This workaround is not necessary on Windows because BARAM for Windows
            #     uses custom-built VTK that is compiled with VTK_ALLOWTHREADS
            await asyncio.sleep(0.1)

            loader = PolyMeshLoader()
            loader.progress.connect(progressDialog.setLabelText)
            await loader.loadVtk()

            progressDialog.finish(self.tr('Mesh rotation is complete'))
        except Exception as ex:
            logger.info(ex, exc_info=True)
            progressDialog.finish(self.tr('Error occurred:\n' + str(ex)))

    @qasync.asyncSlot()
    async def _updateParallelEnvironment(self):
        environment = self._dialog.environment()
        numCores = environment.np()
        oldEnvironment = parallel.getEnvironment()
        oldMetadata = WorkflowStateService.load_metadata()

        progressDialog = ProgressDialog(self._dialog, self.tr('Case Redistribution'))
        progressDialog.open()
        try:
            parallel.setEnvironment(environment)
            ParallelWorkspaceService.invalidate(
                f'Local MPI process count changed from {oldEnvironment.np()} to {numCores}.'
            )
            if WorkflowAPIFacade.instance().has_poly_mesh() and numCores > 1:
                progressDialog.setLabelText(self.tr('Preparing and verifying local MPI workspace'))
                result = await ParallelWorkspaceService.refresh()
                if not result.success:
                    raise RuntimeError(result.message)
            progressDialog.finish(self.tr('Local execution settings were applied.'))
        except Exception as exc:
            # Keep the previous verified configuration active when applying a
            # replacement fails.  Redistribution itself performs data rollback.
            parallel.setEnvironment(oldEnvironment)
            WorkflowStateService.save_metadata(oldMetadata)
            WorkflowStateService.write_state_trace()
            progressDialog.finish(self.tr('Local execution settings were not applied:\n') + str(exc))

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
            ModelManager.energyModelOn()

        # Opening/rebuilding an already-saved project must not rewrite its
        # original config; that auto-save is what silently mutated originals on
        # open. Persist only when not suppressed (i.e. explicit mesh import, or a
        # temp/new project where there is no original to protect).
        if not getattr(self, '_suppressOriginalWrite', False):
            self._project.save()
        # self._ui.menuMesh.setEnabled(True)
        # self._ui.menuParallel.setEnabled(True)
        self._navigatorView.updateEnabled()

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

        if status == SolverStatus.ENDED and liveStatusChanged:
            await AsyncMessageBox().information(self, self.tr('Calculation Terminated'),
                                                self.tr('Calculation is terminated.'))

    @qasync.asyncSlot()
    async def _projectOpened(self):
        self._setTerminalCaseAvailable(True)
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
            self._dockView.focusDock(self._chartDock)
        else:
            targetMenu = MenuItem.MENU_SETUP_GENERAL.value
            self._navigatorView.setCurrentMenu(targetMenu)
            self.focusMeshTab()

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
                await GraphicsDB().load()

                loader = PolyMeshLoader()
                loader.progress.connect(progressDialog.setLabelText)
                await self._runCancelableLoad(progressDialog, loader.loadVtk())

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
                if await self._runCancelableLoad(progressDialog, loader.loadMesh(), transactional=True):
                    # Persist the rebuilt mesh only for temp/new/recovery projects;
                    # never write an already-saved project's original on open.
                    if not self._suppressOriginalWrite:
                        self._project.fileDB().saveCoreDB()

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
                    await asyncio.wait_for(task, self.MESH_LOAD_TIMEOUT_SECONDS)
            else:
                await asyncio.wait_for(task, self.MESH_LOAD_TIMEOUT_SECONDS)
            return True
        except asyncio.TimeoutError:
            logger.error('Case loading timed out after %ss; aborting to avoid a hang',
                         self.MESH_LOAD_TIMEOUT_SECONDS)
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
            text = f'  \U0001F7E2 OpenFOAM v{version} ({mode_text}) — ready  '
            color = status_colors.success()
        else:
            text = f'  \U0001F7E1 OpenFOAM v13 ({mode_text}) — warming…  '
            color = status_colors.warning()
        statusLabel = QLabel(text)
        statusLabel.setStyleSheet(f'QLabel {{ color: {color}; font-weight: bold; padding: 2px 8px; }}')
        statusLabel.setCursor(Qt.CursorShape.PointingHandCursor)
        statusLabel.setToolTip('Click to open Solver Environment settings')
        statusLabel.mousePressEvent = lambda _: self._openSolverEnvironmentDialog()
        self.statusBar().addPermanentWidget(statusLabel)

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
            self._consoleDock.widget().append(f'── {text}')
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
    async def _saveProjectAs(self):
        """
        Show Save Project dialog and promote temp/copy project.
        Returns True if save succeeded, False if cancelled or failed.
        """
        directory = QFileDialog.getExistingDirectory(
            self,
            self.tr('Choose Location for FoamFlow Project'),
            str(Path.home()),
            QFileDialog.ShowDirsOnly
        )

        if not directory:
            return False  # User cancelled

        project_name, ok = QInputDialog.getText(
            self,
            self.tr('Project Name'),
            self.tr('Enter project name:'),
            text='MyProject'
        )

        if not ok or not project_name:
            return False  # User cancelled

        # Build project path with .foamflow suffix
        suffix = flowAppProperties.projectSuffix
        project_path = Path(directory) / f'{project_name}{suffix}'

        # Safety: block overwrite of non-empty existing directories
        if project_path.exists():
            contents = list(project_path.iterdir())
            if contents:
                await AsyncMessageBox().warning(
                    self,
                    self.tr('Directory Not Empty'),
                    self.tr(
                        f'The directory "{project_path.name}" already exists '
                        f'and is not empty.\n\n'
                        f'Please choose a different name or location.'
                    )
                )
                return False  # Block overwrite

        # Perform save
        success = await self._project.promoteToSaved(project_path)

        if success:
            self._updateWindowTitle()
            await AsyncMessageBox().information(
                self,
                self.tr('Project Saved'),
                self.tr(f'Project saved to:\n{project_path}')
            )
            return True
        else:
            await AsyncMessageBox().critical(
                self,
                self.tr('Save Failed'),
                self.tr('Failed to save the project. Check permissions and disk space.')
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

    def _openSolverEnvironmentDialog(self):
        self._dialog = SettingsSolverEnvironmentDialog(self)
        self._dialog.open()

    @qasync.asyncSlot()
    async def _saveAsDirectorySelected(self, path):
        if await self._saveCurrentPage():
            progressDialog = ProgressDialog(self, self.tr('Save As'))
            progressDialog.open()

            progressDialog.setLabelText(self.tr('Saving project'))

            await WorkflowAPIFacade.instance().save_as(self._project.path, path, coredb.CoreDB().getRegions())
            await self._project.saveAs(path)
            progressDialog.close()

    def _openMeshSelectionDialog(self, meshType, fileFilter=None):
        self._dialog = QFileDialog(self, self.tr('Select Mesh Directory'),
                                   AppSettings.getRecentMeshDirectory(), fileFilter)
        self._dialog.fileSelected.connect(lambda file: self._meshFileSelected(file, meshType))
        # On Windows, finishing a dialog opened with the open method does not redraw the menu bar. Force repaint.
        self._dialog.finished.connect(self._ui.menubar.repaint)
        self._dialog.open()

    @qasync.asyncSlot()
    async def _openFOAMMeshSelected(self, directory):
        AppSettings.updateRecentMeshDirectory(str(directory))

        path = Path(directory)
        if len(RegionProperties.loadRegions(path)) > 1 and not await self._checkMultiRegionAvailability():
            return

        if not await self._confirmAndClearMeshFiles():
            return

        meshManager = MeshManager()
        progressDialog = ProgressDialog(self, self.tr('Mesh Importing'))

        try:
            progressDialog.open()

            progressDialog.setLabelText(self.tr('Copying files.'))
            await meshManager.importMeshFiles(path)

            removeVoidBoundaries(WorkflowAPIFacade.caseRoot())

            progressDialog.close()

            await self._loadMesh()
        except Exception as ex:
            self._deleteMeshFilesAndData()
            progressDialog.finish(self.tr('Mesh import failed:\n' + str(ex)))

    @qasync.asyncSlot()
    async def _polyMeshesSelected(self):
        if not await self._confirmAndClearMeshFiles():
            return

        progressDialog = ProgressDialog(self, self.tr('Mesh Importing'))

        try:
            progressDialog.open()

            progressDialog.setLabelText(self.tr('Copying files.'))
            await MeshManager().importPolyMeshes(self._dialog.data())

            removeVoidBoundaries(WorkflowAPIFacade.caseRoot())

            progressDialog.close()

            await self._loadMesh()
        except Exception as ex:
            self._deleteMeshFilesAndData()
            progressDialog.finish(self.tr('Mesh import failed:\n' + str(ex)))

    @qasync.asyncSlot()
    async def _meshFileSelected(self, file, meshType):
        AppSettings.updateRecentMeshDirectory(str(file))

        if not await self._confirmAndClearMeshFiles():
            return

        meshManager = MeshManager()
        progressDialog = ProgressDialog(self, self.tr('Mesh Importing'))

        try:
            progressDialog.open()

            progressDialog.setLabelText(self.tr('Converting the mesh.'))
            progressDialog.cancelClicked.connect(meshManager.cancel)
            progressDialog.showCancelButton()
            if meshType == MeshType.FLUENT:
                if await meshManager.waitCellZonesInfo(Path(file)):
                    progressDialog.close()

                    cellZones = CellZonesToRegions().loadCellZones()
                    if len(cellZones) > 1 or 'solid' in cellZones.values():
                        self._dialog = FluentRegionsDialog(self, cellZones)
                        self._dialog.accepted.connect(lambda: self._cellZonesToRegions(meshManager))
                        self._dialog.rejected.connect(meshManager.cancel)
                        self._dialog.open()
                    else:
                        CellZonesToRegions().setSingleCellZone(next(iter(cellZones))).write()
                        await self._cellZonesToRegions(meshManager)
                else:
                    self._deleteMeshFilesAndData()
                    progressDialog.finish(self.tr('Failed to extract cell zones.'))
            else:
                await meshManager.convertMesh(Path(file), meshType)
                removeVoidBoundaries(WorkflowAPIFacade.caseRoot())
                progressDialog.close()
                await self._loadMesh()
        except CanceledException:
            self._deleteMeshFilesAndData()
            progressDialog.close()
        except Exception as ex:
            self._deleteMeshFilesAndData()
            progressDialog.finish(self.tr('Mesh import failed:\n' + str(ex)))

    @qasync.asyncSlot()
    async def _cellZonesToRegions(self, meshManager):
        progressDialog = ProgressDialog(self, self.tr('Mesh Converting'))
        progressDialog.setLabelText(self.tr('Converting the mesh'))
        progressDialog.showCancelButton()
        progressDialog.cancelClicked.connect(meshManager.cancel)
        progressDialog.open()

        try:
            result = await meshManager.fulentCellZonesToRegions()
            if result == 0:
                removeVoidBoundaries(WorkflowAPIFacade.caseRoot())
                progressDialog.close()
                await self._loadMesh()
                return

            progressDialog.finish(self.tr('Failed to convert mesh.'))
        except CanceledException:
            pass
        except Exception as ex:
            progressDialog.finish(self.tr('Mesh Convert failed:\n' + str(ex)))

        self._deleteMeshFilesAndData()

    async def _loadMesh(self):
        progressDialog = ProgressDialog(self, self.tr('Mesh Loading'))
        progressDialog.open()

        # Workaround to give some time for QT to set up timer or event loop.
        # This workaround is not necessary on Windows because BARAM for Windows
        #     uses custom-built VTK that is compiled with VTK_ALLOWTHREADS
        await asyncio.sleep(0.1)

        try:
            loader = PolyMeshLoader()
            loader.progress.connect(progressDialog.setLabelText)
            # loadMesh rebuilds CoreDB topology, so it must run in a transaction.
            with coredb.CoreDB():
                await loader.loadMesh()

            ParallelWorkspaceService.invalidate(self.tr('Mesh was loaded or replaced.'))
            if Project.instance().np > 1:
                result = await ParallelWorkspaceService.refresh()
                if not result.success:
                    raise RuntimeError(result.message)
        except Exception as ex:
            progressDialog.finish(self.tr('Error occurred:\n' + str(ex)))

        progressDialog.close()

    async def _confirmToReplaceMesh(self):
        if coredb.CoreDB().getRegions():
            confirm = await AsyncMessageBox().question(
                self, self.tr('Load Mesh'),
                self.tr('This action will overwrite current mesh, related configurations, and calculation data.\n'
                        'It cannot be recovered, and changed configurations will be saved automatically.'))

            if confirm != QMessageBox.StandardButton.Yes:
                return False

        return True

    async def _confirmAndClearMeshFiles(self):
        try:
            if await self._confirmToReplaceMesh():
                self._caseManager.clearCases()

                return True
        except PermissionError:
            await AsyncMessageBox().information(self, self.tr('Permission Denied'),
                                                self.tr('The project directory is open by another program.'))

        return False

    async def _checkMultiRegionAvailability(self):
        if ModelsDB.isMultiphaseModelOn():
            await AsyncMessageBox().information(
                self, self.tr('Invalid mesh'),
                self.tr('Multi-region cases cannot be computed under multi-phase conditions.'))
            return False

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
        dock = PlotDock(title)
        dock.setObjectName(f'regionC.plot.{len(self._plotDocks) + 1}')
        dock.setData(data, title, logY)
        self._dockView.addDockWidget(dock)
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
            page._populate(selectUid=uuid)

    async def _reportRemoving(self, uuid: UUID):
        page = self._visualResultsPage.widget
        if page is not None and page._viewport.currentGraphicUid == uuid:
            page._viewport.clear()

    def _projectClosed(self):
        self._setTerminalCaseAvailable(False)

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

    def _openPrivacySettings(self):
        Analytics().editConsent(parent=self)

    # ── v13 Readiness & Capability Matrix ──

    def _openV13ReadinessDialog(self):
        self._dialog = V13ReadinessDialog(self)
        self._dialog.open()

    def _showCapabilityMatrix(self):
        self._dialog = CapabilityMatrixDialog(self)
        self._dialog.open()

    # ── Case Tools ──

    @qasync.asyncSlot()
    async def _runCheckMesh(self):
        if not WorkflowAPIFacade.instance().has_poly_mesh():
            await AsyncMessageBox().information(self, self.tr('Check Mesh'), self.tr('No mesh loaded.'))
            return
        self.statusBar().showMessage(self.tr('checkMesh: Feature requires OpenFOAM v13 environment'), 5000)

    @qasync.asyncSlot()
    async def _cleanTimeDirs(self):
        caseRoot = WorkflowAPIFacade.caseRoot()
        if caseRoot is None:
            await AsyncMessageBox().information(self, self.tr('Clean'), self.tr('No case loaded.'))
            return

        confirm = await AsyncMessageBox().question(
            self, self.tr('Clean Time Directories'),
            self.tr('Remove all intermediate time directories?\nThis cannot be undone.'))
        if confirm != QMessageBox.StandardButton.Yes:
            return

        count = 0
        import shutil
        for d in caseRoot.iterdir():
            if d.is_dir():
                try:
                    t = float(d.name)
                    if t > 0:
                        shutil.rmtree(d)
                        count += 1
                except (ValueError, OSError):
                    pass
        self.statusBar().showMessage(self.tr(f'Removed {count} time directories'), 5000)

    @qasync.asyncSlot()
    async def _cleanPostProcessing(self):
        caseRoot = WorkflowAPIFacade.caseRoot()
        if caseRoot is None:
            await AsyncMessageBox().information(self, self.tr('Clean'), self.tr('No case loaded.'))
            return

        ppDir = caseRoot / 'postProcessing'
        if not ppDir.exists():
            await AsyncMessageBox().information(
                self, self.tr('Clean Post-Processing'), self.tr('No postProcessing directory found.'))
            return

        confirm = await AsyncMessageBox().question(
            self, self.tr('Clean Post-Processing'),
            self.tr('Remove the entire postProcessing directory?\nThis cannot be undone.'))
        if confirm != QMessageBox.StandardButton.Yes:
            return

        import shutil
        shutil.rmtree(ppDir, ignore_errors=True)
        self.statusBar().showMessage(self.tr('Post-processing data removed'), 5000)

    def _createFoamFile(self):
        caseRoot = WorkflowAPIFacade.caseRoot()
        if caseRoot is None:
            QMessageBox.information(self, self.tr('Create .foam'), self.tr('No case loaded.'))
            return

        from foamflow.openfoam.file_system import FileSystem
        foamFile = FileSystem.foamFilePath()
        foamFile.touch()
        self.statusBar().showMessage(self.tr(f'Created {foamFile.name}'), 5000)

    def _openCaseFolder(self):
        caseRoot = WorkflowAPIFacade.caseRoot()
        if caseRoot is None or not caseRoot.is_dir():
            QMessageBox.information(self, self.tr('Open Folder'), self.tr('No case loaded.'))
            return

        if platform.system() == 'Windows':
            os.startfile(str(caseRoot))
        elif platform.system() == 'Darwin':
            subprocess.Popen(['open', str(caseRoot)])
        else:
            subprocess.Popen(['xdg-open', str(caseRoot)])

    @qasync.asyncSlot()
    async def _validateCase(self):
        caseRoot = WorkflowAPIFacade.caseRoot()
        if caseRoot is None:
            await AsyncMessageBox().information(self, self.tr('Validate'), self.tr('No case loaded.'))
            return

        issues = []
        systemDir = caseRoot / 'system'
        constantDir = caseRoot / 'constant'

        # Check essential directories
        if not systemDir.exists():
            issues.append('❌ system/ directory missing')
        if not constantDir.exists():
            issues.append('❌ constant/ directory missing')

        # Check essential files
        for fname in ['controlDict', 'fvSchemes', 'fvSolution']:
            if systemDir.exists() and not (systemDir / fname).exists():
                issues.append(f'❌ system/{fname} missing')

        # Check for NextFOAM residue
        nextfoam_keywords = ['TSLAeroFoam', 'UTSLAeroFoam', 'NFoam', 'NextFOAM']
        if systemDir.exists():
            for f in systemDir.iterdir():
                if f.is_file() and f.suffix != '.py':
                    try:
                        content = f.read_text(errors='ignore')
                        for kw in nextfoam_keywords:
                            if kw in content:
                                issues.append(f'⚠️ NextFOAM keyword "{kw}" found in system/{f.name}')
                    except Exception:
                        logger.exception('Failed to read file for NextFOAM keyword scan: %s', f)

        if not issues:
            await AsyncMessageBox().information(
                self, self.tr('Validation Passed'),
                self.tr('✅ No issues found. Case appears valid for OpenFOAM v13.'))
        else:
            msg = '\n'.join(issues)
            await AsyncMessageBox().warning(
                self, self.tr('Validation Issues'),
                self.tr(f'Found {len(issues)} issue(s):\n\n{msg}'))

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
