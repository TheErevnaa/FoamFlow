# -*- coding: utf-8 -*-
"""Material setup fields ``material.densitySpec`` and ``material.thermoProperties``
(API_CONTRACTS §12.1, owner SETUP).

S-COPY of MaterialDialog's write logic (view/setup/materials/material_dialog.py,
``_accept`` density branch and the thermoType/properties store, plus the two
end-of-file ``_accept`` overrides that refuse an all-zero rPolynomial C and an
all-zero polynomial) and of ``thermos_dialog.thermosAdmitted``'s verdict.  The
dialog is not edited (its lines are register-cited); tests/w4/test_setup_api_parity.py
drives the real dialog and pins ``dialog result == API result`` per partition.

Every function here takes the open CoreDB ``db`` and a material id.  Readers
read the live tree; writers run inside the caller's transaction.
"""
from __future__ import annotations

import logging
from typing import Optional

from foamflow.services.results_api.types import store_text

from . import rules

# Coefficient keys each density specification writes, relative to <material>/density
# (material_dialog._accept).  'polynomial' and 'C' are lists; the rest are numbers.
DENSITY_COEFFS = {
    'constant': {'constant': 'constant'},
    'perfectGas': {},
    'polynomial': {'polynomial': 'polynomial'},
    'rPolynomial': {'C': 'rPolynomial/C'},
    'incompressiblePerfectGas': {},
    'PengRobinsonGas': {'constant': 'constant'},
    'boussinesq': {'rho0': 'boussinesq/rho0', 'T0': 'boussinesq/T0', 'beta': 'boussinesq/beta'},
    'perfectFluid': {'rho0': 'perfectFluid/rho0', 'T': 'perfectFluid/T', 'beta': 'perfectFluid/beta'},
}
LIST_COEFFS = ('polynomial', 'C')
THERMO_PROPERTIES_VALUES = ('', 'liquid')


def xpath(mid) -> str:
    from foamflow.coredb.material_db import MaterialDB
    return MaterialDB.getXPath(mid)


def material_exists(db, mid) -> bool:
    try:
        return bool(db.exists(xpath(mid)))
    except Exception:
        return False


def _kind(db, mid):
    from foamflow.base.material.material import MaterialType, Phase
    x = xpath(mid)
    return MaterialType(db.getValue(x + '/type')), Phase(db.getValue(x + '/phase'))


def _optional(db, path: str, default: str = '') -> str:
    try:
        if not db.exists(path):
            return default
        value = db.getValue(path)
    except LookupError:
        return default
    return default if value is None else value


# --------------------------------------------------------------------- density
def offered_density_specs(db, mid) -> tuple:
    """What the dialog's combo lists (``_setupDensitySpec``): a specie keeps
    its own specification only; otherwise MaterialDB.availableDensitySpec."""
    from foamflow.base.material.material import DensitySpecification, MaterialType
    from foamflow.coredb.material_db import MaterialDB
    mtype, phase = _kind(db, mid)
    if mtype == MaterialType.SPECIE:
        return (DensitySpecification(db.getValue(xpath(mid) + '/density/specification')).value,)
    return tuple(s.value for s in MaterialDB.availableDensitySpec(mtype, phase))


def read_density(db, mid) -> dict:
    """The persisted density: the specification and that specification's leaves."""
    x = xpath(mid) + '/density'
    spec = db.getValue(x + '/specification')
    out = {'specification': spec}
    for key, rel in DENSITY_COEFFS.get(spec, {}).items():
        out[key] = _optional(db, f'{x}/{rel}', None)
    return out


def _coeff_text(key: str, value) -> str:
    if key in LIST_COEFFS and isinstance(value, (list, tuple)):
        return ' '.join(store_text(v) for v in value)
    return store_text(value)


def thermos_admitted(db, mid, density_spec: str) -> Optional[str]:
    """``thermos_dialog.thermosAdmitted`` without the message box: None when the
    (density, specific heat, transport) triple is in the vocabulary of the
    table the case is written under, else the reason."""
    from foamflow.base.material.database import materialsBase
    from foamflow.base.material.material import (DensitySpecification, MaterialType,
                                                 SpecificHeatSpecification, TransportSpecification)
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.openfoam.constant.thermophysical_properties import (premixedEmittedSpecifications,
                                                                       premixedSelectorThermoType)
    mtype, phase = _kind(db, mid)
    if mtype == MaterialType.SPECIE:
        return None
    x = xpath(mid)
    density = DensitySpecification(density_spec)
    if ModelsDB.isEnergyModelOn():
        specificHeat = SpecificHeatSpecification(db.getValue(x + '/specificHeat/specification'))
    else:
        specificHeat = SpecificHeatSpecification.CONSTANT
    transport = TransportSpecification(db.getValue(x + '/transport/specification'))
    thermoType = premixedSelectorThermoType(phase)
    if thermoType is None:
        if materialsBase.validateThermos(mtype, phase, density, specificHeat, transport):
            return None
        return ('the combination of density, specific heat and transport specifications is not '
                'one OpenFOAM v13 provides (choose one from the thermophysical models list)')
    density2, transport2 = premixedEmittedSpecifications(phase, density, transport)
    if materialsBase.validateThermos(mtype, phase, density2, specificHeat, transport2, thermoType):
        return None
    reasons = materialsBase.describeUnsupportedSpecifications(thermoType, mtype, density2, specificHeat,
                                                              transport2)
    return f'premixed combustion writes this material under {thermoType}: ' + ' '.join(reasons)


def density_problems(db, mid, value) -> list:
    """Every refusal of ``value`` for ``material.densitySpec`` on ``mid``, as
    ``[{path, code, message}]`` (empty = valid).  Pure: reads only."""
    if not isinstance(value, dict):
        return [{'path': 'value', 'code': 'type',
                 'message': 'expected a dict {"specification": ..., <coefficients>}'}]
    spec = value.get('specification')
    if spec not in DENSITY_COEFFS:
        return [{'path': 'value.specification', 'code': 'enum',
                 'message': f'unknown density specification {spec!r}; one of {sorted(DENSITY_COEFFS)}'}]
    errors = []
    offered = offered_density_specs(db, mid)
    if spec not in offered:
        errors.append({'path': 'value.specification', 'code': 'not_offered',
                       'message': f'{spec!r} is not offered for this material in this case; offered: '
                                  f'{list(offered)}'})
    keys = DENSITY_COEFFS[spec]
    for k in value:
        if k != 'specification' and k not in keys:
            errors.append({'path': f'value.{k}', 'code': 'unknown_key',
                           'message': f'{k!r} is not a coefficient of {spec!r} (expected {sorted(keys)})'})
    x = xpath(mid) + '/density'
    for k, rel in keys.items():
        if k not in value:
            continue
        text = _coeff_text(k, value[k])
        if k in LIST_COEFFS:
            try:
                nums = [float(n) for n in text.split()]
            except ValueError:
                errors.append({'path': f'value.{k}', 'code': 'not_a_number',
                               'message': f'{k}: every coefficient must be a number ({text!r})'})
                continue
            if not nums and k == 'polynomial':
                errors.append({'path': f'value.{k}', 'code': 'polynomial_required',
                               'message': 'Edit Density Polynomial.'})
        else:
            try:
                float(text)
            except ValueError:
                errors.append({'path': f'value.{k}', 'code': 'not_a_number',
                               'message': f'{k}: not a number ({text!r})'})
                continue
        if db.exists(f'{x}/{rel}'):
            try:
                db.validate(f'{x}/{rel}', text)
            except Exception as exc:          # ValueException / ValueError from the schema facet
                errors.append({'path': f'value.{k}', 'code': 'store_refused',
                               'message': f'{k}: {_store_message(exc)}'})
        elif '/' in rel and not db.exists(f'{x}/{rel.split("/")[0]}') and rel.split('/')[0] != 'rPolynomial':
            errors.append({'path': f'value.{k}', 'code': 'store_missing_block',
                           'message': f'this material has no {rel.split("/")[0]} block to write {k} into'})
    if errors:
        return errors
    # P1 (zero polynomial), and the dialog's "Edit Density Polynomial." for an empty stored one.
    if spec == 'polynomial':
        text = _coeff_text('polynomial', value['polynomial']) if 'polynomial' in value \
            else _optional(db, x + '/polynomial')
        if not text:
            errors.append({'path': 'value.polynomial', 'code': 'polynomial_required',
                           'message': 'Edit Density Polynomial.'})
        elif rules.zero_polynomial(text):
            errors.append({'path': 'value.polynomial', 'code': rules.P1_CODE,
                           'message': 'Polynomial density needs its coefficients; all zero makes the '
                                      'density zero. Edit Density Polynomial.'})
    elif spec == 'rPolynomial':
        text = _coeff_text('C', value['C']).strip() if 'C' in value else ''
        if not text:
            text = _optional(db, x + '/rPolynomial/C')
        if rules.zero_polynomial(text):
            errors.append({'path': 'value.C', 'code': rules.P1_CODE,
                           'message': 'rPolynomial density needs its five coefficients C; all zero makes '
                                      'the density infinite. Enter C.'})
    else:
        for k, rel in keys.items():
            if k not in value and not db.exists(f'{x}/{rel}'):
                errors.append({'path': f'value.{k}', 'code': 'coefficient_required',
                               'message': f'{spec} needs {k}; this material has none stored'})
    if errors:
        return errors
    reason = thermos_admitted(db, mid, spec)
    if reason:
        errors.append({'path': 'value.specification', 'code': 'thermo_not_admitted', 'message': reason})
    return errors


def write_density(db, mid, value: dict) -> None:
    """S-COPY of material_dialog._accept's density branch.  A coefficient the
    caller omits keeps its stored value (the dialog writes the widget, which
    shows the stored value)."""
    x = xpath(mid) + '/density'
    spec = value['specification']
    db.setValue(x + '/specification', spec, 'Density Specification')
    if spec in ('constant', 'PengRobinsonGas'):
        if 'constant' in value:
            db.setValue(x + '/constant', _coeff_text('constant', value['constant']), 'Density Value')
    elif spec == 'polynomial':
        if 'polynomial' in value:
            db.setValue(x + '/polynomial', _coeff_text('polynomial', value['polynomial']),
                        'Density Polynomial')
    elif spec == 'rPolynomial':
        text = _coeff_text('C', value['C']) if 'C' in value else ''
        if text.strip():
            if not db.exists(x + '/rPolynomial'):
                db.addElementFromString(x, '<rPolynomial xmlns="https://foamflow.org"><C/></rPolynomial>')
            db.setValue(x + '/rPolynomial/C', text, 'rPolynomial Density Coefficients')
    elif spec in ('boussinesq', 'perfectFluid'):
        for k, rel in DENSITY_COEFFS[spec].items():
            if k in value:
                db.setValue(f'{x}/{rel}', _coeff_text(k, value[k]), k)


def clear_density_entry(db, material_xpath: str, entry: str) -> None:
    """Remove the stored density coefficient element ``entry`` (e.g. ``rPolynomial``)
    of the material at ``material_xpath``, inside the caller's transaction.  The
    material dialog clears a C the user emptied through here (FA-A03-5), so it
    adds no Setup-field CoreDB write of its own (G-API-3)."""
    path = f'{material_xpath}/density/{entry}'
    if db.exists(path):
        db.removeElement(path)


# --------------------------------------------------------------------- thermoType/properties
def thermo_properties_offered(db, mid) -> tuple:
    """(offered, reason): the row is shown, and saved, only for a non-solid
    material with energy on (material_dialog: setRowVisible + the save guard)."""
    from foamflow.base.material.material import Phase
    from foamflow.coredb.models_db import ModelsDB
    _mtype, phase = _kind(db, mid)
    if phase == Phase.SOLID:
        return False, 'a solid material has no thermoType properties'
    if not ModelsDB.isEnergyModelOn():
        return False, 'thermoType properties are offered only with the energy model on'
    return True, ''


def read_thermo_properties(db, mid) -> str:
    return _optional(db, xpath(mid) + '/thermoType/properties', '') or ''


def thermo_properties_problems(db, mid, value) -> list:
    if not isinstance(value, str) or value not in THERMO_PROPERTIES_VALUES:
        return [{'path': 'value', 'code': 'enum',
                 'message': f'expected one of {list(THERMO_PROPERTIES_VALUES)}, got {value!r}'}]
    return []


def write_thermo_properties(db, mid, value: str) -> None:
    """S-COPY of material_dialog._accept's thermoType/properties store."""
    x = xpath(mid)
    if value:
        if not db.exists(x + '/thermoType'):
            db.addElementFromString(x, '<thermoType xmlns="https://foamflow.org"/>')
        if not db.exists(x + '/thermoType/properties'):
            db.addElementFromString(x + '/thermoType', '<properties xmlns="https://foamflow.org"/>')
        db.setValue(x + '/thermoType/properties', value)
    elif db.exists(x + '/thermoType/properties'):
        db.removeElement(x + '/thermoType/properties')


def _store_message(exc) -> str:
    try:
        from foamflow.coredb import coredb, libdb
        if isinstance(exc, (coredb.ValueException, libdb.DocumentInvalid)):
            return libdb.validationErrorToMessage(exc)
    except Exception:  # noqa: BLE001 -- fall back to str(exc)
        logging.getLogger(__name__).debug('store message formatting failed', exc_info=True)
    return str(exc)


__all__ = ['DENSITY_COEFFS', 'THERMO_PROPERTIES_VALUES', 'density_problems', 'material_exists',
           'offered_density_specs', 'read_density', 'read_thermo_properties', 'thermo_properties_offered',
           'thermo_properties_problems', 'thermos_admitted', 'write_density', 'write_thermo_properties']


# --------------------------------------------------------------------------- thermoType selectors
# P-SET-5. ``thermoType/type`` and ``/energy`` are optional; absent, the writer
# derives them from the case (thermophysical_properties._constructFluid). The
# material dialog stores them only when the user chose a value or the leaf was
# already stored; these two helpers are the store side of that rule, so the
# dialog adds no CoreDB access of its own (G-API-3 baseline).
THERMO_TYPE_LEAVES = ('type', 'energy')


def thermo_type_stored(material_xpath: str) -> dict:
    """Which of ``thermoType`` and its ``type`` / ``energy`` leaves are stored."""
    from foamflow.coredb import coredb
    db = coredb.CoreDB()
    base = material_xpath + '/thermoType'
    return {'element': db.exists(base), **{leaf: db.exists(base + '/' + leaf) for leaf in THERMO_TYPE_LEAVES}}


def drop_unchosen_thermo_type(material_xpath: str, leaves, drop_empty_element: bool) -> None:
    """Remove the selector ``leaves`` a save stored as a guess, in one
    transaction; drop ``thermoType`` too when it was absent before and is now
    empty."""
    from foamflow.coredb import coredb
    base = material_xpath + '/thermoType'
    with coredb.CoreDB() as db:
        for leaf in leaves:
            if leaf in THERMO_TYPE_LEAVES and db.exists(base + '/' + leaf):
                db.removeElement(base + '/' + leaf)
        if drop_empty_element and db.exists(base) and len(db.getElement(base)) == 0:
            db.removeElement(base)


def derived_thermo_type(mid) -> dict:
    """What the case writer emits for ``thermoType`` ``type`` / ``energy`` of
    material ``mid`` in the current case state ({leaf: value}; a leaf the
    writer could not be asked about is left out).  For a region's own material
    this is the generated dictionary itself (ThermophysicalProperties(rname));
    otherwise the writer's fluid constructor for that material.  Pure: reads
    only.  The material dialog shows it, labelled as derived, while the leaf
    is not stored (P-SET-5)."""
    from foamflow.coredb import coredb
    from foamflow.coredb.region_db import RegionDB
    from foamflow.openfoam.constant import thermophysical_properties as tp
    db = coredb.CoreDB()
    thermo = None
    try:
        for rname in db.getRegions():
            if str(RegionDB.getMaterial(rname)) == str(mid):
                thermo = tp.ThermophysicalProperties(rname).build().asDict().get('thermoType')
                break
        else:
            regions = db.getRegions()
            thermo = tp._constructFluid(regions[0] if regions else '', str(mid)).get('thermoType')
    except Exception:  # noqa: BLE001 -- a state the writer refuses: nothing derived
        thermo = None
    if not isinstance(thermo, dict):
        return {}
    return {leaf: thermo[leaf] for leaf in THERMO_TYPE_LEAVES if isinstance(thermo.get(leaf), str)}


__all__ = __all__ + ['THERMO_TYPE_LEAVES', 'derived_thermo_type', 'drop_unchosen_thermo_type',
                     'thermo_type_stored']
