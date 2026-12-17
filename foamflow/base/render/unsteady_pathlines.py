#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Time-dependent pathlines and streaklines across written times (P4 GFX-12).

A pathlines graphic traced the velocity of ONE time (vtkStreamTracer: steady
streamlines).  With ``stream.unsteady`` set, particles are released at the
seeds and moved through the written velocity fields in time instead:

``pathlines``    each seed releases one particle at the release time; its line
                 is where that particle went up to the graphic's time.
``streaklines``  each seed releases a particle at every time step from the
                 release time on; the line joins those particles, at the
                 graphic's time, in release order (dye injected at the seed).

The velocity at (x, t) is the written field linearly interpolated in time
between the two written times around t (and in space by the mesh cells), the
time integration is midpoint (RK2) with ``steps`` equal steps from the release
time to the graphic's time.  A particle that leaves the mesh stops there.

Output (what the steady tracer gave, so colouring and styles still apply):
lines, point arrays of every field both snapshots carry (blended in time),
``IntegrationTime`` (time since release; for streaklines the particle age) and
cell array ``SeedIds``.

Keys (DisplayItem.properties):
    stream.unsteady          'steady' (default) | 'pathlines' | 'streaklines'
    stream.unsteady.release  release time; '' = the first written time
    stream.unsteady.steps    time steps from release to the graphic's time (50)

No Qt imports.  ``trace`` takes an async ``load(time) -> vtkDataSet`` so the
caller decides how a written time is read, and an optional ``run`` so the
caller decides where the integration runs (GH R3S S-P4: off the GUI thread,
two snapshots held at a time, cancellable, with progress).
"""
from __future__ import annotations

import bisect
import threading
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Dict, List, Optional, Sequence

import numpy as np
from vtkmodules.util.numpy_support import numpy_to_vtk, vtk_to_numpy
from vtkmodules.vtkCommonCore import vtkIntArray, vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData

MODE_KEY = 'stream.unsteady'
RELEASE_KEY = 'stream.unsteady.release'
STEPS_KEY = 'stream.unsteady.steps'
MODES = ('steady', 'pathlines', 'streaklines')
DEFAULT_STEPS = 50
MAX_STEPS = 100000


@dataclass
class Settings:
    mode: str = 'steady'
    release: Optional[float] = None
    steps: int = DEFAULT_STEPS

    @property
    def unsteady(self) -> bool:
        return self.mode in ('pathlines', 'streaklines')


def settings(props: dict) -> Settings:
    mode = str(props.get(MODE_KEY, 'steady') or 'steady')
    if mode not in MODES:
        mode = 'steady'
    try:
        text = str(props.get(RELEASE_KEY, '') or '').strip()
        release = float(text) if text else None
    except ValueError:
        release = None
    try:
        steps = int(float(props.get(STEPS_KEY, DEFAULT_STEPS)))
    except (TypeError, ValueError):
        steps = DEFAULT_STEPS
    return Settings(mode, release, max(1, min(MAX_STEPS, steps)))


def problems(props: dict) -> List[str]:
    """Input problems of the stored keys (editor check)."""
    out = []
    text = str(props.get(RELEASE_KEY, '') or '').strip()
    if text:
        try:
            if not np.isfinite(float(text)):
                raise ValueError
        except ValueError:
            out.append(f'Release time: "{text}" is not a number')
    raw = props.get(STEPS_KEY)
    if raw not in (None, ''):
        try:
            v = float(raw)
            if not (v >= 1 and v == int(v) and v <= MAX_STEPS):
                raise ValueError
        except (TypeError, ValueError):
            out.append(f'Time steps: "{raw}" should be a whole number from 1 to {MAX_STEPS}')
    return out


# --------------------------------------------------------------------------- #
# velocity in space and time
# --------------------------------------------------------------------------- #
def bracket(times: Sequence[float], t: float):
    """(i0, i1, w): t lies between times[i0] and times[i1], weight w on i1.
    Clamped to the ends."""
    if len(times) == 1 or t <= times[0]:
        return 0, 0, 0.0
    if t >= times[-1]:
        n = len(times) - 1
        return n, n, 0.0
    i1 = bisect.bisect_right(times, t)
    i0 = i1 - 1
    span = times[i1] - times[i0]
    return i0, i1, (t - times[i0]) / span if span > 0 else 0.0


class _Probe:
    """Point-data values of one snapshot at arbitrary points.

    R11.14 A2.4 P3: the sample is the volume operation ``stream.unsteady``
    (``foamflow.volume_ops.flow_ops``), run where the volume is.  ``data`` is
    a ``VolumeRef`` (the loader held that written time; ``close`` releases it)
    or, for a caller that still holds the grid, the grid itself."""

    def __init__(self, data):
        from foamflow.volume_ops import flow_ops
        self.data = data
        self._volume = data if flow_ops.isVolumeRef(data) else flow_ops.adhocView(data)

    def at(self, xyz: np.ndarray):
        from foamflow.volume_ops import flow_ops
        found = flow_ops.call('stream.unsteady',
                              {'points': np.ascontiguousarray(xyz, dtype=float)}, self._volume)
        return found.value['valid'], found.value['arrays']

    def close(self) -> None:
        """Release the held written time (a ref the loader made for this trace)."""
        from foamflow.volume_ops import flow_ops
        if flow_ops.isVolumeRef(self.data):
            from foamflow import volume_ops
            volume_ops.release(self.data)
        self._volume = None


class Window:
    """u(x, t) and the other arrays from the written snapshots, holding at
    most two of them (GH R3S S-P4).

    The trace only moves forward in time, so the snapshots it needs are the
    one or two around the time it samples now; older ones are dropped before
    the next one is read.  The sampling is the one of every snapshot held at
    once: linear in time between the two written times around t."""

    LIMIT = 2

    def __init__(self, times: Sequence[float], vector: str):
        self.times = list(times)
        self.vector = vector
        self.probes: Dict[float, _Probe] = {}
        self.loads = 0          # snapshots read
        self.peak = 0           # most snapshots held at once

    def needed(self, t: float) -> List[float]:
        i0, i1, w = bracket(self.times, t)
        if i1 == i0 or w == 0.0:
            return [self.times[i0]]
        return [self.times[i0], self.times[i1]]

    def missing(self, t: float) -> List[float]:
        return [tm for tm in self.needed(t) if tm not in self.probes]

    def keepOnly(self, times: Sequence[float]) -> None:
        """Drop every snapshot not in ``times`` (before the next is read)."""
        for tm in [tm for tm in self.probes if tm not in times]:
            self.probes.pop(tm).close()

    def put(self, t: float, data) -> None:
        self.probes[t] = _Probe(data)
        self.loads += 1
        self.peak = max(self.peak, len(self.probes))
        if len(self.probes) > self.LIMIT:
            raise AssertionError(f'{len(self.probes)} snapshots held')

    def sample(self, xyz: np.ndarray, t: float):
        """(valid, arrays) at time t, linear in time between snapshots."""
        i0, i1, w = bracket(self.times, t)
        v0, a0 = self.probes[self.times[i0]].at(xyz)
        if i1 == i0 or w == 0.0:
            return v0, a0
        v1, a1 = self.probes[self.times[i1]].at(xyz)
        names = [n for n in a0 if n in a1 and a0[n].shape == a1[n].shape]
        return v0 & v1, {n: (1 - w) * a0[n] + w * a1[n] for n in names}

    def velocity(self, xyz: np.ndarray, t: float):
        valid, arrays = self.sample(xyz, t)
        u = arrays.get(self.vector)
        if u is None or u.shape[1] != 3:
            raise KeyError(self.vector)
        return valid, u


# --------------------------------------------------------------------------- #
# pathlines / streaklines
# --------------------------------------------------------------------------- #
# The integrations are generators: they yield (kind, points, time) and get the
# velocity ('u': (valid, u)) or every array ('all': (valid, arrays)) there.
# The driver (Trace.advance) answers from the snapshots it holds and stops
# when the next answer needs a snapshot it has not read yet.
VELOCITY, ARRAYS = 'u', 'all'


@dataclass
class Result:
    polyData: vtkPolyData
    notes: List[str] = field(default_factory=list)
    release: float = 0.0
    end: float = 0.0
    times: List[float] = field(default_factory=list)
    loads: int = 0          # snapshots read
    peak: int = 0           # most snapshots held at once


def _step(x: np.ndarray, t: float, dt: float):
    """Midpoint step of every particle in x; (valid, new x)."""
    v1, u1 = yield VELOCITY, x, t
    mid = x + 0.5 * dt * u1
    v2, u2 = yield VELOCITY, mid, t + 0.5 * dt
    return v1 & v2, x + dt * u2


def pathlines(seeds: np.ndarray, release: float, end: float, steps: int):
    """[(seed id, positions (k, 3), times (k,))] per seed, and the samples
    [(step, seed ids, arrays)]: every array at each point at its own time."""
    dt = (end - release) / steps
    x = np.asarray(seeds, float).copy()
    alive = (yield VELOCITY, x, release)[0]
    tracks = [[p.copy()] for p in x]
    times = [[release] for _ in x]
    first = np.flatnonzero(alive)
    samples = []
    if len(first):
        samples.append((0, first, (yield ARRAYS, x[first], release)[1]))
    t = release
    for s in range(1, steps + 1):
        idx = np.flatnonzero(alive)
        if not len(idx):
            break
        ok, nx = yield from _step(x[idx], t, dt)
        t += dt
        for j, k in enumerate(idx):
            if ok[j]:
                x[k] = nx[j]
                tracks[k].append(nx[j].copy())
                times[k].append(t)
            else:
                alive[k] = False
        moved = np.flatnonzero(ok)
        if len(moved):
            samples.append((s, idx[moved], (yield ARRAYS, nx[moved], t)[1]))
    lines = [(k, np.array(tracks[k]), np.array(times[k])) for k in range(len(x))]
    return lines, samples


def streaklines(seeds: np.ndarray, release: float, end: float, steps: int):
    """[(seed id, positions (k, 3), release times (k,))]: per seed, the
    particles released at every step, newest (at the seed) first."""
    seeds = np.asarray(seeds, float)
    dt = (end - release) / steps
    pos = np.zeros((0, 3))
    seedOf = np.zeros(0, int)
    born = np.zeros(0)
    t = release
    for _ in range(steps):
        pos = np.vstack([pos, seeds])
        seedOf = np.concatenate([seedOf, np.arange(len(seeds))])
        born = np.concatenate([born, np.full(len(seeds), t)])
        ok, nx = yield from _step(pos, t, dt)
        pos, seedOf, born = nx[ok], seedOf[ok], born[ok]
        t += dt
    pos = np.vstack([pos, seeds])                    # the particle at the seed now
    seedOf = np.concatenate([seedOf, np.arange(len(seeds))])
    born = np.concatenate([born, np.full(len(seeds), end)])
    out = []
    for k in range(len(seeds)):
        sel = np.flatnonzero(seedOf == k)
        order = sel[np.argsort(-born[sel], kind='stable')]
        out.append((k, pos[order], born[order]))
    return out


def toPolyData(lines, mode: str, end: float, vector: str, samples=None):
    """The lines as polydata; a generator, as it samples the arrays at the
    graphic time (streaklines).  Pathlines bring their ``samples``."""
    pts_all, ages, ids, cells = [], [], [], vtkCellArray()
    offset: Dict[int, int] = {}
    n = 0
    for seed, xyz, tt in lines:
        if len(xyz) < 2:
            continue
        cells.InsertNextCell(len(xyz))
        for i in range(len(xyz)):
            cells.InsertCellPoint(n + i)
        offset[seed] = n
        n += len(xyz)
        pts_all.append(xyz)
        if mode == 'pathlines':
            ages.append(tt - tt[0])
        else:
            ages.append(end - tt)
        ids.append(seed)
    pd = vtkPolyData()
    if not n:
        pd.SetPoints(vtkPoints())
        return pd
    xyz = np.vstack(pts_all)
    pts = vtkPoints()
    pts.SetData(numpy_to_vtk(xyz, deep=True))
    pd.SetPoints(pts)
    pd.SetLines(cells)
    # field arrays at each point at its own time (pathlines: sampled while
    # tracing, at each step's time; streaklines: all at the graphic time)
    if mode == 'pathlines':
        batches = []
        for step, seedIds, got in samples or ():
            keep = [j for j, k in enumerate(seedIds) if int(k) in offset]
            if keep:
                rows = np.array([offset[int(seedIds[j])] + step for j in keep])
                batches.append((rows, {name: values[keep] for name, values in got.items()}))
    else:
        _valid, got = yield ARRAYS, xyz, end
        batches = [(np.arange(len(xyz)), got)]
    arrays: Dict[str, np.ndarray] = {}
    for rows, got in batches:
        for name, values in got.items():
            if name not in arrays:
                arrays[name] = np.zeros((len(xyz), values.shape[1]))
            if arrays[name].shape[1] == values.shape[1]:
                arrays[name][rows] = values
    for name, values in arrays.items():
        arr = numpy_to_vtk(np.ascontiguousarray(values if values.shape[1] > 1 else values[:, 0]),
                           deep=True)
        arr.SetName(name)
        pd.GetPointData().AddArray(arr)
    age = numpy_to_vtk(np.concatenate(ages).astype(float), deep=True)
    age.SetName('IntegrationTime')
    pd.GetPointData().AddArray(age)
    if vector in arrays:
        pd.GetPointData().SetActiveVectors(vector)
    seedIds = vtkIntArray()
    seedIds.SetName('SeedIds')
    for s in ids:
        seedIds.InsertNextValue(int(s))
    pd.GetCellData().AddArray(seedIds)
    return pd


class Cancelled(Exception):
    """The trace was cancelled (raised in the worker, never shown)."""


class Trace:
    """One pathlines / streaklines trace as resumable steps (no Qt, no asyncio).

    ``needs()`` lists the written times to read next (``give`` them), and
    ``advance`` runs the integration until it needs another snapshot, ran
    for ``budget`` seconds, or is done (``result`` set).  ``advance`` does
    the VTK and numpy work, so the caller runs it off the GUI thread."""

    def __init__(self, seeds: np.ndarray, times: Sequence[float], vector: str,
                 cfg: Settings, end: float):
        times = sorted(float(t) for t in times)
        self.cfg = cfg
        self.end = float(end)
        self.release = self.end
        self.used: List[float] = []
        self.notes: List[str] = []
        self.result: Optional[Result] = None
        self.progress = 0.0
        self._gen = None
        self._request = None
        empty = vtkPolyData()
        empty.SetPoints(vtkPoints())
        self.window = Window([], vector)
        if not times:
            self.result = Result(empty, ['no written times to trace through'])
            return
        release = times[0] if cfg.release is None else float(cfg.release)
        self.release = release
        end = self.end
        if release < times[0] - 1e-12:
            self.notes.append(f'release time {release:g} is before the first written time '
                              f'{times[0]:g}: the velocity there is the first written field')
        if end > times[-1] + 1e-12:
            self.notes.append(f'the graphic time {end:g} is after the last written time '
                              f'{times[-1]:g}')
        if not end > release:
            self.result = Result(empty, self.notes + [
                f'nothing to trace: the release time {release:g} is not before the graphic '
                f'time {end:g}'], release, end)
            return
        i0 = max(0, bisect.bisect_right(times, release) - 1)
        i1 = min(len(times), bisect.bisect_left(times, end) + 1)
        self.used = times[i0:i1]
        self.window = Window(self.used, vector)
        seeds = np.asarray(seeds, float).reshape(-1, 3)
        if not len(seeds):
            self.result = Result(empty, self.notes + ['no seed points'], release, end, self.used)
            return
        self._gen = self._run(seeds)
        self._request = next(self._gen)

    def _run(self, seeds):
        cfg, end = self.cfg, self.end
        if cfg.mode == 'streaklines':
            lines = yield from streaklines(seeds, self.release, end, cfg.steps)
            samples = None
        else:
            lines, samples = yield from pathlines(seeds, self.release, end, cfg.steps)
        pd = yield from toPolyData(lines, cfg.mode, end, self.window.vector, samples)
        return pd

    def needs(self) -> List[float]:
        """The written times to read before ``advance`` can go on."""
        if self.result is not None or self._request is None:
            return []
        return self.window.missing(self._request[2])

    def neededNow(self) -> List[float]:
        """Every snapshot the next sample reads (the ones to keep)."""
        return [] if self._request is None else self.window.needed(self._request[2])

    def give(self, t: float, data) -> None:
        """Hold snapshot ``t``; the ones the trace has passed are dropped first."""
        self.window.keepOnly(self.neededNow())
        self.window.put(t, data)

    def advance(self, budget: Optional[float] = None, abort=None) -> bool:
        """Run until done (True), a snapshot is missing or ``budget`` seconds
        passed (False).  ``abort`` (threading.Event) raises ``Cancelled``."""
        if self.result is not None:
            return True
        deadline = None if budget is None else time.perf_counter() + budget
        span = self.end - self.release
        while True:
            if abort is not None and abort.is_set():
                raise Cancelled()
            kind, xyz, t = self._request
            if self.window.missing(t):
                return False
            answer = (self.window.velocity(xyz, t) if kind == VELOCITY
                      else self.window.sample(xyz, t))
            self.progress = min(1.0, max(0.0, (t - self.release) / span))
            try:
                self._request = self._gen.send(answer)
            except StopIteration as stop:
                self._finish(stop.value)
                return True
            if deadline is not None and time.perf_counter() > deadline:
                return False

    def _finish(self, pd) -> None:
        notes = list(self.notes)
        if not pd.GetNumberOfCells():
            notes.append('no particle moved inside the mesh')
        self.window.keepOnly(())
        self._gen = self._request = None
        self.progress = 1.0
        self.result = Result(pd, notes, self.release, self.end, self.used,
                             self.window.loads, self.window.peak)


async def trace(seeds: np.ndarray, times: Sequence[float],
                load: Callable[[float], Awaitable[object]], vector: str,
                cfg: Settings, end: float, *, run=None,
                progress: Optional[Callable[[float], None]] = None,
                budget: Optional[float] = None) -> Result:
    """Pathlines / streaklines from ``cfg.release`` (else the first written
    time) to ``end``; ``load(t)`` gives the snapshot of written time t.

    GH R3S (S-P4): at most two snapshots are held, each read when the trace
    reaches it.  ``run(fn, *args)`` (e.g. ``vtk_threads.vtk_run_in_thread``)
    runs the integration off the calling thread, ``budget`` seconds at a
    time with ``progress(fraction)`` called in between; without ``run`` it
    runs here.  Cancelling the awaiting task stops the integration at its
    next sample."""
    job = Trace(seeds, times, vector, cfg, end)
    abort = threading.Event()
    try:
        while job.result is None:
            for t in job.needs():
                job.window.keepOnly(job.neededNow())
                data = await load(t)
                job.give(t, data)
            if run is None:
                job.advance(budget, abort)
            else:
                await run(job.advance, budget, abort)
            if progress is not None and job.result is None:
                progress(job.progress)
    except BaseException:
        abort.set()       # a worker step still running stops at its next sample
        job.window.keepOnly(())     # R11.14 A2.4 P3: the held written times go
        raise
    return job.result
