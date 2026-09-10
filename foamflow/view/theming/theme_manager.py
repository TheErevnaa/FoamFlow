#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Central theme controller.

Distinguishes the *configured* theme (what the user picked: SYSTEM/LIGHT/DARK)
from the *resolved* theme (what is actually shown: light/dark). When configured
is SYSTEM the resolved value tracks the OS color scheme and can change with no
user action, so consumers must always read ``resolved()`` / the signal payload.
"""

import logging
from enum import Enum
from typing import Optional

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QFontDatabase
from PySide6.QtWidgets import QApplication

import resource_rc  # noqa: F401  Registers QSS indicator/icon resources.
from resources import resource
from foamflow.view.theming import qss_renderer
from foamflow.view.theming.palette import buildPalette
from foamflow.view.theming.tokens import TokenSet

logger = logging.getLogger(__name__)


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

    def tokens(self) -> Optional[TokenSet]:
        return self._tokens

    def color(self, key: str) -> QColor:
        return QColor(self._tokens.color(key)) if self._tokens else QColor()

    def colorHex(self, key: str) -> str:
        return self._tokens.color(key) if self._tokens else '#000000'

    # ------------------------------------------------------------------ change
    def setTheme(self, theme: Theme) -> None:
        from foamflow.coredb.app_settings import AppSettings
        self._configured = theme
        AppSettings.setTheme(theme.value)
        self._apply()

    def _onOsSchemeChanged(self, *_args) -> None:
        if self._configured is Theme.SYSTEM:
            self._apply()

    def _resolve(self) -> str:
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
        self._app.setStyleSheet(qss_renderer.render(self._template, self._tokens))
        self.themeChanged.emit(self._resolved)


# Module-level singleton.
themeManager = ThemeManager()
