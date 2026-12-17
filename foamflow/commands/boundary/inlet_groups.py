# -*- coding: utf-8 -*-
"""Two groups of ``boundary.fields`` the inlet dialogs embed (velocity inlet,
Mapped, flow-rate inlet).

* ``inlet_pressure`` (inlet_pressure_widget.py) -- ``pressure_treatment``:
  ``fieldDefault``, ``fluxConsistent``, ``zeroGradient``, and
  ``waveTransmissive`` only where v13 can run it (``waveTransmissiveBlocker``;
  the widget removes the item otherwise). The optional leaf is created
  carrying its value, else set.
* ``phase_inlets`` (phase_inlet_widget.py; offered on multiphaseEuler) --
  ``velocities`` {material id: [x, y, z]} of a velocity inlet (or the Mapped
  dialog), ``flow_rates`` {material id: text} of a flow-rate inlet, one row
  per phase (the primary material then the secondary ones). The widget's
  refusals and texts (``values_of``, ``flow_rate_refusal``); ``steps`` is
  ``euler_phase_inlets.write_rows``.
"""
from __future__ import annotations

from typing import Optional

from . import _bsteps
from .fields import Field, Table

NS = 'https://foamflow.org'
TREATMENTS = ('fieldDefault', 'fluxConsistent', 'zeroGradient', 'waveTransmissive')
RELATIVE = {'velocityInlet': '/velocityInlet', 'mapped': '/velocityInlet', 'flowRateInlet': '/flowRateInlet'}
NOT_ENTERING = ('The volume fraction of {0} at this inlet is 0, so it does not enter: its flow rate must be 0.')


# ----------------------------------------------------------------- inlet pressure
def pressure_steps(db, bxpath: str, relative: str, value) -> list:
    """The widget's ``appendToWriter``: the treatment (empty: fieldDefault)."""
    value = value or 'fieldDefault'
    path = bxpath + relative + '/pressureTreatment'
    if not db.exists(path):
        return [_bsteps.add(bxpath + relative, f'<pressureTreatment xmlns="{NS}">{value}</pressureTreatment>',
                            'pressure_treatment')]
    return [_bsteps.setNoted(path, value, 'pressure_treatment', None)]


def offered_treatments(db=None) -> list:
    from foamflow.openfoam.v13.bc_admissibility import waveTransmissiveBlocker
    return [t for t in TREATMENTS if t != 'waveTransmissive' or not waveTransmissiveBlocker(db)]


def _p_read(db, ctx):
    path = ctx['xpath'] + RELATIVE[ctx['type']] + '/pressureTreatment'
    value = (db.getValue(path) if db.exists(path) else '') or 'fieldDefault'
    return {'pressure_treatment': value if value in offered_treatments(db) else 'fieldDefault'}


def _p_write(db, ctx, values, labels, env):
    return pressure_steps(db, ctx['xpath'], RELATIVE[ctx['type']], values.get('pressure_treatment'))


def _p_choices(db, ctx):
    return {'pressure_treatment': offered_treatments(db)}


# ----------------------------------------------------------------- per-phase inlets
def phases(db, rname) -> list:
    """[(material id, name)]: the primary material, then the secondary ones."""
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB
    mids = [str(RegionDB.getMaterial(rname))] + [str(m) for m in RegionDB.getSecondaryMaterials(rname)]
    return [(m, MaterialDB.getName(m)) for m in mids]


def values_of(velocity: bool, texts: dict, names: dict, labels: Optional[dict] = None) -> dict:
    """The widget's ``_values``: {mid: [x, y, z] floats} (velocity, each
    component a PFloat named "Inlet velocity of <name>") or {mid: text}
    (flow rate, "Flow rate of <name>"); ValueError with PFloat's text."""
    from ._params import pfloat as PFloat       # FF-0285: the one $name resolver
    labels = {'velocity': 'Inlet velocity of {0}', 'flow_rate': 'Flow rate of {0}', **(labels or {})}
    out = {}
    for mid, text in texts.items():
        if velocity:
            label = labels['velocity'].format(names[mid])
            out[mid] = [float(PFloat('' if c is None else str(c), label)) for c in text]
        else:
            out[mid] = str(PFloat('' if text is None else str(text), labels['flow_rate'].format(names[mid])))
    return out


def flow_rate_refusal(values: dict, fractions: dict, primary, names: dict, text: str = NOT_ENTERING):
    """A phase that does not enter (fraction 0) with a non-zero rate."""
    from foamflow.openfoam.v13.euler_phase_inlets import EPS
    for mid, rate in values.items():
        fraction = (1.0 - sum(v for k, v in fractions.items() if k != mid)) if mid == primary \
            else fractions.get(mid, 0.0)
        if fraction <= EPS and float(rate) != 0.0:
            return mid, 'cross_field', text.format(names[mid]), {'rule': 'fraction_rate', 'fields': [mid]}
    return None


def steps(db, bxpath: str, relative: str, rows: dict) -> list:
    """``euler_phase_inlets.write_rows``: the block created when missing, each
    row added, completed or set."""
    from foamflow.openfoam.v13.euler_phase_inlets import VELOCITY_INLET, row_xpath
    parent = bxpath + relative
    out = []
    if not db.exists(parent + '/phaseInlets'):
        out.append(_bsteps.add(parent, f'<phaseInlets xmlns="{NS}"/>', 'phase_inlets'))
    for mid, value in rows.items():
        row = row_xpath(bxpath, relative, mid)
        if relative == VELOCITY_INLET:
            x, y, z = (str(float(c)) for c in value)
            vec = f'<velocity xmlns="{NS}"><x>{x}</x><y>{y}</y><z>{z}</z></velocity>'
            if not db.exists(row):
                out.append(_bsteps.add(parent + '/phaseInlets', f'<phaseInlet xmlns="{NS}"><material>{mid}</material>'
                                       f'<velocity><x>{x}</x><y>{y}</y><z>{z}</z></velocity></phaseInlet>',
                                       'velocities'))
            elif not db.exists(row + '/velocity'):
                out.append(_bsteps.add(row, vec, 'velocities'))
            else:
                out += [_bsteps.setNoted(f'{row}/velocity/{a}', c, 'velocities', None)
                        for a, c in zip('xyz', (x, y, z))]
        else:
            text = str(value)
            if not db.exists(row):
                out.append(_bsteps.add(parent + '/phaseInlets', f'<phaseInlet xmlns="{NS}"><material>{mid}</material>'
                                       f'<flowRate>{text}</flowRate></phaseInlet>', 'flow_rates'))
            elif not db.exists(row + '/flowRate'):
                out.append(_bsteps.add(row, f'<flowRate xmlns="{NS}">{text}</flowRate>', 'flow_rates'))
            else:
                out.append(_bsteps.setNoted(row + '/flowRate', text, 'flow_rates', None))
    return out


def _euler(db, ctx):
    from foamflow.coredb.models_db import ModelsDB
    return None if ModelsDB.anyEulerEulerRegion(db) else 'the per-phase inlet values apply only on multiphaseEuler'


def _velocity(values, env=None):
    return bool(env) and RELATIVE[env['ctx']['type']] == '/velocityInlet'


def _flow(values, env=None):
    return bool(env) and RELATIVE[env['ctx']['type']] == '/flowRateInlet'


def _ph_read(db, ctx):
    from foamflow.openfoam.v13 import euler_phase_inlets as epi
    mids = [m for m, _n in phases(db, ctx['region'])]
    if RELATIVE[ctx['type']] == epi.VELOCITY_INLET:
        return {'velocities': {m: epi.stored_velocity(db, ctx['xpath'], m) for m in mids}, 'flow_rates': None}
    return {'velocities': None, 'flow_rates': {m: epi.stored_flow_rate(db, ctx['xpath'], m) for m in mids}}


def _ph_check(values, env=None):
    db, ctx = env['db'], env['ctx']
    names = dict(phases(db, ctx['region']))
    velocity = RELATIVE[ctx['type']] == '/velocityInlet'
    given = values.get('velocities' if velocity else 'flow_rates') or {}
    for mid in given:
        if mid not in names:
            return 'velocities' if velocity else 'flow_rates', 'not_a_choice', f'no phase {mid!r} here'
    try:
        got = values_of(velocity, {m: v for m, v in given.items() if v is not None}, names)
    except ValueError as e:
        return ('velocities' if velocity else 'flow_rates'), 'not_a_number', str(e)
    if not velocity:
        from foamflow.openfoam.v13.euler_phase_inlets import inlet_fraction
        primary = phases(db, ctx['region'])[0][0]
        fractions = {m: inlet_fraction(db, ctx['xpath'], m, False) for m in names if m != primary}
        refused = flow_rate_refusal(got, fractions, primary, names)
        if refused:
            return 'flow_rates', refused[1], refused[2]
    return None


def _ph_write(db, ctx, values, labels, env):
    velocity = RELATIVE[ctx['type']] == '/velocityInlet'
    names = dict(phases(db, ctx['region']))
    given = values.get('velocities' if velocity else 'flow_rates') or {}
    rows = values_of(velocity, {m: v for m, v in given.items() if v is not None}, names)
    return steps(db, ctx['xpath'], RELATIVE[ctx['type']], rows)


TABLES = [
    Table(key='inlet_pressure', group='inlet_pressure', types=tuple(RELATIVE), what='the inlet pressure treatment',
          read=_p_read, write=_p_write, choices=_p_choices,
          fields=(Field('pressure_treatment', '', 'choice', 'Pressure Treatment', leaf=False,
                        description='waveTransmissive only where v13 can run it'),)),
    Table(key='phase_inlets', group='phase_inlets', types=tuple(RELATIVE), what='the per-phase inlet values',
          offered=_euler, read=_ph_read, check=_ph_check, write=_ph_write,
          fields=(Field('velocities', '', 'vector_map', 'Inlet Velocity per Phase', leaf=False, when=_velocity,
                        when_text='the boundary is a velocity inlet (or Mapped)',
                        description='{material id: [x, y, z]} (m/s), one row per phase given'),
                  Field('flow_rates', '', 'map', 'Flow Rate per Phase', leaf=False, when=_flow,
                        when_text='the boundary is a flow-rate inlet',
                        description='{material id: number or its text}; a phase whose inlet fraction is 0 '
                                    'takes 0'))),
]


__all__ = ['TREATMENTS', 'RELATIVE', 'NOT_ENTERING', 'pressure_steps', 'offered_treatments', 'phases', 'values_of',
           'flow_rate_refusal', 'steps', 'TABLES']


# ------------------------------------------------------- FF-1119l (R11.18 g1, owner YES 2026-12-16; module tail)
# The waveTransmissive gamma of the inlet treatment, Automatic (Cp/Cv of the gas) or typed (> 1), in group
# inlet_pressure: fields wave_gamma_automatic / wave_gamma, leaves waveGammaAutomatic / waveGamma beside
# pressureTreatment (v13/wave_gamma.py). Appended at the tail so the lines cited above stay where they are.
import dataclasses as _dc  # noqa: E402

_pressure_steps_before_gamma = pressure_steps


def pressure_steps(db, bxpath: str, relative: str, value, gamma_automatic=True, gamma='') -> list:  # noqa: F811
    """The treatment (empty: fieldDefault), then the gamma leaves (ValueError on a typed value <= 1)."""
    from foamflow.openfoam.v13 import wave_gamma
    gamma_steps = wave_gamma.steps(db, bxpath + relative, gamma_automatic is not False, gamma,
                                   'wave_gamma_automatic', 'wave_gamma')
    return _pressure_steps_before_gamma(db, bxpath, relative, value) + gamma_steps


def _p_read_gamma(db, ctx):
    from foamflow.openfoam.v13 import wave_gamma
    automatic, typed = wave_gamma.stored(db, ctx['xpath'] + RELATIVE[ctx['type']])
    return {**_p_read(db, ctx), 'wave_gamma_automatic': automatic, 'wave_gamma': typed}


def _p_check(values, env=None):
    from foamflow.openfoam.v13 import wave_gamma
    try:
        wave_gamma.typed_text(values.get('wave_gamma'), values.get('wave_gamma_automatic', True) is not False)
    except ValueError as e:
        msg = str(e)
        return 'wave_gamma', ('not_a_number' if 'a number is needed' in msg else 'out_of_range'), msg
    return None


def _p_write_gamma(db, ctx, values, labels, env):
    return pressure_steps(db, ctx['xpath'], RELATIVE[ctx['type']], values.get('pressure_treatment'),
                          values.get('wave_gamma_automatic', True), values.get('wave_gamma') or '')


_GAMMA_FIELDS = (
    Field('wave_gamma_automatic', '', 'bool', 'gamma Automatic', leaf=False,
          description='true (default): the waveTransmissive gamma is Cp/Cv of the region gas; '
                      'false: wave_gamma is written'),
    Field('wave_gamma', '', 'text', 'Ratio of specific heats gamma (Cp/Cv)', leaf=False,
          description='a number > 1, written when wave_gamma_automatic is false (FF-1119l)'))
TABLES = [_dc.replace(t, read=_p_read_gamma, check=_p_check, write=_p_write_gamma,
                      fields=tuple(t.fields) + _GAMMA_FIELDS) if t.key == 'inlet_pressure' else t for t in TABLES]
