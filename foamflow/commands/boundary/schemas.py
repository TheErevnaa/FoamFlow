# -*- coding: utf-8 -*-
"""Schemas the boundary family attaches to existing-layer operations it
routes (``Registry.attach_schemas``, found by ``build()``).

* ``setup.boundary_expressions.compile_check`` (BCX-09) -- the Custom BC
  editor's "Check" button (custom_bc_editor.py ``_onCheck``): compile one
  boundary field's codedFixedValue on a scratch copy of the case. A job; its
  final value is the compile report. ``runner`` is an in-process test hook.
"""
SCHEMAS = {
    'setup.boundary_expressions.compile_check': {
        'params': {
            'bcid': {'type': 'integer', 'description': 'the boundary id'},
            'text': {'type': ['string', 'null'],
                     'description': "the entry to compile (the editor's unsaved text); none: the saved one"},
            'scratch': {'type': ['string', 'null'], 'x-kind': 'path_out',
                        'description': 'the scratch folder (default: beside the case)'},
            'runner': {'description': 'in-process only: a solver runner (null: the default)'},   # T6-K4
        },
        'in_process': ['runner'],
        'result': {'type': 'object', 'final': {'type': 'object', 'properties': {
            'bcid': {'type': 'integer'}, 'field': {'type': 'string'}, 'ok': {'type': 'boolean'},
            'exit_code': {'type': 'integer'}, 'command': {'type': 'array', 'items': {'type': 'string'}},
            'log_tail': {'type': 'string'}, 'compiler_errors': {'type': 'array', 'items': {'type': 'string'}},
            'scratch': {'type': 'string'}, 'checked_sha256': {'type': 'string'}}}},
    },
}
