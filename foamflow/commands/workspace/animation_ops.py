# -*- coding: utf-8 -*-
"""The Animations page of the Results workspace (S6-5 part d,
``foamflow/view/results/workspace/animations_page.py``) through the command
layer.

Every action of the page is an operation on the live page (provider
``animations``, attached by the page): the operations call the page's own
bodies, so the recipes, the project store (``ResultsAnimations`` text in the
project's ``configuration.h5``, written by the page's ``saveRecipes``), the
render jobs, the system player and the file manager behave as the window's
buttons do. The page calls these operations itself while a project is open.

What the window asks first is a value here: the recipe kind (``new``), the
form's values (``set``), the yes of Delete (``confirm``; plan query
``workspace.animations.state``).
"""
from __future__ import annotations

from ..operations import Param
from ..shell import kit

PART = 'animations'
KINDS = ('time', 'orbit', 'camera', 'sweep')
SECTIONS = ('what', 'time', 'frames', 'output', 'saved')
#: the form's values (AnimationRecipe fields the page's form edits; ``folder`` is its own parameter)
FIELDS = ('type', 'graphics', 'turns', 'sweepSteps', 'camera', 'timeFrom', 'timeTo', 'step', 'fps', 'fmt',
          'resolution', 'quality', 'bitrate', 'loop', 'scale', 'f0', 'f1', 'offscreen', 'background', 'legend',
          'stamp', 'name')
STATE = 'workspace.animations.state'


def store_open() -> bool:
    """A project is open (the page runs its operations only then)."""
    from foamflow.coredb import coredb
    return coredb.loaded()


def check_values(values=None, folder=None, **rest):
    if values is None:
        return None
    if not isinstance(values, dict):
        raise kit.bad('values', 'wrong_type', 'expected an object of recipe fields')
    unknown = sorted(set(values) - set(FIELDS))
    if unknown:
        raise kit.bad('values', 'unknown_field', f'not a field of the form: {unknown}; fields: {list(FIELDS)}')
    if 'type' in values and values['type'] not in KINDS:
        raise kit.bad('values.type', 'not_a_choice', f'one of {list(KINDS)}')
    return None


_RECIPE = ('{id, type, name, folder, fps, fmt, resolution, quality, bitrate, loop, scale, offscreen, '
           'background, legend, stamp, graphics, camera, turns, sweepSteps, timeFrom, timeTo, step, f0, f1, ...}')
STATE_SCHEMA = ('{recipes: [recipe], recordings: [{name, path}], current: string|null (recipe id), '
                'recording: string|null (path), form: recipe|null, frames: integer, output: string|null, '
                'rendering: boolean, preview: boolean, progress: [done, total], note: string, plan_note: string, '
                'buttons: object (key -> [enabled, shown, text]), sections: object (key -> expanded)}; '
                'recipe = ' + _RECIPE)


def operations() -> list:
    w = dict(writes=True)
    return [
        kit.live(STATE, PART, 'state', result=STATE_SCHEMA,
                 description='query: what the Animations page shows: the recipes and the recordings found in '
                             'the case, the selected one, the form, the frame count, the output file, the render '
                             'state and progress, the notes and the buttons. No page open: precondition_failed.'),
        kit.live('workspace.animations.new', PART, 'new',
                 (Param('kind', 'string', required=False, default='time', choices=KINDS,
                        description='Time playback, Orbit, Camera path or Section sweep'),),
                 result='{id: string, recipe: object}',
                 description='"+ New animation": a recipe of that kind, selected, with the graphics shown in '
                             'the viewport; stored in the project.', **w),
        kit.live('workspace.animations.select', PART, 'select',
                 (Param('item', 'string', description='a recipe id, or the path of a recording found in the case'),),
                 result='{current: string|null, recording: string|null}', errors=('not_found',),
                 description='Pick a row of the gallery: its settings fill the form (a recording read-only).'),
        kit.live('workspace.animations.set', PART, 'set',
                 (Param('values', 'object', required=False, nullable=True,
                        description='recipe fields of the form to change: ' + ', '.join(FIELDS)),
                  Param('folder', 'string', required=False, nullable=True, kind='path',
                        description='"Saved to" folder of the selected recipe')),
                 result='{recipe: object}', check=check_values,
                 description='The form\'s fields of the selected recipe (What, Time, Frames, Output, Saved to); '
                             'the page applies the same rules as for typed values (a transparent background only '
                             'for PNG frames, the frame window kept when the frame list moves); stored in the '
                             'project. A recording or nothing selected: precondition_failed.', **w),
        kit.live('workspace.animations.duplicate', PART, 'duplicate', result='{id: string|null}',
                 description='Duplicate: a copy of the selected recipe (of a recording: a Time playback recipe '
                             'with its frame rate and format), selected and stored.', **w),
        kit.live('workspace.animations.delete', PART, 'delete',
                 (Param('id', 'string', required=False, nullable=True,
                        description='the recipe; default the selected one'),),
                 result='{deleted: boolean}', destructive=True, plan_op=STATE, errors=('not_found',),
                 description='Delete (the Del key, the gallery menu): the recipe is removed from the project; '
                             'files it already wrote are kept.', **w),
        kit.live('workspace.animations.rename', PART, 'rename',
                 (Param('name', 'string', required=False, nullable=True,
                        description='the new File name ({id} and {field} are filled in); left out: the cursor '
                                    'goes to the File name field, as the menu entry does'),),
                 result='{name: string}',
                 description='"Rename (File name)": a recipe is named by its File name.', **w),
        kit.live('workspace.animations.preview', PART, 'preview', result='{started: boolean, opened: boolean}',
                 description='Preview: the recipe\'s frames played in the viewport without a file (a recording: '
                             'opened in the system player). Follow it with workspace.animations.state.'),
        kit.live('workspace.animations.render', PART, 'render',
                 result='{started: boolean, id: string|null, path: string|null}',
                 description='Render / Re-render: the recipe\'s frames written to its output file. Returns when '
                             'the render started; progress and the end are in workspace.animations.state '
                             '(rendering, progress, note).'),
        kit.live('workspace.animations.cancel', PART, 'cancel', result='{cancelled: boolean}',
                 description='Cancel: the render or preview stops; no file is kept.'),
        kit.live('workspace.animations.play', PART, 'play', result='{opened: boolean}',
                 description='Play (also a double-click on a row): the output file (or the recording) in the '
                             'system player; not rendered yet: the note says so.'),
        kit.live('workspace.animations.show_in_folder', PART, 'showInFolder', result='{shown: boolean}',
                 description='Show in folder: the output file (or its folder, made when missing) in the file '
                             'manager.'),
        kit.live('workspace.animations.edit_camera_path', PART, 'editCameraPath', result='{opened: boolean}',
                 description='"Edit in Scene Tools > Camera animation": the camera path tool opens.'),
    ]


# ---------------------------------------------------------------------------- defect stage (tail, cited lines keep their place)
# FF-0289: every value of ``set`` is checked against what its form field can
# hold, here by kind (number, whole number, yes/no, text, choice) and on the
# page by the form itself (a combo's items, a spin box's range, the graphics
# chips, the frame window), before anything is put into the form.
NUMBER_FIELDS = ('turns', 'timeFrom', 'timeTo')
INTEGER_FIELDS = ('sweepSteps', 'quality', 'f0', 'f1')
NUMBER_CHOICE_FIELDS = ('step', 'fps', 'bitrate', 'scale')
TEXT_CHOICE_FIELDS = ('type', 'camera', 'fmt', 'resolution', 'background')
BOOL_FIELDS = ('loop', 'offscreen', 'legend', 'stamp')
NULLABLE_FIELDS = ('timeFrom', 'timeTo', 'f1')


def _is_number(value) -> bool:
    import math
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def value_refusal(key: str, value):
    """``(code, message)`` when ``value`` is not of the kind field ``key`` holds, else None."""
    if value is None:
        return None if key in NULLABLE_FIELDS else ('wrong_type', 'a value is expected')
    if key in NUMBER_FIELDS or key in NUMBER_CHOICE_FIELDS:
        return None if _is_number(value) else ('not_a_number', f'{value!r} is not a number')
    if key in INTEGER_FIELDS:
        if not _is_number(value):
            return 'not_a_number', f'{value!r} is not a number'
        return None if float(value).is_integer() else ('not_an_integer', f'{value!r} is not a whole number')
    if key in BOOL_FIELDS:
        return None if isinstance(value, bool) else ('wrong_type', 'true or false is expected')
    if key in TEXT_CHOICE_FIELDS or key == 'name':
        if not isinstance(value, str):
            return 'wrong_type', 'a text is expected'
        if key == 'type' and value not in KINDS:
            return 'not_a_choice', f'one of {list(KINDS)}'
        if key in ('fmt', 'resolution'):
            from foamflow.base.render import animations_render as AR
            keys = [row[0] for row in (AR.FORMATS if key == 'fmt' else AR.RESOLUTIONS)]
            if value not in keys:
                return 'not_a_choice', f'one of {keys}'
        return None
    if key == 'graphics':
        if not isinstance(value, (list, tuple)) or not all(isinstance(v, str) for v in value):
            return 'wrong_type', 'a list of graphic names is expected'
    return None


_check_names_and_type = check_values


def check_values(values=None, folder=None, **rest):     # noqa: F811
    _check_names_and_type(values, folder, **rest)
    if values is None:
        return None
    from ..errors import FieldError, ValidationFailed
    errors = [FieldError(f'values.{key}', *found) for key, found in
              ((k, value_refusal(k, v)) for k, v in values.items()) if found]
    if errors:
        raise ValidationFailed(errors=errors)
    return None


check_values.__wrapped__ = _check_names_and_type


# --------------------------------------------------------------------------- FF-0453 (part)
# Step 4 S4 (2026-11-20): the stored recipes are read without the page (the
# project store the page's saveRecipes writes: FileDB text "ResultsAnimations",
# {"version": 1, "recipes": [...]}), so a caller with no Results window open can
# list them and the files they render to.  Rendering a recipe still needs the
# page (its renderer drives the Results viewport): see _logs/F4S4/OUT_OF_SET.md.
STORE_KEY = 'ResultsAnimations'          # animations_page.STORE_KEY (commands may not import the view)


def stored_recipes() -> dict:
    import json
    from ..errors import ExecutionFailed, PreconditionFailed
    from foamflow.coredb.project import Project
    if not Project.loaded():
        raise PreconditionFailed('no project is open: open a project, then call again', reason='no_project')
    try:
        text = Project.instance().fileDB().getText(STORE_KEY)
    except Exception as exc:   # noqa: BLE001 - FA-A66-4: an unreadable store is not "none"
        raise ExecutionFailed(f'the stored animations could not be read: {exc}', reason='not_read') from exc
    if not text:
        return {'recipes': []}
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ExecutionFailed(f'the stored animations are not readable JSON: {exc}', reason='not_read') from exc
    recipes = list(data.get('recipes', [])) if isinstance(data, dict) else []
    out = []
    for r in recipes:
        if not isinstance(r, dict):
            continue
        rid, name, folder = str(r.get('id', '')), str(r.get('name', '{id}')), str(r.get('folder', '') or '')
        stem = name.replace('{id}', rid).strip() or rid       # AnimationRecipe.fileStem ({field}: per field)
        out.append(dict(r, file_stem=stem, folder=folder))
    return {'recipes': out}


_operationsPageOnly = operations


def operations() -> list:     # noqa: F811
    from ..operations import Operation
    return _operationsPageOnly() + [
        Operation('workspace.animations.recipes', 'workspace', stored_recipes, (),
                  result='{recipes: [recipe + {file_stem: string}]}; recipe = ' + _RECIPE,
                  errors=('no_case', 'precondition_failed', 'execution_failed'),
                  description='query: the animation recipes stored in the open project, read without the '
                              'Animations page (no Results window needed), each with the file stem it renders '
                              'to ("{field}" is replaced per field at render time). No project open: no_case.',
                  reads=True, writes=False, transaction='none',
                  source='view.results.workspace.animations_page.ProjectStore.load'),
    ]


operations.__wrapped__ = _operationsPageOnly


# --------------------------------------------------------------------------- FF-0453 (G3, owner's yes 2026-11-20)
# The recipes are added, changed and removed without the live page.  The page's
# buttons already run workspace.animations.new / set / delete; those three
# operations now answer from the project store when no Animations page is
# attached (a script, the API with no Results window), so the window and a
# headless caller use the same operations.  With the page attached they run on
# the page as before (its list, its form, its store write).  ``set`` takes the
# recipe ``id`` (needed without the page: nothing is selected there; with the
# page it selects that recipe first).  The listing is workspace.animations.recipes.
# Rendering, preview, playing and the other buttons act on what the page shows
# (the render draws its frames in the Results viewport), so without the page
# they refuse, saying so and what to do.
from foamflow.commands.shell import host as _host          # noqa: E402

#: animations_page.AnimationRecipe defaults (tests pin the parity; commands may not import the view)
DEFAULTS = {'type': 'time', 'fps': 24.0, 'scale': 1, 'quality': 85, 'bitrate': 0, 'loop': True,
            'offscreen': True, 'maxFrames': 0, 'fmt': 'mp4', 'step': 1, 'turns': 1.0, 'sweepSteps': 60,
            'folder': '', 'name': '{id}', 'graphics': [], 'camera': 'fixed', 'timeFrom': None, 'timeTo': None,
            'resolution': 'view', 'background': 'screen', 'legend': True, 'stamp': True, 'f0': 0, 'f1': 0,
            'rendered': ''}     # the film last made from it; written by the page only
#: what the page's form offers (animations_page FPS_CHOICES, STEP_CHOICES, BITRATE_CHOICES, MULTIPLIERS,
#: CAMERA_MODES, BACKGROUNDS and its spin boxes' ranges)
CHOICES = {'fps': (12, 24, 25, 30, 60), 'step': (1, 2, 5, 10), 'bitrate': (0, 4, 8, 16, 32),
           'scale': (1, 2, 3, 4), 'camera': ('fixed', 'follow', 'live'),
           'background': ('screen', 'white', 'transparent')}
RANGES = {'turns': (0.5, 20.0), 'sweepSteps': (2, 1000), 'quality': (10, 100)}
PAGE_OPS = {'workspace.animations.new', 'workspace.animations.set', 'workspace.animations.delete'}


def page_open() -> bool:
    """The live Animations page is attached (its operations run on it)."""
    return _host.attached(PART) is not None


def _file_db():
    from foamflow.coredb.project import Project
    from ..errors import NoCase
    if not Project.loaded():
        raise NoCase('no project is open: open a project, then call again')
    return Project.instance().fileDB()


def _read_store(db) -> list:
    import json
    from ..errors import ExecutionFailed
    try:
        text = db.getText(STORE_KEY)
    except Exception as exc:   # noqa: BLE001 - FA-A66-4: an unreadable store is not "none"
        raise ExecutionFailed(f'the stored animations could not be read ({exc}); nothing was changed, '
                              'so the recipes stored there are kept', reason='not_read') from exc
    if not text:
        return []
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ExecutionFailed(f'the stored animations are not readable JSON ({exc}); nothing was changed, '
                              'so the recipes stored there are kept', reason='not_read') from exc
    recipes = data.get('recipes', []) if isinstance(data, dict) else []
    return [dict(r) for r in recipes if isinstance(r, dict)]


def _write_store(db, recipes: list) -> None:
    import json
    from ..errors import PersistenceFailed
    try:
        db.putText(STORE_KEY, json.dumps({'version': 1, 'recipes': recipes}))
    except Exception as exc:   # noqa: BLE001 - the store refused the write
        raise PersistenceFailed(f'the animations could not be stored ({exc}); nothing was saved') from exc


def next_id(recipes: list) -> str:
    """animations_page.AnimationsPage._nextId over the stored recipes."""
    ids = {str(r.get('id', '')) for r in recipes}
    counter = 0
    for rid in ids:
        tail = rid[4:] if rid.startswith('anim') else ''
        if tail.isdigit():
            counter = max(counter, int(tail))
    while True:
        counter += 1
        if f'anim{counter}' not in ids:
            return f'anim{counter}'


def _media_folder() -> str:
    try:
        from foamflow.services.results.media_service import MediaService
        root = MediaService.mediaRoot()
        return str(root) if root is not None else ''
    except Exception:   # noqa: BLE001 - no case folder: the recipe has no folder yet
        return ''


def store_refusals(values: dict) -> list:
    """What the page's form would not hold, per field, for a stored recipe
    (no form to ask: its choices and its spin boxes' ranges)."""
    from foamflow.base.render import animations_render as AR
    from ..errors import FieldError
    out = []
    for key, value in values.items():
        if value is None:
            continue
        if key in CHOICES and value not in CHOICES[key]:
            out.append(FieldError(f'values.{key}', 'not_a_choice',
                                  f'{value!r} is not offered; enter one of {list(CHOICES[key])}'))
        elif key in RANGES:
            lo, hi = RANGES[key]
            if not lo <= float(value) <= hi:
                out.append(FieldError(f'values.{key}', 'out_of_range',
                                      f'{value!r} is outside {lo:g} .. {hi:g}; enter a value in that range'))
        elif key == 'fmt' and AR.unavailableReason(value):
            offered = [row[0] for row in AR.FORMATS if not AR.unavailableReason(row[0])]
            out.append(FieldError('values.fmt', 'not_a_choice',
                                  f'{AR.unavailableReason(value)}; enter one of {offered}'))
        elif key in ('f0', 'f1') and int(value) < 0:
            out.append(FieldError(f'values.{key}', 'out_of_range',
                                  f'{value!r} is below 0; enter a frame number from 0 (f1: 0 is the last frame)'))
    t0, t1 = values.get('timeFrom'), values.get('timeTo')
    if t0 is not None and t1 is not None and not out and float(t0) > float(t1):
        out.append(FieldError('values.timeFrom', 'cross_field',
                              f'From ({t0:g}) is after To ({t1:g}); enter a From time at or before To',
                              rule='timeFrom <= timeTo', fields=['values.timeFrom', 'values.timeTo']))
    return out


def _find(recipes: list, rid) -> int:
    from ..errors import NotFound
    for i, r in enumerate(recipes):
        if str(r.get('id')) == rid:
            return i
    ids = [str(r.get('id')) for r in recipes]
    raise NotFound(f'no stored animation recipe {rid!r}; enter one of {ids}', field='id')


def _need_id(rid, recipes: list) -> str:
    from ..errors import PreconditionFailed
    if rid is None:
        ids = [str(r.get('id')) for r in recipes]
        raise PreconditionFailed('no Animations page is open, so no recipe is selected: give the recipe id '
                                 f'(one of {ids}; workspace.animations.recipes lists them)', reason='no_recipe')
    return str(rid)


def store_new(kind='time') -> dict:
    from foamflow.base.render import animations_render as AR
    db = _file_db()
    recipes = _read_store(db)
    recipe = dict(DEFAULTS, id=next_id(recipes), type=kind, folder=_media_folder(), graphics=[])
    if AR.unavailableReason(recipe['fmt']):
        recipe['fmt'] = 'gif'                       # AnimationsPage.newRecipe
    recipes.append(recipe)
    _write_store(db, recipes)
    return {'id': recipe['id'], 'recipe': dict(recipe)}


def store_set(values=None, folder=None, id=None) -> dict:      # noqa: A002 (the parameter's name)
    from ..errors import ValidationFailed
    db = _file_db()
    recipes = _read_store(db)
    index = _find(recipes, _need_id(id, recipes))
    values = dict(values or {})
    check_values(values)
    errors = store_refusals(values)
    if errors:
        raise ValidationFailed(errors=errors)
    recipe = dict(DEFAULTS, **recipes[index])
    recipe.update(values)
    if folder is not None:
        recipe['folder'] = str(folder).strip()
    if 'name' in values:
        recipe['name'] = str(values['name']).strip()
    if recipe.get('background') == 'transparent' and recipe.get('fmt') != 'png':
        recipe['background'] = 'screen'             # recipeFromForm: transparent only for PNG frames
    recipes[index] = recipe
    _write_store(db, recipes)
    return {'recipe': dict(recipe)}


def store_delete(id=None) -> dict:      # noqa: A002 (the parameter's name)
    db = _file_db()
    recipes = _read_store(db)
    index = _find(recipes, _need_id(id, recipes))
    del recipes[index]
    _write_store(db, recipes)
    return {'deleted': True}


_STORE_FN = {'workspace.animations.new': store_new, 'workspace.animations.set': store_set,
             'workspace.animations.delete': store_delete}
_WHY = {'workspace.animations.render': 'its frames are drawn in the Results viewport',
        'workspace.animations.preview': 'its frames are played in the Results viewport'}


def _page_or_store(op_id, page_fn, store_fn):
    def fn(**kwargs):
        return page_fn(**kwargs) if page_open() else store_fn(**kwargs)
    fn.__name__ = fn.__qualname__ = op_id.replace('.', '_')
    return fn


def page_only_text(op_id: str) -> str:
    why = _WHY.get(op_id, 'it acts on what the page shows')
    return (f'{op_id} needs the Animations page of the Results window ({why}); open the Results window '
            'and its Animations page, then call again. Without it the stored recipes are listed with '
            'workspace.animations.recipes and added, changed and removed with workspace.animations.new, '
            '.set and .delete (give the recipe id).')


def _page_only(op_id, page_fn):
    from ..errors import NotReady, PreconditionFailed

    def fn(**kwargs):
        try:
            return page_fn(**kwargs)
        except (NotReady, PreconditionFailed) as exc:
            reason = getattr(exc, 'reason', '') or exc.details.get('reason', '')
            if reason not in ('no_window', f'no_{PART}'):
                raise
            raise type(exc)(page_only_text(op_id), reason=reason) from exc
    fn.__name__ = fn.__qualname__ = op_id.replace('.', '_')
    return fn


_operationsStoreListOnly = operations


def operations() -> list:     # noqa: F811
    import dataclasses
    out = []
    for op in _operationsStoreListOnly():
        if op.id in PAGE_OPS:
            params = op.params
            if op.id == 'workspace.animations.set':
                params = params + (Param('id', 'string', required=False, nullable=True,
                                         description='the recipe; default the selected one (needed when no '
                                                     'Animations page is open)'),)
            errors = tuple(sorted(set(op.errors) | {'no_case', 'not_found', 'persistence_failed',
                                                    'execution_failed'}))
            op = dataclasses.replace(
                op, fn=_page_or_store(op.id, op.fn, _STORE_FN[op.id]), params=params, errors=errors,
                description=op.description + ' No Animations page open: done on the recipes stored in the '
                                             'open project (no Results window needed).')
        elif op.id.startswith('workspace.animations.') and op.id != 'workspace.animations.recipes':
            op = dataclasses.replace(op, fn=_page_only(op.id, op.fn))
        out.append(op)
    return out


operations.__wrapped__ = _operationsStoreListOnly


# FF-0462 (one code path, 2026-11-20): the page's autosave (300 ms after an edit, and at once after each
# operation above) is an operation too: workspace.animations.save writes the page's recipes to the
# project store (ResultsAnimations in configuration.h5). The page's store calls it whenever no operation
# is running already. Appended so no register-cited line moves (FF-H712).
_operationsBeforeSave = operations


def operations() -> list:     # noqa: F811
    return _operationsBeforeSave() + [
        kit.live('workspace.animations.save', PART, 'save', result='{saved: boolean}', writes=True,
                 errors=('execution_failed',),
                 description="The page's autosave at once: the recipes as the page holds them are written to the "
                             'open project (saved false: no project, or the stored recipes could not be read and '
                             'would be replaced; the page says so). The page runs it 300 ms after an edit.',
                 source='view.results.workspace.animations_page.AnimationsPage.saveRecipes'),
    ]


operations.__wrapped__ = _operationsBeforeSave
