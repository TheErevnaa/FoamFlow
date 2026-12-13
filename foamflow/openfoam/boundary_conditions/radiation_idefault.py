#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition


logger = logging.getLogger(__name__)


class RadiationIDefault(BoundaryCondition):
    """Boundary condition writer for the IDefault field (fvDOM radiation model)."""

    DIMENSIONS = '[1 0 -3 0 0 0 0]'

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'IDefault')

        self._initialValue = 0

        # No solar part. Foundation v13 greyDiffusiveRadiation reads no
        # external flux (greyDiffusiveRadiationMixedFvPatchScalarField.C:39-75
        # reads only T, emissivityMode, emissivity and the mixed entries), so
        # solar load is not offered with fvDOM (ModelsDB.SOLAR_LOAD_MODELS).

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
            xpath = BoundaryDB.getXPath(bcid)

            field[name] = {
                BoundaryType.VELOCITY_INLET.value:      (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.FLOW_RATE_INLET.value:     (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.FLOW_RATE_OUTLET.value:    (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.VELOCITY_OUTLET.value:     (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.WAVE.value:                (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.PRESSURE_INLET.value:      (lambda: self._constructGreyDiffusiveRadiation(xpath)), BoundaryType.PLENUM.value:      (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.ABL_INLET.value:           (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.OUTFLOW.value:             (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.SUPERSONIC_FREESTREAM.value: (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.WALL.value:                (lambda: self._constructWallGreyDiffusiveRadiation(xpath, name)),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructWallGreyDiffusiveRadiation(xpath, name)),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterfaceIDefault(xpath, name)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),
                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()

        return field

    def _constructGreyDiffusiveRadiation(self, xpath):
        return {
            'type': self._diffusiveRadiationType(),  # GAP-V03-59
            'emissivityMode': 'lookup',
            'emissivity': ('uniform', 1.0),
            'value': self._initialValueByTime()
        }

    def _constructWallGreyDiffusiveRadiation(self, xpath, name=None):
        emissivity = self._db.getValue(xpath + '/wall/radiation/wallEmissivity')
        res = {
            'type': self._diffusiveRadiationType(),  # GAP-V03-59
            'emissivityMode': 'lookup',
            'emissivity': ('uniform', float(emissivity) if emissivity else 1.0),
            'value': self._initialValueByTime()
        }
        return res

    def _constructInterfaceIDefault(self, xpath, name=None):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return self._constructWallGreyDiffusiveRadiation(xpath, name)
        else:
            return self._constructCyclicAMI()


# GAP-V03-59: with a banded (non-grey) absorption model fvDOM has nLambda > 1, and the grey
# condition refuses it (OpenFOAM 13 src/radiationModels/derivedFvPatchFields/
# greyDiffusiveRadiation/greyDiffusiveRadiationMixedFvPatchScalarField.C:167-172, FatalError).
# Its banded counterpart, wideBandDiffusiveRadiationMixedFvPatchScalarField.C:42-60, reads the
# same entries (radiationCoupledBase emissivityMode/emissivity, T by name, value optional).
_BANDED_ABSORPTION = ('wideBand', 'wideBandCombustion')


def _diffusiveRadiationType(self):
    from foamflow.coredb.models_db import ModelsDB
    try:
        model = (ModelsDB.getAbsorptionParams() or {}).get('model', 'none')
    except Exception:
        logger.debug('absorption model unreadable; grey radiation condition kept', exc_info=True)
        model = 'none'
    return 'wideBandDiffusiveRadiation' if model in _BANDED_ABSORPTION else 'greyDiffusiveRadiation'


RadiationIDefault._diffusiveRadiationType = _diffusiveRadiationType
