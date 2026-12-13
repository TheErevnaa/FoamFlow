# -*- coding: utf-8 -*-
"""Group ``wall_heat_transfer`` of ``boundary.fields``: the wall dialog's heat
transfer (view/setup/boundary_conditions/wall_heat_transfer_content.py; saved
in the host's transaction, wall_dialog.py ``_accept``), offered with the
energy model on.

* ``mode`` -- adiabatic, constantTemperature, temperatureDistribution,
  constantHeatFlux, convection, externalCoupled, thermalBaffle1D,
  temperatureProfile, smoluchowskiJump (the last only to a density-based
  solver: smoluchowskiJumpT exists only in the v13 shockFluid solver);
* ``temperature`` -- the wall temperature (constant temperature, the
  Smoluchowski jump's Twall), the co-simulation's seed temperature, the
  thermal baffle's initial temperature: one leaf;
* ``heat_flux``; ``heat_transfer_coefficient``, ``free_stream_temperature``,
  ``external_emissivity`` (0..1), ``wall_layers_on`` / ``wall_layers``
  (convection; layers and a non-zero emissivity exclude each other,
  externalTemperatureFvPatchScalarField.C:200-205);
* ``comms_dir``, ``coupling_file``, ``init_by_external`` (externalCoupled);
* ``baffle_pair`` (another wall of the region; required), ``baffle_role`` and
  the layer's ``baffle_thickness`` .. ``baffle_rho`` (thermalBaffle1D);
* ``profile_origin``, ``profile_direction``, ``profile_rows``
  ``[[distance, T], ...]`` (temperatureProfile);
* ``temperature_distribution`` -- newly edited rows ``[[x, y, z, T], ...]``
  (put in the project's file DB under a new name); read only:
  ``temperature_distribution_name``.

Rules: ``check`` (the content's refusals, in its order), ``build`` (the
content's ``data()``: the WallHeatTransfer of the values),
``heat_transfer_steps`` (the stored block updated with the mode's values and
put back whole, then the document checked) and ``pair_steps`` (a thermal
baffle names its partner and the partner names it back; the partner becomes
a thermal baffle of the other role, and the earlier patch of the pair is the
master: thermalBaffle1DFvPatchScalarField.C:59-72, :165-170).
"""
from __future__ import annotations

from typing import Optional

from . import _bsteps
from . import wall_layers as _layers
from .fields import Field, Table
from .patch_interaction import number_refusal

HT = '/wall/heatTransfer'
MODES = ('adiabatic', 'constantTemperature', 'temperatureDistribution', 'constantHeatFlux', 'convection',
         'externalCoupled', 'thermalBaffle1D', 'temperatureProfile', 'smoluchowskiJump')
BAFFLE = (('thickness', 'Thickness [m]', '0.005'), ('qs', 'Heat Source qs [W/m2]', '0'),
          ('kappa', 'Conductivity kappa [W/m/K]', '1'), ('Cv', 'Heat Capacity Cv [J/kg/K]', '10'),
          ('hf', 'Heat of Formation hf [J/kg]', '0'), ('molWeight', 'Molecular Weight [g/mol]', '20'),
          ('rho', 'Density rho [kg/m3]', '10'))
SMOLUCHOWSKI_UNAVAILABLE = (
    'The Smoluchowski temperature jump (smoluchowskiJumpT) exists only in the OpenFOAM v13 '
    'shockFluid solver; select a density-based compressible solver to use it.')
LAYERS_BLOCK_EMISSIVITY = (
    'OpenFOAM v13 externalTemperature cannot combine an external emissivity with wall layers; '
    'disable the wall layers to set an emissivity.')
LABELS = {'temperature': 'Temperature', 'seed': 'Seed Temperature', 'initial': 'Initial Temperature',
          'heat_flux': 'Heat Flux', 'heat_transfer_coefficient': 'Heat Transfer Coefficient',
          'free_stream_temperature': 'Free Stream Temperature', 'external_emissivity': 'External Emissivity',
          'layer_thickness': 'Wall Layer Thickness', 'layer_conductivity': 'Wall Layer Thermal Conductivity',
          'origin': 'Origin', 'direction': 'Direction',
          'edit_distribution': 'Edit Temperature Distribution.',
          'no_pair': 'Choose the paired wall of the thermal baffle.',
          'zero_direction': 'The profile direction must be non-zero.',
          'no_rows': 'The temperature profile needs at least one row (distance, T).',
          'positive_t': 'Row {0} of the temperature profile: T must be a positive absolute temperature (K).',
          'increasing': 'Row {0} of the temperature profile: the distances must increase strictly.',
          'smoluchowski': SMOLUCHOWSKI_UNAVAILABLE, 'layers_emissivity': LAYERS_BLOCK_EMISSIVITY,
          **{'baffle_' + leaf: label for leaf, label, _d in BAFFLE}}
ZERO = '00000000-0000-0000-0000-000000000000'


def smoluchowski_available() -> bool:
    try:
        from foamflow.openfoam.solver import is_density_based
        return bool(is_density_based())
    except Exception:                                # noqa: BLE001 - the content's own fallback: not offered
        return False


def energy_on(db=None) -> bool:
    from foamflow.coredb.models_db import ModelsDB
    return ModelsDB.isEnergyModelOn() if db is None else ModelsDB.isEnergyModelOn(db)


def _text(v) -> str:
    if isinstance(v, float):
        text = repr(v)
        return text[:-2] if text.endswith('.0') else text
    return '' if v is None else str(v)


def _pfloat(text, label, **kw) -> str:
    from ._params import pfloat as PFloat       # FF-0285: the one $name resolver
    return str(PFloat(_text(text), label, **kw))


def baffle_walls(db, bcid) -> list:
    """The other walls of the boundary's region (the paired-wall choices), in patch order."""
    from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
    return [int(b) for b, _n, t in db.getBoundaryConditions(BoundaryDB.getBoundaryRegion(str(bcid)))
            if int(b) != int(bcid) and t == BoundaryType.WALL.value]


def profile_block(values, labels=None) -> dict:
    """The stored profile block; ValueError naming what OpenFOAM would refuse (the content's ``_profileData``)."""
    labels = {**LABELS, **(labels or {})}
    origin = _pfloat(values.get('profile_origin', '0'), labels['origin'])
    direction = [_pfloat(c, labels['direction']) for c in (values.get('profile_direction') or ['1', '0', '0'])]
    if not any(float(c) for c in direction):
        raise ValueError(labels['zero_direction'])
    rows = [(float(d), float(t)) for d, t in (values.get('profile_rows') or [])]
    if not rows:
        raise ValueError(labels['no_rows'])
    for i, (d, t) in enumerate(rows):
        if t <= 0:
            raise ValueError(labels['positive_t'].format(i + 1))
        if i and d <= rows[i - 1][0]:
            raise ValueError(labels['increasing'].format(i + 1))
    return {'origin': origin, 'direction': ' '.join(direction),
            'values': ' '.join(f'{d:g} {t:g}' for d, t in rows)}


def check(values: dict, env=None, labels=None, available=None) -> Optional[tuple]:
    """The content's ``validate()``: (field, code, message) of the first refusal, else None."""
    labels = {**LABELS, **(labels or {})}
    mode = values.get('mode')

    def num(name, label, **kw):
        msg = number_refusal(_text(values.get(name)), labels[label], **kw)
        return (name, 'out_of_range' if msg and 'Out of Range' in msg else 'not_a_number', msg) if msg else None

    def pf(name, text, label):
        try:
            _pfloat(text, label)
        except ValueError as e:
            return name, 'not_a_number', str(e)
        return None
    if mode == 'smoluchowskiJump' and not (smoluchowski_available() if available is None else available):
        return 'mode', 'not_applicable', labels['smoluchowski']
    # FF-0858: absolute temperatures [K]; v13 stops on a negative one (thermoI.H:210-214, "Negative initial
    # temperature T0")
    if mode in ('constantTemperature', 'smoluchowskiJump'):
        return num('temperature', 'temperature', low=0)
    if mode == 'temperatureDistribution':
        if values.get('temperature_distribution') is None and str(
                values.get('temperature_distribution_name') or ZERO) == ZERO:
            return 'temperature_distribution', 'missing', labels['edit_distribution']
        return None
    if mode == 'constantHeatFlux':
        return num('heat_flux', 'heat_flux')
    if mode == 'convection':
        got = (num('heat_transfer_coefficient', 'heat_transfer_coefficient')
               or num('free_stream_temperature', 'free_stream_temperature', low=0)
               or num('external_emissivity', 'external_emissivity', low=0, high=1))
        if got:
            return got
        if values.get('wall_layers_on'):
            for row in values.get('wall_layers') or []:
                for cell, label in zip(row, ('layer_thickness', 'layer_conductivity')):
                    msg = number_refusal(_text(cell).strip(), labels[label])
                    if msg:
                        return 'wall_layers', 'not_a_number', msg
            try:
                emissive = float(_text(values.get('external_emissivity'))) > 0
            except (TypeError, ValueError):
                emissive = False
            if emissive:
                return 'wall_layers', 'cross_field', labels['layers_emissivity'], {
                    'rule': 'layers_emissivity', 'fields': ['wall_layers', 'external_emissivity']}
        return None
    if mode == 'externalCoupled':
        return pf('temperature', values.get('temperature'), labels['seed'])
    if mode == 'thermalBaffle1D':
        got = pf('temperature', values.get('temperature'), labels['initial'])
        for leaf, _label, _d in BAFFLE:
            got = got or pf('baffle_' + leaf, values.get('baffle_' + leaf), labels['baffle_' + leaf])
        if got:
            return got
        if not values.get('baffle_pair'):
            return 'baffle_pair', 'missing', labels['no_pair']
        return None
    if mode == 'temperatureProfile':
        try:
            profile_block(values, labels)
        except ValueError as e:
            return 'profile_rows', 'schema_refused', str(e)
    return None


def build(values: dict, labels=None):
    """The content's ``data()``: the WallHeatTransfer of ``values`` (ValueError on a bad number)."""
    import pandas as pd
    from foamflow.base.boundary.boundary import TemperatureLayer, TemperatureLayers
    from foamflow.base.boundary.wall import WallHeatTransfer
    from foamflow.coredb.boundary_db import WallHeatTransferMode
    labels = {**LABELS, **(labels or {})}
    mode = WallHeatTransferMode(values['mode'])
    data = WallHeatTransfer(mode=mode)
    if mode in (WallHeatTransferMode.CONSTANT_TEMPERATURE, WallHeatTransferMode.SMOLUCHOWSKI_JUMP):
        data.temperature = _pfloat(values.get('temperature'), labels['temperature'])
    elif mode == WallHeatTransferMode.TEMPERATURE_DISTRIBUTION:
        rows = values.get('temperature_distribution')
        if rows is None and str(values.get('temperature_distribution_name') or ZERO) == ZERO:
            raise ValueError(labels['edit_distribution'])
        if rows is not None:
            data.temperatureDistribution = pd.DataFrame([list(r) for r in rows])
    elif mode == WallHeatTransferMode.CONSTANT_HEAT_FLUX:
        data.heatFlux = _pfloat(values.get('heat_flux'), labels['heat_flux'])
    elif mode == WallHeatTransferMode.CONVECTION:
        data.heatTransferCoefficient = _pfloat(values.get('heat_transfer_coefficient'),
                                               labels['heat_transfer_coefficient'])
        data.freeStreamTemperature = _pfloat(values.get('free_stream_temperature'),
                                             labels['free_stream_temperature'])
        data.externalEmissivity = _pfloat(values.get('external_emissivity'), labels['external_emissivity'],
                                          low=0, high=1)
        on = bool(values.get('wall_layers_on'))
        data.wallLayers = TemperatureLayers(disabled=not on, layers=[
            TemperatureLayer(thickness=_layers._cell(t), thermalConductivity=_layers._cell(k))
            for t, k in (values.get('wall_layers') or [])])
    elif mode == WallHeatTransferMode.EXTERNAL_COUPLED:
        data.commsDir = _text(values.get('comms_dir')).strip() or '${FOAM_CASE}/comms'
        data.couplingFile = _text(values.get('coupling_file')).strip() or 'data'
        data.initByExternal = values.get('init_by_external') or 'true'
        data.temperature = _pfloat(values.get('temperature'), labels['seed'])
    elif mode == WallHeatTransferMode.THERMAL_BAFFLE_1D:
        data.temperature = _pfloat(values.get('temperature'), labels['initial'])
        baffle = {'role': values.get('baffle_role') or 'master'}
        for leaf, _label, _d in BAFFLE:
            baffle[leaf] = _pfloat(values.get('baffle_' + leaf), labels['baffle_' + leaf])
        data._baffle = baffle
        data._bafflePair = values.get('baffle_pair') or 0
    elif mode == WallHeatTransferMode.TEMPERATURE_PROFILE:
        data._profile = profile_block(values, labels)
    return data


def _element_xml(db, bcid, new) -> str:
    """The stored block of ``bcid`` updated with ``new`` (``WallHeatTransfer.update``), as XML."""
    from lxml import etree
    from foamflow.base.boundary.wall import WallHeatTransfer
    from foamflow.coredb.boundary_db import BoundaryDB
    current = WallHeatTransfer.fromElement(db.getElement(BoundaryDB.getXPath(str(bcid)) + HT))
    current.update(new)
    return etree.tostring(current.toElement()).decode()


def heat_transfer_steps(db, bcid, new) -> list:
    """The block put back whole with the mode's values (the other modes' stored values kept), then checked."""
    from foamflow.coredb.boundary_db import BoundaryDB
    return [_bsteps.place(BoundaryDB.getXPath(str(bcid)) + HT, _element_xml(db, bcid, new), 'heat_transfer'),
            _bsteps.validate()]


def pair_steps(db, bcid, new) -> list:
    """FA-RF3-1: a thermal baffle names its partner wall, and the partner names it back
    (circuitBoardCooling/system/fluid/createBafflesDict.baffle1D: two mappedWall patches naming
    each other, both with the thermalBaffle1D temperature)."""
    from foamflow.base.boundary.wall import WallHeatTransfer
    from foamflow.coredb.boundary_db import BoundaryDB, WallHeatTransferMode
    if new.mode != WallHeatTransferMode.THERMAL_BAFFLE_1D:
        # BAF defect 2: a wall leaving the baffle mode leaves its pair, and its partner is released
        return couple_dropped_steps(db, bcid, heat=False)
    pair = int(getattr(new, '_bafflePair', 0) or 0)
    # BAF defect 1: the old partner of this wall, and the new partner's old partner, are released
    released = release_steps(db, bcid, keep=pair) + (release_steps(db, pair, keep=bcid) if pair else [])
    out = released + [_bsteps.setNoted(BoundaryDB.getXPath(str(bcid)) + '/coupledBoundary', str(pair),
                                       'baffle_pair', None)]
    if not pair:
        return out
    baffle = dict(getattr(new, '_baffle', None) or {})
    partner = WallHeatTransfer(mode=WallHeatTransferMode.THERMAL_BAFFLE_1D, temperature=new.temperature)
    partner._baffle = dict(baffle, role='neighbour' if baffle.get('role', 'master') == 'master' else 'master')
    out += heat_transfer_steps(db, pair, partner)
    out.append(_bsteps.setNoted(BoundaryDB.getXPath(str(pair)) + '/coupledBoundary', str(bcid), 'baffle_pair', None))
    # the owner is the lower patch index whichever role it has, and only the owner's solid is read
    order = [int(b) for b, _n, _t in db.getBoundaryConditions(BoundaryDB.getBoundaryRegion(str(bcid)))]
    first = int(bcid) if order.index(int(bcid)) < order.index(pair) else pair
    for b in (int(bcid), pair):
        out.append(_bsteps.setNoted(BoundaryDB.getXPath(str(b)) + HT + '/thermalBaffle1D/role',
                                    'master' if b == first else 'neighbour', 'baffle_role', None))
    return out


# ------------------------------------------------------------- releasing a pair (BAF)
# A thermal baffle pair is two walls naming each other (pair_steps). Re-pairing, leaving the baffle
# mode and a type change used to leave the other wall a baffle naming a wall that no longer named it
# back: a one-way pair the case writer still wrote as mappedWall + thermalBaffle1D. A released wall
# names no partner and goes back to the fresh wall's mode, adiabatic
# (resources/configurations/boundary_condition.xml), through the same block update the dialog makes
# when the user picks adiabatic (WallHeatTransfer.update: the other modes' stored values kept).
_BAFFLE_MODE = 'thermalBaffle1D'


def _couple(db, bcid) -> str:
    from foamflow.coredb.boundary_db import BoundaryDB
    x = BoundaryDB.getXPath(str(bcid)) + '/coupledBoundary'
    return str(db.getValue(x) or '0') if db.exists(x) else '0'


def unpair_steps(db, bcid, heat: bool = True) -> list:
    """The wall ``bcid`` out of its pair: coupledBoundary 0 and, with ``heat``, a thermalBaffle1D
    mode back to adiabatic."""
    from foamflow.base.boundary.wall import WallHeatTransfer
    from foamflow.coredb.boundary_db import BoundaryDB, WallHeatTransferMode
    x = BoundaryDB.getXPath(str(bcid))
    if not db.exists(x):
        return []
    out = []
    if _couple(db, bcid) != '0':
        out.append(_bsteps.setNoted(x + '/coupledBoundary', '0', 'baffle_pair', None))
    if heat and db.exists(x + HT + '/type') and db.getValue(x + HT + '/type') == _BAFFLE_MODE:
        out += heat_transfer_steps(db, bcid, WallHeatTransfer(mode=WallHeatTransferMode.ADIABATIC))
    return out


def release_steps(db, bcid, keep=None) -> list:
    """The partner of ``bcid`` released (``unpair_steps``) when it names ``bcid`` back and is not
    ``keep``: the one function re-pairing, leaving the baffle mode and a type change share."""
    partner = _couple(db, bcid)
    if partner == '0' or (keep and str(int(keep)) == partner) or str(int(partner)) == str(int(bcid)):
        return []
    if _couple(db, partner) != str(int(bcid)):
        return []                                   # the partner is not paired with bcid: not ours to break
    return unpair_steps(db, partner)


def couple_dropped_steps(db, bcid, heat: bool = True) -> list:
    """``bcid`` drops its couple (type change, leaving the baffle mode): its partner released, then
    ``bcid`` itself unpaired (``heat``: a stale baffle mode of its own back to adiabatic too)."""
    return release_steps(db, bcid) + unpair_steps(db, bcid, heat=heat)


def steps(db, bcid, new) -> list:
    return heat_transfer_steps(db, bcid, new) + pair_steps(db, bcid, new)


# ----------------------------------------------------------------- the table
def _read(db, ctx) -> dict:
    x = ctx['xpath'] + HT

    def leaf(rel, default=''):
        return db.getValue(x + rel) if db.exists(x + rel) else default
    layers = _layers.read(db, x + '/wallLayers')
    partner = db.getValue(ctx['xpath'] + '/coupledBoundary') if db.exists(ctx['xpath'] + '/coupledBoundary') else '0'
    pair = int(partner or 0)
    flat = leaf('/temperatureProfile/values').split()
    out = {'mode': leaf('/type'), 'temperature': leaf('/temperature'), 'heat_flux': leaf('/heatFlux'),
           'heat_transfer_coefficient': leaf('/heatTransferCoefficient'),
           'free_stream_temperature': leaf('/freeStreamTemperature'),
           'external_emissivity': leaf('/externalEmissivity'),
           'wall_layers_on': layers['on'], 'wall_layers': layers['rows'],
           'comms_dir': leaf('/externalCoupled/commsDir', '${FOAM_CASE}/comms'),
           'coupling_file': leaf('/externalCoupled/file', 'data'),
           'init_by_external': leaf('/externalCoupled/initByExternal', 'true'),
           'baffle_pair': pair if pair in baffle_walls(db, ctx['bcid']) else None,
           'baffle_role': leaf('/thermalBaffle1D/role', 'master'),
           **{'baffle_' + k: leaf('/thermalBaffle1D/' + k, d) for k, _l, d in BAFFLE},
           'profile_origin': leaf('/temperatureProfile/origin', '0'),
           'profile_direction': [leaf('/temperatureProfile/direction/' + c, d) for c, d in zip('xyz', '100')],
           'profile_rows': [[flat[i], flat[i + 1]] for i in range(0, len(flat) - 1, 2)],
           'temperature_distribution': None,
           'temperature_distribution_name': leaf('/temperatureDistributionName', ZERO)}
    return out


def _offered(db, ctx) -> Optional[str]:
    return None if energy_on(db) else 'the heat transfer of a wall needs the energy model'


def _check(values, env=None):
    return check(values, env)


def _write(db, ctx, values, labels, env) -> list:
    return steps(db, ctx['bcid'], build(values, labels))


def _choices(db, ctx) -> dict:
    modes = [m for m in MODES if m != 'smoluchowskiJump' or smoluchowski_available()]
    return {'mode': modes, 'init_by_external': ['true', 'false'], 'baffle_role': ['master', 'neighbour'],
            'baffle_pair': baffle_walls(db, ctx['bcid'])}


def _mode(*modes):
    def when(values, env=None):
        return values.get('mode') in modes
    return when


def _layers_on(values, env=None):
    return values.get('mode') == 'convection' and bool(values.get('wall_layers_on'))


_CONV = _mode('convection')
_EC = _mode('externalCoupled')
_TB = _mode('thermalBaffle1D')
_TP = _mode('temperatureProfile')

TABLES = [Table(
    key='wallHeatTransfer', group='wall_heat_transfer', types=('wall',), what='the heat transfer of the wall',
    offered=_offered, check=_check, read=_read, write=_write, choices=_choices,
    fields=(Field('mode', HT + '/type', 'choice', 'Heat Transfer', leaf=False, choices=MODES,
                  description='smoluchowskiJump only with a density-based solver'),
            Field('temperature', HT + '/temperature', 'text', 'Temperature [K]', leaf=False,
                  when=_mode('constantTemperature', 'smoluchowskiJump', 'externalCoupled', 'thermalBaffle1D'),
                  when_text='the mode is constantTemperature, smoluchowskiJump (Twall), externalCoupled (seed) '
                            'or thermalBaffle1D (initial)'),
            Field('heat_flux', HT + '/heatFlux', 'text', 'Heat Flux [W/m2]', leaf=False,
                  when=_mode('constantHeatFlux'), when_text='the mode is constantHeatFlux'),
            Field('heat_transfer_coefficient', HT + '/heatTransferCoefficient', 'text', 'Heat Transfer Coefficient',
                  leaf=False, when=_CONV, when_text='the mode is convection'),
            Field('free_stream_temperature', HT + '/freeStreamTemperature', 'text', 'Free Stream Temperature',
                  leaf=False, when=_CONV, when_text='the mode is convection'),
            Field('external_emissivity', HT + '/externalEmissivity', 'text', 'External Emissivity', leaf=False,
                  when=_CONV, when_text='the mode is convection', description='0..1; > 0 excludes wall layers'),
            Field('wall_layers_on', HT + '/wallLayers', 'bool', 'Wall Layers', leaf=False, when=_CONV,
                  when_text='the mode is convection'),
            Field('wall_layers', HT + '/wallLayers', 'table', 'Wall Layers', leaf=False, when=_layers_on,
                  when_text='the mode is convection and the wall layers are on',
                  description='rows [thickness, thermal conductivity]'),
            Field('comms_dir', HT + '/externalCoupled/commsDir', 'text', 'Comms Directory', leaf=False, when=_EC,
                  when_text='the mode is externalCoupled', description='empty: ${FOAM_CASE}/comms'),
            Field('coupling_file', HT + '/externalCoupled/file', 'text', 'Data File', leaf=False, when=_EC,
                  when_text='the mode is externalCoupled', description='empty: data'),
            Field('init_by_external', HT + '/externalCoupled/initByExternal', 'choice', 'Initialise By External',
                  leaf=False, when=_EC, when_text='the mode is externalCoupled'),
            Field('baffle_pair', '/coupledBoundary', 'boundary', 'Paired Wall', leaf=False, when=_TB,
                  when_text='the mode is thermalBaffle1D', description='another wall of the region'),
            Field('baffle_role', HT + '/thermalBaffle1D/role', 'choice', 'Role', leaf=False, when=_TB,
                  when_text='the mode is thermalBaffle1D',
                  description='saved by patch order: the earlier patch of the pair is the master'),
            *(Field('baffle_' + leaf, HT + '/thermalBaffle1D/' + leaf, 'text', label, leaf=False, when=_TB,
                    when_text='the mode is thermalBaffle1D') for leaf, label, _d in BAFFLE),
            Field('profile_origin', HT + '/temperatureProfile/origin', 'text', 'Origin (distance offset) [m]',
                  leaf=False, when=_TP, when_text='the mode is temperatureProfile'),
            Field('profile_direction', HT + '/temperatureProfile/direction', 'vector', 'Direction', leaf=False,
                  when=_TP, when_text='the mode is temperatureProfile', description='non-zero'),
            Field('profile_rows', HT + '/temperatureProfile/values', 'table', 'Temperature Profile', leaf=False,
                  when=_TP, when_text='the mode is temperatureProfile',
                  description='rows [distance, T]: T > 0, distances strictly increasing'),
            Field('temperature_distribution', '', 'table', 'Temperature Distribution', leaf=False,
                  when=_mode('temperatureDistribution'), when_text='the mode is temperatureDistribution',
                  description='newly edited rows [x, y, z, T], put in the file DB under a new name; '
                              'null: the stored distribution'),
            Field('temperature_distribution_name', HT + '/temperatureDistributionName', 'text',
                  'Temperature Distribution (stored name)', leaf=False, read_only=True)))]


__all__ = ['MODES', 'BAFFLE', 'LABELS', 'smoluchowski_available', 'baffle_walls', 'profile_block', 'check', 'build',
           'heat_transfer_steps', 'pair_steps', 'unpair_steps', 'release_steps', 'couple_dropped_steps', 'steps',
           'TABLES']


# ------------------------------------------------- GW.6 B3 DF-15 (defaults audit 2026-12-07, owner approved; module
# tail). q, h and Ta start empty (boundary_condition.xml, the schema, WallHeatTransfer): OpenFOAM 13 codes no value
# for them, externalTemperature reads q for the fixed-flux behaviour and h + Ta for the convective one
# (externalTemperatureFvPatchScalarField.C:112-123 q, 125-137 h, 158-169 Ta). Save refuses an empty one only for
# the mode that reads it, says why and what to enter; no 0 or tutorial value is put in its place (a tutorial value
# is the field's placeholder only).
_EXT_T = ('src/ThermophysicalTransportModels/coupledThermophysicalTransportModels/externalTemperature/'
          'externalTemperatureFvPatchScalarField.C')
#: mode -> ((field, v13 entry, LABELS key, v13 lines, what to enter), ...)
REQUIRED = {
    'constantHeatFlux': (
        ('heat_flux', 'the heat flux q', 'heat_flux', '112-123',
         'the wall heat flux in W/m2, for example 66919.2 as in the '
         'multiRegion/CHT/wallBoiling tutorial'),),
    'convection': (
        ('heat_transfer_coefficient', 'the heat transfer coefficient h', 'heat_transfer_coefficient', '125-137',
         'the external heat transfer coefficient in W/(m2 K), for example 8 as in the fluid/roomHeating tutorial'),
        ('free_stream_temperature', 'the ambient temperature Ta', 'free_stream_temperature', '158-169',
         'the ambient (free-stream) temperature in K, for example 270 as in the fluid/roomHeating tutorial')),
}
#: the placeholders the dialog shows (tutorial values, never stored)
PLACEHOLDERS = {'heat_flux': '66919.2', 'heat_transfer_coefficient': '8', 'free_stream_temperature': '270'}


def blank_refusal(values: dict, labels=None) -> Optional[tuple]:
    """(field, 'missing', message) for the first empty value the chosen mode reads, else None."""
    from . import v13_values as _v13
    labels = {**LABELS, **(labels or {})}
    for name, entry, label, lines, enter in REQUIRED.get(values.get('mode'), ()):
        if _v13.blank(_text(values.get(name))):
            return name, 'missing', _v13.required_text(labels[label], entry, f'{_EXT_T}:{lines}', enter)
    return None


_check_before_df15 = check


def check(values: dict, env=None, labels=None, available=None) -> Optional[tuple]:  # noqa: F811 - DF-15
    """The content's ``validate()``: an empty value the chosen mode reads first (DF-15), then the rest."""
    return blank_refusal(values, labels) or _check_before_df15(values, env, labels, available)


check.__wrapped__ = _check_before_df15


# ------------------------------------------------- GW.6 NEW-DF-X1 / NEW-DF-X2 (owner yes 2026-12-07; module tail)
# X1: the wall temperature starts EMPTY (boundary_condition.xml, the schema, WallHeatTransfer; the old 300 was
# FoamFlow-invented). A fixed-temperature wall is a fixedValue T, which reads 'value' with no default
# (src/finiteVolume/fields/fvPatchFields/fvPatchField/fvPatchField.C:89-103), so Save refuses it empty in the
# fixed-temperature mode only, says why and what to enter; 300 is the dialog's placeholder, never stored. (The
# other modes that read the same leaf keep their own number checks.)
# X2: with the wall layers on (convection only), an empty layer list or cell is refused (wall_layers.blank_refusal,
# coupledTemperatureFvPatchScalarField.C:156-159).
FIXED_VALUE_REF = 'src/finiteVolume/fields/fvPatchFields/fvPatchField/fvPatchField.C:89-103'
REQUIRED_FIXED_T = (('temperature', "the wall temperature, the fixedValue 'value' of T", 'temperature',
                     'the wall temperature in K, for example 300'),)
PLACEHOLDERS['temperature'] = '300'
_blank_refusal_before_x1 = blank_refusal


def blank_refusal(values: dict, labels=None) -> Optional[tuple]:  # noqa: F811 - NEW-DF-X1 / X2
    """(field, 'missing', message) for the first empty value the chosen mode reads (DF-15, X1), then an empty
    wall layer while the layers are on (X2); else None."""
    from . import v13_values as _v13
    lab = {**LABELS, **(labels or {})}
    if values.get('mode') == 'constantTemperature':
        for name, entry, label, enter in REQUIRED_FIXED_T:
            if _v13.blank(_text(values.get(name))):
                return name, 'missing', _v13.required_text(lab[label], entry, FIXED_VALUE_REF, enter)
    got = _blank_refusal_before_x1(values, labels)
    if got is None and _layers_on(values):
        got = _layers.blank_refusal(True, values.get('wall_layers'), labels)
    return got


blank_refusal.__wrapped__ = _blank_refusal_before_x1
__all__ = __all__ + ['FIXED_VALUE_REF', 'REQUIRED_FIXED_T']
