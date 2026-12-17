# -*- coding: utf-8 -*-
"""Pure helpers for validating and fingerprinting local decomposed cases."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from foamflow.base.dynamic_mesh.mesh_sequence import mesh_time_poly_mesh
from foamflow.base.field_files import fieldPath


PROCESSOR_RE = re.compile(r'^processor([0-9]+)$')
TIME_RE = re.compile(r'^[-+]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$')
REQUIRED_POLYMESH_FILES = ('boundary', 'faces', 'neighbour', 'owner', 'points')


@dataclass(frozen=True)
class WorkspaceEvidence:
    valid: bool
    message: str
    processor_count: int
    fingerprint: str = ''
    result_times: tuple[str, ...] = ()


def processor_directories(root: Path) -> list[Path]:
    root = Path(root)
    return sorted(
        (entry for entry in root.iterdir()
         if entry.is_dir() and PROCESSOR_RE.fullmatch(entry.name)),
        key=lambda item: int(PROCESSOR_RE.fullmatch(item.name).group(1)),
    ) if root.is_dir() else []


def time_directories(root: Path) -> list[Path]:
    root = Path(root)
    return sorted(
        (entry for entry in root.iterdir() if entry.is_dir() and TIME_RE.fullmatch(entry.name)),
        key=lambda item: float(item.name),
    ) if root.is_dir() else []


def serial_mesh_locations(root: Path) -> tuple[Path, ...]:
    """Return polyMesh paths relative to ``constant`` for all serial regions."""
    constant = Path(root) / 'constant'
    if not constant.is_dir():
        return ()
    locations: list[Path] = []
    direct = constant / 'polyMesh'
    if direct.is_dir():
        locations.append(Path('polyMesh'))
    for child in sorted(constant.iterdir(), key=lambda p: p.name):
        if child.is_dir() and (child / 'polyMesh').is_dir():
            locations.append(Path(child.name) / 'polyMesh')
    return tuple(locations)


# D-M2MPAR (R11.19 r1119-d): the meshes a meshToMesh topoChanger switches to. OpenFOAM 13 reads each one
# from constant/meshes/<timeName>/[<region>/]polyMesh: meshToMesh_fvMeshTopoChanger.C:248-258 builds the
# fvMesh with name = mesh().dbDir() (the region) and local = "meshes"/<timeName>, and polyMesh::regionDir
# (polyMesh.C:53-63) puts the region name after the local path. A parallel run reads the same path under
# processorN/constant, which only `decomposePar -mesh <timeName> [-region <region>]` writes (setMeshPath.H;
# tutorials/incompressibleFluid/movingCone/Allrun-parallel, multiRegion/CHT/engine2Valve2D/Allrun). Without
# it rank 1 stopped at the first mesh time: 'Cannot find file "points" in directory "meshes/0.0015/polyMesh"'.
def mesh_sequence_locations(root: Path) -> tuple[tuple[str, str, Path], ...]:
    """``(meshName, region, location)`` of every serial mesh under constant/meshes, ``location`` relative to
    ``constant`` (``meshes/<name>/polyMesh`` or ``meshes/<name>/<region>/polyMesh``), in time order."""
    meshes = Path(root) / 'constant' / 'meshes'
    if not meshes.is_dir():
        return ()

    def order(path: Path):
        return (0, float(path.name), path.name) if TIME_RE.fullmatch(path.name) else (1, 0.0, path.name)

    def located(mesh: Path):
        if (mesh / 'polyMesh').is_dir():
            yield mesh.name, '', mesh_time_poly_mesh(mesh.name, '', 'meshes')
        for child in sorted(mesh.iterdir(), key=lambda p: p.name):
            if child.is_dir() and child.name != 'polyMesh' and (child / 'polyMesh').is_dir():
                yield mesh.name, child.name, mesh_time_poly_mesh(mesh.name, child.name, 'meshes')

    return tuple(entry for mesh in sorted((p for p in meshes.iterdir() if p.is_dir()), key=order)
                 for entry in located(mesh))


def reconstruct_start_time(processor: Path, latest: str) -> str:
    """The time ``reconstructPar`` must start from to reconstruct ``latest``: the last processor time at or
    before ``latest`` that holds a new mesh topology (``polyMesh/faces``, any region), when it is earlier than
    ``latest``; else ''. v13 refuses to begin at a time whose mesh is that of an earlier time
    (domainDecomposition.C:700-708 "Cannot begin mesh reconstruction at time ... Reconstruction must start
    from this earlier time"), so after a topology change `reconstructPar -latestTime` fails."""
    try:
        latest_value = float(latest)
    except (TypeError, ValueError):
        return ''
    for time_dir in reversed(time_directories(processor)):
        value = float(time_dir.name)
        if value > latest_value:
            continue
        meshes = [time_dir / 'polyMesh'] + [child / 'polyMesh' for child in time_dir.iterdir() if child.is_dir()]
        if any(mesh.is_dir() and fieldPath(mesh, 'faces') is not None for mesh in meshes):
            return '' if value == latest_value else time_dir.name
    return ''


def _hash_file(hasher, path: Path, relative: str) -> None:
    hasher.update(relative.encode('utf-8', errors='replace'))
    try:
        with path.open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                hasher.update(chunk)
    except OSError as exc:
        hasher.update(f'<unreadable:{exc}>'.encode('utf-8', errors='replace'))


def compute_decomposition_fingerprint(
    root: Path,
    ranks: int,
    base_config_hash: str = '',
    method: str = 'scotch',
    backend: str = 'openfoam_v13',
) -> str:
    """Hash every input that determines the local decomposed workspace."""
    root = Path(root)
    hasher = hashlib.sha256()
    header = {
        'schema': 2,
        'ranks': int(ranks),
        'method': str(method),
        'backend': str(backend),
        'mesh_locations': [path.as_posix() for path in serial_mesh_locations(root)],
    }
    sequence = [location for _name, _region, location in mesh_sequence_locations(root)]
    if sequence:   # D-M2MPAR: only when present, so the fingerprint of every other case is unchanged
        header['mesh_sequence'] = [path.as_posix() for path in sequence]
    hasher.update(json.dumps(header, sort_keys=True).encode('utf-8'))
    constant = root / 'constant'
    for location in (*serial_mesh_locations(root), *sequence):
        mesh = constant / location
        for name in REQUIRED_POLYMESH_FILES:
            path = fieldPath(mesh, name)   # FF-0901: v13 reads <name>.gz too (IFstream.C:55-71)
            if path is not None:
                _hash_file(hasher, path, f'constant/{location.as_posix()}/{path.name}')
            else:
                hasher.update(f'<missing:{location.as_posix()}/{name}>'.encode())
    # Decomposition dictionaries are service-owned inputs. Hash every regional
    # copy when present; planned rank/method values above cover first refresh.
    system = root / 'system'
    if system.is_dir():
        for managed_name in ('decomposeParDict', 'topoSetDict'):
            for path in sorted(system.rglob(managed_name)):
                if path.is_file():
                    _hash_file(hasher, path, path.relative_to(root).as_posix())
    initial_times = time_directories(root)
    if initial_times:
        initial = min(initial_times, key=lambda path: float(path.name))
        hasher.update(f'initial-time:{initial.name}'.encode())
        for path in sorted(initial.rglob('*')):
            if path.is_file():
                _hash_file(hasher, path, path.relative_to(root).as_posix())
    return hasher.hexdigest()


def verify_decomposed_workspace(
    root: Path,
    ranks: int,
    expected_fingerprint: str = '',
) -> WorkspaceEvidence:
    root = Path(root)
    try:
        ranks = int(ranks)
    except (TypeError, ValueError):
        return WorkspaceEvidence(False, 'Invalid MPI process count.', 0)
    if ranks <= 1:
        return WorkspaceEvidence(True, 'Serial mode does not require a decomposed workspace.', 0)
    if not root.is_dir():
        return WorkspaceEvidence(False, f'Case root does not exist: {root}', 0)

    processors = processor_directories(root)
    if len(processors) != ranks:
        return WorkspaceEvidence(
            False, f'Expected {ranks} processor directories, found {len(processors)}.', len(processors)
        )
    expected_names = [f'processor{i}' for i in range(ranks)]
    actual_names = [path.name for path in processors]
    if actual_names != expected_names:
        return WorkspaceEvidence(
            False,
            f'Processor directories are not contiguous: expected {expected_names}, found {actual_names}.',
            len(processors),
        )

    meshes = serial_mesh_locations(root)
    if not meshes:
        return WorkspaceEvidence(False, 'No serial polyMesh was found for workspace verification.', len(processors))

    meshes = (*meshes, *(location for _name, _region, location in mesh_sequence_locations(root)))  # D-M2MPAR
    common_times: set[str] | None = None
    for processor in processors:
        for location in meshes:
            processor_mesh = processor / 'constant' / location
            if not processor_mesh.is_dir():
                return WorkspaceEvidence(
                    False, f'Missing decomposed mesh: {processor.name}/constant/{location.as_posix()}',
                    len(processors),
                )
            missing = [name for name in REQUIRED_POLYMESH_FILES if fieldPath(processor_mesh, name) is None]
            if missing:
                return WorkspaceEvidence(
                    False,
                    f'Incomplete decomposed mesh in {processor.name}: missing {", ".join(missing)}.',
                    len(processors),
                )
        times = {path.name for path in time_directories(processor)}
        if not times:
            return WorkspaceEvidence(
                False, f'{processor.name} contains no decomposed time directory.', len(processors)
            )
        common_times = times if common_times is None else common_times & times

    if not common_times:
        return WorkspaceEvidence(
            False, 'Processor directories do not share a common result/initial time.', len(processors)
        )
    return WorkspaceEvidence(
        True,
        'Processor meshes and common time directories are complete.',
        len(processors),
        expected_fingerprint,
        tuple(sorted(common_times, key=float)),
    )


def verify_reconstructed_results(root: Path, processor_times: Iterable[str]) -> tuple[bool, str]:
    expected = {str(value) for value in processor_times}
    serial = {path.name for path in time_directories(root)}
    missing = sorted(expected - serial, key=float)
    if missing:
        return False, f'Reconstructed serial times are missing: {", ".join(missing)}.'
    if not serial:
        return False, 'No reconstructed serial time directories were found.'
    return True, f'Verified {len(serial)} reconstructed serial time directorie(s).'
