#!/usr/bin/env python
# -*- coding: utf-8 -*-


from PySide6.QtWidgets import QWidget
from PySide6.QtCore import Qt, Signal, QPoint

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
from .boundary_widget_ui import Ui_BoundaryWidget


class BoundaryWidget(QWidget):
    rightClicked = Signal(int, QPoint)

    def __init__(self, rname, bcid, bcname, bctype: BoundaryType):
        super().__init__()
        self._ui = Ui_BoundaryWidget()
        self._ui.setupUi(self)

        self._rname = rname
        self._bcid = bcid
        self._bctype = BoundaryType.WALL

        self._ui.name.setText(bcname)
        self.setType(bctype)

        self.setContextMenuPolicy(Qt.CustomContextMenu)

        self._connectSignalsSlots()

    @property
    def rname(self):
        return self._rname

    @property
    def bcid(self):
        return self._bcid

    def bcname(self):
        return self._ui.name.text()

    def type(self):
        return self._bctype

    def setType(self, bctype: BoundaryType):
        self._bctype = bctype
        self._showType()

    def _showType(self):
        # A type filled from FoamMesh's hand-off is an ordinary field (Q-F6, 2026-12-06): no mark.
        self._ui.type.setText(BoundaryDB.dbBoundaryTypeToText(self._bctype))

    def _connectSignalsSlots(self):
        self.customContextMenuRequested.connect(self._popupRequested)

    def _popupRequested(self, point):
        self.rightClicked.emit(self._bcid, self.mapToGlobal(point))


# ------------------------------------------------- HO3 wave 2 (plan part 3, G4; module tail)
# The reset arrow beside the type, shown when the type was filled from the FoamMesh file and the
# person has changed it since. Clicking it calls the page's reset handler with the bcid (a Qt signal
# cannot be added to a class after it is made); the page restores the file's type through
# boundary.type.reset. Attached at the tail so no cited line moves (FF-H712).


def _BoundaryWidget_resetArrow(self):
    arrow = getattr(self, '_resetArrow', None)
    if arrow is None:
        from foamflow.view.widgets.reset_arrow import ResetArrowButton
        arrow = ResetArrowButton(self, 'typeResetArrow')
        self.layout().addWidget(arrow)
        arrow.clicked.connect(lambda: self._resetHandler(int(self._bcid)) if getattr(self, '_resetHandler', None)
                              else None)
        self._resetArrow = arrow
    return arrow


def _BoundaryWidget_setTypeChanged(self, changed: bool, fileType: str = None):
    """Show the reset arrow when the type differs from the file's type ``fileType`` (a type value)."""
    if not changed and getattr(self, '_resetArrow', None) is None:
        return
    text = None
    if fileType:
        try:
            text = BoundaryDB.dbBoundaryTypeToText(BoundaryType(fileType))
        except ValueError:
            text = fileType
    _BoundaryWidget_resetArrow(self).setChanged(changed, text)


def _BoundaryWidget_typeChanged(self) -> bool:
    arrow = getattr(self, '_resetArrow', None)
    return arrow is not None and not arrow.isHidden()


def _BoundaryWidget_setResetHandler(self, handler):
    """``handler(bcid)`` runs when the person clicks the reset arrow."""
    self._resetHandler = handler


BoundaryWidget.setResetHandler = _BoundaryWidget_setResetHandler
BoundaryWidget.setTypeChanged = _BoundaryWidget_setTypeChanged
BoundaryWidget.isTypeChanged = _BoundaryWidget_typeChanged
