#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""0/k.<phase>, epsilon.<phase>, omega.<phase>, nut.<phase> for a phase of an
incompressibleVoF case that carries its own RAS/LES model (MA-016).

v13 applications/modules/incompressibleVoF/incompressibleInterPhaseTransportModel/
incompressibleInterPhaseTransportModel.C:61-84 builds one
phaseIncompressible::momentumTransportModel per phase, which reads its fields
under the phase group name (k.liquid, epsilon.liquid, nut.liquid ...).

The single-phase writers decide whether to write from the REGION-WIDE
turbulence selection, which is laminar when each phase carries its own model.
These subclasses keep every boundary-condition rule of the single-phase writers
and only replace that gate by the phase's own model; the wall functions are the
high-Re pairing the v13 multiphase tutorials use (kqRWallFunction,
epsilonWallFunction / omegaWallFunction, nutkWallFunction).
"""
from foamflow.coredb.turbulence_model_db import TurbulenceModel
from foamflow.openfoam.boundary_conditions.epsilon import Epsilon
from foamflow.openfoam.boundary_conditions.k import K
from foamflow.openfoam.boundary_conditions.nut import Nut
from foamflow.openfoam.boundary_conditions.omega import Omega

# model -> the fields phaseIncompressible reads (kEpsilon.C, kOmegaSST.C,
# Smagorinsky.C, kEqn.C)
PHASE_MODEL_FIELDS = {
    'kEpsilon': ('k', 'epsilon', 'nut'),
    'kOmegaSST': ('k', 'omega', 'nut'),
    'Smagorinsky': ('nut',),
    'kEqn': ('k', 'nut'),
}


def _fluidBody(obj):
    obj._data = None
    if obj._region.isFluid():
        obj._data = {
            'dimensions': obj.DIMENSIONS,
            'internalField': ('uniform', obj._initialValue),
            'boundaryField': obj._constructBoundaryField(),
        }
    return obj


class PhaseK(K):
    def build0(self):
        return _fluidBody(self)


class PhaseEpsilon(Epsilon):
    def build0(self):
        return _fluidBody(self)


class PhaseOmega(Omega):
    def build0(self):
        return _fluidBody(self)


class PhaseNut(Nut):
    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo)
        self._model = TurbulenceModel.K_EPSILON  # the region-wide laminar gate is not this phase's

    def build0(self):
        return _fluidBody(self)

    def _constructWallFunctionByModel(self, xpath):
        wf = (self._db.getValue(xpath + '/wall/turbulence/wallFunction')
              if xpath and self._db.exists(xpath + '/wall/turbulence/wallFunction') else 'auto')
        if wf in ('spalding', 'logLaw'):
            return self._constructNEXTNutSpaldingWallFunction(xpath)
        return self._constructNEXTNutkWallFunction(xpath)


_CLASSES = {'k': PhaseK, 'epsilon': PhaseEpsilon, 'omega': PhaseOmega, 'nut': PhaseNut}


def phaseTurbulenceFieldObjects(model_key, region_props, time, processor_no, phase_name):
    """The phase-qualified field writers for one phase's RAS/LES model."""
    objs = []
    for field in PHASE_MODEL_FIELDS.get(model_key, ()):
        obj = _CLASSES[field](region_props, time, processor_no)
        obj._header['object'] = f'{field}.{phase_name}'
        objs.append(obj)
    return objs
