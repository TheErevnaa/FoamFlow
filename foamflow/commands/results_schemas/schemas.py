# -*- coding: utf-8 -*-
"""Parameter and result schemas for Results operations the adapters register
with ``schema: open`` (rewrite stream S6A).

The adapters (``foamflow/commands/adapters/options_api.py``) derive each
Results operation from its method's annotations; where a parameter has no
annotation or a Results type (``report_id``, ``time``, ``id_or_spec``, a
``ReportResult``), the operation stays ``open``. This module states, per
operation id, the JSON schema of those parameters and of the result, as the
Results API checks and returns them -- each one tested against real calls
(tests/test_app_cmd_s6a_schemas.py).

The registry attaches every entry at build (``Registry.attach_schema``,
COMMAND_LAYER.md item 8); a result with ``final`` makes the operation a
long-running job.

``SCHEMAS[op_id] = {'params': {name: json-schema}, 'result': json-schema,
'in_process': [names], 'kinds': {name: kind}}``: ``in_process`` lists parameters only an in-process
caller can give (a Results object); a JSON caller cannot reach them.
"""
from __future__ import annotations


UUID = {'type': 'string', 'format': 'uuid',
        'pattern': '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'}
REPORT_ID = dict(UUID, description='a saved report id (definition or function-object report uuid)')
TIME = {'description': "'latest', 'all' (a series) or one written time",
        'oneOf': [{'type': 'string', 'enum': ['latest', 'all']}, {'type': 'number'}]}
PLAN_TIME = {'description': "'latest' or one written time", 'oneOf': [{'type': 'string', 'enum': ['latest']},
                                                                      {'type': 'number'}]}
REPORT_KINDS = ['force', 'surface', 'volume', 'point', 'flux', 'functionObject', 'collateral', 'dpm']
SPEC = {'type': 'object', 'required': ['kind'], 'additionalProperties': False,
        'properties': {'kind': {'type': 'string', 'enum': REPORT_KINDS}, 'options': {'type': 'object'}}}
REPORT_RESULT = {
    'type': 'object', 'description': 'a computed report (ReportResult)',
    'required': ['kind', 'id', 'headers', 'units', 'rows', 'time', 'summary', 'last_value'],
    'properties': {'kind': {'type': 'string'}, 'id': {'type': ['string', 'null']},
                   'headers': {'type': 'array'}, 'units': {'type': 'array'}, 'rows': {'type': 'array'},
                   'time': {'type': ['number', 'null']}, 'summary': {'type': 'string'},
                   'last_value': {'type': 'string'}, 'series': {'type': 'array'}, 'notes': {'type': 'array'}}}
EXPORT_RECEIPT = {'type': 'object', 'required': ['path', 'sha256', 'rows', 'columns'],
                  'properties': {'path': {'type': 'string'}, 'sha256': {'type': 'string'},
                                 'rows': {'type': 'integer'}, 'columns': {'type': 'array'}}}
JOB = {'type': 'object', 'description': 'a Results job; its final value is described by "final"'}
REPORT_RECORD = {'type': 'object', 'required': ['id', 'name', 'kind', 'options', 'etag', 'store'],
                 'properties': {'id': UUID, 'name': {'type': 'string'}, 'kind': {'type': 'string'},
                                'options': {'type': 'object'}, 'etag': {'type': 'string'},
                                'store': {'type': 'string', 'enum': ['definition', 'functionObject']}}}
REFERENCE = {'type': 'object'}


def _id_only(result):
    return {'params': {'report_id': REPORT_ID}, 'result': result}


# ---------------------------------------------------------------- scaffolds / context (S6-2)
SCAFFOLD_ID = dict(UUID, description='a saved surface (scaffold) uuid')
ONE_TIME = {'description': "'latest' (null: the same), one written time as a number or its directory name",
            'oneOf': [{'type': 'string', 'enum': ['latest']}, {'type': 'null'}, {'type': 'number'},
                      {'type': 'string', 'pattern': r'^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$'}]}
FIELDS = {'type': 'array', 'description': 'field names (or FieldRef objects in-process)',
          'items': {'type': 'string', 'minLength': 1}, 'x-also-in-process': 'FieldRef objects'}   # FF-0524
VEC3 = {'type': 'array', 'items': {'type': 'number'}, 'minItems': 3, 'maxItems': 3,
        'description': 'a point: three numbers [x, y, z]'}
SCAFFOLD_RECORD = {'type': 'object', 'required': ['id', 'name', 'kind', 'params', 'etag'],
                   'properties': {'id': UUID, 'name': {'type': 'string'}, 'kind': {'type': 'string'},
                                  'params': {'type': 'object'}, 'etag': {'type': 'string'}}}
OP_RECEIPT = {'type': 'object', 'description': 'OpReceipt', 'required': ['op_id', 'committed'],
              'properties': {'op_id': {'type': 'string'}, 'committed': {'type': 'boolean'}}}
RESOLUTION = {'type': 'object', 'description': 'the resolved time directory',
              'required': ['source', 'dir_name', 'path', 'value', 'note'],
              'properties': {'source': {'type': 'string', 'enum': ['SERIAL', 'DECOMPOSED']},
                             'dir_name': {'type': 'string'}, 'path': {'type': 'string'},
                             'value': {'type': 'string', 'description': 'the time as a decimal string'},
                             'note': {'type': 'string'}}}
GEOMETRY_SAMPLE = {
    'type': 'object', 'description': 'GeometrySample (arrays as nested lists)',
    'required': ['scaffold_id', 'kind', 'time', 'time_value', 'source', 'region', 'n_points', 'n_cells',
                 'n_polys', 'n_lines', 'n_verts', 'valid_points', 'points', 'bounds', 'normals', 'area',
                 'length', 'fields', 'empty', 'reason', 'note'],
    'properties': {'scaffold_id': {'type': 'string'}, 'kind': {'type': 'string'}, 'time': {'type': 'string'},
                   'time_value': {'type': 'number'}, 'source': {'type': 'string'}, 'region': {'type': 'string'},
                   'n_points': {'type': 'integer'}, 'n_cells': {'type': 'integer'}, 'n_polys': {'type': 'integer'},
                   'n_lines': {'type': 'integer'}, 'n_verts': {'type': 'integer'},
                   'valid_points': {'type': ['integer', 'null']}, 'points': {'type': ['array', 'null']},
                   'bounds': {'type': ['array', 'null']}, 'normals': {'type': ['array', 'null']},
                   'area': {'type': 'number'}, 'length': {'type': 'number'}, 'fields': {'type': 'array'},
                   'empty': {'type': 'boolean'}, 'reason': {'type': 'string'}, 'note': {'type': 'string'}}}
SNAP_RESULT = {'type': 'object', 'description': 'SnapResult',
               'required': ['point', 'target', 'index', 'distance', 'patch', 'time'],
               'properties': {'point': VEC3, 'target': {'type': 'string'}, 'index': {'type': 'integer'},
                              'distance': {'type': 'number'}, 'patch': {'type': 'string'},
                              'time': {'type': 'string'}}}


def _scaffold_id(result):
    return {'params': {'id': SCAFFOLD_ID}, 'result': result}


# ---------------------------------------------------------------- graphics / media / plots (S6-3)
GRAPHIC_ID = dict(UUID, description='a saved graphic uuid')
RCTX = {'type': 'object', 'description': 'a RenderContext of the open window (in-process only)'}
OPT_NAME = {'description': 'a name (null: the API chooses one)',
            'oneOf': [{'type': 'string', 'minLength': 1}, {'type': 'null'}]}
IF_MATCH = {'description': 'the etag read before (null: no check)',
            'oneOf': [{'type': 'string'}, {'type': 'null'}]}
FIELD_REF = {'description': 'a field name, or a FieldRef as an object',
             'oneOf': [{'type': 'string', 'minLength': 1},
                       {'type': 'object', 'required': ['name'], 'additionalProperties': False,
                        'properties': {'name': {'type': 'string', 'minLength': 1},
                                       'component': {'oneOf': [{'type': 'string'}, {'type': 'null'}]},
                                       'region': {'type': 'string'}, 'phase': {'type': 'string'},
                                       'source': {'type': 'string'},
                                       'expression_id': {'oneOf': [UUID, {'type': 'null'}]}}}]}
TIMES = {'description': 'one written time or a non-empty list of them',
         'oneOf': [ONE_TIME, {'type': 'array', 'minItems': 1, 'items': ONE_TIME}]}
MEDIA_REF = {'description': 'a media file: its path in the media folder, or {ref}',
             'oneOf': [{'type': 'string', 'pattern': r'\S'},
                       {'type': 'object', 'required': ['ref'],
                        'properties': {'ref': {'type': 'string', 'pattern': r'\S'}}}]}
PLOT_ID = dict(UUID, description='a saved plot uuid')
PLOT_KINDS = ['line', 'curve', 'wall', 'time', 'fft', 'hist', 'scatter',
              'xy', 'history', 'histogram']          # API kinds, then the stored (definition) kinds
PLOT_KIND = {'type': 'string', 'enum': PLOT_KINDS, 'description': 'the plot kind'}
PLOT_OPTIONS = {'description': 'the plot options (null: the defaults)',
                'oneOf': [{'type': 'object'}, {'type': 'null'}]}
PLOT_SPEC = {'type': 'object', 'required': ['kind'],
             'properties': {'kind': PLOT_KIND, 'options': PLOT_OPTIONS, 'name': {'type': 'string'}}}
PLOT_TIME = {'description': "null: the plot's own selection; 'latest', 'all', one written time or a list",
             'oneOf': [ONE_TIME, {'type': 'string', 'enum': ['all']},
                       {'type': 'array', 'minItems': 1, 'items': ONE_TIME}]}
PLOT_DATA = {'type': 'object', 'description': 'PlotData from results.plots.build_data (in-process only)'}
WALL_DATA = dict(PLOT_DATA, description='PlotData of a wall plot (in-process only; omitted: none)')


def _gid(name='id', **more):
    return {'params': {name: GRAPHIC_ID, **more}, 'result': None}


_GRAPHICS = {
    'results.graphics.get': _gid(),
    'results.graphics.duplicate': _gid(),
    'results.graphics.rename': _gid(),
    'results.graphics.set': _gid(),
    'results.graphics.remove': _gid(),
    'results.graphics.create': {'params': {'name': OPT_NAME,
                                           'scaffold_ids': {'type': 'array', 'items': SCAFFOLD_ID,
                                                            'description': 'the surfaces the graphic shows'}},
                                'result': None},
    'results.graphics.add_display_item': _gid('graphic_id', scaffold_id=SCAFFOLD_ID),
    'results.graphics.set_display_item': _gid('graphic_id', scaffold_id=SCAFFOLD_ID),
    'results.graphics.remove_display_item': _gid('graphic_id', scaffold_id=SCAFFOLD_ID),
    'results.graphics.set_particle_options': _gid('graphic_id'),
    'results.graphics.value_range': _gid('graphic_id'),
    'results.graphics.set_time': {'params': {'graphic_id': GRAPHIC_ID, 'time': ONE_TIME}, 'result': RESOLUTION},
    'results.graphics.particle_frames': {'params': {'times': TIMES}, 'result': None},
    'results.graphics.inspect_effect': {'params': {'rctx': RCTX, 'graphic_id': GRAPHIC_ID},
                                        'in_process': ['rctx'], 'result': None},
    'results.graphics.render': {'params': {'rctx': RCTX, 'graphic_id': GRAPHIC_ID,
                                           'time': dict(ONE_TIME, description='switch to this time first '
                                                        '(null: the shown time)')},
                                'in_process': ['rctx'], 'result': None},
    'results.graphics.probe': {'params': {'point': VEC3, 'field': FIELD_REF, 'time': ONE_TIME,
                                          'rctx': dict(RCTX, description='probe the shown data of this '
                                                       'RenderContext (in-process only; omitted: read the case)')},
                               'in_process': ['rctx'], 'result': None},
}

_MEDIA = {
    'results.media.get': {'params': {'ref': MEDIA_REF}, 'result': None},
    'results.media.rename': {'params': {'ref': MEDIA_REF}, 'result': None},
    'results.media.remove': {'params': {'ref': MEDIA_REF}, 'result': None},
    'results.media.decode': {'params': {'ref': MEDIA_REF}, 'result': None},
    'results.media.screenshot': {'params': {'rctx': RCTX}, 'in_process': ['rctx'], 'result': None},
    'results.media.record_video': {'params': {'rctx': RCTX}, 'in_process': ['rctx'], 'result': None},
    'results.media.apply_recipe': {'params': {'rctx': RCTX,
                                              'path': {'description': 'the file written (null: the recipe file)',
                                                       'oneOf': [{'type': 'string', 'minLength': 1},
                                                                 {'type': 'null'}]}},
                                   'kinds': {'path': 'path_out'}, 'in_process': ['rctx'], 'result': None},
}

_PLOTS = {
    'results.plots.get': {'params': {'id': PLOT_ID}, 'result': None},
    'results.plots.duplicate': {'params': {'id': PLOT_ID}, 'result': None},
    'results.plots.remove': {'params': {'id': PLOT_ID}, 'result': None},
    'results.plots.rename': {'params': {'id': PLOT_ID, 'name': {'type': 'string', 'minLength': 1,
                                                                'description': 'the new name'}},
                             'result': None},
    'results.plots.set': {'params': {'id': PLOT_ID, 'if_match': IF_MATCH,
                                     'patch': {'description': 'option changes; may name kind and name',
                                               'oneOf': [{'type': 'object'}, {'type': 'null'}]}},
                          'result': None},
    'results.plots.validate': {'params': {'kind': PLOT_KIND, 'options': PLOT_OPTIONS}, 'result': None},
    'results.plots.create': {'params': {'kind': PLOT_KIND, 'options': PLOT_OPTIONS, 'name': OPT_NAME},
                             'result': None},
    'results.plots.series_options': {'params': {'time': ONE_TIME}, 'result': None},
    'results.plots.build_data': {'params': {'id_or_spec': {'oneOf': [PLOT_ID, PLOT_SPEC],
                                                           'description': 'a saved plot uuid or a plot spec'},
                                            'time': PLOT_TIME},
                                 'result': None},
    'results.plots.transform': {'params': {'data': PLOT_DATA,
                                           'ops': {'type': 'array', 'description': "transforms, each {'op': ...}",
                                                   'items': {'type': 'object', 'required': ['op'],
                                                             'properties': {'op': {'type': 'string'}}}}},
                                'in_process': ['data'], 'result': None},
    'results.plots.export_data': {'params': {'data': PLOT_DATA, 'path': {'type': 'string', 'minLength': 1,
                                                                         'description': 'the file written'}},
                                  'kinds': {'path': 'path_out'}, 'in_process': ['data'], 'result': None},
    'results.plots.export_image': {'params': {'id_or_data': {'description': 'a plot uuid or a plot spec '
                                                             '(in-process: PlotData too)',
                                                             'oneOf': [PLOT_ID, PLOT_SPEC]},
                                              'path': {'type': 'string', 'minLength': 1,
                                                       'description': 'the image file written'},
                                              'time': PLOT_TIME},
                                   'kinds': {'path': 'path_out'}, 'result': None},
    'results.plots.import_curve': {'params': {'path': {'type': 'string', 'minLength': 1,
                                                       'description': 'the curve file read'}},
                                   'kinds': {'path': 'path'}, 'result': None},
    'results.plots.plan_function_object': {'params': {'id': PLOT_ID, 'data': WALL_DATA},
                                           'in_process': ['data'], 'result': None},
    'results.plots.attach_function_object': {'params': {'id': PLOT_ID, 'data': WALL_DATA},
                                             'in_process': ['data'], 'result': None},
}


SCHEMAS = {
    # ---------------------------------------------------------------- reports (S6-1)
    'results.reports.get': _id_only(REPORT_RECORD),
    'results.reports.set': _id_only(REPORT_RECORD),
    'results.reports.rename': _id_only(REPORT_RECORD),
    'results.reports.duplicate': _id_only(REPORT_RECORD),
    'results.reports.fo_report_set': _id_only(REPORT_RECORD),
    'results.reports.remove': _id_only({'type': 'object', 'description': 'OpReceipt',
                                        'required': ['op_id', 'committed'],
                                        'properties': {'op_id': {'type': 'string'},
                                                       'committed': {'type': 'boolean'}}}),
    'results.reports.references': _id_only({'type': 'array', 'items': REFERENCE}),
    'results.reports.plan': {'params': {'time': PLAN_TIME}, 'result': None},
    'results.reports.compute': {'params': {'id_or_spec': {'oneOf': [REPORT_ID, SPEC],
                                                          'description': 'a saved report uuid or a report spec'},
                                           'time': TIME},
                                'result': dict(JOB, final=REPORT_RESULT)},
    'results.reports.export': {'params': {'result': dict(REPORT_RESULT, description='a computed report: the '
                                                         'result reports.compute gave, as its JSON (FF-0280)'),
                                          'path': {'type': 'string', 'description': 'the file written'}},
                               'kinds': {'path': 'path_out'},
                               'result': dict(JOB, final=EXPORT_RECEIPT)},
    # ---------------------------------------------------------------- scaffolds (S6-2)
    'results.scaffolds.get': _scaffold_id(SCAFFOLD_RECORD),
    'results.scaffolds.validate': {'params': {'id': {'description': 'validate as an edit of this saved '
                                                     'surface (null: a new one)',
                                                     'oneOf': [SCAFFOLD_ID, {'type': 'null'}]}},
                                   'result': None},
    'results.scaffolds.set': _scaffold_id(OP_RECEIPT),
    'results.scaffolds.rename': _scaffold_id(dict(OP_RECEIPT, description='RenameReceipt')),
    'results.scaffolds.duplicate': _scaffold_id(SCAFFOLD_RECORD),
    'results.scaffolds.remove': _scaffold_id(OP_RECEIPT),
    'results.scaffolds.references': _scaffold_id({'type': 'array', 'items': REFERENCE}),
    'results.scaffolds.plan_function_object': {'params': {'id': SCAFFOLD_ID, 'fields': FIELDS}, 'result': None},
    'results.scaffolds.sample': {'params': {'id': SCAFFOLD_ID, 'time': ONE_TIME, 'fields': FIELDS},
                                 'result': dict(JOB, final=GEOMETRY_SAMPLE)},
    'results.scaffolds.snap_point': {'params': {'point': VEC3, 'time': ONE_TIME},
                                     'result': dict(JOB, final=SNAP_RESULT)},
    # ---------------------------------------------------------------- context (S6-2)
    'results.context.resolve_time': {'params': {'time': ONE_TIME}, 'result': RESOLUTION},
    'results.context.fields': {'params': {'time': ONE_TIME}, 'result': None},
    'results.context.clouds': {'params': {'time': dict(ONE_TIME, description='only the clouds written at '
                                                       'this time; null: every cloud')},
                               'result': None},
    'results.context.rebind': {'params': {}, 'in_process': ['result'],
                               'result': {'type': 'object', 'description': 'a Results API aggregator bound '
                                          'to the case open now (in-process only)'}},
    **_GRAPHICS, **_MEDIA, **_PLOTS,
}


def param_schema(op_id: str, name: str):
    return SCHEMAS[op_id]['params'].get(name)


def result_schema(op_id: str):
    return SCHEMAS[op_id].get('result')


__all__ = ['SCHEMAS', 'param_schema', 'result_schema', 'REPORT_KINDS']

# MONa: the six Results operations that return a Job without saying so (schemas_mona.py).
from .schemas_mona import SCHEMAS_MONA  # noqa: E402
SCHEMAS.update(SCHEMAS_MONA)

# APP_FAULTS G-S6 (step 4 S5 phase 2). Appended so no register-cited line moves.
# PLOT_DATA: results.plots.transform and export_data take the plot data in the JSON form
# results.plots.build_data answers (services/results_api/plots.py plot_data_from_json reads it back), so a
# JSON caller reaches them; an in-process caller may still hand a PlotData.
PLOT_DATA_JSON = {
    'type': 'object', 'required': ['kind', 'x', 'index', 'columns'],
    'description': 'plot data as results.plots.build_data answers it (in-process: a PlotData too)',
    'properties': {'kind': {'type': 'string'}, 'x': {'type': 'string'}, 'x_label': {'type': 'string'},
                   'x_dimensions': {'oneOf': [{'type': 'array', 'items': {'type': 'number'}}, {'type': 'null'}]},
                   'index': {'type': 'array', 'items': {'type': 'number'}, 'description': 'the x values'},
                   'columns': {'type': 'object', 'description': 'series column -> one value per x (null: none)',
                               'additionalProperties': {'type': 'array',
                                                        'items': {'oneOf': [{'type': 'number'}, {'type': 'null'}]}}},
                   'series': {'type': 'array', 'items': {'type': 'object', 'required': ['column']}},
                   'times': {'type': 'array'}, 'source': {'type': 'string'},
                   'plot_id': {'oneOf': [{'type': 'string'}, {'type': 'null'}]}, 'name': {'type': 'string'}}}
for _op in ('results.plots.transform', 'results.plots.export_data'):
    _spec = dict(SCHEMAS[_op])
    _spec['params'] = dict(_spec['params'], data=PLOT_DATA_JSON)
    _spec['in_process'] = [p for p in _spec.get('in_process', ()) if p != 'data']
    SCHEMAS[_op] = _spec
# RCTX stays in-process only: a RenderContext is the live render window of an open Results view (VTK
# objects bound to the Qt canvas), which has no JSON form. A JSON caller drives the shown view through the
# window operations instead: viewport.snapshot (a picture), results.graphic_view.video_record (a video),
# results.graphic_view.state (what it shows).
RCTX['description'] = ('a RenderContext of the open window (in-process only: the live render window of a '
                       'Results view has no JSON form; a JSON caller uses viewport.snapshot, '
                       'results.graphic_view.video_record and results.graphic_view.state)')


# ---------------------------------------------------------------------------
# FF-0281 (step 4 S4, folded onto S5's G-S6 block above when api-int 42ddb9b8 was
# merged).  One PLOT_DATA JSON form (S5's), widened by what build_data also
# answers for a wall or curve plot (its sampled ``points``) and the ``options``
# the reader takes; plan_function_object and attach_function_object take it too
# (services/results_api/plots.py plot_data_from_json).  ``x-also-in-process`` keeps
# the PlotData object open to an in-process caller.  RCTX gains its JSON form
# ``{"viewport": "current"}``: the open Results viewport, resolved by
# services/results_api/graphics.render_context_of (none open:
# precondition_failed); an in-process caller still hands the RenderContext.
# Appended so no register-cited line moves (FF-H712).
PLOT_DATA_JSON['properties'].update({
    'points': {'type': 'object', 'description': "a wall or curve plot's sampled points by time: "
               '{time: [[x, y, z], ...]}'},
    'options': {'type': 'object'}})
PLOT_DATA = dict(PLOT_DATA_JSON, **{'x-also-in-process': 'a PlotData'})   # T6-K4: JSON form + object
WALL_DATA = dict(PLOT_DATA, description='plot data of a wall plot as results.plots.build_data answers it (with '
                 'its points); in-process: a PlotData too. Omitted: none')
for _op, _data in (('results.plots.transform', PLOT_DATA), ('results.plots.export_data', PLOT_DATA),
                   ('results.plots.plan_function_object', WALL_DATA),
                   ('results.plots.attach_function_object', WALL_DATA)):
    _spec = dict(SCHEMAS[_op])
    _spec['params'] = dict(_spec['params'], data=_data)
    _spec['in_process'] = [p for p in _spec.get('in_process', ()) if p != 'data']
    SCHEMAS[_op] = _spec

_RCTX_ROUTES = ('A picture, video or state of the shown view is also reachable through viewport.snapshot, '
                'results.graphic_view.video_record and results.graphic_view.state')
RCTX.clear()
RCTX.update({'type': 'object', 'required': ['viewport'], 'additionalProperties': False,
             'properties': {'viewport': {'type': 'string', 'enum': ['current'],
                                         'description': 'current: the open Results viewport'}},
             'description': 'the view to render in: {"viewport": "current"} (the open Results viewport; none '
                            'open: precondition_failed). In-process: a RenderContext of the window. '
                            + _RCTX_ROUTES,
             'x-also-in-process': 'a RenderContext'})   # T6-K4: JSON form + object
_PROBE_RCTX = dict(RCTX, description='probe the shown data of this view: {"viewport": "current"} (in-process: a '
                   'RenderContext); omitted: read the case')
for _op, _rctx in (('results.graphics.inspect_effect', RCTX), ('results.graphics.render', RCTX),
                   ('results.graphics.probe', _PROBE_RCTX), ('results.media.screenshot', RCTX),
                   ('results.media.record_video', RCTX), ('results.media.apply_recipe', RCTX)):
    _spec = dict(SCHEMAS[_op])
    _spec['params'] = dict(_spec['params'], rctx=_rctx)
    _left = [p for p in _spec.get('in_process', ()) if p != 'rctx']
    if _left:
        _spec['in_process'] = _left
    else:
        _spec.pop('in_process', None)
    SCHEMAS[_op] = _spec
del _op, _data, _rctx, _spec, _left


# FF-0281 (step 4 S4 phase 2): export_image takes plot data as build_data answers it; a
# plot spec is told from plot data by its lack of 'index'.  FF-0452: a function-object
# report's result carries its (file, quantity, value) rows.  Appended at the end.
SCHEMAS['results.plots.export_image']['params']['id_or_data'] = {
    'description': 'a plot uuid, a plot spec, or plot data as results.plots.build_data answers it '
                   '(in-process: a PlotData too)',
    'oneOf': [PLOT_ID, dict(PLOT_SPEC, **{'not': {'required': ['index']}}), PLOT_DATA_JSON],
    'x-also-in-process': 'a PlotData'}
REPORT_RESULT['properties']['file_rows'] = {
    'type': 'array', 'items': {'type': 'array', 'minItems': 3, 'maxItems': 3},
    'description': 'functionObject reports: [file, quantity, value] per row of each file the function '
                   'object wrote, a Time row per file first; empty for the other kinds'}


# GW.7 sr: the function object's own controls, as results.surfaces.function_object_set takes them
# (function_objects/surface_options.applySurfaceOptions; the operations are volFieldValue.C:54-67).
from foamflow.openfoam.function_objects.point_region_sampling import VOL_OPERATIONS as _VOL_OPERATIONS  # noqa: E402
SCHEMAS['results.scaffolds.plan_function_object']['params']['options'] = {
    'description': "the function object's controls: format (surface or set output format), writeControl writeTime or "
                   'timeStep with writeInterval, fields, and for a region surface the operation over its cells '
                   '(required there: v13 volFieldValue has no default). null: vtk / raw at every write time',
    'oneOf': [{'type': 'object', 'properties': {
        'format': {'type': 'string'}, 'writeControl': {'type': 'string', 'enum': ['writeTime', 'timeStep']},
        'writeInterval': {'type': 'integer', 'minimum': 1},
        'fields': {'type': 'array', 'items': {'type': 'string'}},
        'operation': {'type': 'string', 'enum': list(_VOL_OPERATIONS)}}}, {'type': 'null'}]}
