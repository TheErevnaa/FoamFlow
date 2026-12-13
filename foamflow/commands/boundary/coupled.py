# -*- coding: utf-8 -*-
"""The coupled type dialogs of ``boundary.fields``: porous jump
(porous_jump_dialog.py) and interface (interface_dialog.py). Both pair the
boundary with a partner first (``cyclic.pair_plan``: both links, old
partners released, a partner of another type retyped), then write their
values on the boundary and on the partner, in one transaction.

* porousJump: ``darcy``, ``inertial``, ``thickness`` (the store checks the
  numbers, the dialog's labels name them), the same on the partner.
* interface: ``mode`` (internal interface, rotational periodic, translational
  periodic; region interface only with more than one region), the rotation
  axis origin and direction (rotational), the translation vector
  (translational; the partner takes it negated), ``move_update`` and
  ``rotational_copies`` (two optional leaves: added together only when one
  is not its default; the copies are 0..3600, 0 unless rotational).

``check`` holds each dialog's own refusals; ``refusal`` texts are the
dialog's. The number leaves are refused by the store with the dialog's
label (``CoreDB.setValue`` note).
"""
from __future__ import annotations

from typing import Optional

from . import _bsteps
from .fields import Field, Table

NS = 'https://foamflow.org'
PJ_LABELS = {'darcy': 'Darcy Coefficient', 'inertial': 'Inertial Coefficient',
             'thickness': 'Porous Media Thickness'}
MODES = ('internalInterface', 'rotationalPeriodic', 'translationalPeriodic', 'regionInterface')
MOVES = ('always', 'detect', 'never')
ROTATION = (('rotation_origin_x', '/rotationAxisOrigin/x', 'Rotation Axis Origin X'),
            ('rotation_origin_y', '/rotationAxisOrigin/y', 'Rotation Axis Origin Y'),
            ('rotation_origin_z', '/rotationAxisOrigin/z', 'Rotation Axis Origin Z'),
            ('rotation_direction_x', '/rotationAxisDirection/x', 'Rotation Axis Direction X'),
            ('rotation_direction_y', '/rotationAxisDirection/y', 'Rotation Axis Direction Y'),
            ('rotation_direction_z', '/rotationAxisDirection/z', 'Rotation Axis Direction Z'))
TRANSLATION = (('translation_x', '/translationVector/x', 'Translation Vector X'),
               ('translation_y', '/translationVector/y', 'Translation Vector Y'),
               ('translation_z', '/translationVector/z', 'Translation Vector Z'))
IF_LABELS = {'mode': 'Interface Mode', 'move_update': 'Move Update', 'rotational_copies': 'Sector Copies',
             **{n: lab for n, _p, lab in ROTATION + TRANSLATION}}


# ----------------------------------------------------------------- the pair
def partners(db, bcid, in_region=True) -> list:
    """The boundary ids the dialog's selector offers (``getBoundarySelectorItemsForCoupling``)."""
    from foamflow.coredb.boundary_db import BoundaryDB
    regions = [BoundaryDB.getBoundaryRegion(str(bcid))] if in_region else db.getRegions()
    return [int(i) for r in regions for i, _n, _t in db.getBoundaryConditions(r) if str(i) != str(bcid)]


def missing_partner(values) -> Optional[tuple]:
    if not values.get('coupled_boundary') or str(values.get('coupled_boundary')) == '0':
        return 'coupled_boundary', 'missing', 'Select Coupled Boundary'
    return None


def _pair(boundary_type):
    def before(db, ctx, values, env):
        from foamflow.coredb.boundary_db import BoundaryDB
        from .cyclic import pair_plan
        couple = str(values['coupled_boundary'])
        p = pair_plan(db, ctx['bcid'], couple, boundary_type)
        env['partner_xpath'] = BoundaryDB.getXPath(couple)
        env['notes']['partner_type_changed'] = p['partner_type_changed']
        return p['steps']
    return before


# ----------------------------------------------------------------- porous jump
def pj_check(values, env=None) -> Optional[tuple]:
    return missing_partner(values)


def _pj_choices(db, ctx) -> dict:
    return {'coupled_boundary': partners(db, ctx['bcid'])}


# ----------------------------------------------------------------- interface
def modes(db=None) -> list:
    """The dialog's modes: region interface only with more than one region."""
    if db is None:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
    return list(MODES if len(db.getRegions()) > 1 else MODES[:3])


def copies_refusal(text, label='Sector Copies') -> Optional[str]:
    """The dialog's refusal of the sector copies (0..3600, whole), else None."""
    from foamflow.coredb.libdb import DBError, ValueException, dbErrorToMessage
    copies = (str(text or '').strip() or '0')
    if not copies.isdigit() or int(copies) > 3600:
        return dbErrorToMessage(ValueException(DBError.INTEGER_ONLY, '', label))
    return None


def _copies(values) -> str:
    if values.get('mode') != 'rotationalPeriodic':
        return '0'
    return str(int(str(values.get('rotational_copies') or '').strip() or '0'))


def if_check(values, env=None, labels=None) -> Optional[tuple]:
    labels = labels or IF_LABELS
    refused = missing_partner(values)
    if refused:
        return refused
    if env and values.get('mode') != 'regionInterface':
        from foamflow.coredb.boundary_db import BoundaryDB
        if (BoundaryDB.getBoundaryRegion(str(values['coupled_boundary']))
                != BoundaryDB.getBoundaryRegion(str(env['ctx']['bcid']))):
            # the dialog clears a partner of another region unless the mode is region interface
            return 'coupled_boundary', 'missing', 'Select Coupled Boundary'
    if values.get('mode') == 'rotationalPeriodic':
        msg = copies_refusal(values.get('rotational_copies'), labels['rotational_copies'])
        if msg:
            return 'rotational_copies', 'not_an_integer', msg
    return None


def _if_side(db, xpath, values, labels, partner: bool) -> list:
    mode = values['mode']
    steps = [_bsteps.setNoted(xpath + '/mode', mode, 'mode', labels['mode'])]
    move, copies = values.get('move_update') or 'always', _copies(values)
    if db.exists(xpath + '/moveUpdate'):
        steps += [_bsteps.setNoted(xpath + '/moveUpdate', move, 'move_update', labels['move_update']),
                  _bsteps.setNoted(xpath + '/rotationalCopies', copies, 'rotational_copies',
                                   labels['rotational_copies'])]
    elif move != 'always' or copies != '0':
        steps += [_bsteps.add(xpath, f'<moveUpdate xmlns="{NS}">{move}</moveUpdate>', 'move_update'),
                  _bsteps.add(xpath, f'<rotationalCopies xmlns="{NS}">{copies}</rotationalCopies>',
                              'rotational_copies')]
    if mode == 'rotationalPeriodic':
        steps += [_bsteps.setNoted(xpath + path, values[name], name, labels[name]) for name, path, _l in ROTATION]
    elif mode == 'translationalPeriodic':
        for name, path, _l in TRANSLATION:
            if partner:     # negated, no label (the boundary's own value was checked first)
                steps.append(_bsteps.setNoted(xpath + path, str(-float(values[name])), name, None))
            else:
                steps.append(_bsteps.setNoted(xpath + path, values[name], name, labels[name]))
    return steps


def if_steps(db, xpath, partner_xpath, values, labels=None) -> list:
    """The interface values on the boundary, then on the partner. A
    translation the store would refuse stops at the boundary's own step."""
    labels = {**IF_LABELS, **(labels or {})}
    steps = _if_side(db, xpath + '/interface', values, labels, False)
    try:
        steps += _if_side(db, partner_xpath + '/interface', values, labels, True)
    except ValueError:      # not a number: the boundary's own step is refused first
        pass
    return steps


def _if_write(db, ctx, values, labels, env) -> list:
    return if_steps(db, ctx['xpath'], env['partner_xpath'], values, labels)


def _if_choices(db, ctx) -> dict:
    shown = modes(db)
    return {'coupled_boundary': partners(db, ctx['bcid'], 'regionInterface' not in shown), 'mode': shown}


def _rotational(values, env=None):
    return values.get('mode') == 'rotationalPeriodic'


def _translational(values, env=None):
    return values.get('mode') == 'translationalPeriodic'


PARTNER = Field('coupled_boundary', '/coupledBoundary', 'boundary', 'Coupled Boundary', leaf=False,
                description='the partner (paired both ways; a partner of another type takes this type)')

TABLES = [
    Table(key='porousJump', types=('porousJump',), what='the porous jump', check=pj_check,
          choices=_pj_choices, before=_pair('porousJump'), notes=('partner_type_changed',),
          fields=(PARTNER,
                  Field('darcy', '/porousJump/darcyCoefficient', 'number', PJ_LABELS['darcy'], partner=True),
                  Field('inertial', '/porousJump/inertialCoefficient', 'number', PJ_LABELS['inertial'],
                        partner=True),
                  Field('thickness', '/porousJump/porousMediaThickness', 'number', PJ_LABELS['thickness'],
                        partner=True))),
    Table(key='interface', types=('interface',), what='the interface', check=if_check,
          choices=_if_choices, before=_pair('interface'), write=_if_write, notes=('partner_type_changed',),
          fields=(PARTNER,
                  Field('mode', '/interface/mode', 'choice', 'Interface Mode', choices=MODES),
                  *(Field(n, '/interface' + p, 'number', lab, when=_rotational,
                          when_text='mode is rotationalPeriodic') for n, p, lab in ROTATION),
                  *(Field(n, '/interface' + p, 'number', lab, when=_translational,
                          when_text='mode is translationalPeriodic',
                          description='the partner takes the vector negated') for n, p, lab in TRANSLATION),
                  Field('move_update', '/interface/moveUpdate', 'choice', 'Move Update', choices=MOVES,
                        optional='always', description='nonConformalCyclic moveUpdate'),
                  Field('rotational_copies', '/interface/rotationalCopies', 'text', 'Sector Copies',
                        when=_rotational, when_text='mode is rotationalPeriodic', optional='0',
                        description='whole number 0..3600')))]


__all__ = ['PJ_LABELS', 'IF_LABELS', 'MODES', 'MOVES', 'partners', 'missing_partner', 'pj_check', 'modes',
           'copies_refusal', 'if_check', 'if_steps', 'TABLES']


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# The sector copies' refusal names the range it checks (0..3600, whole) instead of "must be a integer":
# '3601' is a whole number, so the old text did not say what was wrong. rotationalCopies is FoamFlow's
# own count of the couples the mesh writer makes (openfoam/polymesh/non_conformal_interface.py
# rotationalCopies), not a v13 entry; 0 counts them from the patch's angular span.
def copies_refusal(text, label='Sector Copies') -> Optional[str]:      # noqa: F811
    copies = (str(text or '').strip() or '0')
    if not copies.isdigit() or int(copies) > 3600:
        return (f"{label}: '{str(text).strip()}' is not a whole number from 0 to 3600; enter a whole number "
                f"from 0 to 3600 (0 counts the copies from the patch's angular span).")
    return None


# ------------------------------------------------------- GW.6 DF-16 (owner yes 2026-12-07; module tail)
# porousBafflePressure reads D, I and length with no default (src/MomentumTransportModels/
# momentumTransportModels/derivedFvPatchFields/porousBafflePressure/porousBafflePressureFvPatchField.C:56, 62,
# 68), so the three start EMPTY (the old 100 / 5 / 0.05 were FoamFlow-invented) and Save refuses a blank one,
# saying what to enter. The only v13 tutorial (incompressibleVoF/damBreakPorousBaffle/system/createBafflesDict:
# 41-43) uses D 10, I 5, length 0.15: shown as placeholders in the dialog only, never stored.
_PJ_C = ('src/MomentumTransportModels/momentumTransportModels/derivedFvPatchFields/porousBafflePressure/'
         'porousBafflePressureFvPatchField.C')
PJ_REQUIRED = (('darcy', 'D', '56', 'the Darcy coefficient D (1/m²), e.g. 10'),
               ('inertial', 'I', '62', 'the inertial coefficient I (1/m), e.g. 5'),
               ('thickness', 'length', '68', 'the porous media thickness (m), e.g. 0.15'))


def pj_blank_refusal(values, labels=None) -> Optional[tuple]:
    """``(field, 'missing', message)`` for the first blank porous-jump coefficient given, else None."""
    from . import v13_values as _v13
    labels = {**PJ_LABELS, **(labels or {})}
    for name, entry, line, enter in PJ_REQUIRED:
        if name in (values or {}) and _v13.blank(values.get(name)):
            return name, 'missing', _v13.required_text(labels[name], entry, f'{_PJ_C}:{line}', enter)
    return None


def pj_check(values, env=None) -> Optional[tuple]:      # noqa: F811
    return missing_partner(values) or pj_blank_refusal(values)


def _gw6_pj_tables():
    import dataclasses
    return [dataclasses.replace(t, check=pj_check) if t.key == 'porousJump' else t for t in TABLES]


TABLES = _gw6_pj_tables()
__all__ = __all__ + ['PJ_REQUIRED', 'pj_blank_refusal']


# ------------------------------------------------------- GW.7 PF-19 (2026-12-11; module tail)
# The shear condition of a Region Interface, in the leaf the thermo-coupled wall uses (wall/velocity/shearCondition):
# v13 multiRegion/CHT/reverseBurner/0/gas/U has `slip` on gas_to_solid. It is this boundary's own (the partner side
# is the solid, or states its own). Other interface modes are cyclic patches and have none.
SLIP = 'slip_interface'


def _region_interface(values, env=None) -> bool:
    return values.get('mode') == 'regionInterface'


def _if_read(db, ctx) -> dict:
    from foamflow.coredb.boundary_db import ShearCondition
    from .fields import _leaf
    out = {f.name: _leaf(db, ctx['xpath'], f) for f in _IF_TABLE.fields if f.path}
    out[SLIP] = db.getValue(ctx['xpath'] + '/wall/velocity/shearCondition') == ShearCondition.SLIP.value
    return out


def _if_write_with_shear(db, ctx, values, labels, env) -> list:
    out = _if_write(db, ctx, values, labels, env)
    if _region_interface(values) and SLIP in values:
        from .thermo_coupled_wall import shear_steps
        out += shear_steps(ctx['xpath'], bool(values[SLIP]))
    return out


def _pf19_table(t):
    import dataclasses
    return dataclasses.replace(t, read=_if_read, write=_if_write_with_shear, fields=t.fields + (
        Field(SLIP, '/wall/velocity/shearCondition', 'bool', 'Slip Interface', leaf=False, when=_region_interface,
              when_text='mode is regionInterface', description='U slip instead of noSlip on this side'),))


_IF_TABLE = next(t for t in TABLES if t.key == 'interface')
TABLES = [_pf19_table(t) if t.key == 'interface' else t for t in TABLES]


# ------------------------------------------------------- GW.7 PF-24 (2026-12-11; module tail)
# The thermal wall function of a Region Interface of a fluid region, in the leaf a wall uses
# (wall/turbulence/thermalWallFunction). Absent = standard, the form of v13's multiRegion cases.
THERMAL = 'thermal_wall_function'
THERMAL_FORMS = ('standard', 'jayatilleke', 'boiling')


def interface_thermal_forms(rname) -> list:
    """The forms the region of the interface has: boiling is in the multiphaseEuler library only."""
    from foamflow.openfoam.boundary_conditions import gbcs_thermal
    return [f for f in THERMAL_FORMS if f != 'boiling' or gbcs_thermal.multiphase_euler(rname)]


def interface_thermal_form(db, xpath) -> str:
    leaf = xpath + '/wall/turbulence/thermalWallFunction'
    stored = db.getValue(leaf) if db.exists(leaf) else ''
    return stored if stored in THERMAL_FORMS else 'standard'


_if_read_before_pf24, _if_write_before_pf24 = _IF_TABLE.read, _if_write_with_shear
_if_choices_before_pf24 = _IF_TABLE.choices


def _if_read_pf24(db, ctx) -> dict:
    return {**_if_read(db, ctx), THERMAL: interface_thermal_form(db, ctx['xpath'])}


def _if_write_pf24(db, ctx, values, labels, env) -> list:
    out = _if_write_before_pf24(db, ctx, values, labels, env)
    if _region_interface(values) and THERMAL in values:
        from .thermo_coupled_wall import optional_choice_steps
        form = values[THERMAL] or 'standard'
        if form != interface_thermal_form(db, ctx['xpath']):
            out += optional_choice_steps(db, ctx['xpath'], '/wall/turbulence/thermalWallFunction', form, THERMAL,
                                         labels.get(THERMAL, 'Thermal Wall Function'))
    return out


def _if_choices_pf24(db, ctx) -> dict:
    return {**_if_choices_before_pf24(db, ctx), THERMAL: interface_thermal_forms(ctx.get('region'))}


def _pf24_table(t):
    import dataclasses
    return dataclasses.replace(t, read=_if_read_pf24, write=_if_write_pf24, choices=_if_choices_pf24,
                               fields=t.fields + (Field(
                                   THERMAL, '/wall/turbulence/thermalWallFunction', 'choice', 'Thermal Wall Function',
                                   choices=THERMAL_FORMS, leaf=False, when=_region_interface,
                                   when_text='mode is regionInterface',
                                   description='the alphat wall function on this side; standard (v13 default form): '
                                               'compressible::alphatWallFunction'),))


TABLES = [_pf24_table(t) if t.key == 'interface' else t for t in TABLES]
