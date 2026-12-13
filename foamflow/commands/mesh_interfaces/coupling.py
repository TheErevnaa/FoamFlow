# -*- coding: utf-8 -*-
"""The Multi-Region Coupling page as commands (sub-stream S5c).

``mesh_interfaces.coupling.get``
    what the page shows: the regions, whether the case has one region (the
    inter-region groups are then hidden), the ownership table, the
    Inter-Region Heat Transfer and Inter-Region Porosity Force groups
    (``models.fvmodels.get`` of each), the Additional v13 fvModels text and the
    baffle workflow of one region.
``mesh_interfaces.coupling.ownership``
    the ownership table (the page's table and its Expand window): one row per
    region with the neighbour regions the two inter-region groups name and the
    fvModels file the region's coupling is written to.
``mesh_interfaces.coupling.save``
    the page's Save in one transaction, in the page's order: the two
    inter-region groups (the plain editor's save, ``apply_rules`` False, as
    the page's FvModelEditor saves them), the Additional v13 fvModels text,
    then the baffle workflow of the region shown. A refusal rolls everything
    back. In a one-region case the inter-region groups are not offered.

The groups use the rules of ``foamflow.commands.models.fvmodel_editors`` and
the baffles those of this family's ``ops`` (no rule is copied here).
"""
from __future__ import annotations

from ..errors import FieldError, NotApplicable, ValidationFailed
from ..operations import Operation, Param

FAMILY = 'mesh_interfaces'
HEAT, POROSITY = 'interRegionHeatTransfer', 'interRegionPorosityForce'
INTER_REGION = (HEAT, POROSITY)
PARAM_OF = {HEAT: 'inter_region_heat', POROSITY: 'inter_region_porosity'}

_VALUES = {'type': 'object', 'additionalProperties': {'type': ['string', 'boolean', 'array', 'null']}}


def _regions(db) -> list:
    return list(db.getRegions())


def single_region(db) -> bool:
    """The page hides the inter-region groups and the ownership table then."""
    return len(_regions(db)) <= 1


def ownership_rows(db) -> list:
    """The ownership table: ``[{region, neighbours, fvmodels_file}]``."""
    try:
        from foamflow.coredb.models_db import ModelsDB
        settings = ModelsDB.getConstantFvModels(db)
    except Exception:
        settings = {}
    neighbours = []
    for key in INTER_REGION:
        neighbour = settings.get(key, {}).get('nbrRegion', '')
        if neighbour and neighbour not in neighbours:
            neighbours.append(neighbour)
    return [{'region': region, 'neighbours': list(neighbours),
             'fvmodels_file': f'constant/{region}/fvModels' if region else 'constant/fvModels'}
            for region in _regions(db)]


def ownership() -> dict:
    from ..transaction import require_case
    db = require_case()
    return {'rows': ownership_rows(db)}


def get(region: str = None) -> dict:
    from ..transaction import require_case
    from ..models import fvmodel_editors as fv
    from . import ops
    db = require_case()
    regions = _regions(db)
    if region is None:
        region = regions[0] if regions else ''
    ops._check_region(region)
    single = len(regions) <= 1
    out = {'regions': regions, 'single_region': single, 'ownership': ownership_rows(db),
           'additional': fv.additional_get(), 'region': region,
           'workflow': ops.baffles_get(region)['workflow']}
    for key in INTER_REGION:
        out[PARAM_OF[key]] = None if single else fv.get(key)
    return out


def save_page(db, groups: dict, additional, region, workflow) -> dict:
    """The page's save on ``db`` (inside the caller's transaction)."""
    from ..models import fvmodel_editors as fv
    from . import ops, rules
    out = {'groups': {}, 'additional': None, 'region': region, 'workflow': None}
    for key in INTER_REGION:
        if key in groups:
            values = groups[key]
            res = fv.save_editor(db, fv.GROUPS[key][1], key, fv._specs(key), values,
                                 title=fv.GROUPS[key][2], apply_rules=False)
            out['groups'][key] = res['written']
    if additional is not None:
        out['additional'] = {'written': fv.save_additional(db, additional)}
    if workflow is not None:
        ops._check_region(region)
        wf = rules.workflow_from_dict(workflow, ops.stored(region))
        ops.write_workflow(db, region, wf)
        out['workflow'] = rules.workflow_to_dict(wf)
    return out


def save(inter_region_heat: dict = None, inter_region_porosity: dict = None, additional: str = None,
         region: str = '', workflow: dict = None) -> dict:
    from foamflow.coredb import coredb
    db = coredb.CoreDB()
    groups = {}
    for key, values in ((HEAT, inter_region_heat), (POROSITY, inter_region_porosity)):
        if values is not None:
            groups[key] = values
    if groups and single_region(db):
        raise NotApplicable('the inter-region groups apply only to a case with more than one region; '
                            'the page hides them', field=PARAM_OF[next(iter(groups))])
    if workflow is not None:
        from . import ops
        ops._check_region(region)
    elif region:
        raise ValidationFailed(errors=[FieldError('region', 'not_applicable',
                                                  'region names the baffle workflow to save; give workflow')])
    return save_page(db, groups, additional, region, workflow)


_SAVE_DESC = ('the Multi-Region Coupling page\'s Save in one transaction, in the page\'s order: the '
              'inter-region groups (a leaf left out keeps the shown value), the Additional v13 fvModels text, '
              'then the baffle workflow of a region; a refusal (the master side of inter-region heat transfer, '
              'a baffle workflow the store refuses) rolls everything back')


def operations() -> list:
    group = ('{enabled: bool, <leaf>: text | bool | [x, y, z]} of the {0} group (leaves of '
             'models.fvmodels.get {1}); null or left out: not saved; refused (not_applicable) in a '
             'one-region case')
    return [
        Operation('mesh_interfaces.coupling.get', FAMILY, get,
                  (Param('region', 'string', required=False, nullable=True,
                         description="the region whose baffle workflow is returned; null: the first region "
                                     "(the page's region selector opens on it)"),),
                  result='object', errors=('not_found', 'no_case', 'validation_failed'),
                  description='{regions, single_region, ownership, inter_region_heat, inter_region_porosity, '
                              'additional, region, workflow}: what the Multi-Region Coupling page shows; the '
                              'two groups are null in a one-region case',
                  source='foamflow/view/setup/multi_region_coupling_page.py MultiRegionCouplingPage.__init__'),
        Operation('mesh_interfaces.coupling.ownership', FAMILY, ownership, (), result='object',
                  errors=('no_case', 'validation_failed'),
                  description='{rows: [{region, neighbours, entries, fvmodels_file, stored}]}: the ownership table of the page '
                              '(and of its Expand window)',
                  source='foamflow/view/setup/multi_region_coupling_page.py MultiRegionCouplingPage._loadOwnership'),
        Operation('mesh_interfaces.coupling.save', FAMILY, save,
                  (Param('inter_region_heat', 'object', required=False, nullable=True, schema=_VALUES,
                         description=group.replace('{0}', 'Inter-Region Heat Transfer').replace('{1}', HEAT)),
                   Param('inter_region_porosity', 'object', required=False, nullable=True, schema=_VALUES,
                         description=group.replace('{0}', 'Inter-Region Porosity Force').replace('{1}',
                                                                                                 POROSITY)),
                   Param('additional', 'string', required=False, nullable=True,
                         description='the Additional v13 fvModels YAML text; null: not saved; an empty text '
                                     'on an absent leaf writes nothing'),
                   Param('region', 'string', required=False, default='',
                         description="the region of the baffle workflow; '' for a single-region case"),
                   Param('workflow', 'object', required=False, nullable=True,
                         description='the baffle workflow (keys of mesh_interfaces.baffles.schema); null: not '
                                     'saved')),
                  result='object',
                  errors=('validation_failed', 'not_found', 'not_applicable', 'no_case', 'persistence_failed'),
                  reads=True, writes=True, transaction='command', description=_SAVE_DESC,
                  source='foamflow/view/setup/multi_region_coupling_page.py MultiRegionCouplingPage.save'),
    ]

# Control names: the coupling page's line edits are the FieldSpec object names of
# commands/models/fvmodel_specs.py -- irhtMaster, irhtHtcL, irhtHtcB (inter-region
# heat transfer: master, heat transfer coefficient) are ``inter_region_heat``
# leaves; irpfOriginX/Y/Z (irpfOriginZ), irpfE1X/Y/Z, irpfE2X/Y/Z (inter-region
# porosity coordinate system) are ``inter_region_porosity`` leaves.


# FF-0413 (2026-11-19): the ownership table per region.  Every row was given one neighbour list
# built from the two stored groups, the region itself included.  The groups are stored once
# (/models/fvModels/interRegionHeatTransfer, .../interRegionPorosityForce) and the case writer
# puts an entry into each owning region's constant/<region>/fvModels
# (openfoam/constant/fv_models_constant.py: _inter_region_side for heat transfer -- the stored
# entry for every region but its neighbour, the mirror for the neighbour when exactly one other
# region exists; porosity for every region but its neighbour).  Each row now lists the
# neighbours its own file names, with the group, and says where the groups are stored.
# Re-bound at the tail: lines 46-60 are register-cited (FF-H712).
STORED_AT = '/models/fvModels'


def _ownership_rows_per_region(db) -> list:
    """The ownership table: ``[{region, neighbours, entries: [{group, neighbour}], fvmodels_file,
    stored}]``; only the enabled groups are written, so only they name a neighbour."""
    try:
        from foamflow.coredb.models_db import ModelsDB
        settings = ModelsDB.getConstantFvModels(db)
    except Exception:
        settings = {}
    regions = _regions(db)
    rows = []
    for region in regions:
        entries = []
        heat = settings.get(HEAT, {})
        nbr = str(heat.get('nbrRegion', '') or '').strip()
        if heat.get('enabled') and nbr:
            if region != nbr:
                entries.append({'group': HEAT, 'neighbour': nbr})
            else:
                owners = [r for r in regions if r != nbr]
                if len(owners) == 1:
                    entries.append({'group': HEAT, 'neighbour': owners[0]})
        porosity = settings.get(POROSITY, {})
        nbr = str(porosity.get('nbrRegion', '') or '').strip()
        if porosity.get('enabled') and nbr and region != nbr:
            entries.append({'group': POROSITY, 'neighbour': nbr})
        neighbours = []
        for e in entries:
            if e['neighbour'] not in neighbours:
                neighbours.append(e['neighbour'])
        rows.append({'region': region, 'neighbours': neighbours, 'entries': entries,
                     'fvmodels_file': f'constant/{region}/fvModels' if region else 'constant/fvModels',
                     'stored': STORED_AT})
    return rows


_ownership_rows_per_region.__wrapped__ = ownership_rows
ownership_rows = _ownership_rows_per_region
