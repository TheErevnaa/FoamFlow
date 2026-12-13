#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""0/flm and 0/fmm for the dynamicLagrangian LES model (MOD-008).

v13 src/MomentumTransportModels/momentumTransportModels/LES/dynamicLagrangian/
dynamicLagrangian.C:84-103 constructs flm and fmm MUST_READ, so both files must
exist in the start time. Dimensions [0 4 -4 0 0 0 0] (L:M and M:M, dynamicLagrangian.C:166,186).

No v13 tutorial uses the model, so the patch fields are the neutral choice: every
patch that carries a value takes zeroGradient (the two fields are transported
with the flow and have no physical boundary value); constraint patches keep
their constraint type.

The initial values must be positive and non-zero: the relaxation time
invT = (flm*fmm)^(1/8)/(theta*delta) is 0 while either field is 0, and the
bound() calls at :172 and :184 keep flm >= 0, fmm >= vSmall, so a zero start
would never leave zero and the model constant would stay at 0.
"""
from foamflow.coredb.boundary_db import BoundaryType
from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB
from foamflow.openfoam.boundary_conditions.transport_fields import _TurbScalar

MODEL_KEY = 'dynamicLagrangian'
DIMENSIONS = '[0 4 -4 0 0 0 0]'
FLM_INITIAL = 1e-4
FMM_INITIAL = 1.0


class _DynamicLagrangianField(_TurbScalar):
    def __init__(self, region, time, processorNo, name, initial_value):
        super().__init__(region, time, processorNo, name, DIMENSIONS, initial_value)

    def build0(self):
        self._data = None
        if TurbulenceModelsDB.getModelKey() != MODEL_KEY:
            return self
        return super().build0() or self

    def _constructBoundaryField(self):
        field = super()._constructBoundaryField()
        # `calculated` is the base default for walls and inlets; both fields
        # are transported scalars, so give those patches zeroGradient.
        for bcid, name, type_ in self._region.boundaries:
            if type_ in (BoundaryType.EMPTY.value, BoundaryType.SYMMETRY.value,
                         BoundaryType.WEDGE.value, BoundaryType.CYCLIC.value,
                         BoundaryType.NON_CONFORMAL_CYCLIC.value,
                         BoundaryType.POROUS_JUMP.value, BoundaryType.FAN.value,
                         BoundaryType.INTERFACE.value):
                continue
            if field.get(name) is not None:
                field[name] = self._constructZeroGradient()
        return field


class Flm(_DynamicLagrangianField):
    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'flm', FLM_INITIAL)


class Fmm(_DynamicLagrangianField):
    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'fmm', FMM_INITIAL)
