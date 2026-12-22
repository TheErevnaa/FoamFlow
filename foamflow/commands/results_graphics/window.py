# -*- coding: utf-8 -*-
"""The open graphic views as operations (family ``results.graphic_view``).

The graphic view of the Results window (``VisualReportView``) holds what no
store holds: the traced streamlines, the cells selected in the 3D view, the
display-item selection of its tree, its interactive tools, its time player.
The view layer hands those over through ``shell.host``: graphic_view.py
attaches a provider as the part ``results_graphic`` whose methods take and
return plain JSON values. The command layer never imports the view.

No graphic view open: ``precondition_failed`` (reason ``no_window`` when no
window at all, ``no_graphic_view`` when the window shows no graphic view).
Every operation takes an optional ``graphic`` (the uuid of the graphic a view
shows); null picks the view the user works in (the one holding the focus,
else the first one shown).
"""
from __future__ import annotations

from typing import Iterable

from ..errors import FieldError, ValidationFailed
from ..operations import Operation, Param
from ..shell import host

FAMILY = 'results.graphic_view'
PART = 'results_graphic'

RENDERING_MODES = ('feature', 'points', 'surface', 'surface_edge', 'wireframe')
STREAM_FORMATS = ('vtp', 'csv')


def _bad(field: str, code: str, message: str) -> ValidationFailed:
    return ValidationFailed(errors=[FieldError(field, code, message)])


def _uuid_list(value, field: str) -> list:
    from uuid import UUID
    if not isinstance(value, (list, tuple)):
        raise _bad(field, 'wrong_type', f'{field} is a list of uuids')
    out = []
    for v in value:
        try:
            out.append(str(UUID(str(v))))
        except ValueError:
            raise _bad(field, 'wrong_type', f'{v!r} is not a uuid') from None
    return out


def _live(op_id: str, method: str, params: Iterable[Param] = (), *, result: str = 'object',
          description: str = '', errors: Iterable[str] = (), writes: bool = False, transaction: str = 'none',
          long_running: bool = False, check=None, source: str = '') -> Operation:
    """An operation whose body is ``host.call(PART, method, **kwargs)``
    (shell.kit.live, in the family ``results.graphic_view``)."""
    def fn(**kwargs):
        if check is not None:
            kwargs = check(**kwargs) or kwargs
        return host.call(PART, method, **kwargs)
    fn.__name__ = op_id.replace('.', '_')
    fn.__qualname__ = fn.__name__
    params = (_GRAPHIC,) + tuple(params)
    errs = set(errors) | {'precondition_failed', 'validation_failed', 'not_found'}
    return Operation(op_id, FAMILY, fn, params, result=result, errors=tuple(sorted(errs)),
                     description=description, reads=True, writes=writes, needs_case=False,
                     long_running=long_running, transaction=transaction, paths_declared=True,
                     source=source or f'window:{PART}.{method}')


_GRAPHIC = Param('graphic', 'string', required=False, default=None, nullable=True,
                 description='the uuid of the graphic a view shows (null: the view the user works in)')


# --------------------------------------------------------------------------- checks
def _select(scaffolds, graphic=None):
    return {'scaffolds': _uuid_list(scaffolds, 'scaffolds'), 'graphic': graphic}


def _export(path, format=None, scaffold=None, graphic=None):
    from ..shell.kit import output_path
    if format is None:
        fmt = 'csv' if str(path).lower().endswith('.csv') else 'vtp'
    else:
        fmt = format
    p = output_path(path, 'path')
    return {'path': str(p), 'format': fmt, 'scaffold': scaffold, 'graphic': graphic}


def _oil(patch, seeds=200, max_steps=2000, graphic=None):
    """The dialog's spin-box ranges."""
    for field, value, low, high in (('seeds', seeds, 10, 10000), ('max_steps', max_steps, 100, 100000)):
        if not low <= value <= high:
            raise _bad(field, 'out_of_range', f'{field} must be within {low}..{high} (got {value})')
    from foamflow.commands.results_graphics.custom import oil_flow_refusal
    why = oil_flow_refusal(patch)      # Q17 (owner decision 2026-12-02)
    if why:
        raise _bad('patch', 'not_applicable', why)
    return {'patch': patch, 'seeds': seeds, 'max_steps': max_steps, 'graphic': graphic}


SHORTCUT_KEYS = ('X', 'Shift+X', 'Y', 'Shift+Y', 'Z', 'Shift+Z', 'I', 'F', 'P', 'B', 'C', 'V', 'D', 'A',
                 'Shift+D', 'Q', 'Ctrl+G', 'R', 'L', 'Shift+R', '?', 'Esc')
PLAY_MODES = ('forward', 'reverse', 'bounce')
WINDOWS = ('colormap', 'graphic_editor', 'graphic_dialog')
NAV_CONTROLS = ('cmapSections', 'qt_tabwidget_tabbar', 'fieldSearch', 'results.graphicEditor.item',
                'results.graphicEditor.search', 'results.graphicEditor.showAdvanced', 'results.graphicEditor.tabs')
EDITOR_BUTTONS = ('results.graphicEditor.mqDialog', 'results.graphicEditor.mqfDialog',
                  'results.graphicEditor.dpmReport', 'results.graphicEditor.dpmRead')


def _polygon(polygon, visible_only=None, graphic=None):
    if not isinstance(polygon, (list, tuple)) or len(polygon) < 2:
        raise _bad('polygon', 'wrong_type', 'polygon is a list of at least 2 [x, y] display points '
                                            '(2 points: the corners of a rectangle)')
    points = []
    for i, p in enumerate(polygon):
        if (not isinstance(p, (list, tuple)) or len(p) != 2
                or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in p)):
            raise _bad(f'polygon[{i}]', 'wrong_type', 'a point is [x, y] in display pixels')
        points.append([float(p[0]), float(p[1])])
    if len(points) == 2:            # a rectangle by its corners, as the rectangle drag gives it
        (x0, y0), (x1, y1) = points
        points = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
    return {'polygon': points, 'visible_only': visible_only, 'graphic': graphic}


def _vtu(path, graphic=None):
    from ..shell.kit import output_path
    return {'path': str(output_path(path, 'path')), 'graphic': graphic}


def _video(on, path=None, fps=15.0, scale=1, quality=80, bitrate=0, loop=True, offscreen=False, legend=True,
           annotations=True, frame_range=False, frame_start=1, frame_end=None, graphic=None):
    if on and not path:
        raise _bad('path', 'missing', 'path (the video file) is required to start recording')
    if path:
        from ..shell.kit import output_path
        path = str(output_path(path, 'path'))
    if not 1.0 <= float(fps) <= 120.0:
        raise _bad('fps', 'out_of_range', 'fps must be within 1..120')
    return {'on': on, 'path': path, 'fps': fps, 'scale': scale, 'quality': quality, 'bitrate': bitrate,
            'loop': loop, 'offscreen': offscreen, 'legend': legend, 'annotations': annotations,
            'frame_range': frame_range, 'frame_start': frame_start, 'frame_end': frame_end, 'graphic': graphic}


def _camera(kind, views=None, duration=None, fps=None, graphic=None):
    if views is not None and (not isinstance(views, (list, tuple)) or not all(isinstance(v, str) for v in views)):
        raise _bad('views', 'wrong_type', 'views is a list of named-view names')
    if duration is not None and not 0.1 <= float(duration) <= 3600.0:
        raise _bad('duration', 'out_of_range', 'duration must be within 0.1..3600 s')
    if fps is not None and not 1.0 <= float(fps) <= 120.0:
        raise _bad('fps', 'out_of_range', 'fps must be within 1..120')
    return {'kind': kind, 'views': views, 'duration': duration, 'fps': fps, 'graphic': graphic}


def _playback(play=None, loop=None, fps=None, play_mode=None, follow_latest=None, colour_range=None, graphic=None):
    if fps is not None and not 0.1 <= float(fps) <= 120.0:
        raise _bad('fps', 'out_of_range', 'fps must be within 0.1..120')
    return {'play': play, 'loop': loop, 'fps': fps, 'play_mode': play_mode, 'follow_latest': follow_latest,
            'colour_range': colour_range, 'graphic': graphic}


def _opt(name, type_, description='', **kw):
    return Param(name, type_, required=False, default=kw.pop('default', None), nullable=True,
                 description=description, **kw)


_WINDOW = Param('window', 'string', choices=WINDOWS, description='the open editor window')


def operations() -> list:
    return [
        _live('results.graphic_view.state', 'state',
              description='query: the graphic view now -- the graphic it shows, its display items (selected, '
                          'visible, vectors, streamlines, traced), the rendering mode, the open views'),
        _live('results.graphic_view.items_select', 'selectItems',
              (Param('scaffolds', 'array', description='scaffold uuids of the display items to select ([] = none)',
                     schema={'type': 'array', 'items': {'type': 'string', 'format': 'uuid'}}),),
              check=_select,
              description='the display-item tree of the view: select these items (the context-menu actions '
                          'act on the selection; the 3D view highlights it). Result {selected}'),
        _live('results.graphic_view.rendering_mode_set', 'setRenderingMode',
              (Param('mode', 'string', choices=RENDERING_MODES, description='the mesh display of the canvas'),),
              description='the Rendering Mode combo of the canvas (the mesh display of the shell top bar)'),
        _live('results.graphic_view.streamlines_export', 'exportStreamlines',
              (Param('path', 'string', kind='path_out', description='absolute .vtp or .csv file'),
               Param('format', 'string', required=False, default=None, nullable=True, choices=STREAM_FORMATS,
                     description='null: from the suffix (.csv -> csv, else vtp)'),
               Param('scaffold', 'string', required=False, default=None, nullable=True,
                     description='the display item whose trace is written (null: the selected one, else the '
                                 'only traced one)')),
              check=_export, errors=('execution_failed',),
              description='action: write the streamlines the view traced (Export Pathlines / Export '
                          'streamlines: VTK PolyData or CSV line_id, seed_id, point_index, arc_length). '
                          'Result {path, format, points}'),
        _live('results.graphic_view.streamline_output_load', 'loadStreamlineOutput',
              description='Load streamLine FO Output: draw every postProcessing/sets/<name> VTK output as '
                          'pathlines of the view and keep it on for the graphic (setsVtk.enabled). '
                          'Result {loaded}'),
        _live('results.graphic_view.vortex_preset', 'vortexPreset',
              (Param('kind', 'string', choices=('Q', 'lambda2'), description='Q: the Q-criterion; lambda2: the lambda2 '
                     'criterion'),
               Param('value', 'string', required=False, default=None, nullable=True,
                     description='lambda2 only: the iso-value (null: the default of the preset)')),
              long_running=True, writes=True, transaction='layer', errors=('execution_failed',),
              description='Vortex Cores: one Q-criterion or lambda2 iso-surface (lambda2: the v13 Lambda2 '
                          'field is made at the time of the graphic first). Result {scaffold, name, iso_values}'),
        _live('results.graphic_view.time_toolbar_show', 'showTimeToolbar',
              description='Time / Animation: show the time bar of the view (its controls and its menu are the '
                          'time / playback operations). Result {shown}'),
        _live('results.graphic_view.oil_flow', 'oilFlow',
              (Param('patch', 'any', description='the wall patch (its boundary id, as the dialog lists it)',
                     schema={'type': ['string', 'integer'],
                             'description': 'the wall patch (its boundary id, as the dialog lists it)'}),
               Param('seeds', 'integer', required=False, default=200, description='seed points (10..10000)',
                     schema={'type': 'integer', 'minimum': 10, 'maximum': 10000}),
               Param('max_steps', 'integer', required=False, default=2000, description='max steps (100..100000)',
                     schema={'type': 'integer', 'minimum': 100, 'maximum': 100000})),
              check=_oil, long_running=True, writes=True, transaction='layer', errors=('execution_failed',),
              description='Oil-flow (wall) pathlines, Apply: store the options (oilflow.on true), make '
                          'wallShearStress at the graphic time (results.graphic_edit.wall_shear_stress_write) '
                          'and draw the wall-limited lines. Result {patch, seeds, max_steps, points}'),
        _live('results.graphic_view.oil_flow_clear', 'clearOilFlow', writes=True, transaction='layer',
              description='Oil-flow off: remove the lines and store oilflow.on false. Result {on}'),
        # ---- the viewport tools of the 3D view (view state; nothing stored)
        _live('results.graphic_view.zoom_box', 'zoomBox',
              tuple(Param(n, 'number', description='display pixels of the rectangle corner') for n in
                    ('x0', 'y0', 'x1', 'y1')),
              description='Zoom to Box: zoom onto the display rectangle (what the drag gives). Result {zoomed}'),
        _live('results.graphic_view.find_by_id', 'findById',
              (Param('id', 'integer', description='the cell or node id'),
               _opt('source', 'string', 'a displayed object by its label (null: the first one; labels: the '
                                        'result sources)'),
               Param('kind', 'string', required=False, default='cell', choices=('cell', 'point'),
                     description='cell: a cell id; point: a node id'),
               Param('mesh_ids', 'boolean', required=False, default=False,
                     description='the id is an OpenFOAM mesh id'),
               Param('centre', 'boolean', required=False, default=True, description='centre the view on it')),
              description='Find Cell / Node by ID: highlight it and read its fields. Result {header, rows, '
                          'sources}'),
        _live('results.graphic_view.cells_select', 'selectCells',
              (Param('polygon', 'array', description='display points [x, y] (2 points: a rectangle by its '
                                                     'corners)',
                     schema={'type': 'array', 'minItems': 2,
                             'items': {'type': 'array', 'items': {'type': 'number'}, 'minItems': 2, 'maxItems': 2}}),
               _opt('visible_only', 'boolean', 'only the visible surface (null: the view\'s choice)')),
              check=_polygon,
              description='Select Cells in Rectangle / Polygon: select the cells under it and highlight them. '
                          'Result {cells, header, rows}'),
        _live('results.graphic_view.selection_visible_only_set', 'setSelectVisibleOnly',
              (Param('on', 'boolean', description='true: the selection reads the visible surface only'),),
              description='Select Visible Surface Only (the selection reads the visible surface, not the mesh)'),
        _live('results.graphic_view.selection_read', 'selection',
              description='query: the selection of the 3D view (its summary table). Result {cells, header, rows}'),
        _live('results.graphic_view.selection_clear', 'clearSelection',
              description='Clear Selection and Highlights. Result {cells}'),
        _live('results.graphic_view.selection_extract', 'extractSelection',
              (Param('path', 'string', kind='path_out', description='absolute .vtu file'),),
              check=_vtu, errors=('execution_failed',),
              description='Extract Selection: write the selected cells, with every field, to a VTK unstructured '
                          'grid (.vtu). Result {path, cells}'),
        _live('results.graphic_view.tool_cancel', 'cancelTool',
              description='Esc: leave the active tool of the 3D view. Result {tool}'),
        _live('results.graphic_view.shortcuts', 'shortcuts',
              description='query: the keyboard shortcuts of the 3D view (Keyboard Shortcuts...). Result {rows}'),
        _live('results.graphic_view.shortcut_press', 'pressShortcut',
              (Param('key', 'string', choices=SHORTCUT_KEYS, description='the key, as the shortcut list names it'),),
              description='press a keyboard shortcut of the 3D view (starts its tool, as the key does). '
                          'Result {key, tool}'),
        _live('results.graphic_view.cursor_readout_set', 'setCursorReadout',
              (Param('on', 'boolean', description='true: show the coordinates under the cursor'),),
              description='Cursor Coordinates: show the coordinates under the cursor (an application '
                          'preference, kept for the next start). Result {on}'),
        _live('results.graphic_view.field_values', 'fieldValues',
              description='query: the field values the probe shows (Field values at a point). '
                          'Result {header, rows, text}'),
        _live('results.graphic_view.field_values_copy', 'copyFieldValues',
              description='Copy: the shown field values as text, also put on the clipboard. Result {text}'),
        # ---- the time toolbar: playback, camera animation, video
        _live('results.graphic_view.playback_set', 'setPlayback',
              (_opt('play', 'boolean', 'play (true) or pause (false)'), _opt('loop', 'boolean', 'loop at the last time'),
               _opt('fps', 'number', 'frames per second'), _opt('play_mode', 'string', 'forward, reverse or bounce', choices=PLAY_MODES),
               _opt('follow_latest', 'boolean', 'show new result times while the solver runs'),
               _opt('colour_range', 'string', 'while playing or rendering: one colour range over all times (all) '
                    "or each time's own (current); saved with the project", choices=('all', 'current'))),
              check=_playback,
              description='the playback of the view\'s time controller (play, loop, speed, play mode, follow '
                          'latest, colour range); null leaves a value. Result {playing, loop, fps, play_mode, '
                          'follow_latest, index, count, time, colour_range}'),
        _live('results.graphic_view.camera_animation', 'cameraAnimation',
              (Param('kind', 'string', choices=('orbit', 'path'),
                     description='orbit: 360 degrees about the focal point; path: through named views'),
               _opt('views', 'array', 'path: two or more named views, in order',
                    schema={'type': 'array', 'items': {'type': 'string'}}),
               _opt('duration', 'number', 'path: seconds (0.1..3600; null: the stored one)'),
               _opt('fps', 'number', 'path: frames per second (1..120; null: the stored one)')),
              check=_camera, long_running=True, writes=True, transaction='layer',
              description='Orbit (360 degrees about the focal point) or Camera path (through named views; '
                          'its duration and fps are stored). Recorded when a recording runs. Result {kind, '
                          'frames, ...}'),
        _live('results.graphic_view.video_record', 'recordVideo',
              (Param('on', 'boolean', description='start (true) or stop (false)'),
               _opt('path', 'string', 'start: absolute .mp4, .gif or .png file', kind='path_out'),
               Param('fps', 'number', required=False, default=15.0, description='frames per second (1..120)'),
               Param('scale', 'integer', required=False, default=1, description='resolution multiplier'),
               Param('quality', 'integer', required=False, default=80, description='encoder quality'),
               Param('bitrate', 'integer', required=False, default=0, description='video bitrate; 0: automatic'),
               Param('loop', 'boolean', required=False, default=True, description='GIF: loop the animation'),
               Param('offscreen', 'boolean', required=False, default=False,
                     description='render the frames off screen'),
               Param('legend', 'boolean', required=False, default=True, description='draw the colour legends'),
               Param('annotations', 'boolean', required=False, default=True, description='draw the annotations'),
               Param('frame_range', 'boolean', required=False, default=False,
                     description='"Record time-frame range now": step the time frames frame_start..frame_end '
                                 'into the recording (needs more than one frame)'),
               Param('frame_start', 'integer', required=False, default=1,
                     description='range: the first frame, 1-based (clamped to 1..frames)'),
               _opt('frame_end', 'integer', 'range: the last frame, 1-based (null: the last frame)')),
              check=_video, errors=('execution_failed',),
              description='Record: record the 3D view into a video (every render while it runs; the settings '
                          'the Record dialog asks for). Result {recording, path}'),
        # ---- the open editors: navigation, histogram, buttons that open windows; the display list
        _live('results.graphic_view.pages', 'pages', (_WINDOW,),
              description='query: the page, section, tab and search controls of an open editor and their '
                          'values. Result {window, controls}'),
        _live('results.graphic_view.page_select', 'selectPage',
              (_WINDOW, Param('control', 'string', choices=NAV_CONTROLS,
                              description='the navigation control (results.graphic_view.pages lists them)'),
               Param('value', 'any', description='a tab / item by its text or index, a search text, or true / '
                                                 'false for Show advanced',
                     schema={'type': ['string', 'integer', 'boolean'],
                             'description': 'a tab / item by its text or index, a search text, or true / false '
                                            'for Show advanced'})),
              description='navigation: select a page, section, tab or item of an open editor, or set its '
                          'search. Result {window, control, value}'),
        _live('results.graphic_view.histogram', 'histogram', (_WINDOW,),
              description='query: the value histogram the colour-map section draws (counts per bin, bin '
                          'edges, the marked range). Result {counts, edges, range}'),
        _live('results.graphic_view.editor_button', 'pressEditorButton',
              (Param('control', 'string', choices=EDITOR_BUTTONS, description='the button (its object name)'),),
              description='press a button of the open graphic editor that opens another window (Mesh '
                          'Quality..., DPM summary report) or re-reads the particle cloud. Result {control}'),
        _live('results.graphic_view.display_list_set', 'setDisplayList',
              (_opt('open', 'boolean', 'open (true) or close (false); null leaves it'),
               _opt('pinned', 'boolean', 'pin (true) or unpin (false); null leaves it')),
              description='the display list of the Results workspace: open / close and pin it. '
                          'Result {open, pinned}'),
    ]
