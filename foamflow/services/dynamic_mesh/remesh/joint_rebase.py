"""Re-baseline of an OpenFOAM 13 ``rigidBodyMotion`` joint chain at a moved configuration (WP3.1).

After a remesh event the new ``constant/polyMesh`` is the moved mesh, so every joint coordinate must be 0 there while the
body stays where it is. This module holds the kinematics of the joints (read from
``/opt/openfoam13/src/rigidBodyMotion/rigidBodyDynamics/joints/*``) and the algebra that turns a chain and its state
``q`` into an equivalent chain at ``q = 0``.

Conventions, all taken from the OpenFOAM 13 source
--------------------------------------------------
* A spatial transform ``(E, r)`` is the map ``p -> E (p - r)`` (parent coordinates to child coordinates). ``A & B`` is the
  composition "B first": ``(E_A E_B, r_B + E_B^T r_A)`` (``spatialTransform::operator&``).
* ``rigidBodyModel::join`` turns a ``composite`` joint of n joints into n bodies; ``XT`` sits on the first one, the others
  have identity. The body pose is ``X = J_n(q_n) & ... & J_1(q_1) & XT`` (``forwardDynamics``: ``Xlambda = J.X & XT``,
  ``X0 = Xlambda & X0[parent]``). The first joint in the list is the one next to the parent.
* ``Px/Py/Pz/Pa``: ``J.X = Xt(q a)`` = ``(I, q a)``. ``Rx/Ry/Rz/Ra``: ``J.X = Xr(a, q)`` = ``(Ra(a, -q), 0)``.
  ``Pxyz``: three translations. ``Rxyz``, ``Rzyx``, ``Ryxz``: Euler angles; their ``E`` equals the product of three
  single-axis rotations in the order of the type name read from the right (``Rzyx`` = Rz, Ry, Rx as joints 1..3 with the
  coordinates in order), which ``tests/test_remesh_joint_rebase.py`` checks against the tensors in the OpenFOAM source.
  ``Rs`` (spherical): ``E = R(unit quaternion of q)^T``, ``q`` the vector part. ``floating`` = composite(``Pxyz``,
  ``Rzyx``).
* The solver integrates a spherical joint as ``Q_new = Q_old (x) dQ(dq)`` (``rigidBodySolver::correctQuaternionJoints``),
  a right-multiplication, so absorbing ``Q_old`` into ``XT`` and restarting from the identity continues the same path.

The re-baseline
---------------
Write ``q = q0 + d``. Every joint with a one-parameter group (P, R) obeys ``J(q0 + d) = J(d) & J(q0)`` and a spherical
joint ``J(Q0 (x) dQ) = J(dQ) & J(Q0)``. With ``C_k = J_k(q0_k)`` and ``D_k = C_n & ... & C_{k+1}``::

    X(q0 + d) = J_n(d_n) & (D_{n-1} J_{n-1}(d_{n-1}) D_{n-1}^-1) & ... & (D_1 J_1(d_1) D_1^-1) & (C_n & ... & C_1 & XT)

so the new chain starts at ``q = 0`` with ``XT' = X(q0)`` and joint k keeps its kind but is conjugated by ``D_k``:

* a translation axis ``a`` becomes ``E_D a`` (a translation is not affected by the translation part of ``D``);
* a rotation axis ``a`` becomes ``E_D a``, and this is a rotation about the joint origin only if ``r_D`` is parallel to
  ``a`` (``E (R - I) r_D = 0``); otherwise the chain cannot be written with OpenFOAM joints and the re-baseline is refused;
* a spherical joint becomes a spherical joint whose state is ``E_D q``, ``E_D qDot`` (needs ``r_D = 0``).

Coordinates and their rates ``d``, ``qDot``, ``qDdot`` are the same quantities in the new chain, except for a run of
translation joints whose rotated axes stay inside the span of the run: those keep their types and ``qDot`` is mapped
with ``M_jk = a_j . E_D a_k`` (this is what the single-rotation re-baseline always did). Joints whose axis changes are
rewritten as ``Pa`` / ``Ra`` (``Px`` ... when the new axis is still a positive coordinate axis), so a chain of any
joints OpenFOAM 13 accepts, except those that depend on time or on another joint's coordinate (``rotating``,
``function``, ``functionDot``), can be re-based. Those are refused with a message.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional

import numpy as np

TOL = 1e-12

_AXES = {'x': (1.0, 0.0, 0.0), 'y': (0.0, 1.0, 0.0), 'z': (0.0, 0.0, 1.0)}
_EULER = {'Rxyz': 'xyz', 'Rzyx': 'zyx', 'Ryxz': 'yxz'}     # joints 1..3 (see the module docstring)
_SIMPLE = {'Px': ('P', 'x'), 'Py': ('P', 'y'), 'Pz': ('P', 'z'), 'Rx': ('R', 'x'), 'Ry': ('R', 'y'), 'Rz': ('R', 'z')}


class JointRebaseError(Exception):
    """The chain (or its present state) cannot be re-based; the message is for the user."""


# -- transforms -----------------------------------------------------------------------

def rodrigues(axis, angle: float) -> np.ndarray:
    """OpenFOAM ``Ra(axis, angle)``: the standard right-handed rotation matrix."""
    a = np.asarray(axis, dtype=float)
    c, s = np.cos(angle), np.sin(angle)
    K = np.array([[0.0, -a[2], a[1]], [a[2], 0.0, -a[0]], [-a[1], a[0], 0.0]])
    return c * np.eye(3) + (1.0 - c) * np.outer(a, a) + s * K


def compose(A, B):
    """``spatialTransform::operator&``: (E_A E_B, r_B + r_A & E_B); B is applied first."""
    return A[0] @ B[0], B[1] + A[1] @ B[0]


IDENTITY = (np.eye(3), np.zeros(3))


def quat_from_vec(v) -> tuple:
    """``quaternion::unit(v)``: (w, v) with w = sqrt(1 - |v|^2)."""
    v = np.asarray(v, dtype=float)
    return float(np.sqrt(max(0.0, 1.0 - float(v @ v)))), v


def quat_R(q) -> np.ndarray:
    """``quaternion::R()`` (the standard active rotation matrix)."""
    w, v = q
    x, y, z = v
    return np.array([[w * w + x * x - y * y - z * z, 2 * (x * y - w * z), 2 * (x * z + w * y)],
                     [2 * (x * y + w * z), w * w - x * x + y * y - z * z, 2 * (y * z - w * x)],
                     [2 * (x * z - w * y), 2 * (y * z + w * x), w * w - x * x - y * y + z * z]])


def quat_mul(a, b) -> tuple:
    wa, va = a
    wb, vb = b
    return wa * wb - float(va @ vb), wa * vb + wb * va + np.cross(va, vb)


# -- the chain ------------------------------------------------------------------------

@dataclass
class Elem:
    """One elementary joint of a chain. kind: 'P' (translation along ``axis``), 'R' (rotation about ``axis``) or 'Q'
    (spherical, 3 coordinates). ``group`` names the OpenFOAM multi-DoF type this element came from ('Pxyz', 'Rzyx' ...)
    with ``slot`` its position in it, so an unchanged group is written back as the one type."""
    kind: str
    axis: Optional[np.ndarray] = None
    group: Optional[str] = None
    slot: int = 0

    @property
    def n(self) -> int:
        return 3 if self.kind == 'Q' else 1


def _vec(x) -> np.ndarray:
    v = np.array([float(t) for t in x], dtype=float)
    if v.shape != (3,) or not np.all(np.isfinite(v)):
        raise JointRebaseError(f'bad axis {x!r}')
    return v


def _unit_axis(x) -> np.ndarray:
    v = _vec(x)
    m = float(np.linalg.norm(v))
    if m == 0.0:
        raise JointRebaseError('a joint axis has zero length')
    return v / m


def refusal_reason(joint_type: str) -> str:
    """The reason the re-baseline refuses a joint type (the text ``parse_joint`` raises and the GUI shows before a run)."""
    return (f'joint type {joint_type!r} is not supported by the re-baseline (it depends on time or on another '
            'joint, or it is unknown), so moving-body remeshing cannot be used with it. Remove the remeshing, or '
            'use a prismatic, revolute or spherical joint.')


def parse_joint(jd) -> List[Elem]:
    """The elementary joints of a joint dictionary (``type`` plus ``joints`` for a composite, ``axis`` for Pa / Ra)."""
    if jd is None:
        return []
    if not hasattr(jd, 'get'):
        raise JointRebaseError(f'joint entry {jd!r} is not a dictionary')
    t = jd.get('type')
    if t == 'composite':
        out: List[Elem] = []
        for sub in jd.get('joints', []):
            out.extend(parse_joint(sub))
        return out
    if t == 'floating':
        return parse_joint({'type': 'composite', 'joints': [{'type': 'Pxyz'}, {'type': 'Rzyx'}]})
    if t in _SIMPLE:
        kind, ax = _SIMPLE[t]
        return [Elem(kind, np.array(_AXES[ax]))]
    if t in ('Pa', 'Ra'):
        if jd.get('axis') is None:
            raise JointRebaseError(f'joint {t} has no axis')
        return [Elem(t[0], _unit_axis(jd['axis']))]
    if t == 'Pxyz':
        return [Elem('P', np.array(_AXES[c]), 'Pxyz', i) for i, c in enumerate('xyz')]
    if t in _EULER:
        return [Elem('R', np.array(_AXES[c]), t, i) for i, c in enumerate(_EULER[t])]
    if t == 'Rs':
        return [Elem('Q')]
    raise JointRebaseError(refusal_reason(t))


def n_dof(elems: List[Elem]) -> int:
    return sum(e.n for e in elems)


def elem_transform(e: Elem, q) -> tuple:
    """``joint::jcalc`` X of one element for its coordinates ``q`` (a float, or the 3 vector parts of a spherical joint)."""
    if e.kind == 'P':
        return np.eye(3), e.axis * float(q)
    if e.kind == 'R':
        return rodrigues(e.axis, -float(q)), np.zeros(3)
    return quat_R(quat_from_vec(q)).T, np.zeros(3)


def chain_pose(elems: List[Elem], q, XT=IDENTITY) -> tuple:
    """``J_n(q_n) & ... & J_1(q_1) & XT`` for a state vector ``q`` laid out joint by joint."""
    X = (np.asarray(XT[0], dtype=float).reshape(3, 3), np.asarray(XT[1], dtype=float))
    i = 0
    for e in elems:
        qi = q[i] if e.n == 1 else np.asarray(q[i:i + 3], dtype=float)
        X = compose(elem_transform(e, qi), X)
        i += e.n
    if i != len(q):
        raise JointRebaseError(f'state has {len(q)} entries, joints define {i}')
    return X


# -- the re-baseline ------------------------------------------------------------------

@dataclass
class ChainRebase:
    elems: List[Elem]                 # the chain that applies after the re-baseline
    XT: tuple                         # the new transform (E, r)
    qDot: List[float]
    qDdot: Optional[List[float]]
    changed: bool                     # joint types / axes differ from the input (the joint block must be rewritten)
    notes: list = field(default_factory=list)


def _same(a, b) -> bool:
    return bool(np.allclose(a, b, atol=TOL, rtol=0.0))


def _is_identity(E) -> bool:
    return _same(E, np.eye(3))


def rebase_chain(elems: List[Elem], XT, q, qDot, qDdot=None) -> ChainRebase:
    """Re-baseline one body. ``XT`` = (E0, r0) of its first joint, ``q``/``qDot``/``qDdot`` the slices of its state.

    Raises ``JointRebaseError`` when the chain cannot be written with OpenFOAM joints at the new reference."""
    n = len(elems)
    q = [float(x) for x in q]
    if len(q) != n_dof(elems):
        raise JointRebaseError(f'q has {len(q)} entries for this body, its joints define {n_dof(elems)}')
    qd = [float(x) for x in qDot]
    qdd = None if qDdot is None else [float(x) for x in qDdot]
    idx, i = [], 0
    for e in elems:
        idx.append(slice(i, i + e.n))
        i += e.n
    C = [elem_transform(e, q[s][0] if e.n == 1 else np.array(q[s])) for e, s in zip(elems, idx)]
    E0 = np.asarray(XT[0], dtype=float).reshape(3, 3)
    r0 = np.asarray(XT[1], dtype=float)
    XT1 = (E0, r0)
    for c in C:
        XT1 = compose(c, XT1)
    # D_k = C_n & ... & C_{k+1}
    D = [None] * n
    acc = IDENTITY
    for k in range(n - 1, -1, -1):
        D[k] = acc
        acc = compose(acc, C[k])

    new = [Elem(e.kind, None if e.axis is None else e.axis.copy(), e.group, e.slot) for e in elems]
    qd_new, qdd_new = list(qd), (None if qdd is None else list(qdd))
    notes = []
    k = 0
    while k < n:
        e = elems[k]
        E_D, r_D = D[k]
        if e.kind == 'P':
            m = k
            while m + 1 < n and elems[m + 1].kind == 'P':
                m += 1
            run = list(range(k, m + 1))
            k = m + 1
            if _is_identity(E_D):
                continue
            A = np.array([elems[j].axis for j in run])
            rot = A @ E_D.T                                   # rows: rotated axes
            gram_ok = _same(A @ A.T, np.eye(len(run)))
            M = A @ E_D @ A.T                                 # M_jk = a_j . E_D a_k
            closed = gram_ok and _same(rot, M.T @ A)            # E_D a_k lies in the span of the run
            if closed:
                for vec in (qd_new, qdd_new):
                    if vec is None:
                        continue
                    old = np.array([vec[j] for j in run])
                    res = M @ old
                    for t, j in enumerate(run):
                        vec[j] = float(res[t])
                notes.append(f'translation run {run}: velocities mapped, types kept')
            else:
                for t, j in enumerate(run):
                    new[j].axis = rot[t]
                    new[j].group = None
                notes.append(f'translation run {run}: axes rotated')
            continue
        if e.kind == 'R':
            if np.linalg.norm(np.cross(e.axis, r_D)) > 1e-12 * (1.0 + np.linalg.norm(r_D)):
                raise JointRebaseError(
                    f'rotation joint {k + 1} turns about an axis that moves with a later translation joint '
                    'that is not along it; the OpenFOAM joint chain cannot express that at a new reference '
                    '(not supported)')
            if not _is_identity(E_D):
                new[k].axis = E_D @ e.axis
                new[k].group = None
            k += 1
            continue
        # spherical
        if np.linalg.norm(r_D) > 1e-12:
            raise JointRebaseError('a spherical joint is followed by a translation joint with a non-zero coordinate; '
                                   'the chain cannot be re-based (not supported)')
        if not _is_identity(E_D):
            s = idx[k]
            for vec in (qd_new, qdd_new):
                if vec is None:
                    continue
                vec[s] = [float(x) for x in E_D @ np.array(vec[s])]
        k += 1

    # An Euler or Pxyz group is written back as its type only when every member kept its axis; a partly changed
    # group is written as single joints.
    groups = {}
    for j, (a, b) in enumerate(zip(elems, new)):
        if a.group:
            groups.setdefault((a.group, id_of_group(elems, j)), []).append(j)
    for (g, _), members in groups.items():
        if not all(_same(elems[j].axis, new[j].axis) and new[j].group == g for j in members):
            for j in members:
                new[j].group = None
    changed = any(not _same(a.axis, b.axis) if a.axis is not None else False for a, b in zip(elems, new)) or \
        any(a.group != b.group for a, b in zip(elems, new))
    return ChainRebase(new, XT1, qd_new, qdd_new, changed, notes)


def id_of_group(elems: List[Elem], j: int) -> int:
    """Index of the first element of the group element ``j`` belongs to (slot counts back to it)."""
    return j - elems[j].slot


# -- dictionary text ------------------------------------------------------------------

def _fmt(x: float) -> str:
    return f'{float(x) + 0.0:.15g}'


def _axis_type(kind: str, axis: np.ndarray):
    """(type word, needs axis entry): the plain coordinate type when the axis is exactly +x, +y or +z."""
    for c, v in _AXES.items():
        if _same(axis, np.array(v)):
            return kind + c, False
    return kind + 'a', True


def joint_entries(elems: List[Elem]) -> List[dict]:
    """The joint dictionaries, one per OpenFOAM joint, of a chain (multi-DoF groups written back as their type)."""
    out, j, n = [], 0, len(elems)
    while j < n:
        e = elems[j]
        if e.kind == 'Q':
            out.append({'type': 'Rs'})
            j += 1
        elif e.group:
            size = 3
            out.append({'type': e.group})
            j += size
        else:
            t, needs = _axis_type(e.kind, e.axis)
            d = {'type': t}
            if needs:
                d['axis'] = [float(x) for x in e.axis]
            out.append(d)
            j += 1
    return out


def format_joint_block(elems: List[Elem], indent: str = '    ') -> str:
    """``joint { ... }`` text for a body, composite when it has several joints."""
    def one(d: dict, ind: str) -> str:
        s = f'type {d["type"]};'
        if 'axis' in d:
            s += ' axis (' + ' '.join(_fmt(x) for x in d['axis']) + ');'
        return ind + '{ ' + s + ' }'
    ents = joint_entries(elems)
    if len(ents) == 1:
        d = ents[0]
        lines = [indent + 'joint', indent + '{', indent + '    type ' + d['type'] + ';']
        if 'axis' in d:
            lines.append(indent + '    axis (' + ' '.join(_fmt(x) for x in d['axis']) + ');')
        lines.append(indent + '}')
        return '\n'.join(lines)
    lines = [indent + 'joint', indent + '{', indent + '    type composite;', indent + '    joints', indent + '    (']
    lines += [one(d, indent + '        ') for d in ents]
    lines += [indent + '    );', indent + '}']
    return '\n'.join(lines)


def _match_brace(text: str, start: int) -> int:
    """Index just past the ``}`` that closes the ``{`` at ``text[start]``."""
    depth = 0
    for i in range(start, len(text)):
        c = text[i]
        if c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                return i + 1
    raise JointRebaseError('unbalanced braces in dynamicMeshDict')


def replace_joint_block(text: str, body: str, elems: List[Elem]) -> str:
    """``text`` with the ``joint { ... }`` of ``body`` rewritten for ``elems``."""
    m = re.search(r'\b' + re.escape(body) + r'\b\s*\{', text)
    if m is None:
        raise JointRebaseError(f'body {body}: not found in dynamicMeshDict')
    b0 = m.end() - 1
    b1 = _match_brace(text, b0)
    inner = text[b0:b1]
    jm = re.search(r'(?m)^([ \t]*)joint\s*\{', inner)
    if jm is None:
        raise JointRebaseError(f'body {body}: no joint block to rewrite')
    j0 = jm.end() - 1
    j1 = _match_brace(inner, j0)
    block = format_joint_block(elems, jm.group(1)).lstrip(' \t')
    inner = inner[:jm.start() + len(jm.group(1))] + block + inner[j1:]
    return text[:b0] + inner + text[b1:]
