#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Fonts from the type tokens (LOOK-20).

The monospace face is defined once, as ``font.family.mono`` in the theme file.
The QSS template reads it for the console; code that needs a QFont (a text
format, a painter) builds it here from the same token.
"""

import re

from PySide6.QtGui import QFont, QFontDatabase

from foamflow.view.theming.theme_manager import themeManager
from foamflow.view.theming.tokens import TokenSet

_GENERIC = {'monospace', 'sans-serif', 'serif'}


def _metrics() -> dict:
    tokens = themeManager.tokens()
    if tokens is None:          # before the theme is applied (tests, early start)
        tokens = TokenSet.load('light')
    return tokens.metrics


def families(value: str) -> list:
    """The family names of a CSS font-family list, generic names dropped."""
    names = [n.strip().strip('"\'') for n in value.split(',')]
    return [n for n in names if n and n not in _GENERIC]


def _applySize(font: QFont, size: str) -> None:
    match = re.fullmatch(r'\s*([0-9.]+)\s*(pt|px)\s*', size)
    if match is None:
        raise ValueError(f'Unsupported font size token: {size!r}')
    if match.group(2) == 'pt':
        font.setPointSizeF(float(match.group(1)))
    else:
        font.setPixelSize(round(float(match.group(1))))


def monoFont(size: str = 'font.size.sm') -> QFont:
    """The theme's monospace face at the ``size`` token, the system fixed font last."""
    metrics = _metrics()
    font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    font.setFamilies(families(metrics['font.family.mono']) + [font.family()])
    font.setStyleHint(QFont.StyleHint.Monospace)
    _applySize(font, metrics[size])
    return font
