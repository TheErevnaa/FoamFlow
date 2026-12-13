"""Added-mass-aware relaxation of the fluid-body coupling of a light free body (WP3.4, open item 14).

A free rigid body in a fluid is advanced by an iteration inside every time step: the body acceleration ``a`` gives the
mesh motion, the fluid pressure on the body gives a new acceleration. When the body is light the fluid force depends on
the acceleration itself (added mass ``m_a``), the iteration map has slope ``-r`` with ``r = m_a / m`` and the plain
iteration (relaxation 1) alternates in sign and grows when ``r > 1`` (Causin, Gerbeau and Nobile 2005, partitioned
fluid-structure coupling). With the relaxation of ``rigidBodyMotion`` (``accelerationRelaxation`` w: the new
acceleration is ``w a_new + (1 - w) a_prev``) the changes between successive iterates are multiplied by

    factor(w) = 1 - w k ,        k = 1 + r              (the model of this module)

so the iteration converges for ``0 < w < 2 / k`` and a single iteration reaches the fixed point at ``w = 1 / k``. ``k``
is measured, not assumed: ``coupling_stiffness(factor, w) = (1 - factor) / w`` from the body accelerations the solver
prints for the outer iterations of a step. The relaxation recommended after a measured divergence is
``recommended_relaxation``; the runner applies it to the case once, before it falls back to halving the time step
(``wsl_runner.WslSolverRunner.relax_added_mass``).

Sphere: ``r = (1/2) rho_f / rho_p``; infinite cylinder (2D): ``r = rho_f / rho_p`` (free fluid; a wall and a thin mesh
band raise it, which is why the measured value is used).

Whether the one-parameter model describes the solver is itself measured (tests, ``run_contact --mode light``): the
report states the fit and where it fails.
"""
from __future__ import annotations

import math
import re
from typing import Optional

from foamflow.services.dynamic_mesh.remesh.driver import _BODY_ACC

SAFETY = 0.8                    # recommended relaxation = SAFETY / k
MIN_RELAXATION = 0.05
FLOOR_FACTOR = 0.2              # a measured |factor| below this is a converging iteration: nothing to change


def added_mass_ratio_theory(shape: str, rho_fluid: float, rho_body: float) -> float:
    """r = m_a / m of a body in free fluid: sphere 1/2 rho_f/rho_p; 2D cylinder rho_f/rho_p."""
    if rho_body <= 0.0:
        raise ValueError('body density must be positive')
    coeff = {'sphere': 0.5, 'cylinder': 1.0}[shape]
    return coeff * rho_fluid / rho_body


def stable_limit(k: float) -> float:
    """Relaxations below this converge: ``2 / k``."""
    return 2.0 / k


def recommended_relaxation(k: float, current: float = 1.0, safety: float = SAFETY,
                           floor: float = MIN_RELAXATION) -> float:
    """``safety / k`` (at most ``current``, at least ``floor``, by default ``MIN_RELAXATION``): contraction
    ``1 - safety`` per iteration."""
    return max(floor, min(current, safety / k))


def coupling_stiffness(factor: float, relaxation: float) -> float:
    """k from a measured iterate factor at the relaxation used: ``(1 - factor) / w``."""
    return (1.0 - factor) / relaxation


def predicted_factor(k: float, relaxation: float) -> float:
    return 1.0 - relaxation * k


def iteration_factors(log_text: str) -> list:
    """Per time step with three or more outer iterations: the projection of the last change of the body acceleration
    on the one before it, ``(d2 . d1) / (d1 . d1)`` (negative: sign flip; magnitude above 1: growing)."""
    out = []
    for block in re.split(r'(?m)^Time = ', log_text)[1:]:
        its = []
        for it in re.split(r'(?m)^PIMPLE: Iteration ', block)[1:]:
            v = [float(x) for m in _BODY_ACC.finditer(it) for x in m.groups()]
            if v:
                its.append(v)
        if len(its) < 3 or not (len(its[-1]) == len(its[-2]) == len(its[-3])):
            continue
        d1 = [b - a for a, b in zip(its[-3], its[-2])]
        d2 = [b - a for a, b in zip(its[-2], its[-1])]
        n1 = sum(x * x for x in d1)
        if n1 > 0.0:
            out.append(sum(a * b for a, b in zip(d1, d2)) / n1)
    return out


def median_factor(log_text: str, last: int = 8) -> Optional[float]:
    f = iteration_factors(log_text)[-last:]
    if not f:
        return None
    f = sorted(f)
    return f[len(f) // 2]


def advice(log_text: str, relaxation: float, floor: float = MIN_RELAXATION) -> Optional[dict]:
    """None when the iteration converges (|factor| below ``FLOOR_FACTOR`` or no usable log) else
    ``{'factor', 'k', 'recommended', 'stable_below'}``; ``recommended`` is never below ``floor``."""
    rho = median_factor(log_text)
    if rho is None or abs(rho) < FLOOR_FACTOR:
        return None
    k = coupling_stiffness(rho, relaxation)
    if not math.isfinite(k) or k <= 0.0:
        return None
    return dict(factor=rho, k=k, recommended=recommended_relaxation(k, relaxation, floor=floor), stable_below=stable_limit(k))


def relaxation_of(dynamic_mesh_dict_text: str) -> float:
    m = re.search(r'(?m)^\s*accelerationRelaxation\s+([-+0-9.eE]+)\s*;', dynamic_mesh_dict_text)
    return float(m.group(1)) if m else 1.0


def set_relaxation(dynamic_mesh_dict_text: str, value: float) -> str:
    """The text with ``accelerationRelaxation`` set (added next to ``nIter``/``solver`` when absent)."""
    entry = f'accelerationRelaxation {value:.6g};'
    if re.search(r'(?m)^(\s*)accelerationRelaxation\s+[^;]+;', dynamic_mesh_dict_text):
        return re.sub(r'(?m)^(\s*)accelerationRelaxation\s+[^;]+;', lambda m: m.group(1) + entry, dynamic_mesh_dict_text, 1)
    m = re.search(r'(?m)^(\s*)rho\s+[^;]+;', dynamic_mesh_dict_text)
    if m:
        return dynamic_mesh_dict_text[:m.end()] + '\n' + m.group(1) + entry + dynamic_mesh_dict_text[m.end():]
    raise ValueError('dynamicMeshDict has no rigidBodyMotion coefficients to add accelerationRelaxation to')
