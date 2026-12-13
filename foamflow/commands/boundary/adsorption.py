# -*- coding: utf-8 -*-
"""Group ``adsorption`` of ``boundary.fields``: the wall dialog's "Adsorbing
Wall" group (view/setup/boundary_conditions/adsorption_widget.py; saved in
the host's transaction, wall_dialog.py ``_accept``).

* offered on a single-phase multicomponent region
  (``openfoam.boundary_conditions.adsorption.offered``);
* ``on`` -- the wall adsorbs (the block is present);
* ``property`` -- the driving property (applies when on);
* ``coefficients`` -- ``{specie mid: c}``, one per specie of the region's
  mixture, c >= 0, 0 = not adsorbed (applies when on).

Rules: ``coefficients(texts, names)`` (the widget's numbers: ``PFloat``
under the label ``Adsorption coefficient c of <specie>``), ``check`` (the
widget's refusal of a negative c) and ``steps(db, xpath, on, prop, values)``
(the block removed, then written whole when on: the writer
``openfoam.boundary_conditions.adsorption.write``).
"""
from __future__ import annotations

from typing import Optional

from . import _bsteps
from .fields import Field, Table

NS = 'https://foamflow.org'
LABEL = 'Adsorption coefficient c of {0}'
NEGATIVE = 'An adsorption coefficient c cannot be negative.'


def _writer():
    from foamflow.openfoam.boundary_conditions import adsorption
    return adsorption


def offered(db, ctx) -> Optional[str]:
    return None if _writer().offered(ctx['bcid']) else \
        'an adsorbing wall needs a single-phase region with a species mixture'


def species(bcid) -> dict:
    """``{mid: name}`` of the species of the boundary's region (the widget's rows)."""
    from foamflow.coredb.boundary_db import BoundaryDB
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB
    mixture = RegionDB.getMaterial(BoundaryDB.getBoundaryRegion(str(bcid)))
    return {str(mid): name for mid, name in MaterialDB.getSpecies(mixture).items()}


def coefficients(texts: dict, names: dict, label: str = LABEL) -> dict:
    """``{mid: text}`` as the widget saves them; ValueError (the PFloat message) on a bad number."""
    from ._params import pfloat as PFloat       # FF-0285: the one $name resolver
    return {mid: str(PFloat(text, label.format(names[mid]))) for mid, text in texts.items()}


def check(values: dict, env=None, names: Optional[dict] = None, label: str = LABEL,
          negative: str = NEGATIVE) -> Optional[tuple]:
    if not values.get('on'):
        return None
    names = names if names is not None else species(env['ctx']['bcid'])
    try:
        got = coefficients(values.get('coefficients') or {}, names, label)
    except ValueError as e:
        return 'coefficients', 'not_a_number', str(e)
    if any(float(c) < 0 for c in got.values()):
        return 'coefficients', 'out_of_range', negative
    return None


def steps(db, xpath: str, on: bool, prop: str, values: dict) -> list:
    path = xpath + _writer().ELEMENT
    out = [_bsteps.remove(path)] if db.exists(path) else []
    if on:
        rows = ''.join(f'<specie><mid>{mid}</mid><c>{c}</c></specie>' for mid, c in values.items())
        out.append(_bsteps.add(xpath, f'<adsorption xmlns="{NS}"><property>{prop}</property>{rows}</adsorption>',
                               'adsorption'))
    return out


def read(db, ctx) -> dict:
    w = _writer()
    return {'on': db.exists(ctx['xpath'] + w.ELEMENT), 'property': w.property_of(db, ctx['xpath']),
            'coefficients': {mid: w.coefficient(db, ctx['xpath'], mid) for mid in species(ctx['bcid'])}}


def write(db, ctx, values, labels, env) -> list:
    on = bool(values['on'])
    got = coefficients(values['coefficients'], species(ctx['bcid'])) if on else {}
    return steps(db, ctx['xpath'], on, values['property'], got)


def choices(db, ctx) -> dict:
    return {'property': list(_writer().PROPERTIES), 'coefficients': list(species(ctx['bcid']))}


def _on(values, env=None) -> bool:
    return bool(values.get('on'))


TABLES = [Table(
    key='adsorption', group='adsorption', types=('wall',), what='the adsorbing wall', offered=offered,
    check=check, read=read, write=write, choices=choices,
    fields=(Field('on', '/adsorption', 'bool', 'Adsorbing Wall', description='the wall adsorbs species'),
            Field('property', '/adsorption/property', 'choice', 'Driving Property', when=_on, when_text='on'),
            Field('coefficients', '/adsorption/specie', 'map', 'c', when=_on, when_text='on',
                  description='{specie mid: transfer coefficient c >= 0}; 0: not adsorbed')))]


__all__ = ['offered', 'species', 'coefficients', 'check', 'steps', 'read', 'write', 'choices', 'TABLES']


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# The v13 value rule: v13 reads c with the default 0 and no bound (specieTransferMassFraction C:79),
# so a negative c is no longer refused (was NEGATIVE): it is accepted with a warning naming what it
# does (adsorptionMassFraction C:142 divides by 1/c + k/(D delta)). A non-number is still refused.
from . import v13_values as _v13      # noqa: E402

_ADS_C = ('src/specieTransfer/derivedFvPatchFields/adsorptionMassFraction/'
          'adsorptionMassFractionFvPatchScalarField.C')
_STM_C = ('src/specieTransfer/derivedFvPatchFields/specieTransferMassFraction/'
          'specieTransferMassFractionFvPatchScalarField.C')
_check_before_v13 = check


def check(values: dict, env=None, names: Optional[dict] = None, label: str = LABEL,      # noqa: F811
          negative: str = NEGATIVE) -> Optional[tuple]:
    if not values.get('on'):
        return None
    names = names if names is not None else species(env['ctx']['bcid'])
    try:
        coefficients(values.get('coefficients') or {}, names, label)
    except ValueError as e:
        return 'coefficients', 'not_a_number', str(e)
    return None


check.__wrapped__ = _check_before_v13


def _specie_name(mid) -> str:
    try:
        from foamflow.coredb.material_db import MaterialDB
        return MaterialDB.getName(str(mid)) or str(mid)
    except Exception:      # noqa: BLE001 - a name is only the label of the warning
        return str(mid)


def adsorption_v13_warnings(values: dict, env=None) -> list:
    if not values.get('on'):
        return []
    out = []
    for mid, text in (values.get('coefficients') or {}).items():
        v = _v13.number_of(text)
        if v is not None and v < 0:
            out.append((f'coefficients.{mid}', _v13.warning_text(
                LABEL.format(_specie_name(mid)), f'v13 does not bound c ({_STM_C}:79), so a negative c turns the '
                'adsorption into a source and 1/c + k/(D delta) can pass through zero', f'{_ADS_C}:142')))
    return out


def _v13_tables():
    import dataclasses
    return [dataclasses.replace(t, check=check) if t.key == 'adsorption' else t for t in TABLES]


TABLES = _v13_tables()
_v13.WARNERS['adsorption'] = adsorption_v13_warnings

__all__ = __all__ + ['adsorption_v13_warnings']


# ------------------------------------------------------- RX1-002 (T8-S9; module tail)
# An adsorbing wall with nothing to adsorb makes v13 divide 0/0
# (specieTransferMassFractionFvPatchScalarField.C:217): refused at save with its
# reason and what makes it accepted. The decision is the writer's
# (openfoam.boundary_conditions.adsorption.absent_refusal), which generation
# also reads as its backstop.
_check_before_rx1_002 = check


def check(values: dict, env=None, names: Optional[dict] = None, label: str = LABEL,      # noqa: F811
          negative: str = NEGATIVE) -> Optional[tuple]:
    got = _check_before_rx1_002(values, env, names, label, negative)
    if got or not values.get('on') or not env or env.get('db') is None or not env.get('ctx'):
        return got
    texts = {str(k): v for k, v in (values.get('coefficients') or {}).items()}
    reason = _writer().absent_refusal(env['db'], env['ctx']['xpath'], texts)
    return ('coefficients', 'refused', reason) if reason else None


check.__wrapped__ = _check_before_rx1_002
TABLES = _v13_tables()
