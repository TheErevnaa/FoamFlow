#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Theme-aware icon loading.

Delegates to the existing ``widgets.themed_icon.load_themed_icon`` helper, which
recolors an SVG to the active QPalette's ButtonText color. Because ThemeManager
sets the palette per theme, icons loaded through here track light/dark
automatically — no separate ionicons/ioniconsWhite directory swap needed.

``themedIcon('eye-outline')`` resolves a bundled ionicons glyph by name.
"""

from PySide6.QtGui import QIcon

from resources import resource

try:
    from widgets.themed_icon import load_themed_icon
except Exception:  # pragma: no cover - fallback if helper layout changes
    load_themed_icon = None


def themedIcon(name: str) -> QIcon:
    """name is the svg file name without extension, e.g. 'eye-outline'."""
    if not name.endswith('.svg'):
        name = name + '.svg'
    path = str(resource.file(f'ionicons/{name}'))
    if load_themed_icon is not None:
        return load_themed_icon(path)
    return QIcon(path)
