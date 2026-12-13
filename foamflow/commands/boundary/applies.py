# -*- coding: utf-8 -*-
"""The shared "applies when" check of every boundary command.

A boundary command applies when:

1. the boundary exists (else ``not_found``);
2. its physical type is one the command is for (else ``not_applicable``,
   ``details.reason == 'type'``);
3. the block the command writes exists in the boundary's document (else
   ``not_applicable``, reason ``block``: an older project may lack an
   optional block, and the window's dialog would fail to open on it);
4. the model that enables the inputs is on (else ``not_applicable``, reason
   ``model``).

No dialog checked any of these itself: the boundary page opens a dialog only
for the boundary's own type. :func:`require` is the one place the rule lives;
every operation of the boundary families calls it.
"""
from __future__ import annotations

from typing import Callable, Iterable, Optional

from ..errors import FieldError, NotApplicable, NotFound, ValidationFailed

BCID_DESCRIPTION = 'the boundary id (bcid, an integer; the text of one is accepted)'


def bcid_text(bcid) -> str:
    """The bcid as the store's attribute text; ``validation_failed`` for
    anything that is not a whole number."""
    if isinstance(bcid, bool):
        raise ValidationFailed(errors=[FieldError('bcid', 'wrong_type', 'bcid is a whole number')])
    if isinstance(bcid, int):
        return str(bcid)
    if isinstance(bcid, str) and bcid.strip().isdigit():
        return bcid.strip()
    raise ValidationFailed(errors=[FieldError('bcid', 'wrong_type', f'{bcid!r} is not a boundary id')])


def context(db, bcid) -> dict:
    """``{'bcid', 'xpath', 'region', 'name', 'type'}`` of an existing boundary."""
    from foamflow.coredb.boundary_db import BoundaryDB
    bcid = bcid_text(bcid)
    xpath = BoundaryDB.getXPath(bcid)
    if not db.exists(xpath):
        raise NotFound(f'no boundary {bcid}', field='bcid', reason='boundary', bcid=bcid)
    return {'bcid': bcid, 'xpath': xpath, 'region': BoundaryDB.getBoundaryRegion(bcid),
            'name': db.getValue(xpath + '/name'), 'type': db.getValue(xpath + '/physicalType')}


def require(db, bcid, types: Optional[Iterable[str]] = None, block: Optional[str] = None,
            model: Optional[Callable] = None, what: str = 'this command') -> dict:
    """The boundary context when ``what`` applies to boundary ``bcid``.

    ``types``: physical type values (``BoundaryType.value``) it is for, None
    for any; ``block``: a path relative to the boundary that must exist;
    ``model(db, ctx)``: None when the enabling model is on, else the reason.
    """
    ctx = context(db, bcid)
    if types is not None:
        types = tuple(getattr(t, 'value', t) for t in types)
        if ctx['type'] not in types:
            raise NotApplicable(f'{what} does not apply to boundary {ctx["bcid"]} ({ctx["name"]}): '
                                f'its type is {ctx["type"]}', field='bcid', reason='type',
                                bcid=ctx['bcid'], physical_type=ctx['type'], applies_to=list(types))
    if block and not db.exists(ctx['xpath'] + block):
        raise NotApplicable(f'boundary {ctx["bcid"]} ({ctx["name"]}) holds no {block.strip("/")} block',
                            field='bcid', reason='block', bcid=ctx['bcid'], block=block)
    if model is not None:
        reason = model(db, ctx)
        if reason:
            raise NotApplicable(reason, field='bcid', reason='model', bcid=ctx['bcid'])
    return ctx


__all__ = ['BCID_DESCRIPTION', 'bcid_text', 'context', 'require']
