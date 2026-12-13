"""Checkpoint, candidate directory, restart-state check and bounded recovery.

See planning/MOVING_BODY_REMESHING_PLAN.md, "One remesh event, with bounded
recovery". This module is pure file-system and logic: it imports only the
shared contracts and drives the remesh steps through the injectable
``RemeshSteps`` protocol, so it does not depend on zones/extract/assemble/
transfer/backends.

Layout under ``case_dir/remesh``::

    ACTIVE.json                       marker: an event is in flight
    checkpoints/<event>/state/...     copy of the restart state
    checkpoints/<event>/manifest.json items + sha256 of every file
    candidates/<event>/<attempt>/...  a candidate laid out like the case
    .swap/                            transient staging and trash

The tracked restart state ("items", paths relative to the case) is the time
directory (including ``*_0`` old-time fields and ``uniform/``),
``constant/polyMesh``, ``constant/<region>/polyMesh``,
``constant/dynamicMeshDict`` and the files directly under ``system/``.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Protocol

from foamflow.services.dynamic_mesh.remesh.contracts import (
    AttemptRecord, FailureClass, RecoveryLimits, RegionBackend, RegionRebuildResult,
)

REMESH_DIR = 'remesh'
MARKER_NAME = 'ACTIVE.json'

# --------------------------------------------------------------------------
# Atomic file-system primitives (all renames go through _replace so tests can
# inject a failure)
# --------------------------------------------------------------------------

_replace: Callable[[str, str], None] = os.replace


def _fsync_path(path: str) -> None:
    try:
        flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0)
        fd = os.open(path, flags)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _fsync_tree(root: str) -> None:
    for dirpath, _dirs, files in os.walk(root):
        for f in files:
            _fsync_path(os.path.join(dirpath, f))
    # directory fsync is a no-op / unsupported on Windows; best effort
    for dirpath, _dirs, _files in os.walk(root):
        if os.name != 'nt':
            _fsync_path(dirpath)


def _write_json_atomic(path: str, data: dict) -> None:
    tmp = f'{path}.{uuid.uuid4().hex[:8]}.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(data, fh, indent=1, sort_keys=True)
        fh.flush()
        os.fsync(fh.fileno())
    _replace(tmp, path)


def _remove(path: str) -> None:
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path, ignore_errors=True)
    elif os.path.lexists(path):
        try:
            os.remove(path)
        except OSError:
            pass


def _copy_item(src: str, dst: str) -> None:
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.isdir(src):
        shutil.copytree(src, dst)
    else:
        shutil.copy2(src, dst)


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for block in iter(lambda: fh.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def hash_tree(root: str, items: Optional[list] = None) -> dict:
    """{relative posix path: sha256} of every file under root (or under items)."""
    out = {}
    roots = [os.path.join(root, i) for i in items] if items else [root]
    for r in roots:
        if os.path.isfile(r):
            out[os.path.relpath(r, root).replace(os.sep, '/')] = sha256_file(r)
            continue
        for dirpath, _d, files in os.walk(r):
            for f in files:
                p = os.path.join(dirpath, f)
                out[os.path.relpath(p, root).replace(os.sep, '/')] = sha256_file(p)
    return out


def tracked_items(root: str, time_name: str, extra: tuple = ()) -> list:
    """Restart-state items that exist under `root`, as relative posix paths."""
    cands = [time_name, 'constant/polyMesh', 'constant/dynamicMeshDict']
    const = os.path.join(root, 'constant')
    if os.path.isdir(const):
        for d in sorted(os.listdir(const)):
            if os.path.isdir(os.path.join(const, d, 'polyMesh')):
                cands.append(f'constant/{d}/polyMesh')
    sysd = os.path.join(root, 'system')
    if os.path.isdir(sysd):
        for f in sorted(os.listdir(sysd)):
            if os.path.isfile(os.path.join(sysd, f)):
                cands.append(f'system/{f}')
    cands.extend(extra)
    seen, out = set(), []
    for c in cands:
        if c not in seen and os.path.lexists(os.path.join(root, c)):
            seen.add(c)
            out.append(c)
    return out


def _swap_items(case_dir: str, source_root: str, items: list, *, move: bool,
                absent: tuple = ()) -> None:
    """Make the live case's `items` equal to those under source_root, atomically.

    Per item the live copy is renamed into a trash dir and the staged copy is
    renamed into place. Any failure undoes every rename already done, leaving
    the live case as it was. `absent` items are removed from the live case
    (moved to trash) with no replacement.
    """
    swap = os.path.join(case_dir, REMESH_DIR, '.swap', uuid.uuid4().hex[:10])
    stage = os.path.join(swap, 'stage')
    trash = os.path.join(swap, 'trash')
    os.makedirs(stage)
    os.makedirs(trash)
    done = []                       # (live, trashed_or_None, installed)
    try:
        staged = {}
        for it in items:
            src = os.path.join(source_root, it)
            dst = os.path.join(stage, it)
            if move:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                _replace(src, dst)
            else:
                _copy_item(src, dst)
            staged[it] = dst
        if not move:
            _fsync_tree(stage)
        for it in list(items) + list(absent):
            live = os.path.join(case_dir, it)
            trashed = None
            if os.path.lexists(live):
                trashed = os.path.join(trash, it)
                os.makedirs(os.path.dirname(trashed), exist_ok=True)
                _replace(live, trashed)
            rec = [live, trashed, False]
            done.append(rec)
            if it in staged:
                os.makedirs(os.path.dirname(live), exist_ok=True)
                _replace(staged[it], live)
                rec[2] = True
    except BaseException:
        for live, trashed, installed in reversed(done):
            try:
                if installed:
                    os.replace(live, os.path.join(swap, uuid.uuid4().hex[:6]))
                if trashed is not None:
                    os.replace(trashed, live)
            except OSError:
                pass
        if move:
            # return not-yet-installed staged items to the source
            for it in items:
                st = os.path.join(stage, it)
                if os.path.lexists(st):
                    try:
                        os.replace(st, os.path.join(source_root, it))
                    except OSError:
                        pass
        shutil.rmtree(swap, ignore_errors=True)
        raise
    shutil.rmtree(swap, ignore_errors=True)


# --------------------------------------------------------------------------
# Marker and checkpoint
# --------------------------------------------------------------------------

def remesh_root(case_dir: str) -> str:
    return os.path.join(case_dir, REMESH_DIR)


def _marker_path(case_dir: str) -> str:
    return os.path.join(remesh_root(case_dir), MARKER_NAME)


def read_marker(case_dir: str) -> Optional[dict]:
    p = _marker_path(case_dir)
    if not os.path.isfile(p):
        return None
    try:
        with open(p, encoding='utf-8') as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {'phase': 'unreadable'}


def clear_marker(case_dir: str) -> None:
    _remove(_marker_path(case_dir))


class CheckpointError(RuntimeError):
    pass


class Checkpoint:
    """A complete copy of the restart state taken before an event."""

    def __init__(self, case_dir: str, event: str):
        self.case_dir = case_dir
        self.event = event

    # -- paths
    @property
    def path(self) -> str:
        return os.path.join(remesh_root(self.case_dir), 'checkpoints', self.event)

    @property
    def state_dir(self) -> str:
        return os.path.join(self.path, 'state')

    @property
    def manifest_path(self) -> str:
        return os.path.join(self.path, 'manifest.json')

    # -- create
    @classmethod
    def create(cls, case_dir: str, time_name: str, event: Optional[str] = None,
               extra_items: tuple = ()) -> 'Checkpoint':
        if event is None:
            event = next_event_name(case_dir)
        cp = cls(case_dir, event)
        final = cp.path
        if os.path.exists(final):
            raise CheckpointError(f'checkpoint {event} already exists')
        tmp = f'{final}.{uuid.uuid4().hex[:8]}.tmp'
        os.makedirs(os.path.join(tmp, 'state'))
        try:
            items = tracked_items(case_dir, time_name, extra_items)
            if time_name not in items:
                raise CheckpointError(f'time directory {time_name!r} not found in {case_dir}')
            for it in items:
                _copy_item(os.path.join(case_dir, it), os.path.join(tmp, 'state', it))
            _fsync_tree(tmp)
            manifest = {
                'event': event, 'time_name': time_name, 'items': items,
                'extra_items': list(extra_items),
                'sha256': hash_tree(os.path.join(tmp, 'state')),
                'created': time.time(),
            }
            _write_json_atomic(os.path.join(tmp, 'manifest.json'), manifest)
            os.makedirs(os.path.dirname(final), exist_ok=True)
            _replace(tmp, final)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        return cp

    @classmethod
    def open(cls, case_dir: str, event: str) -> 'Checkpoint':
        cp = cls(case_dir, event)
        if not os.path.isfile(cp.manifest_path):
            raise CheckpointError(f'checkpoint {event} is missing or incomplete')
        return cp

    def manifest(self) -> dict:
        with open(self.manifest_path, encoding='utf-8') as fh:
            return json.load(fh)

    def verify(self) -> None:
        m = self.manifest()
        if hash_tree(self.state_dir) != m['sha256']:
            raise CheckpointError(f'checkpoint {self.event} is corrupt (sha256 mismatch)')

    # -- marker
    def mark_active(self, phase: str = 'building') -> None:
        os.makedirs(remesh_root(self.case_dir), exist_ok=True)
        _write_json_atomic(_marker_path(self.case_dir), {
            'event': self.event, 'phase': phase,
            'time_name': self.manifest()['time_name'], 'stamp': time.time()})

    def mark_phase(self, phase: str) -> None:
        self.mark_active(phase)

    # -- restore
    def restore(self) -> None:
        """Put the checkpointed state back atomically; clears the marker."""
        self.verify()
        m = self.manifest()
        items = list(m['items'])
        _swap_items(self.case_dir, self.state_dir, items, move=False)
        clear_marker(self.case_dir)


def next_event_name(case_dir: str) -> str:
    d = os.path.join(remesh_root(case_dir), 'checkpoints')
    n = 0
    if os.path.isdir(d):
        for name in os.listdir(d):
            if name.startswith('event_') and name[6:10].isdigit():
                n = max(n, int(name[6:10]))
    return f'event_{n + 1:04d}'


def list_checkpoints(case_dir: str) -> list:
    d = os.path.join(remesh_root(case_dir), 'checkpoints')
    if not os.path.isdir(d):
        return []
    return sorted(n for n in os.listdir(d)
                  if not n.endswith('.tmp') and os.path.isfile(os.path.join(d, n, 'manifest.json')))


def prune_checkpoints(case_dir: str, keep: int, protect: tuple = ()) -> list:
    """Delete the oldest checkpoints beyond `keep`; returns the removed names."""
    names = list_checkpoints(case_dir)
    removable = [n for n in names if n not in protect]
    excess = max(0, len(names) - max(keep, 0))
    removed = []
    for n in removable[:excess]:
        shutil.rmtree(os.path.join(remesh_root(case_dir), 'checkpoints', n), ignore_errors=True)
        removed.append(n)
    return removed


COMMITTED_RECEIPT = 'COMMITTED'
ROLLED_BACK_RECEIPT = 'ROLLED_BACK'


def _cp_root(case_dir: str) -> str:
    return os.path.join(remesh_root(case_dir), 'checkpoints')


def committed_events(case_dir: str) -> list:
    """Checkpointed events whose accept finished (they carry the COMMITTED receipt), oldest first."""
    return [n for n in list_checkpoints(case_dir)
            if os.path.isfile(os.path.join(_cp_root(case_dir), n, COMMITTED_RECEIPT))]


def clean_debris(case_dir: str) -> list:
    """Remove what an interrupted process leaves in ``remesh/``: candidate directories, swap staging, half
    written checkpoints and marker temporaries. Returns what was removed (relative names)."""
    root = remesh_root(case_dir)
    removed = []
    for sub in ('candidates', '.swap'):
        d = os.path.join(root, sub)
        if os.path.isdir(d):
            for n in os.listdir(d):
                _remove(os.path.join(d, n))
                removed.append(f'{sub}/{n}')
    cps = _cp_root(case_dir)
    if os.path.isdir(cps):
        for n in os.listdir(cps):
            if n.endswith('.tmp'):
                _remove(os.path.join(cps, n))
                removed.append(f'checkpoints/{n}')
    if os.path.isdir(root):
        for n in os.listdir(root):
            if n.endswith('.tmp') and os.path.isfile(os.path.join(root, n)):
                _remove(os.path.join(root, n))
                removed.append(n)
    return removed


def finish_commit(case_dir: str, event: str, time_name: str, keep: int = 2) -> list:
    """The steps after the accept swap: stale instances, receipt, pruning, debris. Idempotent."""
    retire_stale_point_instances(case_dir, time_name, event)
    cp_dir = os.path.join(_cp_root(case_dir), event)
    if os.path.isdir(cp_dir):
        _write_json_atomic(os.path.join(cp_dir, COMMITTED_RECEIPT), {'event': event, 'time_name': time_name})
    removed = prune_checkpoints(case_dir, keep, protect=(event,))
    prune_retired_instances(case_dir)
    clean_debris(case_dir)
    return removed


def _same_as_live(case_dir: str, event: str) -> bool:
    """True when the checkpoint's state equals the live case (a checkpoint nothing was swapped for)."""
    try:
        m = Checkpoint(case_dir, event).manifest()
        return hash_tree(case_dir, list(m['items'])) == dict(m['sha256'])
    except (OSError, ValueError, KeyError):
        return False


def recover_interrupted(case_dir: str) -> Optional[str]:
    """Call at start-up. If an event was interrupted, restore its checkpoint.

    Returns a description of what was done, or None if nothing was pending.
    A marker in phase 'committed' means the accept swap had finished: the live
    case is the new valid state, so the remaining accept steps (retiring the old
    mesh's point instances, the receipt, pruning) are completed and the marker
    is cleared. Otherwise the checkpoint is restored and the interrupted event's
    checkpoint and every candidate or staging directory it left are deleted, so
    the next event gets the same name an uninterrupted run would have given it.
    """
    marker = read_marker(case_dir)
    if marker is None:
        # a kill between creating the checkpoint and writing the marker leaves a checkpoint equal to the live case
        said = []
        names = list_checkpoints(case_dir)
        if names:
            last = names[-1]
            cpd = os.path.join(_cp_root(case_dir), last)
            if not os.path.isfile(os.path.join(cpd, COMMITTED_RECEIPT)) and \
                    not os.path.isfile(os.path.join(cpd, ROLLED_BACK_RECEIPT)) and _same_as_live(case_dir, last):
                shutil.rmtree(cpd, ignore_errors=True)
                said.append(f'event {last}: checkpoint without marker removed')
        debris = clean_debris(case_dir)
        if debris:
            said.append(f'debris removed: {debris}')
        return '; '.join(said) or None
    event = marker.get('event')
    if marker.get('phase') == 'committed':
        finish_commit(case_dir, event, str(marker.get('time_name', '')))
        clear_marker(case_dir)
        return f'event {event}: accept had completed; marker cleared'
    if not event:
        clear_marker(case_dir)
        clean_debris(case_dir)
        return 'unreadable marker cleared'
    Checkpoint.open(case_dir, event).restore()
    clean_debris(case_dir)
    shutil.rmtree(os.path.join(_cp_root(case_dir), event), ignore_errors=True)
    return f'event {event}: interrupted in phase {marker.get("phase")}; checkpoint restored'


def rollback_accepted(case_dir: str, event: str) -> str:
    """Undo an ACCEPTED event whose result the solver could not run: remove every time directory after the
    event time, give the old mesh's point instances back, restore the event's checkpoint (mesh, fields,
    system files). The event's checkpoint is kept and marked ROLLED_BACK. Returns a description."""
    cp = Checkpoint.open(case_dir, event)
    cp.verify()
    t_ev = cp.manifest()['time_name']
    t_ref = float(t_ev)
    removed = []
    for name in sorted(os.listdir(case_dir)):
        d = os.path.join(case_dir, name)
        try:
            t = float(name)
        except ValueError:
            continue
        if t > t_ref and os.path.isdir(d):
            shutil.rmtree(d, ignore_errors=True)
            removed.append(name)
    restored = restore_retired_instances(case_dir, event)
    cp.restore()
    committed = os.path.join(cp.path, COMMITTED_RECEIPT)
    if os.path.isfile(committed):
        os.replace(committed, os.path.join(cp.path, ROLLED_BACK_RECEIPT))
    else:
        _write_json_atomic(os.path.join(cp.path, ROLLED_BACK_RECEIPT), {'event': event})
    clean_debris(case_dir)
    return (f'event {event} rolled back to t={t_ev}: {len(removed)} later time directories removed, '
            f'{len(restored)} point instances restored')


# --------------------------------------------------------------------------
# Candidate
# --------------------------------------------------------------------------

def retire_stale_point_instances(case_dir: str, time_name: str, tag: str) -> list:
    """Rename ``<t>/polyMesh`` (and ``<t>/<region>/polyMesh``) of every time directory before ``time_name``.

    A moving-mesh run leaves the moved points of the OLD mesh there. OpenFOAM reads the points of the latest
    time directory <= the start time that has a ``polyMesh/points``, so after the mesh was replaced these files
    override the new ``constant/polyMesh`` (other point count, interfaces that no longer match: SIGFPE in the
    non-conformal stitcher at the second event). The same holds for ``<t>/fvMesh/polyFaces`` (the stitched
    state of the old mesh). They are kept under ``polyMesh_before_<tag>`` / ``fvMesh_before_<tag>``.
    """
    renamed = []
    try:
        t_ref = float(time_name)
    except ValueError:
        return renamed
    for name in os.listdir(case_dir):
        d = os.path.join(case_dir, name)
        try:
            t = float(name)
        except ValueError:
            continue
        if t >= t_ref or not os.path.isdir(d):
            continue
        cands = [d] + [os.path.join(d, n) for n in os.listdir(d) if os.path.isdir(os.path.join(d, n))]
        for base in cands:
            for sub in ('polyMesh', 'fvMesh'):
                pm = os.path.join(base, sub)
                if os.path.isdir(pm):
                    dst = os.path.join(base, f'{sub}_before_{tag}')
                    shutil.rmtree(dst, ignore_errors=True)
                    os.replace(pm, dst)
                    renamed.append(os.path.relpath(pm, case_dir))
    return renamed


def _instance_bases(case_dir: str):
    for name in sorted(os.listdir(case_dir)):
        d = os.path.join(case_dir, name)
        try:
            float(name)
        except ValueError:
            continue
        if not os.path.isdir(d):
            continue
        yield name, d
        for n in sorted(os.listdir(d)):
            if os.path.isdir(os.path.join(d, n)):
                yield f'{name}/{n}', os.path.join(d, n)


def restore_retired_instances(case_dir: str, tag: str) -> list:
    """Undo ``retire_stale_point_instances(.., tag)``: ``<sub>_before_<tag>`` becomes ``<sub>`` again."""
    restored = []
    for rel, base in _instance_bases(case_dir):
        for sub in ('polyMesh', 'fvMesh'):
            src = os.path.join(base, f'{sub}_before_{tag}')
            if os.path.isdir(src):
                dst = os.path.join(base, sub)
                shutil.rmtree(dst, ignore_errors=True)
                os.replace(src, dst)
                restored.append(f'{rel}/{sub}')
    return restored


_RETIRED = re.compile(r'(polyMesh|fvMesh)_before_(event_\d+)')


def prune_retired_instances(case_dir: str) -> list:
    """Delete ``*_before_<event>`` directories of events whose checkpoint no longer exists (they could not be
    rolled back any more), so a long run does not keep one old mesh per event."""
    live = set(list_checkpoints(case_dir))
    gone = []
    for rel, base in _instance_bases(case_dir):
        for n in os.listdir(base):
            m = _RETIRED.fullmatch(n)
            if m and m.group(2) not in live and os.path.isdir(os.path.join(base, n)):
                shutil.rmtree(os.path.join(base, n), ignore_errors=True)
                gone.append(f'{rel}/{n}')
    return gone


class Candidate:
    """A build directory laid out like the case; never live until accept()."""

    def __init__(self, case_dir: str, event: str, attempt: int):
        self.case_dir = case_dir
        self.event = event
        self.attempt = attempt
        self.path = os.path.join(remesh_root(case_dir), 'candidates', event, str(attempt))

    def create(self) -> str:
        shutil.rmtree(self.path, ignore_errors=True)
        os.makedirs(self.path)
        return self.path

    def items(self, time_name: str) -> list:
        return tracked_items(self.path, time_name)

    def accept(self, time_name: str, *, keep: int = 2, checkpoint: Optional[Checkpoint] = None) -> list:
        """Swap the candidate's mesh and fields into the case atomically.

        Returns the checkpoint names deleted. If any rename fails the live
        case is left exactly as it was and the exception propagates.
        """
        items = self.items(time_name)
        if time_name not in items:
            raise CheckpointError('candidate has no time directory')
        _swap_items(self.case_dir, self.path, items, move=True)
        if checkpoint is not None:
            checkpoint.mark_phase('committed')
            removed = finish_commit(self.case_dir, self.event, time_name, keep)
        else:
            retire_stale_point_instances(self.case_dir, time_name, self.event)
            removed = prune_checkpoints(self.case_dir, keep)
        shutil.rmtree(os.path.join(remesh_root(self.case_dir), 'candidates', self.event),
                      ignore_errors=True)
        if checkpoint is not None:
            clear_marker(self.case_dir)
        return removed

    def discard(self) -> None:
        keep = os.environ.get('FOAMFLOW_KEEP_REJECTED_CANDIDATES')      # ladder diagnostics only: keep the mesh for checkMesh
        if keep and os.path.isdir(self.path):
            try:
                dst = os.path.join(remesh_root(self.case_dir), 'rejected', self.event, os.path.basename(os.path.normpath(self.path)))
                shutil.rmtree(dst, ignore_errors=True)
                shutil.copytree(self.path, dst)
            except OSError:
                pass
        shutil.rmtree(self.path, ignore_errors=True)


# --------------------------------------------------------------------------
# Restart-state completeness
# --------------------------------------------------------------------------

@dataclass
class RestartRequirements:
    fields: list = field(default_factory=list)              # e.g. ['U', 'p', 'k']
    old_time_fields: list = field(default_factory=list)     # e.g. ['U_0', 'phi_0']
    uniform_files: list = field(default_factory=list)       # under <time>/uniform, e.g. 6DoF state
    function_object_state: list = field(default_factory=list)  # under <time>/uniform/functionObjects
    regions: list = field(default_factory=list)             # extra mesh regions
    require_uniform_dir: bool = True
    polymesh_files: tuple = ('points', 'faces', 'owner', 'neighbour', 'boundary')


def check_restart_state(root: str, time_name: str,
                        req: RestartRequirements) -> list:
    """List what a restart from `root`/<time_name> is missing (empty = complete).

    Mesh files may also exist as .gz. Checks the time dir fields including
    old-time fields, uniform/ (time, 6DoF state), function-object state, and
    the polyMesh of the base mesh and every listed region.
    """
    def has(path: str) -> bool:
        return os.path.isfile(path) or os.path.isfile(path + '.gz')

    missing = []
    tdir = os.path.join(root, time_name)
    if not os.path.isdir(tdir):
        return [f'time directory {time_name}']
    meshes = [('constant/polyMesh', os.path.join(root, 'constant', 'polyMesh'))]
    for r in req.regions:
        meshes.append((f'constant/{r}/polyMesh', os.path.join(root, 'constant', r, 'polyMesh')))
    for label, d in meshes:
        for f in req.polymesh_files:
            if not has(os.path.join(d, f)):
                missing.append(f'{label}/{f}')
    for f in list(req.fields) + list(req.old_time_fields):
        if not has(os.path.join(tdir, f)):
            missing.append(f'{time_name}/{f}')
    udir = os.path.join(tdir, 'uniform')
    if req.require_uniform_dir or req.uniform_files or req.function_object_state:
        if not os.path.isdir(udir):
            missing.append(f'{time_name}/uniform')
    for f in req.uniform_files:
        if not has(os.path.join(udir, f)):
            missing.append(f'{time_name}/uniform/{f}')
    for f in req.function_object_state:
        if not has(os.path.join(udir, 'functionObjects', f)):
            missing.append(f'{time_name}/uniform/functionObjects/{f}')
    return missing


# --------------------------------------------------------------------------
# Steps protocol and step data
# --------------------------------------------------------------------------

class StepFailure(Exception):
    """Raised by a step to report a classified failure."""

    def __init__(self, failure: FailureClass, detail: str = '', missing: Optional[list] = None,
                 named_stop: bool = False):
        super().__init__(detail)
        self.failure = failure
        self.detail = detail
        self.missing = list(missing or [])
        # a named stop (``contact: ...`` / ``boundary: ...``): no remedy can help, the event stops at once
        self.named_stop = named_stop


@dataclass
class AttemptPlan:
    """What the controller asks the steps to do on one attempt."""
    attempt: int
    window_scale: float = 1.0        # x default window cell count
    smoothed_cut: bool = False
    strategy: int = 0                # backend strategy index
    mapping_index: int = 0           # index into EventContext.mapping_methods
    dt_halvings: int = 0
    extra_rings: int = 0             # point-connected rings added to the window (a 2D input the backend refused)

    def copy(self) -> 'AttemptPlan':
        return AttemptPlan(**self.__dict__)


@dataclass
class WindowSelection:
    window_cells: int                # cells in the selected window at this plan
    default_cells: int               # cells at window_scale == 1 (the growth reference)
    handle: Any = None


@dataclass
class TransferResult:
    seconds: float = 0.0
    conservation: list = field(default_factory=list)   # list[ConservationDelta]
    handle: Any = None


@dataclass
class ValidationReport:
    quality: dict = field(default_factory=dict)        # checkMesh-like summary
    coverage: list = field(default_factory=list)       # list[CoverageResult]
    field_ranges: dict = field(default_factory=dict)   # field -> (min, max)
    conservation: list = field(default_factory=list)   # list[ConservationDelta]
    restart_ok: bool = True
    restart_detail: str = ''
    missing_restart_items: list = field(default_factory=list)
    # what the restart trial measured: {'flow': True, 'first_continuity_error': x, 'max_continuity_error': y, ...};
    # empty when no trial ran (the continuity gate then has nothing to read), 'flow' False for a mesh-only trial
    restart_metrics: dict = field(default_factory=dict)
    # the transfer's own facts (WP0a): a transfer that was not conservative is rejected, not accepted silently
    first_order_fallback: list = field(default_factory=list)   # old-time fields that fell back to first order
    transfer_warnings: list = field(default_factory=list)
    compressible_mode: str = 'off'                             # 'off' | 'on' | 'fallback' (TransferReport)
    volume_mismatch: Optional[float] = None                    # (new - old) / old volume of the replaced region
    volume_tolerance: Optional[float] = None                   # what the transfer allowed (None: not reported)
    nonconservative_fallbacks: list = field(default_factory=list)   # TransferReport (contract): reject when non-empty
    remap_defects: dict = field(default_factory=dict)          # conserved quantity -> remap defect (TransferReport)
    eos_mismatch_max: dict = field(default_factory=dict)       # time level -> max |p - rho R T| / p over rebuilt cells
    # True: the case solves a compressible flow (mass-weighted transfer on, or an equation of state read), False:
    # incompressible, None: not known (treated as compressible: the strict reading). Decision 2026-11-02: a
    # nonconservative fallback rejects the event only for a compressible case; otherwise it is recorded.
    compressible: Optional[bool] = None


class RemeshSteps(Protocol):
    """The pipeline steps. Real modules plug in at integration.

    Every step may raise StepFailure to report a classified failure (for
    example CLEARANCE from select_window, MISSING_INPUT from extract).
    `ctx` is the EventContext; `plan` the AttemptPlan; `candidate_dir` the
    attempt's build directory.
    """

    def select_window(self, ctx: 'EventContext', plan: AttemptPlan) -> WindowSelection: ...

    def extract(self, ctx: 'EventContext', plan: AttemptPlan, window: WindowSelection,
                candidate_dir: str) -> Any:
        """Return an object with a `.request` (RegionRebuildRequest)."""
        ...

    def assemble(self, ctx: 'EventContext', plan: AttemptPlan, window: WindowSelection,
                 extracted: Any, rebuilt: RegionRebuildResult, candidate_dir: str) -> Any:
        """Assemble + NCC into candidate_dir. Return an object with `.coverage` (list[CoverageResult])."""
        ...

    def transfer(self, ctx: 'EventContext', plan: AttemptPlan, window: WindowSelection,
                 assembled: Any, mapping_method: str, candidate_dir: str) -> TransferResult: ...

    def validate(self, ctx: 'EventContext', plan: AttemptPlan, candidate_dir: str,
                 assembled: Any, transferred: TransferResult) -> ValidationReport:
        """Mesh quality summary, field ranges and the short restart test."""
        ...


@dataclass
class ValidationThresholds:
    max_non_orthogonality: float = 70.0
    max_skewness: float = 4.0
    max_aspect_ratio: float = 1000.0
    conservation_relative: float = 1e-3
    field_bounds: dict = field(default_factory=dict)    # field -> (lo|None, hi|None)
    require_mesh_ok: bool = True
    min_coverage: float = 0.0      # extra floor on coverage fractions, on top of CoverageResult.ok
    # Largest solver continuity error ("sum local") the restart trial may print. Healthy B01/B02 restart chunks peak at
    # 1.6e-8 (start-up chunks 5.5e-8): the default is 600x above the worst healthy chunk, 5 decades under a diverged one.
    # 0 switches the gate off.
    max_continuity_error: float = 1e-5
    # a transfer that fell back to first order, warned, or dropped the mass-weighted mode is nonconservative
    reject_nonconservative_fallback: bool = True
    max_eos_mismatch: float = 1e-10    # relative |p - rho R T| after the transfer (contract gate value); 0 = off
    # Acceptance tiers (acceptance.py): max_non_orthogonality above is the FAIL line (checkMesh counts faces above 70
    # degrees as severely non-orthogonal); a candidate between the target and the fail line is accepted and flagged.
    non_orthogonality_target: float = 65.0     # snappyHexMesh meshQualityControls maxNonOrtho default
    # False: only a nonconservative fallback rejects an event, any other transfer warning is recorded
    reject_on_transfer_warning: bool = True
    # False: a restart trial that printed no continuity line is not rejected (a value above the limit still is)
    reject_on_missing_continuity: bool = True


@dataclass
class EventContext:
    case_dir: str
    time_name: str
    backend: RegionBackend
    steps: RemeshSteps
    thresholds: ValidationThresholds = field(default_factory=ValidationThresholds)
    requirements: RestartRequirements = field(default_factory=RestartRequirements)
    mapping_methods: tuple = ('conservative', 'inverseDistance', 'cellPoint')
    max_strategies: int = 3          # backend strategies available (0..n-1)
    window_growth_step: float = 1.5
    keep_checkpoints: int = 2
    event: Optional[str] = None
    halve_dt: Optional[Callable[[int], None]] = None   # called after rollback with total halvings
    extra_items: tuple = ()


@dataclass
class EventOutcome:
    event: str
    accepted: bool
    stop_reason: str = ''
    attempts: list = field(default_factory=list)       # list[AttemptRecord]
    remedies: list = field(default_factory=list)       # str, one per remedy applied
    missing: list = field(default_factory=list)        # MISSING_INPUT items
    dt_halvings: int = 0
    window_cells: int = 0
    rebuild_seconds: float = 0.0
    transfer_seconds: float = 0.0
    conservation: list = field(default_factory=list)
    quality_after: dict = field(default_factory=dict)
    restored: bool = False
    removed_checkpoints: list = field(default_factory=list)
    flags: list = field(default_factory=list)          # accepted with a remark: 'above_target: ...', 'warning: ...'


# --------------------------------------------------------------------------
# Validation evaluation
# --------------------------------------------------------------------------

def _finite(v):
    """``v`` as a float when it is a finite number, else None (missing, NaN, inf or not a number)."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _gating_warnings(report: ValidationReport) -> list:
    """The transfer warnings that can reject an event. In an incompressible case the warning that goes with a
    nonconservative fallback (it starts with the name of the field that fell back) is a recorded remark instead."""
    ws = [str(w) for w in (report.transfer_warnings or [])]
    if report.compressible is False:
        named = [str(n).split(':')[0] for n in list(report.first_order_fallback or [])
                 + list(report.nonconservative_fallbacks or [])]
        ws = [w for w in ws if not any(w.startswith(n + ':') for n in named if n)]
    return ws


def evaluate_validation(report: ValidationReport, th: ValidationThresholds) -> list:
    """Return [(FailureClass, detail)] for every failed check (empty = pass)."""
    out = []
    if report.missing_restart_items:
        out.append((FailureClass.MISSING_INPUT,
                    'restart state incomplete: ' + ', '.join(report.missing_restart_items)))
    q = report.quality or {}
    qd = []
    if th.require_mesh_ok and q.get('mesh_ok') is False:
        qd.append('checkMesh reports failed checks')
    elif th.require_mesh_ok and q.get('mesh_ok') is not True:
        qd.append('checkMesh verdict missing')
    # a metric the check did not report, or one that is not finite, fails: absence is not a pass
    for key, label, limit, fmt in (('max_non_orthogonality', 'non-orthogonality', th.max_non_orthogonality, '.1f'),
                                   ('max_skewness', 'skewness', th.max_skewness, '.2f'),
                                   ('max_aspect_ratio', 'aspect ratio', th.max_aspect_ratio, '.0f')):
        v = _finite(q.get(key))
        if v is None:
            qd.append(f'{label} {"missing" if q.get(key) is None else q.get(key)} (not a finite value)')
        elif v > limit:
            qd.append(f'{label} {v:{fmt}} > {limit}')
    if qd:
        out.append((FailureClass.QUALITY, '; '.join(qd)))
    cd = []
    for c in report.coverage:
        if not c.ok:
            cd.append(f'{c.interface}: {c.detail or "coverage not ok"}')
        elif _finite(c.coverage_a) is None or _finite(c.coverage_b) is None:
            cd.append(f'{c.interface}: coverage {c.coverage_a} / {c.coverage_b} (not a finite value)')
        elif min(c.coverage_a, c.coverage_b) < th.min_coverage:
            cd.append(f'{c.interface}: coverage {min(c.coverage_a, c.coverage_b):.3f} < {th.min_coverage}')
    if cd:
        out.append((FailureClass.COVERAGE, '; '.join(cd)))
    bd = []
    for name, (lo, hi) in report.field_ranges.items():
        if _finite(lo) is None or _finite(hi) is None:
            bd.append(f'{name} range {lo:g} .. {hi:g} is not finite')
            continue
        blo, bhi = th.field_bounds.get(name, (None, None))
        if blo is not None and lo < blo:
            bd.append(f'{name} min {lo:g} < {blo:g}')
        if bhi is not None and hi > bhi:
            bd.append(f'{name} max {hi:g} > {bhi:g}')
    for d in report.conservation:
        if _finite(d.relative) is None:
            bd.append(f'{d.quantity} change is not finite ({d.relative})')
        elif d.relative > th.conservation_relative:
            bd.append(f'{d.quantity} changed by {d.relative:.2e} > {th.conservation_relative:.0e}')
    if not report.restart_ok:
        bd.append('restart test failed: ' + (report.restart_detail or 'diverged'))
    rm = report.restart_metrics or {}
    if th.max_continuity_error > 0 and rm.get('flow') is True:
        for key, label in (('first_continuity_error', 'first'), ('max_continuity_error', 'max')):
            v = _finite(rm.get(key))
            if v is None and rm.get(key) is None and not th.reject_on_missing_continuity:
                continue
            if v is None:
                bd.append(f'restart test {label} continuity error '
                          f'{"missing" if rm.get(key) is None else rm.get(key)} (not a finite value)')
            elif v > th.max_continuity_error:
                bd.append(f'restart test {label} continuity error {v:.2e} > {th.max_continuity_error:.0e}')
    if report.volume_mismatch is not None:
        vm = _finite(report.volume_mismatch)
        if vm is None:
            bd.append(f'replaced-region volume mismatch {report.volume_mismatch} is not finite')
        elif report.volume_tolerance is not None and abs(vm) > report.volume_tolerance:
            bd.append(f'replaced-region volume mismatch {vm:.3g} > {report.volume_tolerance:.3g}')
    # A nonconservative fallback rejects the event for a compressible case only; an incompressible case records it
    # (transfer_flags) and goes on. compressible None (unknown) is read as compressible.
    strict_fallback = th.reject_nonconservative_fallback and report.compressible is not False
    if strict_fallback:
        if report.first_order_fallback:
            bd.append('nonconservative transfer: old-time fields fell back to first order: '
                      + ', '.join(map(str, report.first_order_fallback)))
        if report.compressible_mode == 'fallback':
            bd.append('nonconservative transfer: mass-weighted compressible transfer fell back to component-wise')
        if report.nonconservative_fallbacks:
            bd.append('nonconservative transfer: ' + ' | '.join(map(str, report.nonconservative_fallbacks[:3])))
    if th.reject_nonconservative_fallback and th.reject_on_transfer_warning:
        ws = _gating_warnings(report)
        if ws:
            bd.append(f'transfer warnings ({len(ws)}): ' + ' | '.join(ws[:3]))
    for q, v in (report.remap_defects or {}).items():
        f = _finite(v)
        if f is None:
            bd.append(f'{q} remap defect {v} is not finite')
        elif abs(f) > th.conservation_relative:
            bd.append(f'{q} remap defect {abs(f):.2e} > {th.conservation_relative:.0e}')
    if th.max_eos_mismatch > 0:
        for lvl, v in (report.eos_mismatch_max or {}).items():
            f = _finite(v)
            if f is None:
                bd.append(f'equation-of-state mismatch at time level {lvl} is not finite ({v})')
            elif f > th.max_eos_mismatch:
                bd.append(f'equation-of-state mismatch |p - rho R T|/p {f:.2e} at time level {lvl} > '
                          f'{th.max_eos_mismatch:.0e}')
    if report.compressible_mode == 'on' and not any(d.quantity == 'mass' for d in report.conservation):
        bd.append('compressible transfer reported no mass delta: conservation not checked')
    if bd:
        out.append((FailureClass.BOUNDS_OR_CONSERVATION, '; '.join(bd)))
    return out


_PRIORITY = [FailureClass.MISSING_INPUT, FailureClass.QUALITY, FailureClass.COVERAGE,
             FailureClass.BOUNDS_OR_CONSERVATION]


def acceptance_flags(report: ValidationReport, th: ValidationThresholds) -> list:
    """Remarks on an ACCEPTED candidate, for events.jsonl and the timeline (none of them rejects).

    ``above_target``: non-orthogonality between the target (snappyHexMesh maxNonOrtho 65) and the fail line.
    ``warning``: a nonconservative fallback of an incompressible case, or a transfer warning when the gate
    "reject on any transfer warning" is off.
    """
    out = []
    q = report.quality or {}
    v = _finite(q.get('max_non_orthogonality'))
    if v is not None and th.non_orthogonality_target < v <= th.max_non_orthogonality:
        out.append(f'above_target: non-orthogonality {v:.1f} > target {th.non_orthogonality_target:g} '
                   f'(fail line {th.max_non_orthogonality:g})')
    if th.reject_nonconservative_fallback and report.compressible is False:
        for what in list(report.first_order_fallback or []) + list(report.nonconservative_fallbacks or []):
            out.append(f'warning: nonconservative transfer (incompressible case): {what}')
    if not th.reject_on_transfer_warning:
        for w in list(report.transfer_warnings or [])[:5]:
            out.append(f'warning: transfer: {w}')
    return out


def classify(failures: list) -> tuple:
    """Pick the dominant (FailureClass, detail) from evaluate_validation output."""
    by = {}
    for fc, det in failures:
        by.setdefault(fc, det)
    for fc in _PRIORITY:
        if fc in by:
            return fc, by[fc]
    fc, det = failures[0]
    return fc, det


# --------------------------------------------------------------------------
# Controller
# --------------------------------------------------------------------------

class RecoveryController:
    """Runs one remesh event with bounded retries and remedies.

    Never falls back to a whole-domain rebuild: when the remedies for the
    failure are exhausted, the last candidate is the largest window the limits allow (``_whole_region``,
    WP2.8) and then the event stops on the restored checkpoint.
    """

    def __init__(self, limits: Optional[RecoveryLimits] = None, last_resort: bool = True):
        self.limits = limits or RecoveryLimits()
        # WP2.8: before stopping on a geometry failure, one last candidate with the largest window the limits allow
        self.last_resort = last_resort

    # -- remedy selection ---------------------------------------------------
    @staticmethod
    def _window_fixed(ctx: EventContext) -> bool:
        """True when the steps say the window cannot be changed (a later event must rebuild the earlier region
        as it is), so the window remedies would only fail again."""
        can = getattr(ctx.steps, 'can_change_window', None)
        try:
            return can is not None and not can(ctx)
        except Exception:
            return False

    def _enlarge(self, plan: AttemptPlan, ctx: EventContext) -> Optional[str]:
        if self._window_fixed(ctx):
            return None
        cap = self.limits.max_window_growth
        if plan.window_scale >= cap - 1e-12:
            return None
        plan.window_scale = min(cap, plan.window_scale * ctx.window_growth_step)
        return f'enlarge window to x{plan.window_scale:.3g}'

    def _grow_ring(self, plan: AttemptPlan, ctx: EventContext) -> Optional[str]:
        """One more ring of retained cells in the window: the cut moves off the geometry the backend refused."""
        if plan.extra_rings >= self.limits.max_extra_rings:
            return None
        plan.extra_rings += 1
        return f'grow the window by {plan.extra_rings} ring' + ('s' if plan.extra_rings > 1 else '')

    def _next_strategy(self, plan: AttemptPlan, ctx: EventContext) -> Optional[str]:
        if plan.strategy + 1 >= ctx.max_strategies:
            return None
        plan.strategy += 1
        return f'backend strategy {plan.strategy}'

    def _whole_region(self, plan: AttemptPlan, ctx: EventContext, fc: FailureClass, counts: dict) -> Optional[str]:
        """WP2.8, the end of the ladder: rebuild the whole moving region, i.e. the largest window the limits allow
        (``max_window_growth`` x the default), with every ring, the smoothed cut and the last backend strategy, as the
        final candidate before the event stops: in place of a remedy the ladder no longer offers, or one more than
        ``max_candidates_per_event`` when the limit was reached. Once per event; only for failures a different window can cure
        (quality, coverage, a refused input), and only when it changes something the failed attempts did not try."""
        if (not self.last_resort or counts.get('whole_region') or self._window_fixed(ctx)
                or fc not in (FailureClass.QUALITY, FailureClass.COVERAGE, FailureClass.BACKEND)):
            return None
        want = dict(window_scale=self.limits.max_window_growth, extra_rings=self.limits.max_extra_rings,
                    smoothed_cut=True, strategy=max(plan.strategy, ctx.max_strategies - 1))
        if all(getattr(plan, k) == v for k, v in want.items()):
            return None
        counts['whole_region'] = True
        for k, v in want.items():
            setattr(plan, k, v)
        return (f'last resort: rebuild the whole moving region (window x{plan.window_scale:.3g}, '
                f'{plan.extra_rings} rings, strategy {plan.strategy})')

    def _halve(self, plan: AttemptPlan) -> Optional[str]:
        if plan.dt_halvings >= self.limits.max_dt_halvings:
            return None
        plan.dt_halvings += 1
        return f'roll back and halve dt (halving {plan.dt_halvings})'

    def _apply_remedy(self, fc: FailureClass, plan: AttemptPlan, ctx: EventContext,
                      counts: dict) -> tuple:
        """Mutates plan; returns (description | None, rollback: bool)."""
        n = counts[fc] = counts.get(fc, 0) + 1
        if fc is FailureClass.QUALITY:
            order = [self._enlarge, self._next_strategy, self._enlarge]
            for fn in order[n - 1:]:
                d = fn(plan, ctx)
                if d:
                    return d, False
            return None, False
        if fc is FailureClass.COVERAGE:
            if not plan.smoothed_cut and not self._window_fixed(ctx):
                plan.smoothed_cut = True
                return 'smoothed cut', False
            # a ragged (stair-stepped) interface that a snapped mesh does not follow is cured by a finer
            # interface (backend strategy >= 1), not by a bigger window: try the strategy before growing
            d = self._next_strategy(plan, ctx) or self._enlarge(plan, ctx)
            return d, False
        if fc is FailureClass.BOUNDS_OR_CONSERVATION:
            if plan.mapping_index + 1 < len(ctx.mapping_methods):
                plan.mapping_index += 1
                return f'mapping method {ctx.mapping_methods[plan.mapping_index]}', False
            d = self._halve(plan)
            return d, bool(d)
        if fc is FailureClass.CLEARANCE:
            d = self._halve(plan)
            return d, bool(d)
        if fc is FailureClass.BACKEND:
            if getattr(ctx.backend, 'last_failure', None) is FailureClass.MISSING_INPUT:
                # the backend refused the window's geometry (a 2D input whose cap does not close, an empty request...):
                # a strategy or a smaller dt rebuilds the same window and meets the same refusal, so change the window
                d = self._grow_ring(plan, ctx)
                if d:
                    return d, False
            if counts.get('backend_strategy_done') is None:
                d = self._next_strategy(plan, ctx)
                counts['backend_strategy_done'] = True
                if d:
                    return d, False
            d = self._halve(plan)
            return d, bool(d)
        return None, False

    @staticmethod
    def _reset_after_rollback(plan: AttemptPlan, counts: dict) -> None:
        plan.window_scale = 1.0
        plan.smoothed_cut = False
        plan.extra_rings = 0
        plan.strategy = 0
        plan.mapping_index = 0
        counts.clear()

    # -- one attempt --------------------------------------------------------
    def _attempt(self, ctx: EventContext, plan: AttemptPlan, cand: Candidate, out: EventOutcome):
        """Returns (ValidationReport, window) or raises StepFailure."""
        cand.create()
        steps = ctx.steps
        window = steps.select_window(ctx, plan)
        out.window_cells = window.window_cells
        if window.default_cells > 0 and \
                window.window_cells > self.limits.max_window_growth * window.default_cells + 1e-9:
            raise _LimitExceeded(f'window {window.window_cells} cells exceeds '
                                 f'{self.limits.max_window_growth}x default {window.default_cells}')
        extracted = steps.extract(ctx, plan, window, cand.path)
        t0 = time.perf_counter()
        try:
            rebuilt = ctx.backend.rebuild(extracted.request, strategy=plan.strategy)
        except StepFailure:
            raise
        except Exception as exc:    # backend crash / timeout
            raise StepFailure(FailureClass.BACKEND, f'backend raised {type(exc).__name__}: {exc}')
        out.rebuild_seconds += rebuilt.seconds or (time.perf_counter() - t0)
        if not rebuilt.ok or rebuilt.mesh is None:
            # a rebuilt region that checkMesh rejects is a QUALITY failure (window, then strategies, then window); the
            # BACKEND ladder (one strategy, then dt halving) does not change the geometry that made the bad faces
            # (D20: B01 event 27 stopped on 2 skewed faces after strategy 1 and two halvings; strategy 2 meshes it)
            fc = FailureClass.QUALITY if getattr(ctx.backend, 'last_failure', None) is FailureClass.QUALITY \
                else FailureClass.BACKEND
            raise StepFailure(fc, rebuilt.message or 'backend failed')
        assembled = steps.assemble(ctx, plan, window, extracted, rebuilt, cand.path)
        cov = [c for c in getattr(assembled, 'coverage', []) if not c.ok]
        if cov:
            raise StepFailure(FailureClass.COVERAGE,
                              '; '.join(f'{c.interface}: {c.detail or "coverage not ok"}' for c in cov))
        method = ctx.mapping_methods[min(plan.mapping_index, len(ctx.mapping_methods) - 1)]
        transferred = steps.transfer(ctx, plan, window, assembled, method, cand.path)
        out.transfer_seconds += transferred.seconds
        report = steps.validate(ctx, plan, cand.path, assembled, transferred)
        if not report.conservation:
            report.conservation = list(transferred.conservation)
        missing = check_restart_state(cand.path, ctx.time_name, ctx.requirements)
        report.missing_restart_items = list(report.missing_restart_items) + missing
        return report

    # -- the event ----------------------------------------------------------
    def run_event(self, ctx: EventContext) -> EventOutcome:
        recover_interrupted(ctx.case_dir)       # never start on a dirty state
        event = ctx.event or next_event_name(ctx.case_dir)
        out = EventOutcome(event=event, accepted=False)
        try:
            cp = Checkpoint.create(ctx.case_dir, ctx.time_name, event, ctx.extra_items)
            cp.mark_active('building')
        except Exception as exc:        # disk full, permissions, missing time directory: nothing was changed
            shutil.rmtree(os.path.join(remesh_root(ctx.case_dir), 'checkpoints', event), ignore_errors=True)
            clean_debris(ctx.case_dir)
            out.stop_reason = f'cannot create the checkpoint: {type(exc).__name__}: {_short(exc)}'
            return out
        plan = AttemptPlan(attempt=0)
        counts: dict = {}
        remedy_text = ''
        n_attempts = 0
        extra = 0                       # the whole-region candidate (WP2.8) comes on top of the candidate limit
        last_fc = None
        while True:
            if n_attempts >= self.limits.max_candidates_per_event + extra:
                if not extra and last_fc is not None:
                    d2 = self._whole_region(plan, ctx, last_fc, counts)
                    if d2:
                        extra = 1
                        out.remedies.append(d2)
                        continue
                return self._stop(ctx, cp, out, f'candidate limit reached ({self.limits.max_candidates_per_event})')
            n_attempts += 1
            plan.attempt = n_attempts
            cand = Candidate(ctx.case_dir, event, n_attempts)
            t0 = time.perf_counter()
            rec = AttemptRecord(attempt=n_attempts, window_cells=0, strategy=plan.strategy,
                                dt_halvings=plan.dt_halvings, accepted=False)
            out.attempts.append(rec)
            failure = None
            report = None
            named = False
            try:
                report = self._attempt(ctx, plan, cand, out)
                rec.window_cells = out.window_cells
                fails = evaluate_validation(report, ctx.thresholds)
                if fails:
                    failure = classify(fails)
            except StepFailure as sf:
                rec.window_cells = out.window_cells
                failure = (sf.failure, sf.detail)
                named = sf.named_stop
                if sf.missing:
                    out.missing = list(sf.missing)
            except _LimitExceeded as le:
                rec.window_cells = out.window_cells
                rec.failure = FailureClass.QUALITY
                rec.detail = str(le)
                rec.seconds = time.perf_counter() - t0
                cand.discard()
                return self._stop(ctx, cp, out, str(le))
            except Exception as exc:
                # not a classified step failure: a disk or I/O error writing the candidate, or a bug. Retrying
                # cannot fix it; stop on the restored checkpoint with the reason readable
                rec.window_cells = out.window_cells
                rec.detail = f'{type(exc).__name__}: {_short(exc)}'
                rec.seconds = time.perf_counter() - t0
                cand.discard()
                kind = 'I/O error' if isinstance(exc, OSError) else 'unexpected error'
                return self._stop(ctx, cp, out, f'{kind} while building the candidate ({rec.detail})')
            rec.seconds = time.perf_counter() - t0
            if failure is None:
                # restart state already verified inside _attempt; accept
                try:
                    out.removed_checkpoints = cand.accept(ctx.time_name, keep=ctx.keep_checkpoints,
                                                          checkpoint=cp)
                except Exception as exc:
                    cand.discard()
                    rec.detail = f'accept failed: {type(exc).__name__}: {_short(exc)}'
                    return self._stop(ctx, cp, out, rec.detail)
                rec.accepted = True
                out.accepted = True
                out.conservation = list(report.conservation)
                out.quality_after = dict(report.quality)
                out.flags = acceptance_flags(report, ctx.thresholds)
                out.dt_halvings = plan.dt_halvings
                return out
            fc, detail = failure
            rec.failure, rec.detail = fc, detail
            cand.discard()
            if named:
                return self._stop(ctx, cp, out, detail)
            if fc is FailureClass.MISSING_INPUT:
                if not out.missing:
                    out.missing = list(report.missing_restart_items) if report else []
                return self._stop(ctx, cp, out, f'missing input: {detail}')
            last_fc = fc
            desc, rollback = self._apply_remedy(fc, plan, ctx, counts)
            if desc is None:
                desc = self._whole_region(plan, ctx, fc, counts)          # the remedies ran out: the last candidate
                rollback = False
                if desc and n_attempts >= self.limits.max_candidates_per_event:
                    extra = 1
            if desc is None:
                return self._stop(ctx, cp, out, f'{fc.value}: no remedy left ({detail})')
            out.remedies.append(desc)
            out.dt_halvings = plan.dt_halvings
            if rollback:
                cp.restore()
                cp.mark_active('building')
                if ctx.halve_dt is not None:
                    ctx.halve_dt(plan.dt_halvings)
                self._reset_after_rollback(plan, counts)

    def _stop(self, ctx: EventContext, cp: Checkpoint, out: EventOutcome, reason: str) -> EventOutcome:
        restore_retired_instances(ctx.case_dir, out.event)      # an accept that failed after the swap
        committed = os.path.join(cp.path, COMMITTED_RECEIPT)
        if os.path.isfile(committed):
            os.replace(committed, os.path.join(cp.path, ROLLED_BACK_RECEIPT))
        cp.restore()
        out.restored = True
        out.stop_reason = reason
        from foamflow.services.dynamic_mesh.remesh.diagnostics import preserve_candidate_logs
        preserve_candidate_logs(ctx.case_dir, out.event)      # the diagnostics bundle (WP8.5) needs these logs
        shutil.rmtree(os.path.join(remesh_root(ctx.case_dir), 'candidates', out.event),
                      ignore_errors=True)
        return out


class _LimitExceeded(Exception):
    pass


def _short(exc: BaseException, n: int = 240) -> str:
    text = ' '.join(str(exc).split())
    return text if len(text) <= n else text[:n - 3] + '...'


def write_text_atomic(path: str, text: str, newline: str = '\n') -> None:
    """FA-A61-1: write a run-case file (controlDict, fvSolution, dynamicMeshDict, <time>/uniform/time,
    remesh/runner.json) through a temp file in the same folder, fsync it, then replace the target, so a kill,
    power loss or full disk leaves either the old file or the new one, never a truncated one."""
    tmp = f'{path}.{uuid.uuid4().hex[:8]}.tmp'
    try:
        with open(tmp, 'w', encoding='utf-8', newline=newline) as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        _replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
