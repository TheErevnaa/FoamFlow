# -*- coding: utf-8 -*-
"""Rules of the Topology Tools panel (topoChanger, refiner, mesh sequence,
generated zones, distributor), on plain values: what the panel shows (texts as
typed) and how its apply turns them into the dynamic-mesh model.

The panel (foamflow/view/setup/dynamic_mesh/topology_tools_panel.py) calls
these rules on the page's draft; ``dynamic_mesh.topology.set`` calls them on the
shared model. The Generated Zones line format (``format_zone_line`` /
``parse_zone_line``) is shared with the multiValveEngine page.
"""
from __future__ import annotations

import copy
import json
import logging

from .rules import DynamicMeshInputError

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Generated Zones lines

# Step E (GAP-V04-24..42, GAP-V07-40): the words a Generated Zones line takes for the further OpenFOAM 13
# zoneGenerators (src/meshTools/zoneGenerators), after name shape zoneType [radius x1 y1 z1 x2 y2 z2].
ZONE_LINE_HELP = (
    "One zone per line: name shape zoneType radius x1 y1 z1 x2 y2 z2 [words]\n"
    "annulus: radius = outer radius, radius2=<inner>; point 1 and point 2 on the axis\n"
    "hemisphere: point 1 = centre, point 2 = axis, radius\n"
    "box: box=x1,y1,z1,x2,y2,z2 adds a further box (boxes)\n"
    "patch: patches=a,b  (a face zone of the patch faces)\n"
    "face / point / union / intersection / difference / invert / remove: from=zoneA,zoneB  (zones above or in the mesh)\n"
    "flip / normal / orient / periodic: from=zone  (one zone)\n"
    "face: cellFaces=all|inner|outer|outerInternal    normal: point 2 = normal, tol=<cos tolerance>\n"
    "orient: point 2 = normal, or orientBy=outsidePoint with point 1 the outside point\n"
    "set: setName=<set> (default the zone name)    periodic: begin= end= repeat= deactivate=true\n"
    "clear (no words), write (zoneType)")

_LIST_WORDS = ('from', 'patches')


def _fmt_num(v):
    v = float(v)
    return str(int(v)) if v == int(v) else repr(v)


def zone_words(zone) -> list:
    """The step E key=value words of a zone (see ZONE_LINE_HELP)."""
    words = []
    if zone.sources:
        words.append('from=' + ','.join(zone.sources))
    if zone.patches:
        words.append('patches=' + ','.join(zone.patches))
    words += [f'{k}={v}' for k, v in zone.options.items()]
    words += ['box=' + ','.join(_fmt_num(x) for x in b) for b in zone.boxes]
    return words


def apply_zone_words(zone, words, check=True):
    """Step E: the key=value words (ZONE_LINE_HELP) into the zone; ValueError for what OpenFOAM 13 would refuse."""
    zone.sources, zone.patches, zone.options, zone.boxes = [], [], {}, []
    for word in words:
        key, value = word.split('=', 1)
        if key in _LIST_WORDS:
            names = [n for n in value.split(',') if n]
            if key == 'from':
                zone.sources = names
            else:
                zone.patches = names
        elif key == 'box':
            try:
                box = [float(x) for x in value.split(',')]
            except ValueError:
                box = []
            if len(box) != 6:
                raise ValueError(f'Generated zone "{zone.name}": box= needs six numbers x1,y1,z1,x2,y2,z2.')
            zone.boxes.append(box)
        else:
            zone.options[key] = value
    errors = [] if not check else zone._stepEErrors(zone.shape.value if hasattr(zone.shape, 'value') else str(zone.shape))
    if errors:
        raise ValueError(errors[0])


def format_zone_line(zone) -> str:
    """One Generated Zones text line:
    ``name shape zoneType radius x1 y1 z1 x2 y2 z2 [radius2=<r>] [moveUpdate] [words]``."""
    from foamflow.base.dynamic_mesh.zones_generator import ZoneShape, ZoneType
    shape = zone.shape.value if isinstance(zone.shape, ZoneShape) else str(zone.shape)
    zoneType = ('face' if shape == 'plane' else zone.zoneType.value if isinstance(zone.zoneType, ZoneType)
                else str(zone.zoneType))  # FA-A73-14
    pts = ' '.join(_fmt_num(c) for c in zone.point1.toFloatList() + zone.point2.toFloatList())
    return (f"{zone.name} {shape} {zoneType} {zone.radius} {pts}"
            + (f" radius2={zone.radius2}" if shape in ('truncatedCone', 'annulus') else "")
            + (" moveUpdate" if zone.moveUpdate else "")
            + ''.join(' ' + w for w in zone_words(zone)))


def parse_zone_line(line, existingZones):
    """Parse a Generated Zones text line (see format_zone_line); None for a blank
    line. The old four-token form ``name shape zoneType radius`` still parses.
    ValueError for a shape or zone type v13 does not have (AUD-110)."""
    from foamflow.base.dynamic_mesh.zones_generator import GeneratedZone, ZoneShape, ZoneType
    from foamflow.base.xml_helper import Vector
    from foamflow_core.pfloat import PFloat
    parts = line.split()
    if not parts:
        return None
    flags = [p for p in parts[1:] if p.lower() in ('moveupdate', 'moveupdate=true')]
    radius2 = [p for p in parts[1:] if p.lower().startswith('radius2=')]
    words = [p for p in parts[1:] if '=' in p and p not in flags and p not in radius2]  # step E key=value words
    parts = [parts[0]] + [p for p in parts[1:] if p not in flags and p not in radius2 and p not in words]
    name = parts[0]
    zone = existingZones.get(name) or GeneratedZone(name=name)
    if len(parts) > 1:
        try:
            zone.shape = ZoneShape(parts[1])
        except ValueError:
            raise ValueError(
                f'Generated zone "{name}": "{parts[1]}" is not a v13 zone shape '
                f'({", ".join(m.value for m in ZoneShape)}).') from None
    if len(parts) > 2:
        try:
            zone.zoneType = ZoneType(parts[2])
        except ValueError:
            raise ValueError(
                f'Generated zone "{name}": "{parts[2]}" is not a zone type '
                f'({", ".join(m.value for m in ZoneType)}).') from None
    if zone.shape is ZoneShape.PLANE:   # FA-A73-14: v13 plane always makes a faceZone (plane_zoneGenerator.C:67-69)
        if len(parts) > 2 and zone.zoneType is not ZoneType.FACE:
            raise ValueError(f'Generated zone "{name}": a plane makes a face zone; use zone type "face".')
        zone.zoneType = ZoneType.FACE
    if radius2:
        zone.radius2 = radius2[0].split('=', 1)[1]
    if len(parts) > 3:
        zone.radius = parts[3]
    if len(parts) >= 10:
        c = parts[4:10]
        zone.point1 = Vector(PFloat(c[0]), PFloat(c[1]), PFloat(c[2]))
        zone.point2 = Vector(PFloat(c[3]), PFloat(c[4]), PFloat(c[5]))
    zone.moveUpdate = bool(flags)
    apply_zone_words(zone, words)
    return zone


def require_mapping(text, load):
    """FA-A06-6: non-empty Refiner Regions text must parse to a mapping."""
    import yaml
    load(text)
    if text and text.strip():
        try:
            data = json.loads(text)
        except Exception:
            data = yaml.safe_load(text)
        if not isinstance(data, dict):
            raise ValueError('not a mapping')


def split_tokens(text):
    return [token.strip() for token in text.replace(",", " ").split() if token.strip()]


def parse_libs(text):
    """``("a.so" "b.so")``, ``a.so b.so`` or a bare name -> double-quoted library tokens."""
    inner = (text or "").strip()
    if inner.startswith("(") and inner.endswith(")"):
        inner = inner[1:-1]
    return ['"%s"' % t for t in
            (tok.strip().strip('"').strip("'") for tok in inner.split()) if t]


def compatibility_messages(topo_type, distributor_enabled, distributor_type, mesh_sequence_enabled=False,
                           refiner_cell_zone="", zone_names=None):
    """Catalog-driven compatibility / cross-link / parallel-only notes (the panel's advisory label)."""
    from foamflow.base.dynamic_mesh.distributor import DistributorType
    from foamflow.base.dynamic_mesh.topo_changer import TopoChangerType
    from foamflow.openfoam.dynamic_mesh_capabilities import DynamicMeshCapabilityCatalog
    selected = []
    if topo_type == TopoChangerType.MESH_TO_MESH:
        selected.append("meshToMesh")
    elif topo_type == TopoChangerType.REFINER:
        selected.append("refiner")
    if distributor_enabled:
        selected.append(distributor_type.value if isinstance(distributor_type, DistributorType)
                        else str(distributor_type))
    messages = []
    try:
        messages.extend(DynamicMeshCapabilityCatalog.load().check_compatibility(selected))
    except Exception:
        logger.debug('Dynamic-mesh capability catalogue unavailable', exc_info=True)
    if topo_type == TopoChangerType.MESH_TO_MESH and distributor_enabled:
        msg = "meshToMesh topoChanger cannot be combined with a distributor."
        if msg not in messages:
            messages.append(msg)
    if mesh_sequence_enabled and topo_type != TopoChangerType.MESH_TO_MESH:
        messages.append(
            "Mesh sequence events are only consumed by a meshToMesh topoChanger; "
            "set topoChanger Type to meshToMesh.")
    if topo_type == TopoChangerType.REFINER:
        zone = (refiner_cell_zone or "").strip()
        if zone and zone not in set(zone_names or []):
            messages.append(
                f"Refiner cell zone '{zone}' is not produced by any generated zone; "
                f"add it under Generated Zones.")
    if distributor_enabled:
        messages.append(
            "Distributor / load balancer only act in parallel (decomposed) runs; "
            "they have no effect in serial.")
    return messages


# ---------------------------------------------------------------------------
# The panel as plain values

TEXT_KEYS = ('mesh_to_mesh_times', 'repeat', 'cycle', 'begin', 'time_delta', 'topo_velocity_fields',
             'refiner_field', 'refiner_cell_zone', 'refiner_max_cells', 'refiner_max_refinement',
             'refiner_interval', 'refiner_lower_level', 'refiner_upper_level', 'refiner_buffer_layers',
             'refiner_velocity_fields', 'refiner_regions', 'refiner_correct_fluxes',
             'mesh_times_target', 'mesh_sequence_times', 'zones',
             'redistribution_interval', 'max_imbalance', 'distributor_libs', 'distributor_velocity_fields',
             'mover_velocity_fields')
FLAG_KEYS = ('refiner_dump_level', 'mesh_sequence_enabled', 'distributor_enabled', 'multi_constraint')
CHOICES = {
    'topo_type': ('none', 'meshToMesh', 'refiner'),
    'mesh_sequence_source': ('imported', 'generated'),
    'mesh_sequence_label_format': ('time', 'crankAngle'),
    'zones_target': ('zonesGenerator', 'createZonesDict'),
    'distributor_type': ('distributor', 'loadBalancer'),
}
KEYS = TEXT_KEYS + FLAG_KEYS + tuple(CHOICES)


def _shown(value, choices):
    """A combo set by findData: an unknown value shows the first item."""
    v = getattr(value, 'value', value)
    return v if v in choices else choices[0]


def topology_values(dm) -> dict:
    """What the panel shows for ``dm`` (TopologyToolsPanel.load)."""
    from foamflow.base.dynamic_mesh.refiner import RefinerTopoChanger
    topo = dm.topoChanger
    refiner = topo.refiner if isinstance(topo.refiner, RefinerTopoChanger) else RefinerTopoChanger()
    sequence = dm.meshSequence
    adv = dm.advancedOptions
    coeffs = dict(adv.distributorCoeffs or {})
    libs = coeffs.get("libs", "")
    if isinstance(libs, (list, tuple)):
        libs = " ".join(str(x) for x in libs)
    distType = adv.distributorType or "none"
    return {
        'topo_type': _shown(topo.changerType, CHOICES['topo_type']),
        'mesh_to_mesh_times': " ".join(str(t) for t in topo.timesInline),
        'repeat': str(topo.repeat), 'cycle': str(topo.cycle), 'begin': str(topo.begin),
        'time_delta': str(topo.timeDelta or "1e-6"),
        'topo_velocity_fields': " ".join(topo.velocityFields),
        'refiner_field': str(refiner.field), 'refiner_cell_zone': str(refiner.cellZone),
        'refiner_max_cells': str(refiner.maxCells), 'refiner_max_refinement': str(refiner.maxRefinement),
        'refiner_interval': str(refiner.refineInterval), 'refiner_lower_level': str(refiner.lowerRefineLevel),
        'refiner_upper_level': str(refiner.upperRefineLevel), 'refiner_buffer_layers': str(refiner.nBufferLayers),
        'refiner_dump_level': bool(int(refiner.dumpLevel or 0)),
        'refiner_velocity_fields': " ".join(refiner.velocityFields),
        'refiner_regions': json.dumps(refiner.refinementRegions, indent=1) if refiner.refinementRegions else "",
        'refiner_correct_fluxes': ", ".join(f"{name} {method}" for name, method in refiner.correctFluxes),
        'mesh_sequence_enabled': bool(sequence.enabled),
        'mesh_sequence_source': _shown(sequence.sourceKind, CHOICES['mesh_sequence_source']),
        'mesh_sequence_label_format': _shown(sequence.labelFormat, CHOICES['mesh_sequence_label_format']),
        'mesh_times_target': sequence.meshTimesTarget,
        'mesh_sequence_times': "\n".join(event.effectiveTimeName for event in sequence.events),
        'zones': "\n".join(format_zone_line(zone) for zone in dm.zonesGenerator.zones),
        'zones_target': _shown(getattr(dm.zonesGenerator, 'target', None) or "zonesGenerator",
                               CHOICES['zones_target']),
        'distributor_enabled': bool(adv.distributorEnabled),
        'distributor_type': distType if distType in CHOICES['distributor_type'] else 'distributor',
        'redistribution_interval': str(coeffs.get("redistributionInterval", 10)),
        'max_imbalance': str(coeffs.get("maxImbalance", 0.1)),
        'multi_constraint': str(coeffs.get("multiConstraint", "true")).lower() == "true",
        'distributor_libs': str(libs),
        'distributor_velocity_fields': " ".join(coeffs.get("velocityFields", []) or []),
        'mover_velocity_fields': " ".join(adv.moverVelocityFields),
    }


def _merged(dm, values: dict) -> dict:
    if not isinstance(values, dict):
        raise DynamicMeshInputError('topology: an object is needed', field='values', reason='not_an_object')
    unknown = sorted(set(values) - set(KEYS))
    if unknown:
        raise DynamicMeshInputError(f'topology: unknown keys {", ".join(unknown)}; known: {", ".join(KEYS)}',
                                    field=unknown[0], reason='unknown_key')
    cur = topology_values(dm)
    v = {**cur, **values}
    for key, choices in CHOICES.items():
        if v[key] not in choices and v[key] != cur.get(key):     # a stored value is kept (SH-031)
            raise DynamicMeshInputError(f'{key} must be one of {", ".join(choices)}', field=key,
                                        reason='not_a_choice')
    for key in TEXT_KEYS:
        v[key] = '' if v[key] is None else str(v[key])
    for key in FLAG_KEYS:
        v[key] = bool(v[key])
    return v


def _refused(e, field='values'):
    return DynamicMeshInputError(str(e), field=field, reason='refused')


def validate_topology(dm, v: dict):
    """TopologyToolsPanel.validate on merged values: ValueError (the panel's sentence)."""
    from foamflow.base.dynamic_mesh.dict_utils import load_dict_text
    topoType = v['topo_type']

    def number(key, label):
        text = v[key].strip()
        if text:
            try:
                float(text)
            except (ValueError, OverflowError):
                raise ValueError(f'{label} must be a number (got "{text}").') from None

    if topoType == 'refiner':
        for key, label in (('refiner_max_cells', 'Refiner Max Cells'),
                           ('refiner_max_refinement', 'Refiner Max Refinement'),
                           ('refiner_interval', 'Refiner Interval'),
                           ('refiner_lower_level', 'Refiner Lower Level'),
                           ('refiner_upper_level', 'Refiner Upper Level'),
                           ('refiner_buffer_layers', 'Refiner Buffer Layers')):
            number(key, label)
        for key, label in (('refiner_max_cells', 'Refiner Max Cells'),
                           ('refiner_max_refinement', 'Refiner Max Refinement'),
                           ('refiner_interval', 'Refiner Interval'),
                           ('refiner_buffer_layers', 'Refiner Buffer Layers')):
            # FA-A06-9: the panel's QIntValidator lets no decimal or sign be typed there
            text = v[key].strip()
            if text and not text.isdigit():
                raise ValueError(f'{label} must be a whole number of 0 or more (got "{text}").')
        if not v['refiner_field'].strip():
            raise ValueError('Refiner Field is required: name the phase fraction field that '
                             'drives refinement (alpha.<phase>).')
        try:  # AUD-136
            require_mapping(v['refiner_regions'], load_dict_text)  # FA-A06-6
        except Exception:
            raise ValueError('Refiner Regions is not valid JSON or YAML.') from None
    if v['distributor_enabled']:
        number('redistribution_interval', 'Redistribution Interval')
        text = v['redistribution_interval'].strip()
        if text and not (float(text).is_integer() and float(text) >= 1):   # FA-A78-2
            raise ValueError(f'Redistribution Interval must be a whole number of 1 or more (got "{text}").')
        number('max_imbalance', 'Max Imbalance')   # FA-A06-7
    if topoType == 'meshToMesh':
        for key, label in (('repeat', 'Repeat'), ('cycle', 'Cycle'), ('begin', 'Begin')):   # FA-A06-8
            number(key, label)
        if v['repeat'].strip() and v['cycle'].strip():
            raise ValueError('Repeat and Cycle cannot both be set: v13 stops with "Both repeat and cycle '
                             'options specified". Clear one of them.')
    existing = {zone.name: copy.deepcopy(zone) for zone in dm.zonesGenerator.zones if zone.name}
    for line in v['zones'].splitlines():
        parse_zone_line(line, existing)


def _int_text(text, default):
    """The panel's integer fields carry a QIntValidator: a typed decimal never reaches apply."""
    return int(float(text.strip() or default))


def apply_topology(dm, values: dict):
    """TopologyToolsPanel.apply: the values (texts as typed, a missing key = as shown) into ``dm``.
    DynamicMeshInputError with the panel's sentence; nothing of ``dm`` changes then."""
    from foamflow.base.dynamic_mesh.dict_utils import load_dict_text
    from foamflow.base.dynamic_mesh.distributor import DistributorType
    from foamflow.base.dynamic_mesh.mesh_sequence import (MeshSequenceEvent, MeshSequenceLabelFormat,
                                                          MeshSequenceSourceKind)
    from foamflow.base.dynamic_mesh.refiner import RefinerTopoChanger
    from foamflow.base.dynamic_mesh.topo_changer import TopoChangerType
    v = _merged(dm, values)
    try:
        validate_topology(dm, v)
    except ValueError as e:
        raise _refused(e) from None
    topo = dm.topoChanger
    topoType = TopoChangerType(v['topo_type'])
    topo.changerType = topoType
    topo.timesInline = split_tokens(v['mesh_to_mesh_times'])
    topo.repeat = v['repeat'].strip()
    topo.cycle = v['cycle'].strip()
    topo.begin = v['begin'].strip()
    topo.timeDelta = v['time_delta'].strip() or "1e-6"
    topo.velocityFields = v['topo_velocity_fields'].split() if topoType == TopoChangerType.MESH_TO_MESH else []
    if topoType == TopoChangerType.REFINER:
        refiner = topo.refiner if isinstance(topo.refiner, RefinerTopoChanger) else RefinerTopoChanger()
        refiner.field = v['refiner_field'].strip()
        refiner.cellZone = v['refiner_cell_zone'].strip()
        refiner.maxCells = _int_text(v['refiner_max_cells'], 200000)
        refiner.maxRefinement = _int_text(v['refiner_max_refinement'], 2)
        refiner.refineInterval = _int_text(v['refiner_interval'], 1)
        refiner.lowerRefineLevel = float(v['refiner_lower_level'].strip() or 0.001)
        refiner.upperRefineLevel = float(v['refiner_upper_level'].strip() or 0.999)
        refiner.nBufferLayers = _int_text(v['refiner_buffer_layers'], 1)
        refiner.dumpLevel = 1 if v['refiner_dump_level'] else 0
        refiner.velocityFields = v['refiner_velocity_fields'].split()
        refiner.refinementRegions = load_dict_text(v['refiner_regions'])
        fluxes = []
        for entry in v['refiner_correct_fluxes'].split(","):
            parts = entry.split()
            if len(parts) == 2:
                fluxes.append((parts[0], parts[1]))
            elif len(parts) == 1:
                fluxes.append((parts[0], "none"))
        refiner.correctFluxes = fluxes
        topo.refiner = refiner
    else:
        topo.refiner = None

    sequence = dm.meshSequence
    sequence.enabled = v['mesh_sequence_enabled']
    sequence.sourceKind = MeshSequenceSourceKind(v['mesh_sequence_source'])
    sequence.labelFormat = MeshSequenceLabelFormat(v['mesh_sequence_label_format'])
    sequence.meshTimesTarget = v['mesh_times_target'].strip()
    sequence.repeat = topo.repeat
    sequence.timeDelta = topo.timeDelta
    existing = {event.effectiveTimeName: event for event in sequence.events if event.effectiveTimeName}
    events = []
    for label in v['mesh_sequence_times'].splitlines():
        label = label.strip()
        if not label:
            continue
        event = existing.get(label) or MeshSequenceEvent(userTime=label, timeName=label)
        event.userTime = event.userTime or label
        event.timeName = event.timeName or label
        events.append(event)
    sequence.events = events

    existingZones = {zone.name: zone for zone in dm.zonesGenerator.zones if zone.name}
    zones = []
    for line in v['zones'].splitlines():
        zone = parse_zone_line(line, existingZones)
        if zone is not None:
            zones.append(zone)
    dm.zonesGenerator.zones = zones
    dm.zonesGenerator.target = v['zones_target']

    adv = dm.advancedOptions
    adv.moverVelocityFields = v['mover_velocity_fields'].split()
    adv.topoChangerEnabled = False
    adv.topoChangerType = "none"
    adv.topoChangerCoeffs = {}
    distType = DistributorType(v['distributor_type'])
    adv.distributorEnabled = v['distributor_enabled']
    adv.distributorType = distType.value if adv.distributorEnabled else "none"
    if adv.distributorEnabled:
        coeffs = {"type": adv.distributorType,
                  "redistributionInterval": int(float(v['redistribution_interval'].strip() or 10))}
        coeffs["maxImbalance"] = float(v['max_imbalance'].strip() or 0.1)
        if distType == DistributorType.LOAD_BALANCER:
            coeffs["multiConstraint"] = "true" if v['multi_constraint'] else "false"
        coeffs["libs"] = parse_libs(v['distributor_libs']) or ['"libfvMeshDistributors.so"']
        if v['distributor_velocity_fields'].split():
            coeffs["velocityFields"] = v['distributor_velocity_fields'].split()
        adv.distributorCoeffs = coeffs
    else:
        adv.distributorCoeffs = {}
    return dm


def advisories(dm) -> list:
    """The panel's advisory label for what ``dm`` holds."""
    from foamflow.base.dynamic_mesh.distributor import DistributorType
    from foamflow.base.dynamic_mesh.topo_changer import TopoChangerType
    v = topology_values(dm)
    names = [parts[0] for parts in (line.split() for line in v['zones'].splitlines()) if parts]
    return compatibility_messages(TopoChangerType(v['topo_type']), v['distributor_enabled'],
                                  DistributorType(v['distributor_type']),
                                  mesh_sequence_enabled=v['mesh_sequence_enabled'],
                                  refiner_cell_zone=v['refiner_cell_zone'], zone_names=names)


# T8-M4 item 2 (2026-11-24), at the tail (FF-H712). After every topology change OpenFOAM 13 hands the
# map to the mesh mover (fvMesh.C:1417-1420, mover_->topoChange(map)); the refiner changes the topology
# at every refinement. These movers do not implement it: inkJet (inkJet_fvMeshMover.C:116-119),
# interpolator (interpolator_fvMeshMover.C:90-93), multiValveEngine (multiValveEngine.C:159-162). The
# motionSolver mover passes it to its motion solver (motionSolver_fvMeshMover.C:88-91), and these motion
# solvers do not implement it either: points0MotionSolver.C:156-159, inherited by
# sixDoFRigidBodyMotionSolver (through displacementMotionSolver, which declares no topoChange),
# displacementLinear (displacementLinearMotionSolver.H:74-76) and multiSolidBodyMotionSolver
# (multiSolidBodyMotionSolver.H:51-53); interpolatingSolidBodyMotionSolver.C:164-171;
# displacementLayeredMotionSolver.C:198-209. The run stops with "Not implemented" at the first
# refinement (combo sweep area5-0002: inkJet + refiner). The pair is refused at every save of the motion
# or the Topology Tools panel, in the preflight and at generation. solidBody / motionSolverList (moving
# cell zone), velocityLaplacian, the component Laplacians and rigid body dynamics with the interpolated
# mesh motion (rigidBodyMeshMotion.C:429) implement it. Q2-D (FF-H1341): displacementLaplacian and SBRStress
# do NOT: their topoChange calls displacementMotionSolver::topoChange (displacementLaplacianFvMotionSolver.C
# :246-251, displacementSBRStressFvMotionSolver.C:183-188), and displacementMotionSolver declares none
# (displacementMotionSolver.H:52-54), so points0MotionSolver.C:156-159 runs (r1b area5-0016@s11 stack).
# rigidBodyMotionSolver passes the map to its displacement meshSolver (rigidBodyMeshMotionSolver.C:311-314).
MOVER_REFINER_REFUSAL = (
    'The {what} cannot run with the refiner: OpenFOAM 13 passes every refinement to the mesh mover '
    '(fvMesh.C:1417-1420{via}) and {name} does not implement it ({cite}, NotImplemented), so the run stops '
    'with "Not implemented". Accepted with no topology changer, or a moving cell zone, a velocityLaplacian '
    'or component Laplacian moving boundary, or rigid body dynamics with interpolated motion.')
_MOVERS_WITHOUT_TOPO_CHANGE = {
    'inkJet': ('inkJet mover', 'inkJet_fvMeshMover.C:116-119'),
    'interpolator': ('interpolator mover', 'interpolator_fvMeshMover.C:90-93'),
    'multiValveEngine': ('multiValveEngine mover', 'multiValveEngine.C:159-162'),
}
_MOTION_SOLVERS_WITHOUT_TOPO_CHANGE = {
    'displacementLaplacian': 'points0MotionSolver.C:156-159 via displacementLaplacianFvMotionSolver.C:251',
    'displacementSBRStress': 'points0MotionSolver.C:156-159 via displacementSBRStressFvMotionSolver.C:188',
    'sixDoFRigidBodyMotion': 'points0MotionSolver.C:156-159, inherited by sixDoFRigidBodyMotionSolver',
    'displacementLinear': 'points0MotionSolver.C:156-159, inherited by displacementLinearMotionSolver',
    'multiSolidBody': 'points0MotionSolver.C:156-159, inherited by multiSolidBodyMotionSolver',
    'interpolatingSolidBody': 'interpolatingSolidBodyMotionSolver.C:164-171',
    'displacementLayered': 'displacementLayeredMotionSolver.C:198-209',
}
_MOTION_SOLVER_VIA = ', then motionSolver_fvMeshMover.C:88-91'


def refiner_on(motion) -> bool:
    """True when ``motion`` writes a refiner topoChanger (the panel's or the advanced raw block)."""
    from foamflow.base.dynamic_mesh.topo_changer import TopoChangerType
    topo = getattr(motion, 'topoChanger', None)
    if topo is not None:
        if topo.changerType == TopoChangerType.REFINER:
            return True
    adv = getattr(motion, 'advancedOptions', None)
    if adv is not None and getattr(adv, 'topoChangerEnabled', False):
        coeffs = dict(getattr(adv, 'topoChangerCoeffs', None) or {})
        return (coeffs.get('type') or getattr(adv, 'topoChangerType', '')) == 'refiner'
    return False


def mover_without_topo_change(motion):
    """``(what, name, cite, via)`` of the mover or motion solver of ``motion`` that has no topoChange in
    OpenFOAM 13, or None."""
    from foamflow.base.dynamic_mesh.dynamic_mesh import MotionType, MoverType, resolveMotionSolverFlavor, \
        resolveMoverType
    mover = resolveMoverType(motion)
    if mover.value in _MOVERS_WITHOUT_TOPO_CHANGE:
        what, cite = _MOVERS_WITHOUT_TOPO_CHANGE[mover.value]
        return what, mover.value, cite, ''
    if mover != MoverType.MOTION_SOLVER:
        return None
    flavor = resolveMotionSolverFlavor(motion)
    if flavor == MotionType.RIGID_BODY_DYNAMICS:
        # Q2-D (FF-H1341): rigidBodyMotionSolver hands the map to its displacement meshSolver
        mesh_solver = getattr(getattr(motion, 'rigidBodyDynamics', None), 'meshSolver', '') or ''
        if mesh_solver in _MOTION_SOLVERS_WITHOUT_TOPO_CHANGE:
            return (f'rigid body {mesh_solver} mesh motion', mesh_solver,
                    _MOTION_SOLVERS_WITHOUT_TOPO_CHANGE[mesh_solver],
                    _MOTION_SOLVER_VIA + ', rigidBodyMeshMotionSolver.C:311-314')
        return None
    if flavor != MotionType.MOVING_BOUNDARY:
        return None
    from .rbd_rules import rigid_body_kind
    adv = getattr(motion, 'advancedOptions', None)
    solver = getattr(adv, 'movingBoundaryMotionSolver', '') or 'displacementLaplacian'
    solver = {'displacementLayeredMotion': 'displacementLayered'}.get(solver, solver)
    if rigid_body_kind(motion) == 'six_dof':
        solver = 'sixDoFRigidBodyMotion'
    if solver in _MOTION_SOLVERS_WITHOUT_TOPO_CHANGE:
        return (f'{solver} motion solver', solver, _MOTION_SOLVERS_WITHOUT_TOPO_CHANGE[solver],
                _MOTION_SOLVER_VIA)
    return None


def mover_refiner_refusal(motion) -> str:
    """MOVER_REFINER_REFUSAL for a written motion (an enabled region motion, or the root when it has no
    region motions) that pairs a refiner with a mover or motion solver without topoChange, else ''."""
    if not getattr(motion, 'enabled', True):
        return ''
    if getattr(motion, 'regionMotions', None):
        return ''
    if not refiner_on(motion):
        return ''
    found = mover_without_topo_change(motion)
    if found is None:
        return ''
    what, name, cite, via = found
    return MOVER_REFINER_REFUSAL.format(what=what, name=name, cite=cite, via=via)


# FF-1118h (R11.16 w2, 2026-12-16), at the tail (FF-H712). The loadBalancer distributor balances only the
# per-cell CPU loads that a model records: from the second time step of a parallel run
# (loadBalancer_fvMeshDistributor.C:77-80) it collects every cpuLoad object on the mesh (:89) and stops with
# "No CPU loads have been allocated" when there is none (:91-95). Only chemistry (chemistryModel.C:41, 648-651)
# and a parcel cloud (MomentumCloud.C:301, Cloud.C:316-319) register one, each only with its `cpuLoad` switch
# on, and both default it to false. Case 159 (counterFlowFlame2D_GRI, chemistry cpuLoad false, no cloud) stopped
# that way at its second step. A serial run never redistributes (:78), so the distributor does nothing there.
# Refused at every save that completes the pair (rbd_rules.combination_refusals and the save rule
# U-LOAD-BALANCER-CPU-LOAD), in the preflight and at generation; no setting is switched for the user.
LOAD_BALANCER_CPU_LOAD_REFUSAL = (
    'The loadBalancer distributor has no CPU load to balance: OpenFOAM 13 balances only the per-cell loads '
    'that chemistry or a particle cloud records with its cpuLoad switch on (loadBalancer_fvMeshDistributor.C:89; '
    'chemistryModel.C:41 and MomentumCloud.C:301 default it to off), so a parallel run stops at its second time '
    'step with "No CPU loads have been allocated" (loadBalancer_fvMeshDistributor.C:91-95), and a serial run '
    'never redistributes. Accepted with Optimize CPU Load Balancing on for the chemistry (Species & Combustion) '
    'or Report CPU Load (cpuLoad) on for a particle cloud (DPM / Lagrangian), or with the distributor type '
    '"distributor" or the distributor off (Topology Tools).')


def written_distributor_type(motion) -> str:
    """The distributor ``type`` the dynamicMeshDict writer emits for ``motion`` ('' = none): the advanced
    raw dictionary's ``distributor`` block wins over the Topology Tools block, as in
    DynamicMeshDict._appendAdvancedDynamicBlocks."""
    adv = getattr(motion, 'advancedOptions', None)
    if adv is None:
        return ''
    out = ''
    if getattr(adv, 'distributorEnabled', False) and (getattr(adv, 'distributorType', '') or 'none') != 'none':
        coeffs = dict(getattr(adv, 'distributorCoeffs', None) or {})
        out = str((coeffs.get('type') if coeffs else '') or adv.distributorType)
    raw_text = getattr(adv, 'rawAdvancedDict', '') or ''
    if raw_text:
        try:
            import yaml
            raw = yaml.safe_load(raw_text) or {}
        except Exception:                                # noqa: BLE001 - the writer refuses a bad raw dict itself
            raw = {}
        block = raw.get('distributor') if isinstance(raw, dict) else None
        if isinstance(block, dict) and block.get('type'):
            out = str(block['type'])
    return out


def _on(value) -> bool:
    return str(value).strip().lower() in ('true', 'yes', 'on', '1')


def cpu_load_sources() -> list:
    """The models of the case that record a CPU load for the loadBalancer, as the writers emit them:
    ``'chemistry'`` (constant/chemistryProperties ``cpuLoad true``, a chemistry workflow) and
    ``'cloud <name>'`` (a parcel cloud's ``cpuLoad true``). Case-wide; an unreadable part answers none."""
    out = []
    try:
        from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
        from foamflow.openfoam.v13.combustion_registry import CHEMISTRY_WORKFLOWS
        if (SpeciesCombustionModelDB.getWorkflowType() in CHEMISTRY_WORKFLOWS
                and SpeciesCombustionModelDB.getChemistryParams().get('cpuLoad', False)):
            out.append('chemistry')
    except Exception:                                    # noqa: BLE001 - no species model: no source
        logger.debug('cpu_load_sources: chemistry not read', exc_info=True)
    try:
        from foamflow.base.model.DPM_model import DPMModelManager
        from foamflow.base.model.model import DPMParticleType
        from foamflow.openfoam.lagrangian.cloud_placement import is_v13_cloud
        if DPMModelManager.particleType() != DPMParticleType.NONE:
            for cloud in DPMModelManager.properties().clouds or []:
                if not is_v13_cloud(cloud) and _on((getattr(cloud, 'physical_properties', None) or {})
                                                   .get('cpuLoad', '')):
                    out.append(f'cloud {getattr(cloud, "name", "")}'.strip())
    except Exception:                                    # noqa: BLE001 - no DPM model: no source
        logger.debug('cpu_load_sources: clouds not read', exc_info=True)
    return out


def load_balancer_cpu_load_refusal(motion, sources=None) -> str:
    """LOAD_BALANCER_CPU_LOAD_REFUSAL for a written motion (an enabled region motion, or the root when it
    has no region motions) whose distributor is ``loadBalancer`` while no model records a CPU load, else ''."""
    if not getattr(motion, 'enabled', True):
        return ''
    if getattr(motion, 'regionMotions', None):
        return ''
    if written_distributor_type(motion) != 'loadBalancer':
        return ''
    sources = cpu_load_sources() if sources is None else sources
    return '' if sources else LOAD_BALANCER_CPU_LOAD_REFUSAL


# FF-1118l / FF-1118m (R11.16 w4, 2026-12-16), at the tail (FF-H712). A meshToMesh topoChanger switches the
# case, at each of its times, to the mesh stored in constant/meshes/<timeName>/[<region>/]polyMesh: OpenFOAM 13
# reads it MUST_READ at the mapping step (meshToMesh_fvMeshTopoChanger.C:244-258) and stops with "Cannot find
# file "points" in directory "meshes/<t>/polyMesh"" when it is absent (v13 incompressibleFluid/movingCone run
# without `blockMesh -mesh <t>`, 2026-12-16). FoamFlow writes those meshes only from an enabled mesh sequence
# (openfoam/constant/raw_mesh_set.py); without one, the times were written and the meshes were not (test_98,
# test_196). The step lands on a mesh time only when the time step is adjusted to it: the topoChanger's
# meshToMeshAdjustTimeStep (meshToMeshAdjustTimeStep.C:97-100) reaches Time::adjustDeltaT (Time.C:70-96) only
# under writeControl adjustableRunTime (Time.C:1056-1058); with adjustTimeStep on and any other writeControl the
# run steps over every mesh time and never maps (meshToMesh_fvMeshTopoChanger.C:236-246; test_196: no "Mapping
# to mesh time" line; the steps went 9.99853e-06 -> 1.00009e-05 and 1.99982e-05 -> 2.00006e-05).
MESH_TO_MESH_MESHES_REFUSAL = (
    'The meshToMesh topology changer switches to the mesh of each of its times, and {where} has no '
    'mesh for {missing}: OpenFOAM 13 reads it at that time (meshToMesh_fvMeshTopoChanger.C:244-258) and '
    'stops with "Cannot find file points". Accepted when every time has its mesh: enable the Mesh Sequence '
    'and import one mesh per time, or put each mesh in {layout}.')
MESH_TO_MESH_WRITE_CONTROL_REFUSAL = (
    'The meshToMesh topology changer with an adjustable time step needs Write Control adjustableRunTime '
    '(or auto): only then does OpenFOAM 13 shorten the step to land on each mesh time (Time.C:1056-1058, '
    'meshToMeshAdjustTimeStep.C:97-100); with {write_control} the run steps over the mesh times and never '
    'maps (meshToMesh_fvMeshTopoChanger.C:236-246). Accepted with Write Control auto or adjustableRunTime, '
    'or a fixed time step.')


def mesh_to_mesh_written(motion) -> bool:
    """True when ``motion`` (an enabled region motion, or the root when it has no region motions) writes the
    panel's meshToMesh topoChanger."""
    from foamflow.base.dynamic_mesh.topo_changer import TopoChangerType
    if not getattr(motion, 'enabled', True) or getattr(motion, 'regionMotions', None):
        return False
    topo = getattr(motion, 'topoChanger', None)
    return topo is not None and topo.changerType == TopoChangerType.MESH_TO_MESH


def v13_time_name(value, time_format: str = 'general', precision=6) -> str:
    """Time::timeName of OpenFOAM 13 for a time value: C++ stream general / fixed / scientific at the
    controlDict timePrecision (default 6), the name of the constant/meshes/<t> folder v13 reads."""
    try:
        p = int(float(str(precision).strip() or 6))
    except (TypeError, ValueError):
        p = 6
    t = float(value)
    if time_format == 'fixed':
        return f'{t:.{p}f}'
    if time_format == 'scientific':
        return f'{t:.{p}e}'
    return f'{t:.{p}g}'


def mesh_to_mesh_time_names(topo, case_root, time_format: str = 'general', precision=6) -> list:
    """The meshToMesh times as v13 names them: the inline times, else the tokens of the include file
    (``$FOAM_CASE`` = ``case_root``); [] when they cannot be read (the writer reports those)."""
    import re
    from pathlib import Path
    tokens = [str(t) for t in (getattr(topo, 'timesInline', None) or [])]
    if not tokens:
        include = str(getattr(topo, 'timesInclude', '') or '').strip()
        path = Path(include.replace('$FOAM_CASE', str(case_root))) if include else None
        if path is None or not path.is_file():
            return []
        text = re.sub(r'/\*.*?\*/|//[^\n]*', ' ', path.read_text(encoding='utf-8', errors='ignore'), flags=re.S)
        tokens = re.findall(r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?', text)
    names = []
    for token in tokens:
        try:
            names.append(v13_time_name(token, time_format, precision))
        except (TypeError, ValueError):
            continue
    return names


def mesh_to_mesh_meshes_refusal(motion, case_root=None, time_format: str = 'general', precision=6) -> str:
    """FF-1118l: MESH_TO_MESH_MESHES_REFUSAL when ``motion`` writes a meshToMesh topoChanger with no enabled mesh
    sequence and a time has no complete polyMesh under constant/meshes/<timeName>/[<region>/]; else ''. An
    enabled sequence is checked by MeshSequenceValidator and written by RawMeshSet."""
    from pathlib import Path
    from foamflow_core.openfoam.polymesh import isPolyMesh
    if not mesh_to_mesh_written(motion):
        return ''
    sequence = getattr(motion, 'meshSequence', None)
    if sequence is not None and getattr(sequence, 'enabled', False):
        return ''
    if case_root is None:
        from foamflow.openfoam.file_system import FileSystem
        case_root = FileSystem.caseRoot()
    if case_root is None:
        return ''
    from foamflow.base.dynamic_mesh.mesh_sequence import mesh_time_poly_mesh
    region = getattr(motion, 'region', '') or ''
    names = mesh_to_mesh_time_names(motion.topoChanger, case_root, time_format, precision)
    missing = [n for n in names if not isPolyMesh(Path(case_root) / mesh_time_poly_mesh(n, region))]  # D-M2MREG
    if not missing:
        return ''
    where = f'region "{region}"' if region else 'the case'
    shown = ', '.join(missing[:4]) + (f' and {len(missing) - 4} more' if len(missing) > 4 else '')
    return MESH_TO_MESH_MESHES_REFUSAL.format(where=where, missing=f'time {shown}',
                                              layout=mesh_time_poly_mesh('<time>', region).as_posix())


def mesh_to_mesh_write_control_refusal(motion, adaptive: bool, write_control: str) -> str:
    """FF-1118m: MESH_TO_MESH_WRITE_CONTROL_REFUSAL when ``motion`` writes a meshToMesh topoChanger, the time
    step is adjustable and the written writeControl is not adjustableRunTime; else ''."""
    if not mesh_to_mesh_written(motion) or not adaptive:
        return ''
    if write_control in ('auto', 'adjustableRunTime', '', None):
        return ''
    return MESH_TO_MESH_WRITE_CONTROL_REFUSAL.format(write_control=f'Write Control {write_control}')
