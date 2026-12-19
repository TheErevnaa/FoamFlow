# -*- coding: utf-8 -*-
"""The main window's one 32 px title row (owner spec 2026-12-07, GW.6 chrome
points 1 and 2), as FoamMesh has it.

``TitleRowMixin`` goes first in ``MainWindow``'s bases. Just before the
window is first shown (the geometry is set by then) it moves the menu bar
into a ``title_bar.TitleBar`` row (icon, menus, the open case's name,
minimise / maximise / close), makes that row the window's menu widget and
installs the platform's window chrome (``theming.window_chrome``): on Windows
the native frame stays and the non-client messages are answered, so drag,
Aero Snap and the resize edges are the system's own; elsewhere the window is
frameless and the compositor moves and resizes it.

``FOAMFLOW_NATIVE_TITLE_BAR=1`` keeps the native caption and the menu row of
its own (the opt-out). On Qt's offscreen and minimal platforms (the tests)
the row is built only with ``FOAMFLOW_FORCE_TITLE_BAR=1``. Every menu,
action, shortcut and objectName is the menu bar's own: the bar is moved, not
rebuilt.

The application's name stays in the window title (the taskbar shows it); the
row shows only the case's name (``caseTitle``).
"""
from __future__ import annotations

import logging
from pathlib import PureWindowsPath

logger = logging.getLogger(__name__)


def caseTitle(windowTitle: str) -> str:
    """'FoamFlow [build ...] — name (C:\\\\...\\\\case)' -> 'name';
    'FoamFlow [build ...] — Unsaved Project' -> 'Unsaved Project';
    'FoamFlow [build ...] — C:\\\\...\\\\case' -> 'case'; no case -> ''."""
    _head, sep, rest = (windowTitle or '').partition(' \u2014 ')
    if not sep:
        return ''
    rest = rest.strip()
    if rest.endswith(')') and ' (' in rest:
        return rest[:rest.rindex(' (')].strip()
    return PureWindowsPath(rest).name or rest


class TitleRowMixin:
    """See the module. Holds ``_titleBar`` and ``_windowChrome``."""

    _titleBar = None
    _windowChrome = None
    _titleRowTried = False

    # -- the menu bar, also while it sits in the row ------------------------- #

    def menuBar(self):
        """Once the row is the menu widget, ``QMainWindow.menuBar()`` would
        find no QMenuBar there, make a new empty one and set it in the row's
        place (deleting the row), so every caller reaches the real one here."""
        menubar = getattr(getattr(self, '_ui', None), 'menubar', None)
        if menubar is not None:
            return menubar
        return super().menuBar()

    def titleBar(self):
        """The 32 px title row, or None with the native caption."""
        return self._titleBar

    def windowChrome(self):
        """The installed window chrome, or None with the native caption."""
        return self._windowChrome

    # -- install before the first show ------------------------------------- #

    def setVisible(self, visible: bool) -> None:
        if visible and not self._titleRowTried:
            self._titleRowTried = True
            try:
                self._installTitleRow()
            except Exception:                            # noqa: BLE001
                logger.exception('title row not installed; the native caption stays')
                self._dropTitleBar()
            _placeResourceMeters(self)
        super().setVisible(visible)

    def _installTitleRow(self) -> None:
        from foamflow.view.theming import window_chrome
        if not window_chrome.wanted():
            return
        self._buildTitleBar()
        self._installWindowChrome()

    def _buildTitleBar(self) -> None:
        """The menu bar moves into the row, which becomes the menu widget.
        Moving the menu bar out of the window takes it off the main window's
        layout, so ``setMenuWidget`` has nothing to delete."""
        from foamflow.view.main_window.title_bar import TitleBar
        menubar = self.menuBar()
        self._menubarFit = (menubar.sizePolicy(), menubar.minimumWidth(),
                            menubar.maximumWidth(), menubar.minimumHeight(),
                            menubar.maximumHeight())
        # the case's name is the row's own title now: the corner label the
        # shell put at the menu bar's right end would say it twice
        corner = menubar.cornerWidget()
        if corner is not None and corner.objectName() == 'shell.menubar.title':
            corner.hide()
        # owner spec point 2: a 24 px bar; the titles are 23 px (base.qss.tmpl)
        menubar.setFixedHeight(24)
        bar = TitleBar(self, menubar)
        bar.set_title_transform(caseTitle)
        self.setMenuWidget(bar)
        self._titleBar = bar

    def _dropTitleBar(self) -> None:
        """Back to the native caption and a menu row of its own."""
        bar = self._titleBar
        if bar is None:
            return
        self._titleBar = None
        menubar = self.menuBar()
        self.removeEventFilter(bar)
        menubar.removeEventFilter(bar)
        menubar.setParent(self)
        fit = self.__dict__.pop('_menubarFit', None)
        if fit is not None:
            policy, minW, maxW, minH, maxH = fit
            menubar.setSizePolicy(policy)
            menubar.setMinimumWidth(minW)
            menubar.setMaximumWidth(maxW)
            menubar.setMinimumHeight(minH)
            menubar.setMaximumHeight(maxH)
        corner = menubar.cornerWidget()
        if corner is not None and corner.objectName() == 'shell.menubar.title':
            corner.show()
        _unplaceResourceMeters(self)    # the meters leave the row before it goes
        self.setMenuBar(menubar)        # deletes the row it replaces
        menubar.show()

    def _installWindowChrome(self) -> None:
        bar = self._titleBar
        if bar is None:
            return
        from foamflow.view.theming import window_chrome
        chrome = window_chrome.install(self, bar)
        if chrome is None:
            logger.warning('Own title bar not installed: the native caption '
                           'and the menu row are used')
            self._dropTitleBar()
            return
        self._windowChrome = chrome
        if not hasattr(chrome, 'normal_geometry'):
            # the Windows chrome connects the system menu itself
            bar.systemMenuRequested.connect(chrome.show_system_menu)
        chrome.sync()
        self._syncTitleBarTheme()
        try:
            from foamflow.view.theming.theme_manager import themeManager
            themeManager.themeChanged.connect(self._onTitleRowTheme)
        except Exception:                                # noqa: BLE001
            logger.debug('title row theme not followed', exc_info=True)

    def _onTitleRowTheme(self, *_args) -> None:
        chrome = self._windowChrome
        if chrome is None:
            return
        try:
            if hasattr(chrome, 'normal_geometry'):
                chrome.sync()           # the Windows frame's border and dark mode
            self._syncTitleBarTheme()
        except Exception:                                # noqa: BLE001
            logger.debug('title row theme not applied', exc_info=True)

    def _syncTitleBarTheme(self) -> None:
        """The frameless chrome paints its own 1 px border in the theme's
        border colour; the row itself is styled by the application sheet."""
        setter = getattr(self._windowChrome, 'set_border_color', None)
        if not callable(setter):
            return
        try:
            from foamflow.view.theming.theme_manager import themeManager
            setter(themeManager.colorHex('border.subtle')
                   if themeManager.tokens() is not None else None)
        except Exception:                                # noqa: BLE001
            logger.debug('the window border colour was not set', exc_info=True)

    # -- Qt virtuals ---------------------------------------------------------- #

    def nativeEvent(self, eventType, message):
        """Windows messages for the row go to the chrome first (hit test,
        caption area, the maximise button's snap layouts)."""
        chrome = self._windowChrome
        if chrome is not None:
            answer = chrome.native_event(eventType, message)
            if answer is not None:
                return answer
        return super().nativeEvent(eventType, message)

    def showEvent(self, event):
        super().showEvent(event)
        chrome = self._windowChrome
        if chrome is not None and hasattr(chrome, 'normal_geometry') and not event.spontaneous():
            # by now the native-sibling rule may have made the row a native
            # window, whose hit test the chrome hands on
            chrome.sync()

    def normalGeometry(self):
        """While maximised, Qt's restored rectangle is off by the frame
        thickness under the Windows chrome; the chrome knows the right one
        (the window's saved layout reads this)."""
        chrome = self._windowChrome
        getter = getattr(chrome, 'normal_geometry', None)
        if callable(getter) and not self.__dict__.get('_inNormalGeometry'):
            # the chrome reads QWidget.normalGeometry() itself: no recursion
            self._inNormalGeometry = True
            try:
                return getter()
            except Exception:                            # noqa: BLE001
                logger.debug('chrome normal geometry not read', exc_info=True)
            finally:
                self._inNormalGeometry = False
        return super().normalGeometry()


# The CPU and RAM meters (2026-12-19; module tail): placed in the row once it is built, or under the
# native caption in the menu bar's right-hand corner (view/main_window/resource_meters.py).
def _placeResourceMeters(window) -> None:
    if getattr(window, '_resourceMeters', None) is None:
        return
    try:
        from foamflow.view.main_window import resource_meters
        resource_meters.place(window)
    except Exception:                                    # noqa: BLE001
        logger.exception('the CPU and RAM meters were not placed')


def _unplaceResourceMeters(window) -> None:
    if getattr(window, '_resourceMeters', None) is None:
        return
    from foamflow.view.main_window import resource_meters
    resource_meters.unplace(window)


# Inside an Erevnaa.AI tab (handover "one tab behaviour", 2026-12-19; module tail): with EREVNAA_HOSTED
# set nothing minimises the window. showMinimized() does nothing, a Windows minimise command (the system
# menu, Win+Down) is swallowed, and a minimise that happens anyway is undone (the maximised state kept).
# Without the variable nothing changes.
WM_SYSCOMMAND = 0x0112
SC_MINIMIZE = 0xF020


def _hostedNow() -> bool:
    from foamflow.core_utils.hosting import isHosted
    return isHosted()


def _showMinimized(self) -> None:
    if _hostedNow():
        logger.debug('minimise ignored inside an Erevnaa.AI tab')
        return
    super(TitleRowMixin, self).showMinimized()


def _isMinimiseCommand(eventType, message) -> bool:
    """A Windows WM_SYSCOMMAND / SC_MINIMIZE message."""
    try:
        if bytes(eventType) != b'windows_generic_MSG':
            return False
        from ctypes import wintypes
        msg = wintypes.MSG.from_address(int(message))
        return msg.message == WM_SYSCOMMAND and (int(msg.wParam or 0) & 0xFFF0) == SC_MINIMIZE
    except Exception:                                    # noqa: BLE001
        return False


_nativeEventUnhosted = TitleRowMixin.nativeEvent


def _nativeEvent(self, eventType, message):
    if _hostedNow() and _isMinimiseCommand(eventType, message):
        return True, 0
    return _nativeEventUnhosted(self, eventType, message)


def _changeEvent(self, event):
    super(TitleRowMixin, self).changeEvent(event)
    from PySide6.QtCore import QEvent, Qt, QTimer
    if (event.type() == QEvent.Type.WindowStateChange and _hostedNow()
            and self.windowState() & Qt.WindowState.WindowMinimized):
        QTimer.singleShot(0, self, lambda: self.setWindowState(
            self.windowState() & ~Qt.WindowState.WindowMinimized))


_nativeEvent.__wrapped__ = _nativeEventUnhosted
TitleRowMixin.showMinimized = _showMinimized
TitleRowMixin.nativeEvent = _nativeEvent
TitleRowMixin.changeEvent = _changeEvent
