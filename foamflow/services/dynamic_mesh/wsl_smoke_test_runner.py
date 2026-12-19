#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""WSL Dynamic Mesh Smoke-Test Runner.

Provides the infrastructure for running OpenFOAM v13 tutorial cases
through the FoamFlow case generator and verifying that the solver
completes without error.

Design:
- Tests are SKIPPED (not failed) when WSL/OpenFOAM is unavailable.
- Tests are SKIPPED when the required tutorial directory is absent.
- The runner generates the case to a temp directory via FoamFlow,
  then shells out to WSL to run blockMesh + solver.
- Solver output is scanned for well-known fatal error signatures.

Usage (manual)::

    pytest -m wsl foamflow/test/test_openfoam/test_dynamic_mesh_wsl.py -v -s

The tests are excluded from the normal CI matrix (marked ``wsl``): since
FF-H027 ``pytest.ini`` ``addopts`` deselects ``wsl``, so a run without
``-m wsl`` collects none of them.

Evidence targets from V2 plan:
  ✓ engine2Valve2D  — multiValveEngine + meshToMesh
  ✓ damBreak3D      — refiner
  ✓ floatingObject  — refiner + solidBody motion
"""
from __future__ import annotations

import logging
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import List, Optional

_log = logging.getLogger(__name__)


# ── WSL detection ─────────────────────────────────────────────────────────────

def _wsl_available() -> bool:
    """Return True if WSL is installed and wsl.exe is callable."""
    if platform.system() != 'Windows':
        return False
    try:
        result = subprocess.run(
            ['wsl', '--list', '--quiet'],
            capture_output=True, timeout=10, **no_window_kwargs(),
        )
        return result.returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def _openfoam_wsl_path() -> Optional[str]:
    """Return the path to OpenFOAM bashrc inside WSL, or None if not found.

    Searches common OpenFOAM installation locations within WSL.
    """
    candidates = [
        '/opt/openfoam13/etc/bashrc',
        '/home/OpenFOAM/OpenFOAM-13/etc/bashrc',
    ]
    for candidate in candidates:
        try:
            result = subprocess.run(
                ['wsl', 'test', '-f', candidate],
                capture_output=True, timeout=10, **no_window_kwargs(),
            )
        except (FileNotFoundError, subprocess.TimeoutExpired):
            _log.debug('WSL did not respond while probing %s', candidate, exc_info=True)
            return None
        if result.returncode == 0:
            return candidate
    return None


def _wsl_path(windows_path: Path) -> str:
    """Convert a Windows path to a WSL-accessible path string."""
    p = str(windows_path).replace('\\', '/')
    if len(p) >= 2 and p[1] == ':':
        drive = p[0].lower()
        p = f'/mnt/{drive}{p[2:]}'
    return p


# ── Smoke test result ─────────────────────────────────────────────────────────

FATAL_PATTERNS = [
    'FOAM FATAL ERROR',
    'FOAM FATAL IO ERROR',
    'Segmentation fault',
    'killed',
]


class SmokeTestResult:
    def __init__(self, case_name: str, returncode: int, stdout: str, stderr: str):
        self.case_name = case_name
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr

    @property
    def ok(self) -> bool:
        if self.returncode != 0:
            return False
        combined = (self.stdout + self.stderr).upper()
        return not any(pat.upper() in combined for pat in FATAL_PATTERNS)

    @property
    def fatal_lines(self) -> List[str]:
        lines = (self.stdout + '\n' + self.stderr).splitlines()
        return [l for l in lines if any(pat in l for pat in FATAL_PATTERNS)]

    def summary(self) -> str:
        status = 'PASS' if self.ok else 'FAIL'
        return f'[{status}] {self.case_name}: rc={self.returncode}'


# ── WSL Runner ────────────────────────────────────────────────────────────────

class WslSmokeTestRunner:
    """Run a FoamFlow-generated OpenFOAM case through WSL.

    Steps:
    1. Generate the case to a temp directory via ``DynamicMeshDict.build()``.
    2. Shell out to WSL: source OF bashrc → run the selected mesher + solver.
    3. Parse solver output for fatal error signatures.
    4. Return ``SmokeTestResult``.

    Args:
        of_bashrc:  Path within WSL to the OpenFOAM bashrc (auto-detected if None).
        timeout_s:  Timeout in seconds for each WSL command.
    """

    def __init__(
        self,
        of_bashrc: Optional[str] = None,
        timeout_s: int = 300,
    ):
        self.of_bashrc = of_bashrc or _openfoam_wsl_path()
        self.timeout_s = timeout_s

    def commands(
        self,
        case_dir: Path,
        solver: str = 'foamRun',
        extra_commands: Optional[List[str]] = None,
    ) -> List[str]:
        """The shell commands this case is run through, in order.

        FF-0049. The mesher is SELECTED, not fixed: a case with the
        zero-dimensional reactor enabled needs v13's `zeroDimensionalMesh`,
        because `blockMesh` cannot build a mesh with no geometric directions and
        `zeroDimensionalFixedPressure` fatals on every mesh that has one. That
        is the same substitution v13's own nc7h16 Allrun makes.
        """
        from foamflow.openfoam.zero_dimensional_reactor import meshUtility

        wsl_case = _wsl_path(case_dir)
        source_cmd = f'. {self.of_bashrc}' if self.of_bashrc else 'true'
        mesher = meshUtility()
        return [
            source_cmd,
            f'cd {wsl_case}',
            *(extra_commands or []),
            f'{mesher} > log.{mesher} 2>&1',
            f'{solver} > log.{solver} 2>&1',
        ]

    def run_case(
        self,
        case_dir: Path,
        solver: str = 'foamRun',
        extra_commands: Optional[List[str]] = None,
    ) -> SmokeTestResult:
        """Run a case already set up in ``case_dir``.

        Args:
            case_dir:       Path to the prepared case directory (Windows path).
            solver:         OF solver to invoke after the mesher.
            extra_commands: Additional shell commands to run before the solver.
        """
        script = ' && '.join(self.commands(case_dir, solver, extra_commands))

        try:  # the deadline is enforced INSIDE WSL; a Windows timeout kills only wsl.exe
            result = subprocess.run(  # GNU timeout: TERM its process group, KILL 10 s later
                ['wsl', 'timeout', '--kill-after=10s', f'{max(1, int(self.timeout_s))}s', 'bash', '-lc', script],
                capture_output=True, text=True, **no_window_kwargs(),
                timeout=max(1, int(self.timeout_s)) + 40,  # Windows-side backstop only
            )
            if result.returncode in (124, 137): raise subprocess.TimeoutExpired(result.args, self.timeout_s)
            # Read solver log if written
            solver_log = case_dir / f'log.{solver}'
            stdout = result.stdout
            if solver_log.exists():
                stdout += '\n' + solver_log.read_text(errors='replace')

            return SmokeTestResult(
                case_name=case_dir.name,
                returncode=result.returncode,
                stdout=stdout,
                stderr=result.stderr,
            )
        except subprocess.TimeoutExpired:
            return SmokeTestResult(
                case_name=case_dir.name,
                returncode=-1,
                stdout='',
                stderr=f'WSL command timed out after {self.timeout_s}s',
            )
        except Exception as exc:
            return SmokeTestResult(
                case_name=case_dir.name,
                returncode=-2,
                stdout='',
                stderr=str(exc),
            )


# ── Tutorial fixture helper ───────────────────────────────────────────────────

TUTORIALS_ROOT = Path(__file__).parents[4] / 'OpenfoamV13_tutorials'


def tutorial_case_path(rel_path: str) -> Optional[Path]:
    """Return the absolute path to a tutorial case or None if not found."""
    p = TUTORIALS_ROOT / rel_path
    return p if p.exists() else None


def copy_tutorial_to_temp(rel_path: str) -> Optional[Path]:
    """Copy a tutorial to a temp directory and return its path.

    Returns None if the tutorial is not found.
    """
    src = tutorial_case_path(rel_path)
    if src is None:
        return None
    tmp = Path(tempfile.mkdtemp(prefix='foamflow_wsl_'))
    dest = tmp / src.name
    shutil.copytree(str(src), str(dest))
    return dest

# No console window for background child processes (FoamFlow.exe is a windowed build).
# Imported at the end so the lines cited in planning/DEFECT_REGISTER.md do not move;
# the name is looked up when a launch runs.
from foamflow_core.no_window import no_window_kwargs  # noqa: E402
