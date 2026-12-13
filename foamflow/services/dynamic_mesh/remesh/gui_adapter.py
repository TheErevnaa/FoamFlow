"""What the Dynamic Mesh page needs to know about the mesh's remeshability.

The eligibility analysis itself (provenance matching, rule checks) is built
elsewhere; the page only displays its result. It asks an EligibilityProvider,
so tests and the real implementation plug in without the page changing.
Nothing here touches Qt or CoreDB.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Protocol

from foamflow.services.dynamic_mesh.remesh.contracts import (
    EligibilityReport, Generator, ProvenanceStatus,
)


@dataclass
class EligibilityView:
    """Everything the page shows read-only about the mesh source."""
    generator: Generator = Generator.UNKNOWN
    status: ProvenanceStatus = ProvenanceStatus.MISSING
    report: Optional[EligibilityReport] = None
    evidence: list = field(default_factory=list)
    layer_source: str = ''       # 'recorded' (FoamMesh record) | 'detected' (mesh shape) | '' unknown
    layer_note: str = ''         # why the record's layers were not used, if so


class EligibilityProvider(Protocol):
    def current(self) -> Optional[EligibilityView]:
        """The view for the case's current mesh, or None when not evaluated."""
        ...


class NullEligibilityProvider:
    """Default until the eligibility analysis is wired in: nothing evaluated."""

    def current(self) -> Optional[EligibilityView]:
        return None


def make_runner(settings=None, case_dir=None, out=None):
    """The solver runner for a run: ``meshPreview`` moves the body and remeshes with no flow solved
    (``foamRun -solver movingMesh``), anything else is the normal flow run.

    With ``case_dir`` the runner is wrapped for the application's Run (``run_controller.ControlledRunner``): it
    stops at a chunk boundary when the user asks and reports each chunk and event through ``out``."""
    from foamflow.base.dynamic_mesh.remesh_settings import RunMode
    from foamflow.services.dynamic_mesh.remesh.wsl_runner import WslSolverRunner
    meshOnly = settings is not None and getattr(settings, 'run_mode', RunMode.FULL) == RunMode.MESH_PREVIEW
    runner = WslSolverRunner(mesh_only=meshOnly)
    if case_dir is None:
        return runner
    from foamflow.services.dynamic_mesh.remesh.run_controller import ControlledRunner
    return ControlledRunner(runner, case_dir, out)


def defaultProvider() -> EligibilityProvider:
    return NullEligibilityProvider()
