#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The reset arrow beside a field filled from a FoamMesh file (plan part 3, G4).

A small flat button, hidden until the field holds something other than the value
the file gave. Clicking it asks the owner to restore the file's value (the owner
does the write, through its operation). The tooltip names the file's value.
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QToolButton


class ResetArrowButton(QToolButton):
    def __init__(self, parent=None, objectName: str = 'resetArrow'):
        super().__init__(parent)
        self.setObjectName(objectName)
        self.setText('↺')
        self.setAutoRaise(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAccessibleName(self.tr('Restore the value from the FoamMesh file'))
        self.hide()

    def showFor(self, fileValue) -> None:
        """Show the arrow for a changed field whose file value is ``fileValue``."""
        self.setToolTip(self.tr('Restore the value from the FoamMesh file: {0}').format(fileValue))
        self.show()

    def setChanged(self, changed: bool, fileValue=None) -> None:
        if changed:
            self.showFor(fileValue)
        else:
            self.hide()
