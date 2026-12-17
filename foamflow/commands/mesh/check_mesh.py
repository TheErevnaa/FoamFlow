#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""checkMesh output -> table rows, summary counts and the command line (WP-35).

Qt-free on purpose: the mesh strip, the quality dialog, the ``mesh`` command family and
the tests all use it. Moved here from ``foamflow/view/main_window/menu/mesh/check_mesh_parser.py``
(S5-4), which is now this same module object under its old name.

``foamflow.openfoam.mesh_quality`` already parses a handful of scalar metrics; this module keeps
the *row* structure of the output (one row per check, with its OK / warning / failed state), which
is what the quality table and the CSV export need.

Status rules (OpenFOAM ``checkMesh``):
- a line starting with ``***`` is a FAILED check (it is also counted by "Failed N mesh checks.");
- a line starting with a single ``*`` is a warning;
- a line ending in ``OK`` / ``OK.`` is a passed check;
- "Mesh OK." only counts when no failed row exists.
"""

from __future__ import annotations

import logging
import csv
import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

OK, WARN, FAILED = 'ok', 'warn', 'failed'

#: OpenFOAM defaults for the two threshold options.
DEFAULT_NON_ORTH = 70.0
DEFAULT_SKEW = 4.0
DEFAULT_ASPECT = 1000.0

#: Written by "highlight failing cells".  Single constant so a v13 spelling difference is a
#: one-line change (verify with ``checkMesh -help`` in the Solver Environment).
WRITE_SURFACES_FLAG = '-writeSurfaces'


@dataclass
class CheckRow:
    group: str
    check: str
    value: str = ''
    limit: str = ''
    status: str = OK

    def asList(self):
        return [self.group, self.check, self.value, self.limit, self.status]


@dataclass
class CheckMeshResult:
    cells: int = 0
    faces: int = 0
    points: int = 0
    patches: int = 0
    regions: int = 0                 # number of "Mesh stats" blocks (one per region)
    topologyRegions: Optional[int] = None
    is2D: Optional[bool] = None      # None = not reported
    meshOkLine: bool = False         # the text contains "Mesh OK."
    failedChecks: int = 0            # from "Failed N mesh checks." (or the *** count)
    rows: list = field(default_factory=list)
    writtenSets: list = field(default_factory=list)   # e.g. 'nonOrthoFaces'
    bbox: str = ''
    returncode: Optional[int] = None  # exit code of the checkMesh run, when known

    @property
    def runFailed(self):
        """checkMesh stopped with an error before it reported anything."""
        return bool(self.returncode) and not self.rows and not self.cells

    @property
    def failedRows(self):
        return [r for r in self.rows if r.status == FAILED]

    @property
    def warnRows(self):
        return [r for r in self.rows if r.status == WARN]

    @property
    def meshOk(self):
        return self.meshOkLine and not self.failedRows and self.failedChecks == 0

    @property
    def quality(self):
        """'ok' | 'warn' | 'failed' | 'unknown' (nothing recognisable was parsed)."""
        if self.runFailed:
            return FAILED
        if not self.rows and not self.cells:
            return 'unknown'
        if self.failedRows or self.failedChecks:
            return FAILED
        if self.warnRows:
            return WARN
        return OK if self.meshOkLine else 'unknown'

    def summaryText(self):
        q = self.quality
        if self.runFailed:
            return 'check failed'
        if q == 'unknown':
            return 'not checked'
        if q == FAILED:
            n = self.failedChecks or len(self.failedRows)
            return '%d failed' % n
        if q == WARN:
            return '%d warning%s' % (len(self.warnRows), '' if len(self.warnRows) == 1 else 's')
        return 'Mesh OK'


# --------------------------------------------------------------------------- parsing

_STAT_KEYS = {'points': 'points', 'faces': 'faces', 'cells': 'cells',
              'boundary patches': 'patches'}
_STAT_RE = re.compile(r'^(points|internal points|faces|internal faces|cells|faces per cell|'
                      r'boundary patches|point zones|face zones|cell zones):\s+(\d+)\s*$')
_NUM = r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?'
_STARS_RE = re.compile(r'^(\*+)\s*(.*)$')
_FAILED_N_RE = re.compile(r'^Failed\s+(\d+)\s+mesh checks?\b')


def _status_of(stars: str) -> Optional[str]:
    if len(stars) >= 2:   # FA-A14-6: v13 '**' (coupled point location) is a failed check, checkGeometry.C:484, :833-834
        return FAILED
    if stars:
        return WARN
    return None


def parseCheckMesh(text: str, nonOrth: float = DEFAULT_NON_ORTH,
                   skew: float = DEFAULT_SKEW) -> CheckMeshResult:
    """Parse the text printed by ``checkMesh [-allGeometry -allTopology]``."""
    res = CheckMeshResult()
    group = 'Mesh'
    stats: dict = {}
    inPatchTable = False
    statsBlocks = 0

    def add(check, value='', limit='', status=OK):
        res.rows.append(CheckRow(group, check, value, limit, status))

    for rawLine in (text or '').splitlines():
        line = rawLine.strip()
        if not line:
            inPatchTable = False
            continue

        m = _FAILED_N_RE.match(line); res, stats, statsBlocks, group = _on_time_line(line, res, stats, statsBlocks, group)  # noqa: E702 FA-A14-6
        if m:
            res.failedChecks = int(m.group(1))
            continue
        if re.match(r'^Mesh OK\.?$', line):
            res.meshOkLine = True
            continue

        # ---- section headers (never carry stars)
        if line.startswith('Mesh stats'):
            stats = {}
            statsBlocks += 1
            res.regions = statsBlocks
            group = 'Mesh'
            continue
        if line.startswith('Checking topology'):
            group = 'Topology'
            continue
        if line.startswith('Checking patch topology'):
            group = 'Topology'
            inPatchTable = True
            continue
        if line.startswith('Checking geometry'):
            group = 'Geometry'
            continue
        if re.match(r'^Checking (basic )?(cell|face|point)Zone', line, re.I) or \
                line.startswith('Checking basic'):
            group = 'Zones'
            continue
        if line.startswith('Overall number of cells'):
            group = 'Cell types'
            continue

        stars = ''
        sm = _STARS_RE.match(line)
        if sm:
            stars, line = sm.group(1), sm.group(2).strip()
        star = _status_of(stars)

        # ---- mesh stats numbers (first occurrence per block)
        m = _STAT_RE.match(line)
        if m and not stars:
            key, val = m.group(1), int(m.group(2))
            if key in stats:        # a new block started without a header (old format)
                stats = {}
                statsBlocks += 1
                res.regions = statsBlocks
            if key not in stats:
                stats[key] = val
                attr = _STAT_KEYS.get(key)
                if attr:
                    setattr(res, attr, _blockTotal(res, attr, key, val, statsBlocks))
            continue
        if group == 'Cell types' and re.match(r'^[\w ]+:\s+\d+$', line):
            continue

        # ---- patch topology table
        if inPatchTable:
            if line.startswith('Patch'):
                continue
            parts = line.split(None, 3)
            if len(parts) == 4 and parts[1].isdigit() and parts[2].isdigit():
                st = star or (OK if parts[3].lower().startswith('ok') else FAILED)
                add('Patch ' + parts[0], parts[3].strip(), '', st)
                continue
            inPatchTable = False

        # ---- known lines
        m = re.match(r'^Number of regions:\s*(\d+)\s*\((.*)\)\.?$', line)
        if m:
            n = int(m.group(1))
            res.topologyRegions = n
            ok = m.group(2).strip().upper() == 'OK'
            add('Number of regions', str(n), '1' if ok else '', star or (OK if ok else FAILED))
            continue

        m = re.match(r'^Overall domain bounding box\s*(.*)$', line)
        if m:
            res.bbox = m.group(1)
            add('Bounding box', m.group(1), '', star or OK)
            continue

        m = re.match(r'^Mesh has (\d+) solution \(non-empty\) directions', line)
        if m:
            res.is2D = int(m.group(1)) < 3
            continue
        if re.match(r'^Mesh has \d+ geometric', line):
            continue

        m = re.match(r'^Max aspect ratio\s*=\s*(%s)\s*(.*)$' % _NUM, line)
        if m:
            add('Max aspect ratio', m.group(1), '< %g' % DEFAULT_ASPECT,
                star or (OK if _tailOk(m.group(2)) else FAILED))
            continue

        m = re.match(r'^Min volume\s*=\s*(%s)\.\s*Max volume\s*=\s*(%s)\.\s*Total volume\s*=\s*(%s)\.\s*(.*)$'
                     % (_NUM, _NUM, _NUM), line)
        if m:
            add('Min volume', m.group(1), '> 0', star or (OK if _tailOk(m.group(4)) else FAILED))
            add('Max volume', m.group(2))
            add('Total volume', m.group(3))
            continue

        m = re.match(r'^Minimum face area\s*=\s*(%s)\.\s*Maximum face area\s*=\s*(%s)\.\s*(.*)$'
                     % (_NUM, _NUM), line)
        if m:
            add('Face area magnitudes', '%s .. %s' % (m.group(1), m.group(2)), '> 0',
                star or (OK if _tailOk(m.group(3)) else FAILED))
            continue

        m = re.match(r'^Mesh non-orthogonality Max:\s*(%s)\s*average:\s*(%s)\s*$' % (_NUM, _NUM), line)
        if m:
            mx = float(m.group(1))
            st = star or (OK if mx <= 90.0 else FAILED)   # FA-A14-6: v13 fails only above 90 deg, polyMeshCheck.C:374-399
            add('Max / average non-orthogonality', '%s / %s' % (m.group(1), m.group(2)),
                '< %g' % nonOrth, st)
            continue
        if re.match(r'^Non-orthogonality check', line):
            continue     # restates the row above

        m = re.match(r'^Number of severely non-orthogonal \(>\s*(%s) degrees\) faces:\s*(\d+)' % _NUM, line)
        if m:
            add('Severely non-orthogonal faces (> %s deg)' % m.group(1), m.group(2), '0',
                star or WARN)
            continue

        m = re.match(r'^Max skewness\s*=\s*(%s)(.*)$' % _NUM, line)
        if m:
            mx = float(m.group(1))
            st = star or (OK if _tailOk(m.group(2)) else FAILED)
            add('Max skewness', m.group(1), '< %g' % skew, st)
            continue

        m = re.match(r'^Max cell openness\s*=\s*(%s)\s*(.*)$' % _NUM, line)
        if m:
            add('Max cell openness', m.group(1), '', star or (OK if _tailOk(m.group(2)) else FAILED))
            continue

        m = re.match(r'^Boundary openness\s*(\(.*?\))\s*(.*)$', line)
        if m:
            add('Boundary openness', m.group(1), '', star or (OK if _tailOk(m.group(2)) else FAILED))
            continue

        m = re.match(r'^Coupled point location match \(average (%s)\)\s*(.*)$' % _NUM, line)
        if m:
            add('Coupled point location match', 'average ' + m.group(1), '',
                star or (OK if _tailOk(m.group(2)) else FAILED))
            continue

        m = re.match(r'^<<\s*Writing\s+(\d+)\s+\w+.*?to set\s+(\S+)', line)
        if m:
            res.writtenSets.append(m.group(2))
            continue

        # ---- starred lines we have no pattern for are still rows (never swallowed)
        if star:
            body = re.sub(r'[,.]?\s*Writing\s+\d+.*$', '', line).strip()
            head, sep, tail = body.partition('=')
            if not sep:
                head, sep, tail = body.partition(':')
            add(head.strip() or body, tail.strip() if sep else '', '', star)
            continue

        # ---- "<name> OK." lines
        m = re.match(r'^(.*?)\s*\(?OK\)?\.?$', line)
        if m and line.rstrip('.').endswith('OK') and group in ('Topology', 'Geometry', 'Zones'):
            name = m.group(1).strip().rstrip(':')
            if name:
                add(name, 'OK')
            continue
        # anything else is informational (e.g. "This is a 3-D mesh") and has no row

    return res


def _blockTotal(res, attr, key, val, blocks):
    """Sum cells / faces / points / patches across regions (``-allRegions``)."""
    if blocks <= 1:
        return val
    return getattr(res, attr) + val


def _tailOk(tail: str) -> bool:
    t = (tail or '').strip().rstrip('.').strip()
    return t == '' or t.endswith('OK')


# --------------------------------------------------------------------------- command line

ALL_REGIONS = '*all*'   # the region chooser's "All regions" entry


def listMeshRegions(case) -> list:
    """Names of the regions of a multi-region case: ``constant/<name>/polyMesh`` folders."""
    constant = Path(case) / 'constant'
    try:
        return sorted(d.name for d in constant.iterdir()
                      if d.is_dir() and d.name != 'polyMesh' and (d / 'polyMesh').is_dir())
    except OSError:
        return []


def buildCheckMeshArgs(case=None, allGeometry=True, allTopology=True, nonOrth=None, skew=None,
                       writeSurfaces=False, allRegions=False, time=None, region=None):
    """The exact argv. Order: program, -allGeometry, -allTopology, -nonOrthThreshold,
    -skewThreshold, -writeSurfaces, -allRegions, -time, -region, -case.  Raises ValueError on
    bad input."""
    if region and allRegions:
        raise ValueError('-region and -allRegions exclude each other')
    argv = ['checkMesh']
    if allGeometry:
        argv.append('-allGeometry')
    if allTopology:
        argv.append('-allTopology')
    if nonOrth is not None:
        v = float(nonOrth)
        if not 0.0 < v <= 180.0:
            raise ValueError('-nonOrthThreshold must be in (0, 180] degrees, got %r' % nonOrth)
        argv += ['-nonOrthThreshold', '%g' % v]
    if skew is not None:
        v = float(skew)
        if not v > 0.0:
            raise ValueError('-skewThreshold must be positive, got %r' % skew)
        argv += ['-skewThreshold', '%g' % v]
    if writeSurfaces:
        argv.append(WRITE_SURFACES_FLAG)
    if allRegions:
        argv.append('-allRegions')
    if time is not None:
        argv += ['-time', str(time)]
    if region:
        argv += ['-region', str(region)]
    if case is not None:
        argv += ['-case', str(case)]
    return argv


# --------------------------------------------------------------------------- CSV

def tableToCsv(rows, path=None) -> str:
    """CSV text of the table (group, check, value, limit, status); also written to ``path``."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator='\n')
    w.writerow(['group', 'check', 'value', 'limit', 'status'])
    for r in rows:
        w.writerow(r.asList())
    text = buf.getvalue()
    if path is not None:
        from foamflow.core_utils.atomic_io import atomic_path
        with atomic_path(path) as _tmp:
            Path(_tmp).write_text(text, encoding='utf-8', newline='')
    return text


# --------------------------------------------------------------------------- polyMesh header read

def readHead(path, size: int = 4096) -> str:
    """The first ``size`` bytes of ``path`` as latin-1 text (FF-1116r: only those bytes are
    read; ``read_bytes()[:size]`` read the whole owner / field file, ~100 MB at 3.8 M cells,
    on the GUI thread at every project open)."""
    with open(path, 'rb') as f:
        return f.read(size).decode('latin-1')


def readPolyMeshSummary(case, region: str = '') -> dict:
    """Read-only counts straight from ``constant/polyMesh`` (``constant/<region>/polyMesh`` of a
    region; no checkMesh needed): ``{'cells','faces','points','patches','is2D'}`` or ``{}`` if the
    files are absent.

    Cells / faces / points come from the ``note`` line of the ``owner`` header
    (``nPoints:.. nCells:.. nFaces:.. nInternalFaces:..``); patches and the 2D flag (an
    ``empty`` or ``wedge`` patch) from ``boundary``.  Binary files keep the header in ASCII."""
    pm = Path(case) / 'constant' / region / 'polyMesh' if region else Path(case) / 'constant' / 'polyMesh'
    out = {}
    try:
        head = readHead(pm / 'owner', 4096)
        mm = re.search(r'nPoints:\s*(\d+)\s+nCells:\s*(\d+)\s+nFaces:\s*(\d+)', head)
        if mm:
            out.update(points=int(mm.group(1)), cells=int(mm.group(2)), faces=int(mm.group(3)))
    except OSError:
        pass
    try:
        body = (pm / 'boundary').read_text(encoding='latin-1', errors='replace')
        body = re.sub(r'/\*.*?\*/', '', body, flags=re.S)
        body = re.sub(r'//[^\n]*', '', body)
        mm = re.search(r'^\s*(\d+)\s*\(', body, re.M)
        if mm:
            out['patches'] = int(mm.group(1))
            types = re.findall(r'\btype\s+(\w+)\s*;', body)
            out['is2D'] = any(t in ('empty', 'wedge') for t in types)
    except OSError:
        pass
    return out


# --------------------------------------------------------------------------- last result store

_last: Optional[CheckMeshResult] = None
_subscribers: list = []


def lastResult() -> Optional[CheckMeshResult]:
    return _last


def publishResult(result: Optional[CheckMeshResult]) -> None:
    """Called by the quality dialog after a run; the mesh strip subscribes."""
    global _last
    _last = result
    for fn in list(_subscribers):
        try:
            fn(result)
        except Exception:   # noqa: BLE001 - one broken listener must not stop the others
            logging.getLogger(__name__).debug('publishResult: ignored', exc_info=True)


def subscribe(fn: Callable) -> None:
    if fn not in _subscribers:
        _subscribers.append(fn)


def unsubscribe(fn: Callable) -> None:
    if fn in _subscribers:
        _subscribers.remove(fn)



def _on_time_line(line, res, stats, blocks, group):
    """FA-A14-6: "Time = " starts a re-check of the same mesh at a later time (checkMesh.C:249-330), not a
    region.  The last block is the result: a new block starts from a fresh result that keeps only the counts
    (a points-moved block reports geometry alone)."""
    if not line.startswith('Time = ') or not (res.rows or res.cells):
        return res, stats, blocks, group
    fresh = CheckMeshResult()
    for attr in ('cells', 'faces', 'points', 'patches', 'is2D', 'bbox'):
        setattr(fresh, attr, getattr(res, attr))
    fresh.regions = 1 if blocks else fresh.regions
    return fresh, {}, 0, 'Mesh'
