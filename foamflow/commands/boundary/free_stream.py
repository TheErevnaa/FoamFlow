# -*- coding: utf-8 -*-
"""Table ``freeStream`` of ``boundary.fields`` (free_stream_dialog.py): the
flow direction (``direct``: a vector; ``AoA_AoS``: drag and lift directions
and the two angles), the speed and pressure, the supersonic free-stream
switch (``thermalExtras/freestreamSupersonic``) and the MRF frame (offered
when the region has an MRF cell zone).

The dialog's checks in its order: the direction components ("Flow
Direction - <reason>", ...), the angles in [-180, 180], a zero flow direction
or parallel drag / lift directions, then the speed and the pressure. Its
turbulence, temperature and species groups are ``boundary.turbulence``,
``boundary.fields`` group ``temperature`` and ``inputs.species``.

The window saves in two transactions, as before: the free stream (with the
groups its batch writer holds) and the configuration count, then the
supersonic switch and the MRF frame. The command writes all in one.
"""
from __future__ import annotations

from typing import Optional

from . import _bsteps, thermal_extras
from .fields import Field, Table

NS = 'https://foamflow.org'
DIRECT, AOA = 'direct', 'AoA_AoS'
METHODS = (DIRECT, AOA)
LABELS = {'flow': 'Flow Direction', 'drag': 'Drag Direction', 'lift': 'Lift Direction',
          'angle_of_attack': 'Angle of Attack', 'angle_of_sideslip': 'Angle of Sideslip', 'speed': 'Speed',
          'pressure': 'Pressure'}
ZERO = 'The flow direction is the zero vector; give a non-zero flow direction.'
PARALLEL = 'The drag and lift directions are zero or parallel; the angle of attack needs two independent directions.'
_VECTORS = (('flow', 'flowDirection'), ('drag', 'dragDirection'), ('lift', 'liftDirection'))


def _pfloat(text, label, low=None, high=None):
    from ._params import pfloat as PFloat       # FF-0285: the one $name resolver
    if low is None:
        return PFloat('' if text is None else str(text), label)
    return PFloat('' if text is None else str(text), label, low, high)


def direction_values(method: str, texts: dict, labels: Optional[dict] = None) -> dict:
    """The direction values to store ({field: text}), checked as the dialog
    checks them; ValueError with the dialog's text."""
    from foamflow_core.math import directionsAreParallel
    labels = {**LABELS, **(labels or {})}
    out = {'specification_method': method}
    vectors = {}
    for key, _tag in _VECTORS:
        if (key == 'flow') != (method == DIRECT):
            continue
        vec = [_pfloat(texts.get(f'{key}_direction_{a}'), labels[key]) for a in 'xyz']
        vectors[key] = [float(v) for v in vec]
        out.update({f'{key}_direction_{a}': str(v) for a, v in zip('xyz', vec)})
    if method != DIRECT:
        for name in ('angle_of_attack', 'angle_of_sideslip'):
            out[name] = str(_pfloat(texts.get(name), labels[name], -180, 180))
    if method == DIRECT:
        if not any(vectors['flow']):
            raise ValueError(ZERO)
    elif directionsAreParallel(vectors['drag'], vectors['lift']):
        raise ValueError(PARALLEL)
    return out


def state_values(texts: dict, labels: Optional[dict] = None) -> dict:
    """The speed and pressure to store, checked as the dialog checks them."""
    labels = {**LABELS, **(labels or {})}
    return {name: str(_pfloat(texts.get(name), labels[name])) for name in ('speed', 'pressure')}


def _vector_xml(tag, values, key) -> str:
    from xml.sax.saxutils import escape
    return (f'<{tag} xmlns="{NS}">' + ''.join(f'<{a}>{escape(values[f"{key}_direction_{a}"])}</{a}>' for a in 'xyz')
            + f'</{tag}>')


def steps(bxpath: str, values: dict, writer=None) -> list:
    """The free stream (``FreeStream.applyToDB``): the method, its direction
    (vectors replaced whole), the speed and pressure; then ``writer`` (the
    dialog's batch writer holding its groups) and the configuration count."""
    fs = bxpath + '/freeStream'
    fd = fs + '/flowDirection'
    method = values['specification_method']
    out = [_bsteps.setNoted(fd + '/specificationMethod', method, 'specification_method', None)]
    for key, tag in _VECTORS:
        if (key == 'flow') == (method == DIRECT):
            out.append(_bsteps.place(f'{fd}/{tag}', _vector_xml(tag, values, key), f'{key}_direction'))
    if method == AOA:
        out += [_bsteps.setNoted(fd + '/angleOfAttack', values['angle_of_attack'], 'angle_of_attack', None),
                _bsteps.setNoted(fd + '/angleOfSideslip', values['angle_of_sideslip'], 'angle_of_sideslip', None)]
    out += [_bsteps.setNoted(fs + '/speed', values['speed'], 'speed', None),
            _bsteps.setNoted(fs + '/pressure', values['pressure'], 'pressure', None)]
    if writer is not None:
        out.append(_bsteps.writer(writer))
    return out + [_bsteps.validate()]


def mrf_steps(db, bxpath: str, on: bool, zone) -> list:
    """The MRF frame leaves: an existing leaf is set, a missing one added only when on."""
    fs = bxpath + '/freeStream'
    out = []
    for leaf, value in (('mrfFrame', 'true' if on else 'false'), ('mrfZone', (zone or '') if on else '')):
        if db.exists(f'{fs}/{leaf}'):
            out.append(_bsteps.setNoted(f'{fs}/{leaf}', value, leaf, None))
        elif on:
            out.append(_bsteps.add(fs, f'<{leaf} xmlns="{NS}">{value}</{leaf}>', leaf))
    return out


def extras_steps(db, bxpath: str, supersonic: bool, mrf_on: bool, mrf_zone) -> list:
    """The second transaction: the supersonic switch, then the MRF frame."""
    return (thermal_extras.steps(db, bxpath, {'freestreamSupersonic': 'true' if supersonic else 'false'})
            + mrf_steps(db, bxpath, mrf_on, mrf_zone))


def mrf_zones(db, bcid) -> list:
    from foamflow.coredb.boundary_db import BoundaryDB
    from foamflow.openfoam.v13.wall_bc_availability import mrfZoneNames
    return mrfZoneNames(BoundaryDB.getBoundaryRegion(str(bcid)), db)


# ------------------------------------------- AB1.C2-FIX2 F1: the Euler velocity phase (owner decision 1)
# v13 freestreamPressure reads one velocity by name (default "U", freestreamPressureFvPatchScalarField.C:41);
# multiphaseEuler has only U.<phase> (MovingPhaseModel.C:129), so the boundary picks the phase whose velocity the
# pressure blend follows; empty = the continuous phase. The volume fraction at the patch is the boundary's
# volumeFractions (inputs.volume_fractions, group volume_fractions), written inletOutlet by alpha.py.
VELOCITY_PHASE_WHEN = 'the region is a multiphaseEuler region'


def _region_of(db, ctx) -> str:
    from foamflow.coredb.boundary_db import BoundaryDB
    return ctx.get('region') or BoundaryDB.getBoundaryRegion(str(ctx['bcid']))


def _euler_region(db, ctx) -> bool:
    from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
    try:
        return bool(is_multiphase_euler(rname=_region_of(db, ctx)))
    except Exception:                                    # noqa: BLE001 - no solver for this region yet: not Euler
        return False


def velocity_phases(db, ctx) -> list:
    from foamflow.openfoam.v13.euler_bc_policy import free_stream_velocity_phases
    return free_stream_velocity_phases(_region_of(db, ctx), db)


def stored_velocity_phase(db, bxpath: str) -> str:
    from foamflow.openfoam.v13.euler_bc_policy import FREE_STREAM_VELOCITY_PHASE
    leaf = bxpath + FREE_STREAM_VELOCITY_PHASE
    return (db.getValue(leaf) or '') if db.exists(leaf) else ''


def _velocity_phase_offered(values, env) -> bool:
    return bool(env and _euler_region(env['db'], env['ctx']))


def velocity_phase_refusal(values, env):
    """``(field, code, message)`` for a chosen phase that is not a moving phase of the region, else None."""
    if not _velocity_phase_offered(values, env):
        return None
    from foamflow.openfoam.v13.euler_bc_policy import free_stream_velocity_phase
    try:
        free_stream_velocity_phase(_region_of(env['db'], env['ctx']), (values or {}).get('velocity_phase') or '')
    except ValueError as e:
        return 'velocity_phase', 'not_a_choice', str(e)
    return None


def velocity_phase_steps(db, bxpath: str, mid, mrf_added: bool = False) -> list:
    """The velocity phase leaf: an existing leaf is set, a missing one added (empty is stored as empty).
    ``mrf_added``: the same call's MRF steps add the missing MRF leaves already."""
    from foamflow.openfoam.v13.euler_bc_policy import FREE_STREAM_VELOCITY_PHASE
    leaf = bxpath + FREE_STREAM_VELOCITY_PHASE
    value = str(mid or '')
    if db.exists(leaf):
        return [_bsteps.setNoted(leaf, value, 'velocity_phase', None)]
    if not value:
        return []
    fs = bxpath + '/freeStream'
    # the schema's sequence is ... mrfFrame, mrfZone, velocityPhase: the optional MRF leaves go in first (their
    # defaults, as the read takes a missing leaf) so a later MRF save sets them instead of adding after this one
    out = [_bsteps.add(fs, f'<{name} xmlns="{NS}">{default}</{name}>', name)
           for name, default in (('mrfFrame', 'false'), ('mrfZone', ''))
           if not mrf_added and not db.exists(f'{fs}/{name}')]
    return out + [_bsteps.add(fs, f'<velocityPhase xmlns="{NS}">{value}</velocityPhase>', 'velocity_phase')]


# ----------------------------------------------------------------- the table
_DIR_FIELDS = tuple(f'{k}_direction_{a}' for k, _t in _VECTORS for a in 'xyz')


def _read(db, ctx):
    bx = ctx['xpath']
    fs, fd = bx + '/freeStream', bx + '/freeStream/flowDirection'
    out = {'specification_method': db.getValue(fd + '/specificationMethod')}
    for key, tag in _VECTORS:
        for a in 'xyz':
            out[f'{key}_direction_{a}'] = db.getValue(f'{fd}/{tag}/{a}')
    out.update({'angle_of_attack': db.getValue(fd + '/angleOfAttack'),
                'angle_of_sideslip': db.getValue(fd + '/angleOfSideslip'),
                'speed': db.getValue(fs + '/speed'), 'pressure': db.getValue(fs + '/pressure')})
    zones = mrf_zones(db, ctx['bcid'])
    on = bool(zones) and db.exists(fs + '/mrfFrame') and db.getValue(fs + '/mrfFrame') == 'true'
    zone = db.getValue(fs + '/mrfZone') if db.exists(fs + '/mrfZone') else ''
    out['mrf_frame'] = on
    out['mrf_zone'] = zone if zone in zones else (zones[0] if zones else None)
    out['freestream_supersonic'] = thermal_extras.read(db, bx, ('freestreamSupersonic',))['freestreamSupersonic']
    out['velocity_phase'] = stored_velocity_phase(db, bx)
    return out


def _check(values, env=None):
    try:
        direction_values(values.get('specification_method'), values)
    except ValueError as e:
        msg = str(e)
        if msg == ZERO:      # a zero direction vector
            return 'specification_method', 'out_of_range', msg, {'reason': 'zero'}
        if msg == PARALLEL:  # the two directions are parallel: a rule joining two vectors
            return 'specification_method', 'cross_field', msg, {'rule': 'parallel',
                                                                  'fields': [f'{k}_direction_{a}' for k in ('drag', 'lift') for a in 'xyz']}
        code = 'out_of_range' if ' is ' in msg and ' than ' in msg else 'not_a_number'
        return _field_of(msg, values), code, msg
    try:
        state_values(values)
    except ValueError as e:
        return ('speed' if str(e).startswith(LABELS['speed']) else 'pressure'), 'not_a_number', str(e)
    return velocity_phase_refusal(values, env)


def _field_of(msg, values) -> str:
    for name, label in LABELS.items():
        if msg.startswith(label):
            if name in ('flow', 'drag', 'lift'):
                return f'{name}_direction_x'
            return name
    return 'specification_method'


def _mrf_offered(values, env):
    return bool(env and mrf_zones(env['db'], env['ctx']['bcid']))


def _write(db, ctx, values, labels, env):
    stored = {**direction_values(values['specification_method'], values), **state_values(values)}
    on = bool(values.get('mrf_frame')) and _mrf_offered(values, env)
    return (steps(ctx['xpath'], stored)
            + extras_steps(db, ctx['xpath'], bool(values.get('freestream_supersonic')), on, values.get('mrf_zone'))
            + (velocity_phase_steps(db, ctx['xpath'], values.get('velocity_phase'), mrf_added=on)
               if _velocity_phase_offered(values, env) else []))


def _is(method):
    return lambda values, env=None: values.get('specification_method') == method


def _choices(db, ctx):
    out = {'mrf_zone': mrf_zones(db, ctx['bcid'])}
    if _euler_region(db, ctx):
        out['velocity_phase'] = [''] + velocity_phases(db, ctx)
    return out


def _tables():
    def num(name, label, when=None, text='', desc='a number or a $ parameter'):
        return Field(name, '', 'number', label, leaf=False, when=when, when_text=text, description=desc)
    fields = (Field('specification_method', '/freeStream/flowDirection/specificationMethod', 'choice',
                    'Flow Direction Specification Method', choices=METHODS, leaf=False),)
    for key, _tag in _VECTORS:
        method = DIRECT if key == 'flow' else AOA
        fields += tuple(num(f'{key}_direction_{a}', f'{LABELS[key]} {a.upper()}', _is(method),
                            f'specification_method is {method}') for a in 'xyz')
    fields += (num('angle_of_attack', 'Angle of Attack', _is(AOA), f'specification_method is {AOA}',
                   'degrees in [-180, 180]'),
               num('angle_of_sideslip', 'Angle of Sideslip', _is(AOA), f'specification_method is {AOA}',
                   'degrees in [-180, 180]'),
               num('speed', 'Speed', desc='a number or a $ parameter (m/s)'),
               num('pressure', 'Pressure', desc='a number or a $ parameter (Pa)'),
               Field('freestream_supersonic', '', 'bool', 'Free-stream pressure supersonic switch', leaf=False),
               Field('mrf_frame', '', 'bool', 'Free stream fixed in the rotating MRF frame', leaf=False,
                     when=_mrf_offered, when_text='the region has an MRF cell zone'),
               Field('mrf_zone', '', 'choice', 'MRF Cell Zone', leaf=False, when=_mrf_offered,
                     when_text='the region has an MRF cell zone',
                     description='written while mrf_frame is true'),
               Field('velocity_phase', '', 'choice', 'Free-stream Velocity Phase', leaf=False, optional='',
                     when=_velocity_phase_offered, when_text=VELOCITY_PHASE_WHEN,
                     description='the material id of the phase whose velocity the free-stream pressure follows '
                                 '(U U.<phase>); empty: the continuous phase'))
    return [Table(key='freeStream', types=('freeStream',), what='the free stream', fields=fields, read=_read,
                  check=_check, write=_write, choices=_choices)]


TABLES = _tables()


__all__ = ['DIRECT', 'AOA', 'METHODS', 'LABELS', 'ZERO', 'PARALLEL', 'direction_values', 'state_values', 'steps',
           'mrf_steps', 'extras_steps', 'mrf_zones', 'TABLES', 'VELOCITY_PHASE_WHEN', 'velocity_phases',
           'stored_velocity_phase', 'velocity_phase_refusal', 'velocity_phase_steps']
