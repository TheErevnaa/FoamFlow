# -*- coding: utf-8 -*-
"""Schemas of the six Results operations whose method returns a Results
``Job`` without saying so in its annotation (sub-stream MONa, defect from
planning/APP_API_RUN_MONITORING_AUDIT_2026-11-18.md section 3).

Without a schema the adapter registered them with ``result: unknown`` and
``long_running: false``, so the session turned the returned ``Job`` into its
text (``"Job(job-1, MON-13, running)"``) instead of a job. A result with
``final`` makes each one a long-running job (``Registry.attach_schema``):
``execute``/``call`` answer with ``{job_id, op, state}``, ``jobs.get`` gives
the final value as plain data, ``call_async`` awaits it.

Joined into ``schemas.SCHEMAS`` with one line.
"""
from __future__ import annotations

_UUID = {'type': 'string', 'format': 'uuid',
         'pattern': '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'}
_JOB = {'type': 'object', 'description': 'a Results job; its final value is described by "final"'}
_NUMBER_OR_TEXT_TIME = [{'type': 'number'},
                        {'type': 'string', 'pattern': r'^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$'}]
_ONE_TIME = {'description': "'latest' (null: the same), one written time as a number or its directory name",
             'oneOf': [{'type': 'string', 'enum': ['latest']}, {'type': 'null'}] + _NUMBER_OR_TEXT_TIME}
_MANY_TIMES = {'description': "'latest', 'all', one written time, or a list of written times",
               'oneOf': [{'type': 'string', 'enum': ['latest', 'all']}, *_NUMBER_OR_TEXT_TIME,
                         {'type': 'array', 'items': {'oneOf': _NUMBER_OR_TEXT_TIME}}]}
_NUMBERS = {'type': 'array', 'items': {'type': ['number', 'null']}}

MONITOR_SERIES = {
    'type': 'object', 'description': 'MonitorSeries: the monitor output as plain columns',
    'required': ['id', 'function_name', 'region', 'times', 'quantities', 'files', 'note'],
    'properties': {
        'id': {'type': 'string'}, 'function_name': {'type': 'string'}, 'region': {'type': 'string'},
        'times': dict(_NUMBERS, description='every time any output file holds, increasing'),
        'quantities': {'type': 'object', 'description': 'output file name -> {times: [..], columns: '
                       '{column name: [values, null where not a number]}}',
                       'additionalProperties': {'type': 'object', 'required': ['times', 'columns'],
                                                'properties': {'times': _NUMBERS,
                                                               'columns': {'type': 'object',
                                                                           'additionalProperties': _NUMBERS}}}},
        'files': {'type': 'array', 'items': {'type': 'object', 'properties': {
            'path': {'type': 'string'}, 'sha256': {'type': 'string'}}}},
        'dimensions': {'type': ['array', 'null']}, 'note': {'type': 'string'}}}

CELL_SELECTION_EVALUATION = {
    'type': 'object', 'description': 'CellSelectionEvaluation',
    'required': ['id', 'time', 'region', 'status', 'selected_count', 'fraction'],
    'properties': {'id': {'type': 'string'}, 'time': {'type': 'string'}, 'time_value': {'type': ['number', 'null']},
                   'region': {'type': 'string'}, 'status': {'type': 'string', 'enum': ['ok', 'empty', 'unavailable']},
                   'reason': {'type': 'string'}, 'selected_count': {'type': ['integer', 'null']},
                   'scoped_count': {'type': ['integer', 'null']}, 'selected_volume': {'type': ['number', 'null']},
                   'scoped_volume': {'type': ['number', 'null']}, 'fraction': {'type': ['number', 'null']},
                   'fraction_percent': {'type': ['number', 'null']}, 'mesh_signature': {'type': 'string'},
                   'notes': {'type': 'array'}, 'text': {'type': 'string'}, 'units': {'type': 'object'},
                   'cell_ids': {'type': ['array', 'null'], 'items': {'type': 'integer'}}}}
CELL_SELECTION_REPORT = {
    'type': 'object', 'description': 'CellSelectionReport: one row per time, one value per field',
    'required': ['id', 'name', 'region', 'text', 'fields', 'rows'],
    'properties': {'id': {'type': 'string'}, 'name': {'type': 'string'}, 'region': {'type': 'string'},
                   'text': {'type': 'string'}, 'fields': {'type': 'array', 'items': {'type': 'object'}},
                   'rows': {'type': 'array', 'items': {'type': 'object'}}}}
EXPORT_RECEIPTS = {'type': 'array', 'description': 'one ExportReceipt per file written',
                   'items': {'type': 'object', 'required': ['path', 'sha256', 'rows', 'columns'],
                             'properties': {'path': {'type': 'string'}, 'sha256': {'type': 'string'},
                                            'rows': {'type': 'integer'}, 'columns': {'type': 'array'}}}}
FIELD_ARRAY = {
    'type': 'object', 'description': 'FieldArray: the evaluated expression field (null where not finite)',
    'required': ['expression_id', 'field_name', 'time', 'region', 'values', 'shape'],
    'properties': {'expression_id': {'type': 'string'}, 'field_name': {'type': 'string'},
                   'time': {'type': 'string'}, 'region': {'type': 'string'}, 'association': {'type': 'string'},
                   'values': {'type': 'array'}, 'shape': {'type': 'array', 'items': {'type': 'integer'}},
                   'finite_mask': {'type': 'array', 'items': {'type': 'boolean'}},
                   'dimensions': {'type': ['array', 'null']}, 'source_file': {'type': 'string'},
                   'sha256': {'type': 'string'}, 'note': {'type': 'string'}}}
MATERIALIZATION_RECEIPT = {
    'type': 'object', 'description': 'MaterializationReceipt',
    'required': ['ids', 'times', 'files', 'generation', 'record'],
    'properties': {'ids': {'type': 'array', 'items': {'type': 'string'}},
                   'times': {'type': 'array', 'items': {'type': 'string'}},
                   'files': {'type': 'array', 'items': {'type': 'object'}},
                   'generation': {'type': 'integer'}, 'record': {'type': 'string'}}}

SELECTION_ID = dict(_UUID, description='a saved cell selection uuid')
EXPRESSION_ID = dict(_UUID, description='an expression uuid')

SCHEMAS_MONA = {
    'results.monitors.read_series': {
        'params': {
            'id': {'type': 'string', 'description': 'the monitor id (monitors.list)'},
            'time_range': {'description': 'only rows with start <= time <= end (null: every row)',
                           'oneOf': [{'type': 'null'}, {'type': 'array', 'items': {'type': 'number'},
                                                        'minItems': 2, 'maxItems': 2}]},
            'columns': {'description': 'only these value columns (null: every column)',
                        'oneOf': [{'type': 'null'}, {'type': 'array', 'items': {'type': 'string'}}]},
            'since_time': {'description': 'only rows with time > since_time, for an incremental read '
                                          '(null: from the first row)',
                           'oneOf': [{'type': 'null'}, {'type': 'number'}]}},
        'result': dict(_JOB, final=MONITOR_SERIES)},
    'results.cell_selections.evaluate': {
        'params': {
            'id_or_definition': {'description': 'a saved selection uuid, or an unsaved definition (its text or '
                                                'its object form)',
                                 'oneOf': [SELECTION_ID, {'type': 'string'}, {'type': 'object'}]},
            'time': _ONE_TIME,
            'include_ids': {'type': 'boolean', 'description': 'also return the selected cell ids'}},
        'result': dict(_JOB, final=CELL_SELECTION_EVALUATION)},
    'results.cell_selections.report': {
        'params': {
            'id': SELECTION_ID,
            'fields': {'type': 'array', 'description': "fields to reduce: 'T', 'mag(U)', '|U|', 'U.x' "
                                                       '(FieldRef objects in-process)',
                       'items': {'oneOf': [{'type': 'string'}, {'type': 'object'}]}, 'x-also-in-process': 'FieldRef objects'},
            'times': _MANY_TIMES},
        'result': dict(_JOB, final=CELL_SELECTION_REPORT)},
    'results.cell_selections.export_cells': {
        'params': {
            'id': SELECTION_ID,
            'path': {'type': 'string', 'description': 'the .vtu file to write (one per time with all_times)'},
            'time': _ONE_TIME,
            'all_times': {'type': 'boolean', 'description': 'write every written time'}},
        'kinds': {'path': 'path_out'},
        'result': dict(_JOB, final=EXPORT_RECEIPTS)},
    'results.expressions.evaluate': {
        'params': {
            'id': EXPRESSION_ID,
            'time': _ONE_TIME,
            'region': {'type': 'string', 'description': "the region ('' : the expression's own region)"},
            'cells': {'description': 'only these cell indices (null: every cell)',
                      'oneOf': [{'type': 'null'}, {'type': 'array', 'items': {'type': 'integer'}}]}},
        'result': dict(_JOB, final=FIELD_ARRAY)},
    'results.expressions.materialize': {
        'params': {
            'ids': {'description': 'one expression uuid or a list of them (all in one region)',
                    'oneOf': [EXPRESSION_ID, {'type': 'array', 'items': EXPRESSION_ID}]},
            'times': _MANY_TIMES},
        'result': dict(_JOB, final=MATERIALIZATION_RECEIPT)},
}

__all__ = ['SCHEMAS_MONA']
