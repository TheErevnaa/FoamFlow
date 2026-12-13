#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Blank materials created from scratch (GG-228).

The Materials page could only add a material from the database and rename it
(t042 kivaTest, t198 moriyoshiHomogeneous built their role materials by
renaming argon/nitrogen/oxygen). "New Material" creates a non-mixture material
from a per-phase template instead. A template is a complete database row, so
the new material carries every element a database material carries and is
edited, saved and written exactly like one.

The values are those of a generic fluid of the phase -- a gas near air, a
liquid near water, a solid near carbon steel, at 298.15 K and 1 atm -- and
every one is v13-valid as written: positive rho, Cp, mu and kappa
(rhoConst/hConst/const read them as divisors through Pr = Cp mu / kappa), a
molecular weight (specie.C reads molWeight, a perfectGas needs it), and a
Sutherland pair for a gas. hf = 0 (sensible-enthalpy reference). No chemical
formula: a blank material is not a known specie, so the liquidProperties
package and the species name lookups do not pick it up by accident.
"""

from __future__ import annotations

from foamflow.base.material.material import Phase

#: Name stem per phase; the CoreDB makes it unique (newGas, newGas-1, ...).
NAMES = {Phase.GAS: 'newGas', Phase.LIQUID: 'newLiquid', Phase.SOLID: 'newSolid'}

_COMMON = {
    'standardStateEnthalpy': 0,
    'referenceTemperature': 298.15,
    'emissivity': 0,
    'saturationPressure': 0,
    'enthalpyOfVaporization': 0,
    'dropletSurfaceTension': 0,
}

TEMPLATES = {
    Phase.GAS: {
        **_COMMON,
        'phase': 'gas',
        'density': 1.225,
        'specificHeat': 1006,
        'viscosity': 1.8e-05,
        'thermalConductivity': 0.0257,
        'molecularWeight': 28.96,
        'sutherlandCoefficient': 1.458e-06,
        'sutherlandTemperature': 110.4,
        'criticalTemperature': 132.5,
        'criticalPressure': 3790000,
        'criticalSpecificVolume': 0.00292,
        # DF-10 (GW.6 lane A, owner yes 2026-12-07): v13 has no default (liquidProperties.C:78-80); empty, not 0 K
        'tripleTemperature': '',
        'triplePressure': '',
        'normalBoilingTemperature': '',
        'acentricFactor': 0,
    },
    Phase.LIQUID: {
        **_COMMON,
        'phase': 'liquid',
        'density': 998,
        'specificHeat': 4182,
        'viscosity': 0.001,
        'thermalConductivity': 0.6,
        'molecularWeight': 18.015,
        'criticalTemperature': 647.096,
        'criticalPressure': 22064000,
        'criticalSpecificVolume': 0.003106,
        'tripleTemperature': 273.16,
        'triplePressure': 611.657,
        'normalBoilingTemperature': 373.15,
        'acentricFactor': 0.344,
        'saturationPressure': 3169,
        'enthalpyOfVaporization': 2442000,
        'dropletSurfaceTension': 0.072,
    },
    Phase.SOLID: {
        **_COMMON,
        'phase': 'solid',
        'density': 7850,
        'specificHeat': 460,
        'viscosity': 0.1,           # unused by a solid; the column is required
        'thermalConductivity': 45,
        'molecularWeight': 55.85,
        'criticalTemperature': 0,
        'criticalPressure': 0,
        'criticalSpecificVolume': 0,
        'tripleTemperature': '',   # DF-10: empty, not 0 K (a solid never reads them)
        'triplePressure': '',
        'normalBoilingTemperature': '',
        'acentricFactor': 0,
        # NEW-G3-1 (owner 2026-12-07): no invented E / nu; a blank solid has none until the person enters them
        # (a structural region with it is refused at save and at generation, case_generator.structuralMechanicalError)
        'thermalExpansionCoeff': 1.2e-05,
    },
}


def addBlankMaterial(db, phase: Phase, name: str | None = None) -> str:
    """Append a non-mixture material built from the phase template; its mid.

    The same element MaterialDB.addNonMixture appends for a database row
    (material_schema._materialXML with the default specifications), so
    nothing downstream can tell a blank material from a database one.
    """
    import foamflow.coredb.libdb as xml
    from foamflow.base.material.material import MaterialType
    from foamflow.coredb.material_db import MaterialDB, _newID, _newName, _rootElement
    from foamflow.coredb.material_schema import (
        MaterialDefaults, TypeProperties, _defaultSpecification, _defaultsViscosityProperties,
        _materialXML)

    phase = Phase(phase)
    mid = _newID(db)
    unique = _newName(db, (name or '').strip() or NAMES[phase])
    element = xml.createElement(_materialXML(
        mid, unique, dict(TEMPLATES[phase]),
        MaterialDefaults(_defaultSpecification, _defaultsViscosityProperties),
        TypeProperties(MaterialType.NONMIXTURE)))
    _rootElement().append(element)
    db.setValue(MaterialDB.getXPath(mid) + '/name', unique)   # counts the change, as addNonMixture does
    return mid
