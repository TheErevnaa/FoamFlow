"""Case-level rules of a remesh window: zones, special patches, function objects and histories (WP4.5, WP4.6).

Qt-free. Nothing here runs a solver. The hooks that call it are listed in ``_logs/REPORT_physics.md``:

* ``RealRemeshSteps.extract``    -> ``window_audit``      (stop named ``boundary:`` before the backend is called);
* ``RealRemeshSteps.assemble``   -> ``user_face_zones`` / ``verify_face_zones`` (retained faceZones are written);
* ``RealRemeshSteps.transfer``   -> ``inherit_cell_zones`` (user cellZones survive the rebuild), ``audit_references``
  (a zone or patch a case file names must exist in the candidate), ``probe_report``;
* ``RemeshDriver`` (accept / undo) -> ``mark_event`` / ``unmark_event`` (event ledger beside the histories).

Special patches in a window
---------------------------
The rebuild hands the window's boundary faces to the mesher as a surface per patch; whatever the mesher writes on that
surface is named after the patch and keeps its type (``assemble.merge``). That is right for a patch with no partner:
walls, inlets, outlets, symmetry and wedge planes (the new faces lie on the same plane). It is wrong for a patch whose
faces are paired with faces elsewhere: ``cyclic*`` (the two halves must match face for face under the transform),
``mapped*`` (sampling is by patch face index), ``processor*`` (the decomposition is for the old faces) and patches with
a ``neighbourPatch`` (baffles). A window that owns faces on one of those stops with a ``boundary:`` named stop that
names the patch, its kind and the number of faces. Faces of a faceZone inside the window stop the same way (a zone of
faces cannot be rebuilt by volume meshing). cellZones are inherited (``inherit_cell_zones``).
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from foamflow.services.dynamic_mesh.remesh import transfer as T
from foamflow.services.dynamic_mesh.remesh.contracts import ZoneSet

REMESH_ZONE_NAMES = {ZoneSet.BUFFER_CELLZONE, ZoneSet.INNER_FACEZONE, ZoneSet.OUTER_FACEZONE}
REMESH_ZONE_PREFIXES = ('protected_',)
EVENT_LEDGER = os.path.join('postProcessing', 'remeshEvents', 'events.dat')


def is_remesh_zone(name: str) -> bool:
    return name in REMESH_ZONE_NAMES or name.startswith(REMESH_ZONE_PREFIXES)


def truthy(v) -> bool:
    return str(v).strip().lower() in ('yes', 'true', 'on', 'y', 't', '1') if v is not None else False


# ==========================================================================
# tolerant dictionary scanning (function objects hold lists with braces that the plain parser cannot read)
# ==========================================================================

def _strip(text: str) -> str:
    text = re.sub(r'/\*.*?\*/', ' ', text, flags=re.S)
    return re.sub(r'//[^\n]*', '', text)


def _match(text: str, i: int, open_c: str, close_c: str) -> int:
    """Index just past the bracket that closes the one at text[i]."""
    depth = 0
    for j in range(i, len(text)):
        if text[j] == open_c:
            depth += 1
        elif text[j] == close_c:
            depth -= 1
            if depth == 0:
                return j + 1
    return len(text)


def top_level(block: str) -> dict:
    """{key: str} for ``key value;`` statements and {key: {'__raw__': text}} for ``key { ... }`` at depth 0.

    ``key ( ... )`` lists are returned raw. Good enough for the keys the rules read (type, patches, locations...)."""
    out, i, n = {}, 0, len(block)
    while i < n:
        m = re.compile(r'\s*("[^"]*"|[^\s{};()]+)').match(block, i)
        if not m:
            i += 1
            continue
        key, j = m.group(1).strip('"'), m.end()
        k = re.compile(r'\s*').match(block, j).end()
        c = block[k:k + 1]
        if c == '{':
            e = _match(block, k, '{', '}')
            out[key] = {'__raw__': block[k + 1:e - 1]}
            i = e
        elif c == '(':
            e = _match(block, k, '(', ')')
            tail = re.compile(r'\s*;?').match(block, e).end()
            out[key] = block[k:e]
            i = tail
        else:
            e = block.find(';', j)
            e = n if e < 0 else e
            out[key] = block[j:e].strip()
            i = e + 1
    return out


def functions(case_dir: str) -> dict:
    """{function object name: {'__raw__': text, 'type': str, ...top-level keys}} of system/controlDict."""
    path = os.path.join(str(case_dir), 'system', 'controlDict')
    if not os.path.isfile(path):
        return {}
    with open(path, encoding='utf-8', errors='replace') as fh:
        text = _strip(fh.read())
    m = re.search(r'(?m)^\s*functions\s*([{(])', text)
    if not m:
        return {}
    o = m.end() - 1
    body = text[o + 1:_match(text, o, '{' if text[o] == '{' else '(', '}' if text[o] == '{' else ')') - 1]
    out = {}
    for name, v in top_level(body).items():
        if isinstance(v, dict):
            d = top_level(v['__raw__'])
            d['__raw__'] = v['__raw__']
            d['type'] = str(d.get('type', '')).strip('"')
            out[name] = d
    return out


def function_objects(case_dir: str, ftype: str) -> dict:
    return {n: d for n, d in functions(case_dir).items() if d.get('type') == ftype}


# ==========================================================================
# patches and zones of a window
# ==========================================================================

KEEP_KINDS = ('symmetry', 'plain', 'ours')
STOP_KINDS = ('cyclic', 'mapped', 'processor', 'baffle')


def classify_patch(p) -> str:
    """'cyclic' | 'processor' | 'mapped' | 'baffle' | 'symmetry' | 'ours' | 'plain' for a boundary patch."""
    t = (p.type or '').lower()
    ent = {str(k).lower() for k in (p.entries or {})}
    if t.startswith('nonconformal'):
        return 'ours'
    if t.startswith('processor'):
        return 'processor'
    if t.startswith('cyclic'):
        return 'cyclic'
    if 'mapped' in t or 'samplemode' in ent:
        return 'mapped'
    if 'neighbourpatch' in ent:
        return 'baffle'
    if t in ('symmetry', 'symmetryplane', 'wedge', 'empty'):
        return 'symmetry'
    return 'plain'


@dataclass
class WindowAudit:
    touched: dict = field(default_factory=dict)       # patch -> (kind, faces owned by window cells)
    zone_faces: dict = field(default_factory=dict)    # faceZone -> faces of the zone on window cells
    stop: str = ''                                    # '' or the named-stop text ('boundary: ...')

    @property
    def ok(self) -> bool:
        return not self.stop


def window_audit(mesh, cells, time_name: str = '', body_patches=()) -> WindowAudit:
    """Which special patches and face zones the window owns faces on; ``stop`` names the first that cannot be rebuilt."""
    a = WindowAudit()
    inwin = np.zeros(mesh.nCells, dtype=bool)
    inwin[np.asarray(cells, dtype=np.int64)] = True
    own, nei = np.asarray(mesh.owner), np.asarray(mesh.neighbour)
    for p in mesh.patches:
        if not p.nFaces or p.name in body_patches:
            continue
        kind = classify_patch(p)
        if kind in ('plain', 'ours'):
            continue
        n = int(inwin[own[p.startFace:p.startFace + p.nFaces]].sum())
        if n:
            a.touched[p.name] = (kind, n)
    nI = nei.size
    for name, (fz, _) in mesh.faceZones.items():
        if is_remesh_zone(name):
            continue
        fz = np.asarray(fz, dtype=np.int64)
        hit = inwin[own[fz]].copy()
        internal = fz < nI
        hit[internal] |= inwin[nei[fz[internal]]]
        if hit.any():
            a.zone_faces[name] = int(hit.sum())
    t = f' at t={time_name}' if time_name else ''
    for name, (kind, n) in a.touched.items():
        if kind in STOP_KINDS:
            a.stop = (f"boundary: the remesh window{t} owns {n} faces of the {kind} patch '{name}' "
                      f"(type {mesh.patch(name).type}); its faces are paired with faces elsewhere and cannot be "
                      f"rebuilt by volume meshing. Keep the body further from it or remove the pairing")
            return a
    for name, n in a.zone_faces.items():
        a.stop = (f"boundary: the remesh window{t} contains {n} faces of the faceZone '{name}'; a zone of faces "
                  f"cannot be rebuilt by volume meshing. Keep the body further from it")
        return a
    return a


# ---- cell zones ------------------------------------------------------------

def inherit_cell_zones(old_mesh, new_mesh, cmap, interp, min_fraction: float = 0.5) -> dict:
    """User cellZones on the new mesh: retained cells keep their zones; a rebuilt cell joins a zone when at least
    ``min_fraction`` of its volume lies in cells of that zone (the region operator's samples, no conservation fix-up).

    Returns {'zones': {name: sorted new cell ids}, 'volume': {name: {old, new}}}; remesh zones are not touched."""
    from foamflow.services.dynamic_mesh.remesh import transfer as _t
    zones, vol = {}, {}
    go, gn = interp.go, interp.gn
    for name, ids in old_mesh.cellZones.items():
        if is_remesh_zone(name):
            continue
        ids = np.asarray(ids, dtype=np.int64)
        ind = np.zeros(old_mesh.nCells)
        ind[ids] = 1.0
        member = np.zeros(new_mesh.nCells, dtype=bool)
        member[cmap.retained_new] = ind[cmap.retained_old] > 0.5
        if interp.nrep:
            frac = interp.apply(ind, None, conservative=False)
            member[cmap.replaced_new] = frac[cmap.replaced_new] >= min_fraction
        new_ids = np.flatnonzero(member)
        zones[name] = new_ids
        vol[name] = {'old': float(go.V[ids].sum()), 'new': float(gn.V[new_ids].sum())}
    return {'zones': zones, 'volume': vol}


def write_inherited_zones(cand_dir: str, new_mesh, inherited: dict) -> list:
    """Add the inherited user cellZones to the candidate's zone files (remesh zones kept); returns the names."""
    from foamflow.services.dynamic_mesh.remesh.polymesh_io import write_zones
    if not inherited['zones']:
        return []
    merged = {**{k: np.asarray(v, dtype=np.int64) for k, v in new_mesh.cellZones.items()},
              **inherited['zones']}
    new_mesh.cellZones = merged
    write_zones(os.path.join(str(cand_dir), 'constant', 'polyMesh'), cellZones=merged)
    return sorted(inherited['zones'])


# ---- face zones --------------------------------------------------------------

def user_face_zones(mesh) -> dict:
    """User faceZones of ``mesh`` whose faces are all internal (their ids survive coupling), remesh zones removed."""
    nI = mesh.nInternalFaces
    out = {}
    for name, (fz, fl) in mesh.faceZones.items():
        if is_remesh_zone(name):
            continue
        fz = np.asarray(fz, dtype=np.int64)
        if fz.size and fz.max() < nI:
            out[name] = (fz, np.asarray(fl, dtype=bool))
    return out


def verify_face_zones(before, after, zones: dict) -> tuple:
    """(kept, dropped names): a zone is kept when every face has the same point set in ``after`` as in ``before``."""
    kept, dropped = {}, []
    for name, (fz, fl) in zones.items():
        ok = fz.max(initial=-1) < after.nFaces and all(
            sorted(map(int, before.faces[int(f)])) == sorted(map(int, after.faces[int(f)])) for f in fz)
        if ok:
            kept[name] = (fz, fl)
        else:
            dropped.append(name)
    return kept, dropped


# ---- references ---------------------------------------------------------------

_REF_FILES_SKIP = ('polyMesh', 'triSurface', 'geometry')


def zone_references(case_dir: str) -> dict:
    """{'cellZone': {name: [files]}, 'faceZone': {...}} named by case files (fvModels, MRFProperties, fvConstraints,
    controlDict function objects...). Read only."""
    refs = {'cellZone': {}, 'faceZone': {}}
    for sub in ('constant', 'system'):
        root = os.path.join(str(case_dir), sub)
        if not os.path.isdir(root):
            continue
        for dp, dn, fn in os.walk(root):
            dn[:] = [d for d in dn if d not in _REF_FILES_SKIP]
            for f in fn:
                path = os.path.join(dp, f)
                try:
                    if os.path.getsize(path) > 2_000_000:
                        continue
                    with open(path, encoding='utf-8', errors='replace') as fh:
                        text = _strip(fh.read())
                except OSError:
                    continue
                rel = os.path.relpath(path, str(case_dir)).replace('\\', '/')
                for kind in ('cellZone', 'faceZone'):
                    for m in re.finditer(r'(?m)^\s*%s\s+"?([\w.\-]+)"?\s*;' % kind, text):
                        refs[kind].setdefault(m.group(1), []).append(rel)
                    for m in re.finditer(r'(?m)^\s*%ss\s*\(([^)]*)\)' % kind, text):
                        for nm in re.findall(r'"?([\w.\-]+)"?', m.group(1)):
                            refs[kind].setdefault(nm, []).append(rel)
    return refs


def audit_references(case_dir: str, mesh) -> list:
    """Errors: a zone named by a case file that the mesh does not have (the solver would stop on it)."""
    refs = zone_references(case_dir)
    errs = []
    for name, files in sorted(refs['cellZone'].items()):
        if name not in mesh.cellZones:
            errs.append(f"cellZone '{name}' named in {sorted(set(files))[0]} is missing from the rebuilt mesh")
    for name, files in sorted(refs['faceZone'].items()):
        if name not in mesh.faceZones:
            errs.append(f"faceZone '{name}' named in {sorted(set(files))[0]} is missing from the rebuilt mesh")
    return errs


# ---- probes, sampled surfaces and patch lists --------------------------------------

_NUM = r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?'


def probe_points(raw: str) -> np.ndarray:
    pts = re.findall(r'\(\s*(%s)\s+(%s)\s+(%s)\s*\)' % (_NUM, _NUM, _NUM), raw or '')
    return np.array(pts, dtype=float).reshape(-1, 3)


def probe_report(case_dir: str, old_mesh, new_mesh) -> dict:
    """Probes (``probeLocations``) located in the old and the new mesh; patch lists of function objects resolved.

    Returns {'probes': {fo: [{point, cell_old, cell_new, shift}]}, 'patch_lists': {fo: [unmatched patterns]},
    'errors': [...]}. ``shift`` = distance between the two cell centres / the new cell's size: the sampled value
    changes by the cell-to-cell difference when it is not 0. A probe that was inside the old mesh and is outside the
    new one is an error."""
    out = {'probes': {}, 'patch_lists': {}, 'errors': []}
    go, gn = T._geometry(old_mesh), T._geometry(new_mesh)
    names = [p.name for p in new_mesh.patches]
    for fo, d in functions(case_dir).items():
        raw = d.get('__raw__', '')
        if d.get('type') == 'probes':
            pts = probe_points(d.get('probeLocations', ''))
            if not pts.size:
                continue
            co, cn = locate_both(old_mesh, new_mesh, pts)
            rows = []
            for i, x in enumerate(pts):
                shift = None
                if co[i] >= 0 and cn[i] >= 0:
                    shift = float(np.linalg.norm(go.C[co[i]] - gn.C[cn[i]]) / max(gn.V[cn[i]] ** (1 / 3), 1e-300))
                rows.append({'point': [float(v) for v in x], 'cell_old': int(co[i]), 'cell_new': int(cn[i]),
                             'shift': shift})
                if co[i] >= 0 and cn[i] < 0:
                    out['errors'].append(f"probe {fo} at {tuple(float(v) for v in x)} is outside the rebuilt mesh")
            out['probes'][fo] = rows
        m = re.search(r'\bpatches\s*\(([^)]*)\)', raw)
        if m and d.get('type') in ('forces', 'forceCoeffs', 'patchAverage', 'surfaceFieldValue', 'yPlus', 'wallShearStress',
                                   'surfaces', 'sets', 'patchProbes', 'patchSurface'):
            pats = [p.strip('"') for p in re.findall(r'"[^"]*"|[^\s"]+', m.group(1))]
            miss = [p for p in pats if not any(re.fullmatch(p, n) for n in names)]
            if miss:
                out['patch_lists'][fo] = miss
                out['errors'].append(f"function object {fo}: patch(es) {miss} do not exist in the rebuilt mesh")
    return out


def locate_both(old_mesh, new_mesh, pts):
    from foamflow.services.dynamic_mesh.remesh.field_rules import locate_points
    return locate_points(old_mesh, pts), locate_points(new_mesh, pts)


# ==========================================================================
# histories and the event ledger
# ==========================================================================

def _ledger(case_dir: str) -> str:
    return os.path.join(str(case_dir), EVENT_LEDGER)


def read_events(case_dir: str) -> list:
    """[(event, time)] of the ledger, in file order."""
    p = _ledger(case_dir)
    if not os.path.isfile(p):
        return []
    out = []
    with open(p, encoding='utf-8') as fh:
        for ln in fh:
            if ln.startswith('#') or not ln.strip():
                continue
            parts = ln.split()
            try:
                out.append((int(parts[0]), float(parts[1])))
            except (ValueError, IndexError):
                pass
    return out


def _write_events(case_dir: str, rows: list) -> None:
    p = _ledger(case_dir)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    from foamflow.core_utils.atomic_io import atomic_write_text  # FA-A61-2: no half file
    text = ('# remesh event ledger: event, time. Histories under postProcessing/<object>/<start time>/ are\n'
            '# continuous across these times (the mesh changes in the window; the series is not restarted).\n'
            '# event  time\n')
    for ev, t in sorted(rows):
        text += f'{ev} {t!r}\n'
    atomic_write_text(p, text, newline='\n')


def mark_event(case_dir: str, event: int, time_name: str) -> bool:
    """Record an accepted event (idempotent). Never raises: a ledger problem must not stop a run."""
    try:
        rows = [r for r in read_events(case_dir) if r[0] != int(event)]
        rows.append((int(event), float(time_name)))
        _write_events(case_dir, rows)
        return True
    except (OSError, ValueError):
        return False


def unmark_event(case_dir: str, event: int) -> bool:
    try:
        rows = [r for r in read_events(case_dir) if r[0] != int(event)]
        _write_events(case_dir, rows)
        return True
    except OSError:
        return False


def _read_dat(path: str) -> np.ndarray:
    rows = []
    with open(path, encoding='utf-8', errors='replace') as fh:
        for ln in fh:
            s = ln.strip().replace('(', ' ').replace(')', ' ')
            if not s or s.startswith('#'):
                continue
            try:
                rows.append([float(x) for x in s.split()])
            except ValueError:
                continue
    if not rows:
        return np.zeros((0, 0))
    w = min(len(r) for r in rows)
    return np.array([r[:w] for r in rows])


def stitch_history(case_dir: str, function_object: str, filename: str) -> dict:
    """One continuous series from ``postProcessing/<fo>/<start>/<filename>`` of every restart.

    A later restart replaces the rows of earlier ones from its start time on (a rollback re-runs a time span).
    Returns {'data': (n, c) array, 'events': [(event, time)], 'jumps': {event: row-wise relative jump of the series
    across that event time}}. ``jump`` = |first row after - last row before| / (|last before| + tiny), per column
    (time column excluded): a history that is continuous across an event shows the solution's own change over one
    sample, a transfer defect shows as a step."""
    root = os.path.join(str(case_dir), 'postProcessing', function_object)
    if not os.path.isdir(root):
        return {'data': np.zeros((0, 0)), 'events': [], 'jumps': {}}
    starts = []
    for d in os.listdir(root):
        try:
            starts.append((float(d), d))
        except ValueError:
            pass
    data = None
    for t0, d in sorted(starts):
        p = os.path.join(root, d, filename)
        if not os.path.isfile(p):
            continue
        a = _read_dat(p)
        if not a.size:
            continue
        if data is None:
            data = a
        else:
            w = min(data.shape[1], a.shape[1])
            data = np.vstack([data[data[:, 0] < t0 - 1e-12][:, :w], a[:, :w]])
    if data is None:
        return {'data': np.zeros((0, 0)), 'events': [], 'jumps': {}}
    events = read_events(case_dir)
    jumps = {}
    for ev, t in events:
        before, after = data[data[:, 0] <= t + 1e-12], data[data[:, 0] > t + 1e-12]
        if len(before) and len(after):
            jumps[ev] = (np.abs(after[0, 1:] - before[-1, 1:]) / (np.abs(before[-1, 1:]) + 1e-300)).tolist()
    return {'data': data, 'events': events, 'jumps': jumps}


def summary_json(**parts) -> str:
    return json.dumps(parts, default=lambda o: o.tolist() if hasattr(o, 'tolist') else str(o))
