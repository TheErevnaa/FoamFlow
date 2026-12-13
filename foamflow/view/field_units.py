# -*- coding: utf-8 -*-
"""
P2-G (G1): Field unit metadata framework.

Maps CoreDB xpath suffix patterns to SI unit strings.  Used by dialogs to
attach unit-label tooltips and by tests to assert unit coverage on all
exposed numeric controls.

Usage:
    from foamflow.view.field_units import get_unit_for_xpath
    unit = get_unit_for_xpath('/density/constant')  # -> 'kg/m³'
"""

# Xpath suffix → SI unit.  Suffixes are matched right-to-left so that a
# more specific suffix wins over a general one.
UNIT_MAP = {
    # Density
    '/density/constant': 'kg/m³',
    '/density/boussinesq/rho0': 'kg/m³',
    '/density/boussinesq/T0': 'K',
    '/density/boussinesq/beta': '1/K',
    '/density/perfectFluid/rho0': 'kg/m³',
    '/density/perfectFluid/T': 'K',
    '/density/perfectFluid/beta': '1/Pa',

    # Specific heat
    '/specificHeat/constant': 'J/(kg·K)',

    # Transport — viscosity
    '/transport/viscosity': 'Pa·s',
    '/transport/thermalConductivity': 'W/(m·K)',
    '/transport/sutherland/coefficient': 'kg/(m·s·√K)',
    '/transport/sutherland/temperature': 'K',

    # Molecular / thermodynamic properties
    '/molecularWeight': 'kg/kmol',
    '/criticalTemperature': 'K',
    '/criticalPressure': 'Pa',
    '/criticalSpecificVolume': 'm³/kg',
    '/acentricFactor': 'dimensionless',
    '/tripleTemperature': 'K',
    '/triplePressure': 'Pa',
    '/standardStateEnthalpy': 'J/kg',
    '/referenceTemperature': 'K',
    '/normalBoilingTemperature': 'K',

    # Porous zone
    '/viscousResistanceCoefficient/x': '1/m²',
    '/viscousResistanceCoefficient/y': '1/m²',
    '/viscousResistanceCoefficient/z': '1/m²',
    '/inertialResistanceCoefficient/x': '1/m',
    '/inertialResistanceCoefficient/y': '1/m',
    '/inertialResistanceCoefficient/z': '1/m',
    '/darcyForchheimer/origin/x': 'm',
    '/darcyForchheimer/origin/y': 'm',
    '/darcyForchheimer/origin/z': 'm',
    '/powerLaw/origin/x': 'm',
    '/powerLaw/origin/y': 'm',
    '/powerLaw/origin/z': 'm',

    # Actuator disk
    '/powerCoefficient': 'dimensionless',
    '/thrustCoefficient': 'dimensionless',
    '/diskArea': 'm²',

    # Convergence criteria
    '/convergenceCriteria/pressure/absolute': 'dimensionless',
    '/convergenceCriteria/pressure/relative': 'dimensionless',
    '/convergenceCriteria/density/absolute': 'dimensionless',
    '/convergenceCriteria/density/relative': 'dimensionless',
    '/convergenceCriteria/momentum/absolute': 'dimensionless',
    '/convergenceCriteria/momentum/relative': 'dimensionless',
    '/convergenceCriteria/energy/absolute': 'dimensionless',
    '/convergenceCriteria/energy/relative': 'dimensionless',
    '/convergenceCriteria/turbulence/absolute': 'dimensionless',
    '/convergenceCriteria/turbulence/relative': 'dimensionless',
    '/convergenceCriteria/volumeFraction/absolute': 'dimensionless',
    '/convergenceCriteria/volumeFraction/relative': 'dimensionless',

    # Under-relaxation factors
    '/underRelaxationFactors/pressure': 'dimensionless',
    '/underRelaxationFactors/momentum': 'dimensionless',
    '/underRelaxationFactors/energy': 'dimensionless',
    '/underRelaxationFactors/turbulence': 'dimensionless',
    '/underRelaxationFactors/density': 'dimensionless',
    '/underRelaxationFactors/volumeFraction': 'dimensionless',

    # Linear solver tolerances
    '/tolerance': 'dimensionless',
    '/relTol': 'dimensionless',

    # General / reference
    '/referenceValues/area': 'm²',
    '/referenceValues/length': 'm',
    '/referenceValues/velocity': 'm/s',
    '/referenceValues/pressure': 'Pa',
    '/referenceValues/density': 'kg/m³',

    # Initialization
    '/initialization/initialValues/velocity/x': 'm/s',
    '/initialization/initialValues/velocity/y': 'm/s',
    '/initialization/initialValues/velocity/z': 'm/s',
    '/initialization/initialValues/pressure': 'Pa',
    '/initialization/initialValues/temperature': 'K',
    '/initialization/initialValues/scaleOfVelocity': 'm/s',
    '/initialization/initialValues/turbulentIntensity': 'dimensionless',
    '/initialization/initialValues/turbulentViscosity': 'm²/s',

    # Gravity
    '/operatingConditions/gravity/x': 'm/s²',
    '/operatingConditions/gravity/y': 'm/s²',
    '/operatingConditions/gravity/z': 'm/s²',

    # Direction vectors (generic, dimensionless)
    '/direction1Vector/x': 'dimensionless',
    '/direction1Vector/y': 'dimensionless',
    '/direction1Vector/z': 'dimensionless',
    '/direction2Vector/x': 'dimensionless',
    '/direction2Vector/y': 'dimensionless',
    '/direction2Vector/z': 'dimensionless',
    '/diskDirection/x': 'dimensionless',
    '/diskDirection/y': 'dimensionless',
    '/diskDirection/z': 'dimensionless',
    '/upstreamPoint/x': 'm',
    '/upstreamPoint/y': 'm',
    '/upstreamPoint/z': 'm',

    # --- Boundary Conditions ---
    # Velocity
    '/velocity/x': 'm/s',
    '/velocity/y': 'm/s',
    '/velocity/z': 'm/s',
    '/velocity/magnitude': 'm/s',
    '/volumeFlowRate': 'm³/s',
    '/massFlowRate': 'kg/s',

    # Pressure
    '/pressure/pressure': 'Pa',
    '/pressure/totalPressure': 'Pa',
    '/pressure/staticPressure': 'Pa',
    '/pressure/gaugeTotalPressure': 'Pa',

    # Temperature
    '/temperature/temperature': 'K',
    '/temperature/totalTemperature': 'K',

    # Turbulence BCs
    '/turbulence/k': 'm²/s²',
    '/turbulence/epsilon': 'm²/s³',
    '/turbulence/omega': '1/s',
    '/turbulence/nuTilda': 'm²/s',
    '/turbulence/turbulentIntensity': 'dimensionless [0-1]',
    '/turbulence/turbulentViscosity': 'm²/s',
    '/turbulence/mixingLength': 'm',
    # (no hydraulicDiameter entry: display-only, no xpath; owner 2026-12-06)

    # Wall BC
    '/wall/velocity/x': 'm/s',
    '/wall/velocity/y': 'm/s',
    '/wall/velocity/z': 'm/s',
    '/wall/temperature': 'K',
    '/wall/heatFlux': 'W/m²',
    '/wall/heatTransferCoefficient': 'W/(m²·K)',
    '/wall/freeStreamTemperature': 'K',
    '/wall/radiation/wallEmissivity': 'dimensionless [0-1]',

    # --- Radiation ---
    '/absorptionEmission/constant/absorptivity': '1/m',
    '/absorptionEmission/constant/emissivity': '1/m',
    '/absorptionEmission/constant/E': 'W/m³',
    '/scatter/constant/sigma': '1/m',

    # fvDOM
    '/fvDOM/nPhi': 'divisions',
    '/fvDOM/nTheta': 'divisions',
    '/fvDOM/maxIter': 'iterations',
    '/fvDOM/tolerance': 'dimensionless',

    # Solar Load
    '/solarLoad/DNI': 'W/m²',
    '/solarLoad/DHI': 'W/m²',
    '/solarLoad/GHI': 'W/m²',
    '/solarLoad/albedo': 'dimensionless [0-1]',
    '/solarLoad/latitude': 'degrees',
    '/solarLoad/longitude': 'degrees',
    '/solarLoad/timezone': 'hours (GMT offset)',

    # --- Turbulence ---
    '/energyPrandtlNumber': 'dimensionless',
    '/wallPrandtlNumber': 'dimensionless',
    '/turbulentSchmidtNumber': 'dimensionless',
    '/des/modelConstants/DES': 'dimensionless',
    '/des/modelConstants/DESKOmega': 'dimensionless',
    '/des/modelConstants/DESKEpsilon': 'dimensionless',
    '/les/modelConstants/k': 'dimensionless',
    '/les/modelConstants/e': 'dimensionless',
    '/les/modelConstants/w': 'dimensionless',
    '/k-epsilon/realizable/threshold': 'dimensionless',
    '/k-epsilon/realizable/blendingWidth': 'dimensionless',

    # --- DPM ---
    '/clouds/cloud/fields/field/dimensions': 'OpenFOAM dimension set',

    # --- Mechanical Properties ---
    '/mechanical/youngsModulus': 'Pa',
    '/mechanical/poissonsRatio': 'dimensionless',
    # PF-13: a structural solid's Cv and kappa are the material's /specificHeat/constant
    # and /transport/thermalConductivity; /thermal holds the expansion coefficient.
    '/thermal/thermalExpansionCoeff': '1/K',
}


def get_unit_for_xpath(xpath: str) -> str | None:
    """Return the SI unit string for a CoreDB xpath, or None if unknown.

    Matches by longest suffix, so '/density/constant' wins over '/constant'.
    """
    best_match = None
    best_length = 0
    for suffix, unit in UNIT_MAP.items():
        if xpath.endswith(suffix) and len(suffix) > best_length:
            best_match = unit
            best_length = len(suffix)
    return best_match


def get_all_units() -> dict[str, str]:
    """Return a copy of the full xpath→unit mapping."""
    return dict(UNIT_MAP)


# FF-H058. The ABL inlet's Pasquill surface heat flux passes kind='generic' and
# relies on its xpath for the unit; no key matched it, so it showed none. Added
# here, after the lookup, so the lines the defect register cites do not move.
UNIT_MAP['/pasquillStability/surfaceHeatFlux'] = 'W/m²'

#: Every xpath a caller passed IN ORDER TO get a unit and got none, first
#: occurrence first. `get_unit_for_xpath` returns the same None for "asked and
#: missed" as for "never asked", which is how 25 inert overrides went unseen.
MISSED_OVERRIDES: list[str] = []


def lookup_unit_override(xpath: str | None) -> tuple[str | None, bool]:
    """Return (unit, missed) for a caller-supplied unit override.

    `missed` is True only when an xpath WAS given and no key matched it; the
    xpath is then recorded in MISSED_OVERRIDES and logged at debug level.
    """
    if not xpath:
        return None, False
    unit = get_unit_for_xpath(xpath)
    if unit is not None:
        return unit, False
    if xpath not in MISSED_OVERRIDES:
        MISSED_OVERRIDES.append(xpath)
        import logging
        logging.getLogger(__name__).debug(
            'unit override matched no UNIT_MAP key: %s', xpath)
    return None, True

# R2-fix6 T5: the General page's Reference Height (GG-017, kind='generic') relies on its
# xpath for the unit, like the Pasquill flux; no key matched it, so it showed none.
UNIT_MAP['/referenceHeight'] = 'm'
