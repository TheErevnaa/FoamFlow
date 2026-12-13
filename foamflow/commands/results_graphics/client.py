# -*- coding: utf-8 -*-
"""What the S6-3 views call instead of the model's persists.

Each helper runs one ``results.graphic_edit.*`` operation through the session
with the window's live objects. A refusal reaches the caller as the model's
own exception (``CommandError.cause``), so the window's messages and its
exception handling stay as they were.
"""
from __future__ import annotations


def _session():
    from foamflow.commands import session
    return session()


def _unwrap(err):
    return err.cause if getattr(err, 'cause', None) is not None else err


def call(op_id: str, params: dict):
    from foamflow.commands import CommandError
    try:
        return _session().call(op_id, params, raw=True)
    except CommandError as err:
        raise _unwrap(err) from None


async def call_async(op_id: str, params: dict):
    from foamflow.commands import CommandError
    try:
        return await _session().call_async(op_id, params, raw=True)
    except CommandError as err:
        raise _unwrap(err) from None


def save(graphic):
    """``ResultsObjectsService.save_graphic(graphic)`` / ``graphic.saveToCoreDB()``."""
    return call('results.graphic_edit.save', {'graphic': graphic})


def apply(graphic):
    """``graphic.notifyReportUpdated()`` (an awaitable)."""
    return call_async('results.graphic_edit.apply', {'graphic': graphic})


def item_apply(item):
    """``item.markUpdated()`` (an awaitable)."""
    return call_async('results.graphic_edit.item_apply', {'item': item})


def item_add(graphic, item):
    """``graphic.addDisplayItem(item)`` (an awaitable)."""
    return call_async('results.graphic_edit.item_add', {'graphic': graphic, 'item': item})


def item_remove(graphic, scaffoldUuid):
    """``graphic.removeDisplayItem(scaffoldUuid)`` (an awaitable)."""
    return call_async('results.graphic_edit.item_remove', {'graphic': graphic, 'scaffold': str(scaffoldUuid)})


def discard_draft(graphic) -> bool:
    """``graphic_draft.discardUnadded(graphic)``."""
    return call('results.graphic_edit.discard_draft', {'graphic': graphic})


def surface_iso_set(scaffold, iso_values):
    """``update_scaffold(scaffold, replace(scaffold, isoValues=...))`` (an awaitable)."""
    return call_async('results.graphic_edit.surface_iso_set', {'scaffold': scaffold, 'iso_values': iso_values})


def quality_fields_write(time, fields):
    """``mesh_quality_fields.generate`` + ``fields_written`` (an awaitable)."""
    return call_async('results.graphic_edit.quality_fields_write', {'time': time, 'fields': list(fields)})


def copy_settings(graphic, targets):
    """``copy_settings.copyTo(graphic, targets)`` (an awaitable)."""
    return call_async('results.graphic_edit.copy_settings', {'graphic': graphic, 'targets': list(targets)})


def wall_shear_stress_write(caseRoot, time, region=''):
    """The oil-flow trace's wallShearStress (an awaitable); a failed run raises
    ``WallShearStressError``."""
    return call_async('results.graphic_edit.wall_shear_stress_write',
                      {'time': time, 'region': region or '', 'case_root': str(caseRoot)})


def wall_shear_stress_announce(dirName):
    """``ResultsService.fields_written([dirName], 'wallShearStress written')``."""
    return call('results.graphic_edit.wall_shear_stress_announce', {'time': str(dirName)})


def fields_announce(times, source):
    """``ResultsService.instance().fields_written(times, source)``."""
    return call('results.graphic_edit.fields_announce', {'times': list(times), 'source': source})


async def surface_add(scaffold):
    """``ResultsObjectsService.add_scaffold(scaffold)``: the Surfaces editor's
    own Save (``results.surfaces.save``, mode add). Its check's refusal reaches
    the caller as the store's own ``ScaffoldValidationError`` (what
    ``add_scaffold`` raised for the same draft)."""
    from foamflow.commands import CommandError
    try:
        return await _session().call_async('results.surfaces.save', {'scaffold': scaffold, 'mode': 'add'},
                                           raw=True)
    except CommandError as err:
        refused = [e['message'] for e in getattr(err, 'errors', None) or () if e.get('code') == 'schema_refused' and e.get('reason') == 'refused']  # FF-0741
        if getattr(err, 'cause', None) is None and refused:
            from foamflow.base.scaffold.validation import ScaffoldValidationError
            raise ScaffoldValidationError(refused) from None
        raise _unwrap(err) from None


def own_wall_shear_stress_write() -> bool:
    from .custom import own_wall_shear_stress_write as own
    return own()


from .custom import WallShearStressError  # noqa: E402,F401


# ---- S6-4 part 4b: the Scenes page (family results.scenes)
def scene_update(scene):
    """``ResultsWorkspaceStateManager.updateScene(scene)`` (the live Scene)."""
    return call('results.scenes.update', {'scene': scene})


def scene_rename(scene, name):
    """Rename a saved scene (the live Scene follows); a refusal is the
    ``ValueError`` with the window's text, as ``scene_manage.renameScene`` raised."""
    from foamflow.commands import ValidationFailed
    try:
        return call('results.scenes.rename', {'scene': scene, 'name': name})
    except ValidationFailed as err:
        raise ValueError(err.message) from None


def scene_duplicate(scene):
    """``duplicateScene``: the new scene's dict."""
    return call('results.scenes.duplicate', {'scene': scene})


def macros_save(path, macros):
    """``scene_macros.saveMacros``; a failed write raises the OSError."""
    return call('results.scenes.macros_save', {'path': str(path), 'macros': list(macros)})


# ---- S6-4 part 4c: the section tool (family results.sections)
async def plane_save(scaffold_uuid, origin, normal):
    """``section_save.save_plane``: a refusal is the exception the view raised
    for it (``ValueError`` with its text; a uuid that is no surface: the
    store's ``ScaffoldNotFoundError``; the store check's
    ``ScaffoldValidationError``)."""
    from foamflow.commands import CommandError, NotFound, ValidationFailed
    params = {'scaffold': str(scaffold_uuid), 'origin': list(origin), 'normal': list(normal)}
    try:
        return await _session().call_async('results.sections.plane_save', params, raw=True)
    except NotFound as err:
        if getattr(err, 'cause', None) is not None:
            raise _unwrap(err) from None
        from uuid import UUID
        from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
        ScaffoldsDB().getScaffold(UUID(str(scaffold_uuid)))   # raises the store's own error
        raise
    except ValidationFailed as err:
        if getattr(err, 'cause', None) is not None:
            raise _unwrap(err) from None
        raise ValueError(err.message) from None
    except CommandError as err:
        raise _unwrap(err) from None


def store_open() -> bool:
    """A project is open (a view routes its saves through the operations only then).

    The views ask here, not ``coredb``: a view file reaches the store only through
    the operations (tests/test_app_cmd_s6b_contract.py)."""
    from foamflow.coredb import coredb
    return coredb.loaded()
