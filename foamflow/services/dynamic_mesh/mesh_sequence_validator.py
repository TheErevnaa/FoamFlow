# -*- coding: utf-8 -*-
from __future__ import annotations

import gzip
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

from foamflow.base.dynamic_mesh.mesh_sequence import MeshSequence
from foamflow.base.dynamic_mesh.topo_changer import TopoChanger, TopoChangerType
from foamflow_core.openfoam.polymesh import isPolyMesh

logger = logging.getLogger(__name__)


@dataclass
class MeshSequenceValidationResult:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


class MeshSequenceValidator:
    """Validates imported/generated mesh-sequence assets before case generation."""

    REQUIRED_POLYMESH_FILES = ('boundary', 'faces', 'neighbour', 'owner', 'points')

    def validate(self, sequence: MeshSequence, topo: TopoChanger | None = None,
                 required_patches: set[str] | None = None,
                 required_zones: set[str] | None = None,
                 region: str = '') -> MeshSequenceValidationResult:
        result = MeshSequenceValidationResult()
        if not sequence.enabled:
            return result

        events = sequence.activeEvents
        if not events:
            result.errors.append('Mesh sequence is enabled but has no events.')
            return result

        seen_times = set()
        reference_patches = None
        for event in events:
            time_name = event.effectiveTimeName
            if time_name in seen_times:
                result.errors.append(f'Duplicate mesh sequence time "{time_name}".')
            seen_times.add(time_name)

            poly_mesh = self.resolve_poly_mesh(event.sourcePath)
            if poly_mesh is None:
                result.errors.append(
                    f'Mesh sequence event "{time_name}" does not point to a valid polyMesh.')
                continue

            patches = self.boundary_names(poly_mesh)
            if reference_patches is None:
                reference_patches = patches
            elif patches != reference_patches:
                result.errors.append(
                    f'Mesh sequence event "{time_name}" boundary patches differ from the first event.')

            missing = sorted((required_patches or set()) - patches)
            if missing:
                result.errors.append(
                    f'Mesh sequence event "{time_name}" is missing required patch(es): {", ".join(missing)}.')

            missing_zones = sorted((required_zones or set()) - self.zone_names(poly_mesh))
            if missing_zones:
                result.errors.append(
                    f'Mesh sequence event "{time_name}" is missing required zone file(s): {", ".join(missing_zones)}.')

        self._validate_topo(sequence, topo, region, result)
        return result

    @classmethod
    def resolve_poly_mesh(cls, path_text: str) -> Path | None:
        if not path_text or not path_text.strip():
            return None
        path = Path(path_text.strip())
        for candidate in (path, path / 'polyMesh'):
            if isPolyMesh(candidate):
                return candidate
        return None

    @classmethod
    def boundary_names(cls, poly_mesh: Path) -> set[str]:
        boundary = poly_mesh / 'boundary'
        packed = poly_mesh / 'boundary.gz'
        if boundary.is_file():
            text = boundary.read_text(encoding='utf-8', errors='ignore')
        elif packed.is_file():
            try:
                with gzip.open(packed, 'rt', encoding='utf-8', errors='ignore') as stream:
                    text = stream.read()
            except (OSError, EOFError):
                logger.warning('Cannot read %s', packed, exc_info=True)
                return set()
        else:
            return set()
        names = set()
        for match in re.finditer(r'^\s*([A-Za-z_][\w./+-]*)\s*\{', text, re.MULTILINE):
            name = match.group(1)
            if name not in {'FoamFile'}:
                names.add(name)
        return names

    @classmethod
    def zone_names(cls, poly_mesh: Path) -> set[str]:
        zones = set()
        for name in ('cellZones', 'faceZones', 'pointZones'):
            if (poly_mesh / name).is_file() or (poly_mesh / f'{name}.gz').is_file():
                zones.add(name)
        return zones

    def _validate_topo(self, sequence: MeshSequence, topo: TopoChanger | None, region: str,
                       result: MeshSequenceValidationResult):
        if topo is None or topo.changerType != TopoChangerType.MESH_TO_MESH:
            return
        event_times = [event.effectiveTimeName for event in sequence.activeEvents]
        if topo.timesInline:
            topo_times = [str(t) for t in topo.timesInline]
            if topo_times != event_times:
                result.errors.append('topoChanger.timesInline differs from MeshSequence.events.')
            return

        expected = self._include_path(sequence, region)
        configured = (topo.timesInclude or '').strip().replace('\\', '/')
        if configured and configured != expected:
            result.errors.append(
                f'topoChanger.timesInclude "{configured}" does not match mesh sequence target "{expected}".')

    @staticmethod
    def _include_path(sequence: MeshSequence, region: str) -> str:
        target = sequence.effective_mesh_times_target(region).as_posix()
        return f'$FOAM_CASE/{target}'
