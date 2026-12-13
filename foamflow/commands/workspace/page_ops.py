# -*- coding: utf-8 -*-
"""The Results workspace page's store-writing object actions, by value
(rules: ``page_rules.py``). Each operation writes through the model managers
(their own store transaction: ``transaction='layer'``) and then tells the
page (provider ``workspace``: ``afterChange``) so the tree and panels follow,
as the window's own slots refresh them today.

What the window asks first is a value here: a name (``name``), a yes
(``confirm``: the destructive operations; their plan query is
``workspace.objects.list``). Save Scene / Save Display State / Update From
Active Window take the graphics shown in the window when ``graphics`` is
left out (``activeGraphics`` of the page).
"""
from __future__ import annotations

import logging

import asyncio
import functools

from ..errors import CommandError, ExecutionFailed, PreconditionFailed
from ..operations import Operation, Param
from . import page_rules as R

logger = logging.getLogger(__name__)

FAMILY = 'workspace'
_SRC = 'view.results.workspace.results_workspace_page'
_PAGE = _SRC + '.ResultsWorkspacePage'
PLAN = 'workspace.objects.list'


def _provider():
    from ..shell import host
    return host.attached(FAMILY)


def _changed(what: str, **info) -> None:
    """The page follows the change (tree, panels); the store write is done."""
    fn = getattr(_provider(), 'afterChange', None)
    if fn is None:
        return
    try:
        fn(what, **info)
    except Exception:   # noqa: BLE001 - the page catches up on its next refresh
        logger.exception('workspace: the page did not follow %s', what)


def _shown(graphics, camera_json) -> dict:
    """``graphics`` / ``camera_json`` as given, else the window's."""
    if graphics is not None:
        return {'graphics': graphics, 'camera_json': camera_json or ''}
    fn = getattr(_provider(), 'activeGraphics', None)
    if fn is None:
        raise PreconditionFailed('no Results workspace page is open; give graphics', reason='no_page')
    shown = fn()
    return {'graphics': shown.get('graphics') or [],
            'camera_json': camera_json if camera_json is not None else shown.get('camera_json') or ''}


# --------------------------------------------------------------------------- queries
def objects_list() -> dict:
    """What the object actions act on (the plan of the deletes)."""
    from foamflow.base.graphic.scene_model import ResultsWorkspaceStateManager as M
    from foamflow.base.plot.plot_definition import PlotDefinitionManager
    from foamflow.base.report.report import ReportManager
    from foamflow.services.results.media_service import MediaService
    reports = list(ReportManager.getReportDefinitions()) + list(ReportManager.getFunctionObjectReports())
    return {'scenes': [R.scene_dict(s) for s in M.scenes()],
            'display_states': [R.state_dict(d) for d in M.displayStates()],
            'plots': [{'plot': str(p.uuid), 'name': p.name, 'kind': p.kind} for p in PlotDefinitionManager.plots()],
            'reports': [R.report_dict(r) for r in reports],
            'media': [R.media_dict(e) for e in MediaService().entries()]}


# --------------------------------------------------------------------------- scenes
def scene_save(name, graphics=None, camera_json=None) -> dict:
    out = R.save_scene(dict(_shown(graphics, camera_json), name=name))
    _changed('scene', select=None)
    return out


def scene_add_graphic(graphic, scene=None, name=None) -> dict:
    out = R.add_graphic_to_scene({'graphic': graphic, 'scene': scene, 'name': name})
    if out['added']:
        _changed('scene', select=graphic)
    return out


def scene_member_set(scene, index, visible=None, opacity=None) -> dict:
    out = R.set_scene_member({'scene': scene, 'index': index, 'visible': visible, 'opacity': opacity})
    _changed('scene_member', scene=out['scene'], index=index, member=out['members'][index])
    return out


def scene_delete(scene) -> dict:
    out = R.delete_scene({'scene': scene})
    _changed('scene', select=None)
    return out


# --------------------------------------------------------------------------- display states
def display_state_save(name, graphics=None, camera_json=None) -> dict:
    out = R.save_display_state(dict(_shown(graphics, camera_json), name=name))
    _changed('display_state', select=None)
    return out


def display_state_update(display_state, graphics=None, camera_json=None) -> dict:
    out = R.update_display_state(dict(_shown(graphics, camera_json), display_state=display_state))
    _changed('display_state', select=None)
    return out


def display_state_delete(display_state) -> dict:
    out = R.delete_display_state({'display_state': display_state})
    _changed('display_state', select=None)
    return out


# --------------------------------------------------------------------------- plots, reports
def plot_new(name, kind) -> dict:
    out = R.new_plot({'name': name, 'kind': kind})
    _changed('plot', select=None)
    return out


def plot_delete(plot) -> dict:
    out = R.delete_plot({'plot': plot})
    _changed('plot', select=None)
    return out


def plot_function_object_remove(name) -> dict:
    return {'name': R.name_of(name), 'error': R.remove_plot_function_object(name.strip())}


def report_new(name, kind) -> dict:
    out = R.new_report({'name': name, 'kind': kind})
    _changed('report', select=None)
    return out


def report_delete(report) -> dict:
    out = R.delete_report({'report': report})
    _changed('report', select=None)
    return out


def report_duplicate(report) -> dict:
    out = R.duplicate_function_object_report({'report': report})
    _changed('report', select=None)
    return out


# --------------------------------------------------------------------------- media
def media_rename(media, name) -> dict:
    return R.rename_media({'media': media, 'name': name})


def media_delete(media) -> dict:
    return R.delete_media({'media': media})


# --------------------------------------------------------------------------- graphics
async def graphic_delete(graphic) -> dict:
    """The graphic out of the store, then out of every scene and display state."""
    from foamflow.base.graphic.scene_model import ResultsWorkspaceStateManager
    from foamflow.services.results.results_objects_service import ResultsObjectsService
    found = R.find_graphic(graphic)
    await ResultsObjectsService.remove_graphic(found)
    ResultsWorkspaceStateManager.pruneGraphic(found.uuid)
    _changed('graphic_deleted', graphic=found.uuid)
    return {'removed': str(found.uuid), 'name': found.name}


# --------------------------------------------------------------------------- registration
def _uuid(name, what, required=True):
    return Param(name, 'string', required=required, default=None, nullable=not required,
                 description=f'the {what} uuid')


_NAME = Param('name', 'string', description='the name (the window\'s name box; blank is refused)')
_GRAPHICS = Param('graphics', 'array', required=False, default=None, nullable=True,
                  description='graphic uuids (null: the graphics shown in the window)')
_CAMERA = Param('camera_json', 'string', required=False, default=None, nullable=True,
                description='the saved camera as JSON text (null: the window\'s camera when graphics is null)')
_E = ('validation_failed', 'not_found')


def _layer(fn):
    """A refusal of the model layer (the managers, the media service) keeps
    its own text, as the window shows it: ``execution_failed`` reason
    ``refused``."""
    def refused(exc):
        return ExecutionFailed(str(exc), cause=exc, reason='refused')
    if asyncio.iscoroutinefunction(fn):
        @functools.wraps(fn)
        async def run_async(*a, **k):
            try:
                return await fn(*a, **k)
            except CommandError:
                raise
            except Exception as exc:   # noqa: BLE001 - mapped
                raise refused(exc) from exc
        return run_async

    @functools.wraps(fn)
    def run(*a, **k):
        try:
            return fn(*a, **k)
        except CommandError:
            raise
        except Exception as exc:   # noqa: BLE001 - mapped
            raise refused(exc) from exc
    return run


def _w(op_id, fn, params, description, source, errors=_E, destructive=False, **kw):
    errors = tuple(errors) + ('execution_failed',)
    return Operation(op_id, FAMILY, _layer(fn), tuple(params), result='object', errors=errors,
                     description=description,
                     writes=True, destructive=destructive, plan_op=PLAN if destructive else '',
                     transaction='layer', source=f'{_PAGE}.{source}', **kw)


def operations() -> list:
    shown_errors = _E + ('not_applicable', 'precondition_failed')
    return [
        Operation(PLAN, FAMILY, objects_list, (), result='object',
                  description='query: the scenes, display states, plot and report definitions and media files '
                              'of the Results workspace (what its deletes act on)',
                  source=f'{_PAGE}._populate'),
        _w('workspace.scene.save', scene_save, (_NAME, _GRAPHICS, _CAMERA),
           'edit: Save Scene (toolbar). Result {scene, name, members, camera_saved}',
           '_saveActiveWindowAsScene', errors=shown_errors),
        _w('workspace.scene.add_graphic', scene_add_graphic,
           (_uuid('graphic', 'graphic'), _uuid('scene', 'scene (null: a new scene named name)', False),
            Param('name', 'string', required=False, default=None, nullable=True,
                  description='the new scene\'s name (when scene is null)')),
           'edit: Add To Scene (graphic menu). Result {scene, ..., created, added}', '_addGraphicToScene'),
        _w('workspace.scene.member.set', scene_member_set,
           (_uuid('scene', 'scene'), Param('index', 'integer', description='the member (0-based)'),
            Param('visible', 'boolean', required=False, default=None, nullable=True, description='null: keep'),
            Param('opacity', 'number', required=False, default=None, nullable=True,
                  description='0 to 1 (null: keep)')),
           'edit: the Scene panel\'s member visible box and opacity. Result the scene',
           '_updateRef'),
        _w('workspace.scene.delete', scene_delete, (_uuid('scene', 'scene'),),
           'edit: Delete Scene. Result {removed, name}', '_deleteScene',
           errors=_E + ('confirm_required',), destructive=True),
        _w('workspace.display_state.save', display_state_save, (_NAME, _GRAPHICS, _CAMERA),
           'edit: Save Display State (toolbar). Result {display_state, name, graphics, camera_saved}',
           '_saveCurrentDisplayState', errors=shown_errors),
        _w('workspace.display_state.update', display_state_update,
           (_uuid('display_state', 'display state'), _GRAPHICS, _CAMERA),
           'edit: Update From Active Window (Display State panel). Result the display state',
           '_updateRef', errors=shown_errors),
        _w('workspace.display_state.delete', display_state_delete, (_uuid('display_state', 'display state'),),
           'edit: Delete Display State. Result {removed, name}', '_deleteDisplayState',
           errors=_E + ('confirm_required',), destructive=True),
        _w('workspace.plot.new', plot_new,
           (_NAME, Param('kind', 'string', choices=R.PLOT_KINDS, description='the plot kind')),
           'edit: New <kind> Plot Definition (a definition with no options). Result {plot, name, kind}',
           '_newPlotDefinition'),
        _w('workspace.plot.delete', plot_delete, (_uuid('plot', 'plot definition'),),
           'edit: Delete Plot Definition, with its function object (project and system/controlDict). '
           'Result {removed, name, function_object_error}', '_deletePlotDefinition',
           errors=_E + ('confirm_required',), destructive=True),
        _w('workspace.plot.function_object.remove', plot_function_object_remove, (_NAME,),
           'edit: the function object of a plot named name out of the project and system/controlDict '
           '(what the window removes also when its delete is declined: D-S6B-5). Result {name, error}',
           '_deletePlotDefinition', errors=('validation_failed',)),
        _w('workspace.report.new', report_new,
           (_NAME, Param('kind', 'string', choices=R.NEW_REPORT_KINDS, description='the report kind')),
           'edit: New <kind> Report Definition (options {title}). Result {report, name, store, kind}',
           '_newReportDefinition'),
        _w('workspace.report.delete', report_delete, (_uuid('report', 'report definition or function-object report'),),
           'edit: Delete Report (a definition or a saved function-object report). Result {report, ..., removed}',
           '_deleteReport', errors=_E + ('confirm_required',), destructive=True),
        _w('workspace.report.duplicate', report_duplicate, (_uuid('report', 'function-object report'),),
           'edit: Duplicate (function-object report menu): a copy under the next free name. Result the copy',
           '_duplicateFunctionObjectReport', errors=_E + ('not_applicable',)),
        _w('workspace.media.rename', media_rename, (_uuid('media', 'media file'), _NAME),
           'edit: Rename (media menu); the file type is kept. Result {media, file, kind, renamed, new_file}',
           '_renameMedia'),
        _w('workspace.media.delete', media_delete, (_uuid('media', 'media file'),),
           'edit: Delete (media menu): the file is removed for good. Result {media, file, kind, removed}',
           '_deleteMedia', errors=_E + ('confirm_required',), destructive=True),
        _w('workspace.graphic.delete', graphic_delete, (_uuid('graphic', 'graphic'),),
           'edit: Delete graphic: out of the store, every scene and display state. Result {removed, name}',
           '_deleteGraphic', errors=_E + ('confirm_required',), destructive=True, long_running=True),
    ]


# --------------------------------------------------------------------------- FF-0399 (step 4 S4 phase 2)
# After FF-0399 a declined Delete Plot Definition removes nothing, so the window no
# longer calls workspace.plot.function_object.remove then (D-S6B-5 is gone); the
# operation stays, its description drops the "declined" clause.  Appended: the
# lines above are register-cited (FF-H712).
_operations_with_the_declined_clause = operations
_FUNCTION_OBJECT_REMOVE_DESCRIPTION = (
    'edit: the function object of a plot named name out of the project and system/controlDict '
    '(Delete Plot Definition removes it with the plot, on the yes only). Result {name, error}')


def _operations_without_the_declined_clause() -> list:
    import dataclasses
    return [dataclasses.replace(op, description=_FUNCTION_OBJECT_REMOVE_DESCRIPTION)
            if op.id == 'workspace.plot.function_object.remove' else op
            for op in _operations_with_the_declined_clause()]


_operations_without_the_declined_clause.__name__ = 'operations'
_operations_without_the_declined_clause.__qualname__ = 'operations'
_operations_without_the_declined_clause.__wrapped__ = _operations_with_the_declined_clause
operations = _operations_without_the_declined_clause
