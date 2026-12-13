# -*- coding: utf-8 -*-
"""The Wave dialog of ``boundary.fields`` (wave_dialog.py): the phase
fractions and the user scalars at a wave patch
(foamflow/openfoam/boundary_conditions/wave_inlet_outlet.py).

* ``mode``: waveAlpha (from the wave profile, the tutorials' default) or
  inletOutlet (one value above and one below the wave per phase);
* ``phases_above`` / ``phases_below``: ``{material id: fraction}``, 0..1, for
  the case's phases (multiphase only); the dialog keeps them while waveAlpha
  (rows disabled) and saves them, so the command takes them only with
  inletOutlet and writes the stored ones otherwise;
* ``scalars_above`` / ``scalars_below``: ``{scalar id: value}`` for the
  region's user scalars.

Offered when the patch has a phase or a scalar; the turbulence values are ``boundary.turbulence``'s.
Defaults while nothing is stored: a phase is 0 above and 1 below when it is
the liquid setWaves fills, else 1 above and 0 below; a scalar takes its
stored patch value both sides.

Saving rule ``steps(xpath, mode, phases, scalars)``: the block removed and
added whole (``wave_inlet_outlet.write``). ``check`` holds the dialog's
refusals, in its order: every phase value a number (PFloat, "{name} above
the wave"), then the fractions 0..1, then every scalar a number.
"""
from __future__ import annotations

from typing import Optional

from . import _bsteps
from .fields import Field, Table

NS = 'https://foamflow.org'
MODES = ('waveAlpha', 'inletOutlet')
ABOVE, BELOW = '{0} above the wave', '{0} below the wave'
RANGE = 'A phase fraction must be between 0 and 1.'


# ----------------------------------------------------------------- the case
def phases(rname) -> list:
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.region_db import RegionDB
    if not RegionDB.isMultiphaseRegion(rname):  # MRMP: the boundary's own region
        return []
    return [str(RegionDB.getMaterial(rname))] + [str(m) for m in RegionDB.getSecondaryMaterials(rname)]


def scalars(rname) -> list:
    from foamflow.coredb import coredb
    try:
        return [(str(sid), name) for sid, name in coredb.CoreDB().getUserDefinedScalarsInRegion(rname)]
    except Exception:                                       # noqa: BLE001 - no scalars then (as the dialog)
        return []


def liquid(rname, mid) -> bool:
    """The phase setWaves fills (setWavesAlpha, default alpha.water)."""
    from foamflow.coredb import coredb
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.openfoam.constant.wave_properties import _waveXPath, defaultSetWavesAlpha
    db = coredb.CoreDB()
    wanted = defaultSetWavesAlpha(db, rname)
    xp = _waveXPath(rname) + '/setWavesAlpha'  # MRMP: the region's wave conditions
    if db.exists(xp) and (db.getValue(xp) or '').strip():
        wanted = db.getValue(xp).strip()
    return wanted == 'alpha.' + MaterialDB.getOpenfoamName(mid)


def _rows(rname):
    """(phases [(mid, name)], scalars [(sid, name)]) as the dialog lists them."""
    from foamflow.coredb.material_db import MaterialDB
    return [(m, MaterialDB.getName(m)) for m in phases(rname)], list(scalars(rname))


# ----------------------------------------------------------------- the rules
def numbers(rows: dict, texts_above: dict, texts_below: dict, above=ABOVE, below=BELOW) -> dict:
    """{id: (above, below)} as PFloat texts; ValueError (the dialog's text) on the first bad one."""
    from ._params import pfloat as PFloat       # FF-0285: the one $name resolver
    out = {}
    for key, name in rows.items():
        a = str(PFloat(texts_above.get(key, ''), above.format(name)))
        b = str(PFloat(texts_below.get(key, ''), below.format(name)))
        out[key] = (a, b)
    return out


def values_of(phase_rows: dict, scalar_rows: dict, values: dict, labels=None) -> tuple:
    """(phases, scalars) as saved; ValueError carries the dialog's refusal."""
    labels = labels or {}
    above, below = labels.get('above', ABOVE), labels.get('below', BELOW)
    ph = numbers(phase_rows, values.get('phases_above') or {}, values.get('phases_below') or {}, above, below)
    for a, b in ph.values():
        if not (0 <= float(a) <= 1 and 0 <= float(b) <= 1):
            raise ValueError(labels.get('range', RANGE))
    sc = numbers(scalar_rows, values.get('scalars_above') or {}, values.get('scalars_below') or {}, above, below)
    return ph, sc


def steps(db, xpath, mode, phase_values: dict, scalar_values: dict) -> list:
    """The block written whole (``wave_inlet_outlet.write``)."""
    from foamflow.openfoam.boundary_conditions import wave_inlet_outlet as wio
    rows = [f'<phaseFractionMode>{mode}</phaseFractionMode>']
    rows += [f'<phase><material>{mid}</material><above>{a}</above><below>{b}</below></phase>'
             for mid, (a, b) in phase_values.items()]
    rows += [f'<scalar><scalarID>{sid}</scalarID><above>{a}</above><below>{b}</below></scalar>'
             for sid, (a, b) in scalar_values.items()]
    path = xpath + wio.ELEMENT
    out = [_bsteps.remove(path)] if db.exists(path) else []
    out.append(_bsteps.add(xpath, f'<waveInletOutlet xmlns="{NS}">' + ''.join(rows) + '</waveInletOutlet>',
                           'wave'))
    return out


# ----------------------------------------------------------------- the table
def _case_rows(ctx):
    ph, sc = _rows(ctx['rname'] if 'rname' in ctx else _region(ctx))
    return dict(ph), dict(sc)


def _region(ctx):
    from foamflow.coredb.boundary_db import BoundaryDB
    return BoundaryDB.getBoundaryRegion(str(ctx['bcid']))


def offered(db, ctx) -> Optional[str]:
    rname = _region(ctx)
    if phases(rname) or scalars(rname):
        return None
    return 'the wave patch has neither phases (multiphase model) nor user scalars to set; its turbulence values are boundary.turbulence.set'


def read(db, ctx) -> dict:
    from foamflow.openfoam.boundary_conditions import wave_inlet_outlet as wio
    rname, xpath = _region(ctx), ctx['xpath']
    out = {'mode': wio.phase_mode(db, xpath), 'phases_above': {}, 'phases_below': {},
           'scalars_above': {}, 'scalars_below': {}}
    for mid in phases(rname):
        v = wio.phase_values(db, xpath, mid)
        if v is None:
            v = ('0', '1') if liquid(rname, mid) else ('1', '0')
        out['phases_above'][mid], out['phases_below'][mid] = v
    for sid, _name in scalars(rname):
        v = wio.scalar_values(db, xpath, sid)
        if v is None:
            p = f'{xpath}/userDefinedScalars/scalar[scalarID="{sid}"]/value'
            w = db.getValue(p) if db.exists(p) else '0'
            v = (w, w)
        out['scalars_above'][sid], out['scalars_below'][sid] = v
    return out


def check(values, env=None) -> Optional[tuple]:
    ph, sc = _case_rows(env['ctx'])
    try:
        values_of(ph, sc, values)
    except ValueError as e:
        msg = str(e)
        field = 'phases_above' if msg == RANGE else _field_of(msg, ph, sc)
        return field, ('out_of_range' if msg == RANGE else 'not_a_number'), msg
    return None


def _field_of(msg, ph, sc) -> str:
    for rows, stem in ((ph, 'phases'), (sc, 'scalars')):
        for name in rows.values():
            if msg.startswith(ABOVE.format(name)):
                return stem + '_above'
            if msg.startswith(BELOW.format(name)):
                return stem + '_below'
    return 'phases_above'


def write(db, ctx, values, labels, env) -> list:
    ph, sc = _case_rows(ctx)
    p, s = values_of(ph, sc, values, labels)
    return steps(db, ctx['xpath'], values['mode'], p, s)


def choices(db, ctx) -> dict:
    ph, sc = _case_rows(ctx)
    return {'phases_above': list(ph), 'phases_below': list(ph), 'scalars_above': list(sc),
            'scalars_below': list(sc)}


def _inlet_outlet(values, env=None):
    return values.get('mode') == 'inletOutlet'


TABLES = [Table(
    key='wave', types=('wave',), what='the wave patch', offered=offered, check=check, read=read, write=write,
    choices=choices,
    fields=(Field('mode', '/waveInletOutlet/phaseFractionMode', 'choice', 'Phase Fraction', choices=MODES),
            Field('phases_above', '/waveInletOutlet', 'map', 'above the wave', when=_inlet_outlet,
                  when_text='mode is inletOutlet', description='{material id: phase fraction 0..1}'),
            Field('phases_below', '/waveInletOutlet', 'map', 'below the wave', when=_inlet_outlet,
                  when_text='mode is inletOutlet', description='{material id: phase fraction 0..1}'),
            Field('scalars_above', '/waveInletOutlet', 'map', 'above the wave',
                  description='{user scalar id: value}'),
            Field('scalars_below', '/waveInletOutlet', 'map', 'below the wave',
                  description='{user scalar id: value}')))]


__all__ = ['MODES', 'RANGE', 'phases', 'scalars', 'liquid', 'numbers', 'values_of', 'steps', 'offered', 'read',
           'check', 'write', 'choices', 'TABLES']


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# The v13 value rule: waveInletOutlet reads inletValueAbove / inletValueBelow as Function1s with no
# bound (src/waves/derivedFvPatchFields/waveInletOutlet/waveInletOutletFvPatchField.C:44-63, used
# as given at :137-146), so a phase fraction outside 0..1 runs: it is accepted with a warning
# naming the consequence (was refused, RANGE). A blank or non-number is still refused (numbers).
from . import v13_values as _v13      # noqa: E402

_WIO = 'src/waves/derivedFvPatchFields/waveInletOutlet/waveInletOutletFvPatchField.C'
_values_of_with_range = values_of


def values_of(phase_rows: dict, scalar_rows: dict, values: dict, labels=None) -> tuple:      # noqa: F811
    """(phases, scalars) as saved; ValueError (the dialog's text) on a blank or non-number."""
    labels = labels or {}
    above, below = labels.get('above', ABOVE), labels.get('below', BELOW)
    ph = numbers(phase_rows, values.get('phases_above') or {}, values.get('phases_below') or {}, above, below)
    sc = numbers(scalar_rows, values.get('scalars_above') or {}, values.get('scalars_below') or {}, above, below)
    return ph, sc


values_of.__wrapped__ = _values_of_with_range


def wave_v13_warnings(values: dict, env=None) -> list:
    if values.get('mode') != 'inletOutlet':
        return []
    out = []
    for stem, where in (('phases_above', 'above'), ('phases_below', 'below')):
        for mid, text in (values.get(stem) or {}).items():
            v = _v13.number_of(text)
            if v is not None and not 0 <= v <= 1:
                from foamflow.coredb.material_db import MaterialDB
                try:
                    name = MaterialDB.getName(mid)
                except Exception:                              # noqa: BLE001 - the id then
                    name = str(mid)
                out.append((f'{stem}.{mid}', _v13.warning_text(
                    f'{name} {where} the wave', 'a phase fraction outside 0..1 is not checked; the phase fractions '
                    'then leave 0..1 at the patch and no longer sum to one', f'{_WIO}:44-63')))
    return out


_v13.WARNERS['wave'] = wave_v13_warnings

__all__ = __all__ + ['wave_v13_warnings']
