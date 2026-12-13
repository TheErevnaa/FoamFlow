# -*- coding: utf-8 -*-
"""The user's own material files (S3-2 remainder), not the case:

* the "My library" manager (``user_library_dialog.UserLibraryDialog``,
  opened from the Materials page, the Add Material dialog and the library
  browser): ``materials.user_library.list | get | update | duplicate |
  delete_plan | delete | export | import_entry``;
* "Save to My Library" of a case material (``SaveToLibraryDialog`` opened by
  the Material dialog): ``materials.user_library.save_preview`` and
  ``materials.user_library.save_material``;
* the classic material database (``material_database_dialog`` with
  ``materials_import_dialog``): ``materials.database.get | set | export |
  import_file``. The dialog edits a copy (deletes, imports) and writes it on
  OK; ``import_file`` answers the copy after an import, ``set`` is the OK.

Every write goes to the user's library folder or the classic database file
through the same library functions the dialogs call. A refusal is
``validation_failed`` with reason ``refused`` and the dialog's message.
"""
from __future__ import annotations

from pathlib import Path

from ..errors import FieldError, NotFound, ValidationFailed
from ..operations import Operation, Param
from .cards import FAMILY, REFUSED

MANAGER = 'foamflow.view.setup.materials.user_library_dialog.UserLibraryDialog'
SAVE_DIALOG = 'foamflow.view.setup.materials.user_library_dialog.SaveToLibraryDialog'
DATABASE = 'foamflow.view.setup.materials.material_database_dialog.MaterialDatabaseDialog'
ACTIONS = 'foamflow.view.setup.materials.material_library_actions.MaterialLibraryActions'
EMPTY = 'Your library is empty. Use "Save to my library" in a material, or Import.'


def _refused(field, message, code='refused', cause=None, reason=REFUSED):
    from .vocabulary import refusal; return refusal(field, code, message, cause=cause, reason=reason)  # noqa: E702


def _catalog():
    from foamflow.base.material.library import default_catalog
    return default_catalog()


def _lib():
    return _catalog().user_library()


def _known(entry_id):
    if not isinstance(entry_id, str) or not _lib().exists(entry_id):
        raise NotFound(f'no user material {entry_id!r}', field='entry_id')
    return entry_id


# ------------------------------------------------------------------ the manager
def list_() -> dict:
    """``reload``: the entries grouped as the tree shows them."""
    from foamflow.base.material.library.entry import GROUPS
    catalog = _catalog()
    catalog.refresh()
    lib = catalog.user_library()
    groups: dict = {}
    for item in catalog.filter(source='user'):
        groups.setdefault(item.group, []).append(item)
    order = {g: i for i, g in enumerate(GROUPS)}
    out = []
    for group in sorted(groups, key=lambda g: order.get(g, len(order))):
        out.append({'group': group, 'entries': [{'id': it.id, 'name': it.name, 'shadows': bool(it.shadows)}
                                                for it in sorted(groups[group], key=lambda it: it.name.lower())]})
    empty = not lib.root.is_dir() or not lib.ids()
    return {'folder': str(lib.root), 'groups': out, 'empty': empty, 'message': EMPTY if empty else ''}


def _load(entry_id):
    try:
        return _catalog().load_entry(entry_id, source='user')
    except Exception as exc:                            # noqa: BLE001 - a broken file, as the manager
        raise _refused('entry_id', str(exc), cause=exc, reason='unreadable')


def get(entry_id) -> dict:
    """``_showEntry``."""
    from foamflow.base.material.library.entry import SHADOW_LABEL
    _known(entry_id)
    entry = _load(entry_id)
    src = entry.source_info
    info = [f'Grade: {entry.grade}']
    if src.get('created'):
        info.append(f'Created {src.get("created")}, modified {src.get("modified", "")}')
    origin = src.get('origin') or {}
    if origin:
        info.append('Origin: ' + ', '.join(f'{k}={v}' for k, v in origin.items() if v not in (None, '')))
    if entry.shadows:
        info.append(SHADOW_LABEL)
    content = []
    for key, m in sorted(entry.all_models().items()):
        err = f'   max error {100 * m.max_rel_err:.3g} %' if m.max_rel_err is not None else ''
        bad = f'   INVALID: {m.invalid}' if m.invalid else ''
        content.append(f'{key}{err}{bad}')
    for name, dp in entry.data_points.items():
        content.append(f'data points: {name} ({dp.property}, {len(dp.T)} points)')
    for ref in entry.references:
        content.append(f'reference [{ref.role}]: {ref.citation or ref.key}')
    return {'id': entry.id, 'name': entry.name, 'category': entry.category, 'aliases': list(entry.aliases),
            'formula': entry.formula or '', 'cas': entry.cas or '', 'note': entry.note or '',
            'info': info, 'content': content}


def update(entry_id, settings=None) -> dict:
    """``saveMetadata``: keys left out keep what the manager shows."""
    from foamflow.base.material.library import UserLibraryError, UserMaterialSpec
    from foamflow.base.material.library.user_library import USER_CATEGORIES
    _known(entry_id)
    shown = get(entry_id)
    settings = dict(settings or {})
    keys = ('name', 'category', 'aliases', 'formula', 'cas', 'note')
    errors = [FieldError(f'settings.{k}', 'unknown_field', 'not a field of the My library manager')
              for k in settings if k not in keys]
    errors += [FieldError(f'settings.{k}', 'wrong_type', 'a string') for k in keys
               if k != 'aliases' and k in settings and not isinstance(settings[k], str)]
    if 'aliases' in settings and not (isinstance(settings['aliases'], list)
                                      and all(isinstance(a, str) for a in settings['aliases'])):
        errors.append(FieldError('settings.aliases', 'wrong_type', 'an array of strings'))
    if errors:
        raise ValidationFailed(errors=errors)
    s = {**shown, **settings}
    category = s['category'] if s['category'] in USER_CATEGORIES else USER_CATEGORIES[0]
    if 'category' in settings and settings['category'] not in USER_CATEGORIES:
        raise ValidationFailed(errors=[FieldError('settings.category', 'not_a_choice', f'one of {USER_CATEGORIES}')])
    name = s['name'].strip()
    if not name:
        raise _refused('settings.name', 'A material needs a name.', code='empty')
    entry = _load(entry_id)
    spec = UserMaterialSpec.from_entry(entry, name=name, note=s['note'].strip())
    spec.origin = (entry.source_info.get('origin') or None)
    spec.bib = entry.bib or spec.bib
    spec.grade = entry.grade
    spec.category = category
    spec.aliases = [a.strip() for a in s['aliases'] if a.strip()]
    spec.formula = s['formula'].strip() or None
    spec.cas = s['cas'].strip() or None
    try:
        _lib().update(entry.id, spec)
    except (UserLibraryError, KeyError, OSError) as exc:
        raise _refused('entry_id', str(exc), cause=exc)
    return {'id': entry.id, 'message': f'Saved "{name}".'}


def duplicate(entry_id, new_id=None) -> dict:
    from foamflow.base.material.library import UserLibraryError
    _known(entry_id)
    try:
        entry = _lib().duplicate(entry_id, new_id=new_id)
    except (UserLibraryError, KeyError, FileExistsError, OSError) as exc:
        raise _refused('new_id' if new_id else 'entry_id', str(exc), cause=exc)
    return {'id': entry.id, 'message': f'Duplicated as "{entry.id}".'}


def delete_plan(entry_id) -> dict:
    _known(entry_id)
    return {'id': entry_id, 'question': f'Delete "{entry_id}" from your library? The files are removed; '
                                        'export it first to keep a copy.'}


def delete(entry_id) -> dict:
    _known(entry_id)
    try:
        _lib().delete(entry_id)
    except (KeyError, OSError) as exc:
        raise _refused('entry_id', str(exc), cause=exc)
    return {'id': entry_id, 'message': f'Deleted "{entry_id}".'}


def export(entry_id, directory) -> dict:
    from foamflow.base.material.library import UserLibraryError
    _known(entry_id)
    try:
        paths = _lib().export(entry_id, Path(directory))
    except (UserLibraryError, KeyError, OSError) as exc:
        raise _refused('directory', str(exc), cause=exc)
    return {'paths': [str(p) for p in paths], 'message': 'Exported ' + ', '.join(str(p) for p in paths)}


def import_entry(path, new_id=None, overwrite=False) -> dict:
    """``importFile``: an id the library holds gets a unique one unless ``overwrite``."""
    from foamflow.base.material.library import UserLibraryError
    lib = _lib()
    path = Path(path)
    if new_id is None and lib.exists(path.stem) and not overwrite:
        new_id = lib.unique_id(path.stem)
    try:
        entry = lib.import_entry(path, new_id=new_id, overwrite=bool(overwrite))
    except (UserLibraryError, FileExistsError, OSError, ValueError) as exc:
        raise _refused('path', f'Import refused: {exc}', cause=exc)
    return {'id': entry.id, 'message': f'Imported "{entry.id}".'}


# ------------------------------------------------------------------ Save to My Library (a case material)
def _spec(mid):
    """The spec Save to My Library gets from the Material dialog
    (``MaterialLibraryActions.buildSpec`` before any fit of the session)."""
    from foamflow.base.material import case_library
    from foamflow.coredb.material_db import MaterialDB
    from ..transaction import require_case
    db = require_case()
    if not isinstance(mid, str) or not mid or not db.exists(MaterialDB.getXPath(mid)):
        raise NotFound(f'no material {mid}', field='mid')
    return case_library.specFromCase(db, mid, catalog=_catalog(), data_points=[])


def _content(spec) -> list:
    """``_specSummary``."""
    lines = []
    for key in sorted(spec.models or {}):
        m = spec.models[key]
        err = m.get('max_rel_err') if isinstance(m, dict) else None
        lines.append(f'{key}' + (f'   (max error {100 * err:.3g} %)' if isinstance(err, (int, float)) else ''))
    for dp in spec.data_points or []:
        dname = dp.name if hasattr(dp, 'name') else dp.get('name')
        prop = dp.property if hasattr(dp, 'property') else dp.get('property')
        n = len(dp.T) if hasattr(dp, 'T') else len(dp.get('T', ()))
        lines.append(f'data points: {dname} ({prop}, {n} points)')
    for role, key in (spec.references or {}).items():
        lines.append(f'reference [{role}]: {key}')
    return lines or ['(constants only)']


def _notes(spec, entry_id) -> list:
    """``_updateStatus``."""
    from foamflow.base.material.library.entry import SHADOW_LABEL
    notes = []
    if entry_id and _lib().exists(entry_id):
        notes.append(f'Your library already has an entry "{entry_id}".')
    if entry_id and _catalog().get(entry_id, source='shipped') is not None:
        notes.append(f'This id is a FoamFlow library entry: your entry will be shown instead of it ({SHADOW_LABEL}).')
    notes.extend(str(c) for c in (spec.cautions or []))
    return notes


def save_preview(mid, name=None, entry_id=None) -> dict:
    from foamflow.base.material.library import make_id
    spec = _spec(mid)
    name = spec.name if name is None else name
    entry_id = _lib().unique_id(make_id(name)) if entry_id is None else entry_id.strip()
    return {'name': name, 'entry_id': entry_id, 'note': spec.note or '', 'content': _content(spec),
            'exists': bool(entry_id) and _lib().exists(entry_id), 'notes': _notes(spec, entry_id)}


def save_material(mid, name=None, entry_id=None, note=None, overwrite=False) -> dict:
    """``SaveToLibraryDialog.save`` of the case material as stored."""
    from foamflow.base.material.library import UserLibraryError, make_id
    spec = _spec(mid)
    name = spec.name if name is None else name
    spec.name = name.strip()
    spec.note = (spec.note or '') if note is None else note
    spec.note = spec.note.strip() or None
    entry_id = (_lib().unique_id(make_id(name)) if entry_id is None else entry_id).strip()
    try:
        entry = _lib().save_new(spec, entry_id=entry_id or None, overwrite=bool(overwrite))
    except FileExistsError as exc:
        raise _refused('entry_id', f'An entry "{entry_id}" exists. Choose another id or tick "Replace".',
                       code='taken', cause=exc)
    except (UserLibraryError, OSError) as exc:
        raise _refused('entry_id', str(exc), cause=exc)
    return {'id': entry.id, 'name': entry.name}


# ------------------------------------------------------------------ Save to My Library with fits (S3-1 part a)
def _spec_data_error(field, exc):
    return ValidationFailed(errors=[FieldError(field, 'schema_refused', str(exc), cause=exc, reason='invalid')])


def case_spec(mid, fits=None, data_points=None, force_fits=None) -> dict:
    """``MaterialLibraryActions.buildSpec``: the case material as stored, the
    user's data points, and each session fit whose model the case still uses
    (or that ``force_fits`` names). Answers the spec's plain-data form."""
    from foamflow.base.material import case_library
    from foamflow.coredb.material_db import MaterialDB
    from ..transaction import require_case
    from .specdata import SpecDataError, _data_point_from, spec_to_data
    db = require_case()
    if not isinstance(mid, str) or not mid or not db.exists(MaterialDB.getXPath(mid)):
        raise NotFound(f'no material {mid}', field='mid')
    fits = dict(fits or {})
    if not all(isinstance(m, dict) for m in fits.values()):
        raise ValidationFailed(errors=[FieldError('fits', 'wrong_type', '{model key: {keyword: value}}')])
    try:
        points = [_data_point_from(dp, f'data_points[{i}]') for i, dp in enumerate(data_points or [])]
    except SpecDataError as exc:
        raise _spec_data_error('data_points', exc)
    force = set(force_fits or ())
    spec = case_library.specFromCase(db, mid, catalog=_catalog(), data_points=points)
    for key, model in fits.items():
        if key in spec.models or key in force:
            case_library.mergeModel(spec.models, key, model)
    try:
        return {'spec': spec_to_data(spec)}
    except SpecDataError as exc:
        raise _spec_data_error('fits', exc)


def save_spec(spec, entry_id=None, overwrite=False) -> dict:
    """``SaveToLibraryDialog.save`` of any spec (its plain-data form): the
    entry takes the spec's name and note."""
    from foamflow.base.material.library import UserLibraryError, make_id
    from .specdata import SpecDataError, spec_from_data
    try:
        s = spec_from_data(spec)
    except SpecDataError as exc:
        raise _spec_data_error('spec', exc)
    entry_id = (entry_id or '').strip()
    try:
        entry = _lib().save_new(s, entry_id=entry_id or None, overwrite=bool(overwrite))
    except FileExistsError as exc:
        shown = entry_id or make_id(s.name)
        raise _refused('entry_id', f'An entry "{shown}" exists. Choose another id or tick "Replace".',
                       code='taken', cause=exc)
    except (UserLibraryError, OSError) as exc:
        raise _refused('entry_id', str(exc), cause=exc)
    return {'id': entry.id, 'name': entry.name}


# ------------------------------------------------------------------ the classic material database
def _validated(materials, field='materials') -> dict:
    """The checks ``loadDatabase`` runs on a file, on a dict."""
    import re
    from foamflow_core.simple_db.simple_schema import ValidationError, validateData
    from foamflow.base.material.database import commonSchema, gasSchema, liquidSchema, solidSchema
    if not isinstance(materials, dict) or not materials:
        raise ValidationFailed(errors=[FieldError(field, 'empty', 'at least one material {name: values}')])
    try:
        for name, values in materials.items():
            if re.search(r'\s', name):
                raise ValueError(f'Material Name cannot include spaces - {name}')
            if not isinstance(values, dict):
                raise ValueError(f'{name}: not a material')
            validateData(values, commonSchema, name)
            for phase, schema in (('liquid', liquidSchema), ('gas', gasSchema), ('solid', solidSchema)):
                if block := values.get(phase):
                    validateData(block, schema, f'{name}/{phase}')
    except ValidationError as exc:
        raise _refused(field, exc.toMessage(), cause=exc)
    except ValueError as exc:
        raise _refused(field, str(exc), cause=exc)
    return materials


def database_get() -> dict:
    from foamflow.base.material.database import gasSchema, liquidSchema, materialsBase, solidSchema
    columns = dict.fromkeys(liquidSchema)
    columns.update(dict.fromkeys(gasSchema))
    columns.update(dict.fromkeys(solidSchema))
    return {'materials': materialsBase.getRawData(), 'columns': list(columns)}


def database_set(materials) -> dict:
    """The dialog's OK: the database file becomes ``materials``."""
    from foamflow.base.material.database import materialsBase
    materialsBase.update(_validated(materials))
    return {'count': len(materials)}


def database_export(path, materials=None) -> dict:
    from foamflow.base.material.database import materialsBase, saveDatabase
    data = materialsBase.getRawData() if materials is None else _validated(materials)
    try:
        saveDatabase(path, data)
    except OSError as exc:
        raise _refused('path', str(exc), cause=exc)
    return {'path': str(path), 'count': len(data)}


def database_import(path, clear=False, materials=None) -> dict:
    """The import dialog's OK: the dialog's copy after the import (written
    only by ``materials.database.set``)."""
    import yaml
    from foamflow_core.simple_db.simple_schema import ValidationError
    from foamflow.base.material.database import loadDatabase, materialsBase
    try:
        loaded = loadDatabase(path)
    except ValidationError as exc:
        raise _refused('path', exc.toMessage(), cause=exc)
    except (ValueError, OSError, yaml.YAMLError) as exc:
        raise _refused('path', str(exc), cause=exc)
    if clear:
        return {'materials': loaded}
    base = materialsBase.getRawData() if materials is None else dict(materials)
    base.update(loaded)
    return {'materials': base}


# ------------------------------------------------------------------ operations
def operations() -> list:
    entry_id = Param('entry_id', 'string', description='the id of an entry of the user library')
    files = dict(result='object', needs_case=False, reads=True)
    return [
        Operation('materials.user_library.list', FAMILY, list_, (), errors=(),
                  description='the My library manager as it opens: {folder, groups [{group, entries [{id, name, '
                              'shadows}]}], empty, message}', source=MANAGER + '.reload', **files),
        Operation('materials.user_library.get', FAMILY, get, (entry_id,), errors=('validation_failed', 'not_found'),
                  description='one entry as the manager shows it: {id, name, category, aliases, formula, cas, note, '
                              'info, content}', source=MANAGER + '._showEntry', **files),
        Operation('materials.user_library.update', FAMILY, update,
                  (entry_id, Param('settings', 'object', required=False, default={},
                                   description='{name, category, aliases [..], formula, cas, note}; keys left out '
                                               'keep the stored value')),
                  errors=('validation_failed', 'not_found'),
                  description="Save Changes of the manager's metadata (the user's library file): {id, message}",
                  source=MANAGER + '.saveMetadata', **files),
        Operation('materials.user_library.duplicate', FAMILY, duplicate,
                  (entry_id, Param('new_id', 'string', required=False, default=None, nullable=True,
                                   description='the id of the copy (default <id>_copy, made unique)')),
                  errors=('validation_failed', 'not_found'), description='Duplicate: {id, message}',
                  source=MANAGER + '.duplicateSelected', **files),
        Operation('materials.user_library.delete_plan', FAMILY, delete_plan, (entry_id,), errors=('not_found',),
                  description="the manager's question before Delete: {id, question}",
                  source=MANAGER + '.deleteSelected', **files),
        Operation('materials.user_library.delete', FAMILY, delete, (entry_id,),
                  errors=('validation_failed', 'not_found'), destructive=True,
                  plan_op='materials.user_library.delete_plan',
                  description="Delete: the entry's files leave the user library: {id, message}",
                  source=MANAGER + '.deleteSelected', **files),
        Operation('materials.user_library.export', FAMILY, export,
                  (entry_id, Param('directory', 'string', kind='path_out',
                                   description='the folder the entry files are copied to')),
                  errors=('validation_failed', 'not_found'), description='Export: {paths, message}',
                  source=MANAGER + '.exportSelected', **files),
        Operation('materials.user_library.import_entry', FAMILY, import_entry,
                  (Param('path', 'string', kind='path', description='the exported entry JSON (*.json)'),
                   Param('new_id', 'string', required=False, default=None, nullable=True,
                         description='the id it gets (default its own, made unique when taken)'),
                   Param('overwrite', 'boolean', required=False, default=False,
                         description='replace an entry with the same id')),
                  errors=('validation_failed',), description='Import: {id, message}',
                  source=MANAGER + '.importFile', **files),
        Operation('materials.user_library.save_preview', FAMILY, save_preview,
                  (Param('mid', 'string', description='the case material id'),
                   Param('name', 'string', required=False, default=None, nullable=True),
                   Param('entry_id', 'string', required=False, default=None, nullable=True)),
                  result='object', errors=('validation_failed', 'not_found', 'no_case'),
                  description='what Save to My Library shows for a case material as stored: {name, entry_id, note, '
                              'content, exists, notes}', source=SAVE_DIALOG + '._updateStatus'),
        Operation('materials.user_library.save_material', FAMILY, save_material,
                  (Param('mid', 'string', description='the case material id'),
                   Param('name', 'string', required=False, default=None, nullable=True,
                         description='the entry name (default the material name)'),
                   Param('entry_id', 'string', required=False, default=None, nullable=True,
                         description='the entry id (default made from the name, unique)'),
                   Param('note', 'string', required=False, default=None, nullable=True),
                   Param('overwrite', 'boolean', required=False, default=False,
                         description='replace the entry with this id')),
                  result='object', errors=('validation_failed', 'not_found', 'no_case'),
                  description='Save to My Library of a case material as stored (a new user library entry; the '
                              'case is not written): {id, name}', source=SAVE_DIALOG + '.save'),
        Operation('materials.user_library.case_spec', FAMILY, case_spec,
                  (Param('mid', 'string', description='the case material id'),
                   Param('fits', 'object', required=False, default=None, nullable=True,
                         description='{model key: model} of the fits used this session (case_library.'
                                     'libraryModelFromFit); a fit joins only where the case still uses its model'),
                   Param('data_points', 'array', required=False, default=None, nullable=True,
                         description='the user\'s data points: [{name, property, T [..], values [..], p, unit, '
                                     'source, note}]'),
                   Param('force_fits', 'array', required=False, default=None, nullable=True,
                         description='model keys of fits that join even where the case uses another model (the fit '
                                     'dialog\'s own Save)')),
                  result='object', errors=('validation_failed', 'not_found', 'no_case'),
                  description='the spec "Save to My Library" of the Material dialog saves, in its plain-data form '
                              '(commands/materials/specdata.py): {spec}', source=ACTIONS + '.buildSpec'),
        Operation('materials.user_library.save_spec', FAMILY, save_spec,
                  (Param('spec', 'object', description='a spec in its plain-data form (materials.user_library.'
                                                       'case_spec; specdata.FORMAT), with the name and note to save'),
                   Param('entry_id', 'string', required=False, default=None, nullable=True,
                         description='the entry id (default made from the name)'),
                   Param('overwrite', 'boolean', required=False, default=False,
                         description='replace the entry with this id')),
                  errors=('validation_failed', 'no_case'),     # FF-0262: offered only with a project open
                  description='Save to My Library of a spec (a new user library entry; the case is not written): '
                              '{id, name}', source=SAVE_DIALOG + '.save', **{**files, 'needs_case': True}),
        Operation('materials.database.get', FAMILY, database_get, (), errors=(),
                  description='the classic material database as the Material Database dialog lists it: '
                              '{materials {name: values}, columns}', source=DATABASE + '._updateList', **files),
        Operation('materials.database.set', FAMILY, database_set,
                  (Param('materials', 'object', description='{name: values} (materials.database.get after the '
                                                            "dialog's deletes and imports)"),),
                  errors=('validation_failed',),
                  description="the Material Database dialog's OK: the classic database file becomes these "
                              'materials (checked as a loaded file is): {count}', source=DATABASE + '._accept',
                  **files),
        Operation('materials.database.export', FAMILY, database_export,
                  (Param('path', 'string', kind='path_out', description='the YAML file written'),
                   Param('materials', 'object', required=False, default=None, nullable=True,
                         description='the materials to write (default the database as stored)')),
                  errors=('validation_failed',), description='Export: {path, count}',
                  source=DATABASE + '._exportDatabase', **files),
        Operation('materials.database.import_file', FAMILY, database_import,
                  (Param('path', 'string', kind='path', description='the YAML file read (*.yaml *.yml)'),
                   Param('clear', 'boolean', required=False, default=False,
                         description='replace the materials instead of adding to them'),
                   Param('materials', 'object', required=False, default=None, nullable=True,
                         description='the materials added to (default the database as stored)')),
                  errors=('validation_failed',),
                  description='Import: the materials after the import, not yet written (materials.database.set '
                              'writes them): {materials}', source=DATABASE + '._importDatabase', **files),
    ]
