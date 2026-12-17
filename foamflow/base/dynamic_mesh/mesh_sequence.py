# -*- coding: utf-8 -*-
"""Expanded MeshSequence model with crank-angle support and stronger coordination.

V2-3 additions on top of the existing MeshSequence model:
- ``crankAngle`` label on each event (engine cases use CA°)
- ``repeat`` coordination with topoChanger (matched pair)
- ``timeDelta`` coordination (matched pair)
- ``labelFormat`` enum: TIME | CRANK_ANGLE
- ``validate()`` helper that returns structured errors without touching the
  filesystem (complements MeshSequenceValidator which does disk checks)
"""
from __future__ import annotations

from dataclasses import dataclass, field as dataClassField
from enum import Enum
from pathlib import Path

from foamflow.coredb.libdb import E, nsmap


# D-M2MREG (R11.19 r1119-e): where OpenFOAM 13 keeps the mesh of a meshToMesh time. The topoChanger builds that
# fvMesh with name = mesh().dbDir() (the region), instance = constant and local = "meshes"/<timeName>
# (meshToMesh_fvMeshTopoChanger.C:248-258), and polyMesh::regionDir (polyMesh.C:54-63) puts the region name
# after the local path, so a region's mesh is constant/meshes/<timeName>/<region>/polyMesh, not
# constant/<region>/meshes/<timeName>/polyMesh. The utilities' `-mesh <name> -region <region>` use the same path
# (include/setMeshPath.H, createSpecifiedPolyMesh.H); multiRegion/CHT/engine2Valve2D/Allmesh lists the mesh
# times with `ls constant/meshes`. WSL check 2026-12-17: `blockMesh -mesh 0.5 -region fluid` wrote
# constant/meshes/0.5/fluid/polyMesh and checkMesh with the same options read it ("Mesh OK").
MESHES_ROOT = Path('constant') / 'meshes'


def mesh_time_poly_mesh(time_name: str, region: str = '', root: Path | str | None = None) -> Path:
    """The polyMesh folder v13 reads for the meshToMesh time ``time_name`` of ``region`` ('' = the single
    region): ``<root>/<timeName>/[<region>/]polyMesh``, ``root`` defaulting to constant/meshes, relative to the
    case. The single source of truth for that path (writer, validators, boundary writers, refusals)."""
    base = Path(root) if root not in (None, '') else MESHES_ROOT
    base = base / str(time_name)
    return (base / region if region else base) / 'polyMesh'


#: The tooltip of the read-only "Mesh Location" rows (owner 2026-12-17: the typed target root is removed).
MESH_LOCATION_TIP = ('Where the meshToMesh meshes go. OpenFOAM v13 reads them only from '
                     'constant/meshes/<time>/[<region>/]polyMesh (meshToMesh_fvMeshTopoChanger.C:248-258), '
                     'so the folder is fixed and not typed.')


def mesh_location_text(region: str = '') -> str:
    """The read-only "Mesh Location" text: ``constant/meshes/<time>/[<region>/]polyMesh``."""
    return mesh_time_poly_mesh('<time>', region or '').as_posix()


class MeshSequenceSourceKind(Enum):
    IMPORTED  = 'imported'
    GENERATED = 'generated'


class MeshSequenceBaseMeshPolicy(Enum):
    NONE           = 'none'
    COPY_FIRST     = 'copyFirst'
    SELECTED_EVENT = 'selectedEvent'


class MeshSequenceLabelFormat(Enum):
    """How time labels are expressed in the mesh sequence."""
    TIME        = 'time'         # Standard simulation time (default)
    CRANK_ANGLE = 'crankAngle'   # Engine crank-angle degrees


@dataclass
class MeshSequenceEvent:
    userTime: str          = ''
    timeName: str          = ''
    sourcePath: str        = ''
    generatedRecipeId: str = ''
    notes: str             = ''
    validationStatus: str  = ''
    crankAngle: str        = ''   # V2-3: optional CA° label (e.g. "-180")

    @property
    def effectiveTimeName(self) -> str:
        return (self.timeName or self.userTime).strip()

    @classmethod
    def fromElement(cls, e) -> 'MeshSequenceEvent':
        if e is None:
            return MeshSequenceEvent()
        return MeshSequenceEvent(
            userTime=e.findtext('userTime', default='', namespaces=nsmap) or '',
            timeName=e.findtext('timeName', default='', namespaces=nsmap) or '',
            sourcePath=e.findtext('sourcePath', default='', namespaces=nsmap) or '',
            generatedRecipeId=e.findtext('generatedRecipeId', default='', namespaces=nsmap) or '',
            notes=e.findtext('notes', default='', namespaces=nsmap) or '',
            validationStatus=e.findtext('validationStatus', default='', namespaces=nsmap) or '',
            crankAngle=e.findtext('crankAngle', default='', namespaces=nsmap) or '',
        )

    def toElement(self):
        return E('event',
                 E('userTime', str(self.userTime)),
                 E('timeName', str(self.timeName)),
                 E('sourcePath', str(self.sourcePath)),
                 E('generatedRecipeId', str(self.generatedRecipeId)),
                 E('notes', str(self.notes)),
                 E('validationStatus', str(self.validationStatus)),
                 E('crankAngle', str(self.crankAngle)))


@dataclass
class MeshSequence:
    enabled: bool                      = False
    region: str                        = ''
    sourceKind: MeshSequenceSourceKind = MeshSequenceSourceKind.IMPORTED
    meshTimesTarget: str               = ''
    baseMeshPolicy: MeshSequenceBaseMeshPolicy = MeshSequenceBaseMeshPolicy.NONE
    selectedBaseTime: str              = ''
    events: list = dataClassField(default_factory=list)   # list[MeshSequenceEvent]

    # V2-3: coordination fields (must match topoChanger when MESH_TO_MESH)
    labelFormat: MeshSequenceLabelFormat = MeshSequenceLabelFormat.TIME
    repeat: str    = ''          # mirrors TopoChanger.repeat (empty = no repeat)
    timeDelta: str = '1e-6'      # mirrors TopoChanger.timeDelta

    @classmethod
    def fromElement(cls, e) -> 'MeshSequence':
        if e is None:
            return MeshSequence()

        sourceKindText = e.findtext('sourceKind', default='imported', namespaces=nsmap) or 'imported'
        basePolicyText = e.findtext('baseMeshPolicy', default='none', namespaces=nsmap) or 'none'
        labelFmtText   = e.findtext('labelFormat', default='time', namespaces=nsmap) or 'time'

        try:
            sourceKind = MeshSequenceSourceKind(sourceKindText)
        except ValueError:
            sourceKind = MeshSequenceSourceKind.IMPORTED
        try:
            baseMeshPolicy = MeshSequenceBaseMeshPolicy(basePolicyText)
        except ValueError:
            baseMeshPolicy = MeshSequenceBaseMeshPolicy.NONE
        try:
            labelFormat = MeshSequenceLabelFormat(labelFmtText)
        except ValueError:
            labelFormat = MeshSequenceLabelFormat.TIME

        events = []
        eventsEl = e.find('events', namespaces=nsmap)
        if eventsEl is not None:
            for eventEl in eventsEl.findall('event', namespaces=nsmap):
                events.append(MeshSequenceEvent.fromElement(eventEl))

        return MeshSequence(
            enabled=e.findtext('enabled', default='false', namespaces=nsmap) == 'true',
            region=e.findtext('region', default='', namespaces=nsmap) or '',
            sourceKind=sourceKind,
            meshTimesTarget=e.findtext('meshTimesTarget', default='', namespaces=nsmap) or '',
            baseMeshPolicy=baseMeshPolicy,
            selectedBaseTime=e.findtext('selectedBaseTime', default='', namespaces=nsmap) or '',
            events=events,
            labelFormat=labelFormat,
            repeat=e.findtext('repeat', default='', namespaces=nsmap) or '',
            timeDelta=e.findtext('timeDelta', default='1e-6', namespaces=nsmap) or '1e-6',
        )

    def toElement(self):
        eventsEl = E('events')
        for event in self.events:
            eventsEl.append(event.toElement())

        return E('meshSequence',
                 E('enabled', 'true' if self.enabled else 'false'),
                 E('region', self.region),
                 E('sourceKind', self.sourceKind.value),
                 E('meshTimesTarget', self.meshTimesTarget),
                 E('baseMeshPolicy', self.baseMeshPolicy.value),
                 E('selectedBaseTime', self.selectedBaseTime),
                 E('labelFormat', self.labelFormat.value),
                 E('repeat', str(self.repeat)),
                 E('timeDelta', str(self.timeDelta)),
                 eventsEl)

    # ── Derived properties ────────────────────────────────────────────────

    @property
    def activeEvents(self) -> list:
        return [event for event in self.events if event.effectiveTimeName]

    def effective_region(self, fallback: str = '') -> str:
        return self.region or fallback or ''

    def event_poly_mesh(self, time_name: str, fallback_region: str = '') -> Path:
        """``constant/meshes/<timeName>/[<region>/]polyMesh`` relative to the case (D-M2MREG). No stored root:
        v13 hard-codes the local "meshes" folder (meshToMesh_fvMeshTopoChanger.C:248-258), owner 2026-12-17."""
        return mesh_time_poly_mesh(time_name, self.effective_region(fallback_region))

    def effective_mesh_times_target(self, fallback_region: str = '') -> Path:
        if self.meshTimesTarget.strip():
            return Path(self.meshTimesTarget)
        region = self.effective_region(fallback_region)
        return Path('constant') / region / 'meshTimes' if region else Path('constant') / 'meshTimes'

    # ── Structural validation (no I/O) ────────────────────────────────────

    def validate_structure(self, topo=None) -> list:
        """Return list of error strings for structural issues.

        Does NOT perform filesystem checks (use MeshSequenceValidator for that).
        Checks:
        - At least one active event
        - No duplicate time labels
        - repeat / timeDelta coordination with topoChanger when provided
        """
        errors = []
        if not self.enabled:
            return errors

        events = self.activeEvents
        if not events:
            errors.append('Mesh sequence is enabled but has no events with a time label.')
            return errors

        # Duplicate time label check
        seen = set()
        for evt in events:
            t = evt.effectiveTimeName
            if t in seen:
                errors.append(f'Duplicate mesh sequence time label "{t}".')
            seen.add(t)

        # Coordination with topoChanger
        if topo is not None:
            from foamflow.base.dynamic_mesh.topo_changer import TopoChangerType
            if getattr(topo, 'changerType', None) == TopoChangerType.MESH_TO_MESH:
                # repeat must match
                seq_repeat = str(self.repeat).strip()
                topo_repeat = str(getattr(topo, 'repeat', '')).strip()
                if seq_repeat != topo_repeat:
                    errors.append(
                        f'MeshSequence.repeat "{seq_repeat}" does not match '
                        f'TopoChanger.repeat "{topo_repeat}".'
                    )
                # timeDelta must match
                seq_td = str(self.timeDelta).strip()
                topo_td = str(getattr(topo, 'timeDelta', '1e-6')).strip()
                if seq_td != topo_td:
                    errors.append(
                        f'MeshSequence.timeDelta "{seq_td}" does not match '
                        f'TopoChanger.timeDelta "{topo_td}".'
                    )

        return errors
