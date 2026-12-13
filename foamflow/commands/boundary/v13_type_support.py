# -*- coding: utf-8 -*-
"""T9-W2: the OpenFOAM v13 support table (foamflow/openfoam/v13_support.py, kind
``boundary_type``) read by the boundary-type operation.

One decider: ``boundary.type.offered`` / ``boundary.type.set`` (commands/boundary/type_ops.py)
ask :func:`refusal` for each type; the type picker shows the operation's answer
(view/setup/boundary_conditions/boundary_type_picker.py reads ``type_ops.offered_types``), and the
save rule ``U-V13-BOUNDARY-TYPE`` (registered here into commands/save_rules.py) refuses the save that
leaves a stored boundary on a (type, module) pair the table refuses: the module of a region
changes with the model settings, after the type was chosen.

The module a boundary is judged in is the v13 solver module of its region: ``solid`` for a solid
region, else the module of the case (v13_support.active_module()). An unknown module or a type
the table has no row for is never refused (v13_support.is_supported: unknown = supported).
Rows are named ``foamflow_type:<BoundaryType value>``.

Owner rule (2026-11-23): remeshing and solar load are the owner's own features and never judged
by v13; neither is a boundary type, so nothing here reads them.
"""
from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger(__name__)

KIND = 'boundary_type'
CATEGORY = 'foamflow_type'
RULE_ID = 'U-V13-BOUNDARY-TYPE'


def row_name(bctype: str) -> str:
    return f'{CATEGORY}:{bctype}'


def region_module(rname: str) -> Optional[str]:
    """The v13 solver module that reads the fields of region ``rname`` (None = unknown)."""
    from foamflow.openfoam import v13_support
    try:
        from foamflow.coredb.region_db import RegionDB
        if RegionDB.getRegionProperties(rname).isSolid():
            return 'solid'
    except Exception:                                    # noqa: BLE001 - no region data: the case module
        logger.debug('region kind probe failed for %r', rname, exc_info=True)
    return v13_support.active_module()


def refusal(bctype: str, rname: str = '', module: Optional[str] = None) -> str:
    """The table's reason (with its v13 citation) why ``bctype`` is not accepted in the module of
    region ``rname``; '' when the table accepts it (or does not know it)."""
    from foamflow.openfoam import v13_support
    if module is None:
        module = region_module(rname)
    return v13_support.refusal_reason(KIND, module, row_name(bctype))


def filter_offered(types, rname: str = '') -> tuple:
    """``types`` without the ones the table refuses in the module of region ``rname`` (order kept)."""
    module = region_module(rname)
    return tuple(t for t in types if not refusal(t, rname, module))


def stored_refusals(db=None) -> list:
    """One message per stored boundary whose (type, module) pair the table refuses."""
    if db is None:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
    out = []
    for rname in db.getRegions():
        module = region_module(rname)
        for _bcid, bcname, bctype in db.getBoundaryConditions(rname):
            why = refusal(bctype, rname, module)
            if why:
                where = f'{rname}:{bcname}' if rname else bcname
                out.append(f'Boundary "{where}": the {bctype} type is not accepted by the OpenFOAM 13 solver '
                           f'module {module}: {why}. Change the boundary type, or the model settings that '
                           f'select this module.')
    return out


# The operations whose save can leave a stored boundary on a refused pair: the type change itself,
# and the model settings that choose the solver module of a region (commands/... op ids).
OWNER_OPS = ('boundary.type.set', 'general.settings.set', 'models.energy.save', 'models.multiphase.save',
             'models.dpm.save', 'models.film.save', 'models.structural.save',
             'boundary.copy',       # FF-0859: a copy gives each target the source's type
             'fields.set')          # FF-0860: its free_stream_offered field changes a boundary's type


def save_rule_messages(db=None) -> list:
    """The save rule's messages: the generation refusals' text (services/setup_api/rules.py
    ``_v13_boundary_type_refusals``), so the save and generation say the same."""
    from foamflow.services.setup_api import rules as setup_rules
    if db is None:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
    return [r['message'] for r in setup_rules._v13_boundary_type_refusals(db)]


def _register() -> None:
    from foamflow.commands import save_rules
    if RULE_ID in {r.id for r in save_rules.rules()}:
        return
    save_rules.register(save_rules.SaveRule(
        RULE_ID, OWNER_OPS, save_rule_messages,
        source='foamflow/services/setup_api/rules.py:_v13_boundary_type_refusals',
        register_ids=('T9-W2',)))


_register()

__all__ = ['KIND', 'CATEGORY', 'RULE_ID', 'OWNER_OPS', 'row_name', 'region_module', 'refusal', 'filter_offered',
           'stored_refusals']
