#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""FF-0895 / FF-0896: the constraint patchField of a constraint boundary type.

A constraint patch (empty, symmetry, wedge, cyclic, nonConformalCyclic, nonConformalError) takes its constraint
patchField in every field file: OpenFOAM 13 refuses another type on it (fvPatchFieldNew.C, "inconsistent patch and
patchField types"). FoamFlow writes an Interface pair (internal / rotational / translational) as a v13 `cyclic`
patch (boundary_condition.py _constructCyclicAMI), and porous-jump and fan baffles as cyclic pairs whose other fields
are `cyclic`. A builder whose fallback is zeroGradient / calculated / noSlip / tractionDisplacement calls
``constraint_entry`` first; ``BoundaryCondition.build()`` only fills a constraint for a patch left None.
"""

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode


def constraint_entry(bc, bcid, type_):
    """The constraint entry for this patch, or None when the patch is not a constraint (a region interface is not)."""
    t = type_.value if isinstance(type_, BoundaryType) else type_
    if t == BoundaryType.EMPTY.value:
        return bc._constructEmpty()
    if t == BoundaryType.SYMMETRY.value:
        return bc._constructSymmetry()
    if t == BoundaryType.WEDGE.value:
        return bc._constructWedge()
    if t in (BoundaryType.CYCLIC.value, BoundaryType.POROUS_JUMP.value, BoundaryType.FAN.value):
        return bc._constructCyclic()
    if t == BoundaryType.NON_CONFORMAL_CYCLIC.value:
        return bc._constructNonConformalCyclic()
    if t == BoundaryType.NON_CONFORMAL_ERROR.value:
        return {'type': 'nonConformalError'}
    if t == BoundaryType.INTERFACE.value:
        mode = bc._db.getValue(BoundaryDB.getXPath(bcid) + '/interface/mode')
        if mode == InterfaceMode.REGION_INTERFACE.value:
            return None
        return bc._constructCyclicAMI()
    return None
