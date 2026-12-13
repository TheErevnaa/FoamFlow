# -*- coding: utf-8 -*-
"""The store rules of the Results workspace page's object actions (plain
functions of plain values), lifted from ``results_workspace_page.py``:

* scenes (``_saveActiveWindowAsScene``, ``_addGraphicToScene``,
  ``ScenePanel._memberVisibleChanged`` / ``_memberOpacityChanged`` with
  ``_updateRef``, ``_deleteScene``);
* display states (``_saveCurrentDisplayState``, ``_updateRef``,
  ``_deleteDisplayState``);
* plot definitions (``_newPlotDefinition``, ``_deletePlotDefinition`` +
  ``_deletePlotAndFunctionObject``);
* report definitions and function-object reports (``_newReportDefinition``,
  ``_deleteReport``, ``_duplicateFunctionObjectReport``);
* media files (``_renameMedia``, ``_deleteMedia``);
* the graphic delete's lookup (``_deleteGraphic``).

Every write goes through the model managers, which open their own store
transaction (the operations are ``transaction='layer'``). What the window
asked first (a name, a yes) is a value here.
"""
from __future__ import annotations

from typing import Optional
from uuid import UUID

from ..errors import FieldError, NotApplicable, NotFound, ValidationFailed

REPORT_TYPES = (('Force', 'force'), ('Point', 'point'), ('Surface', 'surface'), ('Volume', 'volume'),
                ('Flux', 'flux'), ('Collateral Fields', 'collateral'), ('Function Object', 'functionObject'),
                ('DPM Summary', 'dpm'))
NEW_REPORT_KINDS = tuple(k for _t, k in REPORT_TYPES if k != 'functionObject')
PLOT_KINDS = ('xy', 'history', 'histogram', 'fft')


def bad(field: str, code: str, message: str) -> ValidationFailed:
    return ValidationFailed(errors=[FieldError(field, code, message)])


def uid_of(value, field: str) -> UUID:
    try:
        return UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        raise bad(field, 'wrong_type', 'a uuid')


def name_of(value, field: str = 'name') -> str:
    """The window refuses an empty name silently; by value it is a field error."""
    if not isinstance(value, str):
        raise bad(field, 'wrong_type', 'a name')
    if not value.strip():
        raise bad(field, 'empty', 'a name is required')
    return value.strip()


def choice(value, field: str, choices) -> str:
    if value not in choices:
        raise bad(field, 'not_a_choice', f'one of {list(choices)}')
    return value


# --------------------------------------------------------------------------- scenes
def _manager():
    from foamflow.base.graphic.scene_model import ResultsWorkspaceStateManager
    return ResultsWorkspaceStateManager


def scene_dict(scene) -> dict:
    return {'scene': str(scene.uuid), 'name': scene.name,
            'members': [{'graphic': str(m.graphicUuid), 'visible': bool(m.visible), 'opacity': float(m.opacity)}
                        for m in scene.members],
            'camera_saved': bool(scene.cameraJson)}


def state_dict(state) -> dict:
    return {'display_state': str(state.uuid), 'name': state.name,
            'graphics': [str(u) for u in state.visibleGraphics], 'camera_saved': bool(state.cameraJson)}


def find_scene(uid):
    key = uid_of(uid, 'scene')
    for scene in _manager().scenes():
        if scene.uuid == key:
            return scene
    raise NotFound(f'no scene {key}', scene=str(key))


def find_display_state(uid):
    key = uid_of(uid, 'display_state')
    for state in _manager().displayStates():
        if state.uuid == key:
            return state
    raise NotFound(f'no display state {key}', display_state=str(key))


def graphics_of(values: dict, field: str = 'graphics') -> list:
    uids = [uid_of(v, field) for v in (values.get(field) or [])]
    if not uids:
        raise NotApplicable('display one or more graphics objects first', reason='no_active_graphics')
    return uids


def save_scene(values: dict) -> dict:
    """``{name, graphics: [uuid], camera_json}``: a new scene of those graphics
    (``_saveActiveWindowAsScene``)."""
    from foamflow.base.graphic.scene_model import Scene
    uids = graphics_of(values)
    scene = Scene.new(name_of(values.get('name')), uids, cameraJson=values.get('camera_json') or '')
    _manager().addScene(scene)
    return scene_dict(scene)


def add_graphic_to_scene(values: dict) -> dict:
    """``{graphic, scene}`` adds the graphic to that scene (once);
    ``{graphic, name}`` makes a new scene of it (``_addGraphicToScene``)."""
    from foamflow.base.graphic.scene_model import Scene, SceneMember
    graphic = uid_of(values.get('graphic'), 'graphic')
    if values.get('scene'):
        scene = find_scene(values['scene'])
        added = graphic not in [m.graphicUuid for m in scene.members]
        if added:
            scene.members.append(SceneMember(graphic))
            _manager().updateScene(scene)
        return dict(scene_dict(scene), created=False, added=added)
    scene = Scene.new(name_of(values.get('name')), [graphic])
    _manager().addScene(scene)
    return dict(scene_dict(scene), created=True, added=True)


def set_scene_member(values: dict) -> dict:
    """``{scene, index, visible, opacity}`` (None keeps) -- the Scene panel's
    member check box and opacity box (``_updateRef``)."""
    scene = find_scene(values.get('scene'))
    index = values.get('index')
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(scene.members):
        raise bad('index', 'out_of_range', f'a member index 0..{len(scene.members) - 1}')
    member = scene.members[index]
    if values.get('visible') is not None:
        if not isinstance(values['visible'], bool):
            raise bad('visible', 'wrong_type', 'true or false')
        member.visible = values['visible']
    if values.get('opacity') is not None:
        v = values['opacity']
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0.0 <= float(v) <= 1.0:
            raise bad('opacity', 'out_of_range', 'a number from 0 to 1')
        member.opacity = float(v)
    _manager().updateScene(scene)
    return scene_dict(scene)


def delete_scene(values: dict) -> dict:
    scene = find_scene(values.get('scene'))
    _manager().removeScene(scene.uuid)
    return {'removed': str(scene.uuid), 'name': scene.name}


# --------------------------------------------------------------------------- display states
def save_display_state(values: dict) -> dict:
    from foamflow.base.graphic.scene_model import DisplayState
    uids = graphics_of(values)
    state = DisplayState.new(name_of(values.get('name')), uids, cameraJson=values.get('camera_json') or '')
    _manager().addDisplayState(state)
    return state_dict(state)


def update_display_state(values: dict) -> dict:
    """``{display_state, graphics, camera_json}``: Update From Active Window."""
    from foamflow.base.graphic.scene_model import DisplayState
    current = find_display_state(values.get('display_state'))
    uids = graphics_of(values)
    state = DisplayState(uuid=current.uuid, name=current.name, visibleGraphics=uids,
                         cameraJson=values.get('camera_json') or '')
    _manager().updateDisplayState(state)
    return state_dict(state)


def delete_display_state(values: dict) -> dict:
    state = find_display_state(values.get('display_state'))
    _manager().removeDisplayState(state.uuid)
    return {'removed': str(state.uuid), 'name': state.name}


# --------------------------------------------------------------------------- plot definitions
def find_plot(uid):
    from foamflow.base.plot.plot_definition import PlotDefinitionManager
    key = uid_of(uid, 'plot')
    for plot in PlotDefinitionManager.plots():
        if plot.uuid == key:
            return plot
    raise NotFound(f'no plot definition {key}', plot=str(key))


def new_plot(values: dict) -> dict:
    """``{name, kind}`` (``_newPlotDefinition``: a definition with no options)."""
    from foamflow.base.plot.plot_definition import PlotDefinition, PlotDefinitionManager
    kind = choice(values.get('kind'), 'kind', PLOT_KINDS)
    plot = PlotDefinition.new(name_of(values.get('name')), kind)
    PlotDefinitionManager.addPlot(plot)
    return {'plot': str(plot.uuid), 'name': plot.name, 'kind': plot.kind}


def remove_plot_function_object(name: str) -> Optional[str]:
    """The plot's function object out of the project and system/controlDict
    (``plot_builder.removeFunctionObject``); the error text, or None."""
    try:
        from foamflow.base.plot import plot_builder
        from foamflow.services.results import result_files
        plot_builder.removeFunctionObject(result_files.case_root(), name)
    except Exception as exc:   # noqa: BLE001 - reported in the result
        return str(exc)
    return None


def delete_plot(values: dict) -> dict:
    """The definition, then its function object; a function object that
    cannot be removed leaves the definition deleted and is reported
    (``function_object_error``), as the window tells it."""
    from foamflow.base.plot.plot_definition import PlotDefinitionManager
    plot = find_plot(values.get('plot'))
    PlotDefinitionManager.removePlot(plot.uuid)
    return {'removed': str(plot.uuid), 'name': plot.name,
            'function_object_error': remove_plot_function_object(plot.name)}


# --------------------------------------------------------------------------- reports
def _reports():
    from foamflow.base.report.report import ReportManager
    return ReportManager


def find_report(uid):
    """A saved report definition or a function-object report."""
    key = uid_of(uid, 'report')
    for report in _reports().getReportDefinitions():
        if report.uuid == key:
            return report
    for report in _reports().getFunctionObjectReports():
        if report.uuid == key:
            return report
    raise NotFound(f'no report {key}', report=str(key))


def report_dict(report) -> dict:
    from foamflow.base.report.report import ReportDefinition
    if isinstance(report, ReportDefinition):
        return {'report': str(report.uuid), 'name': report.name, 'store': 'definition', 'kind': report.kind}
    return {'report': str(report.uuid), 'name': report.name, 'store': 'functionObject',
            'kind': 'functionObject', 'function_object_key': report.functionObjectKey}


def new_report(values: dict) -> dict:
    """``{name, kind}`` (``_newReportDefinition``: options ``{title}``)."""
    from foamflow.base.report.report import ReportDefinition
    kind = choice(values.get('kind'), 'kind', NEW_REPORT_KINDS)
    labels = dict((k, t) for t, k in REPORT_TYPES)
    report = ReportDefinition.new(name_of(values.get('name')), kind, options={'title': labels.get(kind, kind)})
    _reports().addReportDefinition(report)
    return report_dict(report)


def delete_report(values: dict) -> dict:
    from foamflow.base.report.report import ReportDefinition
    report = find_report(values.get('report'))
    if isinstance(report, ReportDefinition):
        _reports().removeReportDefinition(report.uuid)
    else:
        _reports().removeFunctionObjectReport(report.uuid)
    return dict(report_dict(report), removed=True)


def duplicate_function_object_report(values: dict) -> dict:
    """A copy of a saved function-object report under the next free name."""
    import copy as _copy
    from foamflow.base.report.report import FunctionObjectReportConfiguration, ReportDefinition
    report = find_report(values.get('report'))
    if isinstance(report, ReportDefinition):
        raise NotApplicable('only a saved function-object report is duplicated here',
                            reason='not_function_object', report=str(report.uuid))
    duplicate = FunctionObjectReportConfiguration.new(report.functionObjectKey)
    duplicate.name = _reports().newName()
    duplicate.region = report.region
    duplicate.patches = list(report.patches)
    duplicate.fields = list(report.fields)
    duplicate.expressionRefs = list(report.expressionRefs)
    duplicate.direction = _copy.copy(report.direction)
    duplicate.layerCount = report.layerCount
    _reports().addFunctionObjectReport(duplicate)
    return report_dict(duplicate)


# --------------------------------------------------------------------------- media
def find_media(uid):
    from foamflow.services.results.media_service import MediaService
    key = uid_of(uid, 'media')
    for entry in MediaService().entries():
        if entry.uid == key:
            return entry
    raise NotFound(f'no media file {key}', media=str(key))


def media_dict(entry) -> dict:
    return {'media': str(entry.uid), 'file': entry.path.name, 'kind': entry.kind}


def rename_media(values: dict) -> dict:
    """``{media, name}``: the window leaves an unchanged name alone."""
    from foamflow.services.results.media_service import MediaService
    entry = find_media(values.get('media'))
    name = name_of(values.get('name'))
    if name == entry.path.name:
        return dict(media_dict(entry), renamed=False)
    target = MediaService().rename(entry, name)
    return {'media': str(entry.uid), 'file': entry.path.name, 'kind': entry.kind, 'renamed': True,
            'new_file': target.name if target is not None else name}


def delete_media(values: dict) -> dict:
    from foamflow.services.results.media_service import MediaService
    entry = find_media(values.get('media'))
    MediaService().delete(entry)
    return dict(media_dict(entry), removed=True)


# --------------------------------------------------------------------------- graphics
def find_graphic(uid):
    from foamflow.base.graphic.graphics_db import GraphicsDB
    key = uid_of(uid, 'graphic')
    graphic = GraphicsDB().getVisualReports().get(key)
    if graphic is None:
        raise NotFound(f'no graphic {key}', graphic=str(key))
    return graphic


# --------------------------------------------------------------------------- part 3: Rename... of a scene
def rename_scene(values: dict) -> dict:
    """The tree's Rename... of a scene (``scene_manage.renameScene``, line for
    line): the name is stripped; blank or another scene's name is refused with
    the window's own text; the same name writes nothing."""
    scene = find_scene(values.get('scene'))
    name = values.get('name')
    if not isinstance(name, str):
        raise bad('name', 'wrong_type', 'a name')
    name = name.strip()
    problem = ''
    if not name:
        problem = 'A scene needs a name.'
    elif name != scene.name and name in {s.name for s in _manager().scenes() if s.uuid != scene.uuid}:
        problem = f'A scene called "{name}" already exists.'
    if problem:
        raise ValidationFailed(problem, errors=[FieldError('name', 'schema_refused', problem, reason='invalid')])
    renamed = name != scene.name
    if renamed:
        scene.name = name
        _manager().updateScene(scene)
    return dict(scene_dict(scene), renamed=renamed)
