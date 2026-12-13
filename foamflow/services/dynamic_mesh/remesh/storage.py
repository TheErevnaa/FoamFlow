"""Disk budget and storage relief for a remeshing run (WP5.1).

A moving-body run writes a time directory per output, and every event writes a checkpoint (a full copy of the
restart state), a candidate (the rebuilt window plus the merged mesh) and a new ``constant/polyMesh``. On a big case
the run drive fills long before the run ends, and a solver that hits ENOSPC mid-write leaves a half written time.

This module holds the parts that do not belong in the driver loop:

* :class:`StorageConfig` and :func:`check_disk`: a per-run budget (GB the case folder may hold, 0 = off) and a
  free-space floor (GB that must stay free on the run drive, 0 = off), judged BEFORE a chunk and BEFORE an event
  against an estimate of what that step writes. A breach is reported as a ``disk: ...`` string; the driver turns
  it into the named stop ``disk`` (like ``contact`` / ``boundary``) and leaves the case at a state the next run
  resumes from.
* :func:`compress_old_checkpoints` / :func:`unpack_checkpoint`: committed checkpoints other than the newest are
  never read by a rollback, so their ``state`` folder can live as a ``state.tar.gz``. Rollback of the newest one is
  unchanged; :func:`unpack_checkpoint` restores a packed one on demand.
* :func:`step_bytes`: bytes a step needs, also used to report bytes per event.

The estimates are working rules, not measured physics: a chunk is estimated as one more copy of the newest time
directory, an event as ``EVENT_STATE_COPIES`` copies of the restart state (the checkpoint, the candidate and the window
rebuild workspace; the accept swap renames and writes nothing more) plus the checkpoint manifest (160 bytes per file)
and a 25 % margin. The margin is a safety factor, not a measured value; the measured
bytes per event are in ``_logs/REPORT_storage.md``.
"""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from typing import Callable, Optional

from foamflow.services.dynamic_mesh.remesh import time_archive as ta
from foamflow.services.dynamic_mesh.remesh.recovery import (
    COMMITTED_RECEIPT, ROLLED_BACK_RECEIPT, _cp_root, list_checkpoints, read_marker,
)

GB = 1024 ** 3
MARGIN = 1.25
# Copies of the restart state one event writes at its peak: the checkpoint, the candidate and the window
# rebuild workspace. Measured on the 2D square-body case (tests/test_remesh_storage_wsl.py, 1291 cells):
# the case folder grew 5.2x and 6.0x the restart state during events 1 and 2. A larger 3D case with a small
# window needs fewer copies, so this over-estimates there; a smaller window never needs more than the full mesh.
EVENT_STATE_COPIES = 6.0
STATE_TAR = 'state.tar.gz'


@dataclass
class StorageConfig:
    """What the Storage group of the remesh panel sets. Defaults are today's behaviour (nothing limited)."""
    archive_mode: str = 'rename'
    archive_dir: str = ''
    disk_budget_gb: float = 0.0            # 0 = no budget
    disk_free_floor_gb: float = 0.0        # 0 = no floor
    checkpoint_keep: int = 2
    compress_old_checkpoints: bool = False

    @property
    def limits_disk(self) -> bool:
        return self.disk_budget_gb > 0 or self.disk_free_floor_gb > 0


@dataclass
class DiskStatus:
    ok: bool
    reason: str = ''                       # 'disk: ...' when not ok
    used: int = 0                          # bytes the case folder holds
    free: int = 0                          # bytes free on the run drive
    need: int = 0                          # bytes the coming step is estimated to write


def dir_stats(path: str) -> tuple:
    """``(bytes, files)`` under ``path`` (symlinks are not followed)."""
    total = files = 0
    stack = [path]
    while stack:
        d = stack.pop()
        try:
            it = os.scandir(d)
        except OSError:
            continue
        with it:
            for e in it:
                try:
                    if e.is_symlink():
                        continue
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
                    else:
                        total += e.stat(follow_symlinks=False).st_size
                        files += 1
                except OSError:
                    pass
    return total, files


def dir_bytes(path: str) -> int:
    return dir_stats(path)[0]


def free_bytes(path: str, usage_fn: Optional[Callable] = None) -> int:
    """Bytes free on the drive holding ``path`` (``usage_fn(path)`` returns an object with ``.free``; tests inject it)."""
    probe = path
    while probe and not os.path.exists(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    return int((usage_fn or shutil.disk_usage)(probe or '.').free)


def _latest_time_dir(case_dir: str) -> str:
    times = ta._times(case_dir)
    return os.path.join(case_dir, times[-1][1]) if times else ''


def _fmt(n: int) -> str:
    return f'{n / GB:.3f} GB' if n >= GB // 10 else f'{n / (1024 ** 2):.3f} MB'


MANIFEST_BYTES_PER_FILE = 160          # a checkpoint manifest holds a path and a sha256 per file (about 130-160 bytes)


def state_stats(case_dir: str) -> tuple:
    """``(bytes, files)`` of the restart state a checkpoint copies: the newest time, ``constant/`` and ``system/``."""
    total = files = 0
    t = _latest_time_dir(case_dir)
    for d in ([t] if t else []) + [os.path.join(case_dir, s) for s in ('constant', 'system')]:
        b, f = dir_stats(d)
        total, files = total + b, files + f
    return total, files


def state_bytes(case_dir: str) -> int:
    return state_stats(case_dir)[0]


def step_bytes(case_dir: str, kind: str) -> int:
    """Estimated bytes the next ``kind`` ('chunk' or 'event') writes (see the module doc)."""
    t = _latest_time_dir(case_dir)
    if kind == 'chunk':
        b, f = dir_stats(t) if t else (0, 0)
        est = b
    else:
        b, f = state_stats(case_dir)
        est = EVENT_STATE_COPIES * b + MANIFEST_BYTES_PER_FILE * f
    return int(est * MARGIN)


def check_disk(case_dir: str, cfg: StorageConfig, kind: str, *, usage_fn: Optional[Callable] = None) -> DiskStatus:
    """Judge the budget and the free-space floor before a ``kind`` ('chunk' | 'event') step.

    Not ok when the case folder plus the step would exceed the budget, or when the free space after the step
    would fall below the floor. Also checks the archive drive for the ``move`` mode. With no limit set the
    result is ok and nothing is measured.
    """
    if not cfg.limits_disk and not (cfg.archive_mode == 'move' and cfg.disk_free_floor_gb > 0):
        return DiskStatus(True)
    need = step_bytes(case_dir, kind)
    used = dir_bytes(case_dir) if cfg.disk_budget_gb > 0 else 0
    free = free_bytes(case_dir, usage_fn)
    if cfg.disk_budget_gb > 0 and used + need > cfg.disk_budget_gb * GB:
        return DiskStatus(False, f'disk: the case folder holds {_fmt(used)} and the next {kind} needs about '
                                 f'{_fmt(need)}, over the budget of {cfg.disk_budget_gb:g} GB',
                          used, free, need)
    if cfg.disk_free_floor_gb > 0 and free - need < cfg.disk_free_floor_gb * GB:
        return DiskStatus(False, f'disk: {_fmt(free)} free on the run drive and the next {kind} needs about '
                                 f'{_fmt(need)}, below the floor of {cfg.disk_free_floor_gb:g} GB',
                          used, free, need)
    return DiskStatus(True, '', used, free, need)


def check_archive_drive(case_dir: str, cfg: StorageConfig, *, usage_fn: Optional[Callable] = None) -> DiskStatus:
    """For ``move``: the archive drive must hold the newest time directory more than the floor."""
    if cfg.archive_mode != 'move' or not cfg.archive_dir or cfg.disk_free_floor_gb <= 0:
        return DiskStatus(True)
    need = step_bytes(case_dir, 'chunk')
    free = free_bytes(cfg.archive_dir, usage_fn)
    if free - need < cfg.disk_free_floor_gb * GB:
        return DiskStatus(False, f'disk: {_fmt(free)} free on the archive drive {cfg.archive_dir}, below the '
                                 f'floor of {cfg.disk_free_floor_gb:g} GB', 0, free, need)
    return DiskStatus(True, '', 0, free, need)


# --------------------------------------------------------------------------
# Checkpoints
# --------------------------------------------------------------------------

def _cp_dir(case_dir: str, event: str) -> str:
    return os.path.join(_cp_root(case_dir), event)


def compress_old_checkpoints(case_dir: str, keep_uncompressed: int = 1) -> list:
    """Pack ``state/`` of the finished (COMMITTED or ROLLED_BACK) checkpoints except the newest
    ``keep_uncompressed``. Returns the events packed. The manifest stays, so listing and pruning are unchanged."""
    names = list_checkpoints(case_dir)
    active = (read_marker(case_dir) or {}).get('event')
    packed = []
    for ev in names[:max(0, len(names) - max(1, int(keep_uncompressed)))]:
        cp = _cp_dir(case_dir, ev)
        state = os.path.join(cp, 'state')
        if ev == active or not os.path.isdir(state):
            continue
        if not (os.path.isfile(os.path.join(cp, COMMITTED_RECEIPT)) or
                os.path.isfile(os.path.join(cp, ROLLED_BACK_RECEIPT))):
            continue
        ta.pack_dir(state, os.path.join(cp, STATE_TAR))
        shutil.rmtree(state)
        packed.append(ev)
    return packed


def unpack_checkpoint(case_dir: str, event: str) -> bool:
    """Bring a packed checkpoint's ``state/`` back (before a rollback to it). True when it was packed."""
    cp = _cp_dir(case_dir, event)
    tar = os.path.join(cp, STATE_TAR)
    if not os.path.isfile(tar):
        return False
    if not os.path.isdir(os.path.join(cp, 'state')):
        ta.unpack_dir(tar, cp)
    os.remove(tar)
    return True


def prune_to(case_dir: str, keep: int, protect: tuple = ()) -> list:
    """Delete the oldest checkpoints beyond ``keep`` (the same rule as the accept step, with the user's number)."""
    from foamflow.services.dynamic_mesh.remesh.recovery import prune_checkpoints, prune_retired_instances
    removed = prune_checkpoints(case_dir, max(1, int(keep)), protect=protect)
    if removed:
        prune_retired_instances(case_dir)
    return removed

