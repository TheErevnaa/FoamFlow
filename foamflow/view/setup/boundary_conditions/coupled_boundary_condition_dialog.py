#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtCore import Signal

from widgets.selector_dialog import SelectorDialog, SelectorItem

from foamflow.commands.boundary import _bsteps, cyclic as _cyclic
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
from foamflow.services.boundary.boundary_service import BoundaryService
from foamflow.view.widgets.resizable_dialog import ResizableDialog


def changeBoundaryCouple(db, bcid, newCouple):
    """``bcid`` points at ``newCouple``; its old partner (when another) is released.
    The steps are the family's (``boundary.cyclic``), applied in ``db``'s
    transaction."""
    _bsteps.apply_to_db(db, _cyclic.couple_steps(db, str(bcid), str(newCouple)))



class CoupledBoundaryConditionDialog(ResizableDialog):
    boundaryTypeChanged = Signal(int)

    def __init__(self, parent, bcid):
        super().__init__(parent)

        self._bcid = bcid
        self._pairWithinGroup = BoundaryDB.getBoundaryType(self._bcid) != BoundaryType.THERMO_COUPLED_WALL

        self._coupleNameDisplay = None
        self._coupledBoundary = None

        self._boundarySelector = None

    def coupleBoundary(self):
        return self._coupledBoundary

    def _setCoupledBoundary(self, bcid):
        self._coupledBoundary = bcid
        if bcid == '0':
            self._coupleNameDisplay.clear()
        else:
            boundary = BoundaryService.getBoundary(self._coupledBoundary)
            self._coupleNameDisplay.setText(
                boundary.name if self._pairWithinGroup
                else boundary.scopedName)

    def _changeCoupledBoundary(self, db, cpid, bctype: BoundaryType):
        """The pair both ways, a partner of another type retyped with its default
        particle interaction (``boundary.cyclic.pair_plan``); True when it was."""
        pair = _cyclic.pair_plan(db, self._bcid, cpid, bctype.value)
        _bsteps.apply_to_db(db, pair['steps'])
        return pair['partner_type_changed']

    def _openCoupledBoundarySelector(self):
        if not self._boundarySelector:
            if self._pairWithinGroup:
                items = [SelectorItem(b.name, b.name, b.bcid)
                         for b in BoundaryService.getBoundariesIn(BoundaryService.getBoundary(self._bcid).rname)
                         if b.bcid != self._bcid]
            else:
                items = [SelectorItem(b.scopedName, b.name, b.bcid)
                         for b in BoundaryService.getBoundaries() if b.bcid != self._bcid]

            self._boundarySelector = SelectorDialog(
                self, self.tr("Select Boundary"), self.tr("Select Boundary"), items)
            self._boundarySelector.accepted.connect(self._onCoupledBoundarySelected)

        self._boundarySelector.open()

    def _onCoupledBoundarySelected(self):
        self._setCoupledBoundary(self._boundarySelector.selectedItem())
