# -*- coding: utf-8 -*-
"""The Images page of the Results workspace (S6-5 part c,
``foamflow/view/results/workspace/images_page.py`` and ``image_recipes.py``)
through the command layer.

Every action of the page is an operation on the live page (provider
``images``, attached by the page): the operations call the page's own bodies,
so the export form, the selection, the exports, the project store
(``<case>/results/media/.images_page.json``: export settings, user presets,
recipes) and the files written behave as the window's controls do. The page
calls these operations itself while a project is open.

What the window asks first is a value here: the preset's name (Save as
preset...), the export folder (Browse...), the region (Draw the region on the
model: four view fractions).

Part c1, the export form:

* ``workspace.images.state`` -- query: what the page shows.
* ``.settings.set`` -- fields of the export form by value (``values``), each
  as its control sets it; ``editing`` keeps the file-name pattern as typed (its
  extension follows when editing ends, as in the window).
* ``.preset.apply`` / ``.preset.save`` -- a "Start from" button; Save as preset.
* ``.settings.save`` -- Save settings (with the project; none open: for the
  session).
* ``.region.draw`` / ``.region.set`` -- Draw the region on the model (opens the
  rubber band); the region drawn.

Part c2, the selection bar, the gallery, the preview and the export buttons:

* ``.filter.set`` -- a filter chip.
* ``.select.click`` / ``.select.group`` / ``.select.by`` / ``.select.set`` -- a
  card clicked (Ctrl, Shift; its box is a Ctrl click), a group's box, Select
  (All shown, None, Invert, by kind, Same kind; All shown box, Clear, Ctrl+A,
  Esc), the rubber band (the items it ends with).
* ``.preview.step`` / ``.preview.show`` -- Previous / Next; Preview (right-click).
* ``.export`` -- Export, Export N files, Export as, Export this one.
* ``.copy`` -- Copy (to the clipboard, as a PNG).
* ``.item.edit`` / ``.item.duplicate`` -- the card's edit and copy buttons,
  double-click.

Part c3, the recipe box ("How <file> is made"):

* ``.recipe.open`` -- the box on a saved file's recipe.
* ``.recipe.show`` / ``.recipe.recreate`` / ``.recipe.save_new`` -- Show on
  model, Re-create, Save as new image, with the box's fields (``values``).
* ``.recipe.close`` -- Close.
"""
from __future__ import annotations

from ..operations import Param
from ..shell import kit

PART = 'images'
STATE = 'workspace.images.state'

_FORMATS = {'raster': ('png', 'jpg', 'tiff', 'bmp'), 'vector': ('pdf', 'svg', 'eps', 'ps')}
#: the export form's fields (images_page.ExportSettings) -> (type, choices or (lo, hi))
FIELDS = {
    'ftype': ('choice', tuple(_FORMATS)),
    'fmt': ('choice', _FORMATS['raster'] + _FORMATS['vector']),
    'colour': ('choice', ('colour', 'gray', 'mono')),
    'orient': ('choice', ('landscape', 'portrait')),
    'jq': ('integer', (50, 100)),
    'pngc': ('integer', (0, 9)),
    'tiffc': ('choice', ('none', 'lzw', 'deflate', 'packbits')),
    'vec3d': ('choice', ('raster', 'vector')),
    'vecres': ('integer', (72, 2400)),
    'smode': ('choice', ('window', 'pixels', 'print')),
    'mult': ('choice', (1, 2, 3, 4, 8)),
    'pw': ('integer', (16, 20000)),
    'ph': ('integer', (16, 20000)),
    'mmw': ('number', (10.0, 2000.0)),
    'dpi': ('integer', (72, 2400)),
    'aa': ('choice', (0, 2, 4, 8)),
    'crop': ('choice', ('none', 'tight', 'aspect', 'custom')),
    'margin': ('integer', (0, 500)),
    'aspect': ('choice', ('16:9', '4:3', '3:2', '1:1', 'A4')),
    'cx0': ('number', (0.0, 100.0)),
    'cy0': ('number', (0.0, 100.0)),
    'cx1': ('number', (0.0, 100.0)),
    'cy1': ('number', (0.0, 100.0)),
    'bg': ('choice', ('screen', 'white', 'transparent', 'colour')),
    'bgc': ('colour', None),
    'paper': ('boolean', None),
    'rmw': ('boolean', None),
    'rmtol': ('integer', (0, 60)),
    'rmsoft': ('boolean', None),
    'rmkeep': ('boolean', None),
    'legend': ('boolean', None),
    'axes': ('boolean', None),
    'stamp': ('boolean', None),
    'ann': ('boolean', None),
    'title': ('boolean', None),
    'ttl': ('string', None),
    'ruler': ('boolean', None),
    'times': ('choice', ('current', 'all', 'range')),
    'tFrom': ('number', (0.0, 1.0e9)),
    'tTo': ('number', (0.0, 1.0e9)),
    'tEvery': ('number', (0.0, 1.0e9)),
    'cam': ('choice', ('own', 'current')),
    'folder': ('string', None),
    'pattern': ('string', None),
    'exists': ('choice', ('number', 'overwrite', 'ask')),
    'pdf1': ('boolean', None),
    'zip': ('boolean', None),
    'after': ('after', ('open', 'clip')),
}
#: the built-in "Start from" presets (images_page.PRESETS); user presets are ``user:<name>``
PRESETS = ('report', 'slide', 'journal', 'web', 'cutout', 'vector')
USER_PREFIX = 'user:'


def store_open() -> bool:
    """A project is open (the page runs its operations only then)."""
    from foamflow.coredb import coredb
    return coredb.loaded()


def _check_value(key, value):
    kind, rule = FIELDS[key]
    where = f'values.{key}'
    if kind == 'boolean':
        if not isinstance(value, bool):
            raise kit.bad(where, 'wrong_type', 'expected true or false')
    elif kind in ('string', 'colour'):
        if not isinstance(value, str):
            raise kit.bad(where, 'wrong_type', 'expected a string')
        if kind == 'colour' and not _is_hex(value):
            raise kit.bad(where, 'schema_refused', 'expected a colour #rrggbb', reason='invalid')
    elif kind == 'choice':
        if isinstance(value, bool) or value not in rule:
            raise kit.bad(where, 'not_a_choice', f'one of {list(rule)}')
    elif kind == 'after':
        if not isinstance(value, list) or any(v not in rule for v in value):
            raise kit.bad(where, 'not_a_choice', f'a list of {list(rule)}')
    else:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or (
                kind == 'integer' and int(value) != value):
            raise kit.bad(where, 'wrong_type', f'expected {"an integer" if kind == "integer" else "a number"}')
        lo, hi = rule
        if not lo <= value <= hi:
            raise kit.bad(where, 'out_of_range', f'between {lo} and {hi}')


def _is_hex(text: str) -> bool:
    import re
    return re.fullmatch(r'#[0-9A-Fa-f]{6}', text or '') is not None


def check_values(values=None, editing=False, **rest):
    if not isinstance(values, dict) or not values:
        raise kit.bad('values', 'empty', 'an object of export-form fields: ' + ', '.join(FIELDS))
    unknown = sorted(set(values) - set(FIELDS))
    if unknown:
        raise kit.bad('values', 'unknown_field', f'not a field of the form: {unknown}')
    for key, value in values.items():
        _check_value(key, value)
    if 'fmt' in values:
        ftype = values.get('ftype')
        if ftype is not None and values['fmt'] not in _FORMATS[ftype]:
            raise kit.bad('values.fmt', 'not_a_choice', f'a {ftype} format: {list(_FORMATS[ftype])}')
    return None


def check_preset(preset=None, **rest):
    if not isinstance(preset, str) or not (preset in PRESETS or preset.startswith(USER_PREFIX)):
        raise kit.bad('preset', 'not_a_choice', f'one of {list(PRESETS)} or a saved preset ({USER_PREFIX}<name>)')
    return None


def check_name(name=None, **rest):
    if not isinstance(name, str) or not name.strip():
        raise kit.bad('name', 'empty', 'the name of the preset')
    return None


def check_region(x0=None, y0=None, x1=None, y1=None, **rest):
    for key, v in (('x0', x0), ('y0', y0), ('x1', x1), ('y1', y1)):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0.0 <= v <= 1.0:
            raise kit.bad(key, 'out_of_range', 'a fraction of the view, 0 to 1')
    if x1 <= x0 or y1 <= y0:
        raise kit.bad('x1', 'cross_field', 'the region needs a width and a height (x0 < x1, y0 < y1)', rule='region_size', fields=['x0', 'x1', 'y0', 'y1'])
    return None


_SETTINGS = '{' + ', '.join(FIELDS) + ', preset}'
STATE_SCHEMA = ('{items: [{id, name, field, group, kind, path}], filter: string, chips: [[key, label, selected, '
                'total]], selected: [string], anchor: string|null, counts: {n, nt, files}, settings: '
                + _SETTINGS + ', rows: [string] (form rows shown), presets: [{key, name, description, user}], '
                'export: {enabled, text, title, summary}, preview: {item: string|null, index, count}, '
                'recipe: {open, file, recipe, note, busy}, exporting: boolean, status: string}')


def operations() -> list:
    return operations_c1() + operations_c2() + operations_c3()


def operations_c1() -> list:
    w = dict(writes=True)
    return [
        kit.live(STATE, PART, 'state', result=STATE_SCHEMA,
                 description='query: what the Images page shows: the items and their groups, the filter and its '
                             'chips, the selection, the file counts, the export form (settings and the rows '
                             'shown), the presets, the export buttons, the preview, the recipe box and the '
                             'status line. No page open: precondition_failed.'),
        kit.live('workspace.images.settings.set', PART, 'setSettings',
                 (Param('values', 'object', description='export-form fields to change: ' + ', '.join(FIELDS)),
                  Param('editing', 'boolean', required=False, default=False,
                        description='the file-name pattern is still being typed: kept as typed (its extension '
                                    'is put in step when editing ends)')),
                 result='{settings: object, rows: [string]}', check=check_values,
                 description='The export form\'s fields, each as its control sets it (a format outside the file '
                             'type moves to the type\'s first, the pattern takes the format\'s extension, a '
                             'changed field makes the preset "custom"); the preview and the counts follow. The '
                             'folder is a path (Browse... asks for it in the window).'),
        kit.live('workspace.images.preset.apply', PART, 'applyPreset',
                 (Param('preset', 'string', description='a built-in preset (' + ', '.join(PRESETS) + ') or a '
                                                        'saved one (user:<name>)'),),
                 result='{preset: string, settings: object}', check=check_preset, errors=('not_found',),
                 description='A "Start from" button: the preset\'s values put in the form.'),
        kit.live('workspace.images.preset.save', PART, 'savePreset',
                 (Param('name', 'string', description='the name of the preset (the window asks for it)'),),
                 result='{preset: string, persistent: boolean}', check=check_name,
                 description='Save as preset...: the form\'s look (not the folder, the file names or the '
                             'Afterwards actions) kept under the name, with the project; it becomes a "Start '
                             'from" button and an "Export as" entry.', **w),
        kit.live('workspace.images.settings.save', PART, 'saveSettings', result='{persistent: boolean}',
                 description='Save settings: the export form kept with the project (none open: for this '
                             'session).', **w),
        kit.live('workspace.images.region.draw', PART, 'drawRegion', result='{target: string}',
                 description='"Draw the region on the model": a rubber band over the model view (over the '
                             'preview when the model view is not shown) sets the crop region when it is drawn. '
                             'target: model | preview. By value: workspace.images.region.set.'),
        kit.live('workspace.images.region.set', PART, 'setRegion',
                 tuple(Param(k, 'number', description=d) for k, d in (
                     ('x0', 'left edge, fraction of the view width (0 to 1)'),
                     ('y0', 'top edge, fraction of the view height'),
                     ('x1', 'right edge'), ('y1', 'bottom edge'))),
                 result='{settings: object}', check=check_region,
                 description='The region drawn: crop Region, as percentages of the view.'),
    ]


# --------------------------------------------------------------------------- c2: selection, gallery, preview, export
#: Select (the page's menu, the All shown box, Clear, Ctrl+A, Esc): key -> what it does
SELECT_KEYS = {'all': 'every shown item', 'none': 'nothing (hidden items too)', 'inv': 'invert the shown items',
               'gfx': 'graphics on the model', 'chart': 'plots and monitor charts', 'scene': 'scenes',
               'file': 'saved files', 'same': 'same kind as the last clicked',
               'none_shown': 'the shown items off (the All shown box when all are selected)'}
_SELECTION = '{selected: [string], filter: string, anchor: string|null}'


def _check_id(field, value):
    if not isinstance(value, str) or not value:
        raise kit.bad(field, 'empty', 'an item id (workspace.images.state items[].id)')


def check_item(item=None, **rest):
    _check_id('item', item)
    return None


def check_filter(key=None, **rest):
    if not isinstance(key, str) or not key:
        raise kit.bad('key', 'empty', "'all' or a group (workspace.images.state chips)")
    return None


def check_group(group=None, **rest):
    if not isinstance(group, str) or not group:
        raise kit.bad('group', 'empty', 'a group (workspace.images.state items[].group)')
    return None


def check_click(item=None, ctrl=False, shift=False, **rest):
    _check_id('item', item)
    for key, v in (('ctrl', ctrl), ('shift', shift)):
        if not isinstance(v, bool):
            raise kit.bad(key, 'wrong_type', 'expected true or false')
    return None


def check_select_by(key=None, **rest):
    if key not in SELECT_KEYS:
        raise kit.bad('key', 'not_a_choice', f'one of {list(SELECT_KEYS)}')
    return None


def check_items(items=None, **rest):
    if not isinstance(items, list):
        raise kit.bad('items', 'wrong_type', 'a list of item ids')
    for k, v in enumerate(items):
        _check_id(f'items[{k}]', v)
    return None


def check_step(delta=None, **rest):
    if isinstance(delta, bool) or not isinstance(delta, int):
        raise kit.bad('delta', 'wrong_type', 'an integer (-1 previous, 1 next)')
    return None


def check_export(items=None, preset=None, **rest):
    if items is not None and preset is not None:
        raise kit.bad('preset', 'cross_field', 'give items or preset, not both', rule='items_or_preset', fields=['items', 'preset'])
    if items is not None:
        check_items(items)
    if preset is not None:
        check_preset(preset)
    return None


def operations_c2() -> list:
    w = dict(writes=True)
    item = Param('item', 'string', description='an item id (workspace.images.state items[].id)')
    return [
        kit.live('workspace.images.filter.set', PART, 'setFilter',
                 (Param('key', 'string', description="'all' or a group"),),
                 result=_SELECTION, check=check_filter, errors=('not_found',),
                 description='A filter chip: the gallery shows one group (or all). Items selected under another '
                             'filter stay selected.'),
        kit.live('workspace.images.select.click', PART, 'selectClick',
                 (item, Param('ctrl', 'boolean', required=False, default=False,
                              description='Ctrl: add or remove the item'),
                  Param('shift', 'boolean', required=False, default=False,
                        description='Shift: the shown items from the last clicked to this one')),
                 result=_SELECTION, check=check_click, errors=('not_found',),
                 description='A card clicked: the item alone, or with Ctrl / Shift as in the window (a card\'s '
                             'box is a Ctrl click).'),
        kit.live('workspace.images.select.group', PART, 'selectGroup',
                 (Param('group', 'string', description='a group'),),
                 result=_SELECTION, check=check_group, errors=('not_found',),
                 description='A group\'s box: every shown item of the group, or none of them when all are '
                             'selected.'),
        kit.live('workspace.images.select.by', PART, 'selectBy',
                 (Param('key', 'string', description='; '.join(f'{k}: {v}' for k, v in SELECT_KEYS.items())),),
                 result=_SELECTION, check=check_select_by,
                 description='Select: All shown (Ctrl+A, the All shown box), None (Clear, Esc), Invert, by kind, '
                             'Same kind as the last clicked; none_shown is the All shown box when all are '
                             'selected. They act on the shown items (None: on all).'),
        kit.live('workspace.images.select.set', PART, 'selectSet',
                 (Param('items', 'array', description='the item ids selected'),),
                 result=_SELECTION, check=check_items, errors=('not_found',),
                 description='The rubber band: the selection becomes these items (with Ctrl the band adds to '
                             'what was selected: give both).'),
        kit.live('workspace.images.preview.step', PART, 'previewStep',
                 (Param('delta', 'integer', description='-1 Previous, 1 Next'),),
                 result='{item: string|null, index: integer, count: integer}', check=check_step,
                 description='Previous / Next: the preview shows another selected item (round).'),
        kit.live('workspace.images.preview.show', PART, 'previewShow', (item,),
                 result='{item: string|null, index: integer, count: integer}', check=check_item,
                 errors=('not_found',),
                 description='Preview (right-click on a card): the preview shows this item.'),
        kit.live('workspace.images.export', PART, 'export',
                 (Param('items', 'array', required=False, description='the item ids to export (Export this one); '
                                                                       'none: the selection'),
                  Param('preset', 'string', required=False,
                        description='Export as: the preset put in the form first, then the selection exported')),
                 result='{files: [string], status: string, exporting: boolean}', check=check_export,
                 errors=('not_found',),
                 description='Export: the items (Export this one), or the selection (Export, Export N files, '
                             'Export as with a preset, With the settings below) written with the form\'s '
                             'settings; files are the paths written, status the page\'s line (an empty '
                             'selection, an empty crop or a bad folder is said there).', **w),
        kit.live('workspace.images.show_in_folder', PART, 'showWrittenFolder', result='{shown: boolean}',
                 description='Show in folder (under the export, once files were written): the folder of the '
                             'files just written in the file manager; nothing written yet: shown false.'),
        kit.live('workspace.images.copy', PART, 'copy', (item,),
                 result='{status: string}', check=check_item, errors=('not_found',),
                 description='Copy: the item as a PNG on the clipboard, with the form\'s look.'),
        kit.live('workspace.images.item.edit', PART, 'editItem', (item,),
                 result='{recipe_open: boolean}', check=check_item, errors=('not_found',),
                 description='The card\'s edit button, double-click: a saved file opens its recipe in the recipe '
                             'box; a graphic is selected in the tree.'),
        kit.live('workspace.images.item.duplicate', PART, 'duplicateItem', (item,),
                 result='{status: string}', check=check_item, errors=('not_found', 'precondition_failed'),
                 description='The card\'s copy button on a saved file: the file is copied next to it '
                             '(<name>-copy, numbered). Another item: precondition_failed not_a_saved_file '
                             '(nothing copies a graphic from this page).', **w),
    ]


# --------------------------------------------------------------------------- c3: the recipe box
#: the recipe box's fields (image_recipes.RecipeEditor; base/render/image_recipes_store.ImageRecipe)
RECIPE_FIELDS = {
    'graphicUid': 'the graphic (its uid)', 'field': 'the field (<category>:<name>)',
    'plane': 'XY, YZ or XZ (a graphic on an axis plane only)', 'off': 'the plane position along its normal [m]',
    't': 'the time', 'cmap': 'the colour scale', 'view': 'the camera', 'res': 'the size ("<w> x <h>")',
}
_RECIPE = '{file, graphicUid, graphicName, field, fieldText, component, plane, off, t, cmap, view, camera, ' \
          'cameraView, res, created}'
_RECIPE_STATE = '{open: boolean, file: string|null, recipe: ' + _RECIPE + '|null, note: string, busy: boolean, ' \
                'status: string}'


def check_recipe_values(values=None, **rest):
    from foamflow.base.render.image_recipes_store import CAMERAS, PLANES
    if values is None:
        return None
    if not isinstance(values, dict):
        raise kit.bad('values', 'wrong_type', 'an object of recipe fields: ' + ', '.join(RECIPE_FIELDS))
    unknown = sorted(set(values) - set(RECIPE_FIELDS))
    if unknown:
        raise kit.bad('values', 'unknown_field', f'not a field of the recipe box: {unknown}')
    for key, value in values.items():
        where = f'values.{key}'
        if key in ('off', 't'):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise kit.bad(where, 'wrong_type', 'expected a number')
            if key == 't' and value < 0:
                raise kit.bad(where, 'out_of_range', 'a time, 0 or more')
            continue
        if not isinstance(value, str) or not value:
            raise kit.bad(where, 'wrong_type', 'expected a string')
        if key == 'plane' and value not in PLANES:
            raise kit.bad(where, 'not_a_choice', f'one of {list(PLANES)}')
        if key == 'view' and value not in CAMERAS:
            raise kit.bad(where, 'not_a_choice', f'one of {list(CAMERAS)}')
        if key == 'res':
            import re
            nums = [int(n) for n in re.findall(r'\d+', value)]
            if len(nums) != 2 or not all(nums):
                raise kit.bad(where, 'schema_refused', 'a size "<width> x <height>"', reason='invalid')
    return None


def operations_c3() -> list:
    w = dict(writes=True)
    values = Param('values', 'object', required=False,
                   description='fields of the recipe box to change first (as the box is edited): '
                               + '; '.join(f'{k}: {v}' for k, v in RECIPE_FIELDS.items()))
    edited = ('the recipe as edited in the box (with values on top). No recipe open: precondition_failed '
              'no_recipe; a render already running: the page says so (status).')
    return [
        kit.live('workspace.images.recipe.open', PART, 'openRecipe',
                 (Param('item', 'string', description='a saved file (workspace.images.state items, kind file)'),),
                 result=_RECIPE_STATE, check=check_item, errors=('not_found', 'precondition_failed'),
                 description='"How <file> is made": the recipe box opens on the file\'s stored recipe (none '
                             'stored: the graphic\'s settings now, with a note). Not a saved file: '
                             'precondition_failed not_a_saved_file.'),
        kit.live('workspace.images.recipe.show', PART, 'recipeShow', (values,),
                 result=_RECIPE_STATE, check=check_recipe_values, errors=('precondition_failed',),
                 description='Show on model: ' + edited + ' put on the graphic and kept with the project.', **w),
        kit.live('workspace.images.recipe.recreate', PART, 'recipeRecreate', (values,),
                 result=_RECIPE_STATE, check=check_recipe_values, errors=('precondition_failed',),
                 description='Re-create: ' + edited + ' rendered over the same file; the recipe is stored '
                             'with it.', **w),
        kit.live('workspace.images.recipe.save_new', PART, 'recipeSaveNew', (values,),
                 result=_RECIPE_STATE, check=check_recipe_values, errors=('precondition_failed',),
                 description='Save as new image: ' + edited + ' rendered to the next image-NNNN next to the '
                             'file (the file is kept); the box opens on the new image.', **w),
        kit.live('workspace.images.recipe.close', PART, 'recipeClose', result=_RECIPE_STATE,
                 description='Close the recipe box (nothing is saved).'),
    ]
