# -*- coding: utf-8 -*-
"""GW.6 widget decisions (2026-12-07): an "Add ..." QToolButton with a menu drawn as a real
drop-down button (a framed button with its menu arrow), not as plain text.

The theme's QToolButton rule is borderless and transparent (resources/theme/base.qss.tmpl), so a
menu tool button reads as a label. The button keeps its class, objectName, menu and popup mode;
only its look changes, from the theme tokens, and follows a live theme switch (themedStyle).
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QToolButton

from foamflow.view.setup.themed_style import themedStyle


def _style() -> str:
    from foamflow.view.theming import status_colors as sc
    return (f'QToolButton {{ background: {sc.token("bg.elevated")}; border: 1px solid {sc.token("border")};'
            f' border-radius: 4px; padding: 4px 18px 4px 10px; color: {sc.primary()}; }}'
            f' QToolButton:hover {{ background: {sc.token("bg.hover")}; border-color: {sc.accent()}; }}'
            f' QToolButton:pressed {{ background: {sc.token("selection.bg")}; }}'
            f' QToolButton:disabled {{ color: {sc.muted()}; }}')


def styleAsDropDown(button: QToolButton) -> QToolButton:
    """Draw ``button`` (a QToolButton with a menu) as a framed drop-down button."""
    button.setProperty('dropDownButton', True)
    button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
    button.setAutoRaise(False)
    themedStyle(button, _style)
    return button
