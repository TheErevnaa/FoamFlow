# -*- coding: utf-8 -*-
"""Viewport tools (M2-M4 integration, coordinator-owned).

Seats the M3 tool widgets on the shell's bars and output area once the free
layout hosts exist (`ShellController.addHostsBuiltHook`), so Classic never
builds any of them (R3):

* TB-RIGHT slots: Select / Probe (WP-37), Charts -> chart viewer (WP-16b),
  Split menu (WP-39), Display -> DISP list (WP-22).
* TB-BOT: the Results time strip (WP-23) on Results pages, the mesh strip
  (WP-35) elsewhere when it is installed.
* Output area: the `regionC.cards` dock and one card per chart (WP-15b).

Every tool calls an existing method of the persistent results canvas
(`MainWindow.renderingView()`) or of the output docks (I-03); nothing here
holds configuration state.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtGui import QAction

logger = logging.getLogger(__name__)

_RESULTS_PAGES = frozenset((
    'MENU_RESULTS', 'MENU_RESULTS_SCAFFOLDS', 'MENU_RESULTS_GRAPHICS', 'MENU_RESULTS_SCENES',
    'MENU_RESULTS_IMAGES', 'MENU_RESULTS_REPORTS', 'MENU_RESULTS_PLOTS',
    'MENU_RESULTS_DISPLAY_STATES', 'MENU_RESULTS_VIEW_SETTINGS', 'MENU_RESULTS_ANIMATIONS'))


def isResultsPage(page: Any) -> bool:
    return getattr(page, 'name', None) in _RESULTS_PAGES


class ViewportTools(QObject):
    """Owns the tool widgets; built once per main window."""

    def __init__(self, window: Any, shell: Any):
        super().__init__(shell)
        self._window = window
        self._shell = shell
        self._chrome = None
        self._actions: dict[str, QAction] = {}
        self._timeStrip = None
        self._meshStrip = None
        self._viewer = None
        self._split = None
        self._display = None
        self._cardsBuilt = False
        self._registered: set[int] = set()
        shell.addHostsBuiltHook(self._install)
        shell.pageChanged.connect(self._onPage)
        self._attachCommandHost()   # App API: this window's viewport operations

    # -- accessors (tests, View menu) ----------------------------------------
    def action(self, name: str) -> Optional[QAction]:
        return self._actions.get(name)

    def timeStrip(self):
        return self._timeStrip

    def chartViewer(self):
        return self._viewer

    def displayList(self):
        return self._display

    def optionsBar(self):
        """The options bar of the selected graphic, or None before the free layout is built."""
        return self.__dict__.get('_options')

    def splitMenu(self):
        return self._split

    def setMeshStrip(self, widget) -> None:
        """WP-35's strip for TB-BOT on non-Results pages."""
        self._meshStrip = widget
        self._syncBottom()

    # -- the canvas -----------------------------------------------------------
    def _canvas(self):
        try:
            return self._window.renderingView()
        except Exception:
            return None

    # -- install -----------------------------------------------------------
    def _install(self, shell) -> None:
        self._chrome = shell.chrome()
        if self._chrome is None:
            return
        self._installPick()
        self._installCharts()
        self._installSplit()
        self._installView()
        self._installClip()
        self._installDisplay()
        self._installOptions()
        self._installTimeStrip()
        self._installMeshStrip()
        self._installCards()
        self._syncBottom()

    def _action(self, name: str, text: str, tip: str, checkable=False) -> QAction:
        a = QAction(text, self)
        a.setObjectName(f'shell.tool.{name}.action')
        a.setToolTip(tip)
        a.setCheckable(checkable)
        self._actions[name] = a
        self._chrome.registerTool(name, a)
        return a

    def _installPick(self) -> None:
        sel = self._action('select', self.tr('Select'), self.tr('Pick objects in the model'), True)
        probe = self._action('probe', self.tr('Probe'), self.tr('Read the field value under the pointer'), True)
        sel.toggled.connect(lambda on: self._setPick('select', on))
        probe.toggled.connect(lambda on: self._setPick('probe', on))
        canvas = self._canvas()
        signal = getattr(canvas, 'pickModeChanged', None)
        if signal is not None:
            signal.connect(self._syncPick)

    def _setPick(self, mode: str, on: bool) -> None:
        canvas = self._canvas()
        if canvas is None or not hasattr(canvas, 'setPickMode'):
            return
        current = canvas.pickMode() if hasattr(canvas, 'pickMode') else None
        if on:
            target = mode
        elif current == mode:
            target = None
        else:
            return
        self._cmd('viewport.pick_mode.set', 'setPickMode', mode=target)

    def _syncPick(self, mode) -> None:
        for name in ('select', 'probe'):
            a = self._actions.get(name)
            if a is not None:
                a.blockSignals(True)
                a.setChecked(mode == name)
                a.blockSignals(False)

    def _chartSources(self) -> list:
        host = self._shell.outputHost()
        grid = host.cardGrid() if host is not None else None
        if grid is not None and hasattr(grid, 'sources'):
            try:
                return list(grid.sources())
            except Exception:
                logger.debug('_chartSources: ignored', exc_info=True)
        return [src for _d, src in getattr(host, '_sources', [])]

    def _installCharts(self) -> None:
        from foamflow.view.shell.chart_viewer import ChartViewer
        self._viewer = ChartViewer(self._shell.frame(), self._chartSources, self._chartArea); self._followFrame()
        sink = getattr(getattr(self._window, '_statusWidgets', None), 'showToast', None)
        if sink is not None:
            self._viewer.notice.connect(sink)
        a = self._action('charts', self.tr('Charts'), self.tr('Open the chart viewer'))
        a.triggered.connect(lambda: self._cmd('viewport.tool.trigger', 'triggerTool', tool='charts'))

    def openChartViewer(self, source=None) -> None:
        if self._viewer is not None:
            self._openLarge(source)

    def _installSplit(self) -> None:
        from foamflow.view.results.graphics.split_menu import SplitMenu
        self._split = SplitMenu(None, self._canvas)   # shows its own glyph: '▢ ▾'
        self._chrome.setSlotWidget('split', self._split)

    #: mockup `showDD('view')`: look along an axis, isometric, fit, snap
    VIEWS = (('+X', (1, 0, 0), (0, 0, 1)), ('−X', (-1, 0, 0), (0, 0, 1)),
             ('+Y', (0, 1, 0), (0, 0, 1)), ('−Y', (0, -1, 0), (0, 0, 1)),
             ('+Z', (0, 0, 1), (0, 1, 0)), ('−Z', (0, 0, -1), (0, 1, 0)))

    def _installView(self) -> None:
        from PySide6.QtWidgets import QMenu, QToolButton
        b = QToolButton()
        b.setObjectName('shell.tool.view')
        b.setText('⌖ ' + self.tr('View') + ' ▾')
        b.setToolTip(self.tr('Look along an axis'))
        b.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(b)
        menu.setObjectName('shell.tool.view.menu')
        menu.addSection(self.tr('Look along'))
        for label, direction, up in self.VIEWS:
            a = menu.addAction(label)
            a.setObjectName(f'shell.view.{label}')
            a.triggered.connect(lambda _c=False, d=direction, u=up: self.lookAlong(d, u))
        menu.addSeparator()
        menu.addAction('◈ ' + self.tr('Isometric')).triggered.connect(
            lambda: self.lookAlong((-1, -1, -1), (0, 0, 1)))
        menu.addAction('⤢ ' + self.tr('Fit')).triggered.connect(lambda: self._cmd('viewport.camera.fit', 'fit'))
        menu.addAction('⊥ ' + self.tr('Snap to the closest axis')).triggered.connect(
            lambda: self._cmd('viewport.camera.snap_axis', 'snapAxis'))
        b.setMenu(self._addViewSettings(menu))   # WP-J: the View Settings tools
        self._chrome.setSlotWidget('view', b)

    def _camera(self, method: str, *args) -> None:
        canvas = self._canvas()
        view = canvas.view() if canvas is not None and hasattr(canvas, 'view') else None
        fn = getattr(view, method, None)
        if fn is not None:
            fn(*args)

    def _installClip(self) -> None:
        a = self._action('clip', self.tr('Clip plane'),
                         self.tr('Clip plane: cut the model to see inside (display only)'), True)
        a.toggled.connect(self.setClip)

    def setClip(self, on: bool) -> None:
        # App API: the operation viewport.clip.set (ViewportCommandHost.setClip
        # holds the body: toggle the canvas plane, then re-sync the action)
        self._cmd('viewport.clip.set', 'setClip', on=bool(on))

    # -- WP-J: the old View Settings tree page, now under View ▾ ---------------
    #: (objectName key, label, canvas slot, argument or None).  Each entry calls
    #: the SAME GraphicView slot the old View Settings rows and the canvas's
    #: scene menu call (I-03); they need a displayed graphic.
    VIEW_SETTINGS = (
        ('background.default', 'Default', '_setBackground', 'default'),
        ('background.gradient', 'Gradient', '_setBackground', 'gradient'),
        ('background.white-paper', 'White paper', '_setBackground', 'white-paper'),
        ('lights', 'Lights…', '_openLightsDialog', None),
        ('annotations', 'Annotations…', '_openAnnotationsDialog', None),
        ('colormap.import', 'Import ParaView colormap (.json)…', '_importColormap', None),
        ('views.save', 'Save view…', '_saveNamedView', None),
        ('views.restore', 'Restore view…', '_restoreNamedView', None),
    )

    def _addViewSettings(self, menu):
        self._viewSettingActions: dict[str, QAction] = {}
        menu.addSection(self.tr('View settings'))
        from PySide6.QtWidgets import QMenu
        background = QMenu(self.tr('Background'), menu)   # parented: survives GC
        menu.addMenu(background)
        background.setObjectName('shell.view.background')
        colormap = None
        for key, label, slot, arg in self.VIEW_SETTINGS:
            if key.startswith('background.'):
                target = background
            elif key.startswith('colormap.'):
                if colormap is None:
                    colormap = QMenu(self.tr('Colour map'), menu)
                    menu.addMenu(colormap)
                    colormap.setObjectName('shell.view.colormap')
                target = colormap
            else:
                target = menu
            a = target.addAction(self.tr(label))
            a.setObjectName(f'shell.view.{key}')
            a.triggered.connect(lambda _c=False, s=slot, v=arg: self.viewSetting(s, v))
            self._viewSettingActions[key] = a
        log = colormap.addAction(self.tr('Log-scale colour map'))
        log.setObjectName('shell.view.colormap.log')
        log.setCheckable(True)
        log.toggled.connect(lambda on: self.viewSetting('_toggleLogColormap', bool(on)))
        self._viewSettingActions['colormap.log'] = log
        menu.aboutToShow.connect(self._syncViewSettings)
        return menu

    def _graphicCanvas(self):
        canvas = self._canvas()
        if canvas is None or getattr(canvas, '_graphic', None) is None:
            return None
        return canvas

    def viewSetting(self, slot: str, arg=None) -> bool:
        """Run one View Settings slot on the canvas; False when nothing is shown."""
        if slot in _VIEW_SETTING_OPS:
            op, method, key = _VIEW_SETTING_OPS[slot]
            return self._cmd(op, method, **{key: arg}) is not None
        canvas = self._graphicCanvas()
        fn = getattr(canvas, slot, None) if canvas is not None else None
        if fn is None:
            return False
        try:
            fn() if arg is None else fn(arg)
        except Exception:
            logger.exception('view setting %s failed', slot)
            return False
        return True

    def _syncViewSettings(self) -> None:
        canvas = self._graphicCanvas()
        for key, a in self._viewSettingActions.items():
            a.setEnabled(canvas is not None)
        log = self._viewSettingActions.get('colormap.log')
        if log is not None:
            on = False
            if canvas is not None:
                from foamflow.base.graphic import props_xml
                on = props_xml.getBool(canvas._graphic.renderOptions or {}, 'colormap.log')
            log.blockSignals(True)
            log.setChecked(on)
            log.blockSignals(False)

    def lookAlong(self, direction, up) -> None:
        self._cmd('viewport.camera.look_along', 'lookAlong', direction=list(direction), up=list(up))

    def _installDisplay(self) -> None:
        # one list for both page families (mockup renderDisp): boundary patches
        # on Setup, the Results tree's graphics and surfaces on Results pages
        from foamflow.view.results.workspace.display_list import DisplayList
        from foamflow.view.shell.setup_display import (ContextVisibility, RoutedVisibility,
                                                       SetupVisibility, setupGroups, viewGroup)
        self._setupGroups = setupGroups
        self._viewGroup = viewGroup
        # R11.19 r1119-g: the Results pages' Setup-mesh rows run viewport.mesh_context.set
        context = ContextVisibility(self, lambda **kw: self._cmd('viewport.mesh_context.set',
                                                                 'setMeshContext', **kw))
        model = RoutedVisibility(SetupVisibility(self, self._canvas), self._visibilityModel, context)
        self._display = DisplayList(model, self._dispRows)
        self._display.setSetupPage(not isResultsPage(self._shell.lastPage()))
        self._display.attach(self._shell.overlayHost())
        self._shell.frame().regionsChanged.connect(self._display.applyRegions)
        try:
            self._display.applyRegions(self._shell.regions())
        except Exception:
            logger.debug('_installDisplay: ignored', exc_info=True)
        a = self._action('display', self.tr('Display'), self.tr('Show or hide what is in the view: meshes, contours, surfaces'))
        a.triggered.connect(self._display.toggleOpen)
        # the mesh loads, and the BC page's own eyes flip actors, without a
        # signal: re-read the rows (rebuild only when they change) once a second
        self._dispSig = None
        self._dispTimer = QTimer(self)
        self._dispTimer.setInterval(1000)
        self._dispTimer.timeout.connect(self._pollDisplay)
        self._dispTimer.timeout.connect(self._lookForOptionsPage)
        self._dispTimer.timeout.connect(lambda: self._applySetupMeshContext(self._shell.lastPage()))
        self._dispTimer.start()

    # -- the options bar (R11.26, plan section B) ------------------------------
    def _installOptions(self) -> None:
        from foamflow.view.results.workspace.options_bar import OptionsBar
        bar = self._options = OptionsBar(self)
        self._shell.overlayHost().add(bar.panel, 'DISP')
        bar.panel.hide()
        bar.panel.setPlacer(self._optionsPlace)
        self._chrome.setRightWidget(bar.rail)
        bar.changed.connect(self._syncBars)
        self._chrome.pinToggled.connect(lambda _edge, _on: self._syncBars())
        self._shell.frame().regionsChanged.connect(self._onOptionRegions)
        self._syncOptionsPage()

    def _syncOptionsPage(self) -> None:
        """The bar belongs to the Results pages; the page is built on first use, so it is looked for on each change."""
        bar = self.optionsBar()
        if bar is None:
            return
        page = self._resultsPage()
        results = isResultsPage(self._shell.lastPage())
        if results and page is not None:
            bar.attachPage(page)
        bar.setPageShown(results)

    def _lookForOptionsPage(self) -> None:
        """The Results page is built after the page change was reported: take its option rows once it is there."""
        bar, page = self.optionsBar(), self._resultsPage()
        if bar is not None and page is not None and bar.page() is not page:
            self._syncOptionsPage()

    def _optionsPlace(self) -> tuple:
        """(right edge, top, room) of the open group: left of the bar, level with its top."""
        from foamflow.view.results.workspace.options_bar import GAP
        bar, regions = self._chrome.bar('right').geometry(), self._shell.regions()
        # room down to the foot of the free view: the time strip and the output stay clear
        return bar.x() - GAP, bar.y(), max(120, regions.tbRight.bottom - GAP - bar.y())

    def _onOptionRegions(self, _regions=None) -> None:
        bar = self.optionsBar()
        if bar is not None and bar.groupOpen():
            bar.panel.refit()

    def _leftOfOptions(self) -> int:
        from foamflow.view.results.workspace.options_bar import GAP
        bar = self._chrome.bar('right').geometry()
        left = bar.x()
        if self.optionsBar().groupOpen():
            left -= GAP + self.optionsBar().panel.groupWidth()
        return left - GAP

    def _syncOptionsBar(self) -> bool:
        """Show, hold and size the right bar for what the options bar shows; True while it shows something."""
        from foamflow.view.results.workspace import options_bar as OB
        bar = self.optionsBar()
        if bar is None:
            return False
        wanted, opened = bar.wanted() and self._chrome.isShown('right'), bar.groupOpen()
        room = self._shell.regions().tbRight.h
        bar.rail.setCompact(not self._chrome.railMerged() or 0 < room < 60 + 46 * len(bar.keys()))
        self._chrome.setRightAllowed(wanted)
        self._chrome.setHeld('right', wanted and opened)
        frame = self._shell.frame()
        cover = 0
        if wanted and frame.window().width() >= OB.WIDE_VIEW_W:
            if opened:
                cover = OB.BAR_W + 2 * OB.GAP + bar.panel.groupWidth()
            elif self._chrome.bar('right').isPinned():
                cover = OB.BAR_W + OB.GAP
        frame.setRightBar((OB.BAR_W, OB.TOP_BELOW_DISPLAY, cover) if wanted else ())
        if self._display is not None:
            self._display.setOverBar(wanted, self._leftOfOptions)
        if opened:
            bar.panel.refit()
        self._chrome._refresh()              # the bar is as tall as its buttons
        return wanted

    def _pollDisplay(self) -> None:
        d = self._display
        regions = getattr(d, '_regions', None)
        if d is None or regions is None or regions.vp.isEmpty():
            return
        if not getattr(self._shell, '_free', False):
            return   # Classic: the controller hid every overlay; keep it so
        try:
            groups = list(self._dispRows())
        except Exception:
            return
        sig = [(g.title, [(repr(i.ref), i.name) for i in g.items]) for g in groups]
        if sig != self._dispSig:
            self._dispSig = sig
            d.refresh()
            d.applyRegions(regions)   # rows came or went: show or hide
        else:
            d._paint()

    def _resultsPage(self):
        page = getattr(self._window, '_visualResultsPage', None)
        return getattr(page, 'widget', None)

    def _visibilityModel(self):
        page = self._resultsPage()
        tree = getattr(page, '_tree', None)
        if tree is not None and hasattr(tree, 'visibilityModel'):
            return tree.visibilityModel()
        return None

    def _dispRows(self):
        if not isResultsPage(self._shell.lastPage()):
            groups = self._setupGroups()
            return [self._viewGroup()] + groups if groups else []   # no patches: no mesh yet
        page = self._resultsPage()
        rows = getattr(page, 'displayListGroups', None)
        groups = list(rows()) if callable(rows) else []
        # R11.19 r1119-g: the Setup mesh drawn behind the graphics can be hidden here
        if self._contextMeshShown():
            from foamflow.view.shell.setup_display import contextGroup
            groups.insert(0, contextGroup())
        return groups

    def _baseMeshActors(self) -> list:
        """The Results canvas's own base mesh (drawn only with no Setup mesh model)."""
        return list(getattr(self._canvas(), '_baseMeshActors', None) or ())

    def _contextMeshShown(self) -> bool:
        """A mesh is drawn as context on the Results pages (Setup mesh or base mesh)."""
        try:
            from foamflow.view.shell.setup_display import setupMeshActors
            return bool(setupMeshActors() or self._baseMeshActors())
        except Exception:
            return False

    def _installTimeStrip(self) -> None:
        canvas = self._canvas()
        if canvas is None or not hasattr(canvas, 'timeControllerChanged'):
            return
        from foamflow.view.results.graphics.time_strip import TimeStrip
        self._timeStrip = TimeStrip()
        self._timeStrip.bindView(canvas)
        self._timeStrip.revealBar = self._revealTimeBar

    def _revealTimeBar(self) -> None:
        """RG-88: Time / Animation shows the bar itself; there is no window any more."""
        if self._chrome is None or not isResultsPage(self._shell.lastPage()):
            return
        if not self._chrome.isShown('bot'):
            self._chrome.setShown('bot', True)
        if not self._chrome.isPinned('bot'):
            self._chrome.bar('bot').setPeeked(True)

    def _installMeshStrip(self) -> None:
        if self._meshStrip is not None:
            return
        try:
            from foamflow.view.mesh_strip import MeshStrip
            strip = MeshStrip()
        except Exception:
            logger.exception('mesh strip not built')
            return
        strip.repairRequested.connect(self.openMeshRepair)
        strip.qualityRequested.connect(self.openMeshQuality)
        try:
            strip.connectFacade()
            strip.refreshFromCase()
        except Exception:
            logger.debug('mesh strip has no case yet', exc_info=True)
        self._meshStrip = strip; strip.setSolverRunning(getattr(self, '_solverRunning', False))  # noqa: E702 FA-A14-9
        self._chrome.styleStrip(strip)
        self._chrome.railMergedChanged.connect(self._syncBars, Qt.ConnectionType.QueuedConnection)

    def openMeshQuality(self) -> None:
        from foamflow.view.main_window.menu.mesh.mesh_quality_dialog import openMeshQualityDialog
        openMeshQualityDialog(self._window, autorun=False)

    def openMeshRepair(self) -> None:
        from foamflow.view.main_window.menu.mesh.mesh_repair_dialog import MeshRepairDialog
        dlg = MeshRepairDialog(self._window)
        if self._meshStrip is not None:
            dlg.repaired.connect(lambda _res: self._meshStrip.refreshFromCase())
        dlg.meshChanged.connect(self._meshChangedOnDisk)   # AJ MT P2-03
        dlg.open()

    def _syncBottom(self) -> None:
        if self._chrome is None:
            return
        page = self._shell.lastPage()
        results = isResultsPage(page)
        widget = self._timeStrip if results else None
        if widget is not self._chrome.bottomWidget():
            self._chrome.setBottomWidget(widget)
        self._chrome.setBottomAllowed(results)
        # the mesh strip shares the status bar: no bar of its own over the model
        status = getattr(self._window, '_statusWidgets', None)
        if status is not None and self._meshStrip is not None:
            status.setStrip(self._meshStrip)
            self._meshStrip.setVisible(not results)
        self._syncBars()

    def _syncBars(self, *_) -> None:
        results = isResultsPage(self._shell.lastPage())
        options = self._syncOptionsBar()
        self._shell.frame().setNoBars((('right',) if self._chrome.railMerged() and not options else ())
                                      + (() if results else ('bot',)))

    def _onPage(self, page) -> None:
        self._syncOptionsPage()
        self._syncBottom()
        self._applySetupMeshContext(page)   # A5A-P2
        if self._display is not None:
            try:
                self._display.setSetupPage(not isResultsPage(page))
                self._display.refresh()
            except Exception:
                logger.debug('display list refresh failed', exc_info=True)

    # -- output cards (WP-15b) ------------------------------------------------
    def _installCards(self) -> None:
        host = self._shell.outputHost()
        if host is None or self._cardsBuilt:
            return
        from foamflow.view.shell.output_host import buildCardsDock
        host.setCards(buildCardsDock(manager=_hostDockManager(host)))
        self._cardsBuilt = True
        grid = host.cardGrid()
        if grid is not None and hasattr(grid, 'cardActivated'):     # FA-A62-3: a tile opens its chart
            grid.cardActivated.connect(self.openChartViewer)
        from foamflow.view.shell import chart_card
        w = self._window
        chartDock = getattr(w, '_chartDock', None)
        if chartDock is not None and chartDock.widget() is not None:
            self._register(host, chartDock, chart_card.residualSource(chartDock.widget(), chartDock))
        monitorDock = getattr(w, '_monitorDock', None)
        if monitorDock is not None and monitorDock.widget() is not None:
            for src in chart_card.monitorSources(monitorDock.widget(), monitorDock):
                self._register(host, monitorDock, src)
        for dock in list(getattr(w, '_plotDocks', [])):
            self.plotOpened(dock)

    def _register(self, host, dock, source) -> None:
        self._registered.add(id(dock))
        try:
            host.registerSource(dock, source)
        except Exception:
            logger.exception('chart card not registered')

    def plotOpened(self, dock) -> None:
        """`openPlotDock` hook: give the new plot dock a card (Tiles)."""
        host = self._shell.outputHost()
        if host is None or not self._cardsBuilt or id(dock) in self._registered:
            return
        from foamflow.view.shell import chart_card
        view = dock.widget()
        if view is None or not hasattr(view, '_chart'):
            return
        self._register(host, dock, chart_card.plotSource(view, dock.windowTitle(), dock))
        if host.isTiles() and host.cardGrid() is not None:
            try:
                host.cardGrid().showCard(host._sources[-1][1])
            except Exception:
                logger.debug('plotOpened: ignored', exc_info=True)

    def plotClosed(self, dock) -> None:
        host = self._shell.outputHost()
        self._registered.discard(id(dock)); gone = self._sourceOf(dock)
        if host is not None:
            host.forgetPlot(dock)
        self._plotGone(gone)

    def _meshChangedOnDisk(self, reason: str) -> None:
        """AJ MT P2-03: Repair or Restore replaced constant/polyMesh.  Reload topology,
        actors and Results through the mesh-load path, then refresh the mesh strip."""
        from foamflow.mesh import mesh_change

        def refreshStrip(_task):
            if self._meshStrip is not None:
                self._meshStrip.refreshFromCase()
        mesh_change.scheduleMeshChangeOnDisk(reason, refreshStrip)


def install(window, shell) -> ViewportTools:
    return ViewportTools(window, shell)


# ==== R11.26 plots (RG-41, RG-47, RG-81, RG-151): a plot is shown large in the 3D area =================
CHART_MIN_HEIGHT = 320      # less room than this above Output: Output gives way while the chart is up


def _sourceOf(self, dock):
    host = self._shell.outputHost()
    return next((s for d, s in getattr(host, '_sources', []) if d is dock), None)


def _chartArea(self):
    """The part of the 3D area no panel or bar covers, as a QRect in the frame; None when
    the frame has no regions (Classic, tests): the viewer then takes the frame."""
    from PySide6.QtCore import QRect
    regions = getattr(self._shell.frame(), 'regions', None)
    regions = regions() if callable(regions) else None
    vp = getattr(regions, 'vp', None)
    if vp is None or vp.isEmpty():
        return None
    left, top, right, bottom = vp.x, vp.y, vp.x + vp.w, vp.y + vp.h
    r = regions.sheet
    if not r.isEmpty() and r.intersects(vp):                    # the floating settings panel
        if r.x - left <= right - (r.x + r.w):
            left = max(left, r.x + r.w)
        else:
            right = min(right, r.x)
    r = regions.con
    if not r.isEmpty() and r.intersects(vp):                    # the floating Output
        bottom = min(bottom, r.y)
    r = regions.tbTop
    if not r.isEmpty() and r.intersects(vp) and r.w > r.h:
        top = max(top, r.y + r.h)
    r = regions.tbRight
    if not r.isEmpty() and r.intersects(vp) and r.h > r.w:
        right = min(right, r.x)
    margin = 6
    return QRect(left + margin, top + margin, right - left - 2 * margin, bottom - top - 2 * margin)


def _followFrame(self) -> None:
    changed = getattr(self._shell.frame(), 'regionsChanged', None)
    if changed is not None:
        changed.connect(lambda *_: self._viewer.reposition())
    self._viewer.closed.connect(self._chartClosed)
    self._viewer.opened.connect(self._chartOpened)
    self._outputAside = False
    self._lastPlot = None


def _openLarge(self, source=None) -> None:
    """Open the viewer on `source`, else on the plot drawn last (RG-151), else where it was."""
    if source is None and any(s is self._lastPlot for s in self._chartSources()):
        source = self._lastPlot
    self._viewer.open(source)


def _chartOpened(self) -> None:
    """Output is a window above the 3D area. Where it leaves no room for a chart it is
    minimised, and comes back when the chart is closed (RG-47)."""
    area = self._chartArea()
    host = self._shell.outputHost()
    if area is None or host is None or area.height() >= CHART_MIN_HEIGHT:
        return
    try:
        if not host.isMinimised():
            host.minimise()
            self._outputAside = True
            self._viewer.reposition()
    except Exception:  # noqa: BLE001 - the chart is shown in the room there is
        logger.debug('Output not minimised for the chart', exc_info=True)


def _chartClosed(self) -> None:
    aside, self._outputAside = self._outputAside, False
    host = self._shell.outputHost()
    if aside and host is not None and host.isMinimised():
        host.restore()


def showPlot(self, dock) -> bool:
    """Show the chart of `dock` (one Plots > Plot press) large in place of the 3D view."""
    source = self._sourceOf(dock)
    if source is None or self._viewer is None:
        return False
    self._lastPlot = source
    self._viewer.open(source)
    return True


def refreshPlot(self, dock) -> None:
    """The plot of `dock` was edited: draw it again where it is on the stage."""
    source = self._sourceOf(dock)
    if source is not None and self._viewer is not None and self._viewer.isOpen():
        for card in self._viewer.stageCards():
            if card.source() is source:
                card.refreshNow()


def hidePlot(self, dock) -> None:
    """A plot failed: its earlier picture must not stay up as if it were the new one."""
    source = self._sourceOf(dock)
    if source is not None and self._viewer is not None and self._viewer.isOpen() \
            and self._viewer.currentSource() is source:
        self._viewer.closeLocal()


def _plotGone(self, source) -> None:
    if source is None:
        return
    if self._lastPlot is source:
        self._lastPlot = None
    if self._viewer is not None and self._viewer.isOpen():
        if self._viewer.currentSource() is source:
            self._viewer.closeLocal()
        else:
            self._viewer.reload()


def closeChartViewer(self) -> None:
    if self._viewer is not None and self._viewer.isOpen():
        self._viewer.closeLocal()


for _fn in (_sourceOf, _chartArea, _followFrame, _openLarge, _chartOpened, _chartClosed, showPlot, refreshPlot,
            hidePlot, _plotGone, closeChartViewer):
    setattr(ViewportTools, _fn.__name__, _fn)
del _fn


def _applySetupMeshContext(self, page, render: bool = False) -> None:
    """A5A-P2: ghost the Setup mesh on Results pages (setup_display.setSetupMeshContext).
    R11.19 r1119-g: also the Results context switches (viewport.mesh_context.set), on
    the Setup mesh and on the Results canvas's own base mesh; renders when they changed."""
    try:
        from foamflow.view.shell.setup_display import setSetupMeshContext
        base = self._baseMeshActors() if hasattr(self, '_baseMeshActors') else ()   # a test double has none
        changed = setSetupMeshContext(isResultsPage(page), base)
        if (changed or render) and hasattr(self, '_canvas'):
            canvas = self._canvas()
            view = canvas.view() if canvas is not None and hasattr(canvas, 'view') else None
            if view is not None and hasattr(view, 'refresh'):
                view.refresh()
    except Exception:
        logger.debug('setup mesh context not applied', exc_info=True)


ViewportTools._applySetupMeshContext = _applySetupMeshContext


def _hostDockManager(host):
    """The CDockManager behind an output host, or None (a test double, or a
    host with neither a manager nor a placer). `buildCardsDock` then uses the
    old QtAds constructor."""
    try:
        from PySide6QtAds import CDockManager
        manager = host._manager_()
    except Exception:  # noqa: BLE001
        return None
    return manager if isinstance(manager, CDockManager) else None



def _onSolverStatus(self, running: bool) -> None:
    """FA-A14-9: the mesh strip's Repair and Quality follow the solver status, like the Mesh menu."""
    self._solverRunning = bool(running)
    if getattr(self, '_meshStrip', None) is not None:
        self._meshStrip.setSolverRunning(self._solverRunning)


ViewportTools.onSolverStatus = _onSolverStatus


# --------------------------------------------------------------------------- command layer
# App API (S6-6): every viewport action of this window runs as an operation of
# the viewport family (foamflow/commands/viewport). The provider below is what
# those operations call; its methods hold the bodies the slots had before.

def viaCommand(op: str, params: dict, local, owner=None):
    """Run ``op`` through the command layer when ``owner`` belongs to the window
    whose provider is attached; otherwise (a test double, or a widget outside
    the live window) call ``local()`` as before. A refusal is logged, as the
    slots logged their failures; the value is the operation's result or None."""
    from foamflow.commands.shell import host
    prov = host.attached('viewport')
    if prov is None or (owner is not None and not prov.owns(owner)):
        return local()
    from foamflow.commands import execute
    res = execute(op, params)
    if not res['ok']:
        logger.debug('%s refused: %s', op, res['error'])
        return None
    return res['result']


def _qtAlive(obj) -> bool:
    try:
        import shiboken6
        return shiboken6.isValid(obj)
    except Exception:  # noqa: BLE001 - not a Qt object: alive while referenced
        return True


from foamflow.base.render import camera_lens  # noqa: E402
def _vec(v):
    return [float(c) for c in v]


def _refused(reason: str, message: str):
    from foamflow.commands import PreconditionFailed
    return PreconditionFailed(message, reason=reason)


class ViewportCommandHost:
    """The viewport part of one window, for the viewport operations. Plain
    values in and out; refusals are command errors."""

    def __init__(self, tools: 'ViewportTools'):
        self._tools = tools
        self._window = tools._window

    # -- host bookkeeping ---------------------------------------------------
    def alive(self) -> bool:
        return _qtAlive(self._tools)

    def owns(self, obj) -> bool:
        if obj is self._tools or (obj is not None and obj is self._tools._chrome):
            return True
        return obj is not None and obj is self._resultsHost()

    def projectPath(self):
        try:
            from foamflow.app import app
            return str(app.project.path) if app.project is not None else None
        except Exception:  # noqa: BLE001
            return None

    def caseRoot(self):
        try:
            from foamflow.openfoam.file_system import FileSystem
            root = FileSystem.caseRoot()
            return str(root) if root else None
        except Exception:  # noqa: BLE001
            return None

    # -- what the operations act on -------------------------------------------
    def _resultsHost(self):
        fn = getattr(self._window, 'resultsViewportHost', None)
        try:
            return fn() if fn is not None else None
        except Exception:  # noqa: BLE001
            return None

    def _canvas(self):
        canvas = self._tools._canvas()
        if canvas is None:
            raise _refused('no_canvas', 'the window has no 3D canvas')
        return canvas

    def _view(self):
        canvas = self._canvas()
        view = canvas.view() if hasattr(canvas, 'view') else None
        if view is None:
            raise _refused('no_canvas', 'the canvas has no render view')
        return view

    def _graphicCanvas(self):
        canvas = self._tools._graphicCanvas()
        if canvas is None:
            raise _refused('no_graphic', 'no graphic is displayed')
        return canvas

    def _chrome(self):
        chrome = self._tools._chrome
        if chrome is None:
            raise _refused('no_chrome', 'the viewport tools exist in the free layouts only')
        return chrome

    def _button(self, name):
        ui = getattr(self._canvas(), '_ui', None)
        return getattr(ui, name, None)

    def _refresh(self):
        view = self._view()
        if hasattr(view, 'refresh'):
            view.refresh()

    # -- reads ----------------------------------------------------------------
    def camera(self):
        canvas = self._tools._canvas()
        view = canvas.view() if canvas is not None and hasattr(canvas, 'view') else None
        if view is None or not hasattr(view, 'renderer'):
            return None
        cam = view.renderer().GetActiveCamera()
        return {'position': _vec(camera_lens.userPosition(cam)), 'focal_point': _vec(cam.GetFocalPoint()),
                'view_up': _vec(cam.GetViewUp()), 'view_angle': float(camera_lens.userAngle(cam)),
                'parallel': bool(cam.GetParallelProjection()), 'parallel_scale': float(cam.GetParallelScale())}

    def clip(self):
        canvas = self._tools._canvas()
        view = canvas.view() if canvas is not None and hasattr(canvas, 'view') else None
        clip = getattr(view, '_clip', None)
        if clip is None:
            return {'on': False, 'origin': None, 'normal': None}
        plane = clip[1]
        return {'on': True, 'origin': _vec(plane.GetOrigin()), 'normal': _vec(plane.GetNormal())}

    def chromeState(self):
        chrome = self._tools._chrome
        if chrome is None:
            return None
        from foamflow.view.shell import interfaces as I
        return {'pinned': {e: bool(chrome.isPinned(e)) for e in I.EDGES},
                'shown': {e: bool(chrome.isShown(e)) for e in I.EDGES}}

    def state(self) -> dict:
        canvas = self._tools._canvas()
        out = {'canvas': canvas is not None, 'camera': self.camera(), 'clip': self.clip(), 'graphic': None,
               'pick_mode': None, 'toggles': {}, 'background': None, 'legends_visible': None,
               'mouse_mapping': None, 'tools': {}, 'chrome': self.chromeState(), 'host': None}
        if canvas is not None:
            view = canvas.view() if hasattr(canvas, 'view') else None
            if view is not None and hasattr(view, 'background1'):
                out['background'] = {'color1': _vec(view.background1()), 'color2': _vec(view.background2())}
            graphic = getattr(canvas, '_graphic', None)
            if graphic is not None:
                out['graphic'] = {'uuid': str(getattr(graphic, 'uuid', '')), 'name': getattr(graphic, 'name', None)}
            if hasattr(canvas, 'pickMode'):
                out['pick_mode'] = canvas.pickMode()
            ui = getattr(canvas, '_ui', None)
            for key, name in (('axes', 'axis'), ('cube_axes', 'cubeAxis'), ('ruler', 'ruler'),
                              ('rotation_center', 'rotationCenter'), ('perspective_button', 'perspective')):
                b = getattr(ui, name, None)
                if b is not None:
                    out['toggles'][key] = bool(b.isChecked())
            legend = getattr(canvas, '_legendButton', None)
            if legend is not None:
                out['legends_visible'] = bool(legend.isChecked())
        try:
            from foamflow.view.results.graphics import interactor_styles
            out['mouse_mapping'] = interactor_styles.currentPreset()
        except Exception:  # noqa: BLE001
            logger.debug('mouse mapping not read', exc_info=True)
        for name, a in self._tools._actions.items():
            out['tools'][name] = {'enabled': bool(a.isEnabled()),
                                  'checked': bool(a.isChecked()) if a.isCheckable() else None}
        if self._tools._display is not None:
            out['tools'].setdefault('display', {})['open'] = bool(self._tools._display.isOpen())
        out['mesh_context'] = self.meshContext()
        rh = self._resultsHost()
        if rh is not None and hasattr(rh, 'stateInfo'):
            out['host'] = rh.stateInfo()
        return out

    # -- camera ---------------------------------------------------------------
    def setCamera(self, position, focal_point, view_up, parallel=None, parallel_scale=None) -> dict:
        view = self._view()
        cam = view.renderer().GetActiveCamera()
        camera_lens.releaseWideLens(cam)
        cam.SetPosition(*position); cam.SetFocalPoint(*focal_point)
        cam.SetViewUp(*view_up); cam.OrthogonalizeViewUp()
        camera_lens.keepProjectionAfterMove(cam)
        if parallel is not None and bool(parallel) != bool(cam.GetParallelProjection()):
            cam._ffStraight = None; cam.SetParallelProjection(1 if parallel else 0)
        if parallel_scale is not None:
            cam.SetParallelScale(parallel_scale)
        view.renderer().ResetCameraClippingRange()
        self._refresh()
        return self.camera()

    def lookAlong(self, direction, up) -> dict:
        self._view().lookAlong(tuple(direction), tuple(up))
        return self.camera()

    def standardView(self, view) -> dict:
        self._graphicCanvas()._setStandardView(view)
        return self.camera()

    def fit(self) -> dict:
        self._view().fitCamera()
        return self.camera()

    def snapAxis(self) -> dict:
        self._view().alignCamera()
        return self.camera()

    def roll(self) -> dict:
        self._view().rollCamera()
        return self.camera()

    def setProjection(self, parallel, remember=False) -> dict:
        if remember:
            self._graphicCanvas()._setParallel(bool(parallel))
        else:
            b = self._button('perspective')
            if b is not None and b.isChecked() != bool(parallel):
                b.setChecked(bool(parallel))       # its toggled slot sets the projection
            else:
                self._view().setParallelProjection(bool(parallel))
        return self.camera()

    # -- canvas toolbar toggles -------------------------------------------------
    def _toggle(self, key, name, visible, clickedSlot=None) -> dict:
        b = self._button(name)
        if b is None:
            raise _refused('no_canvas', f'the canvas has no {key} button')
        if b.isChecked() != bool(visible):
            b.setChecked(bool(visible))
            if clickedSlot is not None:          # wired to clicked, which setChecked does not emit
                getattr(self._canvas(), clickedSlot)(bool(visible))
        return {key: bool(b.isChecked())}

    def setAxes(self, visible) -> dict:
        return self._toggle('axes', 'axis', visible)

    def setCubeAxes(self, visible) -> dict:
        return self._toggle('cube_axes', 'cubeAxis', visible)

    def setRuler(self, visible) -> dict:
        return self._toggle('ruler', 'ruler', visible)

    def setRotationCenter(self, visible) -> dict:
        return self._toggle('rotation_center', 'rotationCenter', visible, '_toggleRotationCenter')

    # -- R11.19 r1119-g: the Setup mesh drawn as context on Results pages -------------
    def meshContext(self) -> dict:
        from foamflow.view.shell.setup_display import resultsMeshContext
        return resultsMeshContext()

    def setMeshContext(self, visible, edges=None) -> dict:
        """The Display list's Setup-mesh rows on Results pages: draw the context mesh
        (the Setup mesh, or the Results canvas's base mesh) or not, with or without
        its cell edges.  Results pages only; the Setup pages' view is not changed."""
        from foamflow.view.shell.setup_display import setResultsMeshContext
        setResultsMeshContext(visible=bool(visible), edges=None if edges is None else bool(edges))
        self._tools._applySetupMeshContext(self._tools._shell.lastPage(), render=True)
        return self.meshContext()

    def setBackgroundColors(self, color1=None, color2=None) -> dict:
        from PySide6.QtGui import QColor
        canvas = self._canvas()
        if color1 is not None:
            canvas._setBackground1(QColor.fromRgbF(*color1))
        if color2 is not None:
            canvas._setBackground2(QColor.fromRgbF(*color2))
        self._refresh()
        return self.state()['background']

    def setBackgroundPreset(self, preset, clear_custom_colours=False) -> dict:
        """FF-0396: one path for a preset, whoever asks (View > Background, the scene menu, the API):
        ``scene_tools.setBackgroundStyle`` drops the graphic's own colours, then the canvas applies the
        preset. View > Background kept them, so a later load could bring them back over the preset.
        ``clear_custom_colours`` is still taken (recorded calls pass it); it no longer picks a path."""
        from foamflow.view.results.graphics import scene_tools
        scene_tools.setBackgroundStyle(self._graphicCanvas(), preset)
        return self.state()['background']

    def setLogColormap(self, on) -> dict:
        self._graphicCanvas()._toggleLogColormap(bool(on))
        return {'on': bool(on)}

    def setLegends(self, visible) -> dict:
        canvas = self._canvas()
        b = getattr(canvas, '_legendButton', None)
        if b is not None and b.isChecked() != bool(visible):
            b.setChecked(bool(visible))
        elif hasattr(canvas, 'setLegendsVisible'):
            canvas.setLegendsVisible(bool(visible))
        return {'visible': bool(visible)}

    def setMouseMapping(self, preset) -> dict:
        canvas = self._canvas()
        if hasattr(canvas, '_setMouseMapping'):
            canvas._setMouseMapping(preset)
        else:
            from foamflow.view.results.graphics import interactor_styles
            interactor_styles.savePreset(preset)
            interactor_styles.applyPreset(self._view(), preset)
        return {'preset': preset}

    # -- picking ------------------------------------------------------------------
    def setPickMode(self, mode=None) -> dict:
        canvas = self._tools._canvas()
        if canvas is None or not hasattr(canvas, 'setPickMode'):
            raise _refused('no_canvas', 'the canvas has no pick tools')
        try:
            canvas.setPickMode(mode)
        except Exception:
            logger.exception('pick mode not set')
        self._tools._syncPick(mode)
        return {'mode': canvas.pickMode() if hasattr(canvas, 'pickMode') else mode}

    def pick(self, x, y, add=False) -> dict:
        view = self._view()
        actor = view.pickActor(x, y)
        view.actorPicked.emit(actor, bool(add))
        return {'picked': actor is not None}

    def setClip(self, on, origin=None, normal=None) -> dict:
        canvas = self._tools._canvas()
        view = canvas.view() if canvas is not None and hasattr(canvas, 'view') else None
        fn = getattr(view, 'setClip', None)
        if fn is None:
            raise _refused('no_canvas', 'the canvas has no clip plane')
        try:
            fn(bool(on))
        except Exception:
            logger.exception('clip plane not toggled')
        clip = getattr(view, '_clip', None)
        if on and clip is not None and (origin is not None or normal is not None):
            widget, plane, _m = clip
            rep = widget.GetRepresentation()
            if origin is not None:
                plane.SetOrigin(*origin)
                rep.SetOrigin(*origin)
            if normal is not None:
                plane.SetNormal(*normal)
                rep.SetNormal(*normal)
            view.refresh()
        a = self._tools._actions.get('clip')
        clipped = bool(getattr(view, 'isClipped', lambda: False)())
        if a is not None and a.isChecked() != clipped:
            a.blockSignals(True)
            a.setChecked(clipped)   # nothing on the canvas: the button stays off
            a.blockSignals(False)
        return self.clip()

    # -- pictures and named views ----------------------------------------------------
    def snapshot(self, path, scale=1, transparent=False, white_paper=False, quality=95, dpi=0, samples=0,
                 include_legend=True, include_annotations=True) -> dict:
        from pathlib import Path
        from foamflow.commands import ExecutionFailed
        from foamflow.base.render import exporters
        from foamflow.view.results.graphics import scene_tools as st
        canvas = self._canvas()
        view = self._view()
        if hasattr(view, 'isVisible') and not view.isVisible():
            # FF-0395: a hidden render window cannot be read back; refuse before any file is made
            raise ExecutionFailed('the viewport is not shown on screen, so its picture cannot be taken: show '
                                  'the viewport (its window or tab), then save the picture again',
                                  path=str(path), reason='not_shown')
        options = {'path': Path(path), 'scale': scale, 'transparent': transparent, 'whitePaper': white_paper,
                   'quality': quality, 'dpi': dpi, 'samples': samples, 'includeLegend': include_legend,
                   'includeAnnotations': include_annotations}
        try:   # the body of scene_tools.captureWithOptions, without its message box
            saved = st._export_overlays.exportScreenshot(
                view.renderer().GetRenderWindow(), getattr(canvas, '_sceneManager', None), view.refresh, options,
                save=exporters.saveScreenshot, snapshot=lambda sm: st._snapshotBackground(sm),
                restore=lambda state: st._restoreBackground(state),
                overlays=lambda *a, **k: st._temporarilyApplyExportOverlays(*a, **k))
        except Exception as exc:  # noqa: BLE001
            raise ExecutionFailed(f'the picture was not saved: {exc}', path=str(path)) from exc
        from foamflow.services.results.media_service import MediaService
        MediaService().announce(saved)
        return {'path': str(saved)}

    @staticmethod
    def _namedViews(canvas) -> dict:
        import json
        return json.loads(canvas._graphic.renderOptions.get('views.named', '{}'))

    def namedViews(self) -> list:
        return sorted(self._namedViews(self._graphicCanvas()))

    def saveNamedView(self, name) -> dict:
        import json
        from foamflow.services.results.results_objects_service import ResultsObjectsService
        canvas = self._graphicCanvas()
        views = self._namedViews(canvas)
        views[name] = canvas._sceneManager.serializeCamera()
        canvas._graphic.renderOptions['views.named'] = json.dumps(views)
        ResultsObjectsService.save_graphic(canvas._graphic)
        return {'name': name, 'views': sorted(views)}

    def restoreNamedView(self, name) -> dict:
        from foamflow.commands import NotFound
        canvas = self._graphicCanvas()
        views = self._namedViews(canvas)
        if name not in views:
            raise NotFound(f'no view named {name!r}', name=name, views=sorted(views))
        canvas._sceneManager.restoreCamera(views[name])
        canvas._view.refresh()
        return self.camera()

    # -- viewport tools and chrome -------------------------------------------------------
    def triggerTool(self, tool) -> dict:
        if tool == 'charts':
            if self._tools._viewer is None:
                raise _refused('no_chrome', 'the chart viewer exists in the free layouts only')
            self._tools._viewer.open()
            return {'tool': tool, 'open': bool(self._tools._viewer.isOpen())}
        if self._tools._display is None:
            raise _refused('no_chrome', 'the display list exists in the free layouts only')
        self._tools._display.toggleOpen()
        return {'tool': tool, 'open': bool(self._tools._display.isOpen())}

    def setPinned(self, edge, pinned) -> dict:
        self._chrome().setPinned(edge, bool(pinned))
        return self.chromeState()

    def hostAction(self, label) -> dict:
        from foamflow.commands import NotFound
        rh = self._resultsHost()
        if rh is None or not hasattr(rh, 'runAction'):
            raise _refused('no_canvas', 'the window has no Results viewport')
        if not rh.runAction(label):
            raise NotFound(f'the viewport card has no action {label!r}', label=label,
                           actions=rh.stateInfo()['actions'])
        return {'label': label}


def _attachCommandHost(self) -> None:
    from foamflow.commands.shell import host
    self._commandHost = ViewportCommandHost(self)
    host.attach('viewport', self._commandHost)


def _cmd(self, op: str, method: str, **params):
    """A slot's action as the viewport operation ``op``; outside the live window
    the provider's ``method`` runs directly (see ``viaCommand``). None when
    refused (the slots ignored a missing canvas or graphic the same way)."""
    def local():
        from foamflow.commands import CommandError
        try:
            prov = getattr(self, '_commandHost', None)
            if prov is None:   # built without __init__ (a test double)
                prov = self._commandHost = ViewportCommandHost(self)
            return getattr(prov, method)(**params)
        except CommandError as exc:
            logger.debug('%s refused: %s', op, exc)
            return None
    return viaCommand(op, params, local, owner=self)


#: View Settings slots that are operations (the others open a dialog)
_VIEW_SETTING_OPS = {'_setBackground': ('viewport.background.preset.set', 'setBackgroundPreset', 'preset'),
                     '_toggleLogColormap': ('viewport.colormap.log.set', 'setLogColormap', 'on')}


ViewportTools._attachCommandHost = _attachCommandHost
ViewportTools._cmd = _cmd


# ==== VF4 (D1) tail block: a named view is saved by results.graphic_edit.save ====================
# viewport.named_view.save sets the camera into the graphic's render options; the graphic's
# store write is the graphic save operation (the store's own exception comes back as before).
# With no project open the old body runs.
def _saveNamedViewVF4(self, name) -> dict:
    import json

    from foamflow.commands.results_graphics import client
    if not client.store_open():
        return ViewportCommandHost.saveNamedViewLocal(self, name)

    canvas = self._graphicCanvas()
    views = self._namedViews(canvas)
    views[name] = canvas._sceneManager.serializeCamera()
    canvas._graphic.renderOptions['views.named'] = json.dumps(views)
    client.save(canvas._graphic)
    return {'name': name, 'views': sorted(views)}


for _slot, _new in (('saveNamedView', _saveNamedViewVF4),):
    setattr(ViewportCommandHost, _slot + 'Local', getattr(ViewportCommandHost, _slot))
    _new.__name__ = _slot
    _new.__qualname__ = 'ViewportCommandHost.' + _slot
    setattr(ViewportCommandHost, _slot, _new)
del _slot, _new
# ==== end of the VF4 (D1) tail block ======================================================================


# ==== step 4 S5 tail block (FF-0429) ======================================================================
# Appended so no register-cited line above moves. projectPath read ``app.project``, which the App has
# not got, so it always answered None; the open project is ``Project.instance()``.
def _projectPath(self):
    try:
        from foamflow.coredb.project import Project
        project = Project.instance()
        return None if project is None else str(project.path)
    except Exception:  # noqa: BLE001 - no project open, or one half closed (no stored path)
        return None


_projectPath.__name__ = 'projectPath'
_projectPath.__qualname__ = 'ViewportCommandHost.projectPath'
_projectPath.__wrapped__ = ViewportCommandHost.projectPath
ViewportCommandHost.projectPath = _projectPath
# ==== end of the step 4 S5 tail block ====================================================================
