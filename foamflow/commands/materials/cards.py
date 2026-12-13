# -*- coding: utf-8 -*-
"""The Materials page, its cards and the Add Material dialog (S3-2):
``foamflow/view/setup/materials/material_page.py`` (remove a material),
``mixture_card.py`` (remove a specie), ``material_add_dialog.py`` (the classic
quick add, Create Mixture), ``new_material_controls.py`` (New Material) and
``material_add_case.py`` (Add to case from the material library).

* ``materials.list`` -- the page's cards: every material, a mixture with its
  species and primary specie;
* ``materials.remove_plan`` / ``materials.remove`` -- the card's Remove (a
  mixture goes with its species);
* ``materials.species.remove_plan`` / ``materials.species.remove`` -- a
  specie card's Remove on a mixture card;
* ``materials.add`` -- Add of the classic list (materials, or species of a
  mixture);
* ``materials.mixture.create`` -- Create Mixture;
* ``materials.create_blank`` -- New Material;
* ``materials.library.add`` -- Add to case of a library entry.

A refusal the window shows in a message box is ``validation_failed`` with
reason ``refused`` and the box text as the message; nothing is kept.
"""
from __future__ import annotations

from ..errors import FieldError, NotFound, PreconditionFailed, ValidationFailed
from ..operations import Operation, Param

FAMILY = 'materials'
REFUSED = 'refused'
PAGE = 'foamflow.view.setup.materials.material_page.MaterialPage'
MIXTURE_CARD = 'foamflow.view.setup.materials.mixture_card.MixtureCard'
ADD_DIALOG = 'foamflow.view.setup.materials.material_add_dialog.MaterialAddDialog'
NEW_MATERIAL = 'foamflow.view.setup.materials.new_material_controls.NewMaterialControls'
ADD_CASE = 'foamflow.view.setup.materials.material_add_case.AddToCaseController'
PHASES = ('gas', 'liquid', 'solid')
LIBRARY_PHASES = ('gas', 'liquid')

LAST_MATERIAL = 'At least one material is required and cannot be removed.'
LAST_SPECIE = 'At least one specie is required and cannot be removed.'
ONLY_FLUIDS = 'Only fluid materials can be mixed.'
SAME_PHASE = 'Only materials of the same phase can be mixed.'
SPECIES_ONLY = 'Only NASA gas species can be added to a mixture.'


def _refused(field, code, message, cause=None):
    from .vocabulary import refusal; return refusal(field, code, message, cause=cause, reason=REFUSED)  # noqa: E702


def _material(mid, field='mid', kinds=('nonmixture', 'mixture')):
    from foamflow.coredb.material_db import MaterialDB
    for m, name, type_, phase in MaterialDB.getMaterials():
        if m == str(mid):
            if type_ not in kinds:
                raise ValidationFailed(errors=[FieldError(field, 'not_a_choice', f'material {mid} is a {type_}')])
            return {'mid': m, 'name': name, 'type': type_, 'phase': phase}
    raise NotFound(f'no material {mid}', field=field)


def _specie(mid):
    from foamflow.coredb.material_db import MaterialDB
    from ..transaction import require_case
    db = require_case()
    xpath = MaterialDB.getXPath(str(mid))
    if not db.exists(xpath):
        raise NotFound(f'no specie {mid}', field='mid')
    if db.getValue(xpath + '/type') != 'specie':
        raise ValidationFailed(errors=[FieldError('mid', 'not_a_choice', f'material {mid} is not a specie')])
    mixture = db.getValue(xpath + '/specie/mixture')
    return {'mid': str(mid), 'name': MaterialDB.getName(str(mid)), 'mixture': mixture}


# ------------------------------------------------------------------ list
def list_() -> list:
    from foamflow.coredb.material_db import MaterialDB
    from ..transaction import require_case
    db = require_case()
    out = []
    for mid, name, type_, phase in MaterialDB.getMaterials():
        if type_ == 'specie':
            continue
        row = {'mid': mid, 'name': name, 'type': type_, 'phase': phase}
        if type_ == 'mixture':
            row['species'] = [{'mid': s, 'name': n} for s, n in MaterialDB.getSpecies(mid).items()]
            row['primary_specie'] = db.getValue(MaterialDB.getXPath(mid) + '/mixture/primarySpecie')
        out.append(row)
    return out


# ------------------------------------------------------------------ remove
def remove_plan(mid) -> dict:
    from foamflow.coredb.material_db import MaterialDB
    from ..transaction import require_case
    require_case()
    m = _material(mid)
    removes = [m['mid']] + (list(MaterialDB.getSpecies(m['mid'])) if m['type'] == 'mixture' else [])
    return {'mid': m['mid'], 'name': m['name'], 'removes': removes}


def remove(mid) -> dict:
    from foamflow.coredb import coredb
    from foamflow.coredb.configurations import ConfigurationException
    from foamflow.coredb.material_db import MaterialDB
    m = _material(mid)
    if len([1 for *_x, type_, _p in MaterialDB.getMaterials() if type_ != 'specie']) < 2:
        raise _refused('mid', 'last_material', LAST_MATERIAL)
    plan = remove_plan(mid)
    try:
        MaterialDB.removeMaterial(coredb.CoreDB(), m['mid'])
    except ConfigurationException as ex:
        raise _refused('mid', 'in_use', str(ex), cause=ex)
    return {'removed': plan['removes']}


def species_remove_plan(mid) -> dict:
    from foamflow.coredb.material_db import MaterialDB
    s = _specie(mid)
    primary = coredb_value(MaterialDB.getXPath(s['mixture']) + '/mixture/primarySpecie')
    rest = [m for m in MaterialDB.getSpecies(s['mixture']) if m != s['mid']]
    return {'mid': s['mid'], 'name': s['name'], 'mixture': s['mixture'],
            'primary_specie': (rest[0] if rest else None) if primary == s['mid'] else primary}


def coredb_value(xpath):
    from foamflow.coredb import coredb
    return coredb.CoreDB().getValue(xpath)


def species_remove(mid) -> dict:
    from foamflow.coredb import coredb
    from foamflow.coredb.configurations import ConfigurationException
    from foamflow.coredb.material_db import MaterialDB
    s = _specie(mid)
    if len(MaterialDB.getSpecies(s['mixture'])) < 2:
        raise _refused('mid', 'last_specie', LAST_SPECIE)
    try:
        MaterialDB.removeSpecie(coredb.CoreDB(), s['mid'])
    except ConfigurationException as ex:
        raise _refused('mid', 'in_use', str(ex), cause=ex)
    return {'removed': s['mid'], 'mixture': s['mixture'],
            'primary_specie': coredb_value(MaterialDB.getXPath(s['mixture']) + '/mixture/primarySpecie')}


# ------------------------------------------------------------------ add (classic list)
def _database(phase=None) -> dict:
    from foamflow.base.material.database import materialsBase
    return {name: values['phase'] for name, values in materialsBase.getMaterials().items()
            if phase is None or values['phase'] == phase}


def _names(names, phase=None) -> list:
    offered = _database(phase)
    if not isinstance(names, list) or not names:
        raise ValidationFailed(errors=[FieldError('names', 'missing', 'at least one material of the list')])
    errors = [FieldError(f'names[{i}]', 'not_a_choice', f'{n!r} is not a material of the list'
                         + (f' of phase {phase}' if phase else ''))
              for i, n in enumerate(names) if n not in offered]
    if errors:
        raise ValidationFailed(errors=errors)
    return list(dict.fromkeys(names))                  # the order given (the window: the selection order)


def add(names, mixture=None) -> dict:
    from foamflow.coredb import coredb
    from foamflow.coredb.material_db import MaterialDB
    db = coredb.CoreDB()
    if mixture is not None:
        m = _material(mixture, 'mixture', kinds=('mixture',))
        chosen = _names(names, m['phase'])
        return {'type': 'specie', 'mids': [MaterialDB.addSpecie(db, n, m['mid']) for n in chosen]}
    chosen = _names(names)
    return {'type': 'nonmixture', 'mids': [MaterialDB.addNonMixture(db, n) for n in chosen]}


def mixture_create(names) -> dict:
    from foamflow.coredb import coredb
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.models_db import ModelsDB
    db = coredb.CoreDB()
    if not ModelsDB.isSpeciesModelOn(db):
        raise PreconditionFailed('Create Mixture is offered only while the species model is on',
                                 reason='species_model_off')
    chosen = _names(names)
    phases = _database()
    first = phases[chosen[0]]
    for i, n in enumerate(chosen):
        if phases[n] == 'solid':
            raise _refused(f'names[{i}]', 'not_a_choice', ONLY_FLUIDS)
        if phases[n] != first:
            raise _refused(f'names[{i}]', 'not_a_choice', SAME_PHASE)
    return {'type': 'mixture', 'mids': [MaterialDB.addMixture(db, 'mixture', chosen)]}


def create_blank(phase, name=None) -> dict:
    from foamflow.base.material.material import Phase
    from foamflow.coredb import coredb
    from foamflow.coredb.material_templates import addBlankMaterial
    return {'type': 'nonmixture', 'mids': [addBlankMaterial(coredb.CoreDB(), Phase(phase), name)]}


# ------------------------------------------------------------------ add to case (library)
def _entry(key):
    from foamflow.base.material.library import default_catalog
    if not (isinstance(key, list) and len(key) == 2 and all(isinstance(k, str) for k in key)):
        raise ValidationFailed(errors=[FieldError('key', 'wrong_type', '[source, name] of a library entry')])
    catalog = default_catalog()
    item = next((i for i in catalog.items() if tuple(i.key) == tuple(key) and i.source != 'classic'), None)
    if item is None:
        raise NotFound(f'no library entry {key}', field='key')
    return catalog, catalog.load_entry(item)


def library_add(key, tmin=None, tmax=None, pressure=101325.0, phase=None, humidity=50.0, density=None,
                for_pcm=False, fraction=None, models=None, mixture=None) -> dict:
    from foamflow.base.material.library import addcase
    from foamflow.coredb import coredb
    from foamflow.coredb import material_library_add as L
    catalog, entry = _entry(key)
    window = addcase.default_window(entry)
    window = addcase.OperatingWindow(window.Tmin if tmin is None else float(tmin),
                                     window.Tmax if tmax is None else float(tmax), float(pressure))
    prefer = {}
    for category, model_key in (models or {}).items():
        model = next((m for m in entry.models(fraction=fraction) if m.key == model_key), None)
        if model is None:
            raise ValidationFailed(errors=[FieldError(f'models.{category}', 'not_a_choice',
                                                      f'{model_key!r} is not a usable model of this entry')])
        prefer[category] = model
    try:
        from foamflow.openfoam.feature_availability import solver_family
        context = addcase.CaseContext(constantOnly=(solver_family() == 'incompressible'))
    except Exception:                                  # noqa: BLE001 - as the window
        context = addcase.CaseContext()
    try:
        spec = addcase.build_spec(entry, window, phase=phase, fraction=fraction, humidity=float(humidity) / 100.0,
                                  density=density if density else None, context=context,
                                  catalog_version=getattr(catalog, 'library_version', None), prefer=prefer,
                                  for_pcm=bool(for_pcm))
    except addcase.LibraryAddError as exc:
        raise _refused('key', 'not_addable', str(exc), cause=exc)
    db = coredb.CoreDB()
    if mixture is not None:
        _material(mixture, 'mixture', kinds=('mixture',))
        if spec.mtype != 'specie':
            raise _refused('key', 'not_a_choice', SPECIES_ONLY)
        mids, kind = [L.addLibraryMaterial(db, spec, mixtureID=str(mixture))], 'specie'
    elif spec.mtype == 'specie':
        mids, kind = [L.addLibrarySpecies(db, [spec], 'mixture')], 'mixture'
    else:
        mids, kind = [L.addLibraryMaterial(db, spec)], 'nonmixture'
    return {'type': kind, 'mids': mids, 'warnings': list(spec.warnings)}


# ------------------------------------------------------------------ operations
def operations() -> list:
    mid = Param('mid', 'string', description='the material id (mid)')
    common = dict(writes=True, transaction='command', refused_while_solver_runs=True)
    return [
        Operation('materials.list', FAMILY, list_, (), result='array', errors=('no_case',),
                  description="the page's cards: {mid, name, type, phase}, a mixture with species [{mid, name}] "
                              'and primary_specie', source=PAGE + '._load'),
        Operation('materials.remove_plan', FAMILY, remove_plan, (mid,), result='object',
                  errors=('validation_failed', 'not_found', 'no_case'),
                  description='what materials.remove would delete: {mid, name, removes} (a mixture with its '
                              'species)', source=PAGE + '._remove'),
        Operation('materials.remove', FAMILY, remove, (mid,), result='object',
                  errors=('validation_failed', 'not_found'), destructive=True, plan_op='materials.remove_plan',
                  description="a card's Remove: the material (a mixture with its species) and what refers to "
                              'it. The last material, or one a region uses, is validation_failed with reason '
                              'refused and the message the window shows: {removed}',
                  source=PAGE + '._remove', **common),
        Operation('materials.species.remove_plan', FAMILY, species_remove_plan, (mid,), result='object',
                  errors=('validation_failed', 'not_found', 'no_case'),
                  description='what materials.species.remove would delete: {mid, name, mixture, primary_specie '
                              '(the primary specie after the removal)}', source=MIXTURE_CARD + '._removeSpecie'),
        Operation('materials.species.remove', FAMILY, species_remove, (mid,), result='object',
                  errors=('validation_failed', 'not_found'), destructive=True,
                  plan_op='materials.species.remove_plan',
                  description="a specie card's Remove on a mixture card (the last specie is refused): "
                              '{removed, mixture, primary_specie}', source=MIXTURE_CARD + '._removeSpecie',
                  **common),
        Operation('materials.add', FAMILY, add,
                  (Param('names', 'array', description='names of the classic material list (FoamFlow classic)'),
                   Param('mixture', 'string', required=False, default=None,
                         description='a mixture mid: the names become its species (its phase only)')),
                  result='object', errors=('validation_failed', 'not_found'),
                  description='Add of the classic list, in the order given: {type, mids}',
                  source=ADD_DIALOG + '._addMaterials', **common),
        Operation('materials.mixture.create', FAMILY, mixture_create,
                  (Param('names', 'array', description='names of the classic list; the first is the primary '
                                                       'specie'),),
                  result='object', errors=('validation_failed', 'precondition_failed'),
                  description='Create Mixture (species model on; fluids of one phase): {type, mids}',
                  source=ADD_DIALOG + '._createMixture', **common),
        Operation('materials.create_blank', FAMILY, create_blank,
                  (Param('phase', 'string', choices=PHASES, description='the phase template'),
                   Param('name', 'string', required=False, default=None,
                         description='the name (default: the template name, made unique)')),
                  result='object', errors=('validation_failed',),
                  description='New Material: a blank non-mixture material from the phase template: {type, mids}',
                  source=NEW_MATERIAL + '.create', **common),
        Operation('materials.library.add', FAMILY, library_add,
                  (Param('key', 'array', description='[source, name] of a library entry (shipped or user)'),
                   Param('tmin', 'number', required=False, default=None,
                         description='operating window T min [K] (default: the entry default)'),
                   Param('tmax', 'number', required=False, default=None, description='operating window T max [K]'),
                   Param('pressure', 'number', required=False, default=101325.0, description='pressure [Pa]'),
                   Param('phase', 'string', required=False, default=None, choices=(None,) + LIBRARY_PHASES,
                         description='the phase (default automatic)'),
                   Param('humidity', 'number', required=False, default=50.0,
                         description='relative humidity [%] (humid air)'),
                   Param('density', 'number', required=False, default=None,
                         description='density [kg/m3] of a solid the library holds none for'),
                   Param('for_pcm', 'boolean', required=False, default=False,
                         description='for solidification / melting (an entry with a complete solid-liquid block)'),
                   Param('fraction', 'number', required=False, default=None, description='solution fraction'),
                   Param('models', 'object', required=False, default=None,
                         description='{eos | thermo | transport: model key} preferred (default: the library '
                                     'choice over the window)'),
                   Param('mixture', 'string', required=False, default=None,
                         description='a mixture mid: the entry (a gas species) becomes its specie')),
                  result='object', errors=('validation_failed', 'not_found'),
                  description='Add to case of a library entry over an operating window; an entry the window '
                              'refuses is validation_failed with reason refused and its message: '
                              '{type, mids, warnings}', source=ADD_CASE + '.addSelection', **common),
    ]
