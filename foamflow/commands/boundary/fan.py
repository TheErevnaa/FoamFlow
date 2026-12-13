# -*- coding: utf-8 -*-
"""The fan dialog of ``boundary.fields`` (fan_dialog.py): a fan patch and its
coupled partner.

* ``coupled_boundary``: the partner (paired both ways, old partners released,
  a partner of another type retyped: ``cyclic.pair_plan``);
* ``reverse_direction``: written on the fan and on the partner;
* ``jump_specification`` (``fanCurve`` | ``constantJump``) and
  ``pressure_jump``: two optional leaves, kept as a pair on each side -- set
  together when the side has them, added together only when the
  specification is not ``fanCurve`` (``Fan.applyCoupleConditionToDB``); an
  empty jump is ``0``;
* ``fan_curve``: rows ``[Q (m3/s), P (Pa)]`` of a newly edited curve, put in
  the project's file DB under a new name that ``fanCurveName`` takes. Null
  keeps the stored curve. The edited curve is put once, under the fan's new
  name, and the partner's ``fanCurveName`` takes the same name (FF-0332, was
  three puts: defect D-S2-9; ``steps`` at the module tail);
* read only: ``fan_curve_stored`` (the stored curve's rows, null when none or
  unreadable) and ``zone_average_direction`` (measured on the mesh; null
  without one).

``check`` holds the dialog's refusals, in its order: "Select Coupled
Boundary", then "Edit Fan Curve" (a fan curve specification with no curve
edited and none stored). The curve editor's own refusal (first column
strictly ascending, no empty cell) is the command's ``not_ascending``.
A pressure jump the store refuses names the leaf as the store does.
"""
from __future__ import annotations

from typing import Optional

from . import _bsteps
from .coupled import PARTNER, missing_partner, partners
from .fields import Field, Table

NS = 'https://foamflow.org'
SPECS = ('fanCurve', 'constantJump')
ZERO = '00000000-0000-0000-0000-000000000000'
CURVE_REFUSAL = ('Table values must conform to the rules below:<br/>'
                 '  - The values in the first column must be in ascending order.<br/>'
                 '  - Empty cells are not allowed within the data range.')


def curve_step(bcid, rows) -> dict:
    """The curve put in the project's file DB, its new name in ``fanCurveName``
    (``TableDataForFileDB.applyToDB``)."""
    return {'op': 'fan_curve', 'xpath': '', 'bcid': str(bcid), 'rows': [list(r) for r in rows],
            'label': 'fan_curve'}


def _side(db, bcid, reverse: bool, spec: str, jump: str, curve) -> list:
    from foamflow.coredb.boundary_db import BoundaryDB
    xpath = BoundaryDB.getXPath(str(bcid))
    steps = [_bsteps.setNoted(xpath + '/fan/reverseDirection', 'true' if reverse else 'false',
                              'reverse_direction', None)]
    if db.exists(xpath + '/fan/jumpSpecification'):
        steps += [_bsteps.setNoted(xpath + '/fan/jumpSpecification', spec, 'jump_specification', None),
                  _bsteps.setNoted(xpath + '/fan/pressureJump', jump, 'pressure_jump', None)]
    elif spec != 'fanCurve':
        steps += [_bsteps.add(xpath + '/fan', f'<jumpSpecification xmlns="{NS}">{spec}</jumpSpecification>',
                              'jump_specification'),
                  _bsteps.add(xpath + '/fan', f'<pressureJump xmlns="{NS}">{jump}</pressureJump>',
                              'pressure_jump')]
    if curve is not None:
        steps.append(curve_step(bcid, curve))
    return steps


def steps(db, bcid, couple, reverse: bool, spec: str, jump: str, curve=None) -> list:
    """The fan's values on the fan, then on the partner (``FanPatch.applyToDB``
    order: the fan's curve put twice, the partner's once)."""
    spec = spec or 'fanCurve'
    jump = str(jump or '0')
    out = _side(db, bcid, reverse, spec, jump, curve)
    if curve is not None:
        out.append(curve_step(bcid, curve))
    out += _side(db, couple, reverse, spec, jump, curve)
    return out


def plan(db, bcid, couple, reverse: bool, spec: str, jump: str, curve=None) -> dict:
    """``{'steps', 'partner_type_changed', 'touched'}``: the pair, then the fan's
    values, then the configuration count; ``touched``: the boundaries whose
    cached row the window reloads."""
    from foamflow.coredb.boundary_db import BoundaryDB
    from .cyclic import pair_plan
    bcid, couple = str(bcid), str(couple)
    touched = [bcid, couple] + [c for c in (db.getValue(BoundaryDB.getXPath(b) + '/coupledBoundary')
                                            for b in (bcid, couple)) if c not in ('0', bcid, couple)]
    pair = pair_plan(db, bcid, couple, 'fan')
    return {'steps': pair['steps'] + steps(db, bcid, couple, reverse, spec, jump, curve) + [_bsteps.validate()],
            'partner_type_changed': pair['partner_type_changed'], 'touched': list(dict.fromkeys(touched))}


def curve_refusal(rows) -> Optional[str]:
    """The curve editor's refusal (PiecewiseLinearDialog.accept), else None."""
    if not rows:
        return CURVE_REFUSAL
    last = None
    for row in rows:
        if len(row) != 2:
            return CURVE_REFUSAL
        try:
            q = float(row[0])
            float(row[1])
        except (TypeError, ValueError):
            return CURVE_REFUSAL
        if last is not None and q <= last:
            return CURVE_REFUSAL
        last = q
    return None


def check(values, env=None) -> Optional[tuple]:
    """The dialog's refusals, in its order."""
    refused = missing_partner(values)
    if refused:
        return refused
    curve = values.get('fan_curve')
    if curve is not None:
        msg = curve_refusal(curve)
        if msg:
            return 'fan_curve', 'schema_refused', msg, {'reason': 'not_ascending'}
    stored = str(values.get('fan_curve_name') or ZERO)
    if (values.get('jump_specification') or 'fanCurve') != 'constantJump' and curve is None and stored == ZERO:
        return 'fan_curve', 'missing', 'Edit Fan Curve'
    return None


# ----------------------------------------------------------------- reading
def stored_curve(name) -> Optional[list]:
    """The stored curve's rows (the project's file DB), None when none or unreadable."""
    if not name or str(name) == ZERO:
        return None
    try:
        from uuid import UUID
        from foamflow.coredb.project import Project
        from foamflow_core.natural_name_uuid import uuidToNnstr
        df = Project.instance().fileDB().getDataFrame(uuidToNnstr(UUID(str(name))))
        return None if df is None else [[float(v) for v in r] for r in df.values.tolist()]
    except Exception:                                         # noqa: BLE001 - shown as none
        return None


def zone_direction(bcid, couple) -> Optional[list]:
    """The zone-average direction the dialog shows (measured on the mesh), None without one."""
    if not couple:
        return None
    try:
        from foamflow.services.boundary.boundary_service import BoundaryService
        return [float(v) for v in BoundaryService.getZoneAverageDirectionForFan(str(bcid), str(couple))]
    except Exception:                                         # noqa: BLE001 - no mesh loaded: shown empty
        return None


def _read(db, ctx) -> dict:
    x = ctx['xpath']
    couple = db.getValue(x + '/coupledBoundary')
    couple = None if couple in (None, '', '0') else int(couple)
    spec = (db.getValue(x + '/fan/jumpSpecification') or 'fanCurve') if db.exists(x + '/fan/jumpSpecification') \
        else 'fanCurve'
    name = db.getValue(x + '/fanCurveName')
    return {'coupled_boundary': couple, 'reverse_direction': db.getBool(x + '/fan/reverseDirection'),
            'jump_specification': spec,
            'pressure_jump': db.getValue(x + '/fan/pressureJump') if db.exists(x + '/fan/pressureJump') else '0',
            'fan_curve': None, 'fan_curve_name': name, 'fan_curve_stored': stored_curve(name),
            'zone_average_direction': zone_direction(ctx['bcid'], couple)}


def _write(db, ctx, values, labels, env) -> list:
    p = plan(db, ctx['bcid'], values['coupled_boundary'], bool(values.get('reverse_direction')),
             values.get('jump_specification'), values.get('pressure_jump'), values.get('fan_curve'))
    env['notes']['partner_type_changed'] = p['partner_type_changed']
    return p['steps']


def _choices(db, ctx) -> dict:
    return {'coupled_boundary': partners(db, ctx['bcid'])}


TABLES = [
    Table(key='fan', types=('fan',), what='the fan', check=check, read=_read, choices=_choices, write=_write,
          notes=('partner_type_changed',),
          fields=(PARTNER,
                  Field('reverse_direction', '/fan/reverseDirection', 'bool', 'Reverse Fan Direction', leaf=False,
                        description='written on the fan and on the partner'),
                  Field('jump_specification', '/fan/jumpSpecification', 'choice', 'Jump Specification',
                        choices=SPECS, optional='fanCurve', leaf=False,
                        description='fanCurve: the rise follows the fan curve; constantJump: one pressure jump'),
                  Field('pressure_jump', '/fan/pressureJump', 'number', 'Pressure Jump (Pa)', optional='0',
                        leaf=False, description='shown with constantJump; empty is 0; kept with the '
                                                'specification as a pair on each side (written whenever the '
                                                'side holds the pair)'),
                  Field('fan_curve', '', 'table', 'Fan Curve', leaf=False,
                        description='rows [Q (m3/s), P (Pa)], first column strictly ascending: a newly edited '
                                    'curve (null keeps the stored one)'),
                  Field('fan_curve_name', '/fanCurveName', 'text', 'Fan Curve Name', leaf=False, read_only=True,
                        description="the stored curve's name in the project's file DB"),
                  Field('fan_curve_stored', '', 'table', 'Fan Curve (stored)', leaf=False, read_only=True,
                        description="the stored curve's rows, null when none"),
                  Field('zone_average_direction', '', 'vector', 'Zone Average Direction', leaf=False,
                        read_only=True, description='measured on the mesh (null without one)')))]


__all__ = ['SPECS', 'ZERO', 'CURVE_REFUSAL', 'curve_step', 'steps', 'plan', 'curve_refusal', 'check',
           'stored_curve', 'zone_direction', 'TABLES']


# ------------------------------------------------------- FF-0332 (module tail)
# One put per save: the edited curve is put once, under the fan's new name,
# and the partner's ``fanCurveName`` takes the same name (the fan_curve step's
# ``also``). Installed at the tail so no cited line moves (FF-H712).
def _steps_one_put(db, bcid, couple, reverse: bool, spec: str, jump: str, curve=None) -> list:
    """The fan's values on the fan, then on the partner; an edited curve put once
    (on the fan) and named by both."""
    spec = spec or 'fanCurve'
    jump = str(jump or '0')
    out = _side(db, bcid, reverse, spec, jump, None)
    if curve is not None:
        out.append(dict(curve_step(bcid, curve), also=[str(couple)]))
    out += _side(db, couple, reverse, spec, jump, None)
    return out


_steps_one_put.__wrapped__ = steps
steps = _steps_one_put
