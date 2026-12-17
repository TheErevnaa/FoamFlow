# -*- coding: utf-8 -*-
from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

from foamflow.base.dynamic_mesh.mesh_sequence import (
    MESHES_ROOT,
    MeshSequence,
    MeshSequenceBaseMeshPolicy,
    MeshSequenceSourceKind,
)
from foamflow.openfoam.file_system import FileSystem
from foamflow_core.openfoam.polymesh import isPolyMesh


class RawMeshSet:
    """Copies imported mesh-sequence polyMesh folders into the OpenFOAM case."""

    def __init__(self, mesh_sequence: MeshSequence, region: str = ''):
        self._mesh_sequence = mesh_sequence
        self._region = region

    @property
    def path(self) -> Path:
        return self._target_root()

    def _target_root(self) -> Path:
        return FileSystem.caseRoot() / MESHES_ROOT  # v13 reads only constant/meshes (owner 2026-12-17)

    def _constant_path(self) -> Path:
        region = self._mesh_sequence.effective_region(self._region)
        return FileSystem.constantPath(region)

    def build(self):
        return self

    def write(self):
        seq = self._mesh_sequence
        if not seq.enabled or seq.sourceKind != MeshSequenceSourceKind.IMPORTED:
            return

        copied: dict[str, Path] = {}
        for event in seq.activeEvents:
            source = _resolve_poly_mesh_source(event.sourcePath)
            if source is None:
                continue
            target = FileSystem.caseRoot() / seq.event_poly_mesh(event.effectiveTimeName, self._region)  # D-M2MREG
            _copy_poly_mesh(source, target)
            copied[event.effectiveTimeName] = target

        base_source = self._base_source(copied)
        if base_source is not None:
            _copy_poly_mesh(base_source, self._constant_path() / 'polyMesh')

    def _base_source(self, copied: dict[str, Path]) -> Path | None:
        policy = self._mesh_sequence.baseMeshPolicy
        if policy == MeshSequenceBaseMeshPolicy.NONE:
            return None
        if policy == MeshSequenceBaseMeshPolicy.SELECTED_EVENT:
            return copied.get(self._mesh_sequence.selectedBaseTime)
        if not copied:
            return None
        first_key = sorted(copied, key=_time_sort_key)[0]
        return copied[first_key]


def _resolve_poly_mesh_source(path_text: str) -> Path | None:
    if not path_text or not path_text.strip():
        return None
    path = Path(path_text.strip())
    candidates = [path, path / 'polyMesh']
    for candidate in candidates:
        if isPolyMesh(candidate):
            return candidate
    return None


def _copy_poly_mesh(source: Path, target: Path):
    if _tree_hash(source) == _tree_hash(target):
        return
    if target.exists():
        shutil.rmtree(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, target, copy_function=shutil.copy2)


def _tree_hash(path: Path) -> str:
    if not path.is_dir():
        return ''
    digest = hashlib.sha256()
    for file_path in sorted(p for p in path.rglob('*') if p.is_file()):
        rel = file_path.relative_to(path).as_posix()
        digest.update(rel.encode('utf-8'))
        digest.update(b'\0')
        with open(file_path, 'rb') as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b''):
                digest.update(chunk)
    return digest.hexdigest()


def _time_sort_key(value: str):
    try:
        return (0, float(value))
    except (TypeError, ValueError):
        return (1, str(value))


def windows_path_to_wsl(path: str) -> str:
    """Best-effort display/runner translation for Windows drive paths."""
    p = Path(path)
    drive = p.drive.rstrip(':').lower()
    if not drive:
        return path.replace('\\', '/')
    tail = p.as_posix().split(':', 1)[1].lstrip('/')
    return f'/mnt/{drive}/{tail}'
