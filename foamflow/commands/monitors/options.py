# -*- coding: utf-8 -*-
"""The option rows the monitor dialogs share, as plain functions on texts
(work package S4-5). The dialogs keep their widgets; what a row means, its
default, how a stored option is shown and how typed text is read (with the
dialogs' own refusal texts, raised as ``ValueError``) live here, and the
operations call the same functions.

* Write Control row (write_control.py): the choices, the interval rule.
* Advanced group (monitor_options.py, kinds force / point / surface / volume,
  and 'generic' for the function object dialog's cadence rows).
* fieldAverage and streamline groups (fo_options_groups.py).
* the typed function object settings (generic_fo_group.py).

A text dict uses the command's keys (``run_times``, ``bin_direction`` ...).
"""
from __future__ import annotations

import math

from foamflow.openfoam.function_objects.cadence import INTERVAL_FREE_CONTROLS, TIME_CONTROLS

# --------------------------------------------------------------------------- write control
WRITE_CONTROLS = (
    ('timeStep', 'Every Write Interval steps'),
    ('writeTime', 'At write time'),
    # R2-fix5 GFOS BFS-078: v13 timeControl.C:32-43; the time-valued ones take Write Interval in time units
    ('outputTime', 'At output time'),
    ('runTime', 'Every Write Interval of run time'),
    ('adjustableRunTime', 'Every Write Interval of run time (adjusts time step)'),
    ('clockTime', 'Every Write Interval seconds of wall-clock time'),
    ('cpuTime', 'Every Write Interval seconds of CPU time'),
    ('runTimes', 'Listed run times (Advanced)'),  # MA-046
)
WRITE_CONTROL_VALUES = tuple(v for v, _t in WRITE_CONTROLS)


def interval_enabled(write_control: str) -> bool:
    """The Write Interval box is used by this control."""
    return write_control not in INTERVAL_FREE_CONTROLS


def parse_write_interval(text: str, name: str, write_control: str = 'timeStep') -> str:
    """The Write Interval text for ``write_control``: whole steps, or a positive time for
    the run/clock/CPU-time controls (ValueError otherwise)."""
    from foamflow.base.monitor.monitor import PWriteInterval
    if write_control in TIME_CONTROLS:
        from foamflow_core.pfloat import PFloat
        return str(PFloat(text, name, low=0, lowInclusive=False))
    return str(PWriteInterval(text, name, low=0, lowInclusive=False))


FIXED_LOCATION_SCHEMES = ('cell', 'cellPoint', 'cellPointFace', 'cellPatchConstrained', 'pointMVC')


# --------------------------------------------------------------------------- the Advanced group
def words(text: str) -> list:
    return [w for w in str(text).replace(',', ' ').split() if w]


def _finite(text) -> float:
    """float(text), refusing nan and inf (FF-0817: they pass every "<= 0" check and v13 cannot read them)."""
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(text)
    return value


def _floats(text: str, what: str) -> list:
    try:
        return [_finite(w) for w in words(text)]
    except ValueError:
        raise ValueError(f'{what}: enter numbers separated by spaces') from None


KINDS = ('force', 'point', 'surface', 'volume', 'generic')
_COMMON = {'run_times': '', 'run_frequencies': '', 'run_repeat': False, 'start_time': '', 'end_time': ''}
_KIND_ROWS = {
    'force': {'bin_forces': False, 'n_bin': 10, 'bin_direction': '1 0 0', 'bin_cumulative': False,
              'porosity': False, 'direct_force_density': False, 'fd': 'fD'},
    'surface': {'face_zone': '', 'patches': '', 'write_number_of_faces': False, 'write_area': False,
                'weight_fields': ''},
    'volume': {'write_number_of_cells': False, 'write_volume': False, 'scale_factor': '1', 'weight_fields': ''},
    'point': {}, 'generic': {},
}


def advanced_defaults(kind: str) -> dict:
    """What the Advanced rows of ``kind`` show in a new dialog."""
    out = dict(_COMMON)
    if kind != 'point':
        out['log'] = False
    out.update(_KIND_ROWS[kind])
    return out


def advanced_values(kind: str, options: dict) -> dict:
    """The Advanced rows for stored ``options`` (MonitorBaseConfiguration.options)."""
    options = options or {}
    out = advanced_defaults(kind)
    out['run_times'] = ' '.join(f'{t:g}' for t in options.get('times', []))
    out['run_frequencies'] = ' '.join(f'{t:g}:{f:g}' for t, f in options.get('frequencies', []))
    out['run_repeat'] = bool(options.get('repeat'))
    for key, name in (('start_time', 'startTime'), ('end_time', 'endTime')):
        out[key] = f'{options[name]:g}' if options.get(name) is not None else ''
    if 'log' in out:
        out['log'] = bool(options.get('log'))
    if kind == 'force':
        bins = options.get('binData') or {}
        out['bin_forces'] = bool(bins)
        if bins:
            out['n_bin'] = max(2, int(bins.get('nBin', 10)))
            out['bin_direction'] = ' '.join(f'{v:g}' for v in bins.get('direction', [1, 0, 0]))
            out['bin_cumulative'] = bool(bins.get('cumulative'))
        out['porosity'] = bool(options.get('porosity'))
        out['direct_force_density'] = bool(options.get('directForceDensity'))
        out['fd'] = str(options.get('fD') or 'fD')
    elif kind == 'surface':
        out['face_zone'] = str(options.get('faceZone') or '')
        out['patches'] = ' '.join(options.get('patches') or [])
        out['write_number_of_faces'] = bool(options.get('writeNumberOfFaces'))
        out['write_area'] = bool(options.get('writeArea'))
        out['weight_fields'] = ' '.join(options.get('weightFields') or [])
    elif kind == 'volume':
        out['write_number_of_cells'] = bool(options.get('writeNumberOfCells'))
        out['write_volume'] = bool(options.get('writeVolume'))
        out['scale_factor'] = f"{options.get('scaleFactor', 1):g}"
        out['weight_fields'] = ' '.join(options.get('weightFields') or [])
    return out


def read_advanced(kind: str, write_control: str, values: dict) -> dict:
    """The options that differ from the v13 default; ValueError for text that is not a valid entry.
    ``values`` holds every row (see :func:`advanced_defaults`)."""
    v = {**advanced_defaults(kind), **(values or {})}
    options = {}
    if write_control == 'runTimes':
        times = _floats(v['run_times'], 'Run Times')
        pairs = []
        for word in words(v['run_frequencies']):
            parts = word.split(':')
            if len(parts) != 2:
                raise ValueError('Run Frequencies: enter time:interval pairs such as 0:0.1 1:0.5')
            pairs.append([float(parts[0]), float(parts[1])])
        if not times and not pairs:
            raise ValueError('The write control "Listed run times" needs Run Times or Run Frequencies.')
        if times:
            options['times'] = times
        else:
            options['frequencies'] = pairs
            if v['run_repeat']:
                options['repeat'] = True
    for key, name, what in (('start_time', 'startTime', 'Start Time'), ('end_time', 'endTime', 'End Time')):
        value = _floats(v[key], what)
        if len(value) > 1:
            raise ValueError(f'{what}: enter one number')
        if value:
            options[name] = value[0]
    if options.get('endTime', float('inf')) <= options.get('startTime', float('-inf')):
        raise ValueError('End Time must be later than Start Time')
    if kind == 'force':
        if v['bin_forces']:
            direction = _floats(v['bin_direction'], 'Bin direction')
            if len(direction) != 3 or not any(direction):
                raise ValueError('Bin direction: enter three numbers, not all zero')
            options['binData'] = {'nBin': int(v['n_bin']), 'direction': direction,
                                  'cumulative': bool(v['bin_cumulative'])}
        if v['porosity']:
            options['porosity'] = True
        if v['direct_force_density']:
            options['directForceDensity'] = True
            if (fd := str(v['fd']).strip()) and fd != 'fD':
                options['fD'] = fd
    elif kind == 'surface':
        if zone := str(v['face_zone']).strip():
            options['faceZone'] = zone
        elif patches := words(v['patches']):
            options['patches'] = patches
        for key, name in (('write_number_of_faces', 'writeNumberOfFaces'), ('write_area', 'writeArea')):
            if v[key]:
                options[name] = True
        if weights := words(v['weight_fields']):
            options['weightFields'] = weights
    elif kind == 'volume':
        for key, name in (('write_number_of_cells', 'writeNumberOfCells'), ('write_volume', 'writeVolume')):
            if v[key]:
                options[name] = True
        scale = _floats(v['scale_factor'], 'Scale factor')
        if len(scale) != 1:
            raise ValueError('Scale factor: enter one number')
        if scale[0] != 1.0:
            options['scaleFactor'] = scale[0]
        if weights := words(v['weight_fields']):
            options['weightFields'] = weights
    if v.get('log'):
        options['log'] = True
    return options


# --------------------------------------------------------------------------- fieldAverage (BFS-079)
def _number(text: str, what: str) -> float:
    try:
        return _finite(text)
    except (TypeError, ValueError):
        raise ValueError(f'{what}: enter a number') from None


def _vector(text: str, what: str) -> list:
    try:
        values = [_finite(w) for w in words(text)]
    except ValueError:
        values = []
    if len(values) != 3:
        raise ValueError(f'{what}: enter three numbers')
    return values


AVERAGE_BASES = (('iteration', 'Time steps (iteration)'), ('time', 'Time'))


def average_defaults() -> dict:
    return {'base': 'iteration', 'window': '', 'window_name': '', 'restart_on_restart': False,
            'restart_on_output': False, 'periodic_restart': False, 'restart_period': '',
            'mean_off_fields': '', 'prime2_mean_fields': ''}


def average_values(options: dict) -> dict:
    options = options or {}
    return {'base': options.get('base', 'iteration'),
            'window': f"{options['window']:g}" if options.get('window') else '',
            'window_name': str(options.get('windowName') or ''),
            'restart_on_restart': bool(options.get('restartOnRestart')),
            'restart_on_output': bool(options.get('restartOnOutput')),
            'periodic_restart': bool(options.get('periodicRestart')),
            'restart_period': f"{options['restartPeriod']:g}" if options.get('restartPeriod') else '',
            'mean_off_fields': ' '.join(options.get('meanOffFields') or []),
            'prime2_mean_fields': ' '.join(options.get('prime2MeanFields') or [])}


def read_average(values: dict) -> dict:
    """Only what differs from the monitor's default; ValueError for text that is not a number."""
    v = {**average_defaults(), **(values or {})}
    options = {}
    if v['base'] != 'iteration':
        options['base'] = v['base']
    if str(v['window']).strip():
        window = _number(v['window'], 'Moving window')
        if window <= 0:
            raise ValueError('Moving window must be greater than zero.')
        options['window'] = window
        if name := str(v['window_name']).strip():
            options['windowName'] = name
    for key, name in (('restart_on_restart', 'restartOnRestart'), ('restart_on_output', 'restartOnOutput')):
        if v[key]:
            options[name] = True
    if v['periodic_restart']:
        period = _number(v['restart_period'], 'Restart period')
        if period <= 0:
            raise ValueError('Restart period must be greater than zero.')
        options['periodicRestart'] = True
        options['restartPeriod'] = period
    if names := words(v['mean_off_fields']):
        options['meanOffFields'] = names
    if names := words(v['prime2_mean_fields']):
        options['prime2MeanFields'] = names
    return options


# --------------------------------------------------------------------------- streamlines (MA-040)
SEED_TYPES = (('lineUniform', 'Uniform line'), ('points', 'Points'), ('sphereRandom', 'Random in a sphere'),
              ('boundaryRandom', 'Random on boundaries'))
TRACK_MODES = (('nSubCycle', 'Automatic, sub-cycles per cell'), ('trackLength', 'Fixed track length'))


def streamline_defaults() -> dict:
    return {'seed_type': 'lineUniform', 'start': '0 0 0', 'end': '1 0 0', 'points': '', 'ordered': False,
            'centre': '0 0 0', 'radius': '1', 'patches': '', 'n_points': '10', 'track_mode': 'nSubCycle',
            'track_value': '5', 'life_time': '10000', 'direction': 'forward', 'write_age': True,
            'outside': False, 'velocity': 'U'}


def streamline_values(options: dict) -> dict:
    from foamflow.openfoam.function_objects.collateral_fields import LEGACY_STREAMLINE_DIRECTIONS
    o = options or {}
    join = lambda v: ' '.join(f'{x:g}' for x in v)  # noqa: E731
    mode = 'trackLength' if o.get('trackLength') else 'nSubCycle'
    direction = o.get('direction', 'forward')
    return {'seed_type': o.get('seedType', 'lineUniform'), 'start': join(o.get('start', [0, 0, 0])),
            'end': join(o.get('end', [1, 0, 0])), 'points': '; '.join(join(p) for p in o.get('points', [])),
            'ordered': bool(o.get('ordered')), 'centre': join(o.get('centre', [0, 0, 0])),
            'radius': f"{o.get('radius', 1):g}", 'patches': ' '.join(o.get('patches') or []),
            'n_points': str(o.get('nPoints', 10)), 'track_mode': mode, 'track_value': f"{o.get(mode, 5):g}",
            'life_time': str(o.get('lifeTime', 10000)),
            'direction': LEGACY_STREAMLINE_DIRECTIONS.get(direction, direction),  # FA-A29-2
            'write_age': o.get('writeAge', True) is not False, 'outside': bool(o.get('outside')),
            'velocity': str(o.get('velocity') or 'U')}


def _count(text: str) -> int:
    if not text.isdigit() or int(text) < 1:
        raise ValueError('Number of seeds must be a whole number of at least 1.')
    return int(text)


def read_streamline(values: dict) -> dict:
    """Streamline options; the defaults of the static template (see applyStreamLineOptions) are not stored."""
    v = {**streamline_defaults(), **(values or {})}
    options = {}
    seed = v['seed_type']
    n = str(v['n_points']).strip()
    if seed == 'lineUniform':
        start, end = _vector(v['start'], 'Line start'), _vector(v['end'], 'Line end')
        if start != [0, 0, 0] or end != [1, 0, 0] or n != '10':
            options.update(start=start, end=end, nPoints=_count(n))
    elif seed == 'points':
        points = [_vector(p, 'Points') for p in str(v['points']).split(';') if p.strip()]
        if not points:
            raise ValueError('Points: enter at least one point')
        options.update(seedType='points', points=points, ordered=bool(v['ordered']))
    elif seed == 'sphereRandom':
        options.update(seedType=seed, centre=_vector(v['centre'], 'Sphere centre'),
                       radius=_number(v['radius'], 'Sphere radius'), nPoints=_count(n))
    else:
        patches = words(v['patches'])
        if not patches:
            raise ValueError('Boundaries: enter at least one patch')
        options.update(seedType=seed, patches=patches, nPoints=_count(n))
    value = _number(v['track_value'], 'Sub-cycles / track length')
    if value <= 0:
        raise ValueError('Sub-cycles / track length must be greater than zero.')
    if v['track_mode'] == 'trackLength':
        options['trackLength'] = value
    elif value != int(value):
        # FF-0817: v13 holds nSubCycle as a label (streamlines.H:168), so 2.5 runs as 2; it was cut without a word
        raise ValueError(f'Sub-cycles must be a whole number: OpenFOAM keeps a whole number of sub-cycles, so '
                         f'{value:g} would run as {int(value)}. Enter {int(value)} or {int(value) + 1}, '
                         f'or choose Track length.')
    elif value != 5:
        options['nSubCycle'] = int(value)
    life = str(v['life_time']).strip()
    if not life.isdigit() or int(life) < 1:
        raise ValueError('Life time must be a whole number of at least 1.')
    if int(life) != 10000:
        options['lifeTime'] = int(life)
    if v['direction'] != 'forward':
        options['direction'] = v['direction']
    if not v['write_age']:
        options['writeAge'] = False
    options.update(_tracked_velocity(v), **({'outside': True} if v['outside'] else {}))
    return options


# --------------------------------------------------------------------------- typed function objects (BFS-083/084)
MULTILINE_KINDS = ('raw', 'strings', 'pairs', 'merge', 'code')


def generic_rows(key: str) -> list:
    """[(variant or '', Key)] of typed function object ``key``, in the form's order."""
    from foamflow.openfoam.function_objects import generic_fo as gfo
    if not gfo.isGenericKey(key):
        return []
    spec = gfo.GENERIC_SPECS[key]
    rows = [('', k) for k in spec.keys]
    for variant, keys in (spec.variants or {}).items():
        rows += [(variant, k) for k in keys]
    return rows


def generic_widget_default(k):
    """What a new row shows: a check box its default, a choice its default ('' = the v13 default), text empty."""
    if k.kind == 'bool':
        return bool(k.default)
    if k.kind == 'choice':
        return k.default if k.default is not None else ''
    return ''


def generic_defaults(key: str) -> dict:
    """The typed settings of a new ``key``: {'variant', 'item_name', 'params': {(variant, name): value}}
    flattened per variant as {'params': {name: value}} for the first variant."""
    from foamflow.openfoam.function_objects import generic_fo as gfo
    if not gfo.isGenericKey(key):
        return {}
    spec = gfo.GENERIC_SPECS[key]
    out = {'params': {}}
    variant = ''
    if spec.variants:
        variant = next(iter(spec.variants))
        out['variant'] = variant
        out['item_name'] = 'set1' if spec.type == 'sets' else 'surface1'
    for v, k in generic_rows(key):
        if v in ('', variant):
            out['params'][k.name] = generic_widget_default(k)
    return out


def generic_values(key: str, options: dict) -> dict:
    """The typed settings for stored ``options`` ({'params', 'variant', 'itemName'})."""
    out = generic_defaults(key)
    if not out:
        return out
    options = options or {}
    params = options.get('params') or {}
    if options.get('variant'):
        out['variant'] = options['variant']
        out['item_name'] = options.get('itemName') or out.get('item_name', '')
        out['params'] = {k.name: generic_widget_default(k) for v, k in generic_rows(key) if v in ('', out['variant'])}
    for name in list(out['params']):
        if name in params:
            value = params[name]
            out['params'][name] = value if not isinstance(value, (int, float)) or isinstance(value, bool) \
                else str(value)
    return out


def _generic_text(k, value):
    if k.kind == 'bool':
        return bool(value)
    if k.kind == 'choice':
        return value or ''
    return '' if value is None else str(value).strip()


def read_generic(key: str, values: dict) -> dict:
    """Monitor options for typed ``key`` from its settings ({'variant', 'item_name', 'params'})."""
    from foamflow.openfoam.function_objects import generic_fo as gfo
    options = gfo.defaultOptions(key)
    values = values or {}
    spec = gfo.GENERIC_SPECS[key]
    variant = (values.get('variant') or (next(iter(spec.variants)) if spec.variants else '')) or ''
    given = values.get('params') or {}
    params = {}
    for v, k in generic_rows(key):
        if v in ('', variant):
            value = _generic_text(k, given[k.name]) if k.name in given else generic_widget_default(k)
            if k.kind == 'bool' or value not in ('', None):
                params[k.name] = value
    options['params'] = params
    if spec.variants:
        options['variant'] = variant
        options['itemName'] = str(values.get('item_name', 'set1' if spec.type == 'sets' else 'surface1')).strip()
    return options


# FF-0773 (2026-11-30, owner rule: v13 is the source of bounds). Under writeControl timeStep v13 reads the interval
# with default 0 (timeControl.C:122) and runs every step for any value up to 1 (:266), so 0 is accepted there.
# writeTime / outputTime take the interval as a count of write times and run on its remainder (:278): 1 or more.
# The run / clock / CPU-time controls divide by it (:289, :315, :330): greater than 0. Each refusal names the
# v13 reason.
_parse_write_interval_before_ff0773 = parse_write_interval


def parse_write_interval(text: str, name: str, write_control: str = 'timeStep') -> str:  # noqa: F811
    """The Write Interval text for ``write_control`` (ValueError with the v13 reason otherwise)."""
    try:
        value = float(str(text).strip())
    except ValueError:
        value = None
    if value is not None:
        if write_control == 'timeStep' and value <= 0:
            # Q3 (owner decision 2026-12-02): v13 reads the interval as a label and runs every step for any
            # value of 1 or less (timeControl.C:262-266), so 0 and negatives are accepted as whole steps.
            if not value.is_integer():
                raise ValueError(f'{name} must be a whole number of time steps under "timeStep" '
                                 f'(1 or less runs every step, timeControl.C:266).')
            return str(int(value))
        if write_control in ('writeTime', 'outputTime') and value < 1:
            raise ValueError(f'{name} must be a whole number of write times of 1 or more under "{write_control}": '
                             f'OpenFOAM 13 runs the function object on every Write Interval-th write time '
                             f'(timeControl.C:278).')
        if write_control in TIME_CONTROLS and value <= 0:
            raise ValueError(f'{name} must be greater than 0 under "{write_control}": OpenFOAM 13 divides the '
                             f'elapsed time by it (timeControl.C:289-330).')
    return _parse_write_interval_before_ff0773(text, name, write_control)


parse_write_interval.__wrapped__ = _parse_write_interval_before_ff0773


# GW.7 n2: the vector field the streamlines follow (v13 streamlines.C: dict.lookupOrDefault("U", word("U"))),
# for example U.water of a multiphase case or reconstruct(phi). At the end: no cited line above moves.
def _tracked_velocity(v: dict) -> dict:
    name = str(v['velocity'] or '').strip()
    if len(name.split()) != 1 or set(name) & set(';{}"'):
        raise ValueError('Velocity field must be the name of one vector field, for example U, U.water or '
                         'reconstruct(phi).')
    return {} if name == 'U' else {'velocity': name}


# D-FMPH (r1119-b): the phase of a force monitor on a multiphaseEuler region (v13 forcesBase.C:658-680 `phase`).
# '' = Automatic (the region's first phase, see forces.applyMultiphaseForces). At the end: no cited line above moves.
_KIND_ROWS['force']['phase'] = ''
_advanced_values_without_phase = advanced_values
_read_advanced_without_phase = read_advanced


def advanced_values(kind: str, options: dict) -> dict:  # noqa: F811
    out = _advanced_values_without_phase(kind, options)
    if kind == 'force':
        out['phase'] = str(options.get('phase') or '')
    return out


def read_advanced(kind: str, write_control: str, values: dict) -> dict:  # noqa: F811
    options = _read_advanced_without_phase(kind, write_control, values)
    if kind == 'force' and (phase := str((values or {}).get('phase') or '').strip()):
        if len(phase.split()) != 1:
            raise ValueError('Phase: enter one phase name')
        options['phase'] = phase
    return options


advanced_values.__wrapped__ = _advanced_values_without_phase
read_advanced.__wrapped__ = _read_advanced_without_phase
