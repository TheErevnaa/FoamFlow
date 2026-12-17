# -*- coding: utf-8 -*-
"""The viewport operations (see the package docstring)."""
from __future__ import annotations

from ..shell import kit
from ..shell.kit import Param, live

STANDARD_VIEWS = ('+x', '-x', '+y', '-y', '+z', '-z', 'iso')
BACKGROUND_PRESETS = ('default', 'gradient', 'white-paper')
MOUSE_MAPPINGS = ('fluent', 'paraview')
PICK_MODES = ('select', 'probe')
TOOLS = ('charts', 'display')
CHROME_MODES = ('edges', 'float')
EDGES = ('top', 'bot', 'right')

_VEC = 'three numbers [x, y, z]'


# --------------------------------------------------------------------------- checks
def _camera(position, focal_point, view_up, parallel=None, parallel_scale=None):
    out = {'position': kit.vec3(position, 'position'),
           'focal_point': kit.vec3(focal_point, 'focal_point'),
           'view_up': kit.vec3(view_up, 'view_up', nonzero=True),
           'parallel': parallel, 'parallel_scale': parallel_scale}
    if out['position'] == out['focal_point']:
        raise kit.bad('position', 'out_of_range', 'the camera cannot sit on its focal point')
    if parallel_scale is not None:
        out['parallel_scale'] = kit.number(parallel_scale, 'parallel_scale', lo=0.0, lo_open=True)
    return out


def _look(direction, up):
    return {'direction': kit.vec3(direction, 'direction', nonzero=True), 'up': kit.vec3(up, 'up', nonzero=True)}


def _colours(color1=None, color2=None):
    if color1 is None and color2 is None:
        raise kit.bad('color1', 'empty', 'give color1, color2 or both')
    return {'color1': None if color1 is None else kit.rgb(color1, 'color1'),
            'color2': None if color2 is None else kit.rgb(color2, 'color2')}


def _pick(x, y, add=False):
    for name, v in (('x', x), ('y', y)):
        if v < 0:
            raise kit.bad(name, 'out_of_range', 'a pixel coordinate is not negative')
    return {'x': x, 'y': y, 'add': add}


def _clip(on, origin=None, normal=None):
    return {'on': on, 'origin': None if origin is None else kit.vec3(origin, 'origin'),
            'normal': None if normal is None else kit.vec3(normal, 'normal', nonzero=True)}


def _snapshot(path, scale=1, transparent=False, white_paper=False, quality=95, dpi=0, samples=0,
              include_legend=True, include_annotations=True):
    from foamflow.services.results import capability_inventory as inv
    suffixes = sorted({s for spec in inv.imageExportFormats() for s in spec.suffixes})
    p = kit.output_path(path, 'path', suffixes)
    if not 1 <= scale <= 8:
        raise kit.bad('scale', 'out_of_range', '1 to 8')
    if not 1 <= quality <= 100:
        raise kit.bad('quality', 'out_of_range', '1 to 100')
    if dpi < 0 or samples < 0:
        raise kit.bad('dpi' if dpi < 0 else 'samples', 'out_of_range', 'not negative')
    return dict(path=str(p), scale=scale, transparent=transparent, white_paper=white_paper, quality=quality,
                dpi=dpi, samples=samples, include_legend=include_legend,
                include_annotations=include_annotations)


def _name(name):
    if not name.strip():
        raise kit.bad('name', 'empty', 'a view name is required')
    return {'name': name.strip()}


def _label(label):
    if not label.strip():
        raise kit.bad('label', 'empty', 'the action label is required')
    return None


# --------------------------------------------------------------------------- operations
def _flag(name, desc):
    return Param(name, 'boolean', description=desc)


def operations() -> list:
    vp = 'viewport'
    ng = ('precondition_failed',)          # no_window / no_graphic / no_canvas
    return [
        live('viewport.state', vp, 'state', result='object',
             description='The canvas now: camera, projection, axes, ruler, rotation centre, clip plane, '
                         'the Results context mesh (mesh_context: visible, edges), '
                         'background, legends, mouse mapping, pick mode, the graphic shown, the viewport '
                         'tools, the edge bars and toolbox, and the state card of the Results viewport.'),
        live('viewport.camera.set', vp, 'setCamera', [
            Param('position', 'array', description=_VEC), Param('focal_point', 'array', description=_VEC),
            Param('view_up', 'array', description=_VEC),
            Param('parallel', 'boolean', required=False, nullable=True, description='parallel projection'),
            Param('parallel_scale', 'number', required=False, nullable=True,
                  description='half the height of the parallel view, in model units')],
            check=_camera, description='Place the camera (the mouse orbit/pan/zoom, by value).'),
        live('viewport.camera.look_along', vp, 'lookAlong', [
            Param('direction', 'array', description=_VEC), Param('up', 'array', description=_VEC)],
            check=_look, description='View ▾: look along a direction with up on screen, then fit '
                                     '(+X ... -Z: the axis; Isometric: [-1, -1, -1] with up [0, 0, 1]).'),
        live('viewport.camera.standard_view', vp, 'standardView', [
            Param('view', 'string', choices=STANDARD_VIEWS, description='a standard view direction')], errors=ng,
            description='Scene menu Views: a standard view of the displayed graphic (no fit).'),
        live('viewport.camera.fit', vp, 'fit', description='Fit the camera to everything shown.'),
        live('viewport.camera.snap_axis', vp, 'snapAxis',
             description='Snap the view direction and up to the closest axes.'),
        live('viewport.camera.roll', vp, 'roll', description='Roll the camera by -90 degrees.'),
        live('viewport.projection.set', vp, 'setProjection', [
            Param('parallel', 'boolean', description='true: parallel (orthographic) projection; false: perspective'),
            Param('remember', 'boolean', required=False, default=False,
                  description='also save it in the displayed graphic (the scene menu item)')],
            writes=True, transaction='layer',
            description='Parallel or perspective projection.'),
        live('viewport.axes.set', vp, 'setAxes', [_flag('visible', 'show the orientation axes')],
             description='The orientation axes in the corner.'),
        live('viewport.cube_axes.set', vp, 'setCubeAxes', [_flag('visible', 'show the bounding-box axes')],
             description='The bounding-box (cube) axes.'),
        live('viewport.ruler.set', vp, 'setRuler', [_flag('visible', 'show the ruler')],
             description='The distance ruler.'),
        live('viewport.rotation_center.set', vp, 'setRotationCenter',
             [_flag('visible', 'show the rotation centre')], description='The rotation centre marker.'),
        live('viewport.mesh_context.set', vp, 'setMeshContext', [
            _flag('visible', 'draw the Setup mesh behind the graphics on Results pages'),
            Param('edges', 'boolean', required=False, nullable=True,
                  description='draw its cell edges; null or left out: unchanged')],
            description='The Display list Setup mesh rows on Results pages: the Setup mesh (or the '
                        'Results base mesh) drawn as translucent context behind every graphic, and '
                        'its cell edges. Results pages only: the Setup pages keep their own view. '
                        'viewport.state mesh_context reads it.'),
        live('viewport.background.colors.set', vp, 'setBackgroundColors', [
            Param('color1', 'array', required=False, nullable=True, description='bottom colour, RGB 0-1'),
            Param('color2', 'array', required=False, nullable=True, description='top colour, RGB 0-1')],
            check=_colours, description='The two background colours of the canvas toolbar.'),
        live('viewport.background.preset.set', vp, 'setBackgroundPreset', [
            Param('preset', 'string', choices=BACKGROUND_PRESETS, description='a background preset'),
            Param('clear_custom_colours', 'boolean', required=False, default=False,
                  description='kept for callers; a preset always drops the custom colours (FF-0396)')],
            errors=ng, writes=True, transaction='layer',
            description='A background preset of the displayed graphic (saved with it).'),
        live('viewport.colormap.log.set', vp, 'setLogColormap', [_flag('on', 'log-scale colour map')],
             errors=ng, writes=True, transaction='layer',
             description='Log-scale colour map of the displayed graphic (saved with it).'),
        live('viewport.legends.set', vp, 'setLegends', [_flag('visible', 'show every result legend')],
             description='Show or hide all result legends.'),
        live('viewport.mouse_mapping.set', vp, 'setMouseMapping', [
            Param('preset', 'string', choices=MOUSE_MAPPINGS, description='a mouse-button mapping preset')],
            description='Mouse mapping: fluent (Standard) or paraview (Left-drag modifiers); '
                        'kept in the user settings.'),
        live('viewport.pick_mode.set', vp, 'setPickMode', [
            Param('mode', 'string', nullable=True, choices=PICK_MODES, description='null: neither')],
            description='The Select / Probe tool.'),
        live('viewport.pick', vp, 'pick', [
            Param('x', 'integer', description='pixel from the left of the canvas'),
            Param('y', 'integer', description='pixel from the bottom of the canvas (VTK display)'),
            Param('add', 'boolean', required=False, default=False, description='Ctrl-click: add to the selection')],
            check=_pick, description='A click on the canvas at a pixel: picks the object there.'),
        live('viewport.clip.set', vp, 'setClip', [
            Param('on', 'boolean', description='true: the clip plane is on'),
            Param('origin', 'array', required=False, nullable=True, description=_VEC),
            Param('normal', 'array', required=False, nullable=True, description=_VEC)],
            check=_clip, description='The display-only clip plane; origin and normal place it '
                                     '(the plane widget drag, by value).'),
        live('viewport.snapshot', vp, 'snapshot', [
            Param('path', 'string', kind='path_out', description='absolute file path inside an allowed folder'),
            Param('scale', 'integer', required=False, default=1, description='resolution multiplier, 1 to 8'),
            Param('transparent', 'boolean', required=False, default=False, description='transparent background (PNG)'),
            Param('white_paper', 'boolean', required=False, default=False, description='white background and dark text'),
            Param('quality', 'integer', required=False, default=95, description='JPEG quality, 1 to 100'),
            Param('dpi', 'integer', required=False, default=0, description='DPI written into the image; 0: the default'),
            Param('samples', 'integer', required=False, default=0, description='anti-aliasing samples; 0: the default'),
            Param('include_legend', 'boolean', required=False, default=True, description='draw the colour legends'),
            Param('include_annotations', 'boolean', required=False, default=True, description='draw the annotations')],
            check=_snapshot, errors=('execution_failed',),
            description='Save a picture of the canvas (the Screenshot dialog, by value).'),
        live('viewport.named_view.save', vp, 'saveNamedView', [Param('name', 'string', description='the view name')],
             check=_name, errors=ng, writes=True, transaction='layer',
             description='Save the camera as a named view of the displayed graphic.'),
        live('viewport.named_view.restore', vp, 'restoreNamedView', [Param('name', 'string', description='a saved view name')],
             check=_name, errors=ng + ('not_found',),
             description='Restore a named view of the displayed graphic.'),
        live('viewport.named_view.list', vp, 'namedViews', errors=ng, result='array',
             description='The named views of the displayed graphic.'),
        live('viewport.tool.trigger', vp, 'triggerTool', [Param('tool', 'string', choices=TOOLS, description='a viewport tool button (charts, display)')],
             description='A viewport tool: charts (open the chart viewer), display (open or close the '
                         'display list). Free layouts only.'),
        live('viewport.chrome.mode.set', vp, 'setChromeMode', [Param('mode', 'string', choices=CHROME_MODES, description='edges: edge bars; float: one floating toolbox')],
             description='Edge bars or one floating toolbox. Free layouts only.'),
        live('viewport.chrome.toolbox.toggle', vp, 'toggleToolbox',
             description='The T key: collapse/expand the toolbox; from edge bars, go to the toolbox.'),
        live('viewport.chrome.toolbox.set', vp, 'setToolboxCollapsed', [_flag('collapsed', 'collapsed')],
             description='Collapse or expand the floating toolbox.'),
        live('viewport.chrome.pin.set', vp, 'setPinned', [
            Param('edge', 'string', choices=EDGES, description='the edge whose bar is pinned'), _flag('pinned', 'keep the bar visible')],
            description='Pin an edge bar.'),
        live('viewport.host.action', vp, 'hostAction', [Param('label', 'string', description='the button label as the Results viewport state card shows it (viewport.state)')], check=_label,
             errors=('not_found',),
             description='A button of the Results viewport state card (its labels: viewport.state).'),
    ]
