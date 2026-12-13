# -*- coding: utf-8 -*-
"""The Mixture dialog's rule (S3-2):
``foamflow/view/setup/materials/mixture_dialog.py`` (a mixture card's Edit).

* ``materials.mixture.get`` -- the settings as the dialog shows them, plus a
  read-only ``phase`` and ``species``;
* ``materials.mixture.set`` -- one OK, in one transaction, after the dialog's
  checks in its order: Polynomial density with chemistry, Polynomial and
  rPolynomial density with all-zero specie coefficients, a name another
  material has, a density / specific heat / transport / mixing model
  selection the case cannot write (the window opens its Thermos chooser and
  saves nothing). A refusal is ``validation_failed`` with reason ``refused``
  (or ``thermos_not_admitted``) and the message the window shows; nothing is
  kept.
"""
from __future__ import annotations

from ..errors import FieldError, ValidationFailed
from ..operations import Operation, Param
from .cards import FAMILY, REFUSED, _material

DIALOG = 'foamflow.view.setup.materials.mixture_dialog.MixtureDialog'
NOT_ADMITTED = 'thermos_not_admitted'
MIXING_MODELS = ('multicomponentMixture', 'coefficientWilkeMulticomponentMixture')
THERMO_TYPES = ('', 'heRhoThermo', 'hePsiThermo')
KEYS = ('name', 'density', 'specific_heat', 'transport', 'mass_diffusivity', 'primary_specie', 'mixing_model',
        'thermo_type')
READ_ONLY = ('phase', 'species')


def _shown(db, mid) -> dict:
    """What the dialog's ``_load`` shows."""
    from foamflow.base.material.material import (
        DensitySpecification, SpecificHeatSpecification, TransportSpecification)
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
    xpath = MaterialDB.getXPath(mid)
    energy = ModelsDB.isEnergyModelOn()
    density = db.getValue(xpath + '/density/specification') if energy else DensitySpecification.CONSTANT.value
    specific = db.getValue(xpath + '/specificHeat/specification') if energy \
        else SpecificHeatSpecification.CONSTANT.value
    transport = db.getValue(xpath + '/transport/specification') \
        if energy or TurbulenceModelsDB.getModel() == TurbulenceModel.LAMINAR \
        else TransportSpecification.CONSTANT.value
    model_xpath, type_xpath = xpath + '/mixture/transportModel', xpath + '/thermoType/type'
    model = (db.getValue(model_xpath) if db.exists(model_xpath) else '') or 'multicomponentMixture'
    thermo = (db.getValue(type_xpath) if db.exists(type_xpath) else '') or ''
    species = MaterialDB.getSpecies(mid)
    primary = db.getValue(xpath + '/mixture/primarySpecie')
    return {'name': MaterialDB.getName(mid), 'density': density, 'specific_heat': specific,
            'transport': transport, 'mass_diffusivity': db.getValue(xpath + '/mixture/massDiffusivity'),
            'primary_specie': primary if primary in species else next(iter(species), None),
            'mixing_model': model if model in MIXING_MODELS else MIXING_MODELS[0],
            'thermo_type': thermo if thermo in THERMO_TYPES else '',
            'phase': db.getValue(xpath + '/phase'),
            'species': [{'mid': s, 'name': n} for s, n in species.items()]}


def get(mid) -> dict:
    from ..transaction import require_case
    db = require_case()
    m = _material(mid, kinds=('mixture',))
    return _shown(db, m['mid'])


def _choices(phase):
    from foamflow.base.material.material import MaterialType, Phase
    from foamflow.coredb.material_db import MaterialDB
    phase = Phase(phase)
    return {'density': [s.value for s in MaterialDB.availableDensitySpec(MaterialType.MIXTURE, phase)],
            'specific_heat': [s.value for s in MaterialDB.availableSpecificHeatSpecs(MaterialType.MIXTURE, phase)],
            'transport': [s.value for s in MaterialDB.availableTransportSpecs(MaterialType.MIXTURE, phase)],
            'mixing_model': list(MIXING_MODELS), 'thermo_type': list(THERMO_TYPES)}


def _refused(field, code, message, reason=REFUSED, cause=None):
    from .vocabulary import refusal; return refusal(field, code, message, cause=cause, reason=reason)  # noqa: E702


def _zero_coeffs(db, mid, leaf) -> list:
    """The species whose coefficients at ``leaf`` are all zero (the window's
    ``_speciesWithZero*``: a value that does not parse is skipped)."""
    from foamflow.coredb.material_db import MaterialDB
    names = []
    for specie in MaterialDB.getSpecies(mid):
        xpath = MaterialDB.getXPath(specie) + leaf
        try:
            coeffs = [float(n) for n in db.getValue(xpath).split()] if db.exists(xpath) else []
        except ValueError:
            continue
        if not any(coeffs):
            names.append(MaterialDB.getName(specie))
    return names


def _admitted(phase, density, specific, transport, model) -> tuple:
    """The window's ``thermosAdmitted`` without its message box: (admitted,
    the premixed message or '')."""
    from foamflow.base.material.database import materialsBase
    from foamflow.base.material.material import (
        DensitySpecification, MaterialType, Phase, SpecificHeatSpecification, TransportSpecification)
    from foamflow.openfoam.constant.thermophysical_properties import (
        premixedEmittedSpecifications, premixedSelectorThermoType)
    phase = Phase(phase)
    density, specific = DensitySpecification(density), SpecificHeatSpecification(specific)
    transport = TransportSpecification(transport)
    thermo = premixedSelectorThermoType(phase)
    if thermo is None:
        return bool(materialsBase.validateThermos(MaterialType.MIXTURE, phase, density, specific, transport,
                                                  mixtureModel=model)), ''
    density, transport = premixedEmittedSpecifications(phase, density, transport)
    if materialsBase.validateThermos(MaterialType.MIXTURE, phase, density, specific, transport, thermo,
                                     mixtureModel=model):
        return True, ''
    reasons = materialsBase.describeUnsupportedSpecifications(thermo, MaterialType.MIXTURE, density, specific,
                                                              transport)
    return False, ('Premixed combustion (XiFluid) writes this material under '
                   f'{thermo}, and the selection is not one it can hold. ' + ' '.join(reasons)
                   + ' Choose a compatible combination from the list that follows.')


def _chemistry_on(db) -> bool:
    """FF-0179: whether the case builds a chemistryModel -- chemistry switched
    on, or the effective combustion model integrates finite-rate chemistry."""
    from foamflow.coredb.combustion_model_db import CombustionModelDB
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
    from foamflow.openfoam.v13.combustion_registry import CombustionRegistry, effective_combustion_model
    if SpeciesCombustionModelDB.getChemistryParams(db).get('enabled'):
        return True
    try:
        key = CombustionModelDB.getCombustionModel().value
        return CombustionRegistry.instance().uses_chemistry(effective_combustion_model(key, db))
    except Exception:                                  # noqa: BLE001 - as the window
        return False


def set_(mid, settings: dict = None) -> dict:
    from foamflow.base.material.material import SpecificHeatSpecification
    from foamflow.coredb import coredb
    from foamflow.coredb.libdb import DocumentInvalid, ValueException, dbErrorToMessage
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
    db = coredb.CoreDB()
    m = _material(mid, kinds=('mixture',))
    shown = _shown(db, m['mid'])
    settings = dict(settings or {})
    for key in READ_ONLY:
        settings.pop(key, None)
    errors = [FieldError(f'settings.{k}', 'unknown_field', 'not a setting of the Mixture dialog')
              for k in settings if k not in KEYS]
    errors += [FieldError(f'settings.{k}', 'wrong_type', 'a string')
               for k in KEYS if k in settings and not isinstance(settings[k], (str, int, float))
               or k in settings and isinstance(settings[k], bool)]
    if errors:
        raise ValidationFailed(errors=errors)
    s = {**shown, **{k: str(v) for k, v in settings.items()}}
    choices = _choices(shown['phase'])
    species = [x['mid'] for x in shown['species']]
    errors = [FieldError(f'settings.{k}', 'not_a_choice', f'one of {choices[k]}')
              for k in choices if s[k] not in choices[k]]
    if s['primary_specie'] not in species:
        errors.append(FieldError('settings.primary_specie', 'not_a_choice', f'one of the species {species}'))
    if errors:
        raise ValidationFailed(errors=errors)

    # The dialog's checks, outermost first.
    if s['density'] == 'polynomial' and _chemistry_on(db):
        raise _refused('settings.density', 'not_a_choice',
                       'Polynomial density cannot be used with chemistry: reactions sum the '
                       'specie thermo coefficients, which OpenFOAM v13 refuses for icoPolynomial. '
                       'Choose another density model or switch chemistry off.')
    if s['density'] == 'polynomial' and (missing := _zero_coeffs(db, m['mid'], '/density/polynomial')):
        raise _refused('settings.density', 'zero_coefficients',
                       'Polynomial density needs the coefficients of every specie; '
                       'all zero makes the density zero. Enter them for: ' + ', '.join(missing))
    if s['density'] == 'rPolynomial' and (missing := _zero_coeffs(db, m['mid'], '/density/rPolynomial/C')):
        raise _refused('settings.density', 'zero_coefficients',
                       'rPolynomial density needs the coefficients C of every specie; '
                       'all zero makes the density infinite. Enter C for: ' + ', '.join(missing))
    name = s['name'].strip()
    if name != shown['name'] and MaterialDB.isMaterialExists(name):
        raise _refused('settings.name', 'taken', f'Material name "{name}" is already exists.')
    energy = ModelsDB.isEnergyModelOn()
    specific = s['specific_heat'] if energy else SpecificHeatSpecification.CONSTANT.value
    admitted, message = _admitted(shown['phase'], s['density'], specific, s['transport'], s['mixing_model'] or None)
    if not admitted:
        raise ValidationFailed(message or 'the case cannot write this density, specific heat, transport and '
                                          'mixing model combination (the window opens its Thermos chooser)',
                               errors=[FieldError('settings', 'not_a_choice', message or 'not admitted')],
                               reason=NOT_ADMITTED)

    xpath = MaterialDB.getXPath(m['mid'])
    try:
        db.setValue(xpath + '/name', name, 'Name')
        specifications = {'/density/specification': s['density']}
        if energy:
            specifications['/specificHeat/specification'] = s['specific_heat']
        if energy or TurbulenceModelsDB.getModel() != TurbulenceModel.INVISCID:
            specifications['/transport/specification'] = s['transport']
        for sub, value in specifications.items():
            db.setValue(xpath + sub, value)
        db.setValue(xpath + '/mixture/massDiffusivity', s['mass_diffusivity'], 'Mass Diffusivity')
        db.setValue(xpath + '/mixture/primarySpecie', s['primary_specie'])
        model_xpath = xpath + '/mixture/transportModel'
        if not db.exists(model_xpath):
            db.addElementFromString(xpath + '/mixture',
                                    '<transportModel xmlns="https://foamflow.org">multicomponentMixture'
                                    '</transportModel>')
        db.setValue(model_xpath, s['mixing_model'])
        type_xpath = xpath + '/thermoType/type'
        if s['thermo_type']:
            if not db.exists(xpath + '/thermoType'):
                db.addElementFromString(xpath, '<thermoType xmlns="https://foamflow.org"/>')
            if not db.exists(type_xpath):
                db.addElementFromString(xpath + '/thermoType', '<type xmlns="https://foamflow.org"/>')
            db.setValue(type_xpath, s['thermo_type'])
        elif db.exists(type_xpath):
            db.removeElement(type_xpath)
        for specie in MaterialDB.getSpecies(m['mid']):
            for sub, value in specifications.items():
                db.setValue(MaterialDB.getXPath(specie) + sub, value)
    except (ValueException, DocumentInvalid) as exc:
        field = 'settings.name' if 'Name' in dbErrorToMessage(exc) else 'settings.mass_diffusivity'
        raise _refused(field, 'refused', dbErrorToMessage(exc), cause=exc)
    return {'mid': m['mid'], 'name': name}


def operations() -> list:
    mid = Param('mid', 'string', description='the mixture id (mid)')
    return [
        Operation('materials.mixture.get', FAMILY, get, (mid,), result='object',
                  errors=('validation_failed', 'not_found', 'no_case'),
                  description='the Mixture dialog as it shows the mixture: name, density, specific_heat, transport, '
                              'mass_diffusivity, primary_specie, mixing_model, thermo_type ("" derived); phase and '
                              'species are read only', source=DIALOG + '._load'),
        Operation('materials.mixture.set', FAMILY, set_,
                  (mid, Param('settings', 'object', required=False, default={},
                              description='keys of materials.mixture.get; keys left out keep what the dialog shows')),
                  result='object', errors=('validation_failed', 'not_found', 'persistence_failed'), writes=True,
                  transaction='command', refused_while_solver_runs=True,
                  description="one OK of the Mixture dialog: the mixture's name, specifications (also written "
                              'to every specie), mass diffusivity, primary specie, mixing model and thermo package. '
                              'A refusal is validation_failed with reason refused (or thermos_not_admitted) and the '
                              'message the window shows; nothing is kept: {mid, name}; with density incompressiblePerfectGas also notices {compiler}: it always needs a C++ compiler on the run host (v13 ships no pre-built combination with it)',
                  source=DIALOG + '._accept'),
    ]


# FF-0302: the dialog's specification combos list only the specifications the
# phase offers and show the first one for a stored value outside them
# (widgets/python_combo_box.py:29-33); what the dialog shows is now what get
# answers, so an unchanged set equals an unchanged OK instead of a not_a_choice
# refusal of the stored value.
_shown_as_stored = _shown


def _shown(db, mid) -> dict:
    out = _shown_as_stored(db, mid)
    try:
        choices = _choices(out['phase'])
    except ValueError:
        return out
    for key in ('density', 'specific_heat', 'transport'):
        if out[key] not in choices[key] and choices[key]:
            out[key] = choices[key][0]
    return out


_shown.__wrapped__ = _shown_as_stored


# RX1-012 (T8-S9): a polynomial specific heat needs the coefficients of every
# specie, as the polynomial densities above do. v13 hPolynomialThermo evaluates
# Cp = CpCoeffs.value(T) + EquationOfState::Cp (hPolynomialThermoI.H:85), and the
# temperature is found from h by Newton steps that divide by it
# (specie/thermo/thermo/thermoI.H:240, dFdT = Cp): all-zero coefficients make
# Cp = 0 (the gas equations of state add no Cp) and the run stops with sigFpe
# in fluidMulticomponentThermo::New (RX1 rx1_mat-0027). Checked first, in the
# operation the window and an API client both call; the rest of the OK follows.
_set_before_rx1_012 = set_


def set_(mid, settings: dict = None) -> dict:      # noqa: F811
    from foamflow.base.material.material import SpecificHeatSpecification
    from foamflow.coredb import coredb
    from foamflow.coredb.models_db import ModelsDB
    given = (settings or {}).get('specific_heat')
    if given is None or (isinstance(given, str) and not isinstance(given, bool)):
        db = coredb.CoreDB()
        m = _material(mid, kinds=('mixture',))
        specific = given if given is not None else _shown(db, m['mid'])['specific_heat']
        if (ModelsDB.isEnergyModelOn() and specific == SpecificHeatSpecification.POLYNOMIAL.value
                and (missing := _zero_coeffs(db, m['mid'], '/specificHeat/polynomial'))):
            raise _refused('settings.specific_heat', 'zero_coefficients',
                           'Polynomial specific heat needs the coefficients of every specie; all zero makes Cp '
                           'zero, and OpenFOAM v13 divides by Cp when it finds the temperature from the energy '
                           '(thermoI.H:240), so the run stops with a floating-point exception. Enter the Cp '
                           'coefficients for: ' + ', '.join(missing) + ', or choose another specific heat model.')
    return _set_before_rx1_012(mid, settings)


set_.__wrapped__ = _set_before_rx1_012


# T9-R2 job C (appended so no cited line moves, FF-H712): a mixture saved with density
# incompressiblePerfectGas gets the run-host note (v13 ships no pre-built combination with it,
# forGases.H:50-52, so the solver compiles it when it starts, basicThermoTemplates.C:58-63). The
# window shows the same text under its density selector (foamflow/base/material/run_host_compiler.py).
_set_before_t9_ipg = set_


def set_(mid, settings: dict = None) -> dict:      # noqa: F811
    from foamflow.base.material.run_host_compiler import densityRunHostNote
    out = _set_before_t9_ipg(mid, settings)
    try:
        from foamflow.coredb import coredb
        from foamflow.coredb.material_db import MaterialDB
        density = coredb.CoreDB().getValue(MaterialDB.getXPath(out['mid']) + '/density/specification')
    except Exception:                                    # noqa: BLE001 - a note only
        density = (settings or {}).get('density')
    note = densityRunHostNote(density)
    if note:
        out = {**out, 'notices': {'compiler': note}}
    return out


set_.__wrapped__ = _set_before_t9_ipg


# FF-0793 (appended so no cited line moves, FF-H712): judge the density the writer emits
# (thermophysical_properties.emittedDensitySpecification), as the window's thermosAdmitted does.
_admitted_before_ff0793 = _admitted


def _admitted(phase, density, specific, transport, model) -> tuple:  # noqa: F811
    from foamflow.openfoam.constant.thermophysical_properties import emittedDensitySpecification
    return _admitted_before_ff0793(phase, _value_ff0793(emittedDensitySpecification(phase, density)), specific, transport,
                                   model)


def _value_ff0793(spec):
    return getattr(spec, 'value', spec)
