# -*- coding: utf-8 -*-
"""Schemas closing adapter operations registered ``schema: open`` (P13).

The adapters derive each operation from its method's annotations; a
parameter without one, or a result the code does not state, leaves the
operation ``open`` and its inventory row unrouted. This module states those
parameters and results, as the method checks and returns them (each one
called in tests/test_app_cmd_p13_*.py). ``registry.build()`` attaches them.

``results.cell_selections.*``: the window's cell selection editor calls these
operations in-process (``commands/workspace/cell_selection_ops.py``, with
``raw=True``) and may hand a ``uuid.UUID`` or a definition object; their
parameter schemas therefore carry no top-level ``type`` (``anyOf``), so the
session's type check lets those through while a plain caller reads the
JSON form. Their three job methods keep their registered form (see
``results_ops.py``).
"""
from __future__ import annotations

from .results_ops import DEFINITION, EVALUATION, EXPORT_RECEIPT, JOB, UUID  # noqa: F401

NULL = {'type': 'null'}
OPT_STRING = {'oneOf': [{'type': 'string'}, NULL]}
IF_MATCH = {'description': 'the etag read before (null: no check)', 'oneOf': [{'type': 'string'}, NULL]}
OPT_NAME = {'description': 'a name (null: the API chooses one)', 'oneOf': [{'type': 'string', 'minLength': 1}, NULL]}
POLICY = {'type': 'string', 'enum': ['refuse', 'detach'],
          'description': "'refuse' when something refers to it; 'detach' clears the references"}
ONE_TIME = {'description': "'latest' or one written time (number or directory name)",
            'oneOf': [{'type': 'string'}, {'type': 'number'}]}
TIMES = {'description': "'latest', 'all', one written time or a list of them",
         'oneOf': [{'type': 'string'}, {'type': 'number'}, {'type': 'array', 'items': ONE_TIME}]}
OP_RECEIPT = {'type': 'object', 'description': 'OpReceipt', 'required': ['op_id', 'committed'],
              'properties': {'op_id': {'type': 'string'}, 'object': {'type': ['object', 'null']},
                             'etag_before': {'type': ['string', 'null']}, 'etag_after': {'type': ['string', 'null']},
                             'generation': {'type': 'integer'}, 'committed': {'type': 'boolean'},
                             'notes': {'type': 'array'}}}


def _loose(schema, description=''):
    """A schema with no top-level type: an in-process caller may hand the object form."""
    return {'anyOf': [schema], 'description': description or schema.get('description', '')}


SEL_ID = _loose(dict(UUID, description='a saved cell selection uuid'))
EXPR_ID = dict(UUID, description='a saved expression uuid')
FUNC_ID = dict(UUID, description='a user function uuid')
MON_ID = {'type': 'string', 'minLength': 1, 'description': 'a monitor id (as results.monitors.list gives it)'}
MON_KIND = {'type': 'string', 'enum': ['force', 'point', 'surface', 'volume', 'function_object']}
EXPR_IDS = {'type': 'array', 'items': EXPR_ID}
SPEC = {'type': 'object', 'description': 'the object the API documents for this kind (see results.*.grammar)'}
PATCH = {'type': 'object', 'description': 'the keys to change'}
BCID = {'type': 'integer', 'description': 'a boundary id (bcid)'}
SCOPE = {'type': 'string', 'description': "the field's scope (a region, boundary or material id; '' when none)"}
ANY_VALUE = {'description': "the field's value in its JSON form (setup.fields.fields lists each field)",
             'oneOf': [{'type': 'string'}, {'type': 'number'}, {'type': 'boolean'}, {'type': 'object'},
                       {'type': 'array'}, NULL]}
IN_PROCESS = {'description': 'in-process only: an object of the window; leave it out', 'x-in-process': True}


CASE_DATA = {'type': 'object', 'required': ['name', 'live', 'path', 'status'],
             'description': 'a loaded case (FF-0273)',
             'properties': {'name': {'type': ['string', 'null'], 'description': 'null for the live case'},
                            'live': {'type': 'boolean'}, 'path': {'type': ['string', 'null']},
                            'status': {'type': ['string', 'null'], 'description': 'SolverStatus name'}}}


def _job(final):
    return dict(JOB, final=final)


SCHEMAS = {
    # ---------------------------------------------------------------- cell selections (CSL)
    'results.cell_selections.condition_sources': {'params': {'time': _loose(ONE_TIME)}},
    'results.cell_selections.get': {'params': {'id': SEL_ID}},
    'results.cell_selections.validate': {'params': {'definition': _loose(DEFINITION),
                                                    'id': _loose({'oneOf': [UUID, NULL]}, 'validate as an edit of '
                                                                 'this saved selection (null: a new one)'),
                                                    'name': _loose(OPT_STRING)}},
    'results.cell_selections.create': {'params': {'definition': _loose(DEFINITION), 'name': _loose(OPT_NAME)}},
    'results.cell_selections.set': {'params': {'id': SEL_ID, 'patch': _loose(DEFINITION, 'the new definition'),
                                               'if_match': _loose(IF_MATCH)}},
    'results.cell_selections.rename': {'params': {'id': SEL_ID, 'name': _loose({'type': 'string', 'minLength': 1}),
                                                  'if_match': _loose(IF_MATCH)},
                                       'result': dict(OP_RECEIPT, description='RenameReceipt')},
    'results.cell_selections.duplicate': {'params': {'id': SEL_ID, 'name': _loose(OPT_NAME)}},
    'results.cell_selections.remove': {'params': {'id': SEL_ID, 'policy': _loose(POLICY),
                                                  'if_match': _loose(IF_MATCH)}},
    'results.cell_selections.references': {'params': {'id': SEL_ID}},
    'results.cell_selections.export_quantities': {
        'params': {'report': dict(_loose({'type': 'object', 'required': ['id', 'name', 'region', 'text', 'fields', 'rows']},
                                         'the report results.cell_selections.report gave, as its JSON (FF-0274; '
                                         'the window hands the report object in-process)'), **{'x-also-in-process': 'a CellSelectionReport'}),
                   'path': _loose({'type': 'string', 'minLength': 1}, 'the CSV file to write'),
                   'precision': _loose({'type': 'integer', 'minimum': 1, 'maximum': 17})},
        'kinds': {'path': 'path_out'}},
    'results.cell_selections.describe': {'params': {'definition': _loose(DEFINITION)}},
    # ---------------------------------------------------------------- expressions (EXP)
    'results.expressions.symbols': {'params': {'region': {'type': 'string'}, 'time': ONE_TIME,
                                               'context': {'type': 'string', 'enum': ['volume', 'patch']},
                                               'patch': OPT_STRING}},
    'results.expressions.get': {'params': {'id': EXPR_ID}},
    'results.expressions.validate': {'params': {'text': {'type': 'string'}, 'region': {'type': 'string'},
                                                'declared_dimensions': {'type': 'string'},
                                                'context': {'type': 'string', 'enum': ['volume', 'patch']},
                                                'name': OPT_STRING, 'id': {'oneOf': [EXPR_ID, NULL]}}},
    'results.expressions.create': {'params': {'spec': SPEC}},
    'results.expressions.set': {'params': {'id': EXPR_ID, 'patch': PATCH, 'if_match': IF_MATCH}},
    'results.expressions.rename': {'params': {'id': EXPR_ID, 'name': {'type': 'string', 'minLength': 1},
                                              'if_match': IF_MATCH}},
    'results.expressions.rename_output': {'params': {'id': EXPR_ID, 'field_name': {'type': 'string', 'minLength': 1},
                                                     'if_match': IF_MATCH}},
    'results.expressions.remove': {'params': {'id': EXPR_ID, 'policy': POLICY, 'purge_outputs': {'type': 'boolean'},
                                              'if_match': IF_MATCH}},
    'results.expressions.references': {'params': {'id': EXPR_ID}},
    'results.expressions.dependency_graph': {'params': {'ids': {'oneOf': [EXPR_IDS, NULL],
                                                                'description': 'null: every expression'}}},
    'results.expressions.plan': {'params': {'ids': {'oneOf': [EXPR_ID, EXPR_IDS]}, 'region': {'type': 'string'},
                                            'interval': {'oneOf': [{'type': 'integer', 'minimum': 1}, NULL]},
                                            'report': {'type': 'boolean'}}},
    'results.expressions.define_function': {'params': {'spec': SPEC}},
    'results.expressions.set_function': {'params': {'id': FUNC_ID, 'patch': PATCH, 'if_match': IF_MATCH}},
    'results.expressions.remove_function': {'params': {'id': FUNC_ID, 'policy': POLICY, 'if_match': IF_MATCH}},
    'results.expressions.function': {'params': {'id': FUNC_ID}},
    # ---------------------------------------------------------------- monitors (MON)
    'results.monitors.list': {'params': {'kind': {'oneOf': [MON_KIND, NULL]}}},
    'results.monitors.get': {'params': {'id': MON_ID}},
    'results.monitors.validate': {'params': {'kind': MON_KIND, 'spec': SPEC, 'id': {'oneOf': [MON_ID, NULL]}}},
    'results.monitors.plan': {'params': {'id_or_spec': {'oneOf': [MON_ID, SPEC]}}},
    'results.monitors.create': {'params': {'kind': MON_KIND, 'spec': SPEC, 'name': OPT_NAME}},
    'results.monitors.set': {'params': {'id': MON_ID, 'patch': PATCH, 'if_match': IF_MATCH}},
    'results.monitors.duplicate': {'params': {'id': MON_ID, 'name': OPT_NAME}},
    'results.monitors.remove': {'params': {'id': MON_ID, 'policy': POLICY, 'if_match': IF_MATCH}},
    'results.monitors.set_enabled': {'params': {'id': MON_ID, 'enabled': {'type': 'boolean'}}},
    'results.monitors.set_show_chart': {'params': {'id': MON_ID, 'show': {'type': 'boolean'}}},
    # ---------------------------------------------------------------- setup fields (SET)
    'setup.fields.get': {'params': {'scope': SCOPE}},
    'setup.fields.validate': {'params': {'scope': SCOPE, 'value': ANY_VALUE}},
    'setup.fields.set': {'params': {'scope': SCOPE, 'value': ANY_VALUE}},
    'setup.fields.offered_boundary_types': {'params': {'bcid': {'oneOf': [BCID, {'type': 'string'}]}}},
    'setup.fields.view_factor_patch_types': {'params': {'region': {'type': 'string'}}},
    # ---------------------------------------------------------------- boundary expressions (BCX)
    # BCX-02: the layer's SymbolTable as plain data (FF-0271, adapters/options_api.RESULT_DATA).
    'setup.boundary_expressions.patch_symbols': {'result': {
        'type': 'object', 'required': ['region', 'context', 'entries', 'functions'],
        'description': "the patch-context symbols, in the entry shape of results.expressions.symbols",
        'properties': {'region': {'type': 'string'}, 'context': {'type': 'string'}, 'time': {},
                       'entries': {'type': 'array', 'items': {'type': 'object'}},
                       'functions': {'type': 'array', 'items': {'type': 'string'}},
                       'errors': {'type': 'object'}, 'collisions': {'type': 'array'}}}},
    'setup.boundary_expressions.get_binding': {'params': {'bcid': BCID}},
    'setup.boundary_expressions.unbind': {'params': {'bcid': BCID}},
    'setup.boundary_expressions.evaluate_patch': {
        'params': {'bcid': BCID, 'times': {'oneOf': [{'type': 'array', 'items': {'type': 'number'}}, NULL]},
                   'runner': dict(IN_PROCESS, description='in-process only: a solver runner (null: the default)'),
                   'scratch': {'oneOf': [{'type': 'string'}, NULL],
                               'description': 'the scratch folder (null: next to the case)'}},
        'in_process': ['runner'], 'kinds': {'scratch': 'path_out'},
        'result': _job({'type': 'object', 'description': 'the evaluated patch values per time'})},
    # ---------------------------------------------------------------- workflow facade
    'workflow.cancel': {'result': NULL},
    'batch.clear_cases': {'result': NULL},
    'case.delete_results': {'result': NULL},
    'mesh.delete': {'result': NULL},
    # ManualEditResult and WorkflowStateSnapshot as plain data (FF-0272, adapters/workflow.RESULT_DATA)
    'workflow.detect_manual_edits': {'result': {
        'type': 'object', 'required': ['changed', 'files', 'classified', 'invalidates_parallel', 'summary'],
        'description': 'the manual edits of the case files since the last generation',
        'properties': {'changed': {'type': 'boolean'}, 'files': {'type': 'array', 'items': {'type': 'string'}},
                       'classified': {'type': 'array', 'items': {
                           'type': 'object', 'properties': {'path': {'type': 'string'},
                                                            'classification': {'type': 'string'}}}},
                       'invalidates_parallel': {'type': 'boolean'}, 'summary': {'type': 'string'}}}},
    'workflow.snapshot': {'result': {
        'type': 'object', 'description': 'every workflow state at once (each a state value)',
        'required': ['mesh_state', 'setup_state', 'canonical_config_state', 'parallel_workspace_state',
                     'run_state', 'evidence_state', 'metadata'],
        'properties': {k: {'type': 'string'} for k in (
            'mesh_state', 'setup_state', 'canonical_config_state', 'parallel_workspace_state', 'run_state',
            'evidence_state')} | {'metadata': {'type': 'object'}}}},
    'case.status': {'result': {'oneOf': [{'type': 'integer', 'description': 'SolverStatus value: 0 none, 1 waiting, '
                                          '2 running, 3 ended, 4 error'}, NULL]}},
    'case.initialize': {'result': _job(NULL)},
    'case.latest_time_to_zero': {'result': {'oneOf': [{'type': 'string'}, NULL],
                                            'description': 'the folder the steady history moved to; null: nothing '
                                                           'was moved; a failure answers an error (FF-0253)'}},
    # FF-0273: a case by its name, the loaded case as plain data (adapters/workflow.PARAM_DATA / RESULT_DATA)
    'batch.load_case': {'params': {'case': {'type': 'string', 'minLength': 1,
                                            'description': 'the batch case name (run.batch.cases.list)'}},
                        'result': {**CASE_DATA, 'description': 'the loaded case; a failed load raises '
                                                               'execution_failed (FF-0870)'}},
    'case.load_live': {'result': _job(CASE_DATA)},
    'dynamic_mesh.reload': {'result': _job(NULL)},
    'batch.remove_case': {'params': {'name': {'type': 'string', 'minLength': 1}},
                          'result': {**NULL, 'description': 'removed; a failure raises execution_failed with '
                                                            'its text (FF-0870)'}},
    'batch.remove_invalid_cases': {'params': {'valid_cases': {'type': 'array', 'items': {'type': 'string'},
                                                              'minItems': 1,   # FF-0270: [] is refused
                                                              'description': 'the batch case names to keep'}},
                                   'result': {**NULL, 'description': 'removed; a failure raises '
                                                                     'execution_failed with its text (FF-0870)'}},
    'project.save_as': {'result': _job(NULL)},
}

__all__ = ['SCHEMAS']
