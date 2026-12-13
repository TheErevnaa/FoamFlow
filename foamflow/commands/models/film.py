# -*- coding: utf-8 -*-
"""Thin film, work package S1-6 part D: the Thin Film dialog
(``foamflow/view/setup/models/film_dialog.py``), its Film Boundary dialog and
the film-region extrusion.

The dialog's OK stores, in this order: the film model (off / isothermal /
thermal), the five settings kept as plain leaves under ``/models/filmModels``
(extrude model, simulation type, thermophysical transport model, film patch,
raw overrides) with the laminar model and its coefficients after the
simulation type, and -- with the film on -- the film's params, fields,
thermal, material, interactions and numerics sections (the dicts the
``ModelsDB.setFilm*`` setters take) and the film BC of every patch of the
Boundaries table.

``models.film.save``                    the dialog's OK, in one transaction
``models.film.validate``                the Diagnostics preflight of the dialog's settings (nothing is kept)
``models.film.extrude_settings.save``   the extrusion's settings and its extrudeToRegionMeshDict
                                        (written just before extrudeToRegionMesh runs)
``models.film.region.carry``            the unnamed region's settings follow it to its new name
                                        (after the extrusion named it)
``models.film.patch_defaults.apply``    the film patches the extrusion created get their role's
                                        defaults (a patch whose film BC was changed keeps it)
"""
from __future__ import annotations

from ..errors import FieldError, PreconditionFailed, ValidationFailed

FILM = '/models/filmModels'
MODELS = ('off', 'isothermal', 'thermal')
# the settings in the order the dialog stores them; the laminar model follows the simulation type
SETTINGS = ('region/extrudeModel', 'momentumTransport/simulationType', 'thermal/thermophysicalTransportModel',
            'isothermal/filmPatch', 'expert/rawOverrides')
SECTIONS = ('params', 'fields', 'thermal', 'material', 'interactions', 'numerics')


# ---------------------------------------------------------------------------- plain values
def function1_to_plain(f) -> dict:
    """A Function1 (sigma(T) of the film material) as a JSON value."""
    return {'type': f.type.value, 'params': dict(f.params or {}),
            'table': [list(row) for row in (f.table or [])],
            'children': {k: function1_to_plain(v) for k, v in (f.children or {}).items()}}


def function1_from_plain(value, path='material.surfaceTensionFunction'):
    from foamflow.base.function1 import Function1, Function1Type
    if not isinstance(value, dict):
        raise ValidationFailed(f'{path}: an object is expected',
                               errors=[FieldError(path, 'wrong_type', f'{path}: an object is expected', reason='invalid_type')])
    unknown = set(value) - {'type', 'params', 'table', 'children'}
    if unknown:
        raise ValidationFailed(f'{path}: unknown keys {sorted(unknown)}',
                               errors=[FieldError(path, 'unknown_field', f'{path}: unknown keys {sorted(unknown)}', reason='unknown')])
    try:
        kind = Function1Type(value.get('type', 'constant'))
    except ValueError:
        raise ValidationFailed(f'{path}.type: unknown Function1 type {value.get("type")!r}',
                               errors=[FieldError(path + '.type', 'not_a_choice', 'unknown Function1 type', reason='invalid_choice')])
    return Function1(kind, dict(value.get('params') or {}), [tuple(r) for r in value.get('table') or []],
                     {k: function1_from_plain(v, f'{path}.children.{k}')
                      for k, v in (value.get('children') or {}).items()})


def sections_to_plain(sections: dict) -> dict:
    """The dialog's film sections (``FilmDialog._writeParamsToDb``) as JSON values."""
    out = {k: dict(v) for k, v in sections.items()}
    material = out.get('material')
    if material and material.get('surfaceTensionFunction') is not None:
        material['surfaceTensionFunction'] = function1_to_plain(material['surfaceTensionFunction'])
    return out


def _material_from_plain(material):
    if material and isinstance(material.get('surfaceTensionFunction'), dict):
        material = dict(material)
        material['surfaceTensionFunction'] = function1_from_plain(material['surfaceTensionFunction'])
    return material


# ---------------------------------------------------------------------------- checks
def raw_overrides_problem(settings: dict):
    from foamflow.openfoam.raw_dict_text import raw_dict_problem
    return raw_dict_problem((settings or {}).get('expert/rawOverrides', ''))


def film_region_left(db, model: str, film_region_name: str = None):
    """FA-A40-12: Off on a multi-region case that still holds the film mesh
    region would solve that region as a fluid. The region's name, else None."""
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.region_db import RegionDB
    if model != 'off' or not RegionDB.isMultiRegion() or not ModelsDB.isFilmModelOn():
        return None
    name = (film_region_name or '').strip()
    if not name:
        try:
            name = ModelsDB.getFilmParams().get('filmRegionName') or ''
        except (LookupError, ValueError, TypeError):
            name = ''
    name = name or 'film'
    return name if name in db.getRegions() else None


def _check_settings(settings):
    unknown = set(settings or {}) - set(SETTINGS) - {'laminarModel', 'laminarCoeffs'}
    if unknown:
        raise ValidationFailed(f'settings: unknown keys {sorted(unknown)}',
                               errors=[FieldError('settings', 'unknown_field', f'unknown keys {sorted(unknown)}', reason='unknown')])
    if problem := raw_overrides_problem(settings):
        message = f'Raw overrides: {problem}.'
        raise ValidationFailed(message, errors=[FieldError('settings.expert/rawOverrides', 'schema_refused', message, reason='invalid')])


def _check_boundaries(boundaries):
    for i, row in enumerate(boundaries or []):
        if not isinstance(row, dict) or set(row) != {'bcid', 'data'} or isinstance(row['bcid'], bool)                 or not isinstance(row['bcid'], int) or not isinstance(row['data'], dict):
            message = f'boundaries[{i}]: expected {{bcid: integer, data: object}}'
            raise ValidationFailed(message, errors=[FieldError(f'boundaries[{i}]', 'wrong_type', message, reason='type')])


# ---------------------------------------------------------------------------- operations
def _store_sections(db, sections: dict):
    from foamflow.coredb.models_db import ModelsDB
    setters = {'params': ModelsDB.setFilmParams, 'fields': ModelsDB.setFilmFields,
               'thermal': ModelsDB.setFilmThermal, 'material': ModelsDB.setFilmMaterial,
               'interactions': ModelsDB.setFilmInteractions, 'numerics': ModelsDB.setFilmNumerics}
    for key in SECTIONS:
        if sections.get(key) is not None:
            value = _material_from_plain(sections[key]) if key == 'material' else sections[key]
            setters[key](value, db=db)


def save(model: str, settings: dict = None, params: dict = None, fields: dict = None, thermal: dict = None,
         material: dict = None, interactions: dict = None, numerics: dict = None, boundaries: list = None,
         film_region_name: str = None) -> dict:
    """FilmDialog._accept. With the film off only the model and the settings
    are stored (the sections and boundaries are not read)."""
    from foamflow.coredb import coredb
    from foamflow.coredb.models_db import FilmModel, ModelsDB
    from foamflow.openfoam.v13 import film_laminar_models as flm
    settings = settings or {}
    _check_settings(settings)
    _check_boundaries(boundaries)
    db = coredb.CoreDB()
    if (left := film_region_left(db, model, film_region_name)) is not None:
        raise PreconditionFailed(
            f'The case still has the film region "{left}". With the film Off it would be solved as a fluid '
            'region. Keep a film mode, or remove the film region from the mesh first.',
            reason='film_region_present', region=left)
    ModelsDB.setFilmModel(FilmModel(model), db=db)
    for key in SETTINGS:
        if key in settings:
            db.setValue(f'{FILM}/{key}', str(settings[key]))   # FA-A56-13: a missing leaf is a save error
        if key == 'momentumTransport/simulationType' and 'laminarModel' in settings:
            flm.save(db, settings['laminarModel'], settings.get('laminarCoeffs') or {})
    written = 0
    if model != 'off':
        _store_sections(db, {'params': params, 'fields': fields, 'thermal': thermal, 'material': material,
                             'interactions': interactions, 'numerics': numerics})
        for row in boundaries or []:
            ModelsDB.setFilmBoundary(row['bcid'], row['data'], db=db)
            written += 1
    return {'model': model, 'boundaries': written}


def validate(model: str, params: dict = None, fields: dict = None, thermal: dict = None, material: dict = None,
             interactions: dict = None, numerics: dict = None) -> dict:
    """FilmDialog._run_preflight_audit: the model and (film on) the sections
    stored in a transaction that is always rolled back, then the thin-film
    validation. ``errors`` is its text, one problem per line ('' = passed)."""
    from foamflow.coredb import coredb
    from foamflow.coredb.coredb import Cancel
    from foamflow.coredb.models_db import FilmModel, ModelsDB
    from foamflow.openfoam.validation.thin_film_validator import validate_thin_film
    errors = ''
    with coredb.CoreDB() as db:   # a dry run: CoreDB.__exit__ rolls back and swallows the Cancel
        ModelsDB.setFilmModel(FilmModel(model), db=db)
        if model != 'off':
            _store_sections(db, {'params': params, 'fields': fields, 'thermal': thermal, 'material': material,
                                 'interactions': interactions, 'numerics': numerics})
        errors = validate_thin_film()
        raise Cancel()
    return {'errors': errors or ''}


def save_extrude_settings(params: dict, source_region: str) -> dict:
    """FilmDialog.runExtrudeNow's dict writer: the extrusion's settings into the
    film params, then system/<source>/extrudeToRegionMeshDict from them."""
    from foamflow.coredb import coredb
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.openfoam.system.extrude_to_region_mesh_dict import ExtrudeToRegionMeshDict
    ModelsDB.setFilmParams(params, db=coredb.CoreDB())
    # the dict reads the settings just stored (systemDict.C:82-83; FILM-F1: an
    # unnamed region has its name by now)
    ExtrudeToRegionMeshDict(source_region).build().write()
    return {'source_region': source_region, 'film_region': params.get('filmRegionName', '')}


def carry_region(name: str) -> dict:
    """FILM-F1 (film_dialog._carryUnnamedRegionTo): the unnamed region's stored
    settings that the mesh reload keeps (they live outside /regions) follow the
    region to ``name``: the solidification / melting entries and the film's
    primary region name."""
    from dataclasses import replace
    from foamflow.coredb import coredb
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.solidification_db import SolidificationDB
    db = coredb.CoreDB()
    entries = SolidificationDB.entries(db)
    moved = sum(1 for e in entries if e.region == '')
    if moved:
        SolidificationDB._store(db, [replace(e, region=name) if e.region == '' else e for e in entries])
    ModelsDB.setFilmParams({'primaryRegionName': name}, db=db)
    return {'region': name, 'solidification_entries': moved}


def apply_patch_defaults(film: str) -> dict:
    """FILM-F5 / F7 (FilmDialog._applyFilmPatchDefaults): after the reload the
    film patches get the defaults of their role (film_extrude.filmPatchDefaults);
    a patch whose film BC is no longer all FoamFlow defaults keeps it."""
    from foamflow.coredb import coredb
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.openfoam.file_system import FileSystem
    from foamflow.services import film_extrude as fe
    defaults = fe.filmPatchDefaults(FileSystem.caseRoot(), film)
    db = coredb.CoreDB()
    if not defaults or film not in db.getRegions():
        return {'patches': []}
    done = []
    for bcid, name, _ in db.getBoundaryConditions(film):
        if name in defaults and fe.isUntouchedFilmBoundary(ModelsDB.getFilmBoundary(bcid)):
            ModelsDB.setFilmBoundary(bcid, defaults[name], db=db)
            done.append(name)
    return {'patches': done}


def operations() -> list:
    from ..operations import Operation, Param
    src = 'foamflow/view/setup/models/film_dialog.py '
    section = 'the dict ModelsDB.setFilm{0} takes (as the dialog builds it); left out keeps the stored one'
    sections = [Param(name, 'object', required=False, nullable=True,
                      description=section.format(name.capitalize()) + (
                          '; surfaceTensionFunction is a Function1 {type, params, table, children}'
                          if name == 'material' else ''))
                for name in SECTIONS]
    model = Param('model', 'string', choices=MODELS, description='the film model')
    return [
        Operation('models.film.save', 'models', save,
                  (model,
                   Param('settings', 'object', required=False, nullable=True,
                         description='leaves under /models/filmModels by relative path ('
                                     + ', '.join(SETTINGS) + '), plus laminarModel and laminarCoeffs '
                                     '(film_laminar_models.save); a key left out is not written'),
                   *sections,
                   Param('boundaries', 'array', required=False, nullable=True,
                         schema={'type': 'array', 'items': {
                             'type': 'object', 'required': ['bcid', 'data'], 'additionalProperties': False,
                             'properties': {'bcid': {'type': 'integer'}, 'data': {'type': 'object'}}}},
                         description='[{bcid, data}]: the film BC of each patch (ModelsDB.setFilmBoundary)'),
                   Param('film_region_name', 'string', required=False, nullable=True,
                         description='the film region name the dialog shows (the Off refusal); left out: '
                                     'the stored one')),
                  result='object', errors=('validation_failed', 'precondition_failed', 'no_case',
                                           'persistence_failed'),
                  description='{model, boundaries}: the dialog OK in one transaction; Off on a multi-region '
                              'case that still has the film region is refused (precondition_failed, reason '
                              'film_region_present); bad raw overrides are validation_failed',
                  writes=True, transaction='command', source=src + 'FilmDialog._accept'),
        Operation('models.film.validate', 'models', validate, (model, *sections), result='object',
                  errors=('validation_failed', 'no_case'),
                  description="{errors}: the preflight of the dialog's settings ('' = passed); nothing is kept",
                  source=src + 'FilmDialog._run_preflight_audit'),
        Operation('models.film.extrude_settings.save', 'models', save_extrude_settings,
                  (Param('params', 'object', description='film params of the extrusion (meshMode, nLayers, '
                                                         'thickness, sourcePatches, filmRegionName and the '
                                                         'created-patch entries)'),
                   Param('source_region', 'string', description="the region extruded from ('' unnamed)")),
                  result='object', errors=('validation_failed', 'no_case', 'persistence_failed'),
                  description='{source_region, film_region}: the settings stored, then '
                              'system/<source>/extrudeToRegionMeshDict written from them',
                  writes=True, transaction='command', source=src + 'FilmDialog.runExtrudeNow (writeDict)'),
        Operation('models.film.region.carry', 'models', carry_region,
                  (Param('name', 'string', description='the name the unnamed region was given'),),
                  result='object', errors=('validation_failed', 'no_case', 'persistence_failed'),
                  description='{region, solidification_entries}: the unnamed region\'s settings kept outside '
                              '/regions follow it to its new name',
                  writes=True, transaction='command', source=src + '_carryUnnamedRegionTo'),
        Operation('models.film.patch_defaults.apply', 'models', apply_patch_defaults,
                  (Param('film', 'string', description='the film region'),),
                  result='object', errors=('validation_failed', 'no_case', 'persistence_failed'),
                  description='{patches}: the film patches given their role defaults',
                  writes=True, transaction='command', source=src + 'FilmDialog._applyFilmPatchDefaults'),
    ]


# T9-O2 (step O): op-level carrier of U-FILM-LTS. A thin film on a single-region case runs the standalone
# isothermalFilm / film module, which builds no rDeltaT (applications/modules/isothermalFilm and film hold
# no setRDeltaT, unlike fluid/setRDeltaT.C), and localEuler looks rDeltaT up with no fallback
# (src/finiteVolume/finiteVolume/ddtSchemes/localEulerDdtScheme/localEulerDdt.C:44-53). The save that makes
# the case a standalone film under a localEuler ddt refuses itself with generation's text
# (case_generator.filmTimeSchemeError) and keeps nothing.
from ..save_rules import carries as _carries  # noqa: E402

save = _carries('models.film.save', 'U-FILM-LTS', 'U-O2-FILM-FV-MODELS')(save)


# AB1.C2-FIX round 3 G4 / NEW-G2-7 (owner decision 2026-12-07 ~09:05): the film save is the operation that chooses
# the film region's module, so a save that leaves the film Isothermal while it couples temperature with a solid
# region is refused -- also on a project that already held the pair (the save rule U-REGION-MODULE-COUPLING
# refuses the boundary / material saves that complete it, and Generate refuses it as the backstop). One rule
# function: coredb/region_solver_rule.isothermal_film_solid_refusals (v13 citations there). The refusal carries the
# remedy {operation, params, label}: the same save with model 'thermal'. Nothing is switched here; nothing is kept.
import functools as _functools  # noqa: E402

_saveBeforeIsothermalSolidCheck = save


def isothermal_film_solid_refusal(model: str):
    """The refusal (ValidationFailed) a film save with ``model`` meets on the store as it is now, or None."""
    if model != 'isothermal':
        return None
    from foamflow.coredb import region_solver_rule as rsr
    texts = rsr.isothermal_film_solid_refusals()
    if not texts:
        return None
    message = texts[0]
    return ValidationFailed(message, errors=[FieldError('model', 'cross_field', message,
                                                        reason=rsr.ISOTHERMAL_FILM_SOLID_REASON)],
                            reason=rsr.ISOTHERMAL_FILM_SOLID_REASON, remedy=dict(rsr.SWITCH_TO_THERMAL_FILM),
                            couplings=[list(p) for p in rsr.isothermal_film_solid_couplings()])


@_functools.wraps(_saveBeforeIsothermalSolidCheck)
def save(model: str, *args, **kwargs) -> dict:  # noqa: F811 - NEW-G2-7
    out = _saveBeforeIsothermalSolidCheck(model, *args, **kwargs)
    refused = isothermal_film_solid_refusal(model)
    if refused is not None:
        raise refused                                   # the command transaction rolls the writes back
    return out


# AB1.C2-FIX round 3 G6 / G4-1 (owner decision 2026-12-07 ~11:50): the same refusal when the Isothermal film couples
# temperature with a FLUID region (coredb/region_solver_rule.isothermal_film_fluid_refusals, v13 citations there).
# Its own reason, the same remedy (the save with model 'thermal'). A solid coupling is refused first (G4 layer).
_saveBeforeIsothermalFluidCheck = save


def isothermal_film_fluid_refusal(model: str):
    """The refusal (ValidationFailed) a film save with ``model`` meets for a fluid coupling, or None."""
    if model != 'isothermal':
        return None
    from foamflow.coredb import region_solver_rule as rsr
    texts = rsr.isothermal_film_fluid_refusals()
    if not texts:
        return None
    message = texts[0]
    return ValidationFailed(message, errors=[FieldError('model', 'cross_field', message,
                                                        reason=rsr.ISOTHERMAL_FILM_FLUID_REASON)],
                            reason=rsr.ISOTHERMAL_FILM_FLUID_REASON, remedy=dict(rsr.SWITCH_TO_THERMAL_FILM),
                            couplings=[list(p) for p in rsr.isothermal_film_fluid_couplings()])


@_functools.wraps(_saveBeforeIsothermalFluidCheck)
def save(model: str, *args, **kwargs) -> dict:  # noqa: F811 - G4-1
    out = _saveBeforeIsothermalFluidCheck(model, *args, **kwargs)
    refused = isothermal_film_fluid_refusal(model)
    if refused is not None:
        raise refused                                   # the command transaction rolls the writes back
    return out


# Item 24 (owner 2026-12-08): the Film Wall / Film Surface Patches of an imported film mesh are wired
# (Boundary.build types them, film_patch_types). The save refuses lists v13 cannot use, on the store as
# the save leaves it: a patch in both lists, more than one film surface patch (isothermalFilm.C:101-112),
# and, once the film region is in the case, a name that is not one of its patches. Generate refuses the
# rest (no film wall faces, isothermalFilm.C:74-89). Nothing is kept on a refusal.
_saveBeforeFilmPatchListCheck = save


def film_patch_list_refusal(model: str):
    """The refusal (ValidationFailed) of the stored film patch lists, or None."""
    if model == 'off':
        return None
    from foamflow.coredb import coredb
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.openfoam.polymesh import film_patch_types as fpt
    db = coredb.CoreDB()
    params = ModelsDB.getFilmParams()   # the editable singleton, as every caller outside models_db
    rname = fpt.filmRegion(params, db.getRegions())
    names = None if rname is None else [name for _bcid, name, _t in db.getBoundaryConditions(rname)]
    problems = fpt.listProblems(params, names, rname)
    if not problems:
        return None
    message = '\n'.join(text for _key, text in problems)
    return ValidationFailed(message, errors=[FieldError(f'params.{key}', 'schema_refused', text,
                                                        reason='film_patch_list')
                                             for key, text in problems],
                            reason='film_patch_list')


@_functools.wraps(_saveBeforeFilmPatchListCheck)
def save(model: str, *args, **kwargs) -> dict:  # noqa: F811 - item 24
    out = _saveBeforeFilmPatchListCheck(model, *args, **kwargs)
    refused = film_patch_list_refusal(model)
    if refused is not None:
        raise refused                                   # the command transaction rolls the writes back
    return out
