#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Euler-Euler specific field writers for OpenFOAM v13.

Fields implemented here:

  Granular / kinetic-theory:
    - ThetaPhaseField      : Theta.<phase> granular temperature [0 2 -2 0 0 0 0]

  Mixture turbulence (mixtureKEpsilon):
    - EulerMixtureK        : km  [0 2 -2 0 0 0 0]
    - EulerMixtureEpsilon  : epsilonm  [0 2 -3 0 0 0 0]

  Population balance / IATE:
    - KappaPhaseField      : kappai.<phase> / kappaDefault.<phase>  [0 -1 0 0 0 0 0]
    - FPhaseField          : f.<phase>  [0 0 0 0 0 0 0]
"""

from foamflow.coredb.boundary_db import BoundaryType; from foamflow.openfoam.generation_report import writer_fault
import logging

logger = logging.getLogger(__name__)

from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition; from foamflow.openfoam.boundary_conditions.constraint_patch_fields import constraint_entry  # noqa: E702


class _EulerPhaseScalar(BoundaryCondition):
    """Shared base for Euler phase-qualified scalar fields."""

    def __init__(self, region, time, processorNo, field_name: str,
                 dimensions: str, initial_value: float = 0.0):
        super().__init__(region, time, processorNo, field_name)
        self._dimensions = dimensions
        self._initialValue = initial_value

    def build0(self):
        self._data = {
            'dimensions': self._dimensions,
            'internalField': ('uniform', self._initialValue),
            'boundaryField': self._constructBoundaryField(),
        }
        return self

    def _constructBoundaryField(self):
        field = {}
        for bcid, name, type_ in self._region.boundaries:
            if type_ == BoundaryType.EMPTY.value:
                field[name] = {'type': 'empty'}
            elif type_ == BoundaryType.SYMMETRY.value:
                field[name] = self._constructSymmetry()
            elif type_ == BoundaryType.WEDGE.value:
                field[name] = self._constructWedge()
            elif type_ in (BoundaryType.CYCLIC.value,
                           BoundaryType.POROUS_JUMP.value,
                           BoundaryType.FAN.value):
                field[name] = self._constructCyclic()


            elif type_ == BoundaryType.NON_CONFORMAL_CYCLIC.value:
                field[name] = self._constructNonConformalCyclic()
            elif type_ in (
                BoundaryType.VELOCITY_INLET.value,
                BoundaryType.FLOW_RATE_INLET.value,
                BoundaryType.PRESSURE_INLET.value,
                BoundaryType.INTAKE_FAN.value,
                BoundaryType.OPEN_CHANNEL_INLET.value,
            ):
                field[name] = self._constructFixedValue(self._initialValue)
            else:
                field[name] = constraint_entry(self, bcid, type_) or self._constructZeroGradient()  # FF-0896
        return field


class ThetaPhaseField(_EulerPhaseScalar):
    """
    Granular temperature field Theta.<phase> for kinetic-theory Euler cases.

    Dimensions: [0 2 -2 0 0 0 0]

    BCs match the fluidisedBed tutorial family:
      - walls  -> JohnsonJacksonParticleTheta (e / specularity from the phase's
                  granular config)
      - inlets -> small fixedValue seed (1e-4)
      - outlets/others -> zeroGradient (base behaviour)
    """

    DIMENSIONS = '[0 2 -2 0 0 0 0]'
    _SMALL = 1e-4

    def __init__(self, region, time, processorNo, phase_name: str,
                 initial_value: float = 0.0, mid=None):
        super().__init__(region, time, processorNo,
                         f'Theta.{phase_name}', self.DIMENSIONS, initial_value)
        self._phase_name = phase_name
        self._mid = mid

    def _granularWallTheta(self):
        e_val, spec_val = 0.8, 0.01
        try:
            from foamflow.openfoam.constant.granular_phase import GranularPhaseConfig
            cfg = GranularPhaseConfig.forDispersedPhase(self._region.rname, self._mid)
            if cfg is not None:
                e_val = float(cfg._value('e', '0.8'))
                spec_val = float(cfg._value('specularityCoefficient', '0.01'))
        except Exception as exc:
            writer_fault('euler_fields._granularWallTheta', exc); logger.debug('granular config unavailable; using default '
                         'JohnsonJacksonParticleTheta coefficients', exc_info=True)
        return {
            'type': 'JohnsonJacksonParticleTheta',
            'restitutionCoefficient': e_val,
            'specularityCoefficient': spec_val,
            'value': ('uniform', self._SMALL),
        }

    def _constructBoundaryField(self):
        field = super()._constructBoundaryField()
        for bcid, name, type_ in self._region.boundaries:
            if type_ == BoundaryType.WALL.value:
                field[name] = self._granularWallTheta()
            elif type_ in (
                    BoundaryType.VELOCITY_INLET.value,
                    BoundaryType.FLOW_RATE_INLET.value,
                    BoundaryType.PRESSURE_INLET.value):
                # granular temperature needs a small non-zero inlet seed even
                # when the internal field starts at 0 (tutorial: 1e-4).
                field[name] = self._constructFixedValue(self._SMALL)
        return field

    def build0(self):
        # GG-095: fluidisedBed / LBend / titaniaSynthesis(+Surface) write
        # `internalField uniform 0; referenceLevel 1e-4;`. v13
        # GeometricField.C:84-95 adds referenceLevel to the internal and the
        # boundary fields on read, so Theta starts at 1e-4, not 0. Only an
        # initial value of 0 takes the tutorial's seed; a user value is kept.
        super().build0()
        if not self._initialValue:
            data = {}
            for key, value in self._data.items():
                data[key] = value
                if key == 'internalField':
                    data['referenceLevel'] = self._SMALL
            self._data = data
        return self


class EulerMixtureK(_EulerPhaseScalar):
    """
    Mixture turbulent kinetic energy 'km' for mixtureKEpsilon Euler cases.

    Dimensions: [0 2 -2 0 0 0 0]
    """

    DIMENSIONS = '[0 2 -2 0 0 0 0]'

    def __init__(self, region, time, processorNo, initial_value: float = None):
        # km IS the mixture turbulent kinetic energy, so its initial value is the
        # region's initial k — not a literal. The old 1e-6 default ignored the
        # Initialization page outright, which made bubbleColumn's stated 3.75e-5
        # unreachable by any GUI input.
        if initial_value is None:
            initial_value = getattr(region, 'initialK', None)
            if initial_value is None:
                initial_value = 1e-6
        super().__init__(region, time, processorNo,
                         'km', self.DIMENSIONS, initial_value)

    # WB-007: km / epsilonm are MUST_READ by v13 mixtureKEpsilon
    # (mixtureKEpsilon.C:139-164) and transported on the mixture flux `phim`
    # (:514, :580, :604). multiphaseEuler/bubbleColumn/0/{km,epsilonm} gives
    # outlets inletOutlet on phim; a zeroGradient outlet let backflow import
    # unbounded values (FPE at 1.3 s).
    _MIXTURE_OUTLETS = (
        BoundaryType.PRESSURE_OUTLET.value,
        BoundaryType.OUTFLOW.value,
        BoundaryType.FLOW_RATE_OUTLET.value,
        BoundaryType.VELOCITY_OUTLET.value,
        BoundaryType.OPEN_CHANNEL_OUTLET.value,
    )

    def _constructBoundaryField(self):
        field = _EulerPhaseScalar._constructBoundaryField(self)
        for bcid, name, type_ in self._region.boundaries:
            if type_ in EulerMixtureK._MIXTURE_OUTLETS:
                field[name] = {
                    'type': 'inletOutlet',
                    'phi': 'phim',
                    'inletValue': ('uniform', self._initialValue),
                    'value': ('uniform', self._initialValue),
                }
        return field


class EulerMixtureEpsilon(_EulerPhaseScalar):
    """
    Mixture turbulent dissipation rate 'epsilonm' for mixtureKEpsilon Euler cases.

    Dimensions: [0 2 -3 0 0 0 0]
    """

    DIMENSIONS = '[0 2 -3 0 0 0 0]'

    def __init__(self, region, time, processorNo, initial_value: float = None):
        # As for km: epsilonm is the mixture dissipation rate, so it takes the
        # region's initial epsilon rather than a hardcoded 1e-4.
        if initial_value is None:
            initial_value = getattr(region, 'initialEpsilon', None)
            if initial_value is None:
                initial_value = 1e-4
        super().__init__(region, time, processorNo,
                         'epsilonm', self.DIMENSIONS, initial_value)

    def _constructBoundaryField(self):
        # WB-007: outlets as for km; walls take epsilonmWallFunction, as in
        # multiphaseEuler/bubbleColumn/0/epsilonm.
        field = EulerMixtureK._constructBoundaryField(self)
        for bcid, name, type_ in self._region.boundaries:
            if type_ == BoundaryType.WALL.value:
                field[name] = {
                    'type': 'epsilonmWallFunction',
                    'value': ('uniform', self._initialValue),
                }
        return field


class KappaPhaseField(_EulerPhaseScalar):
    """
    Population-balance / IATE interfacial curvature field.

    Covers both kappai.<phase> and kappaDefault.<phase>.
    Dimensions: [0 -1 0 0 0 0 0]
    """

    DIMENSIONS = '[0 -1 0 0 0 0 0]'

    def __init__(self, region, time, processorNo,
                 base_name: str, phase_name: str,
                 initial_value: float = 0.0):
        """
        Parameters
        ----------
        base_name : str
            'kappai' or 'kappaDefault'
        phase_name : str
            Phase material name (e.g. 'air', 'water')
        """
        super().__init__(region, time, processorNo,
                         f'{base_name}.{phase_name}', self.DIMENSIONS,
                         initial_value)
        self._base_name = base_name
        self._phase_name = phase_name

    def _constructBoundaryField(self):
        # Outlets carry inletOutlet keyed on the phase flux (bubbleColumnIATE:
        # phi.air + inletValue $internalField), not plain zeroGradient.
        # kappaDefault.<phase> (titaniaSynthesis) keeps zeroGradient there.
        field = super()._constructBoundaryField()
        if self._base_name != 'kappai':
            return field
        for bcid, name, type_ in self._region.boundaries:
            if type_ in (BoundaryType.PRESSURE_OUTLET.value,
                         BoundaryType.OUTFLOW.value,
                         BoundaryType.FLOW_RATE_OUTLET.value,
                         BoundaryType.OPEN_CHANNEL_OUTLET.value):
                field[name] = {
                    'type': 'inletOutlet',
                    'phi': f'phi.{self._phase_name}',
                    'inletValue': ('uniform', self._initialValue),
                    'value': ('uniform', self._initialValue),
                }
        return field


class FPhaseField(_EulerPhaseScalar):
    """
    Population-balance fraction field f.<phase> for PBE Euler cases.

    Distinct from the existing PBEField (fN.phase) – this represents the
    singular-group 'f' convention used in some OF tutorials.
    Dimensions: [0 0 0 0 0 0 0]
    """

    DIMENSIONS = '[0 0 0 0 0 0 0]'

    def __init__(self, region, time, processorNo, phase_name: str,
                 initial_value: float = 0.0):
        super().__init__(region, time, processorNo,
                         f'f.{phase_name}', self.DIMENSIONS, initial_value)
        self._phase_name = phase_name
