# -*- coding: utf-8 -*-
"""Pure-python Lagrangian logic: time-dir discovery, track stitching,
particle filtering and summary statistics (R2-T10..T13).

NO vtk / Qt imports — fully unit-testable. VTK conversion lives in
foamflow.base.render.lagrangian.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple


def listTimeDirs(caseDir: Path) -> List[Tuple[float, Path]]:
    """Sorted (timeValue, path) for numeric time directories with lagrangian data
    or fields. '0' included."""
    out = []
    for d in Path(caseDir).iterdir():
        if not d.is_dir():
            continue
        try:
            t = float(d.name)
        except ValueError:
            continue
        out.append((t, d))
    return sorted(out, key=lambda x: x[0])


def lagrangianTimeDirs(caseDir: Path, cloudName: str) -> List[Tuple[float, Path]]:
    from foamflow.base.render import particle_io  # root + processor*/, lagrangian/ + Lagrangian/
    return [(t, Path(caseDir) / n) for t, n in particle_io.caseCloudTimes(Path(caseDir), cloudName)]


def discoverAllClouds(caseDir: Path) -> List[str]:
    """Every cloud name in any time dir of the root or of ``processor*/`` (D-20),
    under ``lagrangian/`` (legacy) or ``Lagrangian/`` (v13, GFX-012). The times of
    ``lagrangianTimeDirs`` may not exist at the root for a decomposed-only case:
    ``sources.readCloud`` merges the processor clouds for them."""
    from foamflow.base.render import particle_io  # numpy only, no vtk / Qt
    caseDir = Path(caseDir)
    clouds = set(particle_io.caseClouds(caseDir))
    return sorted(clouds)


# ---------------------------------------------------------------------- #
# Track stitching (R2-T12): key = (origProcId, origId)
# ---------------------------------------------------------------------- #
@dataclass
class Frame:
    """One cloud snapshot. Parallel lists indexed by particle."""
    time: float
    positions: Sequence[Tuple[float, float, float]]
    origIds: Sequence[int]
    origProcIds: Sequence[int]              # may be empty -> all proc 0
    fields: Dict[str, Sequence[float]] = field(default_factory=dict)


@dataclass
class Track:
    key: Tuple[int, int]                    # (origProcId, origId)
    times: List[float] = field(default_factory=list)
    positions: List[Tuple[float, float, float]] = field(default_factory=list)
    fields: Dict[str, List[float]] = field(default_factory=dict)

    @property
    def residenceTime(self) -> float:
        return self.times[-1] - self.times[0] if len(self.times) > 1 else 0.0


def stitchTracks(frames: Sequence[Frame], historyLength: Optional[int] = None
                 ) -> List[Track]:
    """Stitch particle positions across time frames into per-particle tracks.

    Keyed strictly by (origProcId, origId) so particles never cross-link
    (R2-T12 DoD). historyLength limits each track to its last N samples.
    """
    tracks: Dict[Tuple[int, int], Track] = {}
    for frame in sorted(frames, key=lambda f: f.time):
        n = len(frame.positions)
        procs = frame.origProcIds if len(frame.origProcIds) == n else [0] * n
        for i in range(n):
            key = (int(procs[i]), int(frame.origIds[i]))
            tr = tracks.get(key)
            if tr is None:
                tr = tracks[key] = Track(key=key)
                for name in frame.fields:
                    tr.fields[name] = []
            tr.times.append(frame.time)
            tr.positions.append(tuple(frame.positions[i]))
            for name, vals in frame.fields.items():
                tr.fields.setdefault(name, []).append(vals[i] if i < len(vals) else math.nan)

    result = sorted(tracks.values(), key=lambda t: t.key)
    if historyLength and historyLength > 0:
        for tr in result:
            tr.times = tr.times[-historyLength:]
            tr.positions = tr.positions[-historyLength:]
            tr.fields = {k: v[-historyLength:] for k, v in tr.fields.items()}
    return result


# ---------------------------------------------------------------------- #
# Filters (R2-T13)
# ---------------------------------------------------------------------- #
def filterIndices(n: int,
                  fieldValues: Optional[Sequence[float]] = None,
                  fieldMin: Optional[float] = None,
                  fieldMax: Optional[float] = None,
                  everyNth: int = 1,
                  maxCount: Optional[int] = None) -> List[int]:
    """Indices of particles passing range filter, then every-Nth, then a
    deterministic uniform subsample down to maxCount."""
    idx = list(range(n))
    if fieldValues is not None and (fieldMin is not None or fieldMax is not None):
        lo = -math.inf if fieldMin is None else fieldMin
        hi = math.inf if fieldMax is None else fieldMax
        idx = [i for i in idx if i < len(fieldValues) and lo <= fieldValues[i] <= hi]
    if everyNth > 1:
        idx = idx[::everyNth]
    if maxCount is not None and maxCount > 0 and len(idx) > maxCount:
        step = len(idx) / maxCount
        idx = [idx[int(i * step)] for i in range(maxCount)]
    return idx


# ---------------------------------------------------------------------- #
# Stats (R2-T13 / G-D7)
# ---------------------------------------------------------------------- #
@dataclass
class CloudStats:
    count: int = 0
    dMin: Optional[float] = None
    dMax: Optional[float] = None
    dMean: Optional[float] = None
    totalMass: Optional[float] = None       # requires d and rho
    ageMin: Optional[float] = None
    ageMax: Optional[float] = None


def computeStats(diameters: Optional[Sequence[float]],
                 rho: Optional[Sequence[float]] = None,
                 ages: Optional[Sequence[float]] = None,
                 nParticles: Optional[Sequence[float]] = None,
                 count: Optional[int] = None) -> CloudStats:
    st = CloudStats()
    st.count = count if count is not None else (len(diameters) if diameters else 0)
    if diameters:
        st.dMin = min(diameters)
        st.dMax = max(diameters)
        st.dMean = sum(diameters) / len(diameters)
        if rho and len(rho) == len(diameters):
            mass = 0.0
            for i, d in enumerate(diameters):
                m = rho[i] * math.pi / 6.0 * d ** 3
                if nParticles and i < len(nParticles):
                    m *= nParticles[i]
                mass += m
            st.totalMass = mass
    if ages:
        st.ageMin = min(ages)
        st.ageMax = max(ages)
    return st


def histogram(values: Sequence[float], bins: int = 20,
              vmin: Optional[float] = None, vmax: Optional[float] = None
              ) -> Tuple[List[float], List[int]]:
    """(bin edges [bins+1], counts [bins]). Pure python (P-3 backend)."""
    if not values:
        return [], []
    lo = min(values) if vmin is None else vmin
    hi = max(values) if vmax is None else vmax
    if hi <= lo:
        hi = lo + 1.0
    bins = max(1, int(bins))
    width = (hi - lo) / bins
    edges = [lo + i * width for i in range(bins + 1)]
    counts = [0] * bins
    for v in values:
        if lo <= v <= hi:
            i = min(bins - 1, int((v - lo) / width))
            counts[i] += 1
    return edges, counts
