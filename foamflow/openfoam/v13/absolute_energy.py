# -*- coding: utf-8 -*-
"""GAP-V02-10, GAP-V02-11, GAP-V02-16: the absoluteEnthalpy and absoluteInternalEnergy
energy forms.

OpenFOAM 13:
- etc/codeTemplates/dynamicCode/fluidThermo:28-34 (+ fluidMulticomponentThermo, psiThermo,
  rhoFluidThermo, rhoFluidMulticomponentThermo) list the energies sensibleEnthalpy,
  absoluteEnthalpy, sensibleInternalEnergy, absoluteInternalEnergy;
  psiuMulticomponentThermo:26 lists absoluteEnthalpy, absoluteInternalEnergy.
- src/thermophysicalModels/specie/thermo/absoluteEnthalpy/absoluteEnthalpy.H:73-76
  energyName() "ha", enthalpy() true; absoluteInternalEnergy.H:74-77 energyName() "ea",
  enthalpy() false (sensibleEnthalpy "h", sensibleInternalEnergy "e").

The solved energy field takes the energyName, so the schemes, linear solver, relaxation and
residual-control entries (and a semiImplicitSource) must name ha / ea, not h / e.
"""
from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)

ABSOLUTE_ENERGIES = ('absoluteEnthalpy', 'absoluteInternalEnergy')

_FIELD = {'sensibleEnthalpy': 'h', 'absoluteEnthalpy': 'ha', 'enthalpy': 'h',
          'sensibleInternalEnergy': 'e', 'absoluteInternalEnergy': 'ea', 'internalEnergy': 'e'}


def is_internal(energy) -> bool:
    """True for the internal-energy forms (the thermo model is then eConst / ePolynomial and reads Cv)."""
    return 'nternalEnergy' in str(energy or '')


def is_absolute(energy) -> bool:
    return str(energy or '') in ABSOLUTE_ENERGIES


def field_name(energy) -> str:
    """Name of the solved energy field (energyName() of the thermo energy class)."""
    return _FIELD.get(str(energy or ''), 'h')


def energy_of(rname) -> str:
    """The thermoType energy written for a region, '' when it cannot be built."""
    try:
        from foamflow.coredb.combustion_model_db import CombustionModelDB
        from foamflow.openfoam.constant import thermophysical_properties as tp
        if CombustionModelDB.isPremixed():
            return str(tp._constructXiFluidThermo(rname or '')['thermoType']['energy'])
        return str(tp._constructFluid(rname or '')['thermoType']['energy'])
    except Exception:
        logger.debug('energy form probe failed', exc_info=True)
        return ''


_DIV_KEY = re.compile(r'^(\w+\(.*,)(h|e)(\))$')


def _alias_keys(block: dict, base: str, key_alias) -> None:
    for key in [k for k in block if key_alias(k, base) is not None]:
        alias = key_alias(key, base)
        if alias not in block:
            block[alias] = block[key]


def _scheme_alias(key, base):
    m = _DIV_KEY.match(str(key))
    if m and m.group(2) == base:
        return m.group(1) + base + 'a)'
    return None


def _solution_alias(key, base):
    key = str(key)
    if key == base:
        return base + 'a'
    if key == base + 'Final':
        return base + 'aFinal'
    if key.startswith('"' + base + '('):          # "h(|\..*)" and "h(|\..*)Final"
        return key.replace('"' + base + '(', '"' + base + 'a(', 1)
    return None


def rename_scheme_keys(data: dict, energy) -> None:
    """fvSchemes: an energy-equation scheme written for h / e is also written for ha / ea."""
    if not is_absolute(energy) or not isinstance(data, dict):
        return
    base = 'e' if is_internal(energy) else 'h'
    for section in ('divSchemes', 'laplacianSchemes', 'interpolationSchemes'):
        block = data.get(section)
        if isinstance(block, dict):
            _alias_keys(block, base, _scheme_alias)


def rename_solution_keys(data: dict, energy) -> None:
    """fvSolution: the linear solver, relaxation and residual-control entries written for
    h / e are also written for ha / ea."""
    if not is_absolute(energy) or not isinstance(data, dict):
        return
    base = 'e' if is_internal(energy) else 'h'
    solvers = data.get('solvers')
    if isinstance(solvers, dict):
        _alias_keys(solvers, base, _solution_alias)
    for algo_key in ('PIMPLE', 'SIMPLE', 'PISO'):
        algo = data.get(algo_key)
        rc = algo.get('residualControl') if isinstance(algo, dict) else None
        if isinstance(rc, dict):
            _alias_keys(rc, base, _solution_alias)
    rf = data.get('relaxationFactors')
    if isinstance(rf, dict):
        for part in ('equations', 'fields'):
            block = rf.get(part)
            if isinstance(block, dict):
                _alias_keys(block, base, _solution_alias)
