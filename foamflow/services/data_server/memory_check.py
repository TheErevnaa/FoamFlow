# -*- coding: utf-8 -*-
"""Memory check before a read (README "Memory check"; plan design item 8).

Estimated from the polyMesh headers only (``foamflow.mesh.preview.read_counts``: owner ``note`` line and list
counts), never from ``GetActualMemorySize()`` (wrong by orders of magnitude with cell-to-point on).

Rates (GB per million cells) from V1 Q3 (motorBike, test PC 1) and V2 (hex and polyhedral blocks, test PC 2):
peak working set 0.4 one folder / 0.5 processor folders for hex-like meshes, 1.0 / 1.2 with polyhedra; commit
0.9 hex-like, 2.0 with polyhedra (snappyHexMesh-like, motorBike 1.9).  The window keeps a copy of the volume
blocks it gets back (0.3 per million cells) until A2.4 moves the filters into the server.
"""
from __future__ import annotations

import gzip
import re
from pathlib import Path

GB = 1024 ** 3

#: faces per cell above which a mesh is counted as one with polyhedra (hex: about 3.0)
POLY_FACES_PER_CELL = 3.4
RATES = {
    # (polyhedra, decomposed): (peak working set, commit) in GB per million cells
    (False, False): (0.4, 0.9),
    (False, True): (0.5, 0.9),
    (True, False): (1.0, 2.0),
    (True, True): (1.2, 2.0),
}
WINDOW_COPY_RATE = 0.3
#: bytes per cell and component of a field held by the reader: cell value + point value (cell-to-point)
FIELD_BYTES = 4 * 2
_COMPONENTS = {'Scalar': 1, 'Vector': 3, 'SymmTensor': 6, 'Tensor': 9, 'SphericalTensor': 1}
_CLASS = re.compile(rb'class\s+(vol|point)(\w+?)Field\s*;')
_ARCH = re.compile(rb'arch\s+"[^"]*label\s*=\s*(\d+)')


def regionsOf(caseRoot) -> list:
    """'' for a single-region mesh, else the region names that hold a polyMesh."""
    base = Path(caseRoot) / 'constant'
    if not base.is_dir():
        proc = Path(caseRoot) / 'processor0' / 'constant'
        base = proc if proc.is_dir() else base
    if (base / 'polyMesh').is_dir():
        return ['']
    try:
        return sorted(p.name for p in base.iterdir() if (p / 'polyMesh').is_dir())
    except OSError:
        return []


def _head(path: Path, size: int = 4096) -> bytes:
    for candidate in (path, path.with_name(path.name + '.gz')):
        try:
            if candidate.suffix == '.gz':
                with gzip.open(candidate, 'rb') as f:
                    return f.read(size)
            with open(candidate, 'rb') as f:
                return f.read(size)
        except OSError:
            continue
    return b''


def labelBits(caseRoot, regions=None, decomposed=False) -> int:
    """32 or 64, from the ``arch`` line of the owner header (32 when it does not say)."""
    for rname in regions if regions is not None else regionsOf(caseRoot):
        base = Path(caseRoot) / ('processor0' if decomposed else '') / 'constant'
        mesh = base / rname / 'polyMesh' if rname else base / 'polyMesh'
        match = _ARCH.search(_head(mesh / 'owner'))
        if match:
            return int(match.group(1))
    return 32


def fieldComponents(timeDir) -> int:
    """Sum of the components of the vol fields of a time folder (headers only)."""
    total = 0
    if timeDir is None:
        return 0
    try:
        files = [p for p in Path(timeDir).rglob('*') if p.is_file()]
    except OSError:
        return 0
    for path in files:
        if 'uniform' in path.parts:
            continue
        match = _CLASS.search(_head(path, 2048))
        if match and match.group(1) == b'vol':
            total += _COMPONENTS.get(match.group(2).decode('ascii', 'replace'), 1)
    return total


def estimate(caseRoot, decomposed: bool, timeDirs=(), withFields=True, windowCopy=True) -> dict:
    """Header-only estimate of a read: cells, polyhedra guess, needed peak working set and commit (bytes)."""
    from foamflow.mesh.preview import Unsupported, read_counts
    layout = 'decomposed' if decomposed else 'reconstructed'
    cells = faces = 0
    known = True
    for rname in regionsOf(caseRoot) or ['']:
        counts = read_counts(caseRoot, rname or None, layout=layout)
        if isinstance(counts, Unsupported) or counts.cells is None:
            known = False
            if not isinstance(counts, Unsupported):
                faces += counts.faces
                cells += max(1, counts.faces // 3)
            continue
        cells += counts.cells
        faces += counts.faces
    poly = cells > 0 and faces / cells > POLY_FACES_PER_CELL
    peakRate, commitRate = RATES[(poly, bool(decomposed))]
    million = cells / 1e6
    fieldBytes = 0
    if withFields:
        components = sum(fieldComponents(d) for d in timeDirs)
        fieldBytes = cells * components * FIELD_BYTES
    copy = million * WINDOW_COPY_RATE * GB if windowCopy else 0
    return {
        'cells': cells,
        'faces': faces,
        'countsKnown': known,
        'polyhedra': poly,
        'decomposed': bool(decomposed),
        'peakBytes': int(million * peakRate * GB + fieldBytes + copy),
        'commitBytes': int(million * commitRate * GB + fieldBytes + copy),
        'label64': labelBits(caseRoot, decomposed=decomposed) == 64,
    }


def available(limits=None) -> dict:
    """Free RAM and free commit (RAM + page file) now, in bytes; ``limits`` overrides (tests)."""
    if limits:
        return {'freeRam': int(limits['freeRam']), 'freeCommit': int(limits.get('freeCommit', limits['freeRam']))}
    windows = _windowsMemory()
    if windows is not None:
        return windows
    import psutil
    vm = psutil.virtual_memory()
    try:
        swap = psutil.swap_memory()
        freeCommit = vm.available + swap.free
    except Exception:  # noqa: BLE001
        freeCommit = vm.available
    return {'freeRam': int(vm.available), 'freeCommit': int(freeCommit)}


def _windowsMemory():
    """``GlobalMemoryStatusEx``: free RAM and free commit in one call (psutil's swap_memory takes 0.3 s on
    Windows, longer than a small case's whole read)."""
    import os
    if os.name != 'nt':
        return None
    import ctypes
    from ctypes import wintypes

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [('dwLength', wintypes.DWORD), ('dwMemoryLoad', wintypes.DWORD),
                    ('ullTotalPhys', ctypes.c_ulonglong), ('ullAvailPhys', ctypes.c_ulonglong),
                    ('ullTotalPageFile', ctypes.c_ulonglong), ('ullAvailPageFile', ctypes.c_ulonglong),
                    ('ullTotalVirtual', ctypes.c_ulonglong), ('ullAvailVirtual', ctypes.c_ulonglong),
                    ('ullAvailExtendedVirtual', ctypes.c_ulonglong)]

    status = MEMORYSTATUSEX()
    status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    # ullTotalPageFile / ullAvailPageFile are the commit limit and the commit still free (RAM + page file)
    return {'freeRam': int(status.ullAvailPhys), 'freeCommit': int(status.ullAvailPageFile)}


def verdict(est: dict, limits=None):
    """None when the read fits, else ``(message, details)``."""
    free = available(limits)
    if est['peakBytes'] <= free['freeRam'] and est['commitBytes'] <= free['freeCommit']:
        return None
    details = {
        'cells': est['cells'],
        'polyhedra': est['polyhedra'],
        'needGB': round(est['peakBytes'] / GB, 2),
        'freeGB': round(free['freeRam'] / GB, 2),
        'commitGB': round(est['commitBytes'] / GB, 2),
        'freeCommitGB': round(free['freeCommit'] / GB, 2),
        'offers': ['boundary only', 'fewer fields'],
    }
    message = (f'This read does not fit in memory: {est["cells"] / 1e6:.2f} M cells need about '
               f'{details["needGB"]} GB of RAM ({details["freeGB"]} GB free) and {details["commitGB"]} GB of '
               f'commit ({details["freeCommitGB"]} GB free in RAM and page file). The boundary alone can be shown, '
               f'or fewer fields read.')
    return message, details
