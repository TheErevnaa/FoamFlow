# -*- coding: utf-8 -*-
"""Operations of the family ``remesh`` (moving-body remeshing, FoamFlow's own feature).

The settings are edited on the shared dynamic-mesh model and written to the
store at ``/dynamicMesh`` in the same command (``commands/dynamic_mesh/model.py``).
"""
from __future__ import annotations

from ..errors import ConfirmRequired, NotFound
from ..operations import Operation, Param
from . import analysis, rules

FAMILY = 'remesh'
_REGION = Param('region', 'string', required=False, default='',
                description="mesh region; '' for a single-region case")
_VALUES = Param('values', 'object', description='settings as a plain dict: flat keys of remesh.settings.schema '
                '(u_ref, zones.<name>, trigger.<name>, recovery.<name>, advanced.<name>); enums by stored value')
_VALUES_OPT = Param('values', 'object', required=False, default=None, nullable=True,
                    description='settings to use instead of the stored ones (plain dict, as remesh.settings.set)')


def _model():
    from ..dynamic_mesh import model
    return model


def _check_region(region: str):
    if region:
        regions = _model().regions()
        if region not in regions:
            raise NotFound(f'no mesh region {region!r}', reason='unknown_region', regions=regions)


def _local_window_offered() -> bool:
    """FA-RW2-9: the Local window formulation is offered on a single-region case only."""
    return len(_model().regions()) <= 1


def _patch_name(bcid) -> str:
    try:
        from foamflow.coredb.boundary_db import BoundaryDB
        return BoundaryDB.getBoundaryName(bcid) or str(bcid)
    except Exception:
        return str(bcid)


def moving_bodies(dynamicMesh) -> list:
    """The moving bodies the panel lists: rigid bodies and prescribed-motion boundaries."""
    from foamflow.base.dynamic_mesh.moving_boundary import PointMotionType
    out = [{'name': body.name, 'kind': 'rigid_body', 'patches': [_patch_name(b) for b in body.boundaries]}
           for body in dynamicMesh.rigidBodyDynamics.bodies]
    out += [{'name': _patch_name(e.boundary), 'kind': 'prescribed_motion', 'patches': [_patch_name(e.boundary)]}
            for e in dynamicMesh.movingBoundaries if e.pointMotionType == PointMotionType.PRESCRIBED_MOTION]
    return out


def settings_get(region: str = '') -> dict:
    _check_region(region)
    shared = _model().shared()
    values = rules.to_dict(rules.stored(shared, region))
    motion = shared.motionForRegion(region) if region else shared
    return {'region': region, 'values': values, 'preset': rules.preset_match(values),
            'local_window_offered': _local_window_offered(), 'bodies': moving_bodies(motion)}


def settings_schema() -> dict:
    defaults = rules.to_dict(rules.from_dict({}))
    return {key: {'type': rules.json_type(kind), 'choices': rules.choices(kind), 'default': defaults[key]}
            for key, kind in rules.schema().items()}


def settings_check(values: dict, region: str = '') -> dict:
    """The plan query of ``remesh.settings.set``: the refusals, and whether a confirmation is needed."""
    _check_region(region)
    current = rules.stored(_model().shared(), region)
    s = rules.from_dict(values, current)
    problems = rules.problems(s)
    confirm = rules.delete_needs_confirm(current.archive_mode, s.archive_mode)
    return {'problems': problems, 'refusal': rules.refusal(problems) if problems else '',
            'confirm_required': confirm, 'question': rules.DELETE_CONFIRM_TEXT if confirm else ''}


def settings_set(values: dict, region: str = '', confirm: bool = False) -> dict:
    _check_region(region)
    model = _model()
    current = rules.stored(model.shared(), region)
    if 'archive_mode' in values and rules.delete_needs_confirm(current.archive_mode, values['archive_mode']) \
            and not confirm:
        raise ConfirmRequired(rules.DELETE_CONFIRM_TEXT, operation='remesh.settings.set',
                              plan_op='remesh.settings.check')
    with model.editing() as dm:
        s = rules.apply_values(dm, region, values)
    return {'region': region, 'values': rules.to_dict(s)}


def presets_list() -> list:
    return rules.presets()


def presets_apply(key: str, region: str = '') -> dict:
    """Set the four values of preset ``key`` (the other settings stay)."""
    return settings_set(rules.preset_values(key), region)


def presets_match(values: dict) -> dict:
    return {'preset': rules.preset_match(values)}


def zones_preview(region: str = '', values=None):
    _check_region(region)
    return analysis.preview_zones(_model().shared(), region, values)


def mesh_scale(region: str = ''):
    _check_region(region)
    return analysis.mesh_scale(region)


def eligibility(region: str = '', values=None):
    _check_region(region)
    return analysis.eligibility(_model().shared(), region, values)


def operations() -> list:
    preset = Param('key', 'string', choices=rules.preset_keys(), description='preset key')
    return [
        Operation('remesh.settings.get', FAMILY, settings_get, (_REGION,), result='object', errors=('not_found', 'no_case', 'validation_failed'),
                  description='the remesh settings of a region as a plain dict, the preset they match, and '
                  'whether Local window remesh is offered (single-region cases only)',
                  source='base.dynamic_mesh.remesh_settings'),
        Operation('remesh.settings.schema', FAMILY, settings_schema, (), errors=('validation_failed',), result='object', needs_case=False,
                  description='every key of the plain dict: type, choices, recommended default'),
        Operation('remesh.settings.check', FAMILY, settings_check, (_VALUES, _REGION), result='object',
                  errors=('validation_failed', 'not_found', 'no_case'),
                  description='plan of remesh.settings.set: the refusal sentences and whether choosing '
                  'the archive mode delete needs confirm=true'),
        Operation('remesh.settings.set', FAMILY, settings_set,
                  (_VALUES, _REGION, Param('confirm', 'boolean', required=False, default=False,
                                           description='needed when the archive mode becomes delete')),
                  result='object', errors=('validation_failed', 'not_found', 'confirm_required', 'persistence_failed', 'no_case'),
                  reads=True, writes=True, transaction='command', plan_op='remesh.settings.check',
                  description='set remesh settings of a region (values not given stay); refused as a whole '
                  'when a value is refused', source='view.setup.dynamic_mesh.remesh_panel.RemeshPanel.apply'),
        Operation('remesh.presets.list', FAMILY, presets_list, (), errors=('validation_failed',), result='array', needs_case=False,
                  description='the quick-start presets and the four values each sets'),
        Operation('remesh.presets.apply', FAMILY, presets_apply, (preset, _REGION), result='object',
                  errors=('validation_failed', 'not_found', 'persistence_failed', 'no_case'), writes=True,
                  transaction='command', description='set the four values of a preset'),
        Operation('remesh.presets.match', FAMILY, presets_match, (_VALUES,), errors=('validation_failed',), result='object', needs_case=False,
                  description="the preset whose four values equal these ('' = Custom)"),
        Operation('remesh.zones.preview', FAMILY, zones_preview, (_REGION, _VALUES_OPT), result='object',
                  errors=('precondition_failed', 'execution_failed', 'not_found', 'no_case', 'validation_failed'), writes=True,
                  long_running=True, transaction='layer',
                  description='build the remesh zones, write them into the polyMesh and refresh the mesh '
                  "view's cell zones; result: files written, zone counts, cap, warnings",
                  source='services.dynamic_mesh.remesh.case_zones.preview_zones'),
        Operation('remesh.mesh_scale.info', FAMILY, mesh_scale, (_REGION,), result='object',
                  errors=('not_found', 'no_case', 'validation_failed'), long_running=True,
                  description='cell count and cell sizes of the case mesh (null when there is no polyMesh)',
                  source='services.dynamic_mesh.remesh.mesh_scale.mesh_scale_info'),
        Operation('remesh.eligibility.evaluate', FAMILY, eligibility, (_REGION, _VALUES_OPT), result='object',
                  errors=('not_found', 'no_case', 'validation_failed'), long_running=True,
                  description='generator, provenance status, remeshability and the rule list of the case mesh',
                  source='services.dynamic_mesh.remesh.eligibility_provider.RealEligibilityProvider'),
    ]

# Control names: the Advanced rows are ``remeshAdv<Attr>Spin`` / ``remeshAdv<Attr>Check``
# (base/dynamic_mesh/remesh_advanced.py); each is carried by ``values`` as
# ``advanced.<attr>``, e.g. remeshAdvInteriorLevelHeadroomSpin is
# ``advanced.interior_level_headroom``.
