#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Semantic status-color helpers for widgets that build inline stylesheets.

Widgets that previously hardcoded ``color: red`` / ``green`` / ``#888`` etc. use
these so the colors resolve per theme. Each returns a hex string suitable for
embedding in a QSS fragment. Falls back to sane defaults before the theme is
initialized (e.g. in tests).
"""

from foamflow.view.theming.theme_manager import themeManager

_FALLBACK = {
    'status.success.text': '#1a7f37',
    'status.warning.text': '#9a6700',
    'status.danger.text': '#cf222e',
    'status.danger.bg': '#f7d9d7',
    'status.muted.text': '#5f636b',
    'text.primary': '#1c1e21',
    'text.muted': '#5f636b',
    'accent': '#3b7dff',
    'bg.elevated': '#ffffff',
    'bg.base': '#f3f4f6',
    'bg.hover': '#eceef1',
    'bg.input': '#ffffff',
    'selection.bg': '#cfe0ff',
    'border': '#d0d4da',
}


def token(key: str) -> str:
    tokens = themeManager.tokens()
    if tokens is not None:
        return tokens.color(key)
    return _FALLBACK.get(key, '#000000')


def success() -> str:
    return token('status.success.text')


def warning() -> str:
    return token('status.warning.text')


def danger() -> str:
    return token('status.danger.text')


def muted() -> str:
    return token('status.muted.text')


def primary() -> str:
    return token('text.primary')


def accent() -> str:
    return token('accent')
