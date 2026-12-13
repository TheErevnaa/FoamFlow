#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Central theme controller.

Distinguishes the *configured* theme (what the user picked: SYSTEM/LIGHT/DARK)
from the *resolved* theme (what is actually shown: light/dark). When configured
is SYSTEM the resolved value tracks the OS color scheme and can change with no
user action, so consumers must always read ``resolved()`` / the signal payload.

Erevnaa_AI host theme (2026-12-09, planning/HANDOVER_2026-12-09_erevnaa-host-theme.md):
when Erevnaa_AI starts FoamFlow it sets ``EREVNAA_THEME`` (light|dark) and
``EREVNAA_THEME_FILE`` (a JSON file ``{"theme": "light"|"dark"}`` it rewrites on
every change). The host theme then overrides the configured one for this run
only: it is never saved, the configured theme stays the user's saved choice, and
an explicit user choice (``setTheme``) saves as before, applies, and ends
following the host for the rest of the run. Neither variable set: nothing changes.
"""

import json
import logging
import os
import re
from enum import Enum
from typing import Mapping, Optional

from PySide6.QtCore import QFileSystemWatcher, QObject, Qt, Signal
from PySide6.QtGui import QColor, QFontDatabase
from PySide6.QtWidgets import QApplication

import resource_rc  # noqa: F401  Registers QSS indicator/icon resources.
from resources import resource
from foamflow.view.theming import qss_renderer
from foamflow.view.theming.palette import buildPalette
from foamflow.view.theming.tokens import TokenSet

logger = logging.getLogger(__name__)


# objectName prefixes of the viewport-first shell (I-08). base.qss.tmpl styles
# ``*[focusRing="true"]:focus``; ThemeManager widens that selector with Qt's
# ``[objectName^="..."]`` prefix match for each prefix below, so shell.* and
# results.* widgets get the ring from the stylesheet alone. This replaced an
# application-wide Python event filter that ran on every event (GUI stalls of
# 2-3.5 s at window start and project open, F2-1).
FOCUS_RING_PREFIXES = ('shell.', 'results.')

_FOCUS_RING_RULE = re.compile(r'^\*\[focusRing="true"\]:focus(?=\s*\{)', re.MULTILINE)


def focusRingSelectors() -> str:
    """The selector list that marks a focused shell.* / results.* widget."""
    prefixed = ', '.join(f'*[objectName^="{p}"]:focus' for p in FOCUS_RING_PREFIXES)
    return f'*[focusRing="true"]:focus, {prefixed}'


def withFocusRingSelectors(css: str) -> str:
    """Widen the template's focus-ring rule to the objectName prefixes."""
    widened, count = _FOCUS_RING_RULE.subn(focusRingSelectors(), css, count=1)
    if count == 0:
        logger.warning('Focus-ring rule not found in the stylesheet; shell focus ring not applied')
    return widened


HOST_THEME_ENV = 'EREVNAA_THEME'
HOST_THEME_FILE_ENV = 'EREVNAA_THEME_FILE'
HOST_THEMES = ('light', 'dark')


def hostTheme(environ: Mapping[str, str]) -> Optional[str]:
    """The Erevnaa_AI shell's theme from ``environ``: 'light', 'dark', or None
    (unset, empty or any other value: not hosted / keep what is on screen)."""
    value = (environ.get(HOST_THEME_ENV) or '').strip()
    return value if value in HOST_THEMES else None


def readHostThemeFile(path) -> Optional[str]:
    """'light' / 'dark' from the host theme file, or None when the file is
    missing, empty, unparsable or holds anything else. Never raises."""
    try:
        text = open(path, encoding='utf-8').read()
        data = json.loads(text) if text.strip() else None
    except (OSError, ValueError, UnicodeError):
        return None
    value = data.get('theme') if isinstance(data, dict) else None
    return value if value in HOST_THEMES else None


class Theme(str, Enum):
    SYSTEM = 'system'
    LIGHT = 'light'
    DARK = 'dark'


class ThemeManager(QObject):
    # Emits the RESOLVED theme name: 'light' | 'dark'.
    themeChanged = Signal(str)

    def __init__(self):
        super().__init__()
        self._app: Optional[QApplication] = None
        self._configured: Theme = Theme.SYSTEM
        self._resolved: str = 'dark'
        self._tokens: Optional[TokenSet] = None
        self._template: Optional[str] = None
        self._host: Optional[str] = None            # Erevnaa_AI's theme; None: not hosted
        self._hostReleased: bool = False            # the user chose a theme: stop following
        self._hostFile: Optional[str] = None
        self._hostWatcher: Optional[QFileSystemWatcher] = None

    # ------------------------------------------------------------------ setup
    def initialize(self, app: QApplication) -> None:
        self._app = app
        self._loadFonts()
        self._template = resource.file('theme/base.qss.tmpl').read_text(encoding='utf-8')

        from foamflow.coredb.app_settings import AppSettings
        try:
            self._configured = Theme(AppSettings.getTheme())
        except (ValueError, Exception):
            self._configured = Theme.SYSTEM

        # Erevnaa_AI host theme: for this run only, never saved (rule 2).
        self._host = hostTheme(os.environ)
        self._startHostWatcher(os.environ.get(HOST_THEME_FILE_ENV) or '')

        # Track live OS color-scheme changes when following the system.
        hints = app.styleHints()
        if hasattr(hints, 'colorSchemeChanged'):
            hints.colorSchemeChanged.connect(self._onOsSchemeChanged)

        self._apply()

    def _loadFonts(self) -> None:
        for fontFile in ('PretendardVariable.ttf', 'Pretendard-Bold.ttf'):
            path = resource.file(fontFile)
            if path.exists():
                if QFontDatabase.addApplicationFont(str(path)) < 0:
                    logger.warning('Failed to load font %s', fontFile)

    # ------------------------------------------------------------------ state
    def configured(self) -> Theme:
        return self._configured

    def resolved(self) -> str:
        return self._resolved

    def host(self) -> Optional[str]:
        """The Erevnaa_AI host theme in force ('light' / 'dark'), or None."""
        return self._host

    def tokens(self) -> Optional[TokenSet]:
        return self._tokens

    def color(self, key: str) -> QColor:
        return QColor(self._tokens.color(key)) if self._tokens else QColor()

    def colorHex(self, key: str) -> str:
        return self._tokens.color(key) if self._tokens else '#000000'

    # ------------------------------------------------------------------ change
    def setTheme(self, theme: Theme) -> None:
        from foamflow.coredb.app_settings import AppSettings
        # The user's own pick (rule 5): it ends following the Erevnaa_AI host.
        self._host = None
        self._hostReleased = True
        self._stopHostWatcher()
        self._configured = theme
        AppSettings.setTheme(theme.value)
        self._apply()

    def setHost(self, theme) -> bool:
        """Show the Erevnaa_AI host theme ``theme`` ('light' / 'dark') for this
        run. Anything else, or a host the user has overridden this run, is
        ignored. Never saved. True when the theme was re-applied."""
        if theme not in HOST_THEMES or self._hostReleased:
            return False
        self._host = theme
        if self._app is None or (self._tokens is not None and self._resolve() == self._resolved):
            return False
        self._apply()
        return True

    def _onOsSchemeChanged(self, *_args) -> None:
        if self._host is not None:      # hosted: the Erevnaa_AI shell decides
            return
        if self._configured is Theme.SYSTEM:
            self._apply()

    # ------------------------------------------------------------ host file
    def _startHostWatcher(self, path: str) -> None:
        if not path or self._hostReleased:
            return
        try:
            self._hostFile = path
            self._hostWatcher = QFileSystemWatcher(self)
            self._hostWatcher.fileChanged.connect(self._onHostFileChanged)
            self._hostWatcher.directoryChanged.connect(self._onHostFileChanged)
            self._watchHostPaths()
        except Exception:       # noqa: BLE001 - never fail start-up over the host file
            logger.warning('Could not watch the Erevnaa_AI theme file %s', path, exc_info=True)

    def _watchHostPaths(self) -> None:
        watcher, path = self._hostWatcher, self._hostFile
        if watcher is None or not path:
            return
        folder = os.path.dirname(os.path.abspath(path))
        # The file may be replaced rather than edited, which drops it from the watcher.
        if os.path.isfile(path) and path not in watcher.files():
            watcher.addPath(path)
        if os.path.isdir(folder) and folder not in watcher.directories():
            watcher.addPath(folder)

    def _stopHostWatcher(self) -> None:
        watcher, self._hostWatcher = self._hostWatcher, None
        if watcher is not None:
            for paths in (watcher.files(), watcher.directories()):
                if paths:
                    watcher.removePaths(paths)
            watcher.deleteLater()

    def _onHostFileChanged(self, *_args) -> None:
        if self._hostWatcher is None:
            return
        try:
            self._watchHostPaths()
            value = readHostThemeFile(self._hostFile)
            if value is not None:       # empty / unparsable / unknown: keep what is on screen
                self.setHost(value)
        except Exception:       # noqa: BLE001
            logger.warning('Erevnaa_AI theme change not applied', exc_info=True)

    def applyHostPalette(self, app: QApplication) -> None:
        """Before ``initialize`` (the splash): give ``app`` the host theme's
        palette when Erevnaa_AI set one, so the splash does not flash the
        other theme. Never raises."""
        host = hostTheme(os.environ)
        if host is None:
            return
        try:
            app.setPalette(buildPalette(TokenSet.load(host)))
        except Exception:       # noqa: BLE001
            logger.warning('Host theme palette not applied to the splash', exc_info=True)

    def _resolve(self) -> str:
        if self._host is not None:
            return self._host
        if self._configured is Theme.SYSTEM:
            scheme = self._app.styleHints().colorScheme() if self._app else Qt.ColorScheme.Unknown
            return 'light' if scheme == Qt.ColorScheme.Light else 'dark'
        return self._configured.value

    def _apply(self) -> None:
        if self._app is None:
            return
        self._resolved = self._resolve()
        self._tokens = TokenSet.load(self._resolved)
        self._app.setPalette(buildPalette(self._tokens))
        css = qss_renderer.render(self._template, self._tokens)
        self._app.setStyleSheet(withFocusRingSelectors(css))
        self.themeChanged.emit(self._resolved)


# Module-level singleton.
themeManager = ThemeManager()
