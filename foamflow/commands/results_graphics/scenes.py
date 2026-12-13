# -*- coding: utf-8 -*-
"""The Scenes page of the Results workspace as operations (family
``results.scenes``; rewrite stream S6A, S6-4 part 4b).

Store operations (no window needed):

* ``update`` -- a saved scene's members and camera / look
  (``ResultsWorkspaceStateManager.updateScene``): the page's "+ Save the
  current view as a scene" completes the scene the workspace saved with them;
* ``rename`` / ``duplicate`` -- the Rename... and Duplicate buttons of a saved
  scene's card (scene_manage);
* ``macros_save`` -- the macro list of the Screenshot tab
  (``<screenshot folder>/.scene_macros.json``, written atomically).

Window operations (the open Scenes page, through ``shell.host``):
scenes_page.py attaches a provider as the part ``results_scenes`` whose
methods take and return plain JSON values; the command layer never imports
the view. No Scenes page open: ``precondition_failed`` (reason
``no_scenes_page``). A value the page's control would refuse is a
``validation_failed``; nothing here opens a dialog or a menu.

The in-process callers (the page) pass their live ``Scene`` object; a JSON
caller names the scene by its uuid.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable
from uuid import UUID

from ..errors import ExecutionFailed, FieldError, NotFound, ValidationFailed
from ..operations import Operation, Param
from ..shell import host

FAMILY = 'results.scenes'
PART = 'results_scenes'
_SRC = 'view.results.workspace.'

TABS = ('saved', 'tools', 'shot')
AXES = ('X', 'Y', 'Z')
EXPORT3D_FORMATS = ('gltf', 'x3d', 'vrml')
MONTAGE_ACTIONS = ('add', 'clear', 'save')
SHOT_ACTIONS = ('save', 'copy')
CAMERA_PATH_MODES = ('preview', 'save')
MACRO_STORE_NAME = '.scene_macros.json'


def _bad(field: str, code: str, message: str, **extra) -> ValidationFailed:
    return ValidationFailed(message, errors=[FieldError(field, code, message, **extra)])


def _manager():
    from foamflow.base.graphic.scene_model import ResultsWorkspaceStateManager
    return ResultsWorkspaceStateManager


def _is_scene(value) -> bool:
    from foamflow.base.graphic.scene_model import Scene
    return isinstance(value, Scene)


def _uid(value, field: str = 'scene') -> UUID:
    try:
        return UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        raise _bad(field, 'wrong_type', 'a scene uuid') from None


def _find(uid: UUID):
    for scene in _manager().scenes():
        if scene.uuid == uid:
            return scene
    raise NotFound(f'no scene {uid}', field='scene', id=str(uid))


def _resolve(scene):
    """The live Scene of an in-process caller, else the stored one by uuid."""
    return scene if _is_scene(scene) else _find(_uid(scene))


def scene_dict(scene) -> dict:
    return {'scene': str(scene.uuid), 'name': scene.name,
            'members': [{'graphic': str(m.graphicUuid), 'visible': bool(m.visible), 'opacity': float(m.opacity)}
                        for m in scene.members],
            'camera_json': scene.cameraJson or ''}


def _members(value) -> list:
    from foamflow.base.graphic.scene_model import SceneMember
    if not isinstance(value, (list, tuple)):
        raise _bad('members', 'wrong_type', 'members is a list of {graphic, visible?, opacity?}')
    out = []
    for i, m in enumerate(value):
        if not isinstance(m, dict) or 'graphic' not in m:
            raise _bad(f'members[{i}]', 'wrong_type', 'a member is {graphic: uuid, visible?, opacity?}')
        opacity = m.get('opacity', 1.0)
        if isinstance(opacity, bool) or not isinstance(opacity, (int, float)) or not 0.0 <= opacity <= 1.0:
            raise _bad(f'members[{i}].opacity', 'out_of_range', 'opacity is a number from 0 to 1')
        out.append(SceneMember(_uid(m['graphic'], f'members[{i}].graphic'), bool(m.get('visible', True)),
                               float(opacity)))
    return out


# --------------------------------------------------------------------------- store operations
def update(scene, members=None, camera_json=None) -> dict:
    """Store the scene with these members / camera (null keeps the scene's)."""
    target = _resolve(scene)
    if members is not None:
        target.members = _members(members)
    if camera_json is not None:
        if not isinstance(camera_json, str):
            raise _bad('camera_json', 'wrong_type', 'camera_json is the camera and look JSON text')
        if camera_json:
            try:
                json.loads(camera_json)
            except ValueError:
                raise _bad('camera_json', 'schema_refused', 'camera_json is not JSON', rule='invalid') from None
        target.cameraJson = camera_json
    _manager().updateScene(target)
    return scene_dict(target)


def rename(scene, name) -> dict:
    """Rename... of a saved scene: the tree's own rule and texts
    (``workspace.page_rules.rename_scene``); the live scene follows."""
    from ..workspace.page_rules import rename_scene
    uid = scene.uuid if _is_scene(scene) else _uid(scene)
    out = rename_scene({'scene': str(uid), 'name': name})
    if _is_scene(scene):
        scene.name = out['name']
    return {'scene': out['scene'], 'name': out['name'], 'renamed': out['renamed']}


def unique_name(base: str, taken: set) -> str:
    """``base`` if free, else ``base (2)``, ``base (3)`` ... (scene_manage.uniqueName)."""
    base = base.strip()
    if base not in taken:
        return base
    n = 2
    while f'{base} ({n})' in taken:
        n += 1
    return f'{base} ({n})'


def duplicate(scene) -> dict:
    """A new scene with a new uuid, the same members, camera and look, named
    ``<name> copy`` (made unique)."""
    import copy
    from uuid import uuid4
    from foamflow.base.graphic.scene_model import Scene
    source = _resolve(scene)
    try:
        taken = {s.name for s in _manager().scenes()}
    except Exception:   # noqa: BLE001 - scene_manage.sceneNames: an unreadable store has no names
        taken = set()
    twin = Scene(uuid=uuid4(), name=unique_name(f'{source.name} copy', taken),
                 members=copy.deepcopy(source.members), cameraJson=source.cameraJson)
    _manager().addScene(twin)
    return scene_dict(twin)


def _macro_list(value) -> list:
    if not isinstance(value, (list, tuple)):
        raise _bad('macros', 'wrong_type', 'macros is a list of {name, steps}')
    for i, m in enumerate(value):
        if not isinstance(m, dict) or not m.get('name') or not isinstance(m.get('steps'), list):
            raise _bad(f'macros[{i}]', 'wrong_type', 'a macro is {name: text, steps: [step]}')
    return list(value)


def macros_save(path, macros) -> dict:
    """Write the macro list (scene_macros.saveMacros): the folder made, the
    file replaced atomically (a failed write keeps the old file)."""
    from foamflow.core_utils.atomic_io import atomic_write_text
    if not isinstance(path, str) or not path.strip():
        raise _bad('path', 'empty', 'a file path is required')
    items = _macro_list(macros)
    target = Path(path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(target, json.dumps({'version': 1, 'macros': items}, indent=1))
    except OSError as exc:
        raise ExecutionFailed(f'could not write {target}: {exc}', cause=exc, reason='os_error',
                              path=str(target)) from exc
    return {'path': str(target), 'macros': [m['name'] for m in items]}


# --------------------------------------------------------------------------- window operations
def _live(op_id: str, method: str, params: Iterable[Param] = (), *, result: str = 'object',
          description: str = '', errors: Iterable[str] = (), writes: bool = False, transaction: str = 'none',
          long_running: bool = False, check=None, source: str = '') -> Operation:
    """``host.call(PART, method, **kwargs)``: the open Scenes page."""
    def fn(**kwargs):
        if check is not None:
            kwargs = check(**kwargs) or kwargs
        return host.call(PART, method, **kwargs)
    fn.__name__ = op_id.replace('.', '_')
    fn.__qualname__ = fn.__name__
    errs = set(errors) | {'precondition_failed', 'validation_failed'}
    return Operation(op_id, FAMILY, fn, tuple(params), result=result, errors=tuple(sorted(errs)),
                     description=description, reads=True, writes=writes, needs_case=False,
                     long_running=long_running, transaction=transaction, paths_declared=True,
                     source=source or f'window:{PART}.{method}')


def _opt(name, type_, description='', **kw):
    return Param(name, type_, required=False, default=kw.pop('default', None), nullable=True,
                 description=description, **kw)


def _range(field, value, low, high):
    if value is not None and not low <= value <= high:
        raise _bad(field, 'out_of_range', f'{field} must be within {low}..{high} (got {value})')


def _check_camera_path(mode, views=None, duration=None, fps=None):
    if views is not None and (not isinstance(views, (list, tuple)) or not all(isinstance(v, str) for v in views)):
        raise _bad('views', 'wrong_type', 'views is a list of key-view names (+X, +Y, +Z, ISO, named views)')
    _range('duration', duration, 0.1, 3600.0)
    _range('fps', fps, 1, 120)
    return {'mode': mode, 'views': None if views is None else list(views), 'duration': duration, 'fps': fps}


def _check_sweep(axis='X', steps=60):
    _range('steps', steps, 2, 10000)
    return {'axis': axis, 'steps': steps}


def _check_shot(action, folder=None, format=None, scale=None, quality=None, dpi=None, samples=None,
                transparent=None, white_paper=None, legend=None, annotations=None):
    _range('scale', scale, 1, 8)
    _range('quality', quality, 50, 100)
    _range('dpi', dpi, 72, 2400)
    _range('samples', samples, 0, 64)
    if folder is not None and (not isinstance(folder, str) or not folder.strip()):
        raise _bad('folder', 'empty', 'folder is a folder path (null: the page\'s)')
    if format is not None and (not isinstance(format, str) or not format.startswith('.')):
        raise _bad('format', 'wrong_type', 'format is a file suffix such as .png (see results.scenes.state)')
    return {'action': action, 'folder': folder, 'format': format, 'scale': scale, 'quality': quality, 'dpi': dpi,
            'samples': samples, 'transparent': transparent, 'white_paper': white_paper, 'legend': legend,
            'annotations': annotations}


def _check_montage(action, columns=None, captions=None):
    _range('columns', columns, 1, 6)
    return {'action': action, 'columns': columns, 'captions': captions}


def _check_folder(format, folder=None):
    if folder is not None and (not isinstance(folder, str) or not folder.strip()):
        raise _bad('folder', 'empty', 'folder is a folder path (null: the page\'s)')
    return {'format': format, 'folder': folder}


def _check_record(on, name=None):
    if name is not None and not isinstance(name, str):
        raise _bad('name', 'wrong_type', 'name is the macro name')
    return {'on': on, 'name': name}


_SCENE = Param('scene', 'any', description='the scene uuid; in-process: the live Scene',
               schema={'type': 'string', 'format': 'uuid', 'x-also-in-process': 'the live Scene'})   # FF-0524
_MEMBERS = Param('members', 'array', required=False, default=None, nullable=True,
                 description='null keeps the members; else [{graphic: uuid, visible?: bool, opacity?: 0..1}]',
                 schema={'type': ['array', 'null'], 'items': {
                     'type': 'object', 'required': ['graphic'],
                     'properties': {'graphic': {'type': 'string', 'format': 'uuid'}, 'visible': {'type': 'boolean'},
                                    'opacity': {'type': 'number', 'minimum': 0, 'maximum': 1}}}})
_STEP = {'type': 'object', 'required': ['op'], 'properties': {'op': {'type': 'string'}}}
_MACROS = Param('macros', 'array', description='[{name, steps: [{op, ...}]}] (scene, screenshot, montageAdd, '
                                               'montageClear, montageSave, export3d steps)',
                schema={'type': 'array', 'items': {'type': 'object', 'required': ['name', 'steps'],
                                                   'properties': {'name': {'type': 'string', 'minLength': 1},
                                                                  'steps': {'type': 'array', 'items': _STEP}}}})


def operations() -> list:
    errs = ('validation_failed', 'not_found')
    return [
        # ---- the store
        Operation('results.scenes.update', FAMILY, update,
                  (_SCENE, _MEMBERS,
                   Param('camera_json', 'string', required=False, default=None, nullable=True,
                         description='the camera and look JSON text (null keeps it; "" none)')),
                  result='object', errors=errs, writes=True, transaction='layer', needs_case=False,
                  description='edit: store a saved scene with these members and camera / look '
                              '(ResultsWorkspaceStateManager.updateScene; "+ Save the current view as a scene" '
                              'completes the new scene with the live ones). Result {scene, name, members, '
                              'camera_json}',
                  source='base.graphic.scene_model.ResultsWorkspaceStateManager.updateScene'),
        Operation('results.scenes.rename', FAMILY, rename,
                  (_SCENE, Param('name', 'string', description='the new name (stripped; blank or another '
                                                               'scene\'s name is refused with the window\'s text)')),
                  result='object', errors=errs, writes=True, transaction='layer', needs_case=False,
                  description='edit: Rename... of a saved scene\'s card (the same rule as the tree\'s '
                              'workspace.scene.rename). The same name writes nothing. Result {scene, name, renamed}',
                  source=_SRC + 'scene_manage.renameScene'),
        Operation('results.scenes.duplicate', FAMILY, duplicate, (_SCENE,),
                  result='object', errors=errs, writes=True, transaction='layer', needs_case=False,
                  description='edit: Duplicate of a saved scene\'s card: a new scene with the same members, '
                              'camera and look, named "<name> copy" (made unique). Result {scene, name, members, '
                              'camera_json}',
                  source=_SRC + 'scene_manage.duplicateScene'),
        Operation('results.scenes.macros_save', FAMILY, macros_save,
                  (Param('path', 'string', kind='path_out',
                         description=f'the macro file (<screenshot folder>/{MACRO_STORE_NAME})'), _MACROS),
                  result='object', errors=('validation_failed', 'execution_failed'), writes=True,
                  transaction='layer', needs_case=False,
                  description='edit: write the macro list of the Screenshot tab (the folder made, the file '
                              'replaced atomically). Result {path, macros}',
                  source=_SRC + 'scene_macros.saveMacros'),
        # ---- the open Scenes page
        _live('results.scenes.state', 'state',
              description='query: the Scenes page now -- the tab shown, the saved scenes / display states / named '
                          'views it lists, the Scene tools values, the Screenshot options and formats, the composed '
                          'views, the macros and whether one is recording'),
        _live('results.scenes.tab_select', 'selectTab', (Param('tab', 'string', choices=TABS, description='the tab to show'),),
              description='navigation: show the Saved scenes, Scene tools or Screenshot tab (the page reloads it '
                          'as on a click). Result {tab}'),
        _live('results.scenes.scene_save', 'saveScene',
              (Param('name', 'string', description='the scene name (the name prompt\'s answer)'),),
              writes=True, transaction='layer', errors=('not_found', 'execution_failed'),
              description='"+ Save the current view as a scene": the workspace\'s own save '
                          '(workspace.scene.save) under this name, then the new scene completed with the live '
                          'opacity, camera, colour scale, background, lights and annotations '
                          '(results.scenes.update). Result {scene, name, members, camera_json}'),
        _live('results.scenes.camera_path', 'cameraPath',
              (Param('mode', 'string', choices=CAMERA_PATH_MODES,
                     description='preview: fly the camera through the key views; save: store the path and add a '
                                 'Camera path recipe on the Animations page'),
               _opt('views', 'array', 'the key views ticked, in the row\'s order (+X, +Y, +Z, ISO, named views; '
                                      'null: the ticked ones)', schema={'type': ['array', 'null'],
                                                                         'items': {'type': 'string'}}),
               _opt('duration', 'number', 'seconds (0.1..3600; null: the page\'s)'),
               _opt('fps', 'integer', 'frames per second (1..120; null: the page\'s)')),
              check=_check_camera_path, writes=True, transaction='layer', errors=('not_found',),
              description='Camera animation of the Scene tools: Preview or Save as animation. Fewer than two key '
                          'views: precondition_failed reason too_few_views (the page\'s "Tick at least two key '
                          'views."). Result {mode, views, duration, fps, started} (preview) or {mode, views, duration, fps, '
                          'recipe} (save; started, recipe: booleans)'),
        _live('results.scenes.sweep', 'sweep',
              (Param('axis', 'string', required=False, default='X', choices=AXES, description='the axis the planes move along'),
               Param('steps', 'integer', required=False, default=60, description='2..10000',
                     schema={'type': 'integer', 'minimum': 2, 'maximum': 10000})),
              check=_check_sweep, long_running=False, writes=True, transaction='layer',
              description='Sweep of the Scene tools: move each plane clip of the view along the axis in steps, '
                          'then put it back. No plane clip: precondition_failed reason no_plane_clip. '
                          'Result {axis, steps, started}'),
        _live('results.scenes.shot', 'shot',
              (Param('action', 'string', choices=SHOT_ACTIONS,
                     description='save: the next numbered file in the folder; copy: to the clipboard'),
               _opt('folder', 'string', 'the screenshot folder (null: the page\'s)', kind='path_out'),
               _opt('format', 'string', 'the file suffix (.png, .jpg, ...; null: the page\'s)'),
               _opt('scale', 'integer', '1..8'), _opt('quality', 'integer', 'JPEG quality 50..100'),
               _opt('dpi', 'integer', '72..2400'), _opt('samples', 'integer', 'anti-aliasing 0..64 (0: off)'),
               _opt('transparent', 'boolean', 'transparent background (null: the page\'s)'),
               _opt('white_paper', 'boolean', 'white background and dark text (null: the page\'s)'),
               _opt('legend', 'boolean', 'draw the colour legends (null: the page\'s)'),
               _opt('annotations', 'boolean', 'draw the annotations (null: the page\'s)')),
              check=_check_shot, errors=('execution_failed',),
              description='Screenshot tab: set the options given (null keeps the page\'s), then Save screenshot '
                          'or Copy to clipboard. Result {action, path | copied, options}'),
        _live('results.scenes.montage', 'montage',
              (Param('action', 'string', choices=MONTAGE_ACTIONS,
                     description='add: the view as drawn becomes a tile; clear: drop the tiles; save: the tiles '
                                 'composed into the next numbered montage PNG of the screenshot folder'),
               _opt('columns', 'integer', 'columns of the grid (1..6; null: the page\'s)'),
               _opt('captions', 'boolean', 'caption each view (null: the page\'s)')),
              check=_check_montage, writes=True, transaction='layer', errors=('execution_failed',),
              description='Compose views into one image. A failed save: execution_failed with the page\'s text. '
                          'Result {action, tiles, path?}'),
        _live('results.scenes.export3d', 'export3d',
              (Param('format', 'string', choices=EXPORT3D_FORMATS, description='the 3D scene file format'),
               _opt('folder', 'string', 'the screenshot folder (null: the page\'s)', kind='path_out')),
              check=_check_folder, writes=True, transaction='layer', errors=('execution_failed',),
              description='Interactive 3D export: the view\'s renderers through VTK\'s exporter into the next '
                          'numbered scene3d file of the folder. Result {path}'),
        _live('results.scenes.macro_record', 'macroRecord',
              (Param('on', 'boolean', description='start (true) or stop (false) recording'),
               _opt('name', 'string', 'stop: the name the macro is saved under (null or "": not saved, as a '
                                      'cancelled name prompt); the same name replaces that macro')),
              check=_check_record, writes=True, transaction='layer', errors=('execution_failed',),
              description='Macros, Record / Stop: while recording, applying a scene, saving a screenshot, the '
                          'composed-image actions and 3D exports of the page are kept as steps. Result '
                          '{recording, steps, saved}'),
        _live('results.scenes.macro_play', 'macroPlay', (Param('name', 'string', description='the macro'),),
              errors=('not_found',),
              description='Macros, Play: replay the macro\'s steps (a failing step is reported and skipped). '
                          'Result {played, skipped, steps}'),
        _live('results.scenes.macro_delete', 'macroDelete', (Param('name', 'string', description='the macro'),),
              writes=True, transaction='layer', errors=('not_found', 'execution_failed'),
              description='Macros, Delete: remove the macro from the list. Result {deleted, macros}'),
    ]
