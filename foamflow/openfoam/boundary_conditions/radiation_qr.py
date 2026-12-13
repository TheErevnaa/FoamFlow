#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition


logger = logging.getLogger(__name__)


class RadiationQR(BoundaryCondition):
    """Boundary condition writer for the qr field (viewFactor radiation model)."""

    DIMENSIONS = '[1 0 -3 0 0 0 0]'

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'qr')

        self._initialValue = 0

        from foamflow.coredb.models_db import ModelsDB
        # FA-A75-1: solar load reaches qr only on the "Through viewFactor" heat
        # route; on the wall heat source route the T writer carries it.
        self._solar_enabled = (ModelsDB.getSolarLoadEnabled()
                               and ModelsDB.getSolarLoadParams().get('heatRoute') == 'viewFactor')
        self._solar_data = {}
        if self._solar_enabled:
            from foamflow.services.solar_load_service import SolarLoadService
            # AJ RD (P1-07). One projection path for the qr, G and IDefault
            # writers. This writer used to resolve the sun vector itself (with
            # a silent fallback to straight down when the vector did not
            # parse) and call map_solar_to_boundaries with no geometry, so
            # every wall was projected as an upward-facing unit square, and
            # the saved target, occluder and self-shadowing controls were
            # never read: a selected wall and an excluded wall both got the
            # same qro.
            #
            # project_region reads the saved controls, refuses (ValueError,
            # before anything is written) what it cannot evaluate, takes each
            # wall's face geometry from the case's polyMesh, and returns
            # values for the TARGET walls only. A wall that is not in the
            # result keeps qro uniform 0 below. Face normals are OpenFOAM's,
            # out of the fluid domain, and the sun is outside the domain (see
            # the convention note above project_region in the service); a
            # missing mesh or patch is refused, never given a default normal.
            self._solar_data = SolarLoadService.project_region(self._region)
            # The result maps a patch name to {'incident': solar irradiance
            # [W/m2], ...}, the area-weighted mean over the patch faces after
            # the shadow test of each face. FA-A75-1: it is written as
            # qro = -incident. OpenFOAM 13 reads qro as an external radiative
            # flux (greyDiffusiveViewFactorFixedValueFvPatchScalarField.C:43)
            # that enters the radiosity system with a minus sign
            # (viewFactor.C:543, :598): a positive qro is an OUTGOING flux.
            # -G imposes an incoming irradiation G, which OpenFOAM absorbs with
            # the wall's emissivity and reflects in part to the other surfaces;
            # writing +absorbed cooled the wall and applied the emissivity twice.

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
                BoundaryType.VELOCITY_INLET.value:      (lambda: self._constructGreyDiffusiveRadiationViewFactor(xpath)),
                BoundaryType.FLOW_RATE_INLET.value:     (lambda: self._constructGreyDiffusiveRadiationViewFactor(xpath)),
                BoundaryType.FLOW_RATE_OUTLET.value:    (lambda: self._constructGreyDiffusiveRadiationViewFactor(xpath)),
                BoundaryType.VELOCITY_OUTLET.value:     (lambda: self._constructGreyDiffusiveRadiationViewFactor(xpath)),
                BoundaryType.WAVE.value:                (lambda: self._constructGreyDiffusiveRadiationViewFactor(xpath)),
                BoundaryType.PRESSURE_INLET.value:      (lambda: self._constructGreyDiffusiveRadiationViewFactor(xpath)), BoundaryType.PLENUM.value:      (lambda: self._constructGreyDiffusiveRadiationViewFactor(xpath)),
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructGreyDiffusiveRadiationViewFactor(xpath)),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructGreyDiffusiveRadiationViewFactor(xpath)),
                BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructGreyDiffusiveRadiationViewFactor(xpath)),
                BoundaryType.ABL_INLET.value:           (lambda: self._constructGreyDiffusiveRadiationViewFactor(xpath)),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructGreyDiffusiveRadiationViewFactor(xpath)),
                BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._constructGreyDiffusiveRadiationViewFactor(xpath)),
                BoundaryType.OUTFLOW.value:             (lambda: self._constructGreyDiffusiveRadiationViewFactor(xpath)),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructGreyDiffusiveRadiationViewFactor(xpath)),
                BoundaryType.SUPERSONIC_FREESTREAM.value: (lambda: self._constructGreyDiffusiveRadiationViewFactor(xpath)),


                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: self._constructGreyDiffusiveRadiationViewFactor(xpath)),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructGreyDiffusiveRadiationViewFactor(xpath)),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructGreyDiffusiveRadiationViewFactor(xpath)),
                BoundaryType.WALL.value:                (lambda: self._constructWallGreyDiffusiveRadiationViewFactor(xpath, name)),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructWallGreyDiffusiveRadiationViewFactor(xpath, name)),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterfaceQR(xpath, name)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),

                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()

        return field

    def _constructGreyDiffusiveRadiationViewFactor(self, xpath):
        return {
            'type': 'greyDiffusiveRadiationViewFactor',
            'emissivityMode': 'lookup',
            'emissivity': ('uniform', 1.0),
            # Foundation v13 constructs qro_ unconditionally from this key.
            'qro': ('uniform', 0.0),
            'value': self._initialValueByTime()
        }

    def _constructWallGreyDiffusiveRadiationViewFactor(self, xpath, name=None):
        emissivity = self._db.getValue(xpath + '/wall/radiation/wallEmissivity')
        res = {
            'type': 'greyDiffusiveRadiationViewFactor',
            'emissivityMode': 'lookup',
            'emissivity': ('uniform', float(emissivity) if emissivity else 1.0),
            'qro': ('uniform', 0.0),
            'value': self._initialValueByTime()
        }
        if self._solar_enabled and name and name in self._solar_data:
            # FA-A75-8: a glazing wall gives OpenFOAM only the part it does not
            # transmit; the transmitted beam is on the surfaces behind it.
            flux = self._solar_data[name]
            res['qro'] = ('uniform', -(float(flux['incident']) - float(flux.get('transmitted', 0.0))))
        return res

    def _constructInterfaceQR(self, xpath, name=None):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return self._constructWallGreyDiffusiveRadiationViewFactor(xpath, name)
        else:
            return self._constructCyclicAMI()


# R5 (2026-10-24). The boundary types _constructBoundaryField above writes as
# greyDiffusiveRadiationViewFactor -- a fixedValue qr, which is what makes a
# patch take part in v13's view-factor exchange (viewFactorsGen.C:377). The
# radiation dialog's patch picker lists exactly these. INTERFACE is left out:
# it is a wall only in region-interface mode and a cyclicAMI otherwise, which
# the type alone cannot tell. tests/test_r5_view_factor_picker_types.py keeps
# this set equal to what the writer emits.
_GREY_DIFFUSIVE_VIEW_FACTOR_TYPES = (
    BoundaryType.VELOCITY_INLET, BoundaryType.FLOW_RATE_INLET, BoundaryType.FLOW_RATE_OUTLET,
    BoundaryType.PRESSURE_INLET, BoundaryType.PRESSURE_OUTLET, BoundaryType.INTAKE_FAN,
    BoundaryType.EXHAUST_FAN, BoundaryType.ABL_INLET, BoundaryType.OPEN_CHANNEL_INLET,
    BoundaryType.OPEN_CHANNEL_OUTLET, BoundaryType.OUTFLOW, BoundaryType.FREE_STREAM, BoundaryType.SUPERSONIC_FREESTREAM,
    BoundaryType.SUBSONIC_OUTFLOW,
    BoundaryType.SUPERSONIC_INFLOW, BoundaryType.SUPERSONIC_OUTFLOW, BoundaryType.WALL,
    BoundaryType.THERMO_COUPLED_WALL, BoundaryType.VELOCITY_OUTLET, BoundaryType.WAVE,  # FA-A22-1
    BoundaryType.MAPPED, BoundaryType.PLENUM,  # GG-876: written as the velocity inlet it stands for; DFX-B3: PLENUM written at :81, a fixedValue qr participates (viewFactor.C:60)
)


def greyDiffusiveViewFactorTypes():
    return list(_GREY_DIFFUSIVE_VIEW_FACTOR_TYPES)
