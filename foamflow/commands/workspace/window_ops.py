# -*- coding: utf-8 -*-
"""The Results workspace page's window actions, by value (S6-unlisted part 2b).

These open things in the window (an object, an editor, a tool, a report or
plot window, a file in the system viewer), start a new graphic or surface in
its editor, show a graphic in the Results canvas, start / stop a recording,
toggle the application docks, refresh the lists. Each runs one method of the
page's provider (``host.attach('workspace', ...)``,
``results_workspace_page.WorkspaceCommandHost``); no page: ``precondition_failed``
reason ``no_window``.

An object is named by its category and ``id``: the uuid of a stored object
(a graphic, surface, scene, display state, plot or report definition,
function-object report, media file) or, for the rows that open a tool rather
than an object, the row's kind (``reports``: force, point, surface, volume,
flux, collateral, functionObject, dpm, newReport; ``plots``: xy, history,
histogram, fft; ``view_settings``: views, background, lights, annotations,
colormap; ``animations``: time, orbit, camera).

The view-setting menu's items are the viewport family's operations
(``viewport.camera.*``, ``viewport.background.preset.set``,
``viewport.colormap.log.set``, ``viewport.named_view.*``); they are not
repeated here.
"""
from __future__ import annotations

from ..operations import Param
from ..shell import kit

FAMILY = 'workspace'
PART = 'workspace'

#: ResultsCategory values (the command layer does not import the view)
CATEGORIES = ('surfaces', 'graphics', 'scenes', 'images', 'reports', 'plots', 'display_states', 'view_settings',
              'animations')
#: the presets of the New graphic entries (toolbar buttons, More graphics menu, group menus)
GRAPHIC_PRESETS = ('mesh', 'contour', 'vectors', 'pathlines', 'particleTracks', 'custom')
#: the "<preset> on mid-plane" entries (New graphic menus; GUI register 591)
MID_PLANE_PRESETS = ('contour', 'vectors')
#: scaffold_actions.SCAFFOLD_MENU kinds (Add surface menu, Surfaces menu)
SURFACE_KINDS = ('boundary', 'disk', 'isoSurface', 'line', 'rake', 'parallelogram', 'plane', 'sphere', 'point',
                 'isoClip')
TOOLS = ('scene_tools', 'animation_tools')
TOAST_ACTIONS = ('open', 'show_folder', 'dismiss')

_SRC = 'view.results.workspace.results_workspace_page.ResultsWorkspacePage'


def _cat(desc='the Results category') -> Param:
    return Param('category', 'string', choices=CATEGORIES, description=desc)


def _id() -> Param:
    return Param('id', 'string', description='the object uuid, or the kind of a tool row (see the family notes)')


def _uuid(name: str, what: str) -> Param:
    return Param(name, 'string', description=f'the {what} uuid')


def _w(op_id, method, params=(), description='', source='', **kw):
    errors = tuple(kw.pop('errors', ())) + ('not_found',)
    return kit.live(op_id, PART, method, params, description=description, errors=errors,
                    source=f'{_SRC}.{source}' if source else '', **kw)


def operations() -> list:
    obj = 'Result {category, id, kind, title}'
    return [
        _w('workspace.page.state', 'pageState',
           description='query: the page as the window shows it: active category, selected object, tree filter, '
                       'the graphic shown and the graphics in the Results canvas, recording, application docks, '
                       'Section action, media toast', source='activeCategory'),
        _w('workspace.object.open', 'openObject', (_cat(), _id()),
           description='Open / Display / Activate / Apply an object of the tree (what a double click, the '
                       'context menu\'s first item and the panels\' Open buttons do): a graphic is shown in the '
                       'Results canvas, a scene activated, a display state applied, a plot or report opened in '
                       'its window, a media file opened in the system viewer, a surface opened in its editor, '
                       'a View Settings or Animations row opens its tool. ' + obj, source='_open'),
        _w('workspace.object.edit', 'editObject', (Param('category', 'string', choices=('surfaces', 'graphics'),
                                                         description='surfaces or graphics'), _id()),
           description='Edit graphic... / Edit Surface...: open the object\'s editor. ' + obj, source='_editRef'),
        _w('workspace.graphic.settings.open', 'openGraphicSettings', (_uuid('graphic', 'graphic'),),
           description='Advanced Settings... (graphic panel): show the graphic and open its vector, pathline or '
                       'particle options; another kind gets the window\'s notice. Result {graphic, kind}',
           source='_openAdvancedGraphicSettings'),
        _w('workspace.graphic.add_to_window', 'addGraphicToWindow', (_uuid('graphic', 'graphic'),),
           description='Add To > Active Window: overlay the graphic in the Results canvas. Result {graphic, '
                       'shown}', source='_addToActiveWindow'),
        _w('workspace.graphic.new', 'newGraphic',
           (Param('preset', 'string', choices=GRAPHIC_PRESETS, description='the New entry'),),
           description='New graphic (Contour / Vectors / Streamlines buttons, More graphics menu, the Graphics '
                       'groups\' New...): opens the graphic editor with the preset; Mesh Display adds the mesh '
                       'display graphic at once (a store write). Runs in the background, as the window\'s. '
                       'Result {preset, started}', source='_queueNewGraphic', writes=True, transaction='layer'),
        _w('workspace.graphic.quick_mid_plane', 'quickOnMidPlane',
           (Param('preset', 'string', choices=MID_PLANE_PRESETS, description='contour or vectors'),),
           description='Contour on mid-plane / Vectors on mid-plane (New graphic menus): save a plane surface '
                       'through the model centre, normal to its thinnest direction, then create and show the '
                       'preset graphic on it in one action (quick_graphic.createOnMidPlane; no mesh: the '
                       'window notice). Runs in the background, as the window does. Result {preset, started}',
           source='_quickOnMidPlane', writes=True, transaction='layer'),
        _w('workspace.surface.new', 'newSurface',
           (Param('kind', 'string', choices=SURFACE_KINDS, description='the surface kind'),),
           description='Add surface / New <kind>... / New boundary surface...: opens the surface editor for a '
                       'new surface (it is saved by the editor). Result {kind, opened}', source='_addSurface'),
        _w('workspace.tool.open', 'openTool', (Param('tool', 'string', choices=TOOLS, description='the tool'),),
           description='Scene Tools / Animation buttons: open the Results canvas\'s scene menu or time '
                       'toolbar. Result {tool, opened}', source='_openSceneTools'),
        _w('workspace.recording.toggle', 'toggleRecording',
           description='Record / Start/Stop Recording: stop a running recording (the video is written), or start '
                       'one (the window asks the video settings first). Result {recording}',
           source='_toggleRecording'),
        _w('workspace.application_docks.toggle', 'toggleApplicationDocks',
           description='Show Console / Mesh: show or hide the Console, Mesh, Residuals and Monitor docks. '
                       'Result {visible, text}', source='_toggleApplicationDocks'),
        _w('workspace.refresh', 'refresh', description='Refresh: re-read the workspace objects into the tree. '
                                                       'Result {objects}', source='_populate'),
        _w('workspace.media.show_in_folder', 'showMediaInFolder', (_uuid('media', 'media file'),),
           description='Show in Folder (media menu): open the file\'s folder in the system file browser. '
                       'Result {media, folder}', source='_showMediaInFolder'),
    ]


# --------------------------------------------------------------------------- part 2b-2
def _bundle_path(path=None):
    if path is not None:
        kit.output_path(path, 'path', ('.zip',))


def _row(row):
    if not isinstance(row, int) or isinstance(row, bool) or row < 0:
        raise kit.bad('row', 'out_of_range', 'a row number from 0')


def operations_2b2() -> list:
    """The media toast, the tree filter, the Section action, the remesh event
    timeline panel (the owner's own remeshing feature)."""
    timeline = ('the remesh event timeline (Reports > Remesh events; the panel shows the run of the case it '
                'was opened for; none: precondition_failed reason no_timeline)')
    return [
        _w('workspace.toast.action', 'toastAction',
           (Param('action', 'string', choices=TOAST_ACTIONS, description='open, show_folder or dismiss'),),
           errors=('precondition_failed',),
           description='The "Saved <file>" toast\'s Open (the file in the system viewer), Show in Folder, x. '
                       'No toast shown: precondition_failed reason no_toast. Result {action, file}',
           source='_MediaSavedToast'),
        _w('workspace.tree.filter.set', 'setTreeFilter',
           (Param('text', 'string', description='the filter text; * is a wildcard, empty shows every row'),),
           description='Filter objects...: hide the tree rows whose name does not match (and clears to show '
                       'them all). Result {text, rows}', source='_treeFilter'),
        _w('workspace.section.set', 'setSection', (Param('on', 'boolean', description='open or close'),),
           errors=('not_applicable',),
           description='Section (action bar button, S): open or close the interactive section tool on the '
                       'selected plane surface (or the plane of the selected graphic). No plane selected: '
                       'not_applicable reason no_plane. Result {on, active}', source='_sectionAction'),
        _w('workspace.remesh_timeline.state', 'timelineState',
           description='query: ' + timeline + ': the run line, the stop text, the event rows (event, time, '
                       'result), the selected event and its detail, the stop guide',
           source='RemeshTimelinePanel'),
        _w('workspace.remesh_timeline.refresh', 'timelineRefresh',
           description='Refresh: re-read the events of ' + timeline + '. Result {events}',
           source='RemeshTimelinePanel.reload'),
        _w('workspace.remesh_timeline.select', 'timelineSelect',
           (Param('row', 'integer', description='the event row (0 = first)'),), check=_row,
           errors=('precondition_failed',),
           description='Select an event row of ' + timeline + ': its attempts and numbers are shown. '
                       'Result {row, event, detail}', source='RemeshTimelinePanel._showSelected'),
        _w('workspace.remesh_timeline.stops_guide.set', 'timelineStopsGuide',
           (Param('on', 'boolean', description='show or hide'),),
           description='What do the stops mean?: show or hide the named-stop guide. Result {on}',
           source='RemeshTimelinePanel._toggleStops'),
        _w('workspace.remesh_timeline.bundle.save', 'timelineBundle',
           (Param('path', 'string', kind='path_out', required=False, nullable=True,
                  description='also copy the zip here (absolute .zip path inside an allowed folder); '
                              'null: only the default place'),),
           check=_bundle_path, errors=('precondition_failed', 'execution_failed'),
           description='Save diagnostics bundle...: write the zip of the events, failing candidate logs, '
                       'settings and runner state into the case\'s remesh folder, and copy it to path. No '
                       'events: precondition_failed reason no_run. Result {bundle, path}',
           source='RemeshTimelinePanel.saveBundleAs'),
    ]


# --------------------------------------------------------------------------- View Settings rows by value
#: the items each View Settings row's menu holds that run without a dialog
#: (Save View... / Restore View... ask a name: viewport.named_view.save /
#: .restore take it; Import ParaView Colour Map asks a file:
#: results.graphic_edit.colormap_import takes it)
VIEW_SETTING_ITEMS = {
    'views': ('+x', '-x', '+y', '-y', '+z', '-z', 'iso', 'fit'),
    'background': ('default', 'white-paper'),
    'colormap': ('log_on', 'log_off'),
}
VIEW_SETTING_ITEMS_ALL = tuple(i for items in VIEW_SETTING_ITEMS.values() for i in items)
_ASKS = {'save_view': 'viewport.named_view.save', 'restore_view': 'viewport.named_view.restore',
         'import_colormap': 'results.graphic_edit.colormap_import'}


def _view_setting_item(row, item):
    if item in _ASKS:
        raise kit.bad('item', 'not_a_choice', f'{item!r} asks in a dialog in the window: run {_ASKS[item]} '
                                              f'with the value instead')
    if item not in VIEW_SETTING_ITEMS[row]:
        raise kit.bad('item', 'not_a_choice', f'{item!r} is not an item of the {row} row: one of '
                                              f'{", ".join(VIEW_SETTING_ITEMS[row])}')


def operations_view_setting() -> list:
    rows = ', '.join(f'{row}: {" / ".join(items)}' for row, items in VIEW_SETTING_ITEMS.items())
    return [
        _w('workspace.view_setting.apply', 'applyViewSetting',
           (Param('row', 'string', choices=tuple(VIEW_SETTING_ITEMS), description='the View Settings row'),
            Param('item', 'string', choices=VIEW_SETTING_ITEMS_ALL + tuple(_ASKS),
                  description=f'the menu item ({rows}); fit is the Views menu\'s Fit, log_on / log_off the '
                              f'Colormap menu\'s Log-scale Colour Map')),
           description='A View Settings row\'s menu item, by value (the window shows the row\'s menu on a '
                       'double click; this runs the item it would run and shows no menu): a standard view or '
                       'Fit, a background preset (the custom colours are cleared, as the menu does), the '
                       'log-scale colour map on / off. An item the row does not offer now (no graphic shown, '
                       'no canvas tool): precondition_failed not_available with the items offered; no Results '
                       'canvas: precondition_failed no_view. Save View / Restore View / Import ParaView '
                       'Colormap ask in a dialog: viewport.named_view.save / .restore and '
                       'results.graphic_edit.colormap_import take the value. Result {row, item}',
           source='_openViewSettingTool', check=lambda row, item: _view_setting_item(row, item),
           writes=True, transaction='layer'),
    ]
