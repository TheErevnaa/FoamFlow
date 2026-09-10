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
        self._dockManager.setStyleSheet(self._baseStyleSheet + self._TAB_LABEL_OVERRIDE)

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
