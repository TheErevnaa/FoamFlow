#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P4 VIEW-11: the playback-direction combo shared by the time strip and the
Time dialog (forward / reverse / bounce)."""
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QComboBox


def _tr(text):
    return QCoreApplication.translate('TimePlayMode', text)


MODES = (('forward', 'Forward'), ('reverse', 'Reverse'), ('bounce', 'Bounce'))


def makePlayModeCombo(objectName, onChange):
    """A combo whose item data is the controller's play-mode key."""
    combo = QComboBox()
    combo.setObjectName(objectName)
    for key, label in MODES:
        combo.addItem(_tr(label), key)
    combo.setToolTip(_tr('Playback direction: forward, reverse, or bounce '
                         '(forward then back; with Loop it keeps bouncing)'))
    combo.currentIndexChanged.connect(lambda _i: onChange(combo.currentData()))
    return combo


def syncPlayModeCombo(combo, controller):
    """Show the controller's mode without echoing it back."""
    mode = getattr(controller, 'playMode', lambda: 'forward')()
    i = combo.findData(mode)
    if i >= 0 and i != combo.currentIndex():
        combo.blockSignals(True)
        combo.setCurrentIndex(i)
        combo.blockSignals(False)
