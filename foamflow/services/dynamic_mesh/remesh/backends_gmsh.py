"""Gmsh region backend: rebuild one closed region, publish through FoamMesh.

``GmshRegionBackend.rebuild(request, strategy)`` meshes the volume bounded by
``request.boundary`` (patches ``inner``, ``outer`` and the original names) and
returns it as a ``PolyMeshTopology`` with the same patch names.

Pipeline (two subprocesses, FoamMesh is never imported into this process)::

    surface.npz + meta.json
        -- worker 'mesh'    (python with `gmsh`: the WSL OpenFOAM runtime) -->  region.msh (MSH 2.2)
        -- worker 'publish' (python with FoamMesh importable)             -->  case/constant/polyMesh
        -- polymesh_io.read_polymesh                                       -->  PolyMeshTopology

The polyMesh is written by FoamMesh's own publisher
(``foammesh.core.gmsh.publish.publish`` -> ``FoamPolyMeshWriter``), not by
``gmshToFoam``: patch names, types and ordering therefore follow exactly what
FoamMesh would publish. See ``planning/remesh_p0/FOAMMESH_REQUIREMENTS.md`` for
what FoamMesh still has to provide.

Surface handling: every boundary polygon becomes triangles (the boundary mesh
is kept verbatim by Gmsh, so the region side of each interface is exactly the
triangulated retained faces; the non-conformal coupling absorbs the
difference). After meshing, tets with two or more boundary faces are split at
the centroid, because OpenFOAM's checkMesh determinant check only counts
internal faces and flags every such cell.

Recorded settings (``request.settings``) are read from ``settings['gmsh']``
(or the top level) with the keys ``algorithm3D`` (number or 'delaunay',
'frontal', 'mmg3d', 'hxt'), ``optimize``, ``optimizeNetgen``, ``sizeFactor``,
``sizeMaxFactor``; FoamMesh's own option names ``Mesh.Algorithm3D``,
``Mesh.Optimize``, ``Mesh.OptimizeNetgen`` and ``Mesh.MeshSizeFactor`` are
accepted as aliases, as is FoamMesh's job intent (``algorithms.volumeCode``,
``quality.optimize``, ``quality.netgen``, ``sizing.sizeFactor``).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional, Sequence

import numpy as np

from . import polymesh_io
from .contracts import (Generator, Patch, PolyMeshTopology, RegionRebuildRequest,
                        RegionRebuildResult)

WORKER = Path(__file__).with_name('gmsh_region_worker.py')

ALGORITHM3D = {'delaunay': 1, 'frontal': 4, 'mmg3d': 7, 'hxt': 10}

#: Strategy ladder. 0 = recorded settings; the others change one thing each
#: (1, 2, 3) or stack them (4+).
STRATEGY_DESCRIPTIONS = {
    0: 'recorded settings',
    1: 'alternate 3D algorithm (Delaunay <-> HXT)',
    2: 'optimisers on (Netgen, Relocate3D)',
    3: 'finer size, 0.75x',
}

_ALIASES = {'Mesh.Algorithm3D': 'algorithm3D', 'Mesh.Optimize': 'optimize',
            'Mesh.OptimizeNetgen': 'optimizeNetgen', 'Mesh.MeshSizeFactor': 'sizeFactor'}


# --------------------------------------------------------------------------
# environment and process running
# --------------------------------------------------------------------------

@dataclass
class GmshRuntime:
    """Where the two worker halves run.

    ``gmsh_python`` runs the 'mesh' half. With ``wsl_distro`` set it is a path
    or name inside that WSL distribution (today the only environment with the
    gmsh module); with ``wsl_distro`` empty it is a host interpreter that has
    gmsh. ``foammesh_python`` runs the 'publish' half; FoamFlow's own
    interpreter works because the publisher only needs numpy and PySide6's
    QtCore, and ``foammesh_src`` is put on that process' sys.path (read only).
    """
    wsl_distro: str = 'OpenFOAM13Runtime'
    wsl_user: str = 'foamuser'
    gmsh_python: str = 'python3'
    foammesh_python: str = sys.executable
    foammesh_src: str = field(default_factory=lambda: _foammesh_setting('src'))         # FA-A56-19: app settings
    foammesh_vendor: str = field(default_factory=lambda: _foammesh_setting('vendor'))
    timeout_mesh: float = 1800.0
    timeout_publish: float = 600.0

    @classmethod
    def from_env(cls, environ=None) -> 'GmshRuntime':
        env = os.environ if environ is None else environ
        d = cls()
        return cls(
            wsl_distro=env.get('FOAMFLOW_GMSH_WSL_DISTRO', _session_machine(d)[0]),
            wsl_user=env.get('FOAMFLOW_GMSH_WSL_USER', _session_machine(d)[1]),
            gmsh_python=env.get('FOAMFLOW_GMSH_PYTHON', d.gmsh_python),
            foammesh_python=env.get('FOAMFLOW_FOAMMESH_PYTHON', d.foammesh_python),
            foammesh_src=env.get('FOAMFLOW_FOAMMESH_SRC', d.foammesh_src),
            foammesh_vendor=env.get('FOAMFLOW_FOAMMESH_VENDOR', d.foammesh_vendor))


def _foammesh_setting(kind: str) -> str:
    """FA-A56-19: the FoamMesh folder from the app settings (``AppSettings.getFoamMeshSrc`` / ``Vendor``,
    '' = not set as their fallback, HO3 G10); the FOAMFLOW_FOAMMESH_SRC / _VENDOR env vars still override (``from_env``)."""
    from foamflow.coredb.app_settings import AppSettings
    return AppSettings.getFoamMeshSrc() if kind == 'src' else AppSettings.getFoamMeshVendor()


@dataclass
class RunResult:
    returncode: int
    stdout: str = ''
    stderr: str = ''


Runner = Callable[[Sequence[str], float], RunResult]


def subprocess_runner(argv: Sequence[str], timeout: float) -> RunResult:
    """Default runner: a plain subprocess, output decoded as UTF-8."""
    try:
        p = subprocess.run(list(argv), capture_output=True, timeout=timeout, **no_window_kwargs())
    except subprocess.TimeoutExpired:
        return RunResult(124, '', f'timed out after {timeout:.0f} s')
    except OSError as exc:
        return RunResult(127, '', f'{type(exc).__name__}: {exc}')
    return RunResult(p.returncode, p.stdout.decode('utf-8', 'replace').replace('\0', ''),
                     p.stderr.decode('utf-8', 'replace').replace('\0', ''))


def to_wsl_path(path) -> str:
    """``E:\\a\\b`` -> ``/mnt/e/a/b`` (paths already POSIX are returned unchanged)."""
    s = str(path).replace('\\', '/')
    if len(s) >= 2 and s[1] == ':':
        return f'/mnt/{s[0].lower()}{s[2:]}'
    return s


def gmsh_available(runtime: Optional[GmshRuntime] = None, runner: Runner = subprocess_runner) -> bool:
    """True when ``import gmsh`` works in the configured mesh environment."""
    rt = runtime or GmshRuntime.from_env()
    r = runner(_mesh_prefix(rt) + ['-c', 'import gmsh'], 60.0)
    return r.returncode == 0


def _mesh_prefix(rt: GmshRuntime) -> list:
    if rt.wsl_distro:
        return ['wsl.exe', '-d', rt.wsl_distro, '-u', rt.wsl_user, '--', rt.gmsh_python]
    return [rt.gmsh_python]


# --------------------------------------------------------------------------
# settings -> strategy
# --------------------------------------------------------------------------

def _algorithm_number(value) -> int:
    if isinstance(value, str):
        key = value.strip().lower()
        if key in ALGORITHM3D:
            return ALGORITHM3D[key]
        return int(float(key))
    return int(value)


def recorded_gmsh_settings(settings: Optional[dict]) -> dict:
    """The Gmsh keys of the recorded settings, normalised (see module doc)."""
    src = {}
    settings = settings or {}
    # FoamMesh's own job intent (resources/gmsh/runner_v1.py reads these keys)
    intent = settings.get('intent') if isinstance(settings.get('intent'), dict) else settings
    for section, key, name in (('algorithms', 'volumeCode', 'algorithm3D'),
                               ('quality', 'optimize', 'optimize'),
                               ('quality', 'netgen', 'optimizeNetgen'),
                               ('sizing', 'sizeFactor', 'sizeFactor')):
        block = intent.get(section)
        if isinstance(block, dict) and block.get(key) is not None:
            src[name] = block[key]
    if isinstance(settings.get('gmsh'), dict):
        src.update(settings['gmsh'])
    for k in ('algorithm3D', 'optimize', 'optimizeNetgen', 'sizeFactor', 'sizeMaxFactor',
              'randomFactor3D', *_ALIASES):
        if k in settings and k not in src:
            src[k] = settings[k]
    out = {}
    for k, v in src.items():
        key = _ALIASES.get(k, k)
        if key == 'algorithm3D':
            out[key] = _algorithm_number(v)
        elif key in ('optimize', 'optimizeNetgen'):
            out[key] = bool(float(v)) if not isinstance(v, bool) else v
        elif key in ('sizeFactor', 'sizeMaxFactor', 'randomFactor3D'):
            out[key] = float(v)
    return out


def strategy_params(settings: Optional[dict], strategy: int = 0) -> dict:
    """Worker parameters for ``strategy`` (0 = recorded settings)."""
    p = {'algorithm3D': 1, 'optimize': True, 'optimizeNetgen': True, 'optimizers': [],
         'sizeFactor': 1.0, 'sizeMaxFactor': 1.5, 'splitBoundaryCells': True}
    p.update(recorded_gmsh_settings(settings))
    s = int(strategy)
    if s == 1 or s >= 4:
        p['algorithm3D'] = 10 if p['algorithm3D'] != 10 else 1
    if s == 2 or s >= 4:
        p['optimize'] = True
        p['optimizeNetgen'] = True
        p['optimizers'] = ['Netgen', 'Relocate3D']
    if s == 3:
        p['sizeFactor'] *= 0.75
    elif s >= 4:
        p['sizeFactor'] *= 0.75 ** (s - 2)
    return p


def _control_categories(patches: Sequence[Patch]) -> dict:
    """FoamMesh publish categories: walls stay walls, everything else is a plain patch.

    Exact types and entries are restored from the request after read-back, so
    this only decides what FoamMesh's publisher is told.
    """
    return {p.name: ('wall' if p.type == 'wall' else 'patch') for p in patches}


def triangle_counts(boundary: PolyMeshTopology) -> dict:
    """Expected boundary triangles per patch name (a k-gon gives k-2)."""
    out = {}
    for p in boundary.patches:
        out[p.name] = int(sum(len(boundary.faces[i]) - 2
                              for i in range(p.startFace, p.startFace + p.nFaces)))
    return out


# --------------------------------------------------------------------------
# the backend
# --------------------------------------------------------------------------

def _last_json(text: str) -> dict:
    for line in reversed(text.strip().splitlines()):
        line = line.strip()
        if line.startswith('{') and line.endswith('}'):
            try:
                return json.loads(line)
            except ValueError:
                continue
    return {}


def write_surface(boundary: PolyMeshTopology, target_cell_size, path) -> None:
    sizes = np.fromiter((len(f) for f in boundary.faces), dtype=np.int64, count=boundary.nFaces)
    nodes = (np.concatenate([np.asarray(f, dtype=np.int64) for f in boundary.faces])
             if boundary.nFaces else np.zeros(0, dtype=np.int64))
    face_patch = np.zeros(boundary.nFaces, dtype=np.int64)
    for i, p in enumerate(boundary.patches):
        face_patch[p.startFace:p.startFace + p.nFaces] = i
    np.savez(path, points=np.asarray(boundary.points, dtype=np.float64), face_nodes=nodes,
             face_sizes=sizes, face_patch=face_patch,
             face_size=np.asarray(target_cell_size, dtype=np.float64))


@dataclass
class GmshRegionBackend:
    """``RegionBackend`` for Gmsh meshes published by FoamMesh.

    ``runner`` is injectable so tests can replace both subprocesses.
    ``last`` holds the worker reports of the most recent rebuild (timings, tet
    counts, how many boundary tets were split) for the caller's log.
    """
    runtime: GmshRuntime = field(default_factory=GmshRuntime.from_env)
    runner: Runner = subprocess_runner
    generator: Generator = Generator.GMSH
    keep_files: bool = True
    last: dict = field(default_factory=dict)

    def rebuild(self, request: RegionRebuildRequest, strategy: int = 0) -> RegionRebuildResult:
        t0 = time.time()
        try:
            mesh, message = self._rebuild(request, strategy)
        except Exception as exc:                  # noqa: BLE001 - backend failures are results, not crashes
            return RegionRebuildResult(False, None, f'{type(exc).__name__}: {exc}', time.time() - t0)
        return RegionRebuildResult(mesh is not None, mesh, message, time.time() - t0)

    # -- steps ----------------------------------------------------------

    def _rebuild(self, request: RegionRebuildRequest, strategy: int):
        b = request.boundary
        if request.generator is not Generator.GMSH:
            return None, f'GmshRegionBackend cannot rebuild a {request.generator.value} region'
        if b.nFaces == 0 or not b.patches:
            return None, 'region boundary has no faces'
        sizes = np.asarray(request.target_cell_size, dtype=np.float64)
        if sizes.shape != (b.nFaces,) or not np.all(np.isfinite(sizes)) or np.any(sizes <= 0):
            return None, 'target_cell_size must be positive and match the boundary faces'
        names = [p.name for p in b.patches]
        if len(set(names)) != len(names):
            return None, 'duplicate patch names in the region boundary'

        root = Path(request.workdir) if request.workdir else Path(tempfile.mkdtemp(prefix='gmshregion_'))
        work = root / f'gmsh_s{int(strategy)}'
        n = 1
        while work.exists():                      # a retry in the same workdir gets its own folder
            n += 1
            work = root / f'gmsh_s{int(strategy)}_{n}'
        work.mkdir(parents=True)
        params = strategy_params(request.settings, strategy)
        surface, meta, msh = work / 'surface.npz', work / 'meta.json', work / 'region.msh'
        cats, case = work / 'categories.json', work / 'case'
        write_surface(b, sizes, surface)
        meta.write_text(json.dumps({'patches': [{'name': p.name, 'type': p.type} for p in b.patches],
                                    'params': params}), encoding='utf-8')
        cats.write_text(json.dumps(_control_categories(b.patches)), encoding='utf-8')
        rt = self.runtime

        mesh_cmd = _mesh_prefix(rt)
        conv = to_wsl_path if rt.wsl_distro else str
        mesh_cmd += [conv(WORKER), 'mesh', '--surface', conv(surface), '--meta', conv(meta), '--out', conv(msh)]
        r = self.runner(mesh_cmd, rt.timeout_mesh)
        info = _last_json(r.stdout)
        self.last = {'mesh': info, 'params': params, 'strategy': strategy}
        if r.returncode != 0 or not info.get('ok'):
            return None, (f'gmsh meshing failed (exit {r.returncode}): '
                          f'{info.get("message") or r.stderr.strip()[-400:] or r.stdout.strip()[-400:]}')

        pub_cmd = [rt.foammesh_python, str(WORKER), 'publish', '--msh', str(msh),
                   '--out', str(case / 'constant' / 'polyMesh'), '--categories', str(cats),
                   '--foammesh-src', rt.foammesh_src, '--foammesh-vendor', rt.foammesh_vendor]
        r = self.runner(pub_cmd, rt.timeout_publish)
        info = _last_json(r.stdout)
        self.last['publish'] = info
        if r.returncode != 0 or not info.get('ok'):
            return None, (f'FoamMesh publish failed (exit {r.returncode}): '
                          f'{info.get("message") or r.stderr.strip()[-400:] or r.stdout.strip()[-400:]}')

        mesh = polymesh_io.read_polymesh(str(case))
        problem = self._conform(b, mesh)
        if problem:
            return None, problem
        mesh.cellZones = {}          # the publisher's single 'region' zone has no meaning after merge
        mesh.faceZones = {}
        mesh.pointZones = {}
        if not self.keep_files:
            shutil.rmtree(work, ignore_errors=True)
        s = self.last['mesh']
        return mesh, (f'gmsh strategy {strategy} ({STRATEGY_DESCRIPTIONS.get(strategy, "stacked")}): '
                      f'{mesh.nCells} cells, {s.get("split", 0)} boundary tets split')

    @staticmethod
    def _conform(boundary: PolyMeshTopology, mesh: PolyMeshTopology) -> str:
        """Check the published mesh kept every patch name and boundary triangle; restore types/entries."""
        want = triangle_counts(boundary)
        got = {p.name: p for p in mesh.patches}
        if set(got) != set(want):
            return (f'published patches {sorted(got)} differ from the request {sorted(want)} '
                    f'(names not preserved)')
        for name, n in want.items():
            if got[name].nFaces != n:
                return (f'patch {name!r}: published {got[name].nFaces} faces, boundary has {n} triangles '
                        f'(boundary mesh was changed)')
        req = {p.name: p for p in boundary.patches}
        for p in mesh.patches:
            p.type = req[p.name].type
            p.entries = dict(req[p.name].entries)
        return ''


def _session_machine(defaults: GmshRuntime) -> tuple:
    """Host environment: the machine and user of this session (the FOAMFLOW_GMSH_* variables still override)."""
    from foamflow.services.dynamic_mesh.remesh.wsl_runner import DEFAULT_BASHRC, session_machine
    return session_machine((defaults.wsl_distro, defaults.wsl_user, DEFAULT_BASHRC))

# No console window for background child processes (FoamFlow.exe is a windowed build).
# Imported at the end so the lines cited in planning/DEFECT_REGISTER.md do not move;
# the name is looked up when a launch runs.
from foamflow_core.no_window import no_window_kwargs  # noqa: E402
