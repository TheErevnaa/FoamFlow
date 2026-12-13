# -*- coding: utf-8 -*-
"""Group ``coded_velocity`` of ``boundary.fields``: the coded (expression)
velocity profile of a velocity inlet
(view/setup/boundary_conditions/expression_boundary_widget.py, embedded and
saved by velocity_inlet_dialog.py; the Mapped dialog is the same dialog).

The widget is offered for a Cartesian component velocity with the Coded
profile; saving it makes the inlet's velocity exactly that (the coded branch
of ``InletVelocity.applyToDB``): specification ``component``, coordinate
system ``cartesian``, profile ``coded``, then the four ``coded`` leaves.

* ``coded_type`` -- ``codedFixedValue`` (a patch-field expression) or
  ``uniformCoded`` (a uniform coded function);
* ``name`` -- the redistributable name, stored stripped; required;
* ``code_include`` -- optional include lines; ``code`` -- the C++ body,
  required.

The widget's refusals (``check``) keep its texts.
"""
from __future__ import annotations

from typing import Optional

from . import _bsteps
from .fields import Field, Table

CODED_TYPES = ('codedFixedValue', 'uniformCoded')
NO_NAME = 'Coded boundary requires a unique name.'
NO_CODE = 'Coded boundary requires a code body.'
LEAVES = (('coded_type', 'type'), ('name', 'name'), ('code_include', 'codeInclude'), ('code', 'code'))


def check(values: dict, env=None, texts=(NO_NAME, NO_CODE)) -> Optional[tuple]:
    """The widget's ``validate``: a name and a code body are required."""
    if not str(values.get('name') or '').strip():
        return 'name', 'missing', texts[0]
    if not str(values.get('code') or '').strip():
        return 'code', 'missing', texts[1]
    return None


def steps(xpath: str, values: dict) -> list:
    """The coded velocity of the boundary at ``xpath`` (no notes: the dataclass wrote none)."""
    v = xpath + '/velocityInlet/velocity'
    out = [_bsteps.setNoted(v + '/specification', 'component', 'specification', None),
           _bsteps.setNoted(v + '/coordinateSystem', 'cartesian', 'coordinate_system', None),
           _bsteps.setNoted(v + '/component/profile', 'coded', 'profile', None)]
    for name, leaf in LEAVES:
        text = str(values.get(name) or '')
        out.append(_bsteps.setNoted(f'{v}/component/coded/{leaf}', text.strip() if name == 'name' else text,
                                    name, None))
    return out


def read(db, ctx) -> dict:
    base = ctx['xpath'] + '/velocityInlet/velocity/component/coded/'
    return {name: db.getValue(base + leaf) for name, leaf in LEAVES}


def write(db, ctx, values, labels, env) -> list:
    return steps(ctx['xpath'], values)


TABLES = [Table(
    key='coded_velocity', group='coded_velocity', types=('velocityInlet', 'mapped'),
    what='the coded velocity profile', check=check, read=read, write=write,
    fields=(Field('coded_type', '/velocityInlet/velocity/component/coded/type', 'choice', 'Code Type',
                  choices=CODED_TYPES),
            Field('name', '/velocityInlet/velocity/component/coded/name', 'text', 'Name',
                  description='unique redistributable name, e.g. swirl'),
            Field('code_include', '/velocityInlet/velocity/component/coded/codeInclude', 'text', 'Code Include'),
            Field('code', '/velocityInlet/velocity/component/coded/code', 'text', 'Code',
                  description='the C++ body')))]


__all__ = ['CODED_TYPES', 'check', 'steps', 'read', 'write', 'TABLES']
