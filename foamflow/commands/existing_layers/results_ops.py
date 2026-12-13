# -*- coding: utf-8 -*-
"""Results methods the adapters register in a form a plain caller cannot use (P13).

* ``results.cell_selections.{evaluate,report,export_cells}`` return a Results
  ``Job``. The ``*_job`` operations here call the same methods and are
  ``long_running``: a plain caller gets a session job and its final value.
  (results_schemas has since closed the adapter operations as jobs too, so
  route_coverage routes the CSL-11/12/13 rows through them.)
* ``results.scaffolds.construct_plane`` takes ``**inputs``; the
  ``construct_plane_from`` operation names those inputs and calls it.
"""
from __future__ import annotations

from ..operations import Operation, Param

CSL = 'foamflow.services.results_api.cell_selections.CellSelectionsAPI.'
SCF = 'foamflow.services.results_api.scaffolds.ScaffoldsAPI.'
ERRORS = ('validation_failed', 'not_found', 'conflict', 'precondition_failed', 'not_applicable', 'no_case',
          'busy', 'cancelled', 'execution_failed', 'internal_error')

UUID = {'type': 'string', 'format': 'uuid',
        'pattern': '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'}
SELECTION_ID = dict(UUID, description='a saved cell selection uuid')
DEFINITION = {'description': 'a cell selection definition: its object form or its encoded text',
              'oneOf': [{'type': 'object'}, {'type': 'string'}]}
ONE_TIME = {'description': "'latest' or one written time (number or directory name)",
            'oneOf': [{'type': 'string'}, {'type': 'number'}]}
TIMES = {'description': "'latest', 'all', one written time or a list of them",
         'oneOf': [{'type': 'string'}, {'type': 'number'}, {'type': 'array', 'items': ONE_TIME}]}
EVALUATION = {'type': 'object', 'description': 'CellSelectionEvaluation',
              'required': ['id', 'time', 'region', 'status', 'reason'],
              'properties': {'id': {'type': 'string'}, 'time': {'type': 'string'},
                             'time_value': {'type': ['number', 'null']}, 'region': {'type': 'string'},
                             'status': {'type': 'string', 'enum': ['ok', 'empty', 'unavailable']},
                             'reason': {'type': 'string'}, 'selected_count': {'type': ['integer', 'null']},
                             'scoped_count': {'type': ['integer', 'null']},
                             'selected_volume': {'type': ['number', 'null']},
                             'scoped_volume': {'type': ['number', 'null']},
                             'fraction': {'type': ['number', 'null']},
                             'fraction_percent': {'type': ['number', 'null']}}}
REPORT = {'type': 'object', 'description': 'CellSelectionReport (one row per time)',
          'required': ['id', 'name', 'region', 'text', 'fields', 'rows'],
          'properties': {'id': {'type': 'string'}, 'name': {'type': 'string'}, 'region': {'type': 'string'},
                         'text': {'type': 'string'}, 'fields': {'type': 'array'}, 'rows': {'type': 'array'}}}
EXPORT_RECEIPT = {'type': 'object', 'required': ['path', 'sha256', 'rows', 'columns'],
                  'properties': {'path': {'type': 'string'}, 'sha256': {'type': 'string'},
                                 'rows': {'type': 'integer'}, 'columns': {'type': 'array'}}}
JOB = {'type': 'object', 'description': 'a job; its final value is described by "final"'}
VEC3 = {'type': 'array', 'items': {'type': 'number'}, 'minItems': 3, 'maxItems': 3}


def _p(name, jtype, schema, *, required=True, default=None, nullable=False, kind=''):
    return Param(name, jtype, required=required, default=default, nullable=nullable,
                 description=schema.get('description', ''), schema=schema, kind=kind)


def _api():
    from foamflow.services.results_api import results
    return results()


def evaluate_job(id_or_definition, time='latest', include_ids=False):
    return _api().cell_selections.evaluate(id_or_definition, time=time, include_ids=include_ids)


def report_job(id, fields=(), times='latest'):
    return _api().cell_selections.report(id, fields=tuple(fields or ()), times=times)


def export_cells_job(id, path, time='latest', all_times=False):
    return _api().cell_selections.export_cells(id, path, time=time, all_times=all_times)


def construct_plane_from(method, origin=None, normal=None, p1=None, p2=None, p3=None, offset=None):
    inputs = {k: v for k, v in (('origin', origin), ('normal', normal), ('p1', p1), ('p2', p2), ('p3', p3),
                                ('offset', offset)) if v is not None}
    origin_out, normal_out = _api().scaffolds.construct_plane(method, **inputs)
    return {'origin': list(origin_out), 'normal': list(normal_out)}


def _job_op(op_id, fn, source, params, final, description, *, paths=False):
    return Operation(id=op_id, family=op_id.rsplit('.', 1)[0], fn=fn, params=tuple(params), result='job',
                     result_schema=dict(JOB, final=final), errors=ERRORS, description=description, reads=True,
                     writes=False, needs_case=True, long_running=True, transaction='none', source=source,
                     paths_declared=True)


def operations() -> list:
    sid = _p('id', 'string', SELECTION_ID)
    return [
        _job_op('results.cell_selections.evaluate_job', evaluate_job, CSL + 'evaluate (CSL-11, as a session job)',
                [_p('id_or_definition', 'any', {'description': 'a saved selection uuid or an unsaved definition',
                                                'oneOf': [SELECTION_ID, DEFINITION]}),
                 _p('time', 'any', ONE_TIME, required=False, default='latest'),
                 _p('include_ids', 'boolean', {'type': 'boolean'}, required=False, default=False)],
                EVALUATION, 'query (CSL-11): count and volume of the selected cells at one time; a job'),
        _job_op('results.cell_selections.report_job', report_job, CSL + 'report (CSL-12, as a session job)',
                [sid, _p('fields', 'array', {'type': 'array', 'description': 'the fields to reduce (names)',
                                             'items': {'oneOf': [{'type': 'string'}, {'type': 'object'}]}},
                         required=False, default=[]),
                 _p('times', 'any', TIMES, required=False, default='latest')],
                REPORT, 'output (CSL-12): the per-time report of a saved selection; a job'),
        _job_op('results.cell_selections.export_cells_job', export_cells_job,
                CSL + 'export_cells (CSL-13, as a session job)',
                [sid, _p('path', 'string', {'type': 'string', 'minLength': 1,
                                            'description': 'the .vtu file to write'}, kind='path_out'),
                 _p('time', 'any', ONE_TIME, required=False, default='latest'),
                 _p('all_times', 'boolean', {'type': 'boolean'}, required=False, default=False)],
                {'type': 'array', 'items': EXPORT_RECEIPT},
                'output (CSL-13): write the selected cells as VTU (one file per time with all_times); a job'),
        Operation(id='results.scaffolds.construct_plane_from', family='results.scaffolds', fn=construct_plane_from,
                  params=(_p('method', 'string', {'type': 'string', 'enum': ['point_normal', 'two_point',
                                                                            'three_point', 'offset_xy', 'offset_yz',
                                                                            'offset_zx']}),
                          *(_p(k, 'array', VEC3, required=False, nullable=True)
                            for k in ('origin', 'normal', 'p1', 'p2', 'p3')),
                          _p('offset', 'number', {'type': ['number', 'null']}, required=False, nullable=True)),
                  result='object',
                  result_schema={'type': 'object', 'required': ['origin', 'normal'],
                                 'properties': {'origin': VEC3, 'normal': VEC3}},
                  errors=ERRORS, description='query (SCF-05): the plane (origin, normal) a construction method '
                                             'gives, as the Plane dialog computes it',
                  reads=False, needs_case=False, transaction='none', source=SCF + 'construct_plane (SCF-05)',
                  paths_declared=True),
    ]


__all__ = ['operations']
