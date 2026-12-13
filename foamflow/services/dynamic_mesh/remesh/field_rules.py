"""Per-field rules of the remesh transfer that need more than the region operator (WORLD_CLASS_PLAN WP4.1, 4.3, 4.5).

``transfer.py`` moves every field with one operator (volume-weighted mean of the old values, then an exact
conservation fix-up). That is right for U, T, scalars. It is not enough for

* a VoF phase fraction: the mean smears a sharp interface when the new cells are finer than the old ones (an old
  cell holding alpha = 0.4 gives 0.4 to every fine cell it covers). Rule: interface-preserving reconstruction;
* turbulence quantities: ``nut`` must agree with ``k`` and ``epsilon`` / ``omega`` in the rebuilt cells;
* fieldAverage state: ``<f>Prime2Mean`` is a variance. Interpolating a variance does not give the variance of the
  mixed cell; the second moment must be transferred and the variance recovered.

Entry point: ``apply_after_transfer`` (one call from ``RealRemeshSteps.transfer`` after ``transfer_case``). It reads the
candidate time directory ``transfer_case`` wrote, rewrites the fields it owns and records what it did in
``TransferReport.field_rules`` (a dict, set as an attribute so ``transfer.py`` is not touched). The conservation
numbers of the rewritten fields replace the ones ``transfer_case`` computed (same formulas, same keys).

VoF (alpha.<phase>)
-------------------
Old cells with 1e-6 < alpha < 1 - 1e-6 are "interface cells". For each one a plane is fitted: normal m = grad(alpha) /
|grad(alpha)| (Green-Gauss, linear face values), offset d from the volume quantile of (x - xc).m over the old cell so
that the part of the cell with (x - xc).m >= d has exactly the volume alpha. A quadrature sample of a new cell that
falls in an interface cell is alpha = 1 on the plane's far side and 0 on the near side (not the cell mean); samples in
pure cells keep the old value. The new cell value is the volume-weighted mean of its samples. The conservation
fix-up (target: the old window phase volume, scaled for the volume policy exactly as ``RegionInterpolator.apply``)
is applied to the cells that are not pure (so no wisps appear in the bulk phases); only when those cannot absorb it is
the full-region fix-up used. Bounded to [0, 1]. With two phases the other fraction is 1 - alpha (when the old fields
add to 1). ``rho`` (mixture) is rebuilt as the sum of alpha_i rho_i in the rebuilt cells when per-phase densities are
fields (``rho.<phase>``) or constants of ``constant/physicalProperties``; the mismatch before the rebuild is reported.
The interface width is measured as ``interface_width``: volume of the intermediate cells / (total variation of alpha
x their mean extent along the interface normal), in cells; 1 for an interface inside one cell, 3 for a smear over three.

Turbulence
----------
Positivity of k, epsilon, omega, nut, nuTilda in the rebuilt cells is enforced (a non-positive value is floored at the
smallest positive value of the old local range). ``nut`` of the rebuilt cells is made consistent with the transferred
k and epsilon / omega when the case's own retained cells obey ``nut = c k^2 / epsilon`` (or ``nut = c k / omega``) to
``relation_tol``: c is read from the retained cells, not assumed, so Cmu of any variant is respected. Other models
(kOmegaSST needs the strain rate) keep the transferred nut and are listed as "recomputed by the solver": OpenFOAM 13
calls ``correctNut`` when the turbulence model is validated at the start of the run (``RASModel::validate``), and wall
distance (``y``, ``wallDist``) is a derived field the transfer removes (transfer.py ``_DERIVED``): OpenFOAM rebuilds it
from the new mesh at construction. ``wall_y1_report`` gives the first-cell height at walls of the rebuilt region before
and after (y+ is proportional to it at a given friction velocity).

fieldAverage
------------
OpenFOAM 13 (``fieldAverage.C``): the counters live in ``<time>/uniform/<name>Properties`` (``totalIter`` and
``totalTime`` per field) and are read at start unless ``restartOnRestart`` / ``restartOnOutput`` is set; on read
``<f>Prime2Mean`` gets ``sqr(<f>Mean)`` added (it is held as a second moment while running) and the file holds the
variance. So the file is a variance and the cells being replaced must receive the variance of the mixture:
``var_mix = sum w (var_i + mean_i (x) mean_i) - mean_mix (x) mean_mix``. ``average_rule`` transfers the second moment
with the region operator and writes the variance from it and the transferred mean. ``uniform/`` is copied verbatim by
``transfer_case``: the counters are the same for every cell, so replaced cells inherit them. The audit
(``average_audit``) lists mean fields with no counter and averages that restart on every remesh restart.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from foamflow.services.dynamic_mesh.remesh import transfer as T

ALPHA_PURE = 1e-6          # below this distance from 0 or 1 an old cell is a pure cell (diagnostic threshold)
WIDTH_EPS = 1e-3           # a cell is "intermediate" for the width measure when eps < alpha < 1 - eps
RELATION_TOL = 1e-3        # nut = c k^2/eps recognised when the retained cells agree to this relative spread
_ALPHA = re.compile(r'^alpha\.(\w+?)((?:_0)*)$')
_SYM_XX = [(0, 0), (0, 1), (0, 2), (1, 1), (1, 2), (2, 2)]       # symmTensor component order of OpenFOAM


@dataclass
class FieldRulesResult:
    """What the rules did. ``errors`` make the step reject the candidate; ``warnings`` are reported only."""
    vof: dict = field(default_factory=dict)
    turbulence: dict = field(default_factory=dict)
    averages: dict = field(default_factory=dict)
    wall: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    def as_record(self) -> dict:
        """Flat, JSON-ready facts for the event record."""
        out = {'field_rules_errors': list(self.errors), 'field_rules_warnings': list(self.warnings)}
        for k, v in self.vof.items():
            if k.startswith('alpha.') and isinstance(v, dict):
                out[f'vof_{k}_width_old'] = v.get('width_old')
                out[f'vof_{k}_width_new'] = v.get('width_new')
        for k in ('nut_recomputed', 'floored'):
            if k in self.turbulence:
                out[f'turb_{k}'] = self.turbulence[k]
        out['prime2mean_fields'] = sorted(self.averages.get('prime2mean', {}))
        return out


# ==========================================================================
# geometry helpers
# ==========================================================================

def green_gauss_gradient(mesh, g, alpha: np.ndarray) -> np.ndarray:
    """Cell gradient of a scalar: sum(alpha_f Sf) / V with linear face values, boundary faces = owner value."""
    own, nei = np.asarray(mesh.owner), np.asarray(mesh.neighbour)
    nI = nei.size
    a = np.asarray(alpha, dtype=float)
    af = a[own].copy()
    d_n = np.einsum('ij,ij->i', g.Sf[:nI], g.C[nei] - g.Cf[:nI])
    d_o = np.einsum('ij,ij->i', g.Sf[:nI], g.Cf[:nI] - g.C[own[:nI]])
    w = np.where(np.abs(d_n + d_o) > 0, d_n / np.where(d_n + d_o == 0, 1.0, d_n + d_o), 0.5)
    af[:nI] = w * a[own[:nI]] + (1.0 - w) * a[nei]
    flux = af[:, None] * g.Sf
    grad = np.zeros((mesh.nCells, 3))
    for d in range(3):
        grad[:, d] = np.bincount(own, flux[:, d], mesh.nCells)
        grad[:, d] -= np.bincount(nei, flux[:nI, d], mesh.nCells)
    return grad / np.where(g.V == 0, 1.0, g.V)[:, None]


def interface_width(mesh, alpha: np.ndarray, cells: Optional[np.ndarray] = None, eps: float = WIDTH_EPS) -> Optional[dict]:
    """Interface thickness in cells over ``cells`` (all when None); None when there is no interface there.

    width = (volume of cells with eps < alpha < 1 - eps) / (TV * h), TV = sum V |grad alpha| (the interface area for
    a monotone profile, whatever its smear) and h = the mean extent of those cells along the gradient direction. An
    interface inside one cell gives 1; a smear over n cells gives n."""
    g = T._geometry(mesh)
    a = np.asarray(alpha, dtype=float)
    grad = green_gauss_gradient(mesh, g, a)
    sel = np.zeros(mesh.nCells, dtype=bool)
    if cells is None:
        sel[:] = True
    else:
        sel[np.asarray(cells, dtype=np.int64)] = True
    gm = np.linalg.norm(grad, axis=1)
    tv = float(np.sum(g.V[sel] * gm[sel]))
    inter = sel & (a > eps) & (a < 1.0 - eps)
    if not inter.any() or tv <= 0.0:
        return None
    ids = np.flatnonzero(inter)
    # the interface axis: principal direction of the gradient field (cells with no gradient, the inside of a smear,
    # are measured along it)
    nz = sel & (gm > 0)
    unit = np.zeros_like(grad)
    unit[nz] = grad[nz] / gm[nz, None]
    tens = np.einsum('c,ci,cj->ij', g.V[nz] * gm[nz], unit[nz], unit[nz])
    axis = np.linalg.eigh(tens)[1][:, -1]
    h = np.empty(ids.size)
    for i, c in enumerate(ids):
        fs = g.cell_faces[int(c)]
        m = grad[c] / gm[c] if gm[c] > 0 else axis
        area = 0.5 * float(np.abs(g.Sf[fs] @ m).sum())
        h[i] = g.V[c] / area if area > 0 else g.V[c] ** (1.0 / 3.0)
    vint = float(g.V[ids].sum())
    hbar = float((g.V[ids] * h).sum() / vint)
    return {'width_cells': vint / (tv * hbar), 'intermediate_cells': int(ids.size), 'total_variation': tv}


def locate_points(mesh, pts: np.ndarray, k: int = 8) -> np.ndarray:
    """Cell containing each point (-1 when none): nearest centres, then the cell's face planes."""
    from scipy.spatial import cKDTree
    g = T._geometry(mesh)
    pts = np.atleast_2d(np.asarray(pts, dtype=float))
    own = np.asarray(mesh.owner)
    kk = min(k, mesh.nCells)
    _, nn = cKDTree(g.C).query(pts, k=kk)
    nn = np.asarray(nn).reshape(len(pts), kk)
    eps = 1e-9 * g.scale
    out = np.full(len(pts), -1, dtype=np.int64)
    for i, x in enumerate(pts):
        for c in nn[i]:
            fs = g.cell_faces[int(c)]
            nrm = g.Sf[fs] * np.where(own[fs] == c, 1.0, -1.0)[:, None]
            nrm = nrm / np.maximum(np.linalg.norm(nrm, axis=1), 1e-300)[:, None]
            if np.all(np.einsum('ij,ij->i', x - g.Cf[fs], nrm) <= eps):
                out[i] = c
                break
    return out


# ==========================================================================
# conservation bookkeeping (same formulas as transfer._event_report)
# ==========================================================================

def _record(rep, interp, key: str, qo: np.ndarray, qn: np.ndarray, conserved: bool = False) -> None:
    go, gn, cm = interp.go, interp.gn, interp.cell_map
    ow = float(go.V[cm.replaced_old] @ qo[cm.replaced_old])
    nw = float(gn.V[cm.replaced_new] @ qn[cm.replaced_new])
    ref = float(go.V @ np.abs(qo))
    rep.conservation_event[key] = {'old_window': ow, 'new_window': nw, 'reference': ref,
                                   'remap_defect': (nw - ow) / ref if ref > 0.0 else 0.0}
    rep.integrals[key] = {'old_window': ow, 'new_window': nw, 'old_domain': float(go.V @ qo),
                          'new_domain': float(gn.V @ qn)}
    if conserved and key not in rep.conserved_quantities:
        rep.conserved_quantities.append(key)


def _target(interp, qo: np.ndarray) -> float:
    """Old window integral of qo, scaled for the volume policy exactly as RegionInterpolator.apply does."""
    t = float(interp.vol_old @ qo[interp.rep_old])
    if interp.volume_mode == 'mean':
        t *= float(interp.vol_new.sum() / interp.vol_old.sum())
    return t


def _fixup(x: np.ndarray, V: np.ndarray, target: float, active: np.ndarray, lo: float, hi: float) -> np.ndarray:
    """Conservation fix-up on the ``active`` cells first (no wisps in the pure bulk); the whole region when they
    cannot absorb it."""
    x = np.array(x, dtype=float)
    if active.any():
        rest = float(V[~active] @ x[~active])
        try:
            y = x.copy()
            y[active] = T.conserve_region(x[active], V[active], target - rest, lo, hi)
            return y
        except ValueError:
            pass
    return T.conserve_region(x, V, target, lo, hi)


# ==========================================================================
# file helpers
# ==========================================================================

def _read(dirpath: str, name: str):
    p = os.path.join(dirpath, name)
    if not os.path.isfile(p):
        return None
    ff = T.read_field_file(p)
    if not T._FIELD_RE.match(ff.cls) or ff.kind[0] != 'vol':
        return None
    return ff


def _values(ff, n: int) -> np.ndarray:
    return T._old_values(ff, n)


def _patch_value_refresh(ff, new_mesh, changed_cells: np.ndarray, vals: np.ndarray, tname: str) -> None:
    """Boundary faces owned by a changed cell take the cell value in a nonuniform ``value`` list of a patch type
    whose value is derived (calculated, inletOutlet...), never a fixed value."""
    own = np.asarray(new_mesh.owner)
    flag = np.zeros(new_mesh.nCells, dtype=bool)
    flag[changed_cells] = True
    derived = ('calculated', 'inletOutlet', 'outletInlet', 'freestream', 'zeroGradient')
    for p in new_mesh.patches:
        ents = ff.patches.get(p.name)
        if not ents or p.nFaces == 0:
            continue
        d = dict(ents)
        if d.get('type') not in derived:
            continue
        fids = np.arange(p.startFace, p.startFace + p.nFaces)
        sel = flag[own[fids]]
        if not sel.any():
            continue
        out = []
        for k, v in ents:
            if k == 'value' and v.strip().startswith('nonuniform'):
                kind, arr = T.parse_value(v, vals.shape[1])
                if arr.shape[0] == p.nFaces:
                    arr = arr.copy()
                    arr[sel] = vals[own[fids]][sel]
                    v = T.format_value(arr, tname)
            out.append((k, v))
        ff.patches[p.name] = out


def _write_internal(cand_dir: str, name: str, ff, vals: np.ndarray) -> None:
    T._write(cand_dir, name, ff, ('nonuniform', vals if vals.ndim == 2 else vals[:, None]))


# ==========================================================================
# VoF
# ==========================================================================

def reconstruct_alpha(interp, alpha_old: np.ndarray, level: int = 1) -> np.ndarray:
    """New-mesh alpha with the interface of the old cells kept (module docstring). Retained cells are copies."""
    cm = interp.cell_map
    a = np.asarray(alpha_old, dtype=float)
    out = np.zeros(interp.new.nCells)
    out[cm.retained_new] = a[cm.retained_old]
    if not interp.nrep:
        return out
    go = interp.go
    grad = green_gauss_gradient(interp.old, go, a)
    gm = np.linalg.norm(grad, axis=1)
    used = np.unique(interp.assign)
    frac = used[(a[used] > ALPHA_PURE) & (a[used] < 1.0 - ALPHA_PURE) & (gm[used] > 0)]
    row = np.full(interp.old.nCells, -1, dtype=np.int64)
    row[frac] = np.arange(frac.size)
    val = a[interp.assign].copy()                       # pure old cells (and flat-field cells): their own value
    if frac.size:
        m = grad[frac] / gm[frac][:, None]
        X, W, S = T._cell_samples(interp.old, go, frac, level)
        s = np.einsum('ij,ij->i', X - go.C[frac][S], m[S])
        d = np.empty(frac.size)
        order = np.argsort(S, kind='stable')
        bounds = np.searchsorted(S[order], np.arange(frac.size + 1))
        for r in range(frac.size):
            idx = order[bounds[r]:bounds[r + 1]]
            ss, ww = s[idx], W[idx]
            o = np.argsort(-ss)                          # from the high-alpha side
            cum = np.cumsum(ww[o]) / ww.sum()
            j = int(np.searchsorted(cum, a[frac[r]], side='left'))
            d[r] = ss[o][min(j, o.size - 1)]
        hit = row[interp.assign] >= 0
        rr = row[interp.assign[hit]]
        sx = np.einsum('ij,ij->i', interp.X[hit] - go.C[interp.assign[hit]], m[rr])
        val[hit] = (sx >= d[rr]).astype(float)
    acc = np.zeros(interp.nrep)
    np.add.at(acc, interp.S, interp.W * val)
    wsum = np.zeros(interp.nrep)
    np.add.at(wsum, interp.S, interp.W)
    region = np.clip(acc / wsum, 0.0, 1.0)
    active = (region > ALPHA_PURE) & (region < 1.0 - ALPHA_PURE)
    out[interp.rep_new] = _fixup(region, interp.vol_new, _target(interp, a), active, 0.0, 1.0)
    return out


def _phase_densities(case_dir: str, cand_dir: str, n: int, phases: list) -> dict:
    """phase -> scalar (constant) or (n,) array (field rho.<phase> of the candidate); only what can be found."""
    out = {}
    for p in phases:
        ff = _read(cand_dir, f'rho.{p}')
        if ff is not None:
            out[p] = _values(ff, n)[:, 0]
            continue
        for fname, pick in ((f'physicalProperties.{p}', None), ('physicalProperties', p)):     # v13: one file per phase
            path = os.path.join(str(case_dir), 'constant', fname)
            if not os.path.isfile(path):
                continue
            with open(path, encoding='utf-8', errors='replace') as fh:
                d = T._foam_dict(fh.read())
            d = d.get(pick) if pick else d
            if isinstance(d, dict) and 'rho' in d:
                try:
                    out[p] = float(str(d['rho']).split()[-1].strip('[]'))
                    break
                except ValueError:
                    pass
    return out


def vof_rule(interp, old_case: str, cand_dir: str, time_name: str, rep, res: FieldRulesResult, *,
             sharpen: bool = True, level: int = 1, width_tol: float = 1.0 + 1e-6, volume_tol: float = 1e-9) -> None:
    """Rewrite alpha.<phase> of the candidate (module docstring), then rho = sum alpha_i rho_i."""
    src = os.path.join(str(old_case), str(time_name))
    names = sorted(f for f in os.listdir(cand_dir) if _ALPHA.match(f))
    if not names:
        return
    nO = interp.old.nCells
    levels = {}
    for nm in names:
        m = _ALPHA.match(nm)
        levels.setdefault(m.group(2), []).append(nm)
    new = interp.new
    for suffix, group in levels.items():
        old_ff = {nm: _read(src, nm) for nm in group}
        group = [nm for nm in group if old_ff[nm] is not None and old_ff[nm].uniform is None]
        if not group:
            continue
        if len(group) > 2:
            res.warnings.append(f'{len(group)} phase fractions: the interface reconstruction handles one or two; '
                                f'the plain transfer is kept for {suffix or "alpha"}')
            sharpen_group = []
        else:
            sharpen_group = group if sharpen else []
        primary = sharpen_group[0] if sharpen_group else None
        done = {}
        if primary is not None:
            ao = {nm: _values(old_ff[nm], nO)[:, 0] for nm in sharpen_group}
            try:
                done[primary] = reconstruct_alpha(interp, ao[primary], level)
            except ValueError as exc:
                res.warnings.append(f'{primary}: interface reconstruction not applied ({exc}); plain transfer kept')
                primary = None
            if primary is not None and len(sharpen_group) == 2:
                other = sharpen_group[1]
                if np.max(np.abs(ao[primary] + ao[other] - 1.0)) <= 1e-6:
                    done[other] = 1.0 - done[primary]
                else:
                    try:
                        done[other] = reconstruct_alpha(interp, ao[other], level)
                    except ValueError as exc:
                        res.warnings.append(f'{other}: interface reconstruction not applied ({exc})')
        for nm in group:
            ff = _read(cand_dir, nm)
            ao = _values(old_ff[nm], nO)[:, 0]
            plain = _values(ff, new.nCells)[:, 0]
            an = done.get(nm, plain)
            rec = {'reconstructed': nm in done}
            reg_old, reg_new = interp.rep_old, interp.rep_new
            wo = interface_width(interp.old, ao, reg_old)
            rec['width_old'] = wo['width_cells'] if wo else None
            wp = interface_width(new, plain, reg_new)
            rec['width_plain'] = wp['width_cells'] if wp else None
            wn = interface_width(new, an, reg_new)
            rec['width_new'] = wn['width_cells'] if wn else None
            rec['min'], rec['max'] = float(an.min()), float(an.max())
            if nm in done:
                changed = np.flatnonzero(np.abs(an - plain) > 0)
                vals = an[:, None]
                _patch_value_refresh(ff, new, changed, vals, 'scalar')
                _write_internal(cand_dir, nm, ff, vals)
                _record(rep, interp, nm, ao, an, conserved=True)
            ce = rep.conservation_event.get(nm)
            # phase volume (contract: conserved, to round-off under conserveIntegral; mean * dV under preserveConstants)
            tgt = _target(interp, ao)
            nw = float(interp.gn.V[reg_new] @ an[reg_new])
            ref = float(interp.go.V @ np.abs(ao)) or 1.0
            rec['phase_volume_defect'] = (nw - tgt) / ref
            rec['remap_defect'] = ce['remap_defect'] if ce else None
            if abs(rec['phase_volume_defect']) > max(volume_tol, 1e-12):
                res.errors.append(f'{nm}: phase volume of the rebuilt window is off by {rec["phase_volume_defect"]:.3g} '
                                  f'(relative to the domain phase volume)')
            if an.min() < -1e-12 or an.max() > 1.0 + 1e-12:
                res.errors.append(f'{nm}: alpha leaves [0, 1] ({an.min():.3g}, {an.max():.3g})')
            if wn and wo and wn['width_cells'] > max(width_tol, wo['width_cells'] * width_tol):
                res.warnings.append(f'{nm}: interface smeared from {wo["width_cells"]:.2f} to '
                                    f'{wn["width_cells"]:.2f} cells in the rebuilt window')
            res.vof[nm] = rec
    _vof_rho(interp, old_case, cand_dir, rep, res, levels)


def _vof_rho(interp, old_case, cand_dir, rep, res, levels) -> None:
    """Mixture rho of the rebuilt cells = sum alpha_i rho_i (only the time level without suffix)."""
    if _read(cand_dir, 'rho') is None:
        return
    group = levels.get('', [])
    phases = [_ALPHA.match(nm).group(1) for nm in group]
    if len(phases) < 2:
        return
    new = interp.new
    dens = _phase_densities(old_case, cand_dir, new.nCells, phases)
    if len(dens) != len(phases):
        res.warnings.append('rho: the per-phase densities are not all known (rho.<phase> fields or constants of '
                            'physicalProperties); the mixture rho is transferred as it is')
        return
    mix = np.zeros(new.nCells)
    for nm, p in zip(group, phases):
        a = _values(_read(cand_dir, nm), new.nCells)[:, 0]
        mix += a * (dens[p] if np.ndim(dens[p]) else float(dens[p]))
    ff = _read(cand_dir, 'rho')
    cur = _values(ff, new.nCells)[:, 0]
    reg = interp.rep_new
    mis = float(np.max(np.abs(cur[reg] - mix[reg]) / np.maximum(np.abs(mix[reg]), 1e-300))) if reg.size else 0.0
    res.vof['rho'] = {'mismatch_before': mis, 'rebuilt': bool(mis > 1e-12)}
    if mis > 1e-12:
        out = cur.copy()
        out[reg] = mix[reg]
        _patch_value_refresh(ff, new, reg, out[:, None], 'scalar')
        _write_internal(cand_dir, 'rho', ff, out[:, None])


# ==========================================================================
# turbulence
# ==========================================================================

_TURB_POSITIVE = ('k', 'epsilon', 'omega', 'nut', 'nuTilda', 'alphat')


def infer_nut_relation(k, eps=None, omega=None, nut=None, mask=None, tol: float = RELATION_TOL) -> Optional[tuple]:
    """('epsilon', c) when nut = c k^2/eps on ``mask`` cells to ``tol``, ('omega', c) for nut = c k/omega, else None."""
    if nut is None or k is None:
        return None
    sel = np.ones(len(nut), dtype=bool) if mask is None else np.asarray(mask)
    for kind, den, num in (('epsilon', eps, k * k), ('omega', omega, k)):
        if den is None:
            continue
        ok = sel & (den > 0) & (num > 0) & (nut > 0)
        if ok.sum() < 3:
            continue
        c = nut[ok] * den[ok] / num[ok]
        mid = float(np.median(c))
        if mid > 0 and float(np.max(np.abs(c - mid))) <= tol * mid:
            return kind, mid
    return None


def turbulence_rule(interp, cand_dir: str, rep, res: FieldRulesResult, *, tol: float = RELATION_TOL) -> None:
    """Positivity of the turbulence fields in the rebuilt cells and nut consistent with k and epsilon / omega."""
    new, nN = interp.new, interp.new.nCells
    reg = np.asarray(interp.rep_new, dtype=np.int64) if interp.nrep else np.zeros(0, dtype=np.int64)
    cm = interp.cell_map
    ff = {nm: _read(cand_dir, nm) for nm in _TURB_POSITIVE}
    ff = {nm: f for nm, f in ff.items() if f is not None and f.uniform is None}
    if not ff or not reg.size:
        return
    vals = {nm: _values(f, nN)[:, 0].copy() for nm, f in ff.items()}
    floored = {}
    for nm, v in vals.items():
        bad = reg[v[reg] <= 0.0]
        if bad.size:
            pos = v[reg][v[reg] > 0]
            floor = float(pos.min()) if pos.size else float(v[v > 0].min()) if (v > 0).any() else 0.0
            if floor <= 0.0:
                res.errors.append(f'{nm}: no positive value to floor {bad.size} non-positive rebuilt cells at')
                continue
            v[bad] = floor
            floored[nm] = int(bad.size)
    retained = np.zeros(nN, dtype=bool)
    retained[cm.retained_new] = True
    rel = infer_nut_relation(vals.get('k'), vals.get('epsilon'), vals.get('omega'), vals.get('nut'), retained, tol)
    info = {'floored': floored, 'positive_min': {nm: float(v[reg].min()) for nm, v in vals.items()}}
    changed = set(floored)
    if 'nut' in vals and rel is not None:
        kind, c = rel
        k = vals['k']
        den = vals['epsilon'] if kind == 'epsilon' else vals['omega']
        want = c * (k * k if kind == 'epsilon' else k) / np.where(den > 0, den, 1.0)
        have = vals['nut'][reg]
        dev = float(np.max(np.abs(have - want[reg]) / np.maximum(want[reg], 1e-300)))
        info.update(nut_relation=kind, nut_coefficient=c, nut_deviation_before=dev)
        if dev > 1e-12:
            vals['nut'][reg] = want[reg]
            changed.add('nut')
            info['nut_recomputed'] = int(reg.size)
    elif 'nut' in vals:
        info['nut_relation'] = 'solver'
        res.warnings.append('nut: no algebraic relation to k and epsilon/omega in the retained cells; the solver '
                            'recomputes nut when the turbulence model is validated at the restart')
    for nm in changed:
        f = ff[nm]
        _patch_value_refresh(f, new, reg, vals[nm][:, None], 'scalar')
        _write_internal(cand_dir, nm, f, vals[nm][:, None])
    if changed:
        rep.warnings.append('turbulence fields adjusted in the rebuilt cells: ' + ', '.join(sorted(changed)))
    res.turbulence.update(info)
    res.turbulence['nut_recomputed'] = info.get('nut_recomputed', 0)
    res.turbulence['floored'] = sum(floored.values())


def wall_y1_report(old, new, cell_map, tol: Optional[float] = None) -> dict:
    """First-cell height at the wall faces of the replaced cells, old and new, per wall patch.

    y1 = |(cell centre - face centre) . unit normal|. y+ at a given friction velocity is proportional to it, so a
    ratio far from 1 means y+ jumps at the rebuilt wall. ``tol`` (None = report only) lists the patches whose
    mean ratio is farther than that from 1 under ``flagged``."""
    out = {'patches': {}, 'flagged': []}
    go, gn = T._geometry(old), T._geometry(new)
    rep_old = np.zeros(old.nCells, dtype=bool)
    rep_old[np.asarray(cell_map.replaced_old, dtype=np.int64)] = True
    rep_new = np.zeros(new.nCells, dtype=bool)
    rep_new[np.asarray(cell_map.replaced_new, dtype=np.int64)] = True

    def y1(mesh, g, p, mask):
        fid = np.arange(p.startFace, p.startFace + p.nFaces)
        cells = np.asarray(mesh.owner)[fid]
        sel = mask[cells]
        if not sel.any():
            return None
        n = g.Sf[fid[sel]]
        n = n / np.maximum(np.linalg.norm(n, axis=1), 1e-300)[:, None]
        return np.abs(np.einsum('ij,ij->i', g.C[cells[sel]] - g.Cf[fid[sel]], n))

    for p in new.patches:
        if p.type != 'wall' or not p.nFaces:
            continue
        try:
            po = old.patch(p.name)
        except KeyError:
            continue
        yn, yo = y1(new, gn, p, rep_new), y1(old, go, po, rep_old)
        if yn is None or yo is None:
            continue
        ratio = float(yn.mean() / yo.mean())
        out['patches'][p.name] = {'y1_old_mean': float(yo.mean()), 'y1_new_mean': float(yn.mean()), 'ratio': ratio,
                                  'faces_old': int(yo.size), 'faces_new': int(yn.size)}
        if tol is not None and abs(ratio - 1.0) > tol:
            out['flagged'].append(p.name)
    return out


# ==========================================================================
# fieldAverage
# ==========================================================================

def _tensor_pairs(ncomp: int):
    return _SYM_XX if ncomp == 6 else [(0, 0)]


def average_rule(interp, old_case: str, cand_dir: str, time_name: str, rep, res: FieldRulesResult) -> None:
    """``<f>Prime2Mean`` of the rebuilt cells from the transferred second moment (module docstring)."""
    src = os.path.join(str(old_case), str(time_name))
    nO, nN = interp.old.nCells, interp.new.nCells
    for nm in sorted(os.listdir(cand_dir)):
        m = re.match(r'^(\w+?)Prime2Mean((?:\.\w+)*)$', nm)      # alpha.water -> alphaPrime2Mean.water
        if not m:
            continue
        base, ext = m.group(1), m.group(2)
        p2_old, mean_old = _read(src, nm), _read(src, f'{base}Mean{ext}')
        p2_new, mean_new = _read(cand_dir, nm), _read(cand_dir, f'{base}Mean{ext}')
        if None in (p2_old, mean_old, p2_new, mean_new):
            res.warnings.append(f'{nm}: no matching {base}Mean{ext} field; the variance is transferred as an ordinary field')
            continue
        P, Mo = _values(p2_old, nO), _values(mean_old, nO)
        Mn = _values(mean_new, nN)
        nc_p, nc_m = P.shape[1], Mo.shape[1]
        if (nc_m, nc_p) not in ((1, 1), (3, 6)):
            res.warnings.append(f'{nm}: {nc_m}-component mean with {nc_p}-component variance is not handled')
            continue
        pairs = _tensor_pairs(nc_p)
        out = _values(p2_new, nN).copy()
        worst = 0.0
        for j, (a, b) in enumerate(pairs):
            m2_old = P[:, j] + Mo[:, a] * Mo[:, b]                       # second moment <f_a f_b>
            m2_new = interp.apply(m2_old, None)
            var = m2_new - Mn[:, a] * Mn[:, b]
            if a == b:
                worst = min(worst, float(var[interp.rep_new].min())) if interp.nrep else worst
                var[interp.rep_new] = np.maximum(var[interp.rep_new], 0.0)
            out[interp.rep_new, j] = var[interp.rep_new]
        _patch_value_refresh(p2_new, interp.new, np.asarray(interp.rep_new), out, p2_new.kind[1])
        _write_internal(cand_dir, nm, p2_new, out)
        res.averages.setdefault('prime2mean', {})[nm] = {'min_variance_before_clip': worst}
        if worst < -1e-9 * max(float(np.abs(P).max()), 1.0):
            res.warnings.append(f'{nm}: the second-moment variance was negative by {worst:.3g} in a rebuilt cell '
                                f'(clipped to 0); the mean was changed by the conservation fix-up')


def average_audit(case_dir: str, cand_dir: str, time_name: str) -> dict:
    """Counters and restart switches of the fieldAverage function objects (read only).

    Returns ``{'objects': {name: {...}}, 'warnings': [...]}``: mean fields of the time directory with no counter in
    ``uniform/`` (OpenFOAM restarts the average from them with count 0), counters for fields that are not averaged,
    and ``restartOnRestart`` / ``restartOnOutput`` (every remesh restart then discards the average)."""
    from foamflow.services.dynamic_mesh.remesh import window_rules as wr
    out = {'objects': {}, 'warnings': []}
    tdir = os.path.join(str(cand_dir), str(time_name))
    for name, d in wr.function_objects(case_dir, 'fieldAverage').items():
        info = {'restartOnRestart': wr.truthy(d.get('restartOnRestart')),
                'restartOnOutput': wr.truthy(d.get('restartOnOutput'))}
        fields = re.findall(r'\b(\w+)\s*\{', d.get('fields', '')) if isinstance(d.get('fields'), str) else []
        if not fields and isinstance(d.get('fields'), dict):
            fields = list(d['fields'])
        info['fields'] = fields
        prop = os.path.join(tdir, 'uniform', f'{name}Properties')
        counters = {}
        if os.path.isfile(prop):
            with open(prop, encoding='utf-8', errors='replace') as fh:
                pd = T._foam_dict(fh.read())
            for f, sub in pd.items():
                if isinstance(sub, dict) and 'totalTime' in sub:
                    counters[f] = {k: float(sub[k]) for k in ('totalIter', 'totalTime') if k in sub}
        info['counters'] = counters
        if info['restartOnRestart'] or info['restartOnOutput']:
            out['warnings'].append(f'fieldAverage {name}: restartOnRestart/restartOnOutput is on, so every remesh '
                                   f'restart (a chunk) discards the average; set both to no for a run with remeshing')
        for f in fields:
            stem, dot, ext = f.partition('.')       # OpenFOAM names the mean of alpha.water alphaMean.water
            if os.path.isfile(os.path.join(tdir, f'{stem}Mean{dot}{ext}')) and f not in counters:
                out['warnings'].append(f'fieldAverage {name}: {f}Mean is in {time_name} but uniform/{name}Properties '
                                       f'has no counter for {f}; the average restarts with weight 0')
        out['objects'][name] = info
    return out


# ==========================================================================
# entry point
# ==========================================================================

def apply_after_transfer(old_case: str, cand_dir: str, time_name: str, old_mesh, new_mesh, cmap, report, *,
                         level: int = 1, coverage_min: float = 1.0, volume_mode: str = 'mean',
                         volume_rtol: float = 1e-6, sharpen_interface: bool = True,
                         wall_tol: Optional[float] = None) -> FieldRulesResult:
    """Run the rules on the candidate time directory ``cand_dir/<time_name>``.

    Reads the old fields from ``old_case`` (the directory ``transfer_case`` read: the live case, or the scratch copy
    of it). Sets ``report.field_rules`` to the result. Nothing is done when there is no replaced cell."""
    res = FieldRulesResult()
    report.field_rules = res
    res.interp = None
    if len(cmap.replaced_new) == 0:
        return res
    cdir = os.path.join(str(cand_dir), str(time_name))
    interp = T.shared_interpolator(old_mesh, new_mesh, cmap, level, coverage_min, volume_mode, volume_rtol)
    res.interp = interp       # shared with window_rules.inherit_cell_zones (one location pass per event)
    vof_rule(interp, old_case, cdir, time_name, report, res, sharpen=sharpen_interface, level=level)
    turbulence_rule(interp, cdir, report, res)
    average_rule(interp, old_case, cdir, time_name, report, res)
    res.wall = wall_y1_report(old_mesh, new_mesh, cmap, wall_tol)
    audit = average_audit(cand_dir, cand_dir, time_name)
    res.averages['audit'] = audit['objects']
    res.warnings.extend(audit['warnings'])
    report.warnings.extend(f'field rules: {w}' for w in res.warnings)
    T.clear_shared_interpolator()       # the event's interpolator lives on in ``res.interp`` only
    return res
