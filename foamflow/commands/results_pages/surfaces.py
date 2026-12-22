# -*- coding: utf-8 -*-
"""Operations of the Surfaces editor (Results tab, work package S6-2).

Store writes of ``view/results/workspace/surface_editor.py`` (and the derived
kinds of ``surface_editor_derived.py``):

* ``results.surfaces.save`` -- Save: a new surface is added, a saved one is
  replaced by the form's draft (``ResultsObjectsService.add_scaffold`` /
  ``update_scaffold``, the scaffold store's own async writes);
* ``results.surfaces.duplicate`` -- Duplicate (the copy's editor inputs are
  carried over);
* ``results.surfaces.remove`` -- Delete, refused while a graphic or a report
  uses the surface;
* ``results.surfaces.function_object_set`` / ``function_object_remove`` --
  "Add as a function object" / "Remove the function object" and the refresh
  after Save or an option change: system/controlDict, the project's
  ``UserFunctionObjectsDB`` and the editor's own JSON store;
* ``results.surfaces.prefs_set`` / ``prefs_update`` / ``prefs_forget`` -- the
  editor's kept inputs (surface_editor.json): Save, the "While editing"
  toggles, the interpolation, the export choices, Delete.

These keep the editor's path exactly. The adapter operations
``results.scaffolds.create`` / ``set`` / ``duplicate`` / ``remove`` take typed
parameters (``params``) and check them with the Results API's own rules (other
error texts, a ``policy`` for referenced surfaces); a JSON caller that wants
the typed form uses those.

The editor's JSON store is named by ``store``: null = the open project's store
(what the editor uses by default), a path = the store kept in that file, or --
in-process only -- the store object the editor holds.
"""
from __future__ import annotations

import dataclasses
import hashlib
from pathlib import Path
from typing import Optional

from ..errors import Conflict, ExecutionFailed, FieldError, NotFound, ValidationFailed
from ..operations import Operation, Param

FAMILY = 'results.surfaces'         # not 'results': that family is the adapters' contract ops
SFO = 'foamflow.view.results.workspace.surface_function_objects'   # Qt-free; imported at call time
NAME_TAKEN = 'Surface Name already exists.'
KIND_ORDER = ('rake', 'line', 'plane', 'disk', 'parallelogram', 'sphere',
              'point', 'isoSurface', 'isoClip', 'region', 'curve', 'boundary')
SCAFFOLD_SCHEMA = ('{kind: string (one of results.scaffolds.kinds), name: string, uuid?: string, '
                   'values?: object (store field values, e.g. originX: "0")}; in-process: the scaffold itself')
STORE_SCHEMA = ('null = the open project\'s surface_editor.json, a string = that file; in-process: the '
                'SurfaceEditorStore object')
# FF-0524: both take a JSON form and, in-process, the object (the flag Param._in_process_object reads)
SCAFFOLD_PARAM_SCHEMA = {'description': SCAFFOLD_SCHEMA, 'x-also-in-process': 'the scaffold itself'}
STORE_PARAM_SCHEMA = {'description': STORE_SCHEMA, 'x-also-in-process': 'the SurfaceEditorStore object'}


# --------------------------------------------------------------------- rules
def _classes() -> dict:
    from foamflow.base.scaffold.boundary_scaffold import BoundaryScaffold
    from foamflow.base.scaffold.curve_scaffold import CurveScaffold
    from foamflow.base.scaffold.disk_scaffold import DiskScaffold
    from foamflow.base.scaffold.iso_clip import IsoClipScaffold
    from foamflow.base.scaffold.iso_surface import IsoSurface
    from foamflow.base.scaffold.line_scaffold import LineScaffold
    from foamflow.base.scaffold.parallelogram import Parallelogram
    from foamflow.base.scaffold.plane_scaffold import PlaneScaffold
    from foamflow.base.scaffold.point_scaffold import PointScaffold
    from foamflow.base.scaffold.rake_scaffold import RakeScaffold
    from foamflow.base.scaffold.region_scaffold import RegionScaffold
    from foamflow.base.scaffold.sphere_scaffold import SphereScaffold
    return {'plane': PlaneScaffold, 'disk': DiskScaffold, 'parallelogram': Parallelogram,
            'sphere': SphereScaffold, 'line': LineScaffold, 'rake': RakeScaffold, 'point': PointScaffold,
            'isoSurface': IsoSurface, 'isoClip': IsoClipScaffold, 'region': RegionScaffold,
            'curve': CurveScaffold, 'boundary': BoundaryScaffold}


def kind_of(scaffold) -> Optional[str]:
    """The editor kind of a scaffold object (Rake before Line: it subclasses it)."""
    classes = _classes()
    for kind in KIND_ORDER:
        if isinstance(scaffold, classes[kind]):
            return kind
    return None


def name_refusal(name, uuid=None) -> Optional[str]:
    """Why ``name`` cannot name a surface (the D-8 name rule, then unique among
    the other surfaces, case-insensitively), or None."""
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    from foamflow.base.scaffold.validation import nameRuleError
    text = str(name or '')
    rule = nameRuleError(text)
    if rule:
        return rule
    if ScaffoldsDB().nameDuplicates(uuid, text):
        return NAME_TAKEN
    return None


def fingerprint(scaffold) -> str:
    """The digest the editor keeps with a surface's inputs (they are reapplied
    only to the surface they were saved with)."""
    from lxml import etree
    try:
        return hashlib.sha1(etree.tostring(scaffold.toElement())).hexdigest()
    except Exception:            # noqa: BLE001 - the editor's rule: no digest
        return ''


def refusals(draft) -> list:
    """Every reason ``draft`` cannot be stored ([] = storable)."""
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    problem = name_refusal(draft.name, draft.uuid)
    if problem:
        return [problem]
    return list(ScaffoldsDB().scaffoldErrors(draft))


# --------------------------------------------------------------------- resolution
def _sfo():
    import importlib
    return importlib.import_module(SFO)


def _db():
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    return ScaffoldsDB()


def _find(id, field='id'):
    scaffold = _db().findScaffold(id)
    if scaffold is None:
        raise NotFound(f'no surface {id!r}', field=field, reason='unknown_surface', id=str(id))
    return scaffold


def _store(store):
    """The editor's JSON store named by ``store`` (see the module text)."""
    sfo = _sfo()
    if store is None:
        return sfo.store()
    if hasattr(store, 'setPrefs'):
        return store
    if isinstance(store, (str, Path)):
        key = str(Path(store))
        if key not in sfo._stores:
            sfo._stores[key] = sfo.SurfaceEditorStore(Path(store))
        return sfo._stores[key]
    raise ValidationFailed(errors=[FieldError('store', 'wrong_type', 'store must be null or a path')])


def _draft(scaffold, mode: str, id):
    """The scaffold to store: the object itself (in-process), or one built from a
    plain dict over a fresh scaffold of its kind (add) or a copy of the stored
    surface (update)."""
    if hasattr(scaffold, 'uuid') and hasattr(scaffold, 'toElement'):
        return scaffold
    if not isinstance(scaffold, dict):
        raise ValidationFailed(errors=[FieldError('scaffold', 'wrong_type', 'scaffold must be an object')])
    kind = scaffold.get('kind')
    if kind not in _classes():
        raise ValidationFailed(errors=[FieldError('scaffold.kind', 'not_a_choice',
                                                  f'kind must be one of {", ".join(KIND_ORDER)}', reason='not_in_choices')])
    values = dict(scaffold.get('values') or {})
    unknown = sorted(k for k in values if k not in {f.name for f in dataclasses.fields(_classes()[kind])}
                     or k in ('uuid', 'name'))
    if unknown:
        raise ValidationFailed(errors=[FieldError(f'scaffold.values.{k}', 'unknown_field',
                                                  f'{kind} has no field {k!r}') for k in unknown])
    if mode == 'update':
        from foamflow.base.scaffold.scaffolds_db import _copyFields, _typedCopy
        stored = _find(id)
        if kind_of(stored) != kind:
            raise ValidationFailed(errors=[FieldError('scaffold.kind', 'cross_field',
                                                      f'{id} is a {kind_of(stored)}, not a {kind}', rule='kind_matches_id', fields=['id', 'scaffold.kind'], reason='kind_mismatch')])
        base = _typedCopy(stored)
        _copyFields(stored, base)
        if kind == 'plane' and any(k.startswith('origin') for k in values) \
                and not any(k.startswith('bounds') for k in values):      # RG-149: the box goes with the plane
            from foamflow.base.scaffold.plane_scaffold import movedBoxFields
            to = {k: values.get(k, getattr(stored, k)) for p in ('origin', 'normal') for k in (p + 'X', p + 'Y', p + 'Z')}
            values.update(movedBoxFields(stored, [to['origin' + a] for a in 'XYZ'], [to['normal' + a] for a in 'XYZ']))
    else:
        from foamflow.services.results_api.scaffold_kinds import newScaffold
        base = newScaffold(kind)
        if scaffold.get('uuid'):
            from uuid import UUID
            try:
                values['uuid'] = UUID(str(scaffold['uuid']))
            except ValueError:
                raise ValidationFailed(errors=[FieldError('scaffold.uuid', 'wrong_type',
                                                          'uuid must be a uuid')]) from None
    if 'name' in scaffold:
        values['name'] = scaffold['name']
    return dataclasses.replace(base, **values)


def _surface(scaffold) -> dict:
    return {'id': str(scaffold.uuid), 'name': scaffold.name, 'kind': kind_of(scaffold)}


# --------------------------------------------------------------------- operations
async def save(scaffold, mode: str = 'add', id=None):
    """Save: add the new surface, or replace the saved surface ``id`` by ``scaffold``."""
    from foamflow.services.results.results_objects_service import ResultsObjectsService
    if mode not in ('add', 'update'):
        raise ValidationFailed(errors=[FieldError('mode', 'not_a_choice', 'mode must be add or update', reason='not_in_choices')])
    if mode == 'update' and id is None:
        raise ValidationFailed(errors=[FieldError('id', 'missing', 'update needs the saved surface id', reason='required')])
    stored = _find(id) if mode == 'update' else None
    draft = _draft(scaffold, mode, id)
    problems = refusals(draft)
    if problems:
        message = '\n'.join(problems)
        raise ValidationFailed(message, errors=[FieldError('scaffold', 'schema_refused', m, reason='refused') for m in problems])
    try:
        if mode == 'add':
            await ResultsObjectsService.add_scaffold(draft)
            stored = draft
        else:
            await ResultsObjectsService.update_scaffold(stored, draft)
    except Exception as exc:
        raise ExecutionFailed(str(exc), cause=exc, reason='store_refused') from exc
    return dict(_surface(stored), mode=mode)


async def duplicate(id, store=None):
    """Duplicate: a copy under a new generated name; the editor's inputs follow it."""
    from foamflow.services.results.results_objects_service import ResultsObjectsService
    from foamflow.services.results_api.scaffold_kinds import newScaffold
    source = _find(id)
    fresh = newScaffold(kind_of(source))
    copy = dataclasses.replace(source, uuid=fresh.uuid, name=fresh.name)
    try:
        await ResultsObjectsService.add_scaffold(copy)
    except Exception as exc:
        raise ExecutionFailed(str(exc), cause=exc, reason='store_refused') from exc
    theStore = _store(store)
    prefs = theStore.prefs(source.uuid)
    if prefs:
        prefs['fp'] = fingerprint(copy)
        theStore.setPrefs(copy.uuid, prefs)
    return _surface(copy)


def references(id) -> list:
    """The graphics and reports that use the surface (Delete refuses while any does)."""
    scaffold = _find(id)
    return [{'kind': getattr(r, 'kind', ''), 'id': str(getattr(r, 'uuid', '')), 'name': getattr(r, 'name', '')}
            for r in _db().scaffoldReferences(scaffold.uuid)]


async def remove(id):
    """Delete the surface (its function object and kept inputs: see
    ``function_object_remove`` / ``prefs_forget``)."""
    from foamflow.services.results.results_objects_service import ResultsObjectsService
    scaffold = _find(id)
    used = _db().scaffoldReferences(scaffold.uuid)
    if used:
        names = [r.name for r in used]
        raise Conflict(f'It is used by {", ".join(names)}.', reason='referenced', references=names)
    try:
        await ResultsObjectsService.remove_scaffold(scaffold)
    except Exception as exc:
        raise ExecutionFailed(str(exc), cause=exc, reason='store_refused') from exc
    return {'removed': str(scaffold.uuid), 'present': _db().findScaffold(scaffold.uuid) is not None}


def function_object_set(id, interpolate: bool = False, options=None, store=None):
    """Write (or refresh) the surface's v13 sampling function object. Result: its names."""
    scaffold = _find(id)
    try:
        return list(_sfo().addFunctionObject(scaffold, bool(interpolate), theStore=_store(store),
                                             options=options))
    except Exception as exc:
        raise ExecutionFailed(str(exc), cause=exc, reason='not_written') from exc


def function_object_remove(id, store=None) -> bool:
    """Remove the surface's function object (the case file, the project, the store).
    False when nothing was held, or the case file could not be updated."""
    try:
        return bool(_sfo().removeFunctionObject(id, theStore=_store(store)))
    except Exception as exc:
        raise ExecutionFailed(str(exc), cause=exc, reason='not_removed') from exc


def function_object_get(id, store=None):
    """The surface's requested function object ({names, interpolate, options, ...}) or null."""
    return _store(store).functionObject(id)


def prefs_get(id, store=None) -> dict:
    return _store(store).prefs(id)


def prefs_set(id, prefs: dict, store=None) -> dict:
    """Keep the editor's inputs of the surface (replaces what was kept)."""
    if not isinstance(prefs, dict):
        raise ValidationFailed(errors=[FieldError('prefs', 'wrong_type', 'prefs must be an object')])
    _store(store).setPrefs(id, prefs)
    return dict(prefs)


def prefs_update(id, patch: dict, store=None) -> dict:
    """Merge ``patch`` over the kept inputs ("While editing" toggles, interpolation, export)."""
    if not isinstance(patch, dict):
        raise ValidationFailed(errors=[FieldError('patch', 'wrong_type', 'patch must be an object')])
    theStore = _store(store)
    prefs = theStore.prefs(id)
    prefs.update(patch)
    theStore.setPrefs(id, prefs)
    return prefs


def prefs_forget(id, store=None) -> dict:
    """Drop the kept inputs and the function-object entry of the store."""
    _store(store).forget(id)
    return {'forgotten': str(id)}


# --------------------------------------------------------------------- registration
_ID = Param('id', 'string', description='the surface (scaffold) uuid')
_STORE = Param('store', 'any', required=False, default=None, nullable=True, kind='path_out',
               description=STORE_SCHEMA, schema=STORE_PARAM_SCHEMA)
_STORE_IN = dataclasses.replace(_STORE, kind='path')   # the query ops only read the store
_SRC = 'view.results.workspace.surface_editor'


def operations() -> list:
    return [
        Operation('results.surfaces.save', FAMILY, save,
                  (Param('scaffold', 'any', description=SCAFFOLD_SCHEMA, schema=SCAFFOLD_PARAM_SCHEMA),
                   Param('mode', 'string', required=False, default='add', choices=('add', 'update')),
                   Param('id', 'string', required=False, default=None, nullable=True,
                         description='update: the saved surface the draft replaces')),
                  result='object', errors=('validation_failed', 'not_found', 'execution_failed'),
                  description='edit: the Surfaces editor Save. Result {id, name, kind, mode}',
                  writes=True, long_running=True, transaction='layer', source=_SRC + '.saveAsync'),
        Operation('results.surfaces.duplicate', FAMILY, duplicate, (_ID, _STORE),
                  result='object', errors=('not_found', 'execution_failed'),
                  description='edit: the Surfaces editor Duplicate. Result {id, name, kind} of the copy',
                  writes=True, long_running=True, transaction='layer', source=_SRC + '.duplicateAsync'),
        Operation('results.surfaces.references', FAMILY, references, (_ID,),
                  result='array', errors=('not_found',),
                  description='query: the graphics and reports using the surface ([{kind, id, name}])',
                  source=_SRC + '.deleteAsync'),
        Operation('results.surfaces.remove', FAMILY, remove, (_ID,),
                  result='object', errors=('not_found', 'conflict', 'confirm_required', 'execution_failed'),
                  description='edit: the Surfaces editor Delete (refused while used). Result {removed, present}',
                  writes=True, destructive=True, plan_op='results.surfaces.references', long_running=True,
                  transaction='layer', source=_SRC + '.deleteAsync'),
        Operation('results.surfaces.function_object_set', FAMILY, function_object_set,
                  (_ID, Param('interpolate', 'boolean', required=False, default=False),
                   Param('options', 'object', required=False, default=None, nullable=True,
                         description='format, writeControl writeTime|timeStep, writeInterval, fields [string]'),
                   _STORE),
                  result='array', errors=('not_found', 'execution_failed'),
                  description='edit: write the surface\'s sampling function object (system/controlDict, '
                              'the project, the store). Result: the function-object names',
                  writes=True, transaction='layer', source=_SRC + '.toggleFunctionObject'),
        Operation('results.surfaces.function_object_remove', FAMILY, function_object_remove, (_ID, _STORE),
                  result='boolean', errors=('execution_failed',),
                  description='edit: remove the surface\'s sampling function object',
                  writes=True, transaction='layer', source=_SRC + '.toggleFunctionObject'),
        Operation('results.surfaces.function_object_get', FAMILY, function_object_get, (_ID, _STORE_IN),
                  result='object', needs_case=False,
                  description='query: the surface\'s requested function object, or null',
                  source=_SRC + '._refreshFoButton'),
        Operation('results.surfaces.prefs_get', FAMILY, prefs_get, (_ID, _STORE_IN),
                  result='object', needs_case=False,
                  description='query: the editor inputs kept for the surface', source=_SRC + '._restorePrefs'),
        Operation('results.surfaces.prefs_set', FAMILY, prefs_set,
                  (_ID, Param('prefs', 'object', description='{method, texts, live, widget, interp, fp, export?}'),
                   _STORE),
                  result='object', errors=('validation_failed',), needs_case=False,
                  description='edit: keep the editor inputs of the surface', writes=True,
                  source=_SRC + '._savePrefs'),
        Operation('results.surfaces.prefs_update', FAMILY, prefs_update,
                  (_ID, Param('patch', 'object', description='keys merged over the kept inputs'), _STORE),
                  result='object', errors=('validation_failed',), needs_case=False,
                  description='edit: merge into the kept editor inputs', writes=True,
                  source=_SRC + '._savePrefsQuietly'),
        Operation('results.surfaces.prefs_forget', FAMILY, prefs_forget, (_ID, _STORE),
                  result='object', needs_case=False,
                  description='edit: drop the kept inputs and function-object entry of the surface',
                  writes=True, source=_SRC + '.deleteAsync'),
    ]

# Control names: the disk scaffold's centerX, centerY, centerZ are its centre
# fields; the region scaffold's results.regionBoxMinX..results.regionBoxMaxZ
# (e.g. results.regionBoxMaxY) are ``region`` boxMin/boxMax.


# ----------------------------------------------------------- FF-0291 all-or-none
# The two function-object writes touch three stores: system/controlDict (and the
# geometry STLs it names), the project's UserFunctionObjectsDB and the editor's
# JSON store. Owner's decision 2026-11-18: all or none. If any write fails, the
# ones already made are put back and the operation fails (``rolled_back`` in the
# error's details). See ``foamflow/commands/store_journal.py``.
import functools                                  # noqa: E402
from contextlib import contextmanager             # noqa: E402


@contextmanager
def _journalled_case_writes(journal):
    """Keep system/controlDict and every STL the writer is about to write."""
    sfo = _sfo()
    journal.keep_file(sfo._controlDict(sfo._caseRoot()))
    plain = sfo.writeStl

    def write_stl(polyData, path):
        journal.keep_file(path)
        return plain(polyData, path)

    sfo.writeStl = write_stl
    try:
        yield
    finally:
        sfo.writeStl = plain


_function_object_set_one_store_at_a_time = function_object_set
_function_object_remove_one_store_at_a_time = function_object_remove


@functools.wraps(_function_object_set_one_store_at_a_time)
def function_object_set(id, interpolate: bool = False, options=None, store=None):
    """Write (or refresh) the surface's v13 sampling function object, all or none
    (system/controlDict, the project, the store). Result: its names."""
    from ..store_journal import all_or_none
    theStore = _store(store)
    with all_or_none('results.surfaces.function_object_set', reason='not_written') as journal:
        journal.keep_json_store(theStore)
        with _journalled_case_writes(journal):
            names = _function_object_set_one_store_at_a_time(id, interpolate, options, theStore)
        journal.check_json_store(theStore)
    return names


@functools.wraps(_function_object_remove_one_store_at_a_time)
def function_object_remove(id, store=None) -> bool:
    """Remove the surface's function object (the case file, the project, the store),
    all or none. False when nothing was held; a write that fails (the case file
    included) puts the others back and fails the operation."""
    from foamflow.coredb.user_function_objects_db import UserFunctionObjectsDB
    from ..store_journal import all_or_none
    theStore = _store(store)
    held = bool(theStore._data.get('functionObjects', {}).get(str(id))) \
        or bool(UserFunctionObjectsDB.names(str(id)))
    with all_or_none('results.surfaces.function_object_remove', reason='not_removed') as journal:
        journal.keep_json_store(theStore)
        with _journalled_case_writes(journal):
            removed = _function_object_remove_one_store_at_a_time(id, theStore)
        if held and not removed:
            # removeFunctionObject logs a case-file failure and answers False
            raise ExecutionFailed('the case file could not be updated; the function object was kept',
                                  reason='not_removed', case_file='system/controlDict')
        journal.check_json_store(theStore)
    return removed
