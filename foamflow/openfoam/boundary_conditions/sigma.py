#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""sigma.<phase> — viscoelastic extra-stress field (volSymmTensorField).

Solved by the Maxwell / Giesekus laminar stress models. Generic boundary
treatment: inlets -> fixedValue, walls and pressure outlets -> zeroGradient (inletOutlet with Calculated Backflow),
constraint patches (empty/symmetry/cyclic/wedge) handled by the base class.
"""
from foamflow.coredb.boundary_db import BoundaryType
from foamflow.coredb.material_db import MaterialDB
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition; from foamflow.openfoam.boundary_conditions.constraint_patch_fields import constraint_entry  # noqa: E702
from foamflow_core.openfoam.dictionary.dictionary_file import DataClass


class Sigma(BoundaryCondition):
    DIMENSIONS = '[0 2 -2 0 0 0 0]'
    ZERO = '(0 0 0 0 0 0)'

    # Open / outflow-type patches where the stress is convected out.
    _INLET_OUTLET_TYPES = {
        BoundaryType.OUTFLOW.value,  # PF-17: the pressure outlet follows its Calculated Backflow switch (below)
        BoundaryType.OPEN_CHANNEL_OUTLET.value,
        BoundaryType.FREE_STREAM.value,
    }

    def __init__(self, region, time, processorNo, mid: str):
        super().__init__(region, time, processorNo,
                         'sigma.' + MaterialDB.getOpenfoamName(mid),
                         DataClass.CLASS_VOL_SYMM_TENSOR_FIELD)
        self._mid = mid
        self._initialValue = self.ZERO

    def build0(self):
        self._data = {
            'dimensions': self.DIMENSIONS,
            'internalField': ('uniform', self._initialValue),
            'boundaryField': self._constructBoundaryField()
        }
        return self

    def _constructBoundaryField(self):
        field = {}
        for bcid, name, type_ in self._region.boundaries:
            if type_ in self._INLET_OUTLET_TYPES:
                field[name] = self._constructInletOutlet(self.ZERO)
            elif type_ in (BoundaryType.SYMMETRY.value,
                           BoundaryType.CYCLIC.value,
                           BoundaryType.NON_CONFORMAL_CYCLIC.value,
                           BoundaryType.EMPTY.value,
                           BoundaryType.WEDGE.value):
                field[name] = None  # base class fills the constraint type
            else:
                # inlets and pressure outlets as v13 planarContraction/0/sigma (_flowPatch); walls, slip, etc.: zeroGradient
                field[name] = _flowPatch(self, bcid, type_) or constraint_entry(self, bcid, type_) or self._constructZeroGradient()  # FF-0896
        return field


# PF-17 (GW.7): sigma is transported (Maxwell.C solves ddt + div - laplacian), so an inlet states the stress the fluid
# carries in: v13 incompressibleFluid/planarContraction/0/sigma has inlet fixedValue (0 0 0 0 0 0) and every other
# patch zeroGradient. climbingRod/0/sigma.liquid has inletOutlet at its atmosphere: Calculated Backflow on.
_INLETS = (BoundaryType.VELOCITY_INLET.value, BoundaryType.FLOW_RATE_INLET.value, BoundaryType.PRESSURE_INLET.value,
           BoundaryType.PLENUM.value, BoundaryType.INTAKE_FAN.value, BoundaryType.ABL_INLET.value,
           BoundaryType.OPEN_CHANNEL_INLET.value, BoundaryType.SUPERSONIC_INFLOW.value)


def _flowPatch(bc, bcid, type_):
    """The entry of an inlet or a pressure outlet; None for any other type."""
    from foamflow.commands.boundary import viscoelastic_stress
    from foamflow.coredb.boundary_db import BoundaryDB
    xpath = BoundaryDB.getXPath(bcid)
    if type_ in viscoelastic_stress.RELATIVE:
        return bc._constructFixedValue('(' + ' '.join(viscoelastic_stress.stored(bc._db, xpath, type_)) + ')')
    if type_ in _INLETS:
        return bc._constructFixedValue(bc.ZERO)
    if type_ == BoundaryType.PRESSURE_OUTLET.value:
        on = bc._db.getValue(xpath + '/pressureOutlet/calculatedBackflow') == 'true'
        return bc._constructInletOutlet(bc.ZERO) if on else bc._constructZeroGradient()
    return None
