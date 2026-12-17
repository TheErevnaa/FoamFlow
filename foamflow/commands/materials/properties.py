# -*- coding: utf-8 -*-
"""The Material dialog's OK (S3-1 part b):
``foamflow/view/setup/materials/material_dialog.py`` (a material card's Edit)
with the groups and sub-dialogs it hosts (thermo_extras_widget.py,
tabulated_properties_widget.py, solid_tables_widget.py, phase_change_widget.py;
the polynomial, JANAF and viscosity-law dialogs and the Thermos chooser).

* ``materials.material.get`` -- the settings as the dialog shows them when it
  opens (a plain dict), plus read-only ``mid``, ``type``, ``phase``,
  ``derived_thermo_type``;
* ``materials.material.set`` -- one OK in one command transaction, after the
  dialog's checks in its order (relaxation time, structural E / nu, all-zero
  Polynomial and rPolynomial density, a taken name, a selection the case
  cannot write, an incomplete Table set). A refusal is ``validation_failed``
  with reason ``refused`` (or ``thermos_not_admitted``) and the message the
  window shows; the error's code says which title the window shows it under
  (``configuration`` -> "Model Change Failed", any other -> "Input Error").
  Nothing is kept.

The rule is the former write block of ``MaterialDialog._accept`` and of the
hosted groups' ``store`` methods, carried here in their order (the order the
store's elements are created in is part of the saved document).
"""
from __future__ import annotations

from ..errors import FieldError, ValidationFailed
from ..operations import Operation, Param
from .cards import FAMILY, REFUSED
from .material import NOT_ADMITTED, _target

DIALOG = 'foamflow.view.setup.materials.material_dialog.MaterialDialog'
NS = 'xmlns="https://foamflow.org"'
CONFIGURATION = 'configuration'          # a ConfigurationException: the window titles it "Model Change Failed"
THERMO_TYPES = ('heRhoThermo', 'hePsiThermo')
ENERGY_FORMS = ('sensibleEnthalpy', 'sensibleInternalEnergy', 'absoluteEnthalpy', 'absoluteInternalEnergy')
THERMO_PROPERTIES = ('', 'liquid')
PHASE_TURBULENCE = ('', 'kEpsilon', 'kOmegaSST', 'Smagorinsky', 'kEqn')
EDIT_KEYS = ('density_polynomial', 'specific_heat_polynomial', 'janaf', 'viscosity_polynomial', 'viscosity_model',
             'thermal_conductivity_polynomial')
FUNCTION1_KEYS = ('saturation_pressure', 'enthalpy_of_vaporization', 'droplet_surface_tension')
GROUP_KEYS = ('tabulated', 'thermo_extras', 'solid_tables', 'phase_change')
READ_ONLY = ('mid', 'type', 'phase', 'derived_thermo_type')
JANAF_FIELDS = ('lowTemperature', 'commonTemperature', 'highTemperature', 'lowCoefficients', 'highCoefficients')
# the viscosity law's fields, in the order the window wrote them (material_schema dataclasses)
VISCOSITY_FIELDS = {
    'cross': ('zeroShearViscosity', 'infiniteShearViscosity', 'naturalTime', 'powerLawIndex'),
    'herschelBulkley': ('zeroShearViscosity', 'yieldStressThreshold', 'consistencyIndex', 'powerLawIndex'),
    'carreau': ('zeroShearViscosity', 'infiniteShearViscosity', 'relaxationTime', 'powerLawIndex',
                'linearityDeviation'),
    'nonNewtonianPowerLaw': ('maximumViscosity', 'minimumViscosity', 'consistencyIndex', 'powerLawIndex'),
    'casson': ('m', 'tau0', 'minimumViscosity', 'maximumViscosity'),
    'strainRateFunction': ('function',),
}

# The texts the window shows (it passes its translations in ``labels``).
LABELS = (
    'Name', 'Density Specification', 'Density Value', 'Density Polynomial', 'Edit Density Polynomial.',
    'Reference Density', 'Reference Temperature', 'Thermal Expansion Coefficient',
    'Compressibility must be greater than 0.', 'Compressibility', 'rPolynomial Density Coefficients',
    'Specific Heat Specification', 'Specific Heat Value', 'Specific Heat Polynomial',
    'Edit Specific Heat Polynomial.', 'Transport Specification', 'Viscosity Value', 'Sutherland Coefficient',
    'Sutherland Temperature', 'Viscosity Polynomial', 'Edit Viscosity Polynomial.', 'Thermal Conductivity Value',
    'Prandtl Number', 'Thermal Conductivity Polynomial', 'Edit Thermal Conductivity Polynomial.',
    'Molecular Weight', 'Elements', 'Chemical Formula', 'Critical Temperature', 'Critical Pressure',
    'Critical Specific Volume', 'Triple Point Temperature', 'Triple Point Pressure', 'Standard State Enthalpy',
    'Reference Enthalpy', 'Reference Internal Energy', 'Acentric Factor', 'Boiling Temperature',
    'Material name "{0}" is already exists.',
    'rPolynomial density needs its five coefficients C; all zero makes the density infinite. Enter C.',
    'Polynomial density needs its coefficients; all zero makes the density zero. Edit Density Polynomial.',
    'The structural solver needs %s. Enter it.', "Young's Modulus E", "Poisson's Ratio nu",
    'The relaxation time lambda must be greater than 0: the viscoelastic stress model divides by it. Enter lambda.',
    'Density, specific heat and transport are set to Table. ', 'specific heat Cv', 'thermal conductivity',
    '{0}: "{1}" is not a number', 'Solid-liquid phase change: ',
)


class _Refused(Exception):
    """A refusal raised inside the write (the window's InputRefused)."""


def _refused(field, message, code='refused', cause=None, reason=REFUSED):
    from .vocabulary import refusal; return refusal(field, code, message, cause=cause, reason=reason)  # noqa: E702


# ------------------------------------------------------------------ the hosted groups' tables
# thermo_extras_widget.ROWS (checked against the view by the S3 tests):
# (key, kind, phases, items, needs energy, non-mixture only, at the material)
_FLUID = ('liquid', 'gas')
EXTRA_ROWS = (
    ('dpdt', 'switch', ('gas', 'liquid'), (), True, False, False), ('pressureWorkAlphaLimit', 'text', ('gas', 'liquid', 'solid'), (), True, False, False),
    ('solidModel', 'combo', ('solid',), ('heSolidThermo', 'constSolidThermo', 'constAnisoSolidThermo'),
     False, False, False),
    ('Kappa', 'text', ('solid',), (), False, False, False),
    ('rhoType', 'combo', ('solid',), ('uniform', 'zonal', 'file'), False, False, False),
    ('rhoZones', 'text', ('solid',), (), False, False, False),
    ('CvType', 'combo', ('solid',), ('uniform', 'zonal', 'file'), False, False, False),
    ('CvZones', 'text', ('solid',), (), False, False, False),
    ('kappaType', 'combo', ('solid',), ('uniform', 'zonal', 'file'), False, False, False),
    ('kappaZones', 'text', ('solid',), (), False, False, False),
    ('liquidOverrides', 'text', ('liquid',), (), False, False, False),
    ('solidPropertiesClass', 'combo', ('solid',), None, False, False, False),
    ('solidTransport', 'combo', ('solid',), None, False, False, False),
    ('solidTransportCoeffs', 'text', ('solid',), (), False, False, False),
    ('solidThermoModel', 'combo', ('solid',), None, False, False, False),
    ('solidThermoCoeffs', 'text', ('solid',), (), False, False, False),
    ('eosVariant', 'combo', ('liquid', 'gas'), None, False, True, False),
    ('eosCoeffs', 'text', ('liquid', 'gas'), (), False, True, False),
    ('tabRho', 'text', _FLUID, (), False, True, False),
    ('tabCp', 'text', _FLUID, (), False, True, False),
    ('tabMu', 'text', _FLUID, (), False, True, False),
    ('tabKappa', 'text', _FLUID, (), False, True, False),
    ('fluidThermoModel', 'combo', _FLUID, None, False, True, False),
    ('fluidThermoCoeffs', 'text', _FLUID, (), False, True, False),
    ('constKappa', 'text', _FLUID, (), False, True, False),
    ('transportModel', 'combo', _FLUID, None, False, True, False),
    ('transportCoeffs', 'text', _FLUID, (), False, True, False),
    ('standardStateEntropy', 'text', ('gas', 'liquid', 'solid'), (), False, False, True),
)
SOLID_VARIANT_ROWS = ('solidTransport', 'solidTransportCoeffs', 'solidThermoModel', 'solidThermoCoeffs')


def extra_rows() -> list:
    """EXTRA_ROWS with the combo items the view builds from material_extras."""
    from foamflow.openfoam.constant import material_extras as mx
    items = {'solidModel': tuple(mx.SOLID_MODELS), 'rhoType': tuple(mx.PROPERTY_TYPES),
             'CvType': tuple(mx.PROPERTY_TYPES), 'kappaType': tuple(mx.PROPERTY_TYPES),
             'solidPropertiesClass': ('typed coefficients',) + tuple(mx.BUILTIN_SOLID_CLASSES),
             'solidTransport': ('default',) + tuple(mx.SOLID_TRANSPORT_VARIANTS),
             'solidThermoModel': ('default',) + tuple(mx.SOLID_THERMO_VARIANTS),
             'eosVariant': ('default',) + tuple(mx.EOS_VARIANTS),
             'fluidThermoModel': ('default',) + tuple(mx.POWER_THERMO_VARIANTS),
             'transportModel': ('default',) + tuple(mx.TRANSPORT_VARIANTS)}
    return [(k, kind, phases, items.get(k, its or ()), energy, nonmix, at)
            for k, kind, phases, its, energy, nonmix, at in EXTRA_ROWS]


def _extras_shown(phase, type_, energy) -> list:
    return [r for r in extra_rows() if phase in r[2] and not (r[4] and not energy)
            and not (r[5] and type_ != 'nonmixture')]


def write_extras(db, xpath, values):
    """The Additional Thermo Options rows (thermo_extras_widget's ``store``):
    ``values`` [(key, at the material, text)] in row order; a blank text
    removes the leaf. Inside the caller's transaction."""
    for key, at_material, value in values:
        xp = f'{xpath}/{key}' if at_material else f'{xpath}/thermoType/{key}'
        if value:
            parent = xpath if at_material else xpath + '/thermoType'
            if not db.exists(parent):
                db.addElementFromString(xpath, f'<thermoType {NS}/>')
            if not db.exists(xp):
                db.addElementFromString(parent, f'<{key} {NS}/>')
            db.setValue(xp, value)
        elif db.exists(xp):
            db.removeElement(xp)


def _extra_xpath(xpath, row):
    return f'{xpath}/{row[0]}' if row[6] else f'{xpath}/thermoType/{row[0]}'


# ------------------------------------------------------------------ what the dialog shows
def _ctx(target) -> dict:
    from foamflow.coredb.general_db import GeneralDB
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
    phase, type_ = target['phase'], target['type']
    energy = ModelsDB.isEnergyModelOn()
    multiphase = ModelsDB.anyMultiphaseRegion()
    turbulence = TurbulenceModelsDB.getModel()
    stress = phase != 'solid' and (multiphase or turbulence in (TurbulenceModel.LAMINAR, TurbulenceModel.INVISCID))
    return {'phase': phase, 'type': type_, 'energy': energy, 'multiphase': multiphase,
            'compressible': GeneralDB.isCompressible(), 'laminar': turbulence == TurbulenceModel.LAMINAR,
            'stress': stress, 'mechanical': phase == 'solid',
            'tabulated': type_ == 'nonmixture' and phase != 'solid' and energy,
            'solid_tables': phase == 'solid' and energy}


def origin_snapshot(db, xpath):
    """The material's values with numbers normalised and libraryOrigin left out
    (the dialog's ``_originSnapshot``): equal before and after the OK means
    nothing was changed."""
    from lxml import etree
    try:
        root = etree.fromstring(etree.tostring(db.getElement(xpath)))
    except Exception:  # noqa: BLE001
        return None
    for el in list(root):
        if etree.QName(el).localname == 'libraryOrigin':
            root.remove(el)
    out, seen = {}, {}
    for el in root.iter():
        names = [etree.QName(e).localname for e in reversed(list(el.iterancestors()))] + [etree.QName(el).localname]
        key = '/'.join(names)
        seen[key] = seen.get(key, 0) + 1
        text = (el.text or '').strip()
        if text:
            try:
                text = ' '.join(repr(float(t)) for t in text.split())
            except ValueError:
                pass
            out[f'{key}#{seen[key]}'] = text
    return out


def _shown(db, target) -> dict:
    """What the dialog's ``_load`` shows (with the P-SET-5 thermoType rule:
    a selector leaf not stored shows as '', the writer derives it)."""
    from lxml import etree
    from foamflow.base.material import solid_tables, tabulated
    from foamflow.coredb import material_phase_change as MPC
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.stress_model_db import StressModelDB
    c = _ctx(target)
    x, mid, phase = target['xpath'], target['mid'], target['phase']

    def opt(sub, default=''):
        try:
            return db.getValue(x + sub)
        except LookupError:
            return default

    s = {'name': MaterialDB.getName(mid), 'openfoam_name': db.getValue(x + '/openfoamName')
         if db.exists(x + '/openfoamName') else ''}
    s['density'] = (opt('/density/specification', 'constant') or 'constant') if c['energy'] else 'constant'
    s['density_constant'] = opt('/density/constant')
    s['rpolynomial_c'] = opt('/density/rPolynomial/C')
    if phase == 'gas':
        s.update(boussinesq_rho0=opt('/density/boussinesq/rho0', '1'), boussinesq_T0=opt('/density/boussinesq/T0', '300'),
                 boussinesq_beta=opt('/density/boussinesq/beta', '3e-3'))
    elif phase == 'liquid':
        s.update(perfect_fluid_rho0=opt('/density/perfectFluid/rho0', '0'),
                 perfect_fluid_T=opt('/density/perfectFluid/T', '300'),
                 perfect_fluid_beta=opt('/density/perfectFluid/beta', '0'))
    s['specific_heat'] = (opt('/specificHeat/specification', 'constant') or 'constant') if c['energy'] else 'constant'
    s['specific_heat_constant'] = opt('/specificHeat/constant')
    s['transport'] = (opt('/transport/specification', 'constant') or 'constant') \
        if c['energy'] or (c['laminar'] and phase != 'solid') else 'constant'
    if phase != 'solid':
        s['viscosity'] = opt('/transport/viscosity')
    s['thermal_conductivity'] = opt('/transport/thermalConductivity')
    s['prandtl_number'] = opt('/transport/prandtlNumber')
    if target['type'] == 'specie':
        s['elements'] = opt('/elements')
    if phase == 'gas':
        s['sutherland_coefficient'] = opt('/transport/sutherland/coefficient')
        s['sutherland_temperature'] = opt('/transport/sutherland/temperature')
    s['molecular_weight'] = opt('/molecularWeight')
    s['chemical_formula'] = opt('/chemicalFormula')
    s.update({k: None for k in EDIT_KEYS})
    if phase != 'solid':
        for key, sub in (('critical_temperature', 'criticalTemperature'), ('critical_pressure', 'criticalPressure'),
                         ('critical_specific_volume', 'criticalSpecificVolume'),
                         ('triple_temperature', 'tripleTemperature'), ('triple_pressure', 'triplePressure'),
                         ('standard_state_enthalpy', 'standardStateEnthalpy'),
                         ('reference_temperature', 'referenceTemperature'), ('hs_ref', 'hsRef'), ('es_ref', 'esRef'),
                         ('acentric_factor', 'acentricFactor')):
            s[key] = opt('/' + sub)
        s['thermo_type'] = db.getValue(x + '/thermoType/type') if db.exists(x + '/thermoType/type') else ''
        s['energy'] = db.getValue(x + '/thermoType/energy') if db.exists(x + '/thermoType/energy') else ''
        stored = opt('/thermoType/properties', None)
        s['thermo_properties'] = stored if stored in THERMO_PROPERTIES else ''
    if phase == 'liquid':
        s['normal_boiling_temperature'] = opt('/normalBoilingTemperature')
        for key, leaf in zip(FUNCTION1_KEYS, ('saturationPressure', 'enthalpyOfVaporization',
                                              'dropletSurfaceTension')):
            s[key] = _function1_text(db, x, leaf) if db.exists(x + '/' + leaf) else None
    if c['stress']:
        coeffs = StressModelDB.getViscoelasticCoeffs(mid)
        extra = StressModelDB.getExtraViscoelastic(mid)
        thix = StressModelDB.getThixotropicExtras(mid)
        model = StressModelDB.getModel(mid)
        s.update(stress_model=model if _stress_registry().get(model) else 'Stokes',
                 nuM=str(coeffs.get('nuM', '0')), **{'lambda': str(coeffs.get('lambda', '0'))},
                 alphaG=str(coeffs.get('alphaG', '0.1')), epsilon=extra['epsilon'], modes=extra['modes'],
                 residual_alpha=thix.get('residualAlpha', ''), sigmay=thix.get('sigmay', ''))
        turbulence = StressModelDB.getPhaseTurbulence(mid)
        s['phase_turbulence'] = turbulence if turbulence in PHASE_TURBULENCE else ''
        _follow_transport(s)
    if c['mechanical']:
        s.update(_mechanical_shown(db, x))
    if c['tabulated']:
        data = tabulated.load(db, x)
        all_table = s['density'] == s['specific_heat'] == s['transport'] == 'table'
        s['tabulated'] = {'enabled': data.enabled or all_table, 'hf': data.hf, 'sf': data.sf,
                          'tables': {k: {'pLow': t.pLow, 'pHigh': t.pHigh, 'TLow': t.TLow, 'THigh': t.THigh,
                                         'values': [list(r) for r in t.values]} for k, t in data.tables.items()}}
    extras = {}
    for row in _extras_shown(phase, target['type'], c['energy']):
        xp = _extra_xpath(x, row)
        try:
            stored = (db.getValue(xp) or '').strip() if db.exists(xp) else ''
        except (LookupError, TypeError, ValueError):
            stored = ''
        if row[1] == 'switch':
            extras[row[0]] = 'false' if stored.lower() in ('false', 'no', 'off', '0') else ''
        elif row[1] == 'combo':
            extras[row[0]] = stored if stored in row[3][1:] else ''
        else:
            extras[row[0]] = ' '.join(stored.split())
    if extras:
        s['thermo_extras'] = extras
    if c['solid_tables']:
        s['solid_tables'] = {'cv': solid_tables.formatRows(solid_tables.readRows(db, x + solid_tables.CV_TABLE)),
                             'kappa': solid_tables.formatRows(solid_tables.readRows(db, x + solid_tables.KAPPA_TABLE))}
    sl = MPC.readSolidLiquid(db, mid)
    if (target['type'] == 'nonmixture' and phase == 'liquid') or sl is not None:
        s['phase_change'] = {k: '' if (v := getattr(sl, k) if sl else None) is None else f'{v:.9g}'
                             for k in ('Tsolidus', 'Tliquidus', 'latentHeatFusion')}
    return s


def _follow_transport(s):
    """FA-RL1-18 (the dialog's ``_syncGnFromTransport``): a non-Newtonian law
    shows the Stokes stress model as Generalised Newtonian."""
    from foamflow.base.material.material import TransportSpecification
    from foamflow.coredb.material_db import MaterialDB
    if s['stress_model'] == 'Stokes' and MaterialDB.isNonNewtonianSpecification(TransportSpecification(s['transport'])):
        s['stress_model'] = 'generalisedNewtonian'


def _function1_text(db, xpath, leaf) -> str:
    """A Function1 row as the dialog holds it (loaded into its Function1 object and
    written back from it), as element XML."""
    from lxml import etree
    if leaf == 'saturationPressure':
        from foamflow.base.saturation_function1 import SaturationPressureFunction1 as cls
    else:
        from foamflow.base.base import Function1Scalar as cls
    return etree.tostring(cls.fromElement(db.getElement(xpath + '/' + leaf)).toElement(leaf), encoding='unicode')


def _stress_registry():
    from foamflow.openfoam.v13.stress_model_registry import StressModelRegistry
    return StressModelRegistry.instance()


def _derived_thermo_type(mid) -> dict:
    try:
        from foamflow.services.setup_api import materials as setup_materials
        return dict(setup_materials.derived_thermo_type(mid))
    except Exception:  # noqa: BLE001 - as the window: nothing shown as derived
        return {}


def get(mid) -> dict:
    from foamflow.coredb import coredb
    target = _target(mid)
    out = _shown(coredb.CoreDB(), target)
    out.update(mid=target['mid'], type=target['type'], phase=target['phase'])
    if target['phase'] != 'solid':
        out['derived_thermo_type'] = _derived_thermo_type(target['mid'])
    return out


# ------------------------------------------------------------------ checks
def _choices(target, shown, c) -> dict:
    from foamflow.base.material.material import MaterialType, Phase
    from foamflow.coredb.material_db import MaterialDB
    mtype, phase = MaterialType(target['type']), Phase(target['phase'])
    specie = target['type'] == 'specie'
    out = {'density': [shown['density']] if specie else [s.value for s in MaterialDB.availableDensitySpec(mtype, phase)],
           'specific_heat': [shown['specific_heat']] if specie or not c['energy']
           else [s.value for s in MaterialDB.availableSpecificHeatSpecs(mtype, phase)],
           'transport': [shown['transport']] if specie
           else [s.value for s in MaterialDB.availableTransportSpecs(mtype, phase)]}
    if target['phase'] != 'solid':
        out.update(thermo_type=('',) + THERMO_TYPES, energy=('',) + ENERGY_FORMS, thermo_properties=THERMO_PROPERTIES)
    if c['stress']:
        out.update(stress_model=[e.key for e in _stress_registry().all()], phase_turbulence=PHASE_TURBULENCE)
    return out


def _numbers_zero(text) -> bool:
    """The dialog's ``_rPolynomialCIsZero``: all zero; a malformed text is not zero."""
    try:
        coeffs = [float(n) for n in str(text or '').split()]
    except ValueError:
        return False
    return not any(coeffs)


def _admitted(type_, phase, density, specific, transport) -> tuple:
    """The window's ``thermosAdmitted`` without its message box: (admitted, the
    premixed message or '')."""
    from foamflow.base.material.database import materialsBase
    from foamflow.base.material.material import (
        DensitySpecification, MaterialType, Phase, SpecificHeatSpecification, TransportSpecification)
    from foamflow.openfoam.constant.thermophysical_properties import (
        premixedEmittedSpecifications, premixedSelectorThermoType)
    mtype, phase = MaterialType(type_), Phase(phase)
    density, specific = DensitySpecification(density), SpecificHeatSpecification(specific)
    transport = TransportSpecification(transport)
    thermo = premixedSelectorThermoType(phase)
    if thermo is None:
        return bool(materialsBase.validateThermos(mtype, phase, density, specific, transport)), ''
    density, transport = premixedEmittedSpecifications(phase, density, transport)
    if materialsBase.validateThermos(mtype, phase, density, specific, transport, thermo):
        return True, ''
    reasons = materialsBase.describeUnsupportedSpecifications(thermo, mtype, density, specific, transport)
    return False, ('Premixed combustion (XiFluid) writes this material under '
                   f'{thermo}, and the selection is not one it can hold. ' + ' '.join(reasons)
                   + ' Choose a compatible combination from the list that follows.')


def _tabulated_data(value):
    from foamflow.base.material import tabulated
    tables = {}
    for key, t in (value.get('tables') or {}).items():
        tables[key] = tabulated.Table2D(float(t['pLow']), float(t['pHigh']), float(t['TLow']), float(t['THigh']),
                                        [[str(v) for v in row] for row in t['values']])
    return tabulated.TabulatedThermo(enabled=bool(value.get('enabled')), hf=str(value.get('hf', '')).strip() or '0',
                                     sf=str(value.get('sf', '')).strip() or '0', tables=tables)


def _structural() -> bool:
    from foamflow.openfoam import solver
    try:
        return bool(solver.is_structural_solid())
    except Exception:  # noqa: BLE001 - as the window
        return False


def _type_errors(settings, shown) -> list:
    errors = []
    for k, v in settings.items():
        if k not in shown:
            errors.append(FieldError(f'settings.{k}', 'unknown_field', 'not a setting of the Material dialog for '
                                                                       'this material'))
        elif k in EDIT_KEYS or k in FUNCTION1_KEYS:
            if v is None:
                continue
            want = dict if k in ('janaf', 'viscosity_model') else str
            if not isinstance(v, want):
                errors.append(FieldError(f'settings.{k}', 'wrong_type', 'an object' if want is dict else 'a string'))
        elif k in GROUP_KEYS:
            if not isinstance(v, dict):
                errors.append(FieldError(f'settings.{k}', 'wrong_type', 'an object'))
            elif k != 'tabulated':
                errors += [FieldError(f'settings.{k}.{n}', 'unknown_field' if n not in shown[k] else 'wrong_type',
                                      'not a row of the group' if n not in shown[k] else 'a string')
                           for n, x in v.items() if n not in shown[k] or not isinstance(x, str)]
        elif not isinstance(v, str):
            errors.append(FieldError(f'settings.{k}', 'wrong_type', 'a string'))
    return errors


def _checks(db, target, s, shown, c, label):
    """The dialog's checks before its write, outermost first."""
    from foamflow.coredb.material_db import MaterialDB
    if c['stress'] and _stress_registry().is_viscoelastic(s['stress_model']) and not s['modes'].strip():
        try:
            ok = float(s['lambda'].strip()) > 0
        except ValueError:
            ok = False
        if not ok:
            raise _refused('settings.lambda', label('The relaxation time lambda must be greater than 0: the '
                                                    'viscoelastic stress model divides by it. Enter lambda.'))
    if c['mechanical'] and _structural():
        for key, name in (('youngs_modulus', "Young's Modulus E"), ('poissons_ratio', "Poisson's Ratio nu")):
            if not s[key].strip():
                raise _refused(f'settings.{key}', label('The structural solver needs %s. Enter it.') % label(name))
    x = target['xpath']
    if s['density'] == 'polynomial':
        text = s['density_polynomial']
        if not text:
            text = db.getValue(x + '/density/polynomial') if db.exists(x + '/density/polynomial') else ''
        if text and _numbers_zero(text):
            raise _refused('settings.density_polynomial', label(
                'Polynomial density needs its coefficients; all zero makes the density zero. Edit Density '
                'Polynomial.'))
    if s['density'] == 'rPolynomial':
        text = s['rpolynomial_c'].strip()
        if not text or _numbers_zero(text):
            raise _refused('settings.rpolynomial_c', label(
                'rPolynomial density needs its five coefficients C; all zero makes the density infinite. Enter C.'))
    name = s['name'].strip()
    if name != shown['name'] and MaterialDB.isMaterialExists(name):
        raise _refused('settings.name', label('Material name "{0}" is already exists.').format(name), code='taken')
    specific = s['specific_heat'] if c['energy'] else 'constant'
    if target['type'] != 'specie':
        admitted, message = _admitted(target['type'], target['phase'], s['density'], specific, s['transport'])
        if not admitted:
            raise ValidationFailed(message or 'the case cannot write this density, specific heat and transport '
                                              'combination (the window opens its Thermos chooser)',
                                   errors=[FieldError('settings', 'not_a_choice', message or 'not admitted')],
                                   reason=NOT_ADMITTED)
    if c['tabulated'] and s['density'] == s['specific_heat'] == s['transport'] == 'table':
        data = _tabulated_data(s['tabulated'])
        data.enabled = True
        if (problem := data.problem()) is not None:
            raise _refused('settings.tabulated', label('Density, specific heat and transport are set to Table. ')
                           + problem)


# ------------------------------------------------------------------ the write
def _save_optional(db, xpath, sub, text, label):
    """The dialog's ``_saveOptional``: blank removes the leaf."""
    text = text.strip()
    xp = xpath + sub
    if text:
        if not db.exists(xp):
            parent, tag = sub.rsplit('/', 1)
            db.addElementFromString(xpath + parent, f'<{tag} {NS}>0</{tag}>' if tag != 'elements' else f'<{tag} {NS}/>')
        db.setValue(xp, text, label)
    elif db.exists(xp):
        db.removeElement(xp)


def _openfoam_name(s, shown, c) -> str:
    """The dialog's ``_renamedOverride``: a hidden override that mirrored the
    old name follows a rename."""
    from foamflow.coredb.material_db import MaterialDB
    ofname = s['openfoam_name'].strip()
    name, old = s['name'].strip(), shown['name']
    if ofname and name != old and not c['multiphase'] and ofname == MaterialDB.deriveOpenfoamName(old):
        return ''
    return ofname


def _write(db, target, s, shown, c, label):
    """The former write block of ``MaterialDialog._accept``, in its order."""
    from foamflow.base.material.material import MaterialType, TransportSpecification
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.stress_model_db import StressModelDB
    from foamflow.services.setup_api import materials as setup_materials
    x, mid, phase = target['xpath'], target['mid'], target['phase']
    specie = target['type'] == MaterialType.SPECIE.value
    name = s['name'].strip()
    ofname = _openfoam_name(s, shown, c)
    db.setValue(x + '/name', name, label('Name'))
    if not db.exists(x + '/openfoamName'):
        db.addElementFromString(x, f'<openfoamName {NS}/>')
    db.setValue(x + '/openfoamName', ofname)

    density = s['density']
    db.setValue(x + '/density/specification', density, label('Density Specification'))
    if density in ('constant', 'realGasPengRobinson'):
        db.setValue(x + '/density/constant', s['density_constant'], label('Density Value'))
    elif density == 'polynomial':
        if s['density_polynomial']:
            db.setValue(x + '/density/polynomial', s['density_polynomial'], label('Density Polynomial'))
        elif db.getValue(x + '/density/polynomial') == '':
            raise _Refused(label('Edit Density Polynomial.'))
    elif density == 'boussinesq':
        db.setValue(x + '/density/boussinesq/rho0', s['boussinesq_rho0'], label('Reference Density'))
        db.setValue(x + '/density/boussinesq/T0', s['boussinesq_T0'], label('Reference Temperature'))
        db.setValue(x + '/density/boussinesq/beta', s['boussinesq_beta'], label('Thermal Expansion Coefficient'))
    elif density == 'perfectFluid':
        try:
            beta_ok = float(s['perfect_fluid_beta']) > 0
        except ValueError:
            beta_ok = False
        if not beta_ok:
            raise _Refused(label('Compressibility must be greater than 0.'))
        db.setValue(x + '/density/perfectFluid/rho0', s['perfect_fluid_rho0'], label('Reference Density'))
        db.setValue(x + '/density/perfectFluid/T', s['perfect_fluid_T'], label('Reference Temperature'))
        db.setValue(x + '/density/perfectFluid/beta', s['perfect_fluid_beta'], label('Compressibility'))
    if s['rpolynomial_c'].strip():
        if not db.exists(x + '/density/rPolynomial'):
            db.addElementFromString(x + '/density', f'<rPolynomial {NS}><C/></rPolynomial>')
        db.setValue(x + '/density/rPolynomial/C', s['rpolynomial_c'], label('rPolynomial Density Coefficients'))
    elif db.exists(x + '/density/rPolynomial'):
        setup_materials.clear_density_entry(db, x, 'rPolynomial')

    if c['energy']:
        specific = s['specific_heat']
        db.setValue(x + '/specificHeat/specification', specific, label('Specific Heat Specification'))
        if specific == 'constant':
            db.setValue(x + '/specificHeat/constant', s['specific_heat_constant'], label('Specific Heat Value'))
        elif specific == 'polynomial':
            if s['specific_heat_polynomial']:
                db.setValue(x + '/specificHeat/polynomial', s['specific_heat_polynomial'],
                            label('Specific Heat Polynomial'))
            elif db.getValue(x + '/specificHeat/polynomial') == '':
                raise _Refused(label('Edit Specific Heat Polynomial.'))
        elif specific == 'janaf' and s['janaf']:
            for field in JANAF_FIELDS:
                db.setValue(x + '/specificHeat/janaf/' + field, s['janaf'][field])
    else:
        db.setValue(x + '/specificHeat/constant', s['specific_heat_constant'], label('Specific Heat Value'))

    transport = s['transport']
    db.setValue(x + '/transport/specification', transport, label('Transport Specification'))
    if phase != 'solid':
        if transport == 'constant':
            db.setValue(x + '/transport/viscosity', s['viscosity'], label('Viscosity Value'))
        elif transport == 'sutherland':
            db.setValue(x + '/transport/sutherland/coefficient', s['sutherland_coefficient'],
                        label('Sutherland Coefficient'))
            db.setValue(x + '/transport/sutherland/temperature', s['sutherland_temperature'],
                        label('Sutherland Temperature'))
        elif transport == 'polynomial':
            if s['viscosity_polynomial']:
                db.setValue(x + '/transport/polynomial/viscosity', s['viscosity_polynomial'],
                            label('Viscosity Polynomial'))
            elif db.getValue(x + '/transport/polynomial/viscosity') == '':
                raise _Refused(label('Edit Viscosity Polynomial.'))
        elif transport in VISCOSITY_FIELDS and (law := s['viscosity_model']):
            properties = []
            if transport == 'strainRateFunction':
                targets = [x]
                if specie:
                    mixture = MaterialDB.getMixture(mid)
                    targets = [MaterialDB.getXPath(mixture)] + [MaterialDB.getXPath(m)
                                                               for m in MaterialDB.getSpecies(mixture)]
                for t in targets:
                    db.replaceElement(t + '/transport/strainRateFunction/function', _function_element(law['function']))
            else:
                properties = [(f'/transport/{transport}/{f}', law[f]) for f in VISCOSITY_FIELDS[transport]]
            if specie:
                mixture = MaterialDB.getMixture(mid)
                for sub, value in properties:
                    db.setValue(MaterialDB.getXPath(mixture) + sub, value)
                for m in MaterialDB.getSpecies(mixture):
                    for sub, value in properties:
                        db.setValue(MaterialDB.getXPath(m) + sub, value)
            else:
                for sub, value in properties:
                    db.setValue(x + sub, value)

    if c['energy'] or transport == 'constant':
        if transport == 'constant' or MaterialDB.isNonNewtonianSpecification(TransportSpecification(transport)):
            db.setValue(x + '/transport/thermalConductivity', s['thermal_conductivity'],
                        label('Thermal Conductivity Value'))
            _save_optional(db, x, '/transport/prandtlNumber', s['prandtl_number'], label('Prandtl Number'))
        elif transport == 'polynomial':
            if s['thermal_conductivity_polynomial']:
                db.setValue(x + '/transport/polynomial/thermalConductivity', s['thermal_conductivity_polynomial'],
                            label('Thermal Conductivity Polynomial'))
            elif db.getValue(x + '/transport/polynomial/thermalConductivity') == '':
                raise _Refused(label('Edit Thermal Conductivity Polynomial.'))

    db.setValue(x + '/molecularWeight', s['molecular_weight'], label('Molecular Weight'))
    if specie:
        from foamflow.openfoam.constant.specie_extras import elementsRefusal
        if refusal := elementsRefusal(s['elements']):
            raise _Refused(label(refusal))
        _save_optional(db, x, '/elements', ' '.join(s['elements'].split()), label('Elements'))
    if s['chemical_formula'].strip():
        if not db.exists(x + '/chemicalFormula'):
            db.addElementFromString(x, f'<chemicalFormula {NS}/>')
        db.setValue(x + '/chemicalFormula', s['chemical_formula'], label('Chemical Formula'))
    elif db.exists(x + '/chemicalFormula'):
        db.removeElement(x + '/chemicalFormula')

    if phase != 'solid':
        for key, sub, lab in (('critical_temperature', 'criticalTemperature', 'Critical Temperature'),
                              ('critical_pressure', 'criticalPressure', 'Critical Pressure'),
                              ('critical_specific_volume', 'criticalSpecificVolume', 'Critical Specific Volume'),
                              ('triple_temperature', 'tripleTemperature', 'Triple Point Temperature'),
                              ('triple_pressure', 'triplePressure', 'Triple Point Pressure'),
                              ('standard_state_enthalpy', 'standardStateEnthalpy', 'Standard State Enthalpy'),
                              ('reference_temperature', 'referenceTemperature', 'Reference Temperature')):
            db.setValue(x + '/' + sub, s[key], label(lab))
        for key, leaf, lab in (('hs_ref', 'hsRef', 'Reference Enthalpy'),
                               ('es_ref', 'esRef', 'Reference Internal Energy')):
            text = s[key].strip()
            if text:
                if not db.exists(x + '/' + leaf):
                    db.addElementFromString(x, f'<{leaf} {NS}>0</{leaf}>')
                db.setValue(x + '/' + leaf, text, label(lab))
            elif db.exists(x + '/' + leaf):
                db.removeElement(x + '/' + leaf)
        db.setValue(x + '/acentricFactor', s['acentric_factor'], label('Acentric Factor'))

        # thermoType: a selector left '' (the writer derives it) is not stored (P-SET-5)
        if not db.exists(x + '/thermoType'):
            db.addElementFromString(x, f'<thermoType {NS}/>')
        for leaf, key in (('type', 'thermo_type'), ('energy', 'energy')):
            if s[key]:
                if not db.exists(x + '/thermoType/' + leaf):
                    db.addElementFromString(x + '/thermoType', f'<{leaf} {NS}/>')
                db.setValue(x + '/thermoType/' + leaf, s[key])
        if c['energy']:
            if s['thermo_properties']:
                if not db.exists(x + '/thermoType/properties'):
                    db.addElementFromString(x + '/thermoType', f'<properties {NS}/>')
                db.setValue(x + '/thermoType/properties', s['thermo_properties'])
            elif db.exists(x + '/thermoType/properties'):
                db.removeElement(x + '/thermoType/properties')

        if phase == 'liquid':
            db.setValue(x + '/normalBoilingTemperature', s['normal_boiling_temperature'], label('Boiling Temperature'))
            for key, leaf in zip(FUNCTION1_KEYS, ('saturationPressure', 'enthalpyOfVaporization',
                                                  'dropletSurfaceTension')):
                if s[key] is not None:
                    db.replaceElement(x + '/' + leaf, _function_element(s[key], leaf))

    if c['stress']:
        key = s['stress_model']
        StressModelDB.setModel(db, mid, key)
        if _stress_registry().is_viscoelastic(key):
            StressModelDB.setViscoelasticCoeffs(db, mid, nuM=s['nuM'] or '0', lam=s['lambda'] or None,
                                                alphaG=s['alphaG'] or '0.1')
            eps, modes = s['epsilon'] or '0.25', s['modes']
            prev = StressModelDB.getExtraViscoelastic(mid)
            if eps != prev['epsilon'] or modes.strip() != prev['modes']:
                StressModelDB.setExtraViscoelastic(db, mid, epsilon=eps, modes=modes)
        turbulence = s['phase_turbulence'] if key == 'Stokes' else ''
        if turbulence != StressModelDB.getPhaseTurbulence(mid):
            StressModelDB.setPhaseTurbulence(db, mid, turbulence)
        if key == 'lambdaThixotropic':
            prev = StressModelDB.getThixotropicExtras(mid)
            new = {'residualAlpha': s['residual_alpha'].strip(), 'sigmay': s['sigmay'].strip()}
            if new != {n: prev.get(n, '') for n in new}:
                StressModelDB.setThixotropicExtras(db, mid, **new)

    if c['mechanical']:
        if not db.exists(x + '/mechanical'):
            db.addElementFromString(x, f'<mechanical {NS}/>')
        for leaf, key in (('youngsModulus', 'youngs_modulus'), ('poissonsRatio', 'poissons_ratio')):
            _save_optional(db, x, '/mechanical/' + leaf, s[key], leaf)
        alphav = s['thermal_expansion'].strip()
        if alphav:
            tx = x + '/thermal'
            if not db.exists(tx):
                db.addElementFromString(x, f'<thermal {NS}/>')
            if not db.exists(tx + '/thermalExpansionCoeff'):
                db.addElementFromString(tx, f'<thermalExpansionCoeff {NS}>0</thermalExpansionCoeff>')
            db.setValue(tx + '/thermalExpansionCoeff', alphav, label('Thermal Expansion Coefficient'))


def _function_element(xml, tag=None):
    """A Function1 subtree given as XML text (the element the dialog builds)."""
    from lxml import etree
    element = etree.fromstring(xml.encode('utf-8'))
    if tag is not None and etree.QName(element).localname != tag:
        raise ValueError(f'a <{tag}> element, got <{etree.QName(element).localname}>')
    return element


class _Configuration(Exception):
    """A hosted group's ConfigurationException (window title "Model Change Failed")."""


def _write_groups(db, target, s, c, label):
    """The hosted groups' ``store`` / ``storeIfShown`` in the dialog's order."""
    from foamflow.base.material import solid_tables
    from foamflow.base.material.library import phase_change as PC
    from foamflow.coredb import material_phase_change as MPC
    x, mid = target['xpath'], target['mid']
    if c['tabulated']:
        data = _tabulated_data(s['tabulated'])
        data.enabled = data.enabled or s['density'] == s['specific_heat'] == s['transport'] == 'table'
        if (problem := data.problem()) is not None:
            raise _Configuration(problem)
        write_tabulated(db, x, data)
    rows = _extras_shown(target['phase'], target['type'], c['energy'])
    extras = s.get('thermo_extras') or {}
    offered = extras.get('solidModel', '') == '' if any(r[0] == 'solidModel' for r in rows) else True
    values = []
    for row in rows:
        value = extras.get(row[0], '')
        if row[1] == 'text':
            value = ' '.join(value.split())
        if row[0] in SOLID_VARIANT_ROWS and not offered:
            value = ''                                     # FA-A03-4
        values.append((row[0], row[6], value))
    write_extras(db, x, values)
    if c['solid_tables']:
        found, wanted = [], []
        for on, key, lab, span, sub in ((s['specific_heat'] == 'table', 'cv', 'specific heat Cv', True,
                                         solid_tables.CV_TABLE),
                                        (s['transport'] == 'table', 'kappa', 'thermal conductivity', False,
                                         solid_tables.KAPPA_TABLE)):
            if not on:
                continue
            try:
                rows_ = solid_tables.parseRows(s['solid_tables'][key])
            except solid_tables.SolidTableError as ex:
                found.append(f'{label(lab)}: {ex}')
                continue
            found += solid_tables.problems(rows_, label(lab), spanTstd=span)
            wanted.append((sub, rows_))
        if found:
            raise _Configuration(' '.join(found))
        wanted = dict(wanted)
        write_solid_tables(db, x, wanted.get(solid_tables.CV_TABLE), wanted.get(solid_tables.KAPPA_TABLE))
    before = MPC.readSolidLiquid(db, mid)
    if (target['type'] == 'nonmixture' and target['phase'] == 'liquid') or before is not None:
        typed = {}
        for key in ('Tsolidus', 'Tliquidus', 'latentHeatFusion'):
            text = (s.get('phase_change') or {}).get(key, '').strip()
            try:
                typed[key] = float(text) if text else None
            except ValueError:
                raise _Configuration(label('{0}: "{1}" is not a number').format(key, text))
        if all(v is None for v in typed.values()):
            write_phase_change(db, mid, before, None)
        else:
            sl = MPC.graded_for_edit(before, typed)
            if err := PC.problems(sl):
                raise _Configuration(label('Solid-liquid phase change: ') + '; '.join(err))
            write_phase_change(db, mid, before, sl)


def _mark_library_origin(db, target, baseline):
    """The dialog's ``_markLibraryOriginModified``: a material from the library
    that the OK (or a fit used since the dialog opened) changed is marked."""
    after = origin_snapshot(db, target['xpath'])
    if baseline is None or after is None or (all(after.get(k) == v for k, v in baseline.items())
                                             and not any('phaseChange' in k and k not in baseline for k in after)):
        return
    from foamflow.coredb.material_library_add import markModified
    markModified(db, target['mid'])


def _check_values(target, s, shown, c, choices) -> list:
    errors = [FieldError(f'settings.{k}', 'not_a_choice', f'one of {list(v)}')
              for k, v in choices.items() if s[k] not in v]
    for leaf, key in (('type', 'thermo_type'), ('energy', 'energy')):
        if key in s and s[key] == '' and shown[key] != '':
            errors.append(FieldError(f'settings.{key}', 'not_a_choice',
                                     f'thermoType/{leaf} is stored; one of {list(choices[key][1:])}'))
    if s.get('janaf') is not None and set(s['janaf']) != set(JANAF_FIELDS):
        errors.append(FieldError('settings.janaf', 'wrong_type', f'an object {{{", ".join(JANAF_FIELDS)}}}'))
    law = s.get('viscosity_model')
    if law is not None and s['transport'] in VISCOSITY_FIELDS and set(law) != set(VISCOSITY_FIELDS[s['transport']]):
        errors.append(FieldError('settings.viscosity_model', 'wrong_type',
                                 f'an object {{{", ".join(VISCOSITY_FIELDS[s["transport"]])}}} for '
                                 f'{s["transport"]}'))
    for row in _extras_shown(target['phase'], target['type'], c['energy']):
        value = (s.get('thermo_extras') or {}).get(row[0], '')
        if row[1] == 'switch' and value not in ('', 'false'):
            errors.append(FieldError(f'settings.thermo_extras.{row[0]}', 'not_a_choice', "'' (on) or 'false'"))
        elif row[1] == 'combo' and value not in ('',) + tuple(row[3][1:]):
            errors.append(FieldError(f'settings.thermo_extras.{row[0]}', 'not_a_choice',
                                     f"'' ({row[3][0]}) or one of {list(row[3][1:])}"))
    if c['tabulated']:
        try:
            _tabulated_data(s['tabulated'])
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            errors.append(FieldError('settings.tabulated', 'wrong_type',
                                     '{enabled, hf, sf, tables {key: {pLow, pHigh, TLow, THigh, values}}}: '
                                     f'{exc}'))
    return errors


MECHANICAL_KEYS = ('youngs_modulus', 'poissons_ratio', 'thermal_expansion')


def _mechanical_shown(db, x) -> dict:
    """The Mechanical rows as the dialog shows them on open."""
    def stored(sub, absent):
        return db.getValue(x + sub) if db.exists(x + sub) else absent
    return {'youngs_modulus': stored('/mechanical/youngsModulus', ''),
            'poissons_ratio': stored('/mechanical/poissonsRatio', ''),
            # FF-0853: the v13 tutorial value (plateHole physicalProperties), alphav is mandatory in v13
            'thermal_expansion': stored('/thermal/thermalExpansionCoeff', '1.1e-05' if _phase_of(db, x) == 'solid' else '')}


def set_(mid, settings: dict = None, origin_baseline: dict = None, labels: dict = None) -> dict:
    from foamflow.coredb import coredb, libdb
    from foamflow.coredb.configurations import ConfigurationException
    target = _target(mid)
    db = coredb.CoreDB()
    shown = _shown(db, target)
    c = _ctx(target)
    labels = dict(labels or {})

    def label(text):
        value = labels.get(text)
        return value if isinstance(value, str) and value else text

    settings = dict(settings or {})
    for key in READ_ONLY:
        settings.pop(key, None)
    if not c['mechanical'] and set(MECHANICAL_KEYS) & settings.keys():
        # a window that shows its Mechanical rows (MaterialDialog._showMechanical) sends them; they are
        # written as the former write block wrote them
        c = {**c, 'mechanical': True}
        shown = {**shown, **_mechanical_shown(db, target['xpath'])}
    if errors := _type_errors(settings, shown):
        raise ValidationFailed(errors=errors)
    s = {**shown, **settings}
    for key in GROUP_KEYS:
        if key in settings and key != 'tabulated':
            s[key] = {**shown[key], **settings[key]}
    if c['stress'] and 'transport' in settings and 'stress_model' not in settings:
        _follow_transport(s)
    if errors := _check_values(target, s, shown, c, _choices(target, shown, c)):
        raise ValidationFailed(errors=errors)
    _checks(db, target, s, shown, c, label)
    from foamflow.base.material.case_library import readLibraryOrigin
    if origin_baseline is not None:
        baseline = dict(origin_baseline)
    else:            # the window keeps a snapshot only of a material added from the library
        baseline = origin_snapshot(db, target['xpath']) if readLibraryOrigin(db, target['xpath']) else None
    element_stored = db.exists(target['xpath'] + '/thermoType')
    try:
        _write(db, target, s, shown, c, label)
        _write_groups(db, target, s, c, label)
        _mark_library_origin(db, target, baseline)
        x = target['xpath'] + '/thermoType'
        if target['phase'] != 'solid' and not element_stored and db.exists(x) and len(db.getElement(x)) == 0:
            db.removeElement(x)
    except _Refused as r:
        raise _refused('settings', str(r))
    except (_Configuration, ConfigurationException) as ex:
        raise _refused('settings', str(ex), code=CONFIGURATION, cause=ex)
    except (coredb.ValueException, libdb.DocumentInvalid) as ex:
        raise _refused('settings', libdb.validationErrorToMessage(ex), cause=ex)
    except (ValueError, KeyError) as ex:                  # a Function1 element that does not parse
        raise _refused('settings', f'not a value the store takes: {ex}', code='invalid', cause=ex)
    return {'mid': target['mid'], 'name': s['name'].strip(), 'notices': _notices(target, s, c)}


def _notices(target, s, c) -> dict:
    """What the window says after an accepted OK (it shows these boxes itself)."""
    from foamflow.base.material.material import (
        DensitySpecification, Phase, SpecificHeatSpecification, TransportSpecification)
    window = None
    if c['tabulated'] and s['density'] == s['specific_heat'] == s['transport'] == 'table':
        try:
            from foamflow.coredb.coredb_reader import CoreDBReader
            from foamflow.openfoam.constant.tabulated_thermo import windowProblem
            window = windowProblem(CoreDBReader(), target['mid'], _tabulated_data(s['tabulated']))
        except Exception:  # noqa: BLE001 - a warning only, as the window
            window = None
    used = []
    phase = Phase(target['phase'])
    if phase != Phase.SOLID and DensitySpecification(s['density']) == DensitySpecification.POLYNOMIAL:
        used.append('icoPolynomial density')
    if SpecificHeatSpecification(s['specific_heat']) == SpecificHeatSpecification.POLYNOMIAL:
        used.append('hPolynomial / ePolynomial specific heat')
    if phase != Phase.SOLID and TransportSpecification(s['transport']) == TransportSpecification.POLYNOMIAL:
        used.append('polynomial transport')
    compiler = None if not used else (
        'Needs the OpenFOAM run-time compiler: ' + ', '.join(used) + ' is not in the shipped v13 libraries, '
        'so the solver compiles this thermophysical combination when it starts (foamCompile / dynamicCode).')
    return {'table_window': window, 'compiler': compiler}


# ------------------------------------------------------------------ the groups' writes, the table imports
def write_tabulated(db, xpath, data):
    """The Tabulated Properties group (tabulated_properties_widget's ``store``)."""
    from foamflow.base.material import tabulated
    tabulated.store(db, xpath, data)


def write_solid_tables(db, xpath, cv_rows=None, kappa_rows=None):
    """The Temperature Tables group (solid_tables_widget's ``store``): the rows of
    a table in use; None leaves a table as stored."""
    from foamflow.base.material import solid_tables
    for sub, rows in ((solid_tables.CV_TABLE, cv_rows), (solid_tables.KAPPA_TABLE, kappa_rows)):
        if rows is not None:
            solid_tables.writeRows(db, xpath, sub, rows)


def write_phase_change(db, mid, before, sl):
    """The Solid-liquid phase change group (phase_change_widget's ``store``):
    ``sl`` None removes a stored block; an unchanged block is not written."""
    from foamflow.coredb import material_phase_change as MPC
    if sl is None:
        if before is not None:
            MPC.removeSolidLiquid(db, mid)
    elif not (before is not None and sl.values() == before.values() and sl.quality == before.quality):
        MPC.writeSolidLiquid(db, mid, sl)


def _table_json(t) -> dict:
    return {'pLow': t.pLow, 'pHigh': t.pHigh, 'TLow': t.TLow, 'THigh': t.THigh, 'values': [list(r) for r in t.values]}


def _read_text(path) -> str:
    """As the group reads a file (a .gz file is unpacked)."""
    import gzip
    opener = gzip.open if str(path).endswith('.gz') else open
    with opener(path, 'rt', encoding='utf-8', errors='replace') as f:
        return f.read()


def read_table(key, path) -> dict:
    """One table of the Tabulated Properties group from a CSV file (Import Table)."""
    from foamflow.base.material import tabulated
    prop = next((p for p in tabulated.TABLE_PROPERTIES if p.key == key), None)
    if prop is None:
        raise ValidationFailed(errors=[FieldError('key', 'not_a_choice', f'one of {list(tabulated.TABLE_KEYS)}')])
    try:
        return _table_json(tabulated.parseCsv(_read_text(path), prop))
    except (OSError, tabulated.TableError) as ex:
        raise _refused('path', str(ex), cause=ex)


def read_thermo_file(path, labels: dict = None) -> dict:
    """Every table (and hf, sf) an OpenFOAM thermo file holds (Import OpenFOAM Thermo Data)."""
    from foamflow.base.material import tabulated
    try:
        text = _read_text(path)
        tables = tabulated.parseFoamTables(text)
        scalars = tabulated.parseFoamScalars(text)
    except (OSError, tabulated.TableError) as ex:
        raise _refused('path', str(ex), cause=ex)
    if not tables:
        message = 'No rho, hs, Cp, Cv, mu or kappa table was found in the file.'
        raise _refused('path', (labels or {}).get(message) or message)
    return {'tables': {k: _table_json(t) for k, t in tables.items()},
            **{k: scalars[k] for k in ('hf', 'sf') if k in scalars}}


# ------------------------------------------------------------------ operations
def operations() -> list:
    mid = Param('mid', 'string', description='the material id (mid) of a non-mixture material or a specie')
    return [
        Operation('materials.material.get', FAMILY, get, (mid,), result='object',
                  errors=('validation_failed', 'not_found', 'no_case'),
                  description='the Material dialog as it shows the material when it opens: name, openfoam_name, '
                              'density / specific_heat / transport (specification values) with their values '
                              '(density_constant, boussinesq_*, perfect_fluid_*, rpolynomial_c, '
                              'specific_heat_constant, viscosity, sutherland_*, thermal_conductivity, '
                              'prandtl_number), molecular_weight, chemical_formula, elements (a specie), the '
                              'fluid properties (critical_*, triple_*, standard_state_enthalpy, '
                              'reference_temperature, hs_ref, es_ref, acentric_factor, thermo_type and energy '
                              '("" = not stored, the writer derives it), thermo_properties), the liquid ones '
                              '(normal_boiling_temperature; saturation_pressure, enthalpy_of_vaporization, '
                              'droplet_surface_tension as element XML, null when absent), the stress model '
                              '(stress_model, nuM, lambda, alphaG, epsilon, modes, residual_alpha, sigmay, '
                              'phase_turbulence; laminar / multiphase fluids), the solid ones (youngs_modulus, '
                              'poissons_ratio, thermal_expansion), the hosted groups (tabulated, thermo_extras, '
                              'solid_tables, phase_change) and the Edit dialogs\' values (density_polynomial, '
                              'specific_heat_polynomial, janaf, viscosity_polynomial, viscosity_model, '
                              'thermal_conductivity_polynomial: null = as stored); only the keys this material '
                              'shows. Read only: mid, type, phase, derived_thermo_type',
                  source=DIALOG + '._load'),
        Operation('materials.material.set', FAMILY, set_,
                  (mid, Param('settings', 'object', required=False, default={},
                              description='keys of materials.material.get; keys left out keep what the dialog '
                                          'shows. The Edit dialogs\' values: a polynomial as its coefficient text; '
                                          'janaf {lowTemperature, commonTemperature, highTemperature, '
                                          'lowCoefficients, highCoefficients}; viscosity_model the fields of the '
                                          'chosen law (strainRateFunction {function: element XML}); null keeps the '
                                          'stored value'),
                   Param('origin_baseline', 'object', required=False, default=None, nullable=True,
                         description='the material as the dialog loaded it ({"path#n": text}, numbers '
                                     'normalised) for the library-origin "modified" mark; default the store now'),
                   Param('labels', 'object', required=False, default=None, nullable=True,
                         description='{English text: shown text} for the field names and messages')),
                  result='object', errors=('validation_failed', 'not_found', 'persistence_failed', 'no_case'),
                  writes=True, transaction='command', refused_while_solver_runs=True,
                  description="one OK of the Material dialog, in one transaction: the material's name, density, "
                              'specific heat, transport (a non-Newtonian law of a specie also on its mixture and '
                              'every specie), the fluid / liquid / solid properties, the stress model, the hosted '
                              'groups, then the library-origin mark. A refusal is validation_failed with reason '
                              'refused (code configuration: the window titles it "Model Change Failed") or '
                              'thermos_not_admitted and the message the window shows; nothing is kept: {mid, name, '
                              'notices {table_window, compiler}}. compiler names every choice v13 compiles at run time; density incompressiblePerfectGas always needs a C++ compiler on the run host (v13 ships no pre-built combination with it)',
                  source=DIALOG + '._accept'),
        Operation('materials.material.read_table', FAMILY, read_table,
                  (Param('key', 'string', description='the table: rho, hs, Cp, Cv, mu or kappa'),
                   Param('path', 'string', kind='path', description='the CSV file read (*.csv *.txt)')),
                  result='object', writes=False, errors=('validation_failed',),
                  description='one table of the Tabulated Properties group read from a CSV file (Import '
                              'Table): {pLow, pHigh, TLow, THigh, values}, the form of materials.material.set '
                              'tabulated.tables; a file that cannot be read or parsed is refused with the '
                              'reason the window shows',
                  source='foamflow.view.setup.materials.tabulated_properties_widget.TabulatedPropertiesWidget'
                         '.importCsvFile'),
        Operation('materials.material.read_thermo_file', FAMILY, read_thermo_file,
                  (Param('path', 'string', kind='path', description='the OpenFOAM thermo dictionary read'),
                   Param('labels', 'object', required=False, default=None, nullable=True,
                         description='{English text: shown text} for the messages')),
                  result='object', writes=False, errors=('validation_failed',),
                  description='the tables (and hf, sf) an OpenFOAM thermo file holds (Import OpenFOAM Thermo '
                              'Data): {tables {key: table}, hf?, sf?}; none found or unreadable is refused',
                  source='foamflow.view.setup.materials.tabulated_properties_widget.TabulatedPropertiesWidget'
                         '.importFoamFile'),
    ]


# T9-R2 job C (appended so no cited line moves, FF-H712): incompressiblePerfectGas density is in no
# pre-built v13 thermo combination (forGases.H:50-52), so v13 compiles it when the solver starts
# (basicThermoTemplates.C:58-63) and the run host needs a C++ compiler. The returned compiler notice
# names it with the dialog's text (foamflow/base/material/run_host_compiler.py).
_noticesBeforeIpg = _notices


def _notices(target, s, c) -> dict:  # noqa: F811 - extends the one above
    from foamflow.base.material.material import Phase
    from foamflow.base.material.run_host_compiler import densityRunHostNote
    out = _noticesBeforeIpg(target, s, c)
    ipg = densityRunHostNote(s.get('density')) if Phase(target['phase']) != Phase.SOLID else ''
    if ipg:
        out['compiler'] = '\n\n'.join(t for t in (out.get('compiler'), ipg) if t)
    return out


# T9-O2 (step O): op-level carrier of U-O2-MATERIAL-EXTRAS: a thermo extras row the thermophysicalProperties
# writer refuses (constant/material_extras.py) is refused by this save itself, with the writer's text, and
# nothing is kept (commands/writer_save_rules.py).
from ..save_rules import carries as _carries  # noqa: E402

set_ = _carries('materials.material.set', 'U-O2-MATERIAL-EXTRAS', 'U-O2-PHASE-STRESS', 'U-O2-SINGLE-PHASE-STRESS',
               'U-O2-PRESSURE-FIELD')(set_)


# FF-0793 (appended so no cited line moves, FF-H712): judge the density the writer emits
# (thermophysical_properties.emittedDensitySpecification), as the window's thermosAdmitted does.
_admitted_before_ff0793 = _admitted


def _admitted(type_, phase, density, specific, transport) -> tuple:  # noqa: F811
    from foamflow.openfoam.constant.thermophysical_properties import emittedDensitySpecification
    return _admitted_before_ff0793(type_, phase, _value_ff0793(emittedDensitySpecification(phase, density)), specific,
                                   transport)


def _value_ff0793(spec):
    return getattr(spec, 'value', spec)


# ---- FF-0769: E and nu are needed by the material of a structural region ----------------------------------------
# solidDisplacementThermo reads E and nu of the region's material (solidDisplacementThermo.C:45-49). In a single-region
# case the case analysis decides (unchanged); in a multi-region case the check applies when a region that runs
# solidDisplacement holds the material being saved. Appended so no register-cited line moves.
import contextvars as _contextvars

_FF0769_MID = _contextvars.ContextVar('ff0769_material_mid', default=None)
_structural_case = _structural


def _structural() -> bool:  # noqa: F811 - FF-0769: the region form
    try:
        from foamflow.coredb.region_db import RegionDB
        if not RegionDB.isMultiRegion():
            return _structural_case()
        from foamflow.coredb.structural_db import StructuralDB
        mid = _FF0769_MID.get()
        return any(str(RegionDB.getMaterial(r)) == str(mid) for r in StructuralDB.structuralRegions())
    except Exception:  # noqa: BLE001 - as the window
        return False


_structural.__wrapped__ = _structural_case
_checks_before_ff0769 = _checks


def _checks(db, target, s, shown, c, label):  # noqa: F811 - FF-0769: the material being saved
    token = _FF0769_MID.set(target.get('mid'))
    try:
        return _checks_before_ff0769(db, target, s, shown, c, label)
    finally:
        _FF0769_MID.reset(token)


_checks.__wrapped__ = _checks_before_ff0769


# GW.6 lane A, DF-11 (owner yes 2026-12-07): the solid-only fallback of the Thermal Expansion row (FF-0853, the
# plateHole tutorial value) is not shown for a fluid (gas / liquid) material: v13 has no default for alphav
# (applications/modules/solidDisplacement/solidDisplacementThermo/solidDisplacementThermo.C:49), and a fluid never reaches the structural solver. Appended so no cited line moves.
def _phase_of(db, x) -> str:
    try:
        return (db.getValue(x + '/phase') or '').strip() if db.exists(x + '/phase') else ''
    except (LookupError, TypeError, ValueError):
        return ''


# ---- NEW-DF-X3 (GW.6 lane A, owner yes 2026-12-07): no invented Bird-Carreau coefficient ---------------------------
# v13 BirdCarreau::read reads nuInf, k (or tauStar) and n with no default and a with readIfPresent (default 2)
# (src/MomentumTransportModels/momentumTransportModels/laminar/generalisedNewtonian/generalisedNewtonianViscosityModels/
# strainRateViscosityModels/BirdCarreau/BirdCarreau.C:85-96, :64); nu0 is the material's own (Newtonian) viscosity,
# which physicalProperties reads with no default either (BirdCarreau.C nu(nu0, strainRate)). The four start empty (the
# blood-fit tutorial values are placeholders only), so a Save that selects Bird-Carreau refuses an empty one here,
# with what to enter. Appended so no register-cited line moves.
CARREAU_REQUIRED = (('zeroShearViscosity', 'Zero Shear Viscosity nu0 (m2/s)'),
                    ('infiniteShearViscosity', 'Infinite Shear Viscosity nuInf (m2/s)'),
                    ('relaxationTime', 'Relaxation Time k (s)'),
                    ('powerLawIndex', 'Power Law Index n'))
_checks_before_df_x3 = _checks


def _carreauEmpty(db, x, law) -> list:
    out = []
    for leaf, name in CARREAU_REQUIRED:
        if isinstance(law, dict) and leaf in law:
            value = law.get(leaf)
        else:
            path = f'{x}/transport/carreau/{leaf}'
            value = db.getValue(path) if db.exists(path) else ''
        if not str(value if value is not None else '').strip():
            out.append(name)
    return out


def _checks(db, target, s, shown, c, label):  # noqa: F811 - NEW-DF-X3
    result = _checks_before_df_x3(db, target, s, shown, c, label)
    if s.get('transport') == 'carreau':
        empty = _carreauEmpty(db, target['xpath'], s.get('viscosity_model'))
        if empty:
            raise _refused('settings.viscosity_model', label(
                'Bird-Carreau needs %s: OpenFOAM v13 reads them with no default (BirdCarreau.C:85-96). Open '
                'Edit Viscosity and enter them (the Bird-Carreau tutorial values are shown as examples).')
                % ', '.join(label(n) for n in empty))
    return result


_checks.__wrapped__ = _checks_before_df_x3


# ---- v13 audit item 3 (owner yes 2026-12-08): E and nu are a solid's -------------------------------------------
# OpenFOAM 13 reads E and nu only in solidDisplacementThermo.C:47-48, for the structural solid; a gas or liquid never
# reads them, and the window shows the Mechanical rows only for a solid. A blank E / nu on a gas or liquid material is
# therefore never refused, even in a single-region structural case (a leftover air of plateHole). Appended so no
# register-cited line moves (FF-H712).
_structural_before_item3 = _structural


def _structural() -> bool:  # noqa: F811 - item 3: only a solid material is the structural one
    try:
        from foamflow.coredb import coredb
        from foamflow.coredb.material_db import MaterialDB
        mid = _FF0769_MID.get()
        if mid is not None:
            xp = MaterialDB.getXPath(str(mid)) + '/phase'
            db = coredb.CoreDB()
            if db.exists(xp) and db.getValue(xp) != 'solid':
                return False
    except Exception:  # noqa: BLE001 - as the window
        pass
    return _structural_before_item3()


_structural.__wrapped__ = _structural_before_item3


# ---- PF-9 (GW.7): the pressure-work volume-fraction limit of a multiphase Euler phase --------------------------
# OpenFOAM 13 multiphaseEuler ThermalPhaseModel.C:44-46 reads pressureWorkAlphaLimit (default 0.0) from the top level
# of physicalProperties.<phase>; no other solver module reads it, so the row exists only while a region runs the
# Euler-Euler model with energy. Blank is v13's default and nothing is written.
EULER_PHASE_ROWS = ('pressureWorkAlphaLimit',)
_extras_shown_before_pf9 = _extras_shown


def _extras_shown(phase, type_, energy) -> list:  # noqa: F811 - PF-9
    rows = _extras_shown_before_pf9(phase, type_, energy)
    if any(r[0] in EULER_PHASE_ROWS for r in rows):
        from foamflow.coredb.models_db import ModelsDB
        if not ModelsDB.anyEulerEulerRegion():
            return [r for r in rows if r[0] not in EULER_PHASE_ROWS]
    return rows


_extras_shown.__wrapped__ = _extras_shown_before_pf9


def pressureWorkAlphaLimitProblem(text: str) -> str:
    """'' or why the text is not a value v13 reads (a scalar; a value <= 0 switches the limit off)."""
    if not text:
        return ''
    try:
        if float(text) - float(text) == 0:      # finite
            return ''
    except ValueError:
        pass
    return ('Pressure Work Alpha Limit is a phase volume fraction: enter a number, or leave '
            'it blank for the OpenFOAM 13 default (0, the pressure work is not limited).')


_checks_before_pf9 = _checks


def _checks(db, target, s, shown, c, label):  # noqa: F811 - PF-9
    result = _checks_before_pf9(db, target, s, shown, c, label)
    problem = pressureWorkAlphaLimitProblem(
        ((s.get('thermo_extras') or {}).get('pressureWorkAlphaLimit') or '').strip())
    if problem:
        raise _refused('settings.thermo_extras.pressureWorkAlphaLimit', label(problem))
    return result


_checks.__wrapped__ = _checks_before_pf9


# ---- FF-0989 (R11.14 lane B): the Sutherland Prandtl number is a setting again ------------------------------------
# FA-RG2-5 (4080e1f0) dropped it because OpenFOAM 13 sutherlandTransport reads only As and Ts
# (sutherlandTransport.C:44-53). Its one v13 reader is the smoluchowskiJumpT wall condition (shockFluid,
# smoluchowskiJumpTFvPatchScalarField.C:157-166), which looks Pr up with no default; without it the biconic25-55Run35
# case stops at iteration 1. ``sutherland_prandtl_number`` (gas materials): blank = not set, nothing written; a
# value must be above 0; a blank one is refused when a smoluchowskiJump wall of the material's region needs it.
# Appended so no cited line moves (FF-H712).
from foamflow.openfoam.constant import sutherland_pr as _SPR  # noqa: E402

LABELS = LABELS + ('Sutherland Prandtl Number', _SPR.NOT_POSITIVE, _SPR.REFUSAL)
_shown_before_ff0989 = _shown
_write_before_ff0989 = _write
_checks_before_ff0989 = _checks


def _shown(db, target) -> dict:  # noqa: F811 - FF-0989
    out = _shown_before_ff0989(db, target)
    if target['phase'] == 'gas':
        xp = target['xpath'] + _SPR.SUTHERLAND_PR
        out['sutherland_prandtl_number'] = (db.getValue(xp) or '') if db.exists(xp) else ''
    return out


def _sutherlandRegions(db, target) -> list:
    mid = target['mid']
    if target['type'] == 'specie':
        from foamflow.coredb.material_db import MaterialDB
        mid = MaterialDB.getMixture(mid)
    return _SPR.regionsOfMaterial(db, mid)


def _checks(db, target, s, shown, c, label):  # noqa: F811 - FF-0989
    result = _checks_before_ff0989(db, target, s, shown, c, label)
    if target.get('phase') == 'gas' and s.get('transport') == 'sutherland' and 'sutherland_prandtl_number' in s:
        text = (s.get('sutherland_prandtl_number') or '').strip()
        if text and not text.startswith('$') and not _SPR.positive(text):
            raise _refused('settings.sutherland_prandtl_number', label(_SPR.NOT_POSITIVE))
        if not text:
            walls = _SPR.smoluchowskiWalls(db, _sutherlandRegions(db, target))
            if walls:
                raise _refused('settings.sutherland_prandtl_number', label(_SPR.REFUSAL).format(
                    material=s['name'].strip(), walls=', '.join(f'"{w}"' for w in walls)))
    return result


def _write(db, target, s, shown, c, label):  # noqa: F811 - FF-0989
    result = _write_before_ff0989(db, target, s, shown, c, label)
    if target.get('phase') == 'gas' and s.get('transport') == 'sutherland' and 'sutherland_prandtl_number' in s:
        xp = target['xpath'] + _SPR.SUTHERLAND_PR
        text = (s.get('sutherland_prandtl_number') or '').strip()
        if not db.exists(xp):
            db.addElementFromString(target['xpath'] + '/transport/sutherland', f'<prandtlNumber {NS}/>')
        db.setValue(xp, text, label('Sutherland Prandtl Number'))
    return result


_shown.__wrapped__ = _shown_before_ff0989
_checks.__wrapped__ = _checks_before_ff0989
_write.__wrapped__ = _write_before_ff0989
