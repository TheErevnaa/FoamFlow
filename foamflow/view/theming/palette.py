#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Build a QPalette from a TokenSet.

Base window/text colors come from the palette (not a blanket QSS rule) so that
screens still carrying local styles keep readable colors, and owner-drawn Qt
widgets that consult the palette adapt automatically.
"""

from PySide6.QtGui import QColor, QPalette

from foamflow.view.theming.tokens import TokenSet


def buildPalette(tokens: TokenSet) -> QPalette:
    def c(key: str) -> QColor:
        return QColor(tokens.color(key))

    p = QPalette()

    base = c('bg.base')
    elevated = c('bg.elevated')
    inputBg = c('bg.input')
    text = c('text.primary')
    muted = c('text.muted')
    disabled = c('text.disabled')

    p.setColor(QPalette.Window, base)
    p.setColor(QPalette.WindowText, text)
    p.setColor(QPalette.Base, inputBg)
    p.setColor(QPalette.AlternateBase, elevated)
    p.setColor(QPalette.Text, text)
    p.setColor(QPalette.Button, elevated)
    p.setColor(QPalette.ButtonText, text)
    p.setColor(QPalette.ToolTipBase, elevated)
    p.setColor(QPalette.ToolTipText, text)
    p.setColor(QPalette.PlaceholderText, muted)
    p.setColor(QPalette.BrightText, c('status.danger.text'))
    p.setColor(QPalette.Link, c('accent'))
    p.setColor(QPalette.LinkVisited, c('accent.hover'))

    # Shading roles: frames, bevels and splitters the default style draws.
    # Unset, they keep Qt's greys and black in both themes.
    p.setColor(QPalette.Light, elevated)
    p.setColor(QPalette.Midlight, elevated)
    p.setColor(QPalette.Mid, c('border.subtle'))
    p.setColor(QPalette.Dark, c('border.subtle'))
    p.setColor(QPalette.Shadow, c('border'))

    p.setColor(QPalette.Highlight, c('selection.bg'))
    p.setColor(QPalette.HighlightedText, c('selection.text'))

    for group in (QPalette.Disabled,):
        p.setColor(group, QPalette.WindowText, disabled)
        p.setColor(group, QPalette.Text, disabled)
        p.setColor(group, QPalette.ButtonText, disabled)

    return p
