# -*- coding: utf-8 -*-
"""Operations of the family ``initialization``.

S4-unlisted: the read-outs of the Initialization page:

* the Active Field Set summary (``solution/initialization/
  active_field_summary_widget.py``): the fields the case will write and where
  a click on one leads;
* the initial-field diagnostics (``solution/initialization/
  init_diagnostics_panel.py``): the table for a region and speed threshold,
  computed from the case files on a worker thread as the panel does.

Both only read.
"""
from __future__ import annotations

import asyncio

from ..errors import ExecutionFailed, PreconditionFailed
from ..operations import Operation, Param
from . import rules

FAMILY = 'initialization'

_ROW = {'type': 'object', 'properties': {
    'field': {'type': 'string'}, 'category': {'type': 'string'}, 'authoring': {'type': 'string'},
    'authoring_mode': {'type': 'string'}, 'panel': {'type': 'string'}, 'tooltip': {'type': 'string'},
    'nav_hint': {'type': ['string', 'null']}, 'output_only': {'type': 'boolean'}, 'curated': {'type': 'boolean'},
    'phase_qualified': {'type': 'boolean'}, 'navigable': {'type': 'boolean'}}}

_SUMMARY = {'type': 'object', 'properties': {
    'title': {'type': 'string'}, 'title_tooltip': {'type': 'string'}, 'status': {'type': 'string'},
    'badge': {'type': 'string'}, 'region': {'type': 'string'}, 'configured': {'type': 'boolean'},
    'total': {'type': 'integer'}, 'valid': {'type': 'boolean'}, 'fields': {'type': 'array', 'items': _ROW}}}

_TABLE = {'type': 'object', 'properties': {
    'status': {'type': 'string'}, 'headers': {'type': 'array', 'items': {'type': 'string'}},
    'rows': {'type': 'array', 'items': {'type': 'object', 'properties': {
        'label': {'type': 'string'}, 'cells': {'type': 'array', 'items': {'type': 'string'}},
        'tooltips': {'type': 'array', 'items': {'type': 'string'}}}}},
    'time': {'type': 'string'}, 'region': {'type': 'string'}, 'speed_threshold': {'type': ['number', 'null']},
    'hybrid': {'type': 'boolean'}}}


def _region(region: str):
    return region or None


def active_fields_get(region: str = '') -> dict:
    return rules.active_field_summary(_region(region))


def active_fields_navigate(field: str, region: str = '') -> dict:
    got = rules.resolve_active_fields(_region(region))
    target, message = rules.navigation(got[0] if got else [], field)
    return {'navigate_to': target, 'message': message}


async def _diagnose(region: str, speed_threshold, hybrid):
    try:
        request = rules.diagnostics_request(region, speed_threshold, hybrid)
    except Exception as e:                                   # noqa: BLE001 - the panel shows it
        raise PreconditionFailed('Diagnostics not available: ' + str(e), reason='case_not_readable',
                                 cause=e) from e
    try:
        result = await asyncio.to_thread(rules.run_diagnostics, request)
    except Exception as e:                                   # noqa: BLE001 - the panel shows it
        raise ExecutionFailed('Diagnostics failed: ' + (str(e) or type(e).__name__), cause=e) from e
    return rules.diagnostics_json(result)


def diagnostics_run(region: str = '', speed_threshold: float = 0.5, hybrid=None):
    return _diagnose(region, speed_threshold, hybrid)


def operations() -> list:
    af = 'view.solution.initialization.active_field_summary_widget.ActiveFieldSummaryWidget'
    dg = 'view.solution.initialization.init_diagnostics_panel.InitDiagnosticsPanel'
    from foamflow.services.initialization.init_diagnostics_run import DEFAULT_SPEED_THRESHOLD
    return [
        Operation('initialization.active_fields.get', FAMILY, active_fields_get,
                  (Param('region', 'string', required=False, default='',
                         description='the region; empty: the first region'),),
                  errors=('no_case', 'validation_failed'), result='object', result_schema=_SUMMARY,
                  description='the Active Field Set summary: the title, status badge, count breakdown and '
                  'the rows (base fields, then phase-qualified, output-only last)', source=af + '.populate'),
        Operation('initialization.active_fields.navigate', FAMILY, active_fields_navigate,
                  (Param('field', 'string', description='the canonical field name of the row clicked'),
                   Param('region', 'string', required=False, default='', description='the region (empty: the single region of a single-region case)')),
                  errors=('no_case', 'validation_failed'), result='object', result_schema={'type': 'object', 'properties': {
                      'navigate_to': {'type': ['string', 'null']}, 'message': {'type': 'string'}}},
                  description='a click on a row: the field to navigate to, or (output-only or curated '
                  'field) none and the text shown instead', source=af + '._on_cell_clicked'),
        Operation('initialization.diagnostics.run', FAMILY, diagnostics_run,
                  (Param('region', 'string', required=False, default='',
                         description='the region; empty for a single-region case'),
                   Param('speed_threshold', 'number', required=False, default=DEFAULT_SPEED_THRESHOLD,
                         nullable=True, description='the volume where |U| is above this speed (m/s) is '
                         'reported; null: no threshold'),
                   Param('hybrid', 'boolean', required=False, default=None, nullable=True,
                         description='compare the kept Standard field with the Hybrid one; null: from the '
                         'case settings, as right after Initialize')),
                  result='object', result_schema=_TABLE, errors=('precondition_failed', 'execution_failed', 'no_case', 'validation_failed'),
                  long_running=True,
                  description='the initial-field diagnostics table of the current initial field (speed '
                  'percentiles, peak speed, volume above the threshold, patch fluxes, maximum Courant number)',
                  source=dg + '._run'),
    ]
