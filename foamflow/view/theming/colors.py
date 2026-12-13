#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Theme colours for code that paints or builds a local sheet (LOOK-10).

``tokenHex`` returns the active theme's value. Before a theme is applied (tests,
early start) it returns the light theme's value from the theme file, so callers
need no literal fallback colour of their own. Painting code calls it at paint
time; code that bakes a colour in re-runs on ``themeManager.themeChanged``.
"""

from functools import lru_cache

from PySide6.QtGui import QColor

from foamflow.view.theming.theme_manager import themeManager
from foamflow.view.theming.tokens import TokenSet


@lru_cache(maxsize=1)
def defaultTokens() -> TokenSet:
    """The token set used before a theme is applied."""
    return TokenSet.load('light')


def activeTokens() -> TokenSet:
    return themeManager.tokens() or defaultTokens()


def tokenHex(key: str) -> str:
    return activeTokens().color(key)


def tokenColor(key: str) -> QColor:
    return QColor(tokenHex(key))
