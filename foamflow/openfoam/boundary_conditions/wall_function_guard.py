#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""FF-0894: wall functions that need a nut wall function on the same patch.

OpenFOAM 13 v2WallFunction, fWallFunction, omegaWallFunction and
compressible::alphatJayatillekeWallFunction read the patch's nut through
nutWallFunctionFvPatchScalarField::nutw (v2WallFunctionFvPatchScalarField.C:88-89,
fWallFunctionFvPatchScalarField.C:90-91, omegaWallFunctionFvPatchScalarField.C:42-43,
alphatJayatillekeWallFunctionFvPatchScalarField.C:162-163), a refCast
(nutWallFunctionFvPatchScalarField.C:129-133) that stops the run when nut there is
zeroGradient, calculated or slip. nut.py writes those on an `extrapolated` wall, a
forceZeroGradientTurbulence wall and a frictionless wall (nut.py _constructWallNut),
and under LES on an `auto` wall; these helpers keep the other fields in step.
"""

from foamflow.coredb.boundary_db import ShearCondition


def unmodelled_wall_entry(bc, xpath):
    """The k-like entry of a WALL whose nut is not a wall function; None when it is.

    Same order and outcome as k.py _constructKqRWallFunction: extrapolated and
    forceZeroGradientTurbulence walls extrapolate, a slip wall that does not keep its
    wall functions extrapolates (or mirrors, when the wall says so)."""
    if not xpath:
        return None
    if bc._wallTurbulenceExtrapolated(xpath) or bc._wallForcesZeroGradientTurbulence(xpath):
        return bc._constructZeroGradient()
    if (bc._db.getValue(xpath + '/wall/velocity/shearCondition') == ShearCondition.SLIP.value
            and not bc._slipWallKeepsWallFunction(xpath)):
        if bc._slipWallMirrorsTurbulence(xpath):
            return bc._constructSlip()
        return bc._constructZeroGradient()
    return None


def is_nut_wall_function(entry) -> bool:
    """True when a nut patch entry is a nutWallFunction (what nutw() can cast to)."""
    t = entry.get('type', '') if isinstance(entry, dict) else ''
    return t.startswith('nut') and t.endswith('WallFunction')


def nut_entry_on(bc, xpath, region_interface=False):
    """The nut entry nut.py writes on this wall (or region interface) patch."""
    from foamflow.openfoam.boundary_conditions.nut import Nut
    nut = Nut(bc._region, bc._time, bc._processorNo)
    if region_interface:
        return nut._constructInterfaceNut(xpath)
    return nut._constructWallNut(xpath)
