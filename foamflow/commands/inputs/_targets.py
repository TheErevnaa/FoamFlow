# -*- coding: utf-8 -*-
"""Where an input group lives: a ``target`` parameter, a plain dict.

* ``{'kind': 'boundary', 'bcid': 3}`` -- one boundary condition;
* ``{'kind': 'initial_values', 'region': ''}`` -- a region's initial values;
* ``{'kind': 'section', 'region': '', 'section': 's1'}`` -- one
  initialisation section.
"""
from __future__ import annotations

from ..errors import FieldError, NotFound, ValidationFailed

KINDS = ('boundary', 'initial_values', 'section')

TARGET_DESCRIPTION = ('{"kind": "boundary", "bcid": int} | {"kind": "initial_values", "region": str} '
                      '| {"kind": "section", "region": str, "section": str}')


def _refuse(message):
    raise ValidationFailed(errors=[FieldError('target', 'wrong_type', message)])


def resolve(db, target: dict, kinds=KINDS) -> dict:
    """``{'kind', 'xpath', 'region'}`` for ``target``; ``validation_failed``
    for a malformed target, ``not_found`` when it does not exist."""
    from foamflow.coredb.boundary_db import BoundaryDB
    from foamflow.coredb.initialization_db import InitializationDB
    from foamflow.coredb.region_db import RegionDB
    kind = target.get('kind')
    if kind not in kinds:
        raise ValidationFailed(errors=[FieldError('target', 'not_a_choice',
                                                  f'target kind {kind!r} is not one of {list(kinds)}')])
    if kind == 'boundary':
        bcid = target.get('bcid')
        if isinstance(bcid, bool) or not isinstance(bcid, int):
            _refuse('a boundary target needs an integer bcid')
        xpath = BoundaryDB.getXPath(bcid)
        if not db.exists(xpath):
            raise NotFound(f'no boundary {bcid}', field='target')
        return {'kind': kind, 'xpath': xpath, 'region': BoundaryDB.getBoundaryRegion(bcid), 'bcid': bcid}
    region = target.get('region')
    if not isinstance(region, str):
        _refuse(f'a {kind} target needs a region name')
    if not db.exists(RegionDB.getXPath(region)):
        raise NotFound(f'no region {region!r}', field='target')
    if kind == 'initial_values':
        return {'kind': kind, 'xpath': InitializationDB.getXPath(region) + '/initialValues', 'region': region}
    section = target.get('section')
    if not isinstance(section, str):
        _refuse('a section target needs a section name')
    xpath = InitializationDB.getSectionXPath(region, section)
    if not db.exists(xpath):
        raise NotFound(f'no section {section!r} in region {region!r}', field='target')
    return {'kind': kind, 'xpath': xpath, 'region': region}


__all__ = ['KINDS', 'TARGET_DESCRIPTION', 'resolve']
