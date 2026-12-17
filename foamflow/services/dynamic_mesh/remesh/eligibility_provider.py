"""The real EligibilityProvider: provenance, remeshability and zone rules on the case mesh.

``compute`` is synchronous and heavy (reads the polyMesh, builds the zones);
the Dynamic Mesh page awaits ``evaluate`` which runs it off the GUI thread
(``asyncio.to_thread``, the repo's pattern). ``current`` only returns the last
result, so the panel can call it from the GUI thread at any time.

Caching. A cheap signature of the polyMesh files (name, size, mtime) skips the
read when nothing changed. After a read the result is keyed by the mesh
fingerprint plus the bodies and zone parameters, so a mesh that was only
touched (same content) does not rebuild the zones. The zone-file signatures
are not part of the key: the zones are derived from the mesh geometry alone.
"""
from __future__ import annotations

import asyncio
import dataclasses
import os
from typing import Callable, Optional

from foamflow.base.dynamic_mesh.mesh_provenance import assess_remeshability, detect_provenance
from foamflow.services.dynamic_mesh.remesh import polymesh_io
from foamflow.services.dynamic_mesh.remesh.contracts import (
    EligibilityReport, Generator, ProvenanceStatus, Remeshability, RuleResult, ZoneParameters,
    mesh_fingerprint,
)
from foamflow.services.dynamic_mesh.remesh.eligibility import zone_eligibility
from foamflow.services.dynamic_mesh.remesh.gui_adapter import EligibilityView
from foamflow.services.dynamic_mesh.remesh.layer_source import records_signature, resolve_layers
from foamflow.services.dynamic_mesh.remesh.zones import build_zones

# FF-1114x: v13 foamFormatConvert has no -ascii option; it writes in the controlDict writeFormat
BINARY_MESSAGE = 'binary mesh: set writeFormat ascii in system/controlDict, then run foamFormatConvert'

_TOPOLOGY_FILES = ('points', 'faces', 'owner', 'neighbour', 'boundary')


def _signature(case_dir, region) -> tuple:
    d = polymesh_io.mesh_dir(case_dir, region)
    sig = []
    for name in _TOPOLOGY_FILES:
        for suffix in ('', '.gz'):
            p = os.path.join(d, name + suffix)
            try:
                st = os.stat(p)
            except OSError:
                continue
            sig.append((name + suffix, st.st_size, st.st_mtime_ns))
    return tuple(sig)


def _failure_view(rule: str, detail: str, missing: list) -> EligibilityView:
    report = EligibilityReport(Remeshability.INELIGIBLE, Generator.UNKNOWN,
                               [RuleResult(rule, False, detail)], list(missing))
    return EligibilityView(Generator.UNKNOWN, ProvenanceStatus.MISSING, report, [detail])


class RealEligibilityProvider:
    """Implements gui_adapter.EligibilityProvider.

    ``inputs`` is a callable returning ``(case_dir, region, bodies, zone_params)``;
    it is called on the GUI thread (it may touch CoreDB), the analysis is not.
    """

    def __init__(self, inputs: Callable[[], tuple]):
        self._inputs = inputs
        self._view: Optional[EligibilityView] = None
        self._last: Optional[tuple] = None        # (signature, bodies key, params) of self._view
        self._by_fingerprint: dict = {}

    # -- EligibilityProvider protocol
    def current(self) -> Optional[EligibilityView]:
        return self._view

    # -- evaluation
    async def evaluate(self) -> Optional[EligibilityView]:
        """Evaluate off the GUI thread; returns the (possibly cached) view."""
        try:
            args = self._inputs()
        except Exception:
            return self._view
        if args is None:
            return self._view
        return await asyncio.to_thread(self.compute, *args)

    def compute(self, case_dir, region, bodies, params: ZoneParameters, robust=None) -> EligibilityView:
        bodies = list(bodies or [])
        bkey = tuple((b.name, tuple(b.patches)) for b in bodies)
        sig = _signature(case_dir, region)
        key = (sig, records_signature(case_dir), bkey, dataclasses.astuple(params), _robustKey(robust)); self._robust = robust
        if self._view is not None and self._last == key:
            return self._view
        view = self._analyse(case_dir, region, bodies, bkey, params, sig)
        self._view, self._last = view, key
        return view

    def _analyse(self, case_dir, region, bodies, bkey, params, sig) -> EligibilityView:
        if not sig:
            return _failure_view('mesh.present', 'no polyMesh found in the case',
                                 ['a mesh (import or generate it first)'])
        try:
            mesh = polymesh_io.read_polymesh(case_dir, region)
        except polymesh_io.BinaryMeshError:
            return _failure_view('mesh.format.ascii', BINARY_MESSAGE,
                                 ['ASCII polyMesh (writeFormat ascii in system/controlDict, then foamFormatConvert)'])
        except polymesh_io.PolyMeshFormatError as ex:
            return _failure_view('mesh.readable', f'the polyMesh could not be read: {ex}', [])

        ck = (mesh_fingerprint(mesh), bkey, dataclasses.astuple(params), _robustKey(getattr(self, '_robust', None)))

        provenance = detect_provenance(case_dir, mesh)
        layers = resolve_layers(case_dir, region, mesh, provenance)
        ck = ck + (layers.key,)
        if ck in self._by_fingerprint:
            return self._by_fingerprint[ck]
        prov_report = assess_remeshability(provenance, case_dir, bodies, layers.source, layers.warning)
        if bodies:
            names = {p.name for p in mesh.patches}
            if all(b.patches and set(b.patches) <= names for b in bodies):
                zones = build_zones(mesh, bodies, params, layer_membership=layers.membership, robust=getattr(self, '_robust', None))
                report = zone_eligibility(mesh, bodies, params, prov_report, zones=zones)
            else:
                report = prov_report
                report.rules = list(report.rules) + [RuleResult(
                    'zone.bodies.patches', False, 'a body patch is not a patch of the mesh')]
                report.remeshability = Remeshability.INELIGIBLE
        else:
            report = prov_report
        view = EligibilityView(provenance.generator, provenance.status, report, list(provenance.evidence),
                               layers.source, layers.warning)
        if len(self._by_fingerprint) > 8:
            self._by_fingerprint.clear()
        self._by_fingerprint[ck] = view
        return view


def _robustKey(robust):
    """FA-A77-3: the wall-contact settings are part of the cache key (None = the defaults)."""
    return None if robust is None else dataclasses.astuple(robust)
