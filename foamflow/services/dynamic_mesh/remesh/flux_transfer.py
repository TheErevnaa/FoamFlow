"""Face fluxes of the ALE restart state after a remesh event (WP1.5): ``Uf`` and ``phi`` on the rebuilt window.

What the solver needs, from the OpenFOAM 13 source (read in WSL, ``applications/modules/incompressibleFluid`` and
``src/finiteVolume/finiteVolume/fvc/fvcMeshPhi.C``):

* ``phi`` is stored MESH-RELATIVE (``fvc::makeRelative(phi, U)`` is the last line of ``correctPressure``) and ``Uf``
  (``surfaceVectorField``, absolute) is what the moving-mesh step is built from. On a dynamic mesh ``correctPhi``
  defaults to true: after every ``mesh.move()`` ``motionCorrector`` sets ``phi = Sf & Uf`` (absolute) and projects it
  with the ``pcorr`` Poisson equation, then makes it relative. ``fvc::correctUf`` ends every pressure corrector with
  ``Uf = interpolate(U)`` whose normal component is replaced by ``phi_abs / |Sf|``. ``fvc::ddtCorr(U, phi, Uf)`` on a
  dynamic mesh uses ``Uf.oldTime()`` (``Uf_0``, ``Uf_0_0`` for ``backward``).
* ``Uf`` and ``Uf_0`` are therefore the state that carries the face flux and its time history through a restart;
  ``phi`` is overwritten by the first step. ``Uf`` is read ``READ_IF_PRESENT``: when the file is missing the solver
  builds ``Uf = interpolate(U)`` on EVERY face of the case, so the first ``pcorr`` projection acts on the whole mesh and
  ``ddtCorr`` sees ``Sf & (interpolate(U) - interpolate(U_0))`` instead of the stored history. Until WP1.5 the transfer
  dropped ``Uf``, ``Uf_0`` (``transfer._DERIVED``) so that was the event "kick".

What this module writes, for every time level of ``Uf`` (``Uf``, ``Uf_0``, ``Uf_0_0``) the old time directory has:

* retained faces: the old ``Uf`` vector, bit for bit (the retained cells and their faces are the old solution);
* window faces: ``Uf = U_f + n (phi / |Sf| - n . U_f)`` with ``U_f`` the linear interpolation of the transferred ``U`` of
  that time level (``U``, ``U_0``, ``U_0_0``) and ``phi`` the flux below;
* ``phi`` (absolute, the mesh is at rest when it is read, so absolute = relative): ``Sf . Uf`` on every face of the
  level 0, written over the file the transfer produced.

The window flux (incompressible): start from ``Sf . U_f`` on the window's internal faces; the faces of the window that
touch the retained mesh are the interface patches (``nonConformal_inner / _outer`` on the retained side,
``region_inner / _outer`` on the window side) and their fluxes are fixed: the retained side from the old ``Uf``
(exact, the face was an interior face of the old mesh) or, where that is not known (an old non-conformal seam), from
the continuity of the retained cell; the window side from the retained side through the exact face-overlap areas of
the two interface surfaces. Then ``phi`` is projected divergence free on the window cells with those boundary fluxes
fixed: the correction is ``g_f (lambda_P - lambda_N)`` with ``g_f = |Sf|^2 / (Sf . d)``, the same operator as the
solver's ``pcorr`` (``rAU`` = 1), ``L lambda = -div(phi)`` solved on the window cells (one pinned constant per
connected window part; the net boundary flux of a part is removed uniformly and reported).

Not written, on purpose: ``meshPhi``, ``meshPhi_0`` and ``Vc0``. They describe the previous step's mesh motion (swept
volumes of the old mesh, the cell volumes one step ago); the new mesh has no previous step, and written for the
retained cells only they would contradict the window. OpenFOAM rebuilds them at the first ``mesh.move()`` (the first
step sees the cell volume of the new mesh as the old one, i.e. an Euler start of the geometric-conservation term).
Measured on B03 (open item 14, PHASE7_VALIDATION): restarting without them changes the next ten steps by < 0.002 m/s2.

Compressible and VoF cases: the flux must satisfy the mass balance ``d rho / dt + div(rho U) = 0`` of the window, not
``div U = 0``; that reconstruction is not built. ``transfer_fluxes`` returns a report with ``refusal`` set to
``FLUX_COMPRESSIBLE_NOT_BUILT`` (or ``FLUX_VOF_NOT_BUILT``) and writes nothing, so the event keeps today's behaviour
(the solver rebuilds ``Uf`` and projects).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from scipy import sparse
from scipy.sparse.csgraph import connected_components
from scipy.sparse.linalg import cg, spsolve
from scipy.spatial import cKDTree

from foamflow.services.dynamic_mesh.remesh import assemble as asm
from foamflow.services.dynamic_mesh.remesh import transfer as trf
from foamflow.services.dynamic_mesh.remesh.contracts import CellMap, PolyMeshTopology

REFUSAL_COMPRESSIBLE = 'FLUX_COMPRESSIBLE_NOT_BUILT'
REFUSAL_VOF = 'FLUX_VOF_NOT_BUILT'
REFUSAL_NO_UF = 'FLUX_NO_UF_IN_OLD_TIME'

# acceptance: largest window-cell flux imbalance after the projection, relative to the largest face flux
DIV_TOL = 1e-8
# largest net window flux (relative to the largest face flux) that is moved onto the window side of the interface
NET_TOL = 0.05

_UF_RE = re.compile(r'^Uf((?:_0)*)$')
OMITTED = (('meshPhi', 'swept volumes of the previous step on the old mesh; undefined on the new window'),
           ('meshPhi_0', 'as meshPhi, one step earlier'),
           ('Vc0', 'cell volumes one step ago; the new mesh has none (OpenFOAM starts the GCL term from V)'))


@dataclass
class FluxReport:
    enabled: bool = True
    refusal: Optional[str] = None
    refusal_detail: str = ''
    levels: list = field(default_factory=list)           # suffixes written, e.g. ['', '_0']
    written: list = field(default_factory=list)          # files written
    omitted: list = field(default_factory=lambda: list(OMITTED))
    window_cells: int = 0
    window_parts: int = 0
    adjustable_faces: int = 0
    interface_faces_region: int = 0
    interface_faces_retained: int = 0
    interface_retained_from_continuity: int = 0          # retained-side faces whose flux came from cell continuity
    interface_retained_unknown: int = 0                  # neither known: flux from Sf . U of the cell
    interface_coverage_min: float = 1.0                  # smallest covered fraction of a region-side face
    net_boundary_flux: dict = field(default_factory=dict)       # level -> relative net boundary flux of the window
    div_before: dict = field(default_factory=dict)       # level -> max |div| / max |phi| in the window before
    interface_net_correction: dict = field(default_factory=dict)   # level -> net window flux moved to the interface, relative
    div_after: dict = field(default_factory=dict)        # level -> the same after the projection
    correction_rel: dict = field(default_factory=dict)   # level -> |dphi|_2 / |phi|_2 on the adjustable faces
    solver_iterations: int = 0
    warnings: list = field(default_factory=list)

    @property
    def active(self) -> bool:
        return self.enabled and self.refusal is None and bool(self.levels)


class FluxTransferError(ValueError):
    """The flux transfer could not be made consistent (not a silent fallback)."""


# ==========================================================================
# Pure pieces (no files)
# ==========================================================================

def _face_conductance(mesh: PolyMeshTopology, g) -> np.ndarray:
    """g_f = |Sf|^2 / (Sf . d) on the internal faces: the face coefficient of the solver's Laplacian (rAU = 1)."""
    nI = mesh.nInternalFaces
    own, nei = np.asarray(mesh.owner[:nI]), np.asarray(mesh.neighbour)
    d = g.C[nei] - g.C[own]
    sd = np.einsum('ij,ij->i', g.Sf[:nI], d)
    mag2 = np.einsum('ij,ij->i', g.Sf[:nI], g.Sf[:nI])
    sd = np.where(np.abs(sd) > 1e-300, sd, 1e-300)
    return np.abs(mag2 / sd)


def divergence(mesh: PolyMeshTopology, phi: np.ndarray) -> np.ndarray:
    """Cell sums of outward flux over ALL faces (internal and boundary)."""
    nC = mesh.nCells
    own = np.asarray(mesh.owner)
    nei = np.asarray(mesh.neighbour)
    div = np.bincount(own, phi, nC)
    div = div - np.bincount(nei, phi[:nei.size], nC)
    return div


def project_window(mesh: PolyMeshTopology, g, phi: np.ndarray, window_cells: np.ndarray,
                   adjustable: np.ndarray, *, tol: float = 1e-13) -> tuple:
    """Make ``phi`` divergence free on ``window_cells`` by adjusting only the ``adjustable`` internal faces.

    ``adjustable`` is a boolean mask over the internal faces; every other face of a window cell keeps its flux.
    Returns ``(phi_new, info)``; ``info['net']`` is the net outward flux of each connected window part through its
    fixed faces (relative to the part's absolute flux), removed uniformly over the part's cells before the solve.
    """
    nC, nI = mesh.nCells, mesh.nInternalFaces
    own, nei = np.asarray(mesh.owner[:nI]), np.asarray(mesh.neighbour)
    inwin = np.zeros(nC, dtype=bool)
    inwin[window_cells] = True
    adj = np.asarray(adjustable, dtype=bool) & inwin[own] & inwin[nei]
    cidx = -np.ones(nC, dtype=np.int64)
    cidx[window_cells] = np.arange(window_cells.size)
    nw = window_cells.size
    div = divergence(mesh, phi)[window_cells]
    scale = max(float(np.abs(phi).max()), 1e-300)
    info = {'div_before': float(np.abs(div).max() / scale) if nw else 0.0, 'parts': 0, 'net': 0.0,
            'iterations': 0, 'adjustable': int(adj.sum())}
    out = phi.copy()
    if nw == 0 or not adj.any():
        info['div_after'] = info['div_before']
        return out, info
    gf = _face_conductance(mesh, g)[adj]
    a, b = cidx[own[adj]], cidx[nei[adj]]
    L = sparse.coo_matrix((np.concatenate([gf, gf, -gf, -gf]),
                           (np.concatenate([a, b, a, b]), np.concatenate([a, b, b, a]))),
                          shape=(nw, nw)).tocsr()
    nparts, labels = connected_components(sparse.coo_matrix((np.ones(a.size), (a, b)), shape=(nw, nw)),
                                          directed=False)
    rhs = -div.astype(float)
    net_worst = 0.0
    for part in range(nparts):
        sel = np.nonzero(labels == part)[0]
        ref = max(float(np.abs(div[sel]).sum()), 1e-300)
        net = float(rhs[sel].sum())
        # the rhs of a singular Neumann problem must sum to zero: the net boundary flux of the part goes out uniformly
        rhs[sel] -= net / sel.size
        net_worst = max(net_worst, abs(net) / ref)
    lam = np.zeros(nw)
    its = 0
    for part in range(nparts):
        sel = np.nonzero(labels == part)[0]
        if sel.size == 1:
            continue
        Lp = L[sel][:, sel].tocsc()
        r = rhs[sel]
        # pin one cell: L + e0 e0^T has the same solution for a consistent right-hand side with lambda_0 = 0
        pin = sparse.csc_matrix(([float(Lp.diagonal().max())], ([0], [0])), shape=Lp.shape)
        if sel.size <= 4000:
            x = spsolve((Lp + pin).tocsc(), r)
            its += 1
        else:
            d = 1.0 / np.maximum(Lp.diagonal(), 1e-300)
            M = sparse.diags(d)
            count = [0]

            def cb(_):
                count[0] += 1
            x, code = cg(Lp + pin, r, rtol=tol, atol=0.0, maxiter=20 * sel.size, M=M, callback=cb) \
                if _cg_has_rtol() else cg(Lp + pin, r, tol=tol, maxiter=20 * sel.size, M=M, callback=cb)
            if code != 0:
                raise FluxTransferError(f'window projection did not converge (cg code {code})')
            its += count[0]
        lam[sel] = x
    ids = np.nonzero(adj)[0]
    out[ids] = phi[ids] + gf * (lam[a] - lam[b])
    div2 = divergence(mesh, out)[window_cells]
    info.update(parts=int(nparts), net=float(net_worst), iterations=its,
                div_after=float(np.abs(div2).max() / scale),
                correction=float(np.linalg.norm(out[ids] - phi[ids]) / max(np.linalg.norm(phi[ids]), 1e-300)))
    return out, info


def _cg_has_rtol() -> bool:
    import inspect
    return 'rtol' in inspect.signature(cg).parameters


def face_overlaps(surf_a: PolyMeshTopology, surf_b: PolyMeshTopology, *, search_factor: float = 0.5,
                  max_turn_deg: float = 60.0, chunk: int = 200000) -> sparse.csr_matrix:
    """Overlap areas between the faces of two facing surfaces: a (nA, nB) sparse matrix.

    Same exact convex clipping as ``assemble.coverage`` (each B triangle is projected along A's normal onto A's plane
    and clipped against the A triangle), but the pieces are kept per face pair instead of summed per A triangle.
    """
    TA, fa = asm._triangulate(surf_a)
    TB, fb = asm._triangulate(surf_b)
    nA, nB = len(surf_a.faces), len(surf_b.faces)
    if len(TA) == 0 or len(TB) == 0:
        return sparse.csr_matrix((nA, nB))
    na_, aA = asm._tri_normals(TA)
    nb_, aB = asm._tri_normals(TB)
    hA = asm._local_size(TA, aA)
    cos_min = float(np.cos(np.radians(max_turn_deg)))
    cA, cB = TA.mean(axis=1), TB.mean(axis=1)
    rA = np.linalg.norm(TA - cA[:, None, :], axis=2).max(axis=1)
    rB = np.linalg.norm(TB - cB[:, None, :], axis=2).max(axis=1)
    sA = search_factor * hA
    tree = cKDTree(cB)
    lists = tree.query_ball_point(cA, rA + rB.max() + sA, return_sorted=False)
    counts = np.fromiter((len(x) for x in lists), dtype=np.int64, count=len(lists))
    if counts.sum() == 0:
        return sparse.csr_matrix((nA, nB))
    ia = np.repeat(np.arange(len(TA)), counts)
    ib = np.concatenate([np.asarray(x, dtype=np.int64) for x in lists if len(x)])
    rows, cols, vals = [], [], []
    for s in range(0, ia.size, chunk):
        a_i, b_i = ia[s:s + chunk], ib[s:s + chunk]
        facing = np.einsum('ij,ij->i', na_[a_i], nb_[b_i]) <= -cos_min
        a_i, b_i = a_i[facing], b_i[facing]
        if a_i.size == 0:
            continue
        A0 = TA[a_i, 0]
        e1 = TA[a_i, 1] - A0
        e1 = e1 / np.linalg.norm(e1, axis=1)[:, None]
        n = na_[a_i]
        e2 = np.cross(n, e1)

        def local(X):
            d = X - A0[:, None, :]
            return (np.einsum('ikj,ij->ik', d, e1), np.einsum('ikj,ij->ik', d, e2), np.einsum('ikj,ij->ik', d, n))

        ua, va, _ = local(TA[a_i])
        ub, vb, wb = local(TB[b_i])
        area_b = 0.5 * ((ub[:, 1] - ub[:, 0]) * (vb[:, 2] - vb[:, 0]) - (ub[:, 2] - ub[:, 0]) * (vb[:, 1] - vb[:, 0]))
        flipb = area_b < 0
        perm = np.where(flipb[:, None], np.array([0, 2, 1]), np.array([0, 1, 2]))
        rr = np.arange(a_i.size)[:, None]
        ub, vb, wb = ub[rr, perm], vb[rr, perm], wb[rr, perm]
        K = 8
        poly = np.zeros((a_i.size, K, 2))
        poly[:, :3, 0], poly[:, :3, 1] = ua, va
        cnt = np.full(a_i.size, 3, dtype=np.int64)
        for k in range(3):
            k2 = (k + 1) % 3
            ea = np.stack([ub[:, k], vb[:, k]], axis=1)
            eb = np.stack([ub[:, k2], vb[:, k2]], axis=1)
            poly, cnt = asm._clip_halfplane(poly, cnt, ea, eb)
        area = asm._poly_area(poly, cnt)
        good = area > 1e-13 * aA[a_i]
        if not good.any():
            continue
        # keep the pieces whose normal offset is within the search distance, as coverage() does
        q0 = np.stack([ub[:, 0], vb[:, 0]], axis=1)
        d1 = np.stack([ub[:, 1] - ub[:, 0], vb[:, 1] - vb[:, 0]], axis=1)
        d2 = np.stack([ub[:, 2] - ub[:, 0], vb[:, 2] - vb[:, 0]], axis=1)
        det = d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0]
        det = np.where(np.abs(det) > 0, det, 1.0)
        p = poly - q0[:, None, :]
        l1 = (p[..., 0] * d2[:, None, 1] - p[..., 1] * d2[:, None, 0]) / det[:, None]
        l2 = (d1[:, None, 0] * p[..., 1] - d1[:, None, 1] * p[..., 0]) / det[:, None]
        w = wb[:, 0:1] + l1 * (wb[:, 1:2] - wb[:, 0:1]) + l2 * (wb[:, 2:3] - wb[:, 0:1])
        valid = np.arange(K)[None, :] < cnt[:, None]
        wmax = np.where(valid, w, -np.inf).max(axis=1)
        wmin = np.where(valid, w, np.inf).min(axis=1)
        near = good & (np.maximum(np.abs(wmax), np.abs(wmin)) <= sA[a_i])
        if not near.any():
            continue
        rows.append(fa[a_i[near]])
        cols.append(fb[b_i[near]])
        vals.append(area[near])
    if not rows:
        return sparse.csr_matrix((nA, nB))
    return sparse.coo_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))),
                             shape=(nA, nB)).tocsr()


def region_side_flux(overlap: sparse.csr_matrix, retained_flux: np.ndarray, retained_area: np.ndarray,
                     region_area: np.ndarray) -> tuple:
    """Outward flux of the region-side interface faces from the retained side.

    ``retained_flux[f]`` is the flux OUT of the retained cell through its interface face f (towards the window);
    the volume flux density into the window is ``q_f = retained_flux[f] / retained_area[f]``. A region face g that
    overlaps faces f with areas ``O[g, f]`` receives ``sum_f O[g, f] q_f`` over the covered part; the uncovered part
    is given the covered mean density. The window-outward flux of g is minus that. Returns ``(flux, coverage)``.
    """
    q = retained_flux / np.where(retained_area > 0, retained_area, 1.0)
    cov = np.asarray(overlap.sum(axis=1)).ravel()
    inflow = overlap @ q
    mean_q = np.where(cov > 0, inflow / np.where(cov > 0, cov, 1.0), 0.0)
    return -mean_q * region_area, np.where(region_area > 0, cov / region_area, 0.0)


# ==========================================================================
# Files
# ==========================================================================

def _levels_in(time_dir: str) -> list:
    out = []
    for n in sorted(os.listdir(time_dir)):
        m = _UF_RE.match(n)
        if m and os.path.isfile(os.path.join(time_dir, n)):
            out.append(m.group(1))
    return out


def _case_family(case_dir: str) -> str:
    """'incompressible' | 'compressible' | 'vof' from system/controlDict ``solver`` (and the fields present)."""
    path = os.path.join(case_dir, 'system', 'controlDict')
    try:
        with open(path, 'r', encoding='latin-1') as fh:
            text = fh.read()
    except OSError:
        return 'incompressible'
    m = re.search(r'(?m)^\s*solver\s+(\w+)\s*;', text)
    s = m.group(1) if m else ''
    if 'VoF' in s or 'multiphase' in s.lower() or 'driftFlux' in s:
        return 'vof'
    if s in ('fluid', 'shockFluid', 'multicomponentFluid', 'isothermalFluid', 'compressibleMultiphaseVoF') \
            or 'ompressible' in s and 'incompressible' not in s:
        return 'compressible'
    return 'incompressible'


def _patch_array(ff: trf.FieldFile, patch, ncomp: int) -> Optional[np.ndarray]:
    ents = dict(ff.patches.get(patch.name, []))
    v = ents.get('value')
    if v is None:
        return None
    kind, arr = trf.parse_value(v, ncomp)
    if kind == 'uniform':
        return np.tile(arr, (patch.nFaces, 1))
    if arr.shape[0] != patch.nFaces:
        return None
    return arr


def _old_face_vectors(ff: trf.FieldFile, mesh: PolyMeshTopology) -> tuple:
    """(nFaces, 3) face vectors of the old ``Uf`` and a boolean mask of the faces that have a stored value."""
    out = np.zeros((mesh.nFaces, 3))
    have = np.zeros(mesh.nFaces, dtype=bool)
    nI = mesh.nInternalFaces
    if ff.values is not None and ff.values.shape[0] == nI:
        out[:nI] = ff.values
        have[:nI] = True
    elif ff.uniform is not None:
        out[:nI] = ff.uniform
        have[:nI] = True
    for p in mesh.patches:
        if p.nFaces == 0 or p.type in ('empty', 'nonConformalCyclic', 'nonConformalError'):
            continue
        arr = _patch_array(ff, p, 3)
        if arr is not None:
            out[p.startFace:p.startFace + p.nFaces] = arr
            have[p.startFace:p.startFace + p.nFaces] = True
    return out, have


def _vol_values(time_dir: str, name: str, n: int) -> Optional[np.ndarray]:
    path = os.path.join(time_dir, name)
    if not os.path.isfile(path):
        return None
    ff = trf.read_field_file(path)
    if ff.values is not None:
        return ff.values
    if ff.uniform is not None:
        return np.tile(ff.uniform, (n, 1))
    return None


def _patch_entries_vector(old_ff: trf.FieldFile, mesh: PolyMeshTopology, vec: np.ndarray, fallback_names: dict):
    """Boundary entries of the new ``Uf`` file: the old patch entry by name with its ``value`` list replaced."""
    out = {}
    for p in mesh.patches:
        ents = old_ff.patches.get(fallback_names.get(p.name, p.name))
        vals = vec[p.startFace:p.startFace + p.nFaces]
        if p.type == 'empty':
            out[p.name] = [('type', 'empty')]
            continue
        if ents is None and p.type == 'nonConformalCyclic':
            # a new couple patch: the zero-length value transfer_case writes on every surface field, which the
            # steps hook turns into 'uniform 0' (the solver sizes it on read)
            out[p.name] = [('type', p.type), ('value', trf.format_value(np.zeros((0, 3)), 'vector'))]
            continue
        if ents is None:
            out[p.name] = trf._default_patch_entries(p.type, 'surface', 3, vals if p.nFaces else None, 'vector')
            continue
        if p.type in ('nonConformalCyclic', 'nonConformalError'):
            out[p.name] = list(ents)
            continue
        keep = [(k, v) for k, v in (ents or [('type', 'calculated')]) if k not in ('value',)]
        if not any(k == 'type' for k, _ in keep):
            keep.insert(0, ('type', 'calculated'))
        keep.append(('value', trf.format_value(vals, 'vector')))
        out[p.name] = keep
    return out


def _patch_entries_scalar(ff: trf.FieldFile, mesh: PolyMeshTopology, flux: np.ndarray):
    out = {}
    for p in mesh.patches:
        ents = ff.patches.get(p.name)
        if p.type == 'empty' or ents is None:
            out[p.name] = ents if ents is not None else [('type', 'empty' if p.type == 'empty' else 'calculated')]
            continue
        if p.nFaces == 0:
            out[p.name] = ents
            continue
        vals = flux[p.startFace:p.startFace + p.nFaces]
        new = []
        for k, v in ents:
            if k == 'value' and v.strip().startswith('nonuniform'):
                v = trf.format_value(vals[:, None], 'scalar')
            new.append((k, v))
        out[p.name] = new
    return out


# ==========================================================================
# The transfer
# ==========================================================================

def transfer_fluxes(src_case: str, cand_dir: str, time_name: str, old: PolyMeshTopology, new: PolyMeshTopology,
                    cmap: CellMap, *, velocity_field: str = 'U', rel_tol: float = 1e-9, family: Optional[str] = None,
                    interface_pairs=asm.INTERFACE_PAIRS, live_case: Optional[str] = None) -> FluxReport:
    """Write ``Uf`` (all time levels present) and ``phi`` for the new mesh into ``cand_dir/time_name``.

    ``src_case`` is the case directory ``transfer_case`` read (the live case, or the sanitised copy for a mesh with
    non-conformal couples); ``cand_dir`` already holds the transferred fields (``U``, ``U_0``, ``phi``, ...).
    """
    rep = FluxReport()
    fam = family or _case_family(live_case or src_case)
    if fam == 'compressible':
        rep.refusal, rep.refusal_detail = REFUSAL_COMPRESSIBLE, (
            'compressible flux reconstruction (consistent with the mass balance, not divergence free) is not built; '
            'the solver rebuilds Uf and projects')
        return rep
    if fam == 'vof':
        rep.refusal, rep.refusal_detail = REFUSAL_VOF, (
            'VoF flux reconstruction (phase-consistent, not divergence free) is not built; '
            'the solver rebuilds Uf and projects')
        return rep
    src = os.path.join(src_case, time_name)
    dst = os.path.join(cand_dir, time_name)
    levels = _levels_in(src)
    if not levels:
        rep.refusal, rep.refusal_detail = REFUSAL_NO_UF, 'the old time directory has no Uf (static mesh): nothing to carry'
        return rep

    go, gn = trf._geometry(old), trf._geometry(new)
    tol = rel_tol * max(go.scale, gn.scale)
    okeys, nkeys = trf._face_keys(old, tol), trf._face_keys(new, tol)
    omap = {}
    for i, k in enumerate(okeys):
        omap.setdefault(k, i)
    face_old = np.array([omap.get(k, -1) for k in nkeys], dtype=np.int64)
    nI = new.nInternalFaces
    own, nei = np.asarray(new.owner), np.asarray(new.neighbour)
    window = np.unique(np.asarray(cmap.replaced_new, dtype=np.int64))
    inwin = np.zeros(new.nCells, dtype=bool)
    inwin[window] = True
    rep.window_cells = int(window.size)

    # classification of the new faces ------------------------------------------------------------------------
    matched = face_old >= 0
    internal_win = np.zeros(new.nFaces, dtype=bool)
    internal_win[:nI] = inwin[own[:nI]] & inwin[nei]
    adjustable = internal_win[:nI] & ~matched[:nI]
    rep.adjustable_faces = int(adjustable.sum())
    patch_of = -np.ones(new.nFaces, dtype=np.int64)
    for k, p in enumerate(new.patches):
        patch_of[p.startFace:p.startFace + p.nFaces] = k
    names = [p.name for p in new.patches]
    ret_names = [a for a, _ in interface_pairs if a in names]
    reg_names = [b for _, b in interface_pairs if b in names]

    # per-level data ---------------------------------------------------------------------------------------------
    wrote_phi = False
    for suf in levels:
        uf_path = os.path.join(src, 'Uf' + suf)
        ff_old = trf.read_field_file(uf_path)
        vold, have = _old_face_vectors(ff_old, old)
        U = _vol_values(dst, velocity_field + suf, new.nCells)
        if U is None:
            rep.warnings.append(f'Uf{suf}: no transferred {velocity_field}{suf}; level skipped')
            continue
        Uf, phi, lvl = _build_level(old, new, go, gn, face_old, vold, have, U, window, inwin, adjustable,
                                    names, ret_names, reg_names, interface_pairs, rep, dst, velocity_field, suf)
        rep.div_before[suf or '0'] = lvl['div_before']
        rep.div_after[suf or '0'] = lvl['div_after']
        if not lvl['div_after'] <= DIV_TOL:
            raise FluxTransferError(f"continuity not restored on the window (level '{suf or '0'}': "
                                    f"{lvl['div_after']:.3g} > {DIV_TOL:g}; net boundary flux {lvl['net']:.3g}, "
                                    f"{rep.interface_retained_from_continuity} retained interface faces from continuity, "
                                    f"{rep.interface_retained_unknown} unknown, region coverage min "
                                    f"{rep.interface_coverage_min:.6g}, {lvl['parts']} window parts)")
        rep.net_boundary_flux[suf or '0'] = lvl['net']
        rep.correction_rel[suf or '0'] = lvl['correction']
        rep.solver_iterations += lvl['iterations']
        rep.window_parts = max(rep.window_parts, lvl['parts'])
        # Uf file
        out_ff = trf.FieldFile(name='Uf' + suf, header=ff_old.header, cls=ff_old.cls, entries=ff_old.entries,
                               dimensions=ff_old.dimensions)
        out_ff.patches = _patch_entries_vector(ff_old, new, Uf, {})
        with open(os.path.join(dst, 'Uf' + suf), 'w', newline='\n') as fh:
            fh.write(trf.render_field_file(out_ff, ('nonuniform', Uf[:nI])))
        rep.written.append('Uf' + suf)
        rep.levels.append(suf)
        if suf == '' and os.path.isfile(os.path.join(dst, 'phi')):
            pf = trf.read_field_file(os.path.join(dst, 'phi'))
            pf.patches = _patch_entries_scalar(pf, new, phi)
            with open(os.path.join(dst, 'phi'), 'w', newline='\n') as fh:
                fh.write(trf.render_field_file(pf, ('nonuniform', phi[:nI, None])))
            rep.written.append('phi')
            wrote_phi = True
    if not wrote_phi and '' in rep.levels:
        rep.warnings.append('no phi file in the candidate: Uf written alone')
    return rep


def _build_level(old, new, go, gn, face_old, vold, have, U, window, inwin, adjustable, names, ret_names, reg_names,
                 interface_pairs, rep, dst, velocity_field, suf):
    nI = new.nInternalFaces
    own, nei = np.asarray(new.owner), np.asarray(new.neighbour)
    nF = new.nFaces
    Sf = gn.Sf
    magSf = np.linalg.norm(Sf, axis=1)
    nrm = Sf / np.where(magSf > 0, magSf, 1.0)[:, None]
    matched = face_old >= 0
    # vector at the face: linear interpolation of the transferred U (boundary faces: the owner cell value)
    Ufv = np.zeros((nF, 3))
    a = np.einsum('ij,ij->i', Sf[:nI], gn.C[nei[:nI]] - gn.Cf[:nI])
    b = np.einsum('ij,ij->i', Sf[:nI], gn.Cf[:nI] - gn.C[own[:nI]])
    w = np.where((a + b) != 0, a / np.where((a + b) != 0, a + b, 1.0), 0.5)
    Ufv[:nI] = w[:, None] * U[own[:nI]] + (1 - w)[:, None] * U[nei[:nI]]
    Ufv[nI:] = U[own[nI:]]
    # boundary patch values of the transferred velocity (moving walls, inlets) override the cell value
    uff = trf.read_field_file(os.path.join(dst, velocity_field + suf)) if os.path.isfile(
        os.path.join(dst, velocity_field + suf)) else None
    if uff is not None:
        for p in new.patches:
            if p.nFaces and p.type not in ('empty', 'nonConformalCyclic', 'nonConformalError') \
                    and p.name not in reg_names and p.name not in ret_names:
                arr = _patch_array(uff, p, 3)
                if arr is not None:
                    Ufv[p.startFace:p.startFace + p.nFaces] = arr
    phi = np.einsum('ij,ij->i', Ufv, Sf)
    for p in new.patches:
        if p.type == 'empty':
            phi[p.startFace:p.startFace + p.nFaces] = 0.0
            Ufv[p.startFace:p.startFace + p.nFaces] = 0.0
    # retained faces: the old vector exactly, flux through the new Sf
    ok = matched & have[np.where(matched, face_old, 0)]
    Ufv[ok] = vold[face_old[ok]]
    phi[ok] = np.einsum('ij,ij->i', Ufv[ok], Sf[ok])
    # A retained interface patch that the old mesh had stitched carries its flux in the runtime-sized list of the couple
    # patch (not in polyMesh, and replaced by 'uniform 0' in the source), so its own stored value is not the coupled
    # flux: those faces take the closure of their retained cell instead (the old solution closed it, couple included).
    stitched = stitched_patch_names(old)
    for rn in ret_names:
        if rn in stitched and rn in names:
            pr = new.patch(rn)
            ok[pr.startFace:pr.startFace + pr.nFaces] = False
    known = ok.copy()
    # interface flux: retained side (fixed), region side from the overlap
    if ret_names and reg_names:
        fg = _interface(old, new, go, gn, face_old, known, phi, Sf, magSf, own, names, interface_pairs, rep, suf)
        # The old retained cells next to the interface were deforming with the mesh motion, so their closure (absolute
        # flux) is off by their dV/dt and the window boundary does not sum to zero. That net is put back where it
        # arises, on the window side of the interface, area weighted; it is reported and capped (NET_TOL).
        if fg.size:
            scale = max(float(np.abs(phi).max()), 1e-300)
            worst = correct_part_nets(new, window, adjustable, phi, fg, magSf)
            rep.interface_net_correction[suf or '0'] = worst / scale
            if abs(worst) / scale > NET_TOL:
                raise FluxTransferError(f'the retained interface flux leaves a net {worst / scale:.3g} (relative to the '
                                        f'largest flux) in a window part: more than {NET_TOL:g}, not corrected')
    # projection on the window (the interface faces and everything not adjustable stay)
    out, info = project_window(new, gn, phi, window, adjustable)
    phi = out
    # Uf on every face that is not a retained copy: interpolation with the normal component set by phi
    fix = ~ok
    vn = np.einsum('ij,ij->i', Ufv, nrm)
    target = np.where(magSf > 0, phi / np.where(magSf > 0, magSf, 1.0), 0.0)
    Ufv[fix] = Ufv[fix] + nrm[fix] * (target[fix] - vn[fix])[:, None]
    for p in new.patches:
        if p.type == 'empty':
            Ufv[p.startFace:p.startFace + p.nFaces] = 0.0
    return Ufv, phi, {'div_before': info['div_before'], 'div_after': info['div_after'], 'net': info['net'],
                      'correction': info.get('correction', 0.0), 'iterations': info['iterations'],
                      'parts': info['parts']}


def _interface(old, new, go, gn, face_old, known, phi, Sf, magSf, own, names, pairs, rep, suf):
    """Fix the fluxes of the interface patches in ``phi`` (in place): retained side, then the window side."""
    nei = np.asarray(new.neighbour)
    nC = new.nCells
    region_faces = []
    for ret_name, reg_name in pairs:
        if ret_name not in names or reg_name not in names:
            continue
        pr, pg = new.patch(ret_name), new.patch(reg_name)
        if pr.nFaces == 0 or pg.nFaces == 0:
            continue
        fr = np.arange(pr.startFace, pr.startFace + pr.nFaces)
        fg = np.arange(pg.startFace, pg.startFace + pg.nFaces)
        # retained side faces without a stored old flux: continuity of the retained cell
        miss = fr[~known[fr]]
        if miss.size:
            div = np.zeros(nC)
            # outward flux of the cell through all faces we do know (the interface faces we miss excluded)
            sel = np.ones(new.nFaces, dtype=bool)
            sel[miss] = False
            f_all = np.nonzero(sel & known)[0]
            np.add.at(div, own[f_all], phi[f_all])
            fi = f_all[f_all < new.nInternalFaces]
            np.add.at(div, nei[fi], -phi[fi])
            cells = own[miss]
            # a cell with several missing interface faces shares the closing flux by area
            area_cell = np.bincount(own[miss], magSf[miss], minlength=nC)
            # cells with an unknown face other than the interface ones cannot be closed
            other_unknown = np.zeros(nC, dtype=bool)
            unk = np.nonzero(~known)[0]
            unk = unk[~np.isin(unk, miss)]
            unk = unk[[new.patches[patch_idx(new, f)].type not in ('empty',) for f in unk]] if unk.size else unk
            np.add.at(other_unknown, own[unk], True)
            fu = unk[unk < new.nInternalFaces]
            np.add.at(other_unknown, nei[fu], True)
            for f in miss:
                c = own[f]
                if other_unknown[c] or area_cell[c] <= 0:
                    # fall back to the cell velocity (already in phi) and say so
                    rep.interface_retained_unknown += 1
                    continue
                phi[f] = -div[c] * magSf[f] / area_cell[c]
                rep.interface_retained_from_continuity += 1
            known[miss] = True
        rep.interface_faces_retained += int(pr.nFaces)
        sa = asm.patch_surface(new, ret_name)
        sb = asm.patch_surface(new, reg_name)
        # A = region side, B = retained side: O[g, f]
        O = face_overlaps(sb, sa)
        flux, cov = region_side_flux(O, phi[fr], magSf[fr], magSf[fg])
        phi[fg] = flux
        known[fg] = True
        region_faces.append(fg)
        rep.interface_faces_region += int(pg.nFaces)
        rep.interface_coverage_min = min(rep.interface_coverage_min, float(cov.min())) if cov.size else 1.0
    return np.concatenate(region_faces) if region_faces else np.zeros(0, dtype=np.int64)


def correct_part_nets(mesh: PolyMeshTopology, window: np.ndarray, adjustable: np.ndarray, phi: np.ndarray,
                      region_faces: np.ndarray, magSf: np.ndarray) -> float:
    """Make the net boundary flux of every connected part of the window zero by moving it onto that part's own
    interface faces (``region_faces``, area weighted; ``phi`` is changed in place). Returns the largest |net| moved.
    A part without an interface face is left alone (the projection then smears its net uniformly)."""
    own, nei = np.asarray(mesh.owner), np.asarray(mesh.neighbour)
    nw = window.size
    cidx = -np.ones(mesh.nCells, dtype=np.int64)
    cidx[window] = np.arange(nw)
    a, b = cidx[own[:nei.size][adjustable]], cidx[nei[adjustable]]
    nparts, labels = connected_components(sparse.coo_matrix((np.ones(a.size), (a, b)), shape=(nw, nw)), directed=False)
    div = divergence(mesh, phi)[window]
    net = np.bincount(labels, div, nparts)
    lf = labels[cidx[own[region_faces]]]
    area = np.bincount(lf, magSf[region_faces], nparts)
    ok = area > 0
    worst = float(np.abs(net[ok]).max()) if ok.any() else 0.0
    phi[region_faces] -= (net[lf] * magSf[region_faces] / np.where(area[lf] > 0, area[lf], 1.0)) * ok[lf]
    return worst


def stitched_patch_names(mesh: PolyMeshTopology) -> set:
    """Names of the patches a ``nonConformalCouple<i>_on_<patch>`` of ``mesh`` stitches (their face values are not the coupled flux)."""
    return {p.name.split('_on_', 1)[1] for p in mesh.patches if p.type == 'nonConformalCyclic' and '_on_' in p.name}


def patch_idx(mesh: PolyMeshTopology, face: int) -> int:
    for k, p in enumerate(mesh.patches):
        if p.startFace <= face < p.startFace + p.nFaces:
            return k
    return -1


def summary(rep: Optional[FluxReport]) -> dict:
    """The facts of one event's flux transfer for the event log (``{}`` when the transfer was off)."""
    if rep is None:
        return {}
    out = {'refusal': rep.refusal, 'levels': list(rep.levels), 'window_cells': rep.window_cells}
    if rep.active:
        out.update(div_before=dict(rep.div_before), div_after=dict(rep.div_after),
                   net_boundary_flux=dict(rep.net_boundary_flux), correction_rel=dict(rep.correction_rel),
                   interface_retained_unknown=rep.interface_retained_unknown,
                   interface_retained_from_continuity=rep.interface_retained_from_continuity,
                   interface_coverage_min=rep.interface_coverage_min,
                   interface_net_correction=dict(rep.interface_net_correction))
    if rep.refusal:
        out['refusal_detail'] = rep.refusal_detail
    return out
