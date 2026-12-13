# -*- coding: utf-8 -*-
"""Operations of the dynamic-mesh page's own controls (work package S5-1 part 4):
the Region Motion selector and the Raw Advanced Dictionary of the Expert / Raw
Overrides group. Rules in ``page_rules.py``; reads and writes through
``ops.read`` / ``ops.edit`` (the shared model, stored at ``/dynamicMesh`` in the
same command, put back on a refusal).
"""
from __future__ import annotations

import copy

from ..operations import Operation, Param
from . import ops, page_rules, rules

FAMILY = ops.FAMILY

_RAW_SCHEMA = {'type': 'object', 'properties': {'raw_advanced_dict': {
    'type': 'string', 'description': "keyword: value lines (a YAML mapping); stored stripped; '' stores none"}},
    'additionalProperties': False}
_REGIONS_RESULT = {'type': 'object', 'required': ['multi_region', 'regions'], 'properties': {
    'multi_region': {'type': 'boolean', 'description': 'the page shows the Region Motion selector'},
    'regions': {'type': 'array', 'items': {'type': 'object', 'required': ['region', 'label', 'mode'], 'properties': {
        'region': {'type': 'string'}, 'label': {'type': 'string'},
        'mode': {'type': 'string', 'enum': list(rules.MODES)}}}}}}


def regions_list() -> dict:
    """What the Region Motion selector offers, with the motion type (mode) of each region.
    A single-region case has no selector: one entry, region ''."""
    names = ops._model().regions()
    choices = page_rules.region_choices(names)
    root = copy.deepcopy(ops._model().shared())
    if not choices:
        return {'multi_region': False,
                'regions': [{'region': '', 'label': '', 'mode': rules.mode_of(rules.region_motion(root, '', names))}]}
    return {'multi_region': True,
            'regions': [{**c, 'mode': rules.mode_of(rules.region_motion(root, c['region'], names))}
                        for c in choices]}


def raw_advanced_get(region: str = '') -> dict:
    motion, name = ops.read(region)
    return {'region': name, 'values': page_rules.raw_advanced_values(motion.advancedOptions)}


def raw_advanced_set(values: dict, region: str = '') -> dict:
    def fn(motion, root):
        page_rules.apply_raw_advanced(motion.advancedOptions, values)
        rules.refresh_enabled(motion)  # as the page's save: raw text is writer output of the region
        return page_rules.raw_advanced_values(motion.advancedOptions)
    out, name = ops.edit(region, fn)
    return {'region': name, 'values': out}


def operations() -> list:
    write_errors = ('validation_failed', 'not_found', 'persistence_failed')
    result = ops.values_result(_RAW_SCHEMA)
    return [
        Operation('dynamic_mesh.regions.list', FAMILY, regions_list, (), result='object',
                  result_schema=_REGIONS_RESULT,
                  description="the mesh regions the page's Region Motion selector offers (label as shown) and "
                  "the motion type of each; every dynamic_mesh operation takes one of them as 'region'",
                  source='view.setup.dynamic_mesh.dynamic_mesh_page.DynamicMeshPage._updateRegionSelector'),
        Operation('dynamic_mesh.raw_advanced.get', FAMILY, raw_advanced_get, (ops._REGION,), result='object',
                  result_schema=result, errors=('not_found',),
                  description='the Raw Advanced Dictionary of a region (Expert / Raw Overrides)'),
        Operation('dynamic_mesh.raw_advanced.set', FAMILY, raw_advanced_set,
                  (Param('values', 'object', schema=_RAW_SCHEMA,
                         description='{"raw_advanced_dict": text} as typed in the Raw Advanced Dictionary box'),
                   ops._REGION),
                  result='object', result_schema=result, errors=write_errors, reads=True, writes=True,
                  transaction='command',
                  description='Expert / Raw Overrides > Raw Advanced Dictionary: extra keyword: value lines merged '
                  "into dynamicMeshDict; text that is not a mapping is refused with the page's sentence",
                  source='view.setup.dynamic_mesh.dynamic_mesh_page.DynamicMeshPage._applyPanels'),
    ]


# FF-0583 (2026-11-24), at the tail (FF-H712): these edits return the ``warnings`` of the rules run inside
# ``edit`` (rbd_rules.steady_motion_warning); the others of this module already did.
_operations_before_ff0583 = operations


def operations() -> list:     # noqa: F811
    return ops.returning_warnings(_operations_before_ff0583(), ('dynamic_mesh.raw_advanced.set',))


operations.__wrapped__ = _operations_before_ff0583
