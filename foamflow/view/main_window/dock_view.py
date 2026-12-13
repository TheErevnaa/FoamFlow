#!/usr/bin/env python
# -*- coding: utf-8 -*-

import base64
import logging

from PySide6.QtCore import QMargins
from PySide6.QtWidgets import QVBoxLayout, QWidget
from PySide6QtAds import CDockManager, CDockWidget, DockWidgetArea

from foamflow.coredb.app_settings import AppSettings

logger = logging.getLogger(__name__)


class DockView(QWidget):
    """Region C: one allow-listed family of centre tabs.

    This manager deliberately has no API for left/right/bottom docking. Forms
    remain the middle splitter child and detailed editors remain ordinary
    modeless windows.
    """
    # QtAds default colors inactive tab labels with palette(dark), which is
    # invisible against the dark window background in dark mode.
    _TAB_LABEL_OVERRIDE = '\nads--CDockWidgetTab QLabel { color: palette(placeholder-text); }'

    STANDARD_NAMES = frozenset({
        'regionC.mesh', 'regionC.console', 'regionC.residuals',
        'regionC.monitor',
    })

    def __init__(self, menu, parent=None):
        super().__init__(parent)
        self.setObjectName('regionC')
        self.setMinimumWidth(420)
        CDockManager.setFloatingContainersTitle('FoamFlow')   # a floated dock window read "python"
        self._dockManager = CDockManager(self)
        self._baseStyleSheet = self._dockManager.styleSheet()
        self._applyTabLabelOverride()
        self._menu = menu
        self._centralArea = None
        self._docks = {}

        # The override references palette() roles, so it tracks the theme; re-apply
        # on theme change to force QtAds to re-polish its tabs/title bars.
        from foamflow.view.theming import themeManager
        themeManager.themeChanged.connect(self._applyTabLabelOverride)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(QMargins(0, 0, 0, 0))
        layout.addWidget(self._dockManager)

    def close(self):
        self.saveLayout()
        for dockWidget in self._dockManager.dockWidgets():
            widget = dockWidget.widget()
            if widget is not None:
                widget.close()

        self._dockManager.deleteLater()

        super().close()

    def _applyTabLabelOverride(self, *_):
        self._dockManager.setStyleSheet(
            self._baseStyleSheet + self._TAB_LABEL_OVERRIDE + self._modernStyle())

    @staticmethod
    def _modernStyle() -> str:
        """Mockup output area: flat tabs on the panel colour, the current tab a
        rounded pill, hairline dividers instead of QtAds' dark splitter bars.
        The splitter rules repeat QtAds' own selector so they are at least as
        specific and, coming later, win; dividers use the quiet token."""
        from foamflow.view.theming import themeManager
        if themeManager.tokens() is None:
            return ''
        c = themeManager.colorHex
        return '''
ads--CDockContainerWidget, ads--CDockAreaWidget {{ background: {bg}; border: none; }}
ads--CDockContainerWidget > QSplitter {{ padding: 0; }}
ads--CDockContainerWidget ads--CDockSplitter::handle {{ background: {border}; }}
ads--CDockContainerWidget ads--CDockSplitter::handle:horizontal {{ width: 1px; }}
ads--CDockContainerWidget ads--CDockSplitter::handle:vertical {{ height: 1px; }}
ads--CDockAreaTitleBar {{ background: {bg}; border: none; border-bottom: 1px solid {border};
    padding: 0 6px; min-height: 31px; max-height: 31px; }}
ads--CDockWidgetTab {{ background: transparent; border: none; border-bottom: 2px solid transparent;
    border-radius: 6px; padding: 2px 1px 0 2px; margin: 3px 2px; }}  /* .con .tab: 10 px a side, QtAds adds 8/9 */
ads--CDockWidgetTab:hover {{ background: {hover}; }}
ads--CDockWidgetTab[activeTab="true"] {{ background: {hover}; border-bottom-color: {accent}; }}
ads--CDockWidgetTab QLabel {{ color: {muted}; }}
ads--CDockWidgetTab[activeTab="true"] QLabel {{ color: {text}; }}
ads--CTitleBarButton {{ background: transparent; border: none; border-radius: 6px; padding: 3px; }}
ads--CTitleBarButton:hover {{ background: {hover}; }}
ads--CDockWidget {{ background: {bg}; border: none; }}
ads--CDockAreaWidget[shellClassicTabs="true"] ads--CDockAreaTitleBar {{ background: {el};
    padding: 0; min-height: 28px; max-height: 28px; }}
ads--CDockAreaWidget[shellClassicTabs="true"] ads--CDockAreaTabBar,
ads--CDockAreaWidget[shellClassicTabs="true"] QWidget#tabsContainerWidget {{ background: {el}; }}
ads--CDockAreaWidget[shellClassicTabs="true"] ads--CTitleBarButton {{ min-width: 0; max-width: 0;
    padding: 0; margin: 0; border: none; }}
/* .ctabs span: 14px each side of the label. QtAds' tab layout already adds
   8 px left and 9 px right (2 x and 2.33 x a quarter line height) around it, so
   the padding is the rest; the active tab's 2 px accent sits inside the box
   (the mockup's inset shadow), so it takes 2 px off the bottom padding. */
ads--CDockAreaWidget[shellClassicTabs="true"] ads--CDockWidgetTab {{ background: transparent;
    border: none; border-right: 1px solid {border}; border-radius: 0; margin: 0;
    padding: 0 5px 0 6px; }}
ads--CDockAreaWidget[shellClassicTabs="true"] ads--CDockWidgetTab[activeTab="true"] {{
    background: {bg}; border: none; border-right: 1px solid {border}; border-top: 2px solid {accent};
    border-radius: 0; margin: 0; padding: 0 5px 2px 6px; }}
'''.format(el=c('outline.bg'), bg=c('output.bg'), border=c('border.subtle'), hover=c('bg.hover'),
           elevated=c('bg.elevated'), muted=c('text.muted'), text=c('text.primary'),
           accent=c('accent'))

    @property
    def manager(self):
        return self._dockManager

    def addCentralDockWidget(self, dockWidget):
        self.addDockWidget(dockWidget)

    def addDockWidget(self, dockWidget):
        """Admit an output dock as a sibling centre tab only."""
        name = dockWidget.objectName()
        if not name:
            title = dockWidget.windowTitle().strip().lower().replace(' ', '-')
            name = f'regionC.{title}'
            dockWidget.setObjectName(name)
        if name == 'workspaceCentralDock' or 'workspace' in name.lower():
            raise ValueError('Workspace widgets are not allowed in Region C')
        if name in self._docks and self._docks[name] is not dockWidget:
            raise ValueError(f'duplicate Region C dock: {name}')
        if name in self.STANDARD_NAMES:
            # Mesh, Console, Residuals and Monitor are permanent shell tabs.
            # They can be focused but not closed, floated, auto-hidden, or
            # dragged into a new main-window column.
            dockWidget.setFeatures(
                CDockWidget.DockWidgetFeature.DockWidgetFocusable)
        else:
            dockWidget.setFeatures(
                CDockWidget.DockWidgetFeature.DockWidgetClosable
                | CDockWidget.DockWidgetFeature.DockWidgetMovable
                | CDockWidget.DockWidgetFeature.DockWidgetFloatable
                | CDockWidget.DockWidgetFeature.DockWidgetFocusable)
        if self._centralArea is None:
            self._centralArea = self._dockManager.addDockWidget(
                DockWidgetArea.CenterDockWidgetArea, dockWidget)
        else:
            self._dockManager.addDockWidgetTabToArea(
                dockWidget, self._centralArea)
        self._docks[name] = dockWidget
        # Re-apply the override so tabs added before this point are re-polished
        # alongside the new one — otherwise only the last-added tab picks it up.
        self._applyTabLabelOverride()
        if name not in self.STANDARD_NAMES:
            self._menu.addAction(dockWidget.toggleViewAction())

    def focusDock(self, dockWidget):
        if dockWidget not in self._docks.values():
            return False
        dockWidget.toggleView(True)
        try:
            dockWidget.setAsCurrentTab()
        except Exception:
            dockWidget.raise_()
        return True

    def activeDock(self):
        if self._centralArea is None:
            return None
        try:
            return self._centralArea.currentDockWidget()
        except Exception:
            return None

    def outputDocks(self):
        return tuple(
            dock for name, dock in self._docks.items()
            if name != 'regionC.mesh')

    # -- DockPlacer (plan 5.3.1) ------------------------------------------

    def meshDock(self):
        return self._docks.get('regionC.mesh')

    def placeOutput(self, arrangement, place, sizes):
        from foamflow.view.shell.output_host import placeDocks
        return placeDocks(self._dockManager, self.meshDock(), self.outputDocks(),
                          arrangement, place, sizes)

    def setCentralRendering(self, central):
        """Outside Classic the Mesh dock is the only centre tab and its tab
        bar is hidden (S-01 fallback); Classic shows the tab bar again."""
        self._centralRendering = bool(central)
        mesh = self.meshDock()
        area = mesh.dockAreaWidget() if mesh is not None else None
        if area is None:
            return
        # S-01: never setCentralWidget again; the per-area flag hides the bar
        # while Mesh is alone and shows it when an output dock tabs in.
        try:
            from PySide6QtAds import CDockAreaWidget
            area.setDockAreaFlag(
                CDockAreaWidget.eDockAreaFlag.HideSingleWidgetTitleBar, bool(central))
            # the flag alone is read on the next dock change: apply it now
            # (mockup Classic shows Mesh | Console | Residuals | Monitor)
            area.updateTitleBarVisibility()
            # the mockup's tab row is tabs only: no tabs-menu/undock/close/
            # minimise buttons at its right end
            import PySide6QtAds as ads
            T = ads.ads.TitleBarButton
            bar = area.titleBar()
            zeroed = getattr(self, '_classicZeroed', [])
            if central:
                for b, w in zeroed:     # only what Classic hid (the strip owns its own)
                    b.setMaximumWidth(w)
                zeroed = []
            elif not zeroed:
                for which in (T.TitleBarButtonTabsMenu, T.TitleBarButtonUndock,
                              T.TitleBarButtonClose, T.TitleBarButtonAutoHide,
                              T.TitleBarButtonMinimize):
                    b = bar.button(which)
                    if b is not None:
                        zeroed.append((b, b.maximumWidth()))
                        b.setMaximumWidth(0)
            self._classicZeroed = zeroed
            # the mockup's `.ctabs` look (dock_view._modernStyle) on this area only
            area.setProperty('shellClassicTabs', not central)
            for w in [area, bar] + bar.findChildren(QWidget):
                w.style().unpolish(w)
                w.style().polish(w)
        except Exception:
            logger.debug('Region C title bar not toggled', exc_info=True)

    def setOutputVisible(self, visible):
        docks = self.outputDocks()
        for dock in docks:
            dock.toggleView(bool(visible))
        if visible and docks:
            self.focusDock(docks[0])
        return any(not dock.isClosed() for dock in docks)

    def outputVisible(self):
        return any(not dock.isClosed() for dock in self.outputDocks())

    def saveLayout(self):
        try:
            state = bytes(self._dockManager.saveState(2))
            AppSettings.setRegionCDockState(
                base64.b64encode(state).decode('ascii'))
        except Exception:
            logger.warning('Could not save Region C tab layout', exc_info=True)

    def restoreLayout(self):
        try:
            encoded = AppSettings.getRegionCDockState()
        except Exception:
            logger.debug('Region C settings are not initialized', exc_info=True)
            return False
        if not encoded:
            return False
        # A legacy state containing the removed Workspace dock is rejected
        # before QtAds can interpret it.
        try:
            state = base64.b64decode(encoded.encode('ascii'), validate=True)
            if b'workspaceCentralDock' in state or b'Workspace' in state:
                return False
            restored = bool(self._dockManager.restoreState(state, 2))
        except Exception:
            logger.warning('Ignoring invalid Region C tab layout', exc_info=True)
            return False
        if not restored:
            return False
        # The registered inventory is the allow-list. Unknown restored docks
        # and non-centre areas invalidate the whole state.
        known = set(self._docks.values())
        central = set(self._centralArea.dockWidgets()) if self._centralArea else set()
        if (any(dock not in known for dock in self._dockManager.dockWidgets())
                or central != known):
            self._normalizeCenterTabs()
            return False
        return True

    def _normalizeCenterTabs(self):
        if self._centralArea is None:
            return
        for dock in self._docks.values():
            if dock not in self._centralArea.dockWidgets():
                self._dockManager.addDockWidgetTabToArea(
                    dock, self._centralArea)

    def removeDockWidget(self, dockWidget):
        if dockWidget.objectName() not in self.STANDARD_NAMES:
            self._menu.removeAction(dockWidget.toggleViewAction())
        self._docks.pop(dockWidget.objectName(), None)
        self._dockManager.removeDockWidget(dockWidget)


# FF-0484 (D-SWP-1): a click on an output dock's tab runs the operation shell.dock.focus, as an API client's
# call does. The dock library's own click handling makes the dock current; the tab's ``clicked`` then asks
# the operation, which emits the same click inside the operation (the shell controller's command depth is
# then set, so this slot does nothing a second time). No shell provider for this window, or an operation
# running: the click is the library's alone, as before. Appended so no register-cited line moves.
def _dockTabClicked(dockView, name) -> None:
    from foamflow.commands.shell import host
    prov = host.attached('shell')
    ctl = prov.controller() if prov is not None and hasattr(prov, 'controller') else None
    if ctl is None or getattr(ctl, '_dockView', None) is not dockView or getattr(ctl, '_commandDepth', 0):
        return
    from foamflow.commands import execute, session
    try:
        if session().depth:
            return
    except Exception:  # noqa: BLE001 - no session: the library's click alone
        return
    res = execute('shell.dock.focus', {'name': name})
    if not res['ok']:
        _tellRefused('shell.dock.focus', res['error'], logger)


_addDockWidgetLocal = DockView.addDockWidget


def _addDockWidgetRouted(self, dockWidget):
    _addDockWidgetLocal(self, dockWidget)
    name = dockWidget.objectName()
    try:
        tab = dockWidget.tabWidget()
    except Exception:  # noqa: BLE001 - no tab widget: nothing to route
        return
    if tab is not None and not getattr(dockWidget, '_tabRoutedFF0484', False):
        dockWidget._tabRoutedFF0484 = True
        tab.clicked.connect(lambda: _dockTabClicked(self, name))


_addDockWidgetRouted.__name__ = 'addDockWidget'
_addDockWidgetRouted.__qualname__ = 'DockView.addDockWidget'
_addDockWidgetRouted.__wrapped__ = _addDockWidgetLocal
DockView.addDockWidget = _addDockWidgetRouted


# FF-0511 (2026-11-21; module tail): a refusal of the routed slots above that call ``execute`` (or
# ``call_async``) themselves is told through the main window's one refusal notice
# (commands.shell.host.refused, FF-0468), which also logs it; it reached only the debug log.
# Appended so no cited line moves (FF-H712).
def _tellRefused(op, error, log=None):
    from foamflow.commands.shell import host as _refusalHost
    return _refusalHost.refused(op, error, log)
