"""Where the boundary-layer cells of a mesh come from: the mesh record or the mesh shape.

One helper shared by case generation, the zone preview and the eligibility
provider so the three always agree. ``resolve_layers`` looks at the provenance
record of the mesh. When the record matches the polyMesh and carries
``layer_membership`` (a labelList file relative to the case, or an inline
list; -1 = not a layer cell, >= 0 = layer index) and the data is valid, that
per-cell array is returned for ``zones.build_zones(..., layer_membership=)``.
Otherwise the array is None (zones fall back to geometric detection) and a
warning says why, when there is something to say.
"""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np

from foamflow.base.dynamic_mesh.mesh_provenance import (
    FOAMFLOW_RECORD, FOAMMESH_EXTENDED, detect_provenance, read_foammesh_records,
    read_foamflow_records,
)
from foamflow.services.dynamic_mesh.remesh import polymesh_io
from foamflow.services.dynamic_mesh.remesh.contracts import PolyMeshTopology, ProvenanceStatus

RECORDED = 'recorded'
DETECTED = 'detected'


@dataclass
class LayerSource:
    membership: Optional[np.ndarray]   # per-cell int64 (-1 = no layer) or None
    source: str                        # RECORDED | DETECTED
    warning: str = ''
    key: str = ''                      # changes when the layers used change (cache key part)

    @property
    def recorded(self) -> bool:
        return self.source == RECORDED

    def description(self) -> str:
        if self.recorded:
            return 'layers from the FoamMesh record'
        return 'layers reconstructed from mesh shape'


def parse_label_list(path) -> np.ndarray:
    """Read an ASCII labelList file (FoamFile header optional). Raises ValueError
    (PolyMeshFormatError/BinaryMeshError are ValueErrors) on anything unreadable."""
    path = str(path)
    text = polymesh_io._read_text(path)
    if polymesh_io._HEADER_RE.search(text):
        _, body = polymesh_io._split_header(text, path)
    else:
        body = polymesh_io._LINE_COMMENT_RE.sub(' ', polymesh_io._BLOCK_COMMENT_RE.sub(' ', text))
    arr, _ = polymesh_io._read_flat_list(body, 0, np.int64, path)
    return arr


def _validate(values, n_cells: int) -> np.ndarray:
    try:
        arr = np.asarray(values)
    except Exception:
        raise ValueError('not a list of integers') from None
    if arr.ndim != 1:
        raise ValueError('not a flat list')
    if arr.dtype.kind == 'f':
        if not np.all(np.isfinite(arr)) or not np.all(arr == np.floor(arr)):
            raise ValueError('entries are not integers')
    elif arr.dtype.kind not in 'iu':
        raise ValueError('entries are not integers')
    arr = arr.astype(np.int64)
    if arr.size != n_cells:
        raise ValueError(f'has {arr.size} entries but the mesh has {n_cells} cells')
    if arr.size and int(arr.min()) < -1:
        raise ValueError('contains a layer index below -1')
    return arr


def _file_path(case_dir, ref) -> Path:
    p = Path(str(ref))
    return p if p.is_absolute() else Path(case_dir) / p


def resolve_layers(case_dir, region, mesh: PolyMeshTopology, provenance=None) -> LayerSource:
    """Layer membership for ``mesh`` from its matched record, else detection.

    ``provenance`` may be passed when the caller has already run detect_provenance.
    """
    if provenance is None:
        provenance = detect_provenance(case_dir, mesh)
    if provenance.status is ProvenanceStatus.STALE:
        return LayerSource(None, DETECTED,
                           'The mesh provenance record does not match this mesh (it was replaced, '
                           'transformed or copied since); layers are reconstructed from mesh shape.',
                           'detected:stale')
    if provenance.status is not ProvenanceStatus.MATCHED:
        return LayerSource(None, DETECTED, '', 'detected:norecord')
    ref = provenance.record.get('layer_membership')
    if ref is None or ref == '' or (isinstance(ref, (list, tuple)) and not ref):
        return LayerSource(None, DETECTED, '', 'detected:norecord')

    n = int(mesh.nCells)
    what = 'The recorded layer membership'
    try:
        if isinstance(ref, (list, tuple)):
            what = 'The recorded layer membership (inline list)'
            values = ref
        else:
            what = f'The recorded layer membership file {ref}'
            path = _file_path(case_dir, ref)
            if not path.is_file():
                raise ValueError('not found')
            values = parse_label_list(path)
        arr = _validate(values, n)
    except (ValueError, OSError) as ex:
        return LayerSource(None, DETECTED,
                           f'{what} is unusable ({ex}); layers are reconstructed from mesh shape.',
                           'detected:invalid')
    digest = hashlib.sha1(arr.tobytes()).hexdigest()[:16]
    return LayerSource(arr, RECORDED, '', 'recorded:' + digest)


def records_signature(case_dir) -> tuple:
    """Cheap stat signature of the provenance record files and the layer files
    they reference, for caches that skip re-reading an unchanged mesh."""
    sig = []
    files = [Path(case_dir) / FOAMFLOW_RECORD, Path(case_dir) / FOAMMESH_EXTENDED]
    try:
        extended, _ = read_foammesh_records([case_dir])
        recs = list(extended) + list(read_foamflow_records(case_dir))
    except Exception:
        recs = []
    for rec in recs:
        ref = rec.get('layer_membership')
        if isinstance(ref, (str, os.PathLike)) and str(ref):
            files.append(_file_path(case_dir, ref))
    for p in files:
        try:
            st = os.stat(p)
        except OSError:
            continue
        sig.append((str(p), st.st_size, st.st_mtime_ns))
    return tuple(sig)
