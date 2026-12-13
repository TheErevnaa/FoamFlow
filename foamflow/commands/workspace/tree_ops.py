# -*- coding: utf-8 -*-
"""The Results object tree, the grouped action bar and the graphic editor's
property tools, by value (S6-unlisted part 3).

* ``workspace.tree.eye.click`` -- a click on a row's eye (Alt+click: show
  only these, again: show all); ``workspace.tree.new`` -- the "+" of a group
  row and the items of a category row's "+" menu (by value the menu is not
  shown: the key is the item); ``workspace.surface.duplicate`` -- the
  duplicate glyph of a surface row and the surface menu's Duplicate;
  ``workspace.scene.rename`` -- Rename... of a scene (an image's Rename... is
  ``workspace.media.rename``). The duplicate glyph and Duplicate entry of a
  graphic row get no route: that duplicate never works today (D-S6B-4).
* ``workspace.action_bar.state`` / ``workspace.action_bar.trigger`` -- the
  ＋ New, Capture and Save menus' entries and the fit / refresh / console
  buttons. An entry runs exactly what the bar runs (the original button,
  menu action or canvas slot); "New definition…" takes the report or plot
  type as ``type`` instead of asking it.
* ``workspace.graphic_editor.*`` -- the editor open for a graphic (Edit
  graphic...): Search properties, Show advanced, a section heading's
  collapse, Reset display, Undo.

Each runs one method of the page's provider (``host.attach('workspace', ...)``,
``results_workspace_page.WorkspaceCommandHost``); no page: ``precondition_failed``
reason ``no_window``.
"""
from __future__ import annotations

from ..errors import ExecutionFailed, CommandError
from ..operations import Operation, Param
from ..shell import kit
from . import page_rules as R
from .window_ops import CATEGORIES, _w

FAMILY = 'workspace'
_TREE = 'view.results.workspace.results_tree.ResultsTree'
_BAR = 'view.results.workspace.results_action_bar.ResultsActionBar'
_TOOLS = 'view.results.workspace.property_tools.PropertyTools'
_PAGE = 'view.results.workspace.results_workspace_page.ResultsWorkspacePage'

#: the action bar's icon buttons (entry keys of workspace.action_bar.trigger)
BAR_ICONS = ('fit', 'refresh', 'console')


def _scene_rename(scene, name) -> dict:
    try:
        out = R.rename_scene({'scene': scene, 'name': name})
    except CommandError:
        raise
    except Exception as exc:   # noqa: BLE001 - the store refused
        raise ExecutionFailed(str(exc), cause=exc, reason='refused') from exc
    from .page_ops import _changed
    _changed('scene', select=None)
    return out


def _entry(entry, type=None):
    if not isinstance(entry, str) or not entry:
        raise kit.bad('entry', 'empty', 'an entry key (see workspace.action_bar.state)')


def operations() -> list:
    no_editor = ('the graphic editor (Edit graphic...; none open: precondition_failed reason no_editor)')
    return [
        # ------------------------------------------------------------------ the tree
        _w('workspace.tree.eye.click', 'treeEyeClick',
           (Param('category', 'string', choices=CATEGORIES, description='the Results category of the row'),
            Param('key', 'string', required=False, default='',
                  description="'' the category row; a group key (contours, plane, ...) or section key (cuts, "
                              'onSurfaces, ...); or an object id (a graphic\'s or surface\'s uuid)'),
            Param('isolate', 'boolean', required=False, default=False,
                  description='Alt+click: show only these (when they are already the only ones shown: show all)')),
           errors=('not_applicable',),
           description='A click on a tree row\'s eye: show or hide the object, or every object under a group, '
                       'section or category, in the Results canvas. A row without an eye: not_applicable reason '
                       'no_eye. Result {category, key, eye}', source=f'{_TREE}.clickEye'),
        _w('workspace.tree.new', 'treeNew',
           (Param('category', 'string', choices=('surfaces', 'graphics'), description='surfaces or graphics'),
            Param('key', 'string', description='a group key of the category (graphics: mesh, contours, vectors, '
                                               'pathlines, particleTracks, more), or the kind of a surface (the '
                                               'items of the Surfaces "+" menu: plane, disk, sphere, region, '
                                               'curve, the derived kinds, ...)')),
           description='The "+" of a tree group row, or an item of a category row\'s "+" menu (by value the '
                       'menu is not shown): opens the editor of a new surface of that kind, or of a new graphic '
                       'with the group\'s preset (Mesh adds the mesh display graphic at once, a store write). '
                       'Result {category, key}', source=f'{_TREE}._dispatchNew', writes=True, transaction='layer'),
        _w('workspace.surface.duplicate', 'duplicateSurface',
           (Param('surface', 'string', description='the surface uuid'),),
           description='The duplicate glyph of a surface row and the surface menu\'s Duplicate: a copy of the '
                       'surface under the next free name (a store write; runs in the background, as the '
                       'window\'s; a failure is the window\'s warning). Result {surface, started}',
           source=f'{_PAGE}._duplicateSurface', writes=True, transaction='layer'),
        Operation('workspace.scene.rename', FAMILY, _scene_rename,
                  (Param('scene', 'string', description='the scene uuid'),
                   Param('name', 'string', description='the new name (stripped; blank or another scene\'s '
                                                       'name is refused with the window\'s text)')),
                  result='object', errors=('validation_failed', 'not_found', 'execution_failed'),
                  description='edit: Rename... of a scene (tree menu). The same name writes nothing. Result the '
                              'scene and renamed', writes=True, transaction='layer', source=f'{_PAGE}._renameRef'),
        # ------------------------------------------------------------------ the action bar
        _w('workspace.action_bar.state', 'actionBarState',
           description='query: the action bar: the page it serves, every entry of its ＋ New, Capture and Save '
                       'menus and of the Animations page\'s New animation menu (key, label, enabled and shown, '
                       'as the menu shows them), and the fit / refresh / console buttons',
           source=f'{_BAR}.syncEnabled'),
        _w('workspace.action_bar.trigger', 'actionBarTrigger',
           (Param('entry', 'string', description='an entry key of workspace.action_bar.state (new.surface.plane, '
                                                 'capture.Image, save.Save Scene, ...) or fit, refresh, console'),
            Param('type', 'string', required=False, default=None, nullable=True,
                  description='for a "New definition…" entry: the report or plot type (Force, Flux, XY, ...); '
                              'given, the type picker is not shown')),
           check=_entry, errors=('precondition_failed',),
           description='Run an action-bar entry or button: exactly what the bar runs (the original toolbar '
                       'button, menu action or Results-canvas slot; what that opens or asks, it opens or asks, '
                       'e.g. Save Scene asks the name: the by-value form is workspace.scene.save). A disabled '
                       'entry: precondition_failed reason disabled; an entry whose control is gone: reason '
                       'missing. Result {entry, ran}', source=f'{_BAR}._run', writes=True, transaction='layer'),
        # ------------------------------------------------------------------ the graphic editor's tools
        _w('workspace.graphic_editor.state', 'editorToolsState',
           description='query: ' + no_editor + ': the graphic, the search text, Show advanced, the collapsed '
                       'sections, the rows shown per tab, the current tab, the Undo depth and whether Undo and '
                       'Reset display are enabled', source=_TOOLS),
        _w('workspace.graphic_editor.search.set', 'editorSearch',
           (Param('text', 'string', description="the search text ('' shows every row)"),),
           description='Search properties… of ' + no_editor + ': show only the rows whose label, section or '
                       'text matches; the first tab with a match comes forward. Result {text, matches}',
           source=f'{_TOOLS}.apply'),
        _w('workspace.graphic_editor.advanced.set', 'editorAdvanced',
           (Param('on', 'boolean', description='show or hide'),),
           description='Show advanced of ' + no_editor + ': show the rarely used rows in place (remembered '
                       'for the session). Result {on}', source=f'{_TOOLS}._advancedToggled'),
        _w('workspace.graphic_editor.section.set', 'editorSection',
           (Param('tab', 'string', description='the tab title (Colour, Display, Filters, ...)'),
            Param('section', 'string', description='the section heading (Appearance, Lighting, Clip, ...)'),
            Param('collapsed', 'boolean', description='collapse or expand')),
           description='A click on a section heading of ' + no_editor + ': collapse or expand it (remembered '
                       'for the session). Result {tab, section, collapsed}', source=f'{_TOOLS}.toggleSection'),
        _w('workspace.graphic_editor.reset', 'editorReset',
           description='Reset display of ' + no_editor + ': the selected display item\'s appearance and filter '
                       'settings back to their defaults; the graphic is saved (a store write, in the background '
                       'as the window\'s) and Undo can bring them back. No display item: precondition_failed '
                       'reason no_item. Result {undo}', source=f'{_TOOLS}.resetDisplay', writes=True,
           transaction='layer'),
        _w('workspace.graphic_editor.undo', 'editorUndo',
           description='Undo of ' + no_editor + ': the settings before the last Save or Reset display; the '
                       'graphic is saved (a store write, in the background as the window\'s). Nothing to undo: '
                       'precondition_failed reason nothing_to_undo. Result {undo}', source=f'{_TOOLS}.undo',
           writes=True, transaction='layer'),
    ]
