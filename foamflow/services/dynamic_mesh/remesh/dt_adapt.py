"""Time step after a remesh event, adapted to the rebuilt cells (WORLD_CLASS_PLAN WP1.7).

A rebuilt window can hold cells much smaller than the cells it replaced (a refined gap, thin layers), so the Courant
number of the first steps after the event can exceed everything the run had before. The solver's own
``adjustTimeStep`` would cut the step only after it has computed a Courant number from the restart; a fixed step is
never cut at all. With the setting ``dtAfterEvent courant`` the driver scales the step before the restart.

Definition (the one of OpenFOAM's ``CourantNo.H``): Co_c = 0.5 * sum_f |phi_f| * dt / V_c over the faces of cell c.
phi is the volumetric flux of the candidate when the case writes one, otherwise phi_f = (w U_P + (1 - w) U_N) . S_f
with the linear weights of the mesh. Faces on patches are left out (the window is bounded away from far-field
boundaries; a wall or a moving wall carries no flux through it in the relative frame).

Target: ``maxCo`` of the controlDict when ``adjustTimeStep`` is on (what the solver will enforce anyway, so the first
step already satisfies it); otherwise the largest Courant number the run had before the event on the same fields (the
rebuilt cells must not be more demanding than the run already was). The factor is ``min(1, target / Co_rebuilt)``: the
step is never increased (``adjustTimeStep`` raises it again at its own pace). With adjustTimeStep off the reduced step
stays for the rest of the run, like a step halving of the recovery ladder.

The value is applied to ``deltaT`` (and ``maxDeltaT`` when it exceeds it) of the controlDict, and to ``deltaT`` of
``<time>/uniform/time`` (``deltaT0``, the step already taken, is left), which is where an ``adjustTimeStep`` restart
reads its first step from.
Pure numpy; the geometry comes from transfer.py.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from foamflow.services.dynamic_mesh.remesh import transfer as T


@dataclass
class CourantResult:
    co: np.ndarray                 # per cell
    source: str                    # 'phi' | 'U'
    dt: float

    def max(self, cells=None) -> float:
        c = self.co if cells is None else self.co[np.asarray(cells, dtype=np.int64)]
        return float(c.max()) if c.size else 0.0


@dataclass
class DtPlan:
    factor: float = 1.0
    co_rebuilt: float = 0.0
    co_target: float = 0.0
    basis: str = ''                # 'maxCo' | 'before' | ''
    co_before: float = 0.0
    dt: float = 0.0
    new_dt: float = 0.0
    source: str = ''
    note: str = ''

    def as_record(self) -> dict:
        return {'dt_factor': round(self.factor, 6), 'dt_courant_rebuilt': self.co_rebuilt,
                'dt_courant_target': self.co_target, 'dt_courant_before': self.co_before, 'dt_basis': self.basis,
                'dt_current': self.dt, 'dt_new': self.new_dt, 'dt_flux_source': self.source, 'dt_note': self.note}


def _face_weights(mesh, g):
    """Linear interpolation weight of the owner value on the internal faces (OpenFOAM's surfaceInterpolation)."""
    nI = mesh.nInternalFaces
    own, nei = np.asarray(mesh.owner)[:nI], np.asarray(mesh.neighbour)
    n = g.Sf[:nI]
    dn = np.abs(np.einsum('ij,ij->i', n, g.Cf[:nI] - g.C[nei]))
    do = np.abs(np.einsum('ij,ij->i', n, g.Cf[:nI] - g.C[own]))
    tot = dn + do
    return np.where(tot > 0, dn / np.where(tot > 0, tot, 1.0), 0.5)


def courant_numbers(mesh, case_dir, time_name, dt: float, velocity_field: str = 'U', geom=None) -> CourantResult:
    """Courant number of every cell of `mesh` from the fields in `case_dir/time_name` (see module docstring)."""
    g = geom if geom is not None else T._geometry(mesh)
    nI, nC = mesh.nInternalFaces, mesh.nCells
    own, nei = np.asarray(mesh.owner)[:nI], np.asarray(mesh.neighbour)
    tdir = os.path.join(str(case_dir), str(time_name))
    flux, source = None, ''
    pp = os.path.join(tdir, 'phi' if velocity_field == 'U' else 'phi' + velocity_field[1:])
    if os.path.isfile(pp):
        try:
            ff = T.read_field_file(pp)
            dims = T._dims(ff)
            if ff.kind[0] == 'surface' and ff.ncomp == 1 and ff.values is not None and ff.values.shape[0] >= nI \
                    and len(dims) >= 3 and dims[0] == 0.0 and dims[1] == 3.0 and dims[2] == -1.0:
                flux, source = np.asarray(ff.values, float)[:nI, 0], 'phi'
        except (OSError, ValueError, T.FieldFormatError):
            flux = None
    if flux is None:
        uf = T.read_field_file(os.path.join(tdir, velocity_field))
        if uf.ncomp != 3:
            raise ValueError(f'{velocity_field} is not a vector field')
        if uf.uniform is not None:
            U = np.tile(uf.uniform, (nC, 1))
        elif uf.values.shape[0] == nC:
            U = uf.values
        else:
            raise ValueError(f'{velocity_field}: {uf.values.shape[0]} values for {nC} cells')
        w = _face_weights(mesh, g)[:, None]
        flux = np.einsum('ij,ij->i', w * U[own] + (1.0 - w) * U[nei], g.Sf[:nI])
        source = 'U'
    s = np.bincount(own, np.abs(flux), nC) + np.bincount(nei, np.abs(flux), nC)
    co = 0.5 * s * float(dt) / np.where(g.V > 0, g.V, np.inf)
    return CourantResult(co, source, float(dt))


def factor_for(co_rebuilt: float, co_target: float) -> float:
    """min(1, target / Co): the step only ever shrinks."""
    if not (co_rebuilt > 0.0) or not (co_target > 0.0) or co_rebuilt <= co_target:
        return 1.0
    return float(co_target / co_rebuilt)


def control_dict_dt(case_dir) -> tuple:
    """(deltaT, adjustTimeStep on?, maxCo or None, maxDeltaT or None) of the case's controlDict."""
    from foamflow.services.dynamic_mesh.remesh.wsl_runner import get_entry, is_yes
    text = _read(os.path.join(str(case_dir), 'system', 'controlDict'))
    num = lambda k: (lambda v: float(v) if v not in (None, '') else None)(get_entry(text, k))
    return (num('deltaT') or 0.0, is_yes(get_entry(text, 'adjustTimeStep')), num('maxCo'), num('maxDeltaT'))


def plan_after_event(old_mesh, new_mesh, cell_map, old_case_dir, new_case_dir, time_name, *, control_case_dir,
                     velocity_field: str = 'U', old_geom=None, new_geom=None) -> DtPlan:
    """Courant numbers of the old fields (whole old mesh) and of the transferred fields on the rebuilt cells,
    and the step factor that brings the rebuilt cells under the target. Raises on unreadable fields."""
    dt, adjust, max_co, _ = control_dict_dt(control_case_dir)
    plan = DtPlan(dt=dt, new_dt=dt)
    if dt <= 0.0:
        plan.note = 'controlDict has no positive deltaT'
        return plan
    new = courant_numbers(new_mesh, new_case_dir, time_name, dt, velocity_field, new_geom)
    plan.source = new.source
    plan.co_rebuilt = new.max(cell_map.replaced_new)
    try:
        before = courant_numbers(old_mesh, old_case_dir, time_name, dt, velocity_field, old_geom).max()
    except (OSError, ValueError, T.FieldFormatError) as exc:
        before = 0.0
        plan.note = f'Courant number before the event unavailable ({str(exc)[:80]})'
    plan.co_before = before
    if adjust and max_co:
        plan.co_target, plan.basis = float(max_co), 'maxCo'
    elif before > 0.0:
        plan.co_target, plan.basis = float(before), 'before'
    else:
        plan.note = plan.note or 'no Courant target (no maxCo, no flow before the event)'
        return plan
    plan.factor = factor_for(plan.co_rebuilt, plan.co_target)
    plan.new_dt = dt * plan.factor
    return plan


# -- applying a factor ---------------------------------------------------------------------------
def _read(path):
    with open(path, encoding='utf-8', errors='replace', newline='') as fh:
        return fh.read()


def _write(path, text):
    from foamflow.services.dynamic_mesh.remesh.recovery import write_text_atomic
    write_text_atomic(path, text, '')      # FA-A61-1: temp + fsync + replace


_UNI_DT = re.compile(r'^(\s*deltaT(?![0-9A-Za-z])\s+)([-+0-9.eE]+)(\s*;)', re.M)


def apply_dt_factor(case_dir, factor: float, time_name: Optional[str] = None) -> float:
    """Scale deltaT by `factor` (< 1) in the controlDict (maxDeltaT is lowered when it is above the new step) and in
    `<time_name>/uniform/time`. Returns the new deltaT, or the unchanged one when factor >= 1."""
    from foamflow.services.dynamic_mesh.remesh.wsl_runner import get_entry, set_entry
    case_dir = str(case_dir)
    path = os.path.join(case_dir, 'system', 'controlDict')
    text = _read(path)
    dt = float(get_entry(text, 'deltaT') or 0.0)
    if not (0.0 < factor < 1.0) or dt <= 0.0:
        return dt
    new_dt = dt * factor
    text = set_entry(text, 'deltaT', new_dt)
    mx = get_entry(text, 'maxDeltaT')
    if mx is not None and float(mx) > new_dt:
        text = set_entry(text, 'maxDeltaT', new_dt)
    _write(path, text)
    if time_name:
        up = os.path.join(case_dir, str(time_name), 'uniform', 'time')
        if os.path.isfile(up):
            ut = _read(up)
            _write(up, _UNI_DT.sub(lambda m: m.group(1) + repr(float(m.group(2)) * factor) + m.group(3), ut))
    return new_dt
