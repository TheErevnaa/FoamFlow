# -*- coding: utf-8 -*-
"""The outlet type dialogs of ``boundary.fields`` (S2-3 part A), and the
supersonic inflow / freestream dialogs (one class, S2-2 rewritten with it):

* ``exhaustFan`` (exhaust_fan_dialog.py): ``total_pressure`` and a newly
  edited ``fan_curve`` (put in the project's file DB under a new name that
  ``fanCurveName`` takes); refused: "Edit Fan Curve" (no curve edited, none
  stored), a curve the editor refuses (``fan.CURVE_REFUSAL``);
* ``flowRateOutlet``: ``specification`` and the flow rate it names, checked as
  the dialog (``PFloat``: "<label> - <reason>"), written without notes (a
  ``$`` parameter the store refuses is named by its address), then the
  configuration count;
* ``outflow``: the optional block seeded, ``velocity_treatment``,
  ``pressure_treatment`` (a stored ``zeroGradient`` is shown as
  ``fieldDefault`` and kept when that is saved), the matched-flow-rate
  leaves (``matchedFlowRate``: refused without an inlet patch; mass matching
  on a compressible case only);
* ``velocityOutlet``: the velocity, three leaves;
* ``supersonicInflow`` / ``supersonicFreestream``: the optional block seeded
  (on open by the dialog, ``seed_steps``), the free-stream state (+ gamma);
* ``plenum``: the optional block seeded (on open), twelve dimensioned values
  ("300", "0.1 [g/s]"), stripped; refused: "<label>: enter a number,
  optionally followed by a unit such as [g/s].";
* ``openChannelOutlet``: ``mean_velocity`` (``PFloat``), then the configuration
  count. Its turbulence values are ``boundary.turbulence``'s.
"""
from __future__ import annotations

import re
from typing import Optional

from . import _bsteps
from .fields import Field, Table

NS = 'https://foamflow.org'

# --------------------------------------------------------------- shared rules
def number_text(text, label) -> str:
    """The dialog's number check (``PFloat``; a ``$`` parameter resolves):
    the text written, else ValueError "<label> - <reason>"."""
    from ._params import pfloat as PFloat       # FF-0285: the one $name resolver
    return str(PFloat(text, label))


def number_refusal(text, label) -> Optional[str]:
    try:
        number_text(text, label)
    except ValueError as e:
        return str(e)
    return None


SEEDS = {
    'supersonicInflow': ('<supersonicInflow xmlns="https://foamflow.org"><velocity><x>0</x><y>0</y><z>0</z>'
                         '</velocity><staticPressure>101325</staticPressure><staticTemperature>300'
                         '</staticTemperature></supersonicInflow>'),
    'supersonicFreestream': ('<supersonicFreestream xmlns="https://foamflow.org"><velocity><x>0</x><y>0</y>'
                             '<z>0</z></velocity><staticPressure>101325</staticPressure><staticTemperature>300'
                             '</staticTemperature><gamma>1.4</gamma></supersonicFreestream>'),
    'plenum': ('<plenum xmlns="https://foamflow.org"><gamma>1.4</gamma><R>287.04</R>'
               '<supplyMassFlowRate>0.1 [g/s]</supplyMassFlowRate>'
               '<supplyTotalTemperature>300</supplyTotalTemperature>'
               '<plenumVolume>0.125 [l]</plenumVolume><plenumDensity>1.1613</plenumDensity>'
               '<plenumTemperature>300</plenumTemperature><inletAreaRatio>100 [%]</inletAreaRatio>'
               '<inletDischargeCoefficient>80 [%]</inletDischargeCoefficient>'
               '<timeScale>1e-4</timeScale><value>1 [bar]</value><temperature>300</temperature></plenum>'),
    'outflow': '<outflow xmlns="https://foamflow.org"><velocityTreatment>zeroGradient</velocityTreatment></outflow>',
    # FF-0299: the block is optional (minOccurs=0); a boundary without it gets the template's
    'velocityOutlet': ('<velocityOutlet xmlns="https://foamflow.org"><velocity><x>0</x><y>0</y><z>0</z>'
                       '</velocity></velocityOutlet>'),
}


def seed_steps(db, xpath: str, block: str) -> list:
    """The optional block ``block`` added from the schema defaults when the
    boundary lacks it (a project from before the type was offered)."""
    return [] if db.exists(f'{xpath}/{block}') else [_bsteps.add(xpath, SEEDS[block], block)]


def _seeding(block):
    def before(db, ctx, values, env):
        return seed_steps(db, ctx['xpath'], block)
    return before


def _seed_default(block, rel):
    from lxml import etree
    el = etree.fromstring(SEEDS[block]).find('/'.join(f'{{{NS}}}{p}' for p in rel.split('/')))
    return el.text


def _validate(db, ctx, values, env):
    return [_bsteps.validate()]


# --------------------------------------------------------------- exhaust fan
def exhaust_check(values, env=None) -> Optional[tuple]:
    from .fan import ZERO, curve_refusal
    curve = values.get('fan_curve')
    if curve is None and str(values.get('fan_curve_name') or ZERO) == ZERO:
        return 'fan_curve', 'missing', 'Edit Fan Curve'
    if curve is not None:
        msg = curve_refusal(curve)
        if msg:
            return 'fan_curve', 'schema_refused', msg, {'reason': 'not_ascending'}
    return None


def exhaust_steps(xpath: str, bcid, total_pressure, curve=None, note='Total Pressure') -> list:
    """The total pressure (noted), then a newly edited curve put under a new name."""
    from .fan import curve_step
    steps = [_bsteps.setNoted(xpath + '/pressure', str(total_pressure), 'total_pressure', note)]
    return steps + ([curve_step(bcid, curve)] if curve is not None else [])


def _exhaust_read(db, ctx):
    from .fan import stored_curve
    name = db.getValue(ctx['xpath'] + '/fanCurveName')
    return {'total_pressure': db.getValue(ctx['xpath'] + '/pressure'), 'fan_curve': None,
            'fan_curve_name': name, 'fan_curve_stored': stored_curve(name)}


def _exhaust_write(db, ctx, values, labels, env):
    return exhaust_steps(ctx['xpath'], ctx['bcid'], values.get('total_pressure'), values.get('fan_curve'))


# --------------------------------------------------------------- flow-rate outlet
FLOW_SPECS = ('volumeFlowRate', 'massFlowRate')
FLOW_LABELS = {'volumeFlowRate': 'Volume Flow Rate', 'massFlowRate': 'Mass Flow Rate'}
_FLOW_FIELD = {'volumeFlowRate': 'volume_flow_rate', 'massFlowRate': 'mass_flow_rate'}


def flow_rate_steps(xpath: str, spec: str, text: str, label: str) -> list:
    """``FlowRateOutletPatch`` with the dialog's check: ValueError "<label> - <reason>"."""
    value = number_text(text, label)
    path = xpath + '/flowRateOutlet/flowRate'
    return [_bsteps.setNoted(path + '/specification', spec, 'specification', None),
            _bsteps.setNoted(f'{path}/{spec}', value, _FLOW_FIELD[spec], None), _bsteps.validate()]


def _flow_check(values, env=None):
    spec = values.get('specification')
    msg = number_refusal(values.get(_FLOW_FIELD[spec]), FLOW_LABELS[spec])
    return (_FLOW_FIELD[spec], 'not_a_number', msg) if msg else None


def _flow_write(db, ctx, values, labels, env):
    spec = values['specification']
    return flow_rate_steps(ctx['xpath'], spec, values.get(_FLOW_FIELD[spec]), FLOW_LABELS[spec])


def _spec_is(spec):
    return lambda values, env=None: values.get('specification') == spec


# --------------------------------------------------------------- outflow
VELOCITY_TREATMENTS = ('zeroGradient', 'inletOutlet', 'matchedFlowRate')
PRESSURE_TREATMENTS = ('fieldDefault', 'fluxConsistent')
NO_INLET = 'Choose the inlet patch whose flow rate the outflow matches.'


def outflow_check(values, env=None, no_inlet=NO_INLET) -> Optional[tuple]:
    if values.get('velocity_treatment') != 'matchedFlowRate':
        return None
    if not values.get('matched_inlet_patch'):
        return 'matched_inlet_patch', 'missing', no_inlet
    if values.get('matched_mass_flow') and not _compressible():
        return 'matched_mass_flow', 'not_applicable', 'mass matching reads rho: a compressible case only'
    return None


def _compressible() -> bool:
    from foamflow.coredb.general_db import GeneralDB
    return GeneralDB.isCompressible()


def outflow_steps(db, xpath: str, velocity: str, pressure: str, matched=None, notes=None) -> list:
    """The block seeded, the two treatments (a stored ``zeroGradient`` kept
    when ``fieldDefault`` is saved), then ``matched`` = (inlet, mass) when the
    velocity matches an inlet's flow rate."""
    notes = {'velocity_treatment': 'Velocity Treatment', 'pressure_treatment': 'Pressure Treatment',
             **(notes or {})}
    xp = xpath + '/outflow'
    steps = seed_steps(db, xpath, 'outflow')
    steps.append(_bsteps.setNoted(xp + '/velocityTreatment', velocity, 'velocity_treatment',
                                  notes['velocity_treatment']))
    px = xp + '/pressureTreatment'
    stored = db.getValue(px) if db.exists(px) else ''
    if pressure == 'fieldDefault' and stored == 'zeroGradient':
        pressure = 'zeroGradient'
    if not db.exists(px):
        steps.append(_bsteps.add(xp, f'<pressureTreatment xmlns="{NS}">{pressure}</pressureTreatment>',
                                 'pressure_treatment'))
    else:
        steps.append(_bsteps.setNoted(px, pressure, 'pressure_treatment', notes['pressure_treatment']))
    if matched is not None:
        inlet, mass = matched
        for leaf, name, text in (('matchedInletPatch', 'matched_inlet_patch', inlet),
                                 ('matchedMassFlow', 'matched_mass_flow', 'true' if mass else 'false')):
            if db.exists(f'{xp}/{leaf}'):
                steps.append(_bsteps.setNoted(f'{xp}/{leaf}', text, name, None))
            else:
                steps.append(_bsteps.add(xp, f'<{leaf} xmlns="{NS}">{text}</{leaf}>', name))
    return steps


def _outflow_read(db, ctx):
    xp = ctx['xpath'] + '/outflow'

    def leaf(name):
        return db.getValue(f'{xp}/{name}') if db.exists(f'{xp}/{name}') else ''
    pressure = leaf('pressureTreatment')
    return {'velocity_treatment': leaf('velocityTreatment') or 'zeroGradient',
            'pressure_treatment': pressure if pressure in PRESSURE_TREATMENTS else 'fieldDefault',
            'matched_inlet_patch': leaf('matchedInletPatch') or None,
            'matched_mass_flow': leaf('matchedMassFlow') == 'true'}


def _matched(values, env=None):
    return values.get('velocity_treatment') == 'matchedFlowRate'


def _outflow_write(db, ctx, values, labels, env):
    matched = (values['matched_inlet_patch'], bool(values.get('matched_mass_flow'))) if _matched(values) else None
    return outflow_steps(db, ctx['xpath'], values['velocity_treatment'], values['pressure_treatment'], matched)


def outflow_inlets(db, bcid) -> list:
    """The patches the outflow may match: the region's other boundaries, by name."""
    from foamflow.coredb.boundary_db import BoundaryDB
    rname = BoundaryDB.getBoundaryRegion(str(bcid))
    return [name for b, name, _t in db.getBoundaryConditions(rname) if str(b) != str(bcid)]


def _outflow_choices(db, ctx):
    return {'matched_inlet_patch': outflow_inlets(db, ctx['bcid'])}


# --------------------------------------------------------------- plenum
# (leaf, label) in the order of the form
PLENUM_LEAVES = (('supplyMassFlowRate', 'Mass Flow Rate [kg/s]'), ('supplyTotalTemperature', 'Total Temperature [K]'),
                 ('plenumVolume', 'Volume [m³]'), ('plenumDensity', 'Initial Density [kg/m³]'),
                 ('plenumTemperature', 'Initial Temperature [K]'), ('timeScale', 'Relaxation Time Scale [s]'),
                 ('inletAreaRatio', 'Area Ratio [-]'), ('inletDischargeCoefficient', 'Discharge Coefficient [-]'),
                 ('gamma', 'Ratio of Specific Heats [-]'), ('R', 'Specific Gas Constant [J/(kg·K)]'),
                 ('value', 'Initial Pressure [Pa]'), ('temperature', 'Temperature [K]'))
DIMENSIONED = re.compile(r'^\s*[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?(\s*\[[^\[\]]+\])?\s*$')
PLENUM_REFUSAL = '{0}: enter a number, optionally followed by a unit such as [g/s].'


def snake(leaf: str) -> str:
    return re.sub(r'(?<!^)(?=[A-Z])', '_', leaf).lower()


def plenum_refusal(texts: dict, labels: Optional[dict] = None, refusal=PLENUM_REFUSAL) -> Optional[tuple]:
    """The first leaf (form order) that is not a number with an optional unit
    tag: ``(leaf, message)``. ``texts`` / ``labels`` by leaf."""
    labels = {**dict(PLENUM_LEAVES), **(labels or {})}
    for leaf, _label in PLENUM_LEAVES:
        if leaf in texts and not DIMENSIONED.match(str(texts[leaf] if texts[leaf] is not None else '')):
            return leaf, refusal.format(labels[leaf])
    return None


def plenum_steps(xpath: str, texts: dict, labels: Optional[dict] = None) -> list:
    labels = {**dict(PLENUM_LEAVES), **(labels or {})}
    return [_bsteps.setNoted(f'{xpath}/plenum/{leaf}', str(texts[leaf]).strip(), snake(leaf), labels[leaf])
            for leaf, _l in PLENUM_LEAVES if leaf in texts]


def _plenum_check(values, env=None):
    refused = plenum_refusal({leaf: values.get(snake(leaf)) for leaf, _l in PLENUM_LEAVES})
    return (snake(refused[0]), 'not_a_number', refused[1]) if refused else None


def _plenum_write(db, ctx, values, labels, env):
    return plenum_steps(ctx['xpath'], {leaf: values.get(snake(leaf)) for leaf, _l in PLENUM_LEAVES})


# --------------------------------------------------------------- open-channel outlet
def open_channel_steps(xpath: str, mean_velocity, label='Mean Velocity', writer=None, volume_fraction=None) -> list:
    """``OpenChannelOutletPatch`` with the dialog's check (ValueError "<label> -
    <reason>"); ``writer``: the dialog's batch writer holding the turbulence
    values (``boundary.turbulence``'s rule), applied after the mean velocity."""
    steps = [_bsteps.setNoted(xpath + '/openChannelOutlet/meanVelocity', number_text(mean_velocity, label),
                              'mean_velocity', None)] + _oco_fraction_steps(xpath, volume_fraction)
    if writer is not None:
        steps.append(_bsteps.writer(writer))
    return steps + [_bsteps.validate()]


def _oco_check(values, env=None):
    msg = number_refusal(values.get('mean_velocity'), 'Mean Velocity')
    return ('mean_velocity', 'not_a_number', msg) if msg else None


def _oco_write(db, ctx, values, labels, env):
    return open_channel_steps(ctx['xpath'], values.get('mean_velocity'), volume_fraction=values.get(OCO_FRACTION))


# --------------------------------------------------------------- tables
def _vector(block, labels=('X-Velocity', 'Y-Velocity', 'Z-Velocity'), seeded=False):
    return tuple(Field(f'velocity_{a}', f'/{block}/velocity/{a}', 'number', label,
                       default=_seed_default(block, f'velocity/{a}') if seeded else None)
                 for a, label in zip('xyz', labels))


def _supersonic(block, gamma):
    def seeded(name, rel, label):
        return Field(name, f'/{block}/{rel}', 'number', label, default=_seed_default(block, rel))
    fields = _vector(block, seeded=True) + (seeded('static_pressure', 'staticPressure', 'Static Pressure'),
                                            seeded('static_temperature', 'staticTemperature', 'Static Temperature'))
    if gamma:
        fields += (seeded('gamma', 'gamma', 'Gamma'),)
    return Table(key=block, types=(block,), what=f'the {block} values', before=_seeding(block), fields=fields)


def _tables():
    return [
        Table(key='exhaustFan', types=('exhaustFan',), what='the exhaust fan', check=exhaust_check,
              read=_exhaust_read, write=_exhaust_write,
              fields=(Field('total_pressure', '/pressure', 'number', 'Total Pressure', leaf=False),
                      Field('fan_curve', '', 'table', 'Fan Curve', leaf=False,
                            description='rows [Q (m3/s), P (Pa)], first column strictly ascending: a newly '
                                        'edited curve, put under a new name (null keeps the stored one)'),
                      Field('fan_curve_name', '/fanCurveName', 'text', 'Fan Curve Name', leaf=False,
                            read_only=True, description="the stored curve's name in the project's file DB"),
                      Field('fan_curve_stored', '', 'table', 'Fan Curve (stored)', leaf=False, read_only=True,
                            description="the stored curve's rows, null when none"))),
        Table(key='flowRateOutlet', types=('flowRateOutlet',), what='the flow-rate outlet', check=_flow_check,
              write=_flow_write,
              fields=(Field('specification', '/flowRateOutlet/flowRate/specification', 'choice',
                            'Flow Rate Specification Method', choices=FLOW_SPECS, leaf=False),
                      Field('volume_flow_rate', '/flowRateOutlet/flowRate/volumeFlowRate', 'number',
                            'Volume Flow Rate', leaf=False, when=_spec_is('volumeFlowRate'),
                            when_text='specification is volumeFlowRate',
                            description='a number or a $ parameter (m3/s)'),
                      Field('mass_flow_rate', '/flowRateOutlet/flowRate/massFlowRate', 'number', 'Mass Flow Rate',
                            leaf=False, when=_spec_is('massFlowRate'), when_text='specification is massFlowRate',
                            description='a number or a $ parameter (kg/s)'))),
        Table(key='outflow', types=('outflow',), what='the outflow', check=outflow_check, read=_outflow_read,
              write=_outflow_write, choices=_outflow_choices,
              fields=(Field('velocity_treatment', '/outflow/velocityTreatment', 'choice', 'Velocity Treatment',
                            choices=VELOCITY_TREATMENTS, leaf=False),
                      Field('pressure_treatment', '/outflow/pressureTreatment', 'choice', 'Pressure Treatment',
                            choices=PRESSURE_TREATMENTS, leaf=False,
                            description='fieldDefault: extrapolated (a stored zeroGradient is shown as '
                                        'fieldDefault and kept); fluxConsistent: fixedFluxPressure'),
                      Field('matched_inlet_patch', '/outflow/matchedInletPatch', 'choice', 'Inlet Patch',
                            leaf=False, when=_matched, when_text='velocity_treatment is matchedFlowRate',
                            description="another boundary of the region, by name"),
                      Field('matched_mass_flow', '/outflow/matchedMassFlow', 'bool',
                            'Match the mass flow rate (else the volumetric)', leaf=False, when=_matched,
                            when_text='velocity_treatment is matchedFlowRate',
                            description='a compressible case only'))),
        Table(key='velocityOutlet', types=('velocityOutlet',), what='the velocity outlet',
              before=_seeding('velocityOutlet'), fields=_vector('velocityOutlet', seeded=True)),   # FF-0299
        _supersonic('supersonicInflow', False),
        _supersonic('supersonicFreestream', True),
        Table(key='plenum', types=('plenum',), what='the plenum chamber', check=_plenum_check,
              before=_seeding('plenum'), write=_plenum_write,
              fields=tuple(Field(snake(leaf), f'/plenum/{leaf}', 'text', label, leaf=False,
                                 default=_seed_default('plenum', leaf),
                                 description='a number, optionally followed by a unit tag such as [g/s]')
                           for leaf, label in PLENUM_LEAVES)),
        Table(key='openChannelOutlet', types=('openChannelOutlet',), what='the open-channel outlet',
              check=_oco_check, write=_oco_write,
              fields=(Field('mean_velocity', '/openChannelOutlet/meanVelocity', 'number', 'Mean Velocity',
                            leaf=False, description='a number or a $ parameter (m/s); the turbulence values '
                                                    'are boundary.turbulence'),)),
    ]


TABLES = _tables()


__all__ = ['number_text', 'number_refusal', 'SEEDS', 'seed_steps', 'exhaust_check', 'exhaust_steps',
           'flow_rate_steps', 'FLOW_SPECS', 'outflow_check', 'outflow_steps', 'outflow_inlets', 'NO_INLET',
           'PLENUM_LEAVES', 'PLENUM_REFUSAL', 'plenum_refusal', 'plenum_steps', 'snake', 'open_channel_steps',
           'TABLES']

# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# The v13 value rule (commands/boundary/v13_values.py). An entry OpenFOAM 13 reads with no default
# starts blank and a Save that leaves it blank is refused with the v13 line and what to enter; a
# value v13 stops on is refused; a value v13 runs with but whose physics breaks is accepted with a
# warning (boundary.fields.set's ``warnings``). Old projects keep their stored values.
from . import v13_values as _v13      # noqa: E402

_PLENUM_C = f'{_v13.FFP}/plenumPressure/plenumPressureFvPatchScalarField.C'
_VALUE_C = 'src/finiteVolume/fields/fvPatchFields/fvPatchField/fvPatchField.C:100-102'
_SSF_C = f'{_v13.FFP}/supersonicFreestream/supersonicFreestreamFvPatchVectorField.C'
_UNIT_HINT = 'a number, optionally followed by a unit such as [g/s]'

# leaf -> (the v13 entry, where v13 reads it with no default); timeScale has the v13 default 0
PLENUM_REQUIRED = {
    'gamma': ('gamma', f'{_PLENUM_C}:42'), 'R': ('R', f'{_PLENUM_C}:43'),
    'supplyMassFlowRate': ('supplyMassFlowRate', f'{_PLENUM_C}:44-47'),
    'supplyTotalTemperature': ('supplyTotalTemperature', f'{_PLENUM_C}:48-51'),
    'plenumVolume': ('plenumVolume', f'{_PLENUM_C}:52'), 'plenumDensity': ('plenumDensity', f'{_PLENUM_C}:53'),
    'plenumTemperature': ('plenumTemperature', f'{_PLENUM_C}:54-57'),
    'inletAreaRatio': ('inletAreaRatio', f'{_PLENUM_C}:60'),
    'inletDischargeCoefficient': ('inletDischargeCoefficient', f'{_PLENUM_C}:61-64'),
    'value': ("the patch value 'value' of p", _VALUE_C),
    'temperature': ("the patch value 'value' of T (fixedValue)", _VALUE_C),
}
PLENUM_TIME_SCALE_DEFAULT = '0'       # plenumPressureFvPatchScalarField.C:65 lookupOrDefault("timeScale", 0)

# the plenum's v13 entries start blank (no FoamFlow default); timeScale is v13's default
SEEDS['plenum'] = ('<plenum xmlns="https://foamflow.org"><gamma></gamma><R></R>'
                   '<supplyMassFlowRate></supplyMassFlowRate><supplyTotalTemperature></supplyTotalTemperature>'
                   '<plenumVolume></plenumVolume><plenumDensity></plenumDensity>'
                   '<plenumTemperature></plenumTemperature><inletAreaRatio></inletAreaRatio>'
                   '<inletDischargeCoefficient></inletDischargeCoefficient>'
                   f'<timeScale>{PLENUM_TIME_SCALE_DEFAULT}</timeScale><value>1 [bar]</value>'
                   '<temperature>300</temperature></plenum>')
# supersonicFreestream: UInf, pInf, TInf and gamma are read with no default (C:45-48)
SEEDS['supersonicFreestream'] = ('<supersonicFreestream xmlns="https://foamflow.org"><velocity><x></x><y></y>'
                                 '<z></z></velocity><staticPressure></staticPressure><staticTemperature>'
                                 '</staticTemperature><gamma></gamma></supersonicFreestream>')


def _unitless(text) -> bool:
    """A temperature is judged by its sign only without a unit tag (a tag may shift its zero)."""
    return '[' not in str(text or '')


def plenum_v13_refusal(texts: dict, labels: Optional[dict] = None) -> Optional[tuple]:
    """``(leaf, code, message)``: the first plenum entry (form order) v13 cannot run with: blank
    where v13 has no default, not a number, or a value v13 stops on (FOAM_SIGFPE: a division by
    zero, a square root of a negative); else None."""
    labels = {**dict(PLENUM_LEAVES), **(labels or {})}
    for leaf, _l in PLENUM_LEAVES:
        if leaf not in texts:
            continue
        text = texts[leaf]
        if _v13.blank(text):
            if leaf == 'timeScale':
                continue                     # left out: v13's default 0 (C:65)
            entry, ref = PLENUM_REQUIRED[leaf]
            return leaf, 'missing', _v13.required_text(labels[leaf], entry, ref, _UNIT_HINT)
        if not DIMENSIONED.match(str(text)):
            return leaf, 'not_a_number', f"{labels[leaf]}: {str(text).strip()!r} is not a number; enter {_UNIT_HINT}."
    n = {leaf: _v13.number_of(texts.get(leaf)) for leaf, _l in PLENUM_LEAVES}

    def stop(leaf, why, lines, enter):
        return leaf, 'out_of_range', _v13.stop_text(labels[leaf], why, f'{_PLENUM_C}:{lines}', enter)
    if n.get('gamma') is not None and n['gamma'] <= 1:
        return stop('gamma', 'at 1, cv = R/(gamma - 1) divides by zero; below 1 the heat capacities are negative '
                    'and the exit-state square root takes a negative argument', '203,235',
                    'a ratio of specific heats above 1')
    if n.get('R') is not None and n['R'] <= 0:
        return stop('R', 'at 0 the exit-temperature ratio divides by zero; below 0 its square root takes a '
                    'negative argument', '225,235', 'a positive gas constant')
    if n.get('plenumVolume') == 0:
        return stop('plenumVolume', 'the plenum density update divides by the volume', '208', 'a non-zero volume')
    if n.get('plenumDensity') == 0:
        return stop('plenumDensity', 'the plenum temperature update divides by the density', '211',
                    'a non-zero density')
    if n.get('plenumTemperature') is not None and _unitless(texts.get('plenumTemperature')) \
            and n['plenumTemperature'] <= 0:
        return stop('plenumTemperature', 'at 0 K the exit-temperature ratio divides by zero; below it the '
                    'square root takes a negative argument', '225,235', 'a temperature above 0 K')
    if n.get('inletAreaRatio') == 0:
        return stop('inletAreaRatio', 'the exit velocity divides by the area ratio', '220', 'a non-zero area ratio')
    if n.get('inletDischargeCoefficient') == 0:
        return stop('inletDischargeCoefficient', 'the expansion coefficient divides by its square', '231',
                    'a non-zero discharge coefficient')
    if n.get('timeScale') is not None and n['timeScale'] < 0:
        return stop('timeScale', 'a negative time scale is replaced silently by no relaxation', '247-248',
                    '0 (no relaxation) or a positive time')
    return None


def plenum_v13_warnings(values: dict, env=None) -> list:
    """The plenum values v13 runs with but whose physics breaks: [(field, message)]."""
    out = []
    n = {leaf: _v13.number_of(values.get(snake(leaf))) for leaf, _l in PLENUM_LEAVES}
    labels = dict(PLENUM_LEAVES)

    def warn(leaf, consequence, lines):
        out.append((snake(leaf), _v13.warning_text(labels[leaf], consequence, f'{_PLENUM_C}:{lines}')))
    if (n.get('supplyMassFlowRate') or 0) < 0:
        warn('supplyMassFlowRate', 'a negative supply draws gas out of the plenum', '207-208')
    if (n.get('plenumVolume') or 0) < 0:
        warn('plenumVolume', 'a negative volume reverses the density and temperature changes', '207-214')
    if (n.get('plenumDensity') or 0) < 0:
        warn('plenumDensity', 'the plenum pressure rho*R*T starts negative', '217')
    t = n.get('supplyTotalTemperature')
    if t is not None and t <= 0 and _unitless(values.get('supply_total_temperature')):
        warn('supplyTotalTemperature', 'the supply enthalpy cp*T is zero or negative', '212-213')
    return out


def _plenum_check_v13(values, env=None):
    # a leaf the values leave out is not judged (boundary.fields.set's FF-0284 stand-in leaves an old
    # stored value out to check the given ones behind it)
    refused = plenum_v13_refusal({leaf: values[snake(leaf)] for leaf, _l in PLENUM_LEAVES if snake(leaf) in values})
    return (snake(refused[0]),) + tuple(refused[1:]) if refused else None     # the table's field names


def supersonic_freestream_refusal(values: dict, labels: Optional[dict] = None) -> Optional[tuple]:
    """``(field, code, message)``: UInf / pInf / TInf / gamma blank (no v13 default, C:45-48) or
    a value v13 stops on; else None. A non-number is the family's number check's to answer."""
    labels = {'velocity_x': 'X-Velocity', 'velocity_y': 'Y-Velocity', 'velocity_z': 'Z-Velocity',
              'static_pressure': 'Static Pressure', 'static_temperature': 'Static Temperature',
              'gamma': 'Gamma', **(labels or {})}
    entries = (('velocity_x', 'UInf', '45'), ('velocity_y', 'UInf', '45'), ('velocity_z', 'UInf', '45'),
               ('static_pressure', 'pInf', '46'), ('static_temperature', 'TInf', '47'), ('gamma', 'gamma', '48'))
    for name, entry, line in entries:
        if name in values and _v13.blank(values.get(name)):
            return name, 'missing', _v13.required_text(labels[name], entry, f'{_SSF_C}:{line}')
    n = {name: _v13.number_of(values.get(name)) for name, _e, _l in entries}
    if any(v is None for v in n.values()):
        return None                                      # a $parameter or a non-number: judged elsewhere

    def stop(name, why, lines, enter):
        return name, 'out_of_range', _v13.stop_text(labels[name], why, f'{_SSF_C}:{lines}', enter)
    if n['static_pressure'] < 1e-15:
        return stop('static_pressure', 'OpenFOAM 13 stops when pInf is below small (1e-15)', '66-75',
                    'a positive free-stream pressure')
    if n['static_temperature'] <= 0:
        return stop('static_temperature', 'the free-stream Mach number takes the square root of gamma*R*TInf',
                    '140', 'a free-stream temperature above 0 K')
    if n['gamma'] <= 1:
        return stop('gamma', 'the Prandtl-Meyer angle divides by gamma - 1 and takes the square root of '
                    '(gamma + 1)/(gamma - 1)', '179-181', 'a ratio of specific heats above 1')
    if n['velocity_x'] == 0 and n['velocity_y'] == 0 and n['velocity_z'] == 0:
        return stop('velocity_x', 'a zero free-stream velocity has Mach number 0 and OpenFOAM 13 stops below '
                    'Mach 1', '140-148', 'a supersonic free-stream velocity')
    return None


def _ssf_check(values, env=None):
    return supersonic_freestream_refusal(values)


def _v13_tables():
    import dataclasses
    out = []
    for t in TABLES:
        if t.key == 'plenum':
            fields = tuple(dataclasses.replace(f, default=_seed_default('plenum', f.path.rsplit('/', 1)[1]))
                           for f in t.fields)
            t = dataclasses.replace(t, check=_plenum_check_v13, fields=fields)
        elif t.key == 'supersonicFreestream':
            fields = tuple(dataclasses.replace(f, default=_seed_default('supersonicFreestream', f.path[len(
                '/supersonicFreestream/'):])) for f in t.fields)
            t = dataclasses.replace(t, check=_ssf_check, fields=fields)
        out.append(t)
    return out


TABLES = _v13_tables()
_v13.WARNERS['plenum'] = plenum_v13_warnings

__all__ = __all__ + ['PLENUM_REQUIRED', 'PLENUM_TIME_SCALE_DEFAULT', 'plenum_v13_refusal', 'plenum_v13_warnings',
                     'supersonic_freestream_refusal']

# ------------------------------------------------------- MRMP lane C: supersonicFreestream gas phase (module tail)
# Owner yes 2026-12-02 (MRMP LANES, "supersonicInflow (v13 supersonicFreestream) offered in multiphase"): on a
# multiphase region the patch takes the gas constant of ONE phase as R = 1/(psi*T)
# (supersonicFreestreamFvPatchVectorField.C:136-138), so the boundary names its gas phase in
# <supersonicFreestream>/gasPhase (a material id). The writer reads that leaf (u.supersonic_freestream_gas_phase,
# lane B) and defaults to the single perfect-gas phase when it is empty. The value is offered on a multiphase region
# only, and only once the project schema holds the leaf (lane Z adds it; until then the writer's default applies and
# a region with several perfect gases is refused at Generate with the writer's reason). The save refuses what the
# writer refuses: a module with no psi, a region with no perfect-gas phase, a chosen phase that is not a perfect
# gas, and several perfect gases with none chosen; each with what makes it accepted.
import functools as _functools  # noqa: E402
import logging as _logging  # noqa: E402

SSF_GAS_PHASE_PATH = '/supersonicFreestream/gasPhase'
SSF_GAS_PHASE_WHEN = 'the boundary is in a multiphase region'


@_functools.lru_cache(maxsize=None)
def ssf_gas_phase_in_schema() -> bool:
    """True when the project schema (foamflow.cfg.xsd, supersonicFreestreamType) holds the gasPhase leaf."""
    from lxml import etree
    from resources import resource
    from foamflow.coredb.coredb import _CoreDB
    xs = '{http://www.w3.org/2001/XMLSchema}'
    try:
        root = etree.parse(resource.file(_CoreDB.XSD_PATH)).getroot()
    except Exception:                                    # noqa: BLE001 - no schema to read: the leaf is not there
        _logging.getLogger(__name__).debug('schema probe for gasPhase failed', exc_info=True)
        return False
    for ct in root.iter(f'{xs}complexType'):
        if ct.get('name') == 'supersonicFreestreamType':
            return any(e.get('name') == 'gasPhase' for e in ct.iter(f'{xs}element'))
    return False


def _ssf_region(env) -> tuple:
    env = env or {}
    return env.get('db'), (env.get('ctx') or {}).get('region', '')


def _ssf_multiphase(db, rname) -> bool:
    from foamflow.coredb.region_db import RegionDB
    if db is None:
        return False
    try:
        return bool(RegionDB.isMultiphaseRegion(rname, db))
    except Exception:                                    # noqa: BLE001 - a region with no multiphase block
        _logging.getLogger(__name__).debug('multiphase probe failed for region %r', rname, exc_info=True)
        return False


def _ssf_gas_applies(values, env) -> bool:
    db, rname = _ssf_region(env)
    return ssf_gas_phase_in_schema() and _ssf_multiphase(db, rname)


def _ssf_names(mids) -> str:
    from foamflow.coredb.material_db import MaterialDB
    return ', '.join(f'"{MaterialDB.getName(m)}"' for m in mids)


class _GasPhaseChoices(list):
    """The perfect-gas phases of the region ('' = the single perfect-gas phase); ``why`` answers a phase that is
    not one (FF-0777: the reason, and what makes it accepted)."""

    def __init__(self, items, db, rname, perfect):
        super().__init__(items)
        self._db, self._rname, self._perfect = db, rname, perfect

    def why(self, text) -> str:
        from foamflow.coredb.material_db import MaterialDB
        from foamflow.coredb.region_db import RegionDB
        from foamflow.services.setup_api.rules import SUPERSONIC_PERFECT_GAS_REASON
        phases = [RegionDB.getMaterial(self._rname)] + list(RegionDB.getSecondaryMaterials(self._rname))
        accepted = (f'Accepted once a perfect-gas phase ({_ssf_names(self._perfect)}) is chosen.' if self._perfect
                    else 'Accepted once a phase of the region uses the Perfect Gas density.')
        if text in phases:
            return (f'the phase "{MaterialDB.getName(text)}" of region "{self._rname}" is not a perfect gas; '
                    f'{SUPERSONIC_PERFECT_GAS_REASON}. {accepted}')
        return f'{text!r} is not a phase of region "{self._rname}". {accepted}'


def _ssf_choices(db, ctx) -> dict:
    from foamflow.services.setup_api.rules import supersonic_perfect_gas_phases
    rname = ctx.get('region', '')
    if not _ssf_multiphase(db, rname):
        return {}
    perfect = supersonic_perfect_gas_phases(rname, db)
    return {'gas_phase': _GasPhaseChoices([''] + perfect, db, rname, perfect)}


def ssf_gas_phase_refusal(values, env) -> Optional[tuple]:
    """``(field, code, message)`` the writer would raise for this boundary's gas phase, else None."""
    from foamflow.services.setup_api.rules import supersonic_inflow_multiphase_refusal, supersonic_perfect_gas_phases
    db, rname = _ssf_region(env)
    if not _ssf_multiphase(db, rname):
        return None
    reason = supersonic_inflow_multiphase_refusal(rname, db)       # no psi, or no perfect-gas phase
    if reason:
        return 'gas_phase', 'not_applicable', reason.replace('supersonicInflow', 'supersonicFreestream')
    if not ssf_gas_phase_in_schema():
        return None
    perfect = supersonic_perfect_gas_phases(rname, db)
    chosen = (values or {}).get('gas_phase') or ''
    if chosen and chosen not in perfect:
        return 'gas_phase', 'not_applicable', _GasPhaseChoices([], db, rname, perfect).why(chosen)
    if not chosen and len(perfect) > 1:
        return ('gas_phase', 'missing',
                f'supersonicFreestream on region "{rname}": the phases {_ssf_names(perfect)} are all perfect gases '
                f'and none is chosen for this boundary (the patch takes R = 1/(psi*T) of one phase). Accepted once '
                f'the gas phase of the boundary is chosen.')
    return None


def _ssf_gas_tables():
    import dataclasses
    gas = Field('gas_phase', SSF_GAS_PHASE_PATH, 'choice', 'Gas Phase', when=_ssf_gas_applies,
                when_text=SSF_GAS_PHASE_WHEN, optional='',
                description='the material id of the perfect-gas phase whose psi and T the free-stream state '
                            'uses; empty: the single perfect-gas phase of the region')
    out = []
    for t in TABLES:
        if t.key == 'supersonicFreestream':
            values_check = t.check

            def check(values, env=None, _values_check=values_check):
                return (_values_check(values, env) if _values_check else None) or ssf_gas_phase_refusal(values, env)
            t = dataclasses.replace(t, fields=t.fields + (gas,), check=check, choices=_ssf_choices)
        out.append(t)
    return out


TABLES = _ssf_gas_tables()
__all__ = __all__ + ['SSF_GAS_PHASE_PATH', 'ssf_gas_phase_in_schema', 'ssf_gas_phase_refusal']

# ------------------------------------------------------- GW.6 DF-14 (owner yes 2026-12-07): supersonicInflow (module tail)
# The supersonic inflow is a fixedValue U / p / T composite. fixedValue reads 'value' with no default
# (fvPatchField.C:89-103, "Essential entry 'value' missing"; fixedValueFvPatchField.H:92 valueRequired=true),
# so the velocity, static pressure and static temperature start BLANK (as the supersonic freestream does),
# and Save refuses a blank one and a zero velocity: a supersonic inflow needs Mach > 1, which a zero
# velocity cannot have. The old seed (0 0 0), 101325, 300 was FoamFlow-invented.
_SSI_VALUE_C = 'src/finiteVolume/fields/fvPatchFields/fvPatchField/fvPatchField.C:89-103'
SEEDS['supersonicInflow'] = ('<supersonicInflow xmlns="https://foamflow.org"><velocity><x></x><y></y><z></z>'
                             '</velocity><staticPressure></staticPressure><staticTemperature></staticTemperature>'
                             '</supersonicInflow>')
SSI_LABELS = {'velocity_x': 'X-Velocity', 'velocity_y': 'Y-Velocity', 'velocity_z': 'Z-Velocity',
              'static_pressure': 'Static Pressure', 'static_temperature': 'Static Temperature'}
SSI_ENTRIES = (('velocity_x', "the patch value 'value' of U (fixedValue)"),
               ('velocity_y', "the patch value 'value' of U (fixedValue)"),
               ('velocity_z', "the patch value 'value' of U (fixedValue)"),
               ('static_pressure', "the patch value 'value' of p (fixedValue)"),
               ('static_temperature', "the patch value 'value' of T (fixedValue)"))


def supersonic_inflow_refusal(values: dict, labels: Optional[dict] = None) -> Optional[tuple]:
    """``(field, code, message)``: a blank supersonic-inflow entry (no v13 default) or a zero velocity
    (a supersonic inflow needs Mach > 1); else None. A non-number is the family's number check's to answer."""
    labels = {**SSI_LABELS, **(labels or {})}
    for name, entry in SSI_ENTRIES:
        if name in values and _v13.blank(values.get(name)):
            enter = 'the supersonic inflow velocity component' if name.startswith('velocity') else 'a number'
            return name, 'missing', _v13.required_text(labels[name], entry, _SSI_VALUE_C, enter)
    v = [_v13.number_of(values.get(f'velocity_{a}')) for a in 'xyz']
    if all(x is not None for x in v) and all(x == 0 for x in v):
        return ('velocity_x', 'out_of_range',
                f"{labels['velocity_x']}: a zero velocity has Mach number 0, and a supersonic inflow needs a "
                f'Mach number above 1; enter the supersonic inflow velocity (x y z).')
    return None


def _ssi_check(values, env=None):
    return supersonic_inflow_refusal(values)


def _ssi_tables():
    import dataclasses
    out = []
    for t in TABLES:
        if t.key == 'supersonicInflow':
            fields = tuple(dataclasses.replace(f, default=_seed_default('supersonicInflow', f.path[len(
                '/supersonicInflow/'):])) for f in t.fields)
            t = dataclasses.replace(t, check=_ssi_check, fields=fields)
        out.append(t)
    return out


TABLES = _ssi_tables()
__all__ = __all__ + ['supersonic_inflow_refusal']

# ------------------------------------------------------- GW.7 PF-28 (2026-12-11; module tail)
# The volume fraction and p_rgh beside outletPhaseMeanVelocity. v13's seven incompressibleVoF cases state two pairs:
# DTCHull, DTCHullMoving, DTCHullWave, planingHullW3 and rotatingCube alpha variableHeightFlowRate with p_rgh
# zeroGradient (the default here, leaf absent); wave and forcedUpstreamWave, patch right, alpha zeroGradient with
# p_rgh fixedFluxPressure.
OCO_FRACTION = 'volume_fraction'
OCO_FRACTION_PATH = '/openChannelOutlet/volumeFraction'
OCO_FRACTION_FORMS = ('variableHeightFlowRate', 'zeroGradient')


def open_channel_fraction(db, xpath) -> str:
    """The stored volume fraction form of an open-channel outlet; variableHeightFlowRate when none is."""
    stored = db.getValue(xpath + OCO_FRACTION_PATH) if db.exists(xpath + OCO_FRACTION_PATH) else ''
    return stored if stored in OCO_FRACTION_FORMS else OCO_FRACTION_FORMS[0]


def _oco_fraction_steps(xpath, form) -> list:
    from foamflow.coredb import coredb
    from .thermo_coupled_wall import optional_choice_steps
    db = coredb.CoreDB()
    if not form or form == open_channel_fraction(db, xpath):
        return []
    return optional_choice_steps(db, xpath, OCO_FRACTION_PATH, form, OCO_FRACTION, None)


def _oco_fraction_table(t):
    import dataclasses
    return dataclasses.replace(t, read=_oco_read, fields=t.fields + (Field(
        OCO_FRACTION, OCO_FRACTION_PATH, 'choice', 'Volume Fraction', choices=OCO_FRACTION_FORMS, leaf=False,
        default=OCO_FRACTION_FORMS[0],
        description='variableHeightFlowRate (default): alpha variableHeightFlowRate with p_rgh zeroGradient, as '
                    'DTCHull; zeroGradient: alpha zeroGradient with p_rgh fixedFluxPressure, as wave'),))


def _oco_read(db, ctx) -> dict:
    return {'mean_velocity': db.getValue(ctx['xpath'] + '/openChannelOutlet/meanVelocity'),
            OCO_FRACTION: open_channel_fraction(db, ctx['xpath'])}


TABLES = [_oco_fraction_table(t) if t.key == 'openChannelOutlet' else t for t in TABLES]
__all__ = __all__ + ['OCO_FRACTION', 'OCO_FRACTION_FORMS', 'open_channel_fraction']
