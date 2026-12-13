"""Zone ownership for rebuilt body layers (WP2.1 / WP2.2): see planning/remesh_p0/ZONE_OWNERSHIP.md.

Qt-free and CoreDB-free. With ``rebuild_body_layers`` on, an event releases the protected cells of the bodies into
the rebuilt window, so the physical body surface is a wall of the region boundary, the backend adds the prism layers on
it, and the protected zone is regenerated from the rebuilt mesh afterwards. This module holds the pure parts:

* ``LayerSpec``: first-layer thickness, expansion ratio, count (and the measured / overridden forms);
* ``measure_layers``: the spec of the layers a mesh carries on each body patch (the "case's layer spec");
* ``layer_report``: per-event layer coverage and first-cell thickness continuity of a mesh;
* ``release_plan``: which protected cells the window takes, and the body-surface sizes for the rebuild;
* ``regenerate_zones``: protected cells / points and buffer of the rebuilt region.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Optional

import numpy as np

from foamflow.services.dynamic_mesh.remesh import zones as zn
from foamflow.services.dynamic_mesh.remesh.contracts import PolyMeshTopology, ZoneParameters

MIN_THICKNESS_FRACTION = 0.1          # snappy minThickness / firstLayerThickness (the ratio of the validation recipe)
COVERAGE_MIN = 0.9                    # a rebuilt event is rejected below this share of the body wall carrying layers
FIRST_CELL_TOL = 0.10                 # ... or when the median first-cell thickness is further than this from the spec


@dataclass
class LayerSpec:
    n: int
    first: float                      # thickness of the layer next to the wall, metres
    expansion: float = 1.0
    min_thickness: float = 0.0

    def __post_init__(self):
        if self.min_thickness <= 0.0:
            self.min_thickness = MIN_THICKNESS_FRACTION * self.first

    @property
    def total(self) -> float:
        e = self.expansion
        return self.first * (self.n if abs(e - 1.0) < 1e-12 else (e ** self.n - 1.0) / (e - 1.0))

    @property
    def last(self) -> float:
        return self.first * self.expansion ** (self.n - 1)

    def offsets(self) -> np.ndarray:
        """Distance of each layer interface from the wall, 0 .. total (n + 1 values)."""
        t = self.first * self.expansion ** np.arange(self.n)
        return np.concatenate([[0.0], np.cumsum(t)])

    def as_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> 'LayerSpec':
        return cls(int(d['n']), float(d['first']), float(d.get('expansion', 1.0)), float(d.get('min_thickness', 0.0)))


def solve_expansion(n: int, first: float, total: float) -> float:
    """Expansion ratio r with first * (r^n - 1) / (r - 1) = total (1 for n <= 1 or a uniform stack)."""
    if n <= 1 or total <= first * n * (1.0 + 1e-9):
        return 1.0
    lo, hi = 1.0, 4.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if first * (mid ** n - 1.0) / (mid - 1.0) > total:
            hi = mid
        else:
            lo = mid
    return 0.5 * (lo + hi)


def _patch_faces(mesh: PolyMeshTopology, name: str) -> np.ndarray:
    for p in mesh.patches:
        if p.name == name and p.nFaces:
            return np.arange(p.startFace, p.startFace + p.nFaces, dtype=np.int64)
    return np.zeros(0, dtype=np.int64)


def _stack_columns(G, faces, params: ZoneParameters, layer_membership=None):
    """(stack cell mask, active wall faces): the cells of the layer stacks on ``faces`` and the faces that carry one."""
    own = G.own[faces]
    h = G.cellVolumes[own] / np.maximum(G.magSf[faces], 1e-300)
    aspect = G.face_length(faces, own) / np.maximum(h, 1e-300)
    active = faces[aspect >= params.layer_aspect_min]
    mask = np.zeros(G.nC, dtype=bool)
    if active.size == 0:
        return mask, active
    if layer_membership is not None:
        cells = zn._stacks_from_membership(G, active, layer_membership)
    else:
        cells = zn._walk_stacks(G, faces, params)
    mask[cells] = True
    return mask, active


def layer_columns(G, active, mask, max_layers: int = 200) -> np.ndarray:
    """Thickness of every layer of the column above each wall face of ``active``: ``(n_faces, max seen)``, NaN where
    the column ends. A column walks outward from the wall cell through the face most aligned with the wall normal
    while it stays inside the stack ``mask``. The thickness of a cell is 2 V / (A_in + A_out) (V / A on a flat
    wall; unbiased on a curved one, where V / A_wall overstates the thickness by about t / 2R)."""
    nf = active.size
    if nf == 0:
        return np.zeros((0, 0))
    own, nI = G.own, G.nI
    cur = own[active].copy()
    d = -G.nHat[active]
    a_in = G.magSf[active].copy()
    rows = np.arange(nf)
    out = []
    for _ in range(max_layers):
        if rows.size == 0:
            break
        starts = G.cf_ptr[cur]
        cnt = G.cf_ptr[cur + 1] - starts
        col = np.repeat(np.arange(cur.size), cnt)
        pos = np.arange(col.size) - np.repeat(np.cumsum(cnt) - cnt, cnt)
        idx = np.repeat(starts, cnt) + pos
        fcs = G.cf_face[idx]
        score = G.cf_sign[idx] * np.einsum('ij,ij->i', G.nHat[fcs], d[col])
        best = np.full(cur.size, -np.inf)
        np.maximum.at(best, col, score)
        is_best = score >= best[col] - 1e-12
        cols_b, first_idx = np.unique(col[is_best], return_index=True)
        pick = np.flatnonzero(is_best)[first_idx]
        bf = np.full(cur.size, -1, dtype=np.int64)
        bf[cols_b] = fcs[pick]
        good = (best > 0.5) & (bf >= 0) & (bf < nI)
        a_out = np.where(good, G.magSf[np.maximum(bf, 0)], a_in)
        t = np.full(nf, np.nan)
        t[rows] = 2.0 * G.cellVolumes[cur] / np.maximum(a_in + a_out, 1e-300)
        out.append(t)
        nxt = np.where(good, np.where(own[np.maximum(bf, 0)] == cur, G.nei[np.minimum(np.maximum(bf, 0), nI - 1)],
                                      own[np.maximum(bf, 0)]), -1)
        go = good & (nxt >= 0)
        go[go] = mask[nxt[go]]
        if not go.any():
            break
        sgn = np.where(own[bf[go]] == cur[go], 1.0, -1.0)
        d = G.nHat[bf[go]] * sgn[:, None]
        a_in = G.magSf[bf[go]]
        cur = nxt[go]
        rows = rows[go]
    return np.column_stack(out)


def measure_layers(mesh: PolyMeshTopology, patches, params: Optional[ZoneParameters] = None,
                   layer_membership=None, G=None) -> dict:
    """``{patch: LayerSpec}`` of the layers ``mesh`` carries on each of ``patches`` (patches without layers are left out).

    Count, first thickness and total thickness are medians over the wall faces that carry a stack (``layer_columns``);
    the expansion ratio is the one that gives that total from that count and first thickness. A measure of the mesh
    the case was given, so the rebuilt layers match what the user's mesh had.
    """
    params = params or ZoneParameters()
    G = G or zn._Geo(mesh)
    out = {}
    for name in patches:
        faces = _patch_faces(mesh, name)
        if faces.size == 0:
            continue
        mask, active = _stack_columns(G, faces, params, layer_membership)
        if active.size == 0 or not mask.any():
            continue
        T = layer_columns(G, active, mask)
        cnt = np.isfinite(T).sum(axis=1)
        n = max(1, int(np.median(cnt)))
        first = float(np.median(T[:, 0]))
        total = float(np.median(np.nansum(T, axis=1)))
        out[name] = LayerSpec(n, first, solve_expansion(n, first, total))
    return out


def resolve_specs(measured: dict, count: int = 0, first: float = 0.0, expansion: float = 0.0) -> dict:
    """The spec per patch: the measured one with the user's overrides (0 = keep the measured value). A user count
    with a first thickness and no measured layers gives every body patch in ``measured`` ... only patches that carry
    layers are given layers, so overrides never add layers to a bare body."""
    out = {}
    for name, m in measured.items():
        n = int(count) if count > 0 else m.n
        f = float(first) if first > 0.0 else m.first
        e = max(float(expansion), 1.0) if expansion > 0.0 else m.expansion       # a ratio below 1 is taken as 1
        out[name] = LayerSpec(n, f, e)
    return out


def layer_report(mesh: PolyMeshTopology, specs: dict, params: Optional[ZoneParameters] = None,
                 layer_membership=None, G=None) -> dict:
    """Layer coverage and first-cell continuity of ``mesh`` against ``specs`` ({patch: LayerSpec}).

    Per patch: ``coverage`` (area share of the wall whose column holds at least the spec's layer count), ``layers``
    (median column count), ``y_first_median`` / ``y_first_p05`` / ``y_first_p95`` (thickness of the cell next to the
    wall), ``y_first_dev`` (median over the spec - 1) and ``total_dev`` (median column thickness over the spec's
    total - 1). Flat totals: ``layer_coverage`` (minimum over patches), ``layer_y_first_dev`` (worst).
    """
    params = params or ZoneParameters()
    G = G or zn._Geo(mesh)
    per = {}
    cov_all, dev_all = [], []
    for name, spec in specs.items():
        faces = _patch_faces(mesh, name)
        if faces.size == 0:
            continue
        mask, active = _stack_columns(G, faces, params, layer_membership)
        area = G.magSf[faces]
        row = {'wall_faces': int(faces.size), 'coverage': 0.0}
        if active.size:
            T = layer_columns(G, active, mask)
            cnt = np.isfinite(T).sum(axis=1)
            t0 = T[:, 0]
            full = np.isin(faces, active[cnt >= spec.n])
            row['coverage'] = float(area[full].sum() / max(area.sum(), 1e-300))
            tot = float(np.median(np.nansum(T, axis=1)))
            row.update({'layers': int(np.median(cnt)),
                        'y_first_median': float(np.median(t0)),
                        'y_first_p05': float(np.percentile(t0, 5)), 'y_first_p95': float(np.percentile(t0, 95)),
                        'y_first_dev': float(np.median(t0) / spec.first - 1.0),
                        'total_thickness': tot, 'total_dev': tot / spec.total - 1.0})
            dev_all.append(abs(row['y_first_dev']))
        else:
            dev_all.append(1.0)
        per[name] = row
        cov_all.append(row['coverage'])
    return {'patches': per, 'layer_coverage': min(cov_all) if cov_all else 1.0,
            'layer_y_first_dev': max(dev_all) if dev_all else 0.0}


def flat_report(rep: dict) -> dict:
    """The per-event record form of ``layer_report`` (flat, JSON-able)."""
    out = {'layer_coverage': round(rep['layer_coverage'], 4), 'layer_y_first_dev': round(rep['layer_y_first_dev'], 4)}
    for name, r in rep['patches'].items():
        for k in ('layers', 'y_first_median', 'total_thickness'):
            if k in r:
                out[f'layer_{name}_{k}'] = r[k] if k == 'layers' else float(f'{r[k]:.6g}')
    return out


WALL_ERROR_TOL = 0.25                 # design tolerance, not derived: the layered 2D wall may lie this share of the stack's total
                                      # thickness from the outline the body had (chord error at a tip is ~0.05 of it)


def wall_problem(built: dict, specs: dict, tol: float = WALL_ERROR_TOL) -> str:
    """'' or why the rebuilt 2D wall is not where the body is (``twod_layers`` report: ``wall_error_max`` per patch)."""
    for name, r in built.items():
        spec = specs.get(name)
        if spec is not None and r.get('wall_error_max', 0.0) > tol * spec.total:
            return (f'the rebuilt wall of {name} is up to {r["wall_error_max"]:.4g} m from the body outline '
                    f'(at most {tol * spec.total:.4g} m)')
    return ''


def layer_problem(rep: dict, coverage_min: float = COVERAGE_MIN, tol: float = FIRST_CELL_TOL) -> str:
    """'' or why the rebuilt layers are not accepted (coverage or first-cell thickness off the spec)."""
    if rep['layer_coverage'] < coverage_min:
        return (f'rebuilt body layers cover {100 * rep["layer_coverage"]:.1f} % of the wall '
                f'(at least {100 * coverage_min:.0f} % required)')
    if rep['layer_y_first_dev'] > tol:
        worst = max(rep['patches'].items(), key=lambda kv: abs(kv[1].get('y_first_dev', 1.0)))
        return (f'rebuilt first-cell thickness on {worst[0]} is {worst[1].get("y_first_median", 0.0):.4g} m, '
                f'{100 * abs(worst[1].get("y_first_dev", 1.0)):.1f} % off the spec (at most {100 * tol:.0f} %)')
    return ''


def load_specs(path: str) -> dict:
    """``{patch: LayerSpec}`` saved by ``save_specs`` ({} when the file is missing or unreadable)."""
    import json
    try:
        with open(path, encoding='utf-8') as fh:
            return {k: LayerSpec.from_dict(v) for k, v in json.load(fh).items()}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def save_specs(path: str, specs: dict) -> None:
    """Keep the layers measured on the case's own mesh, so later events rebuild that spec and not a copy of a copy."""
    import json
    import os
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    from foamflow.core_utils.atomic_io import atomic_write_text  # FA-A61-2: no half file
    atomic_write_text(path, json.dumps({k: v.as_dict() for k, v in specs.items()}, indent=1, sort_keys=True))


def body_wall_size(mesh: PolyMeshTopology, faces: np.ndarray, G=None) -> np.ndarray:
    """Tangential size of wall faces (sqrt(area); in-plane edge length on a 2D mesh): the size the rebuilt surface
    mesh should have, not the thickness of the thin layer cell behind it."""
    G = G or zn._Geo(mesh)
    return G.face_length(faces, G.own[faces])


def regenerate_zones(merged: PolyMeshTopology, n_retained: int, bodies, params: ZoneParameters,
                     rings: Optional[int] = None) -> dict:
    """Protected cells and points of each body in the rebuilt region (cells ``>= n_retained``) of ``merged``.

    The seed is the body wall's cells plus their layer stacks (geometric walk), grown by ``extra_protected_rings``
    point rings inside the region, never into retained cells and never closer than two cell rings to them (the buffer
    keeps at least that much around the protected zone). Returns ``{'protected': {body: cells}, 'points': {body: ids},
    'buffer': cells, 'rings': k, 'stack_cells': {body: n}}``.
    """
    G = zn._Geo(merged)
    retained = np.zeros(merged.nCells, dtype=bool)
    retained[:n_retained] = True
    want = params.extra_protected_rings if rings is None else rings
    prot, pts, stack = {}, {}, {}
    used = want
    touch = False
    for k in range(max(int(want), 0), -1, -1):
        p2 = ZoneParameters(**{**asdict(params), 'extra_protected_rings': k})
        masks = {}
        ok = True
        for b in bodies:
            m, _, n_stack = zn._protected_seed(G, merged, b, p2, None, exclude=retained)
            masks[b.name] = (m, n_stack)
            ring2 = G.ring(G.ring(m))
            if (ring2 & retained).any():
                ok = False
        if ok or k == 0:
            used = k
            touch = any(bool((G.ring(m) & retained).any()) for m, _ in masks.values())
            for b in bodies:
                m, n_stack = masks[b.name]
                m = m & ~retained
                prot[b.name] = np.flatnonzero(m).astype(np.int64)
                pts[b.name] = G.points_of(m).astype(np.int64)
                stack[b.name] = int(n_stack)
            break
    region = ~retained
    taken = np.zeros(merged.nCells, dtype=bool)
    for v in prot.values():
        taken[v] = True
    return {'protected': prot, 'points': pts, 'buffer': np.flatnonzero(region & ~taken).astype(np.int64),
            'rings': used, 'stack_cells': stack, 'touches_retained': touch}
