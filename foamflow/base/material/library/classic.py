# -*- coding: utf-8 -*-
"""FoamFlow classic (``materials.yaml``) as library entries (decision D2).

Each classic material becomes an in-memory ``foamflow-material/1`` entry with
id ``classic:<name>`` and constant-property models built from the yaml
values, so the browser can show it beside the library. Adding a classic
material to a case should keep using the existing classic path
(``MaterialDB`` / ``materialsBase``) with ``entry.classic_name``.
"""
from __future__ import annotations

from pathlib import Path

import yaml

from .entry import SCHEMA

CLASSIC_PREFIX = 'classic:'


def classic_id(name: str) -> str:
    return f'{CLASSIC_PREFIX}{name}'


def load_classic_yaml(path: Path) -> dict:
    with open(path, encoding='utf-8') as f:
        data = yaml.safe_load(f) or {}
    return data if isinstance(data, dict) else {}


def _nz(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if v != 0.0 else None


def classic_entry_data(name: str, raw: dict) -> dict:
    phases = [p for p in ('gas', 'liquid', 'solid') if isinstance(raw.get(p), dict)]
    constants = {
        'molWeight': _nz(raw.get('molecularWeight')),
        'Tc': _nz(raw.get('criticalTemperature')),
        'pc': _nz(raw.get('criticalPressure')),
        'Ttriple': _nz(raw.get('tripleTemperature')),
        'ptriple': _nz(raw.get('triplePressure')),
        'Tb': _nz(raw.get('normalBoilingTemperature')),
        'omega': _nz(raw.get('acentricFactor')),
        'dipole': _nz(raw.get('dipoleMoment')),
        'solubilityParameter': _nz(raw.get('solubilityParameter')),
        'psat': _nz(raw.get('saturationPressure')),
        'hvap': _nz(raw.get('enthalpyOfVaporization')),
        'sigma': _nz(raw.get('dropletSurfaceTension')),
        'emissivity': _nz(raw.get('emissivity')),
        'classicCriticalSpecificVolume': _nz(raw.get('criticalSpecificVolume')),
    }
    meta = {'T_range': None, 'p': None, 'max_rel_err': None, 'meets_tolerance': None,
            'precompiled': True, 'origin': 'FoamFlow classic'}
    models: dict = {}
    for phase in phases:
        block = raw[phase]
        rho, cp = block.get('density'), block.get('specificHeat')
        mu, kappa = block.get('viscosity'), block.get('thermalConductivity')
        hf = block.get('standardStateEnthalpy') or 0.0
        tref = block.get('referenceTemperature') or 298.15
        if phase == 'solid':
            if rho is not None:
                models['rhoConst'] = {**meta, 'category': 'eos', 'rho': rho}
            if cp is not None:
                models['eConst'] = {**meta, 'category': 'thermo', 'Cv': cp, 'hf': hf, 'Tref': tref}
            if kappa is not None:
                models['constIsoSolid'] = {**meta, 'category': 'transport', 'kappa': kappa}
            continue
        if rho is not None:
            models[f'{phase}.rhoConst'] = {**meta, 'category': 'eos', 'rho': rho}
        if cp is not None:
            models[f'{phase}.hConst'] = {**meta, 'category': 'thermo', 'Cp': cp, 'hf': hf, 'Tref': tref}
        if mu is not None and kappa is not None:
            models[f'{phase}.const'] = {**meta, 'category': 'transport', 'mu': mu, 'kappa': kappa}
        if phase == 'gas':
            models['gas.perfectGas'] = {**meta, 'category': 'eos'}
            As, Ts = _nz(raw.get('sutherlandCoefficient')), _nz(raw.get('sutherlandTemperature'))
            if As and Ts:
                models['gas.sutherland'] = {**meta, 'category': 'transport', 'As': As, 'Ts': Ts}
            janaf = raw.get('janafOld') or {}
            if _nz(janaf.get('commonTemperature')) and any(_nz(c) for c in janaf.get('lowCoefficients') or []):
                models['gas.janaf'] = {**meta, 'category': 'thermo',
                                       'Tlow': janaf.get('lowTemperature'), 'Thigh': janaf.get('highTemperature'),
                                       'Tcommon': janaf.get('commonTemperature'),
                                       'lowCpCoeffs': list(janaf.get('lowCoefficients') or []),
                                       'highCpCoeffs': list(janaf.get('highCoefficients') or [])}
    return {
        'schema': SCHEMA,
        'id': classic_id(name),
        'name': raw.get('name') or name,
        'aliases': list(raw.get('aliases') or []),
        'category': 'classic',
        'subcategory': raw.get('phase'),
        'formula': raw.get('chemicalFormula'),
        'cas': None,
        'phases': phases,
        'source': {'tool': 'FoamFlow classic', 'file': 'materials.yaml'},
        'references': {},
        'constants': {k: v for k, v in constants.items() if v is not None},
        'models': models,
        'quality': {'overall': 'unrated', 'by_property': {}, 'version': 1,
                    'cautions': ['FoamFlow classic value: single constant values, no source grading']},
        'classic': {'name': name, 'phase': raw.get('phase')},
    }


# NEW-G3-1 (AB1.C2-FIX round 3 G5): a classic solid's cited Young's modulus / Poisson's ratio (materials.yaml solid
# block youngsModulus, poissonsRatio, youngsModulusSource) shown as the constants E and nu, with the citation as a
# note. Appended so no line above moves.
_classic_entry_data_before_g5 = classic_entry_data


def classic_entry_data(name: str, raw: dict) -> dict:  # noqa: F811
    out = _classic_entry_data_before_g5(name, raw)
    solid = raw.get('solid') if isinstance(raw.get('solid'), dict) else None
    if solid is None:
        return out
    E, nu = _nz(solid.get('youngsModulus')), solid.get('poissonsRatio')
    try:
        nu = float(nu) if nu is not None else None
    except (TypeError, ValueError):
        nu = None
    if E and nu is not None:
        out['constants'].update({'E': E, 'nu': nu})
        if solid.get('youngsModulusSource'):
            out['notes'] = [f"Young's modulus and Poisson's ratio (room temperature): {solid['youngsModulusSource']}"]
    return out
