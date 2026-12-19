# -*- coding: utf-8 -*-
"""Runtime side of executable boundary expressions (W4 BC: compile check, patch evaluation).

No Qt.  Owner: BC.  Everything runs on a scratch COPY of the case
(``system/``, ``constant/`` and the start-time directory); the user's case is
never written.  The runner is the product executor
(:class:`foamflow_core.environment_manager.OpenFOAMExecutor`) unless a test
injects another one.

* :func:`splice_patch_entry` -- put one patch entry into a field file's
  ``boundaryField`` (an explicit entry wins over any regex entry in OpenFOAM).
* :func:`compile_check` -- construct the solver module on the copy so the
  ``codedFixedValue`` compiles (the constructor calls ``updateLibrary``);
  a wmake failure becomes a :class:`CompileOutcome` with the compiler lines.
* :func:`evaluate_patch` -- one solver step on the copy with full-precision
  ascii output, then the boundary values are read back.
* :func:`read_patch_values` / :func:`poly_patch_geometry` -- independent
  readers (no OpenFOAM, no product writer) used by the oracle.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field as dc_field
from pathlib import Path
from typing import Callable, Optional

import numpy as np

COMPILE_TIMEOUT_S = 900
EVALUATE_TIMEOUT_S = 1800


# --------------------------------------------------------------------------- #
# Dictionary text scanning (comment-, string- and #{ #}-aware)
# --------------------------------------------------------------------------- #
def _skip_ws_comments(s: str, i: int) -> int:
    n = len(s)
    while i < n:
        if s[i].isspace():
            i += 1
        elif s.startswith('//', i):
            j = s.find('\n', i)
            i = n if j < 0 else j + 1
        elif s.startswith('/*', i):
            j = s.find('*/', i + 2)
            i = n if j < 0 else j + 2
        else:
            break
    return i


def _match_brace(s: str, i: int) -> int:
    """Index just past the ``}`` closing the ``{`` at ``s[i]``."""
    assert s[i] == '{'
    depth, n = 0, len(s)
    while i < n:
        if s.startswith('//', i):
            j = s.find('\n', i)
            i = n if j < 0 else j + 1
            continue
        if s.startswith('/*', i):
            j = s.find('*/', i + 2)
            i = n if j < 0 else j + 2
            continue
        if s.startswith('#{', i):
            j = s.find('#}', i + 2)
            if j < 0:
                raise ValueError('unterminated #{ code block')
            i = j + 2
            continue
        c = s[i]
        if c == '"':
            j = i + 1
            while j < n and s[j] != '"':
                j += 2 if s[j] == '\\' else 1
            i = j + 1
            continue
        if c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise ValueError('unbalanced braces')


def _top_entries(s: str, start: int, end: int):
    """``[(keyword, kstart, entry_end, body_open|None)]`` for entries in s[start:end]."""
    out, i = [], start
    while True:
        i = _skip_ws_comments(s, i)
        if i >= end:
            return out
        if s[i] == '"':
            j = s.index('"', i + 1) + 1
        else:
            m = re.compile(r'[^\s{};]+').match(s, i)
            if not m:
                i += 1
                continue
            j = m.end()
        key, kstart = s[i:j], i
        k = _skip_ws_comments(s, j)
        if k < end and s[k] == '{':
            e = _match_brace(s, k)
            out.append((key, kstart, e, k))
            i = e
            continue
        # primitive entry: up to the ';' at depth 0 (skipping code blocks)
        depth = 0
        while k < end:
            if s.startswith('#{', k):
                k = s.index('#}', k + 2) + 2
                continue
            c = s[k]
            if c in '({[':
                depth += 1
            elif c in ')}]':
                depth -= 1
            elif c == ';' and depth <= 0:
                k += 1
                break
            k += 1
        out.append((key, kstart, k, None))
        i = k


def boundary_field_span(text: str) -> tuple:
    """``(open_brace_index, close_end)`` of the top-level ``boundaryField`` dict."""
    for key, _ks, e, body in _top_entries(text, 0, len(text)):
        if key == 'boundaryField' and body is not None:
            return body, e
    raise ValueError('no boundaryField dictionary')


def patch_entry_text(text: str, patch: str) -> Optional[str]:
    """The body text (between the braces) of the explicit ``patch`` entry, or None."""
    b, e = boundary_field_span(text)
    for key, _ks, ee, body in _top_entries(text, b + 1, e - 1):
        if key.strip('"') == patch and body is not None:
            return text[body + 1:ee - 1]
    return None


def _splice_plan(text: str, patch: str, entry: str) -> tuple:
    """``(start, end, replacement)``: ``text[start:end]`` becomes ``replacement``."""
    b, e = boundary_field_span(text)
    body = '\n'.join('        ' + ln if ln.strip() else ln for ln in entry.strip('\n').split('\n'))
    block = f'\n    {patch}\n    {{\n{body}\n    }}\n'
    for key, ks, ee, bo in _top_entries(text, b + 1, e - 1):
        if key.strip('"') == patch:
            return ks, ee, block.strip('\n').lstrip()
    return b + 1, b + 1, block


def splice_patch_entry(text: str, patch: str, entry: str) -> str:
    """Replace (or insert first) the explicit ``patch`` entry of ``boundaryField``."""
    start, end, replacement = _splice_plan(text, patch, entry)
    return text[:start] + replacement + text[end:]


# FF-1114w: v13 binary field files. The header and every word stay text; a contiguous list is
# ``List<T>`` + ``\n<N>\n(`` + N raw elements + ``)`` (UListIO.C:155-161), with no ``arch`` entry:
# 32-bit labels, 64-bit scalars. The raw bytes may hold any of ``{ } ( ) ; " / *``, so the dictionary
# scanner runs over a copy in which every raw block is blanked (same length, so indices agree).
_BINARY_ELEMENT_BYTES = {'scalar': 8, 'vector': 24, 'sphericalTensor': 8, 'symmTensor': 48,
                         'tensor': 72, 'label': 4}
_BINARY_LIST = re.compile(r'List<(\w+)>\s*(\d+)\s*\(')
_FORMAT_BINARY = re.compile(r'FoamFile\s*\{[^}]*\bformat\s+binary\s*;', re.S)


def _blank_binary_blocks(text: str) -> str:
    """``text`` (a field file decoded latin-1) with every raw list block replaced by spaces."""
    parts, last, pos = [], 0, 0
    while True:
        m = _BINARY_LIST.search(text, pos)
        if not m:
            break
        size = _BINARY_ELEMENT_BYTES.get(m.group(1))
        if size is None:                       # List<word> and other text lists
            pos = m.end()
            continue
        open_at = m.end() - 1
        close = open_at + 1 + int(m.group(2)) * size
        if close >= len(text) or text[close] != ')':
            raise ValueError(f'binary List<{m.group(1)}> of {m.group(2)} values is not closed by ")" '
                             f'(v13 binary: 32-bit labels, 64-bit scalars)')
        parts.append(text[last:open_at + 1])
        parts.append(' ' * (close - open_at - 1))
        last = close
        pos = close + 1
    parts.append(text[last:])
    return ''.join(parts)


def splice_patch_entry_bytes(raw: bytes, patch: str, entry: str) -> bytes:
    """:func:`splice_patch_entry` on the file bytes, binary-safe (FF-1114w).

    Every byte outside the replaced patch entry is kept as it was (latin-1 maps
    each byte to one character, so a character index is a byte index); the new
    entry is written UTF-8, as the text path wrote it."""
    text = raw.decode('latin-1')
    head = text[:8192]
    scan = _blank_binary_blocks(text) if _FORMAT_BINARY.search(re.sub(r'//[^\n]*', ' ', head)) else text
    start, end, replacement = _splice_plan(scan, patch, entry)
    return raw[:start] + replacement.encode('utf-8') + raw[end:]


# --------------------------------------------------------------------------- #
# Independent readers (oracle side)
# --------------------------------------------------------------------------- #
_NUM = r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?'


def _foam_text(path) -> str:
    """An OpenFOAM mesh file as ASCII text: a binary file is converted exactly (R11.14 A2.2, foam_binary)."""
    from foamflow.openfoam import foam_binary
    return foam_binary.ascii_text(Path(path))


def _strip_header(text: str) -> str:
    text = re.sub(r'/\*.*?\*/', ' ', text, flags=re.S)
    text = re.sub(r'//[^\n]*', ' ', text)
    m = re.search(r'FoamFile\s*\{', text)
    if m:
        e = _match_brace(text, m.end() - 1)
        text = text[e:]
    return text


def _read_list(text: str, kind: str):
    """Parse the first OpenFOAM ascii list in ``text``: 'vector' | 'scalar' | 'face' | 'label'."""
    t = _strip_header(text)
    m = re.search(r'(\d+)\s*\(', t)
    if not m:
        raise ValueError('no list found')
    n = int(m.group(1))
    body = t[m.end():]
    if kind == 'vector':
        vals = re.findall(rf'\(\s*({_NUM})\s+({_NUM})\s+({_NUM})\s*\)', body)[:n]
        return np.array(vals, dtype=float).reshape(n, 3)
    if kind == 'face':
        faces = [tuple(int(x) for x in f.split()) for f in re.findall(r'\d+\s*\(([\d\s]+)\)', body)[:n]]
        if len(faces) != n:
            raise ValueError('face list truncated')
        return faces
    vals = re.findall(_NUM, body.split(')')[0])[:n]
    return np.array(vals, dtype=float if kind == 'scalar' else int)


def poly_boundary(polymesh: Path) -> dict:
    """``{patch: (type, nFaces, startFace)}`` from ``polyMesh/boundary``."""
    t = _strip_header(_foam_text(Path(polymesh, 'boundary')))
    i = t.index('(')
    j = t.rindex(')')
    out = {}
    for key, _ks, e, body in _top_entries(t, i + 1, j):
        if body is None:
            continue
        sub = t[body:e]
        ty = re.search(r'\btype\s+(\w+)\s*;', sub)
        nf = re.search(r'\bnFaces\s+(\d+)\s*;', sub)
        sf = re.search(r'\bstartFace\s+(\d+)\s*;', sub)
        out[key.strip('"')] = (ty.group(1) if ty else '', int(nf.group(1)), int(sf.group(1)))
    return out


def face_centre_and_area(pts: np.ndarray):
    """OpenFOAM's face centre/area-vector (triangle fan about the point average)."""
    if len(pts) == 3:
        return pts.mean(axis=0), 0.5 * np.cross(pts[1] - pts[0], pts[2] - pts[0])
    pavg = pts.mean(axis=0)
    nxt = np.roll(pts, -1, axis=0)
    cs = (pts + nxt + pavg) / 3.0
    ns = np.cross(nxt - pts, pavg - pts)
    sum_n = ns.sum(axis=0)
    mag = np.linalg.norm(sum_n)
    if mag < 1e-300:
        return pavg, 0.5 * sum_n
    w = ns @ (sum_n / mag)
    return (cs * w[:, None]).sum(axis=0) / w.sum(), 0.5 * sum_n


def poly_patch_geometry(polymesh: Path, patch: str):
    """Independent ``(Cf (n,3), Sf (n,3))`` of one patch from points/faces/boundary."""
    polymesh = Path(polymesh)
    _ty, nfaces, start = poly_boundary(polymesh)[patch]
    points = _read_list(_foam_text(Path(polymesh, 'points')), 'vector')
    faces = _read_list(_foam_text(Path(polymesh, 'faces')), 'face')
    cf, sf = [], []
    for f in faces[start:start + nfaces]:
        c, a = face_centre_and_area(points[list(f)])
        cf.append(c)
        sf.append(a)
    return np.array(cf).reshape(-1, 3), np.array(sf).reshape(-1, 3)


def read_patch_values(field_text: str, patch: str, nfaces: int, vector: bool) -> np.ndarray:
    """The ``value`` of one patch entry (uniform or nonuniform ascii), broadcast to nfaces."""
    body = patch_entry_text(field_text, patch)
    if body is None:
        raise KeyError(f'no explicit entry for patch {patch!r}')
    m = re.search(r'(?<![A-Za-z_])value\s+(uniform|nonuniform)\s', body)
    if not m:
        raise ValueError(f'patch {patch!r} has no value entry')
    rest = body[m.end():]
    if m.group(1) == 'uniform':
        if vector:
            v = re.match(rf'\s*\(\s*({_NUM})\s+({_NUM})\s+({_NUM})\s*\)', rest)
            return np.tile(np.array(v.groups(), dtype=float), (nfaces, 1))
        v = re.match(rf'\s*({_NUM})', rest)
        return np.full(nfaces, float(v.group(1)))
    lst = re.match(r'\s*List<\w+>\s*(\d+)\s*\(', rest)
    if not lst:
        raise ValueError('unsupported nonuniform value')
    n = int(lst.group(1))
    tail = rest[lst.end():]
    if vector:
        vals = re.findall(rf'\(\s*({_NUM})\s+({_NUM})\s+({_NUM})\s*\)', tail)[:n]
        arr = np.array(vals, dtype=float).reshape(n, 3)
    else:
        arr = np.array(re.findall(_NUM, tail.split(')')[0])[:n], dtype=float)
    if n != nfaces:
        raise ValueError(f'patch {patch!r}: {n} values for {nfaces} faces')
    return arr


def read_internal_values(field_text: str, vector: bool) -> np.ndarray:
    t = _strip_header(field_text)
    m = re.search(r'internalField\s+(uniform|nonuniform)\s', t)
    rest = t[m.end():]
    if m.group(1) == 'uniform':
        raise ValueError('uniform internalField')
    lst = re.match(r'\s*List<\w+>\s*(\d+)\s*\(', rest)
    n = int(lst.group(1))
    tail = rest[lst.end():]
    if vector:
        return np.array(re.findall(rf'\(\s*({_NUM})\s+({_NUM})\s+({_NUM})\s*\)', tail)[:n], dtype=float)
    return np.array(re.findall(_NUM, tail.split(')')[0])[:n], dtype=float)


def cell_centres(polymesh: Path) -> np.ndarray:
    """Independent cell centres (OpenFOAM pyramid decomposition) from owner/neighbour/faces/points."""
    polymesh = Path(polymesh)
    points = _read_list(_foam_text(Path(polymesh, 'points')), 'vector')
    faces = _read_list(_foam_text(Path(polymesh, 'faces')), 'face')
    owner = _read_list(_foam_text(Path(polymesh, 'owner')), 'label')
    neigh = _read_list(_foam_text(Path(polymesh, 'neighbour')), 'label')
    ncells = int(max(owner.max(), neigh.max() if len(neigh) else 0)) + 1
    fc = np.zeros((len(faces), 3))
    fa = np.zeros((len(faces), 3))
    for i, f in enumerate(faces):
        fc[i], fa[i] = face_centre_and_area(points[list(f)])
    cest = np.zeros((ncells, 3))
    cnt = np.zeros(ncells)
    np.add.at(cest, owner, fc)
    np.add.at(cnt, owner, 1)
    np.add.at(cest, neigh, fc[:len(neigh)])
    np.add.at(cnt, neigh, 1)
    cest /= cnt[:, None]
    vol = np.zeros(ncells)
    ctr = np.zeros((ncells, 3))
    for cells, sign in ((owner, 1.0), (neigh, -1.0)):
        m = len(cells)
        pv = sign * np.einsum('ij,ij->i', fa[:m], fc[:m] - cest[cells])
        pc = 0.75 * fc[:m] + 0.25 * cest[cells]
        np.add.at(vol, cells, pv)
        np.add.at(ctr, cells, pc * pv[:, None])
    return ctr / vol[:, None]


# --------------------------------------------------------------------------- #
# Scratch case + runner
# --------------------------------------------------------------------------- #
@dataclass
class RunOutcome:
    ok: bool
    exit_code: int
    command: list
    log_path: str
    log_tail: str
    compiler_errors: list = dc_field(default_factory=list)
    scratch: str = ''


def default_runner(utility: str, args: list, case_dir: Path, log_path: Path, timeout: int,
                   on_process=None) -> tuple:
    """Run an OpenFOAM utility through the product executor; ``(exit_code, argv)``."""
    from foamflow_core.environment_manager import EnvironmentManager
    executor = EnvironmentManager.instance().get_executor()
    return executor_runner(executor)(utility, args, case_dir, log_path, timeout, on_process)


def executor_runner(executor) -> Callable:
    """A runner over an :class:`OpenFOAMExecutor` (the product's WSL/native/container command builder)."""
    def run(utility, args, case_dir, log_path, timeout, on_process=None):
        argv = executor.build_utility_command(utility, [str(a) for a in args], Path(case_dir))
        with open(log_path, 'wb') as log:
            proc = subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                    env=executor.get_env(), **no_window_kwargs())
            if on_process is not None:
                on_process(proc)
            try:
                return proc.wait(timeout=timeout), argv
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                return 124, argv
    return run


def _field_path(root: Path, time_dir: str, region: str, field: str) -> Path:
    return Path(root, time_dir, region, field) if region else Path(root, time_dir, field)


def solver_module(case_root: Path, region: str = '') -> str:
    t = Path(case_root, 'system', 'controlDict').read_text(encoding='utf-8', errors='replace')
    if region:
        m = re.search(rf'\b{re.escape(region)}\s+(\w+)\s*;', t[t.find('regionSolvers'):]) \
            if 'regionSolvers' in t else None
        if m:
            return m.group(1)
    m = re.search(r'^\s*solver\s+(\w+)\s*;', t, re.M)
    if not m:
        raise ValueError('system/controlDict names no solver module')
    return m.group(1)


def prepare_scratch(case_root: Path, scratch: Path, *, region: str, field: str, patch: str, entry: str,
                    start_time: str = '0', start_name: str | None = None) -> Path:
    """Copy system/, constant/ and the start-time dir to ``scratch`` and splice the entry.

    ``start_name`` renames the copied start-time directory (evaluation at a
    chosen run time).
    """
    case_root, scratch = Path(case_root), Path(scratch)
    start_name = start_name or start_time
    if scratch.exists():
        shutil.rmtree(scratch)
    scratch.mkdir(parents=True)
    for sub, dst in (('system', 'system'), ('constant', 'constant'), (start_time, start_name)):
        src = case_root / sub
        if not src.is_dir():
            raise FileNotFoundError(f'{src} is missing')
        shutil.copytree(src, scratch / dst, ignore=shutil.ignore_patterns('dynamicCode', 'uniform'))
    fpath = _field_path(scratch, start_name, region, field)
    # FF-1114w: bytes in, bytes out; a UTF-8 round trip corrupted every raw byte >= 0x80 of a binary field
    fpath.write_bytes(splice_patch_entry_bytes(fpath.read_bytes(), patch, entry))
    return scratch


_ERR_RE = re.compile(r'(?:error|Error):\s')


def compiler_errors(log_text: str, limit: int = 12) -> list:
    """The compiler's ``file:line:col: error: ...`` lines plus the FOAM fatal headline."""
    out = []
    for ln in log_text.splitlines():
        s = ln.strip()
        if (': error:' in s or ': fatal error:' in s) and s not in out:
            out.append(s)
        if len(out) >= limit:
            break
    if not out:
        m = re.search(r'FOAM FATAL (?:IO )?ERROR:?\s*\n(.*?)\n\s*\n', log_text, re.S)
        if m:
            out.append(' '.join(m.group(1).split()))
    return out


def _tail(text: str, n: int = 40) -> str:
    return '\n'.join(text.splitlines()[-n:])


def compile_check(case_root: Path, scratch: Path, *, region: str, field: str, patch: str, entry: str,
                  runner: Callable | None = None, start_time: str = '0',
                  timeout: int = COMPILE_TIMEOUT_S, on_process=None) -> RunOutcome:
    """Build the solver module on a copy so the codedFixedValue compiles (W4-BC-03)."""
    runner = runner or default_runner
    work = prepare_scratch(case_root, scratch, region=region, field=field, patch=patch, entry=entry,
                           start_time=start_time)
    args = ['-solver', solver_module(work, region), '-time', start_time, '-func', 'writeCellCentres']
    if region:
        args += ['-region', region]
    log = work / 'log.compile_check'
    code, argv = runner('foamPostProcess', args, work, log, timeout, on_process)
    text = log.read_text(encoding='utf-8', errors='replace') if log.exists() else ''
    fatal = 'FOAM FATAL' in text
    errs = compiler_errors(text) if (code != 0 or fatal) else []
    return RunOutcome(ok=(code == 0 and not fatal), exit_code=int(code), command=list(argv), log_path=str(log),
                      log_tail=_tail(text), compiler_errors=errs, scratch=str(work))


_CONTROL_OVERRIDE = """
// FoamFlow boundary-expression evaluation (scratch copy): one step, full precision
startFrom       startTime;
startTime       {t0};
endTime         {t1};
deltaT          {dt};
writeControl    timeStep;
writeInterval   1;
adjustTimeStep  no;
writeFormat     ascii;
writePrecision  17;
writeCompression off;
"""


def _control_value(text: str, key: str):
    m = re.search(rf'^\s*{key}\s+([^;]+);', text, re.M)
    return m.group(1).strip() if m else None


def evaluate_patch(case_root: Path, scratch: Path, *, region: str, field: str, patch: str, entry: str,
                   vector: bool, runner: Callable | None = None, start_time: str = '0', at_time=None,
                   delta_t=None, timeout: int = EVALUATE_TIMEOUT_S, on_process=None) -> dict:
    """One solver step on a copy; returns the evaluated patch values and the time they belong to.

    ``at_time``: evaluate at this run time -- the start-time fields are copied
    to ``at_time - deltaT`` and one step of ``deltaT`` is taken, so the BC is
    evaluated at exactly ``at_time``.  Default: ``start_time + deltaT``.
    """
    runner = runner or default_runner
    ctext0 = Path(case_root, 'system', 'controlDict').read_text(encoding='utf-8', errors='replace')
    dt = float(delta_t) if delta_t is not None else float(_control_value(ctext0, 'deltaT') or 1.0)
    if at_time is None:
        t0_name = start_time
        t1 = float(start_time) + dt
    else:
        t1 = float(at_time)
        if t1 <= 0:
            raise ValueError('at_time must be > 0 (one step is taken to reach it)')
        if t1 - dt < 0:
            dt = t1
        t0_name = format(round(t1 - dt, 12), '.12g')
    work = prepare_scratch(case_root, scratch, region=region, field=field, patch=patch, entry=entry,
                           start_time=start_time, start_name=t0_name)
    cd = work / 'system' / 'controlDict'
    ctext = cd.read_text(encoding='utf-8', errors='replace')
    t0 = float(t0_name)
    cd.write_text(ctext + _CONTROL_OVERRIDE.format(t0=t0_name, t1=repr(t1), dt=repr(dt)), encoding='utf-8')
    log = work / 'log.evaluate'
    code, argv = runner(*_evaluate_command(region), work, log,  # FF-0897: foamRun has no -region
                        timeout, on_process)
    text = log.read_text(encoding='utf-8', errors='replace') if log.exists() else ''
    times = sorted((p for p in work.iterdir() if p.is_dir() and re.fullmatch(_NUM, p.name)
                    and float(p.name) > t0), key=lambda p: float(p.name))
    outcome = RunOutcome(ok=(code == 0 and bool(times) and 'FOAM FATAL' not in text), exit_code=int(code),
                         command=list(argv), log_path=str(log), log_tail=_tail(text),
                         compiler_errors=compiler_errors(text) if code != 0 else [], scratch=str(work))
    if not outcome.ok:
        return {'outcome': outcome}
    tdir = times[0]
    polymesh = work / 'constant' / region / 'polyMesh' if region else work / 'constant' / 'polyMesh'
    _ty, nfaces, _start = poly_boundary(polymesh)[patch]
    ftext = _field_path(work, tdir.name, region, field).read_text(encoding='utf-8', errors='replace')
    values = read_patch_values(ftext, patch, nfaces, vector)
    return {'outcome': outcome, 'time': float(tdir.name), 'time_name': tdir.name, 'values': values,
            'polymesh': str(polymesh)}


# --------------------------------------------------------------------------- #
# Solver-run path: a dynamicCode compile failure names its wmake error line
# --------------------------------------------------------------------------- #
SOLVER_LOGS = ('stdout.log', 'stderr.log')
_COMPILE_MARKERS = ('dynamicCode', 'wmake', 'Failed wmake', 'codedFixedValue')


def solver_compile_errors(case_root, *, logs=SOLVER_LOGS, tail_bytes: int = 1 << 20) -> list:
    """The compiler ``error:`` lines of a solver run that failed compiling a coded
    boundary condition (``[]`` when the failure was something else)."""
    text = ''
    for name in logs:
        path = Path(case_root) / name
        try:
            with open(path, 'rb') as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - tail_bytes))
                text += f.read().decode('utf-8', errors='replace') + '\n'
        except OSError:
            continue
    if not any(m in text for m in _COMPILE_MARKERS):
        return []
    return [ln for ln in compiler_errors(text) if ': error:' in ln or ': fatal error:' in ln]


__all__ = ['splice_patch_entry', 'splice_patch_entry_bytes', 'patch_entry_text', 'boundary_field_span',
           'poly_boundary', 'poly_patch_geometry',
           'face_centre_and_area', 'read_patch_values', 'read_internal_values', 'cell_centres', 'RunOutcome',
           'default_runner', 'executor_runner', 'solver_module', 'prepare_scratch', 'compiler_errors',
           'compile_check', 'evaluate_patch', 'solver_compile_errors', 'SOLVER_LOGS']


# FF-0897 (module tail, so cited lines above keep their numbers): OpenFOAM 13 foamRun registers only -solver
# (applications/solvers/foamRun/foamRun.C:71-76) and runs the single default-region mesh, so `foamRun -region <r>`
# was rejected by argList. A region of a multi-region case is evaluated by foamMultiRun, which builds every region
# named in controlDict regionSolvers (applications/solvers/foamMultiRun/foamMultiRun.C:93-102); the scratch copy
# keeps that controlDict and its one-step override.
def _evaluate_command(region: str):
    """(application, arguments) of the one-step evaluation run."""
    return ('foamMultiRun' if region else 'foamRun'), ['-noFunctionObjects']

# No console window for background child processes (FoamFlow.exe is a windowed build).
# Imported at the end so the lines cited in planning/DEFECT_REGISTER.md do not move;
# the name is looked up when a launch runs.
from foamflow_core.no_window import no_window_kwargs  # noqa: E402
