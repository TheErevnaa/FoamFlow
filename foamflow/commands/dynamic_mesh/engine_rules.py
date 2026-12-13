# -*- coding: utf-8 -*-
"""Rules of the multiValveEngine page of the Dynamic Mesh page (work package
S5-2), ported from view/setup/dynamic_mesh/multivalve_engine/engine_page.py:
the page and its Valve dialog as plain values, their checks (the page's
sentences) and the objects the page's Save builds, with the AUD-135 rule that
an unchanged part leaves the model's own topoChanger / zonesGenerator /
meshSequence object alone (the Topology Tools panel writes them too).

Values hold texts as typed. Tables are lists of rows of cell texts:
``piston_rows`` / a valve's ``rows`` [time, lift]; ``zones`` [name, shape,
zone type, point1, point2, radius, move update (bool), radius2, words];
``mesh_sequence_events`` [user time, time name, source, status, notes].
"""
from __future__ import annotations

import copy

from foamflow.base.dynamic_mesh.mesh_sequence import (MeshSequence, MeshSequenceBaseMeshPolicy, MeshSequenceEvent,
                                                      MeshSequenceSourceKind)
from foamflow.base.dynamic_mesh.mover_multivalve_engine import (EngineComponent, MotionLaw, MotionLawType,
                                                                MultiValveEngine)
from foamflow.base.dynamic_mesh.topo_changer import TopoChanger, TopoChangerType
from foamflow.base.dynamic_mesh.zones_generator import GeneratedZone, ZonesGenerator, ZoneShape, ZoneType
from foamflow.base.xml_helper import Vector
from foamflow_core.pfloat import PFloat

from .rules import DynamicMeshInputError

#: FA-A06-8: the interpolationWeights types a Function1 table accepts (Table.C:155-160):
#: linearInterpolationWeights.H:61, splineInterpolationWeights.H:62, stepInterpolationWeights.H:64
TABLE_INTERPOLATION_SCHEMES = ('linear', 'spline', 'step')
OUT_OF_BOUNDS = ('repeat', 'clamp')

TEXT_KEYS = ('sliding', 'liner', 'piston_patches', 'piston_axis', 'con_rod_length', 'stroke', 'piston_frozen',
             'piston_static_frozen', 'piston_max_motion', 'piston_travel', 'piston_cosine', 'piston_moving_zones',
             'piston_frozen_zones', 'topo_times_include', 'topo_repeat', 'topo_time_delta',
             'mesh_sequence_target_root', 'mesh_sequence_times_target', 'mesh_sequence_selected_base')
FLAG_KEYS = ('topo_enabled', 'mesh_sequence_enabled')
CHOICES = {
    'piston_law': tuple(m.value for m in (MotionLawType.CRANK_CONNECTING_ROD, MotionLawType.TABLE)),
    'mesh_sequence_source': tuple(m.value for m in MeshSequenceSourceKind),
    'mesh_sequence_base_policy': tuple(m.value for m in MeshSequenceBaseMeshPolicy),
}
TABLE_KEYS = {'piston_rows': 2, 'zones': 9, 'mesh_sequence_events': 5}
KEYS = TEXT_KEYS + FLAG_KEYS + tuple(CHOICES) + tuple(TABLE_KEYS) + ('valves',)

VALVE_TEXT_KEYS = ('name', 'patches', 'axis', 'min_lift', 'frozen', 'static_frozen', 'max_motion', 'travel',
                   'cosine', 'interp')
VALVE_KEYS = VALVE_TEXT_KEYS + ('out_of_bounds', 'rows', 'moving_zones', 'frozen_zones')


def _refused(message, field='values', reason='refused'):
    return DynamicMeshInputError(message, field=field, reason=reason)


def _vec(parts) -> Vector:
    p = (list(parts) + ['0', '0', '0'])[:3]
    return Vector(PFloat(str(p[0])), PFloat(str(p[1])), PFloat(str(p[2])))


def _axis_text(v: Vector) -> str:
    return '' if v is None else ' '.join(str(c) for c in v.toFloatList())   # Q-DMPHYS-16: a blank axis


def _vector_text(v: Vector) -> str:
    """The components as stored (a valve's axis is rebuilt from this text at Save)."""
    return '' if v is None else ' '.join(str(c) for c in (v.x, v.y, v.z))


def axis_issue(text: str, label: str) -> str:
    """AUD-138: movingObject.C:273 uses the axis as the motion direction, so it must be a non-zero vector."""
    try:
        parts = [float(x) for x in text.split()]
    except ValueError:
        return f'{label} must be three numbers.'
    if len(parts) != 3 or not any(parts):
        return f'{label} must be a non-zero vector of three numbers.'
    return ''


def number_issue(text, label):
    """FA-A06-8: maxMotionDistance is a scalar (movingObject.C:276-278); blank keeps the v13 default."""
    text = (text or '').strip()
    if not text:
        return ''
    try:
        float(text)
    except (ValueError, OverflowError):
        return f'{label} must be a number (got "{text}").'
    return ''


def unique_valve_name(valves) -> str:
    """AUD-122: the first valveN not taken (len+1 repeats a name after a removal)."""
    taken = {v.name for v in valves}
    n = len(valves) + 1
    while f'valve{n}' in taken:
        n += 1
    return f'valve{n}'


# ---------------------------------------------------------------------------
# tables

def _cells(row, width) -> list:
    row = list(row or [])
    return [(c if isinstance(c, bool) else str('' if c is None else c)) for c in row] + [''] * (width - len(row))


def _text(cell) -> str:
    return cell.strip() if isinstance(cell, str) else ''


def full_rows(rows) -> list:
    """_LiftTableEditor.values: the (time, lift) rows with both cells filled, stripped."""
    out = []
    for row in rows or []:
        t, lift = (_text(c) for c in _cells(row, 2)[:2])
        if t and lift:
            out.append((t, lift))
    return out


def half_filled_rows(rows) -> list:
    """FA-A33-4: 1-based numbers of rows with one cell filled and the other empty."""
    bad = []
    for r, row in enumerate(rows or []):
        filled = [bool(_text(c)) for c in _cells(row, 2)[:2]]
        if any(filled) and not all(filled):
            bad.append(r + 1)
    return bad


# ---------------------------------------------------------------------------
# the Valve dialog

def valve_values(valve: EngineComponent, as_stored: bool = False) -> dict:
    """What the Valve dialog shows for ``valve`` (plus the zones no control sets, FA-A33-8);
    ``as_stored``: the axis as its stored texts (the page's list of valve objects)."""
    law = valve.motionLaw
    return {
        'name': valve.name, 'patches': ' '.join(valve.patches), 'axis': _vector_text(valve.axis) if as_stored else _axis_text(valve.axis),
        'min_lift': str(valve.minLift), 'frozen': str(valve.movingFrozenLayerThickness),
        'static_frozen': str(valve.staticFrozenLayerThickness), 'max_motion': str(valve.maxMotionDistance),
        'travel': str(valve.travelInterval), 'cosine': str(valve.cosineScale),
        'out_of_bounds': law.outOfBounds if law.outOfBounds in OUT_OF_BOUNDS else OUT_OF_BOUNDS[0],
        'interp': law.interpolationScheme, 'rows': [[str(t), str(lift)] for t, lift in law.values],
        'moving_zones': list(valve.movingZones), 'frozen_zones': list(valve.frozenZones),
    }


def new_valve_values(other_names) -> dict:
    """What Add Valve opens with next to valves called ``other_names``."""
    taken = [type('V', (), {'name': str(n)})() for n in other_names]
    return valve_values(new_valve(taken))


def new_valve(valves) -> EngineComponent:
    """Add Valve: the valve the dialog opens with."""
    return EngineComponent(name=unique_valve_name(valves), axis=_vec(['0', '0', '1']),
                           motionLaw=MotionLaw(lawType=MotionLawType.TABLE))


def valve_issue(values: dict, other_names=()) -> str:
    """AUD-122 / AUD-138 / FA-A06-8: why the Valve dialog refuses its OK ('' = fine)."""
    name = values['name'].strip()
    if not name:
        return 'A valve needs a name (v13 keys each valve by it).'
    if name in set(other_names):
        return f'Another valve is already called "{name}"; valve names must be unique.'
    if bad := axis_issue(values['axis'], 'The valve axis'):
        return bad
    if rows := half_filled_rows(values['rows']):
        return ('Lift table row(s) %s have only one of time and lift filled; fill both or clear the row.'
                % ', '.join(map(str, rows)))
    if len(full_rows(values['rows'])) < 2:
        return 'The valve lift table needs at least two (time, lift) rows.'
    if bad := number_issue(values['max_motion'], 'Valve Max Motion Distance'):
        return bad
    scheme = values['interp'].strip()
    if scheme and scheme not in TABLE_INTERPOLATION_SCHEMES:
        return (f'Valve interpolation "{scheme}" is not a table interpolation scheme '
                f'({", ".join(TABLE_INTERPOLATION_SCHEMES)}).')
    return ''


def build_valve(values: dict) -> EngineComponent:
    """The Valve dialog's result (its zones are those of ``values``: empty for a new valve)."""
    return EngineComponent(
        name=values['name'].strip() or 'valve',
        patches=values['patches'].split(),
        axis=_vec(values['axis'].split()),
        minLift=values['min_lift'].strip() or '0.01',
        movingFrozenLayerThickness=values['frozen'].strip() or '0',
        travelInterval=values['travel'].strip(),  # DF-27: blank = v13 great
        cosineScale=values['cosine'].strip(),  # DF-26: blank = v13 0
        maxMotionDistance=values['max_motion'].strip(),
        staticFrozenLayerThickness=values['static_frozen'].strip() or '0',
        movingZones=list(values.get('moving_zones') or []),
        frozenZones=list(values.get('frozen_zones') or []),
        motionLaw=MotionLaw(
            lawType=MotionLawType.TABLE,
            values=full_rows(values['rows']),
            outOfBounds=values['out_of_bounds'],
            interpolationScheme=values['interp'].strip() or 'linear'))


def edited_valve(old: EngineComponent, edited: EngineComponent) -> EngineComponent:
    """Edit Valve: FA-A33-8, no control sets the zones; the edited valve keeps the old one's."""
    edited.movingZones = list(old.movingZones)
    edited.frozenZones = list(old.frozenZones)
    return edited


def merged_valve(values, base: dict) -> dict:
    """A valve dict: ``values`` over ``base`` (a missing key = what the dialog shows), checked."""
    if not isinstance(values, dict):
        raise _refused('a valve is an object', field='valves', reason='not_an_object')
    unknown = sorted(set(values) - set(VALVE_KEYS))
    if unknown:
        raise _refused(f'valve: unknown keys {", ".join(unknown)}; known: {", ".join(VALVE_KEYS)}',
                       field=unknown[0], reason='unknown_key')
    v = {**base, **values}
    for key in VALVE_TEXT_KEYS:
        if not isinstance(v[key], str):
            raise _refused(f'valve {key} must be text', field=key, reason='not_text')
    if v['out_of_bounds'] not in OUT_OF_BOUNDS and v['out_of_bounds'] != base.get('out_of_bounds'):
        raise _refused(f'valve out_of_bounds must be one of {", ".join(OUT_OF_BOUNDS)}', field='out_of_bounds',
                       reason='not_a_choice')
    v['rows'] = _table(v['rows'], 2, 'rows')
    for key in ('moving_zones', 'frozen_zones'):
        if not isinstance(v[key], list) or not all(isinstance(x, str) for x in v[key]):
            raise _refused(f'valve {key} must be a list of zone names', field=key, reason='not_a_list')
    return v


# ---------------------------------------------------------------------------
# the page

def _zone_row(z) -> list:
    return [z.name, getattr(z.shape, 'value', str(z.shape)), getattr(z.zoneType, 'value', str(z.zoneType)),
            _axis_text(z.point1), _axis_text(z.point2), str(z.radius), bool(z.moveUpdate), str(z.radius2),
            ' '.join(zone_words(z))]


def zone_words(zone):
    from .topology_rules import zone_words as words
    return words(zone)


def engine_values(dm) -> dict:
    """What the engine page shows for the region motion ``dm``."""
    mve, topo, zones = dm.multiValveEngine, dm.topoChanger, dm.zonesGenerator
    seq = dm.meshSequence or MeshSequence()
    p = mve.piston
    return {
        'sliding': ' '.join(mve.slidingPatches), 'liner': ' '.join(mve.linerPatches),
        'piston_patches': ' '.join(p.patches), 'piston_axis': _axis_text(p.axis),
        'piston_law': (p.motionLaw.lawType.value if p.motionLaw.lawType.value in CHOICES['piston_law']
                       else CHOICES['piston_law'][0]),
        'con_rod_length': str(p.motionLaw.conRodLength), 'stroke': str(p.motionLaw.stroke),
        'piston_rows': [[str(t), str(lift)] for t, lift in p.motionLaw.values],
        'piston_frozen': str(p.movingFrozenLayerThickness), 'piston_travel': str(p.travelInterval),
        'piston_max_motion': str(p.maxMotionDistance), 'piston_static_frozen': str(p.staticFrozenLayerThickness),
        'piston_cosine': str(p.cosineScale), 'piston_moving_zones': ' '.join(p.movingZones),
        'piston_frozen_zones': ' '.join(p.frozenZones),
        'valves': [valve_values(v) for v in mve.valves],
        'topo_enabled': topo.changerType == TopoChangerType.MESH_TO_MESH,
        'topo_times_include': topo.timesInclude, 'topo_repeat': str(topo.repeat),
        'topo_time_delta': str(topo.timeDelta),
        'mesh_sequence_enabled': bool(seq.enabled),
        'mesh_sequence_source': getattr(seq.sourceKind, 'value', None) or CHOICES['mesh_sequence_source'][0],
        'mesh_sequence_target_root': seq.targetRoot, 'mesh_sequence_times_target': seq.meshTimesTarget,
        'mesh_sequence_base_policy': (getattr(seq.baseMeshPolicy, 'value', None)
                                      or CHOICES['mesh_sequence_base_policy'][0]),
        'mesh_sequence_selected_base': seq.selectedBaseTime,
        'mesh_sequence_events': [[e.userTime, e.timeName, e.sourcePath, e.validationStatus, e.notes]
                                 for e in seq.events],
        'zones': [_zone_row(z) for z in zones.zones],
    }


def _table(rows, width, key) -> list:
    if not isinstance(rows, list) or not all(isinstance(r, (list, tuple)) and len(r) <= width for r in rows):
        raise _refused(f'{key} must be a list of rows of at most {width} cells', field=key, reason='not_a_table')
    return [_cells(r, width) for r in rows]


def merged(dm, values: dict) -> dict:
    """``values`` over what the page shows (a missing key = as shown), types checked."""
    if not isinstance(values, dict):
        raise _refused('engine: an object is needed', reason='not_an_object')
    unknown = sorted(set(values) - set(KEYS))
    if unknown:
        raise _refused(f'engine: unknown keys {", ".join(unknown)}; known: {", ".join(KEYS)}',
                       field=unknown[0], reason='unknown_key')
    cur = engine_values(dm)
    v = {**cur, **values}
    for key in TEXT_KEYS:
        if not isinstance(v[key], str):
            raise _refused(f'{key} must be text', field=key, reason='not_text')
    for key in FLAG_KEYS:
        if not isinstance(v[key], bool):
            raise _refused(f'{key} must be true or false', field=key, reason='not_a_flag')
    for key, choices in CHOICES.items():
        if v[key] not in choices and v[key] != cur.get(key):     # a stored value is kept (SH-031)
            raise _refused(f'{key} must be one of {", ".join(choices)}', field=key, reason='not_a_choice')
    for key, width in TABLE_KEYS.items():
        v[key] = _table(v[key], width, key)
    if not isinstance(v['valves'], list):
        raise _refused('valves must be a list of valve objects', field='valves', reason='not_a_list')
    return v


def page_values(values: dict) -> dict:
    """The page's own dict (every key) with its tables as rows of cells."""
    v = dict(values)
    for key, width in TABLE_KEYS.items():
        v[key] = _table(v[key], width, key)
    return v


def validate_engine(v: dict) -> None:
    """AUD-122 / AUD-138 / AUD-110: the page's check before Save builds anything (the page's sentence)."""
    if bad := (axis_issue(v['piston_axis'], 'The piston axis')
               or number_issue(v['piston_max_motion'], 'Piston Max Motion Distance')):  # FA-A06-8
        raise _refused(bad, field='piston_axis' if 'axis' in bad else 'piston_max_motion')
    if v['piston_law'] == MotionLawType.TABLE.value and len(full_rows(v['piston_rows'])) < 2:
        raise _refused('The piston lift table needs at least two (time, lift) rows.', field='piston_rows')
    names = [str(x['name'] if isinstance(x, dict) else x.name).strip() for x in v['valves']]
    if not all(names) or len(set(names)) != len(names):
        raise _refused('Valve names must be unique and not empty.', field='valves')
    known = {m.value for m in ZoneShape}
    for row in v['zones']:
        cell = [_text(c) for c in row]
        if not cell[0]:
            continue
        if cell[1] and cell[1] not in known:
            raise _refused(f'Generated zone "{cell[0]}": "{cell[1]}" is not a v13 zone shape '
                           f'({", ".join(sorted(known))}).', field='zones')
        if cell[2] and cell[2] not in {m.value for m in ZoneType}:
            raise _refused(f'Generated zone "{cell[0]}": "{cell[2]}" is not a zone type.', field='zones')
        # step E: the key=value words of the further zone generators
        from .topology_rules import apply_zone_words
        try:
            apply_zone_words(GeneratedZone(name=cell[0], shape=cell[1] or 'cylinder', radius=cell[5] or '0',
                                           radius2=cell[7] or '0'), cell[8].split())
        except DynamicMeshInputError:
            raise
        except ValueError as e:
            raise _refused(str(e), field='zones') from None


def _piston_law(v) -> MotionLaw:
    if v['piston_law'] == MotionLawType.CRANK_CONNECTING_ROD.value:
        return MotionLaw(lawType=MotionLawType.CRANK_CONNECTING_ROD,
                         conRodLength=v['con_rod_length'].strip(),     # Q-DMPHYS-16: no FoamFlow fill
                         stroke=v['stroke'].strip())
    return MotionLaw(lawType=MotionLawType.TABLE, values=full_rows(v['piston_rows']))


def build_engine(v: dict, valves) -> MultiValveEngine:
    """buildMultiValveEngine: the piston and patches from ``v``, the valve objects as given."""
    piston = EngineComponent(
        name='piston',
        patches=v['piston_patches'].split(),
        axis=_vec(v['piston_axis'].split()),
        motionLaw=_piston_law(v),
        movingFrozenLayerThickness=v['piston_frozen'].strip() or '0',
        travelInterval=v['piston_travel'].strip(),  # DF-27: blank = v13 great
        cosineScale=v['piston_cosine'].strip(),  # DF-26: blank = v13 0
        maxMotionDistance=v['piston_max_motion'].strip(),
        staticFrozenLayerThickness=v['piston_static_frozen'].strip() or '0',
        movingZones=v['piston_moving_zones'].split(),
        frozenZones=v['piston_frozen_zones'].split())
    return MultiValveEngine(slidingPatches=v['sliding'].split(), linerPatches=v['liner'].split(),
                            piston=piston, valves=list(valves))


piston_law = _piston_law


def topo_from(v: dict) -> TopoChanger:
    return TopoChanger(
        changerType=TopoChangerType.MESH_TO_MESH if v['topo_enabled'] else TopoChangerType.NONE,
        timesInclude=v['topo_times_include'].strip() or '$FOAM_CASE/constant/meshTimes',
        repeat=v['topo_repeat'].strip(),
        timeDelta=v['topo_time_delta'].strip() or '1e-6')


def zones_from(v: dict) -> ZonesGenerator:
    from .topology_rules import apply_zone_words
    zones = []
    for row in v['zones']:
        cell = [_text(c) for c in row]
        if not cell[0]:
            continue
        zones.append(GeneratedZone(
            moveUpdate=bool(row[6] is True),
            name=cell[0],
            shape=cell[1] or 'cylinder',
            zoneType=cell[2] or 'cell',
            point1=_vec(cell[3].split()),
            point2=_vec(cell[4].split()),
            radius=cell[5] or '0',
            radius2=cell[7] or '0'))
        apply_zone_words(zones[-1], cell[8].split(), check=False)  # step E words; validate_engine checks them
    return ZonesGenerator(zones=zones)


def sequence_from(v: dict) -> MeshSequence:
    events = []
    for row in v['mesh_sequence_events']:
        cell = [_text(c) for c in row]
        if not (cell[0] or cell[1] or cell[2]):
            continue
        events.append(MeshSequenceEvent(userTime=cell[0], timeName=cell[1], sourcePath=cell[2],
                                        validationStatus=cell[3], notes=cell[4]))
    return MeshSequence(
        enabled=v['mesh_sequence_enabled'],
        sourceKind=MeshSequenceSourceKind(v['mesh_sequence_source']),
        targetRoot=v['mesh_sequence_target_root'].strip(),
        meshTimesTarget=v['mesh_sequence_times_target'].strip(),
        baseMeshPolicy=MeshSequenceBaseMeshPolicy(v['mesh_sequence_base_policy']),
        selectedBaseTime=v['mesh_sequence_selected_base'].strip(),
        events=events)


def _same(a, b) -> bool:
    from lxml import etree
    return etree.tostring(a.toElement()) == etree.tostring(b.toElement())


def merge_topo(existing, built: TopoChanger, base) -> TopoChanger:
    """buildTopoChanger (AUD-135): with the model's own object only what the page changed since
    ``base`` is written into it; begin, cycle, timesInline, velocityFields and a refiner stay."""
    if existing is None or base is None:
        return built
    for name in ('timesInclude', 'repeat', 'timeDelta'):
        if getattr(built, name) != getattr(base, name):
            setattr(existing, name, getattr(built, name))
    if built.repeat != base.repeat and str(built.repeat).strip():
        # FA-A39-4: meshToMesh_fvMeshTopoChanger.C:131-135 stops on repeat
        # plus cycle; the Repeat set here replaces a Cycle set elsewhere.
        existing.cycle = ''
    if built.changerType != base.changerType and (
            built.changerType == TopoChangerType.MESH_TO_MESH
            or existing.changerType == TopoChangerType.MESH_TO_MESH):
        existing.changerType = built.changerType
    return existing


def merge_zones(existing, built: ZonesGenerator, base) -> ZonesGenerator:
    if existing is None or base is None:
        return built
    if _same(built, base):
        return existing   # the table was not touched: the Topology Tools panel's zones stay
    built.target = existing.target
    return built


def merge_sequence(existing, built: MeshSequence, base) -> MeshSequence:
    if existing is None or base is None:
        return built
    if _same(built, base):
        return existing   # untouched here: keep what the Topology Tools panel wrote (and the unticked state)
    # fields this page does not show come from the model's object
    built.region, built.labelFormat = existing.region, existing.labelFormat
    built.repeat, built.timeDelta = existing.repeat, existing.timeDelta
    old = {(e.userTime, e.timeName): e for e in existing.events}
    for event in built.events:
        kept = old.get((event.userTime, event.timeName))
        if kept is not None:
            event.generatedRecipeId, event.crankAngle = kept.generatedRecipeId, kept.crankAngle
    return built


def apply_engine(dm, values: dict) -> None:
    """The engine page as the Dynamic Mesh page's Save applies it, into the region motion ``dm``:
    ``values`` over what the page shows; ``valves`` is the whole list of valve objects (a valve
    equal to the one shown at its place keeps the model's object; another must pass the Valve
    dialog's check). DynamicMeshInputError with the page's sentence; nothing of ``dm`` changes then."""
    base = engine_values(dm)
    v = merged(dm, values)
    shown = base['valves']
    existing = list(dm.multiValveEngine.valves)
    names = [str(x.get('name', '')).strip() if isinstance(x, dict) else '' for x in v['valves']]
    objects = []
    for i, given in enumerate(v['valves']):
        if i < len(shown) and (given == shown[i] or given == valve_values(existing[i], as_stored=True)):
            objects.append(existing[i])
            continue
        start = shown[i] if i < len(shown) else valve_values(new_valve(existing))
        vd = merged_valve(given, start)
        if bad := valve_issue(vd, [n for j, n in enumerate(names) if j != i]):
            raise _refused(f'Valve {i + 1}: {bad}', field='valves')
        objects.append(build_valve(vd))
    validate_engine({**v, 'valves': objects})
    mve = build_engine(v, objects)
    topo = merge_topo(copy.deepcopy(dm.topoChanger), topo_from(v), topo_from(base))
    zones = merge_zones(copy.deepcopy(dm.zonesGenerator), zones_from(v), zones_from(base))
    seq = merge_sequence(copy.deepcopy(dm.meshSequence), sequence_from(v), sequence_from(base))
    dm.multiValveEngine = mve
    dm.topoChanger, dm.zonesGenerator, dm.meshSequence = topo, zones, seq


# DMPHYS phase 5, FF-0392 (2026-11-20): OpenFOAM 13 reads the piston motion with no default
# (movingObject.C:274, Function1 "motion"). A table law with no row at all (a new engine page, as it
# opens) is refused as that required value, saying what to enter, not as a short table.
PISTON_MOTION_REQUIRED = ('The piston motion is required: OpenFOAM 13 reads it with no default (movingObject.C:274). '
                          'Enter at least two (time, lift) rows in the lift table, or choose Crank-Connecting-Rod.')
_validate_engine_short_table = validate_engine


def validate_engine(v: dict) -> None:     # noqa: F811
    if (v.get('piston_law') == MotionLawType.TABLE.value and not full_rows(v.get('piston_rows'))
            and not (axis_issue(v['piston_axis'], 'The piston axis')
                     or number_issue(v['piston_max_motion'], 'Piston Max Motion Distance'))):
        raise _refused(PISTON_MOTION_REQUIRED, field='piston_rows', reason='required')
    return _validate_engine_short_table(v)


validate_engine.__wrapped__ = _validate_engine_short_table


# DMPHYS phase 6, Q-DMPHYS-16 (2026-11-20; the owner's approved v13 value rule, as Q-14): a new
# piston opens with no law rows and with the axis, the con-rod length and the stroke blank. OpenFOAM 13
# reads each with no default: movingObject.C:273 axis, :274 motion (the Function1); for the
# crankConnectingRodMotion law crankConnectingRodMotion.C:49 conRodLength, :50 stroke. Each blank is
# refused as 'required' (the page Save and the engine operation alike), naming what to enter.
PISTON_AXIS_REQUIRED = ('The piston axis is required: OpenFOAM 13 reads it with no default (movingObject.C:273). '
                        'Enter the direction the piston moves in as three numbers, for example 0 0 1.')
CON_ROD_LENGTH_REQUIRED = ('The con-rod length is required: OpenFOAM 13 reads conRodLength with no default '
                           '(crankConnectingRodMotion.C:49). Enter the connecting-rod length, or choose the '
                           'lift table.')
STROKE_REQUIRED = ('The stroke is required: OpenFOAM 13 reads it with no default (crankConnectingRodMotion.C:50). '
                   'Enter the piston stroke, or choose the lift table.')
_validate_engine_motion_required = validate_engine


def validate_engine(v: dict) -> None:     # noqa: F811
    if not str(v.get('piston_axis') or '').strip():
        raise _refused(PISTON_AXIS_REQUIRED, field='piston_axis', reason='required')
    if v.get('piston_law') == MotionLawType.CRANK_CONNECTING_ROD.value:
        for key, sentence, label in (('con_rod_length', CON_ROD_LENGTH_REQUIRED, 'Con-Rod Length'),
                                     ('stroke', STROKE_REQUIRED, 'Stroke')):
            text = str(v.get(key) or '').strip()
            if not text:
                raise _refused(sentence, field=key, reason='required')
            if bad := number_issue(text, label):
                raise _refused(bad, field=key)
    return _validate_engine_motion_required(v)


validate_engine.__wrapped__ = _validate_engine_motion_required


# DMPHYS phase 7, Q-DMPHYS-18 (2026-11-20; the owner's approved v13 value rule, as Q-16): Add Valve
# opens with the valve axis blank. OpenFOAM 13 reads each moving object's axis with no default
# (movingObject.C:273; a valve is a movingObject). A blank axis is refused as 'required', naming what
# to enter, by the Valve dialog's OK, dynamic_mesh.engine.valve.check and the engine page Save /
# dynamic_mesh.engine.set alike, after the valve name checks. A stored axis is kept.
VALVE_AXIS_REQUIRED = ('The valve axis is required: OpenFOAM 13 reads it with no default (movingObject.C:273). '
                       'Enter the direction the valve moves in as three numbers, for example 0 0 1.')
_new_valve_with_axis = new_valve


def new_valve(valves) -> EngineComponent:     # noqa: F811
    valve = _new_valve_with_axis(valves)
    valve.axis = None
    return valve


new_valve.__wrapped__ = _new_valve_with_axis
_valve_issue_axis_entered = valve_issue


def valve_issue(values: dict, other_names=()) -> str:     # noqa: F811
    name = str(values.get('name') or '').strip()
    if name and name not in set(other_names) and not str(values.get('axis') or '').strip():
        return VALVE_AXIS_REQUIRED
    return _valve_issue_axis_entered(values, other_names)


valve_issue.__wrapped__ = _valve_issue_axis_entered


def _blank_valve_axis(valve) -> bool:
    if isinstance(valve, EngineComponent):
        return valve.axis is None
    return isinstance(valve, dict) and not str(valve.get('axis') or '').strip()


_validate_engine_valve_axis = validate_engine


def validate_engine(v: dict) -> None:     # noqa: F811
    _validate_engine_valve_axis(v)
    for i, valve in enumerate(v.get('valves') or []):
        if _blank_valve_axis(valve):       # a stored valve with no axis (Q-DMPHYS-18)
            raise _refused(f'Valve {i + 1}: {VALVE_AXIS_REQUIRED}', field='valves', reason='required')


validate_engine.__wrapped__ = _validate_engine_valve_axis
_apply_engine_valve_reason = apply_engine


def apply_engine(dm, values: dict) -> None:     # noqa: F811
    try:
        return _apply_engine_valve_reason(dm, values)
    except DynamicMeshInputError as e:
        if VALVE_AXIS_REQUIRED in str(e):
            e.reason = 'required'
        raise


apply_engine.__wrapped__ = _apply_engine_valve_reason


# T8-S7 RX1-006 (2026-11-23), at the tail (FF-H712). A multi-valve engine chosen on Change Motion
# Type and never saved was written with no piston axis, no piston patches and no motion, and foamRun
# stopped ("keyword axis is undefined"). OpenFOAM 13 reads each moving object (the piston and every
# valve) with axis (movingObject.C:273), motion (:274) and patches (:275) and no default, and stops on
# an empty patch set ("Empty patchSet", :325-328). The patches join the required values the engine
# page Save, dynamic_mesh.engine.set and the Valve dialog already refuse (validate_engine,
# valve_issue); stored_engine_refusals runs the same validate_engine on the engine as stored, for the
# generation backstop (case_generator, its tail), so an engine never saved is refused
# with the same sentence before any file is written.
PISTON_PATCHES_REQUIRED = ('The piston patches are required: OpenFOAM 13 reads them with no default '
                           '(movingObject.C:275) and stops on an empty patch set (movingObject.C:325-328). '
                           'Enter the patch names of the piston crown.')
VALVE_PATCHES_REQUIRED = ('The valve patches are required: OpenFOAM 13 reads them with no default '
                          '(movingObject.C:275) and stops on an empty patch set (movingObject.C:325-328). '
                          'Enter the patch names of the valve.')
_validate_engine_any_patches = validate_engine


def _blank_patches(value) -> bool:
    if isinstance(value, (list, tuple)):
        return not any(str(x).strip() for x in value)
    return not str(value or '').strip()


def validate_engine(v: dict) -> None:     # noqa: F811
    _validate_engine_any_patches(v)
    if _blank_patches(v.get('piston_patches')):
        raise _refused(PISTON_PATCHES_REQUIRED, field='piston_patches', reason='required')
    for i, valve in enumerate(v.get('valves') or []):
        patches = valve.patches if isinstance(valve, EngineComponent) else (
            valve.get('patches') if isinstance(valve, dict) else 'x')
        if _blank_patches(patches):
            raise _refused(f'Valve {i + 1}: {VALVE_PATCHES_REQUIRED}', field='valves', reason='required')


validate_engine.__wrapped__ = _validate_engine_any_patches
_valve_issue_any_patches = valve_issue


def valve_issue(values: dict, other_names=()) -> str:     # noqa: F811
    if issue := _valve_issue_any_patches(values, other_names):
        return issue
    return VALVE_PATCHES_REQUIRED if _blank_patches(values.get('patches')) else ''


valve_issue.__wrapped__ = _valve_issue_any_patches


def stored_engine_refusals(dynamic_mesh) -> list:
    """The validate_engine refusal of each multi-valve engine as stored (each region motion, or the
    root when it has none), prefixed with the region when there are several: ``[sentence]``."""
    from foamflow.base.dynamic_mesh.dynamic_mesh import MoverType, resolveMoverType
    motions = list(getattr(dynamic_mesh, 'regionMotions', None) or []) or [dynamic_mesh]
    out = []
    for motion in motions:
        if resolveMoverType(motion) != MoverType.MULTI_VALVE_ENGINE:
            continue
        try:
            validate_engine(engine_values(motion))
        except DynamicMeshInputError as e:
            region = getattr(motion, 'region', '') if motion is not dynamic_mesh else ''
            out.append(f'Multi-valve engine{f" (region {region})" if region else ""}: {e}')
    return out
