#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass
from enum import Enum

from foamflow.coredb import coredb
from foamflow.coredb.libdb import nsmap


UNIVERSAL_GAS_CONSTANT = 8314.46261815324  # J / ( K · kmol )

MATERIAL_XPATH = '/materials/material'


class Phase(Enum):
    GAS = 'gas'
    LIQUID = 'liquid'
    SOLID = 'solid'


class MaterialType(Enum):
    NONMIXTURE = 'nonmixture'
    MIXTURE = 'mixture'
    SPECIE = 'specie'


class SpecificHeatSpecification(Enum):
    CONSTANT = 'constant'
    POLYNOMIAL = 'polynomial'
    JANAF = 'janaf'
    TABLE = 'table'


class DensitySpecification(Enum):
    CONSTANT = 'constant'
    PERFECT_GAS = 'perfectGas'
    POLYNOMIAL = 'polynomial'
    R_POLYNOMIAL = 'rPolynomial'
    INCOMPRESSIBLE_PERFECT_GAS = 'incompressiblePerfectGas'
    REAL_GAS_PENG_ROBINSON = 'PengRobinsonGas'
    BOUSSINESQ = 'boussinesq'
    PERFECT_FLUID = 'perfectFluid'
    TABLE = 'table'


class TransportSpecification(Enum):
    CONSTANT = 'constant'
    SUTHERLAND = 'sutherland'
    POLYNOMIAL = 'polynomial'
    CROSS_POWER_LAW = 'cross'
    HERSCHEL_BULKLEY = 'herschelBulkley'
    BIRD_CARREAU = 'carreau'
    POWER_LAW = 'nonNewtonianPowerLaw'
    # v13's generalisedNewtonianViscosityModel table has seven entries; these two
    # complete the set FoamFlow exposes. Casson is the blood/suspension law;
    # strainRateFunction takes an arbitrary measured nu(strainRate) curve.
    CASSON = 'casson'
    STRAIN_RATE_FUNCTION = 'strainRateFunction'
    TABLE = 'table'


NON_NEWTONIAN_VISCOSITY_SPECIFICATIONS = [TransportSpecification.CROSS_POWER_LAW,
                                          TransportSpecification.HERSCHEL_BULKLEY,
                                          TransportSpecification.BIRD_CARREAU,
                                          TransportSpecification.POWER_LAW,
                                          TransportSpecification.CASSON,
                                          TransportSpecification.STRAIN_RATE_FUNCTION]

@dataclass
class MaterialBase:
    mid: str
    name: str
    type: MaterialType
    phase: Phase


class Materials:
    def __init__(self):
        self._materials: dict[str, MaterialBase] = {}

    def load(self):
        self._materials.clear()

        for e in coredb.CoreDB().getElements(MATERIAL_XPATH):
            mid = e.get('mid')
            self._materials[mid] = MaterialBase(mid=mid,
                                                name=e.find('name', namespaces=nsmap).text,
                                                type=MaterialType(e.find('type', namespaces=nsmap).text),
                                                phase=Phase(e.find('phase', namespaces=nsmap).text))

    def getMaterials(self, types=None, phases=None):
        return [m for m in self._materials.values()
                if (types is None or m.type in types) and (phases is None or m.phase in phases)]

    def getMaterial(self, mid):
        return self._materials[mid]


class MaterialManager:
    @staticmethod
    def loadMaterials() -> Materials:
        materials = Materials()
        materials.load()

        return materials


# W3-P1 (2026-10-24). The multicomponent mixture model v13 can construct
# depends on the equation of state. `multicomponentMixture` (v13 renames it
# coefficientMulticomponentMixture, etc/codeTemplates/dynamicCode/
# fluidMulticomponentThermo `mixtureRenamed`) and
# coefficientWilkeMulticomponentMixture both MIX COEFFICIENTS, and v13 refuses
# that at compile time for these equations of state:
# `noCoefficientMixing(icoPolynomial)` at
# src/thermophysicalModels/specie/equationOfState/icoPolynomial/
# icoPolynomialI.H:196,216,243 ("icoPolynomial does not support coefficient
# mixing"). For them v13 constructs a mixture only under
# valueMulticomponentMixture, which mixes property VALUES. Only the equations
# of state the mixture dialog offers are listed: Boussinesq and perfectFluid
# carry the same assertion but are offered for non-mixtures alone
# (MaterialDB.availableDensitySpecs).
DEFAULT_MIXTURE_MODEL_NAME = 'multicomponentMixture'
VALUE_MIXTURE_MODEL = 'valueMulticomponentMixture'
NO_COEFFICIENT_MIXING = frozenset({DensitySpecification.POLYNOMIAL,
                                   # v70: rhoTabulated mixtures are built under
                                   # valueMulticomponentMixture only
                                   # (rhoFluidMulticomponentThermos.C:85-91)
                                   DensitySpecification.TABLE})


def effectiveMixtureModel(mixtureModel, density) -> str:
    """The mixture model the writer emits, and the one the thermo gate asks
    about, for a stored model and a density specification.

    The mixture dialog has no mixture-model selector; the case carries the
    plain default unless it was imported with Wilke. When the equation of
    state cannot be coefficient-mixed (above), the default is replaced by the
    value-mixing model, the only one v13 builds for it. An explicitly stored
    Wilke model is kept, so the gate refuses it rather than the writer
    silently changing a model the case chose.
    """
    model = mixtureModel or DEFAULT_MIXTURE_MODEL_NAME
    if model == DEFAULT_MIXTURE_MODEL_NAME and density in NO_COEFFICIENT_MIXING:
        return VALUE_MIXTURE_MODEL
    return model


# W3-P1. hePsiThermo computes rho = psi*p, and v13 gives these two equations
# of state psi = 0 (`incompressible = true`, incompressiblePerfectGas.H:149,
# icoPolynomial.H:156), so hePsiThermo over them is a case with zero density.
# The material dialog's Thermo Package selector defaults to hePsiThermo in a
# compressible case (material_dialog.py:432-434) and stores it on save, and the
# writer's own psi guard (thermophysical_properties.py, psi_compatible) runs
# only when no package is stored. For these two the writer emits heRhoThermo,
# the table the thermo gate (validateThermos) checks them against. rhoConst
# and Boussinesq share psi = 0 and are a separate register proposal.
PSI_ZERO_RESTORED = frozenset({DensitySpecification.INCOMPRESSIBLE_PERFECT_GAS,
                               DensitySpecification.POLYNOMIAL})


def effectiveThermoType(thermoType, density):
    """The stored thermo package, or heRhoThermo where hePsiThermo would
    give a zero density (above). None stays None (the writer decides)."""
    if thermoType == 'hePsiThermo' and density in PSI_ZERO_RESTORED:
        return 'heRhoThermo'
    return thermoType
