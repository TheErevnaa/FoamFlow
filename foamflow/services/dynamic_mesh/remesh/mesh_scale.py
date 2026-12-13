# -*- coding: utf-8 -*-
"""Mesh scale information for the Dynamic Mesh page ("Mesh scale info").

Reads ``constant/[<region>/]polyMesh`` of a case and reports the cell count, the
smallest and largest cell size (cube root of the cell volume), the largest
skewness and the largest non-orthogonality. The skewness and non-orthogonality
follow the definitions of OpenFOAM's checkMesh from the face and cell centres,
so they are estimates that agree with checkMesh to rounding on ordinary meshes.
Nothing here touches Qt or CoreDB; call it off the GUI thread.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional

import numpy as np

from foamflow.services.dynamic_mesh.remesh import extract as ext
from foamflow.services.dynamic_mesh.remesh.polymesh_io import mesh_dir, read_polymesh


@dataclass
class MeshScaleInfo:
    n_cells: int
    min_cell_size: float
    max_cell_size: float
    max_skewness: float
    max_non_orthogonality: float     # degrees


def mesh_present(case_dir, region: str = '') -> bool:
    return os.path.isfile(os.path.join(mesh_dir(str(case_dir), region), 'points')) or \
        os.path.isfile(os.path.join(mesh_dir(str(case_dir), region), 'points.gz'))


def mesh_scale_info(case_dir, region: str = '') -> Optional[MeshScaleInfo]:
    """Scale information of the case mesh, or None when the case has no polyMesh."""
    if not mesh_present(case_dir, region):
        return None
    return scale_info_of(read_polymesh(str(case_dir), region))


def scale_info_of(mesh) -> MeshScaleInfo:
    nC, nInt = mesh.nCells, mesh.nInternalFaces
    own, nei = mesh.owner, mesh.neighbour
    sf, cf = ext.face_geometry(mesh.points, mesh.faces)

    cnt = np.bincount(own, minlength=nC) + np.bincount(nei, minlength=nC)
    est = np.zeros((nC, 3))
    for d in range(3):
        est[:, d] = np.bincount(own, weights=cf[:, d], minlength=nC) + \
            np.bincount(nei, weights=cf[:nInt, d], minlength=nC)
    est /= np.maximum(cnt, 1)[:, None]

    # pyramid decomposition: volume and volume-weighted centre of every cell
    vol = np.zeros(nC)
    ctr = np.zeros((nC, 3))
    for ids, cells, sign in ((np.arange(len(own)), own, 1.0), (np.arange(nInt), nei[:nInt], -1.0)):
        if len(ids) == 0:
            continue
        pv = sign * np.einsum('ij,ij->i', sf[ids], cf[ids] - est[cells]) / 3.0
        pc = 0.75 * cf[ids] + 0.25 * est[cells]
        vol += np.bincount(cells, weights=pv, minlength=nC)
        for d in range(3):
            ctr[:, d] += np.bincount(cells, weights=pv * pc[:, d], minlength=nC)
    good = np.abs(vol) > 0
    ctr[good] /= vol[good][:, None]
    ctr[~good] = est[~good]

    size = np.cbrt(np.abs(vol))
    skew = 0.0
    nonOrtho = 0.0
    if nInt:
        d = ctr[nei[:nInt]] - ctr[own[:nInt]]
        dMag = np.linalg.norm(d, axis=1)
        sMag = np.linalg.norm(sf[:nInt], axis=1)
        cosA = np.einsum('ij,ij->i', d, sf[:nInt]) / np.maximum(dMag * sMag, 1e-300)
        nonOrtho = float(np.degrees(np.arccos(np.clip(cosA, -1.0, 1.0))).max())
        proj = np.einsum('ij,ij->i', sf[:nInt], cf[:nInt] - ctr[own[:nInt]]) / \
            np.maximum(np.einsum('ij,ij->i', sf[:nInt], d), 1e-300)
        off = cf[:nInt] - ctr[own[:nInt]] - proj[:, None] * d
        skew = float((np.linalg.norm(off, axis=1) / np.maximum(dMag, 1e-300)).max())
    if len(own) > nInt:
        b = slice(nInt, len(own))
        d = cf[b] - ctr[own[b]]
        dMag = np.linalg.norm(d, axis=1)
        s2 = np.maximum(np.einsum('ij,ij->i', sf[b], sf[b]), 1e-300)
        perp = d - (np.einsum('ij,ij->i', d, sf[b]) / s2)[:, None] * sf[b]
        # a boundary face centre lies on the face; its offset from the cell centre normal is the skewness
        skew = max(skew, float((np.linalg.norm(perp, axis=1) / np.maximum(dMag, 1e-300)).max()))
    return MeshScaleInfo(n_cells=int(nC), min_cell_size=float(size.min()) if nC else 0.0,
                         max_cell_size=float(size.max()) if nC else 0.0,
                         max_skewness=skew, max_non_orthogonality=nonOrtho)
