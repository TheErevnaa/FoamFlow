"""Decomposed (MPI) chunks for a mesh-only remesh run (WP5.2).

The remesh event (window extraction, snappy, assembly, transfer, restart test) works on one serial mesh and one set
of serial time directories. A decomposed case is therefore kept as a serial case on disk with processor directories
beside it that are only a cache of the latest time:

    chunk:   [decomposePar -latestTime -force]  ->  mpirun -np N foamRun ... -parallel  ->  reconstructPar -latestTime
    event:   runs on the reconstructed serial case, as always; the accepted candidate replaces constant/polyMesh
    next:    the processor directories no longer match the mesh, so they are removed and the next chunk decomposes
             the new mesh again (the redistribution)

``decomposePar`` is skipped when the processor directories still hold the serial latest time of the same mesh (a
chunk that follows a chunk with no event between), so the cost per quiet chunk is the solver plus one reconstruct.
Whether a cache is valid is judged from ``remesh/parallel.json`` (np, latest time name, size and mtime of the
mesh files); anything else (rolled back times, a replaced mesh, another np) decomposes again.

Only the movingMesh solver (mesh only) is supported: a flow solve would need the staged ``fvSolution`` switch inside
the processor directories (COMPLICATIONS.md R2, "Parallel (decomposed) cases"). ``run_gate`` still refuses a Run
with np > 1; this module is used by the validation harness and is the building block for lifting that refusal.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
from typing import Optional

from foamflow.services.dynamic_mesh.remesh.wsl_runner import (
    WslExecutor, WslResult, WslSolverRunner, latest_time)

STATE_NAME = 'parallel.json'
COST_NAME = 'parallel_cost.jsonl'
MESH_FILES = ('faces', 'owner', 'neighbour', 'boundary', 'points')
METHODS = ('scotch', 'simple', 'hierarchical')

_DICT = """FoamFile
{{
    version 2.0;
    format ascii;
    class dictionary;
    location "system";
    object decomposeParDict;
}}

// written by FoamFlow for the remesh run (WP5.2); numberOfSubdomains is the number of MPI processes
numberOfSubdomains {n};
method {method};
{coeffs}"""


def decompose_dict_text(n: int, method: str = 'scotch') -> str:
    if method not in METHODS:
        raise ValueError(f'decomposition method {method!r} is not one of {METHODS}')
    if n < 2:
        raise ValueError('a decomposed case needs at least 2 subdomains')
    coeffs = ''
    if method == 'simple':
        coeffs = f'simpleCoeffs\n{{\n    n ({n} 1 1);\n}}\n'
    elif method == 'hierarchical':
        coeffs = f'hierarchicalCoeffs\n{{\n    n ({n} 1 1);\n    order xyz;\n}}\n'
    return _DICT.format(n=n, method=method, coeffs=coeffs)


def subdomains_of(case_dir: str) -> int:
    try:
        with open(os.path.join(case_dir, 'system', 'decomposeParDict'), encoding='utf-8') as fh:
            m = re.search(r'(?m)^\s*numberOfSubdomains\s+(\d+)\s*;', fh.read())
        return int(m.group(1)) if m else 0
    except OSError:
        return 0


def processor_dirs(case_dir: str) -> list:
    try:
        names = [n for n in os.listdir(case_dir) if re.fullmatch(r'processor\d+', n)]
    except OSError:
        return []
    return sorted(names, key=lambda s: int(s[9:]))


def remove_processor_dirs(case_dir: str) -> int:
    gone = processor_dirs(case_dir)
    for n in gone:
        shutil.rmtree(os.path.join(case_dir, n), ignore_errors=True)
    try:
        os.remove(os.path.join(case_dir, 'remesh', STATE_NAME))
    except OSError:
        pass
    return len(gone)


def mesh_stamp(case_dir: str) -> list:
    out = []
    for n in MESH_FILES:
        p = os.path.join(case_dir, 'constant', 'polyMesh', n)
        if not os.path.isfile(p):
            p += '.gz'
        try:
            st = os.stat(p)
            out.append([n, st.st_size, st.st_mtime_ns])
        except OSError:
            out.append([n, -1, -1])
    return out


def _numeric_times(path: str) -> list:
    out = []
    try:
        for n in os.listdir(path):
            try:
                out.append((float(n), n))
            except ValueError:
                pass
    except OSError:
        pass
    return sorted(out)


def trim_processor_times(case_dir: str) -> None:
    """Keep only the newest numeric time (and 0) in every processor directory: the serial case holds the history."""
    for n in processor_dirs(case_dir):
        pd = os.path.join(case_dir, n)
        times = _numeric_times(pd)
        for _t, name in times[:-1]:
            if float(name) != 0.0:
                shutil.rmtree(os.path.join(pd, name), ignore_errors=True)


class ParallelWslRunner(WslSolverRunner):
    """``WslSolverRunner`` whose chunks run on ``np_`` MPI processes (mesh only)."""

    def __init__(self, np_: int, executor: Optional[WslExecutor] = None, *, method: str = 'scotch',
                 decompose_timeout: float = 600.0, **kw):
        if not kw.get('mesh_only', False):
            raise ValueError('a decomposed remesh run is mesh only (movingMesh) in this round')
        super().__init__(executor, **kw)
        if int(np_) < 2:
            raise ValueError('np must be at least 2 (use WslSolverRunner for a serial run)')
        self.np = int(np_)
        self.method = method
        decompose_dict_text(self.np, method)               # validates the method
        self.decompose_timeout = decompose_timeout
        self.costs: list = []

    # -- cache of the decomposition ------------------------------------------------------------------
    def _par_state(self, case_dir: str) -> dict:
        try:
            with open(os.path.join(case_dir, 'remesh', STATE_NAME), encoding='utf-8') as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return {}

    def _write_par_state(self, case_dir: str, time_name: str) -> None:
        os.makedirs(os.path.join(case_dir, 'remesh'), exist_ok=True)
        with open(os.path.join(case_dir, 'remesh', STATE_NAME), 'w', encoding='utf-8') as fh:
            json.dump({'np': self.np, 'method': self.method, 'time': time_name, 'mesh': mesh_stamp(case_dir)}, fh)

    def cache_valid(self, case_dir: str) -> bool:
        st = self._par_state(case_dir)
        _v, name = latest_time(case_dir)
        procs = processor_dirs(case_dir)
        if not st or len(procs) != self.np or st.get('np') != self.np or st.get('method') != self.method:
            return False
        if st.get('time') != name or st.get('mesh') != mesh_stamp(case_dir):
            return False
        return all(os.path.isdir(os.path.join(case_dir, p, name)) for p in procs)

    def _write_decompose_dict(self, case_dir: str) -> None:
        path = os.path.join(case_dir, 'system', 'decomposeParDict')
        text = decompose_dict_text(self.np, self.method)
        try:
            with open(path, encoding='utf-8') as fh:
                if fh.read() == text:
                    return
        except OSError:
            pass
        with open(path, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(text)

    # -- the chunk -----------------------------------------------------------------------------------
    def _run_solver(self, case_dir: str, argv: list, log_name: str) -> WslResult:
        case_dir = str(case_dir)
        t_all = time.perf_counter()
        cost = {'np': self.np, 'decompose_s': 0.0, 'solve_s': 0.0, 'reconstruct_s': 0.0, 'decomposed': False}
        _v, name = latest_time(case_dir)
        stem = log_name[:-len('.foamRun')] if log_name.endswith('.foamRun') else log_name
        if not self.cache_valid(case_dir):
            remove_processor_dirs(case_dir)
            self._write_decompose_dict(case_dir)
            d = self.exe.run(case_dir, ['decomposePar', '-latestTime', '-force'], stem + '.decomposePar',
                             self.decompose_timeout)
            cost['decompose_s'], cost['decomposed'] = round(d.seconds, 3), True
            if not d.ok:
                return self._finish(case_dir, WslResult(d.returncode or 1, time.perf_counter() - t_all,
                                                         d.log_path, d.timed_out), cost, t_all)
        s = self.exe.run(case_dir, ['mpirun', '-np', self.np, *argv, '-parallel'], log_name, self.solver_timeout)
        cost['solve_s'] = round(s.seconds, 3)
        if not s.ok:
            remove_processor_dirs(case_dir)
            return self._finish(case_dir, s, cost, t_all)
        r = self.exe.run(case_dir, ['reconstructPar', '-latestTime'], stem + '.reconstructPar',
                         self.decompose_timeout)
        cost['reconstruct_s'] = round(r.seconds, 3)
        if not r.ok:
            remove_processor_dirs(case_dir)
            return self._finish(case_dir, WslResult(r.returncode or 1, time.perf_counter() - t_all, r.log_path,
                                                     r.timed_out), cost, t_all)
        trim_processor_times(case_dir)
        _v2, name2 = latest_time(case_dir)
        self._write_par_state(case_dir, name2)
        return self._finish(case_dir, s, cost, t_all)

    def _finish(self, case_dir: str, result: WslResult, cost: dict, t0: float) -> WslResult:
        cost['total_s'] = round(time.perf_counter() - t0, 3)
        self.costs.append(cost)
        try:
            os.makedirs(os.path.join(case_dir, 'remesh'), exist_ok=True)
            with open(os.path.join(case_dir, 'remesh', COST_NAME), 'a', encoding='utf-8') as fh:
                fh.write(json.dumps(cost) + '\n')
        except OSError:
            pass
        return WslResult(result.returncode, cost['total_s'], result.log_path, result.timed_out)

    def mark_remeshed(self, case_dir: str) -> None:
        """An accepted event replaced the mesh: the processor directories belong to the old one."""
        remove_processor_dirs(str(case_dir))
        super().mark_remeshed(case_dir)

    def release(self, case_dir: str) -> int:
        """Remove the processor directories (the end of a run); the serial case is complete without them."""
        return remove_processor_dirs(str(case_dir))


# Core limit (max_cores of the Solver Environment / FOAMFLOW_MAX_CORES): a wider decomposition is refused.
_parallel_runner_init = ParallelWslRunner.__init__


def _parallel_runner_init_limited(self, np_: int, *args, **kw):
    from foamflow.coredb.app_settings import coreLimitRefusal
    refusal = coreLimitRefusal(int(np_))
    if refusal:
        raise ValueError(refusal)
    _parallel_runner_init(self, np_, *args, **kw)


ParallelWslRunner.__init__ = _parallel_runner_init_limited
