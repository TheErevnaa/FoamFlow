#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QWidget, QFrame

from foamflow.view.widgets.resizable_dialog import ResizableDialog
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.view.theming import status_colors
from foamflow.view.theming.theme_manager import themeManager


def themedStyle(widget, build):
    """Style `widget` with `build()` now and again after every live theme switch.

    `build` returns the stylesheet text and reads its colours from the theme
    tokens (status_colors); a stylesheet built once goes stale on a switch.
    """
    def apply(*_):
        widget.setStyleSheet(build())
    apply()
    themeManager.themeChanged.connect(apply)
    widget.destroyed.connect(lambda *_: _safeDisconnect(apply))
    return apply


def scrollPreferredSize(dialog, scroll):
    """Default size of a dialog whose body sits in `scroll` (UI-A-012/013).

    QScrollArea.sizeHint is capped near 36 line heights, so the dialog's own
    hint never reaches the content width; the default size showed a horizontal
    scroll bar for the missing pixels.  Size from the content itself plus the
    vertical scroll bar and the frame and margins around it.
    """
    from PySide6.QtCore import QSize
    from PySide6.QtWidgets import QStyle
    content = scroll.widget().sizeHint()
    extent = scroll.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent)
    margins = dialog.contentsMargins()
    width = (content.width() + extent + 2 * scroll.frameWidth()
             + margins.left() + margins.right() + dialog.layout().contentsMargins().left()
             + dialog.layout().contentsMargins().right())
    hint = dialog.sizeHint()
    return QSize(max(width, hint.width()), hint.height())


def _safeDisconnect(slot):
    try:
        themeManager.themeChanged.disconnect(slot)
    except (RuntimeError, TypeError):
        pass


class BCDialogBase(ResizableDialog):
    """Base class for boundary condition type dialogs.
    
    Provides a consistent skeleton layout:
    - Header: patch name + boundary type label
    - Body: type-specific content (subclass populates via bodyLayout)
    - Footer: OK / Cancel buttons
    
    Subclasses should:
    1. Call super().__init__(parent, bcid, title)
    2. Add widgets to self.bodyLayout
    3. Override _loadData() and _saveData()
    """

    def __init__(self, parent, bcid, title='Boundary Condition'):
        super().__init__(parent)
        self._bcid = bcid
        self._xpath = BoundaryDB.getXPath(bcid)

        self.setWindowTitle(title)

        # --- Main layout ---
        mainLayout = QVBoxLayout(self)
        mainLayout.setContentsMargins(9, 9, 9, 9)

        # --- Header ---
        self._headerWidget = QWidget(self)
        headerLayout = QHBoxLayout(self._headerWidget)
        headerLayout.setContentsMargins(0, 0, 0, 6)
        
        patchName = BoundaryDB.getBoundaryName(bcid)
        bcType = BoundaryDB.getBoundaryType(bcid)
        
        self._patchLabel = QLabel(f'<b>{patchName}</b>')
        self._typeLabel = QLabel(f'[{bcType.name if hasattr(bcType, "name") else str(bcType)}]')
        themedStyle(self._typeLabel, lambda: f'color: {status_colors.muted()};')
        headerLayout.addWidget(self._patchLabel)
        headerLayout.addWidget(self._typeLabel)
        headerLayout.addStretch()
        
        mainLayout.addWidget(self._headerWidget)

        # Separator
        line = QFrame(self)
        line.setFrameShape(QFrame.Shape.HLine)
        line.setFrameShadow(QFrame.Shadow.Sunken)
        mainLayout.addWidget(line)

        # --- Body ---
        self._bodyWidget = QWidget(self)
        self._bodyWidget.setObjectName('dialogContents')
        self.bodyLayout = QVBoxLayout(self._bodyWidget)
        self.bodyLayout.setContentsMargins(0, 6, 0, 6)
        mainLayout.addWidget(self._bodyWidget, 1)

        # --- Footer ---
        footerLayout = QHBoxLayout()
        footerLayout.addStretch()
        self._okButton = QPushButton(self.tr('OK'))
        self._okButton.setObjectName('ok')
        self._cancelButton = QPushButton(self.tr('Cancel'))
        self._cancelButton.setObjectName('cancel')
        footerLayout.addWidget(self._okButton)
        footerLayout.addWidget(self._cancelButton)
        mainLayout.addLayout(footerLayout)

        # Connect
        self._cancelButton.clicked.connect(self.reject)

    @property
    def bcid(self):
        return self._bcid

    @property 
    def xpath(self):
        return self._xpath
