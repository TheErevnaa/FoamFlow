#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P4 VIEW-11: the playback-direction combo shared by the time strip and the
Time dialog (forward / reverse / bounce)."""
from PySide6.QtCore import QCoreApplication, QPoint, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QComboBox


def _tr(text):
    return QCoreApplication.translate('TimePlayMode', text)


MODES = (('forward', 'Forward'), ('reverse', 'Reverse'), ('bounce', 'Bounce'))


class FitPopupCombo(QComboBox):
    """RG-203: at the foot of the view the list ran off the screen and showed one cut word ("Fo...rd"). Its items are
    shown in full and the list opens above the box when there is no room below."""

    def showPopup(self):
        view = self.view()
        metrics = view.fontMetrics()
        widest = max((metrics.horizontalAdvance(self.itemText(i)) for i in range(self.count())), default=0)
        view.setTextElideMode(Qt.TextElideMode.ElideNone)
        view.setMinimumWidth(max(self.width(), widest + 36))
        super().showPopup()
        popup = view.window()
        if popup is None or popup is self.window():
            return
        screen = (self.screen() or QGuiApplication.primaryScreen()).availableGeometry()
        frame = popup.geometry()
        if frame.bottom() > screen.bottom():
            frame.moveBottom(self.mapToGlobal(QPoint(0, 0)).y() - 1)
        frame.moveTop(max(screen.top(), frame.top()))
        frame.moveRight(min(screen.right(), frame.right()))
        popup.setGeometry(frame)


def makePlayModeCombo(objectName, onChange):
    """A combo whose item data is the controller's play-mode key."""
    combo = FitPopupCombo()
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
