#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.coredb.boundary_db import BoundaryType
from .cyclic_dialog import CyclicDialog


class NonConformalCyclicDialog(CyclicDialog):
    """Coupled-boundary dialog for nonConformalCyclic (NCC) patches.

    NCC pairs are configured exactly like a plain cyclic pair from the GUI's
    point of view -- the user only needs to pick the coupled (neighbour)
    boundary.  The only difference from ``CyclicDialog`` is the physical type
    that gets stamped on both sides of the pair, so we simply override
    ``BOUNDARY_TYPE``.  The actual non-conformal coupling geometry is
    materialised at mesh-prep time by the ``createNonConformalCouples``
    utility.
    """

    BOUNDARY_TYPE = BoundaryType.NON_CONFORMAL_CYCLIC
    RELATIVE_XPATH = '/cyclic'


# GW.6 (widget audit bc/25_nonConformalCyclic, owner yes 2026-12-07): the window says what the patch is.
def _gw6NonConformalTitle(self):
    self.setWindowTitle(self.tr('Non-Conformal Cyclic Boundary Condition'))


def _gw6Install():
    from . import bc_layout
    bc_layout.afterInit(NonConformalCyclicDialog, _gw6NonConformalTitle)


_gw6Install()
