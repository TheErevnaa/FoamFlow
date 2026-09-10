#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""TopoChanger composition model — supports catalog-confirmed combinations.

OpenFOAM v13 evidence:
- floatingObject  : refiner + distributor  (2-feature composition)
- rotatingCube    : solidBody + refiner + distributor + NCC  (4-feature)

This module provides ``TopoChangerComposition``, a lightweight container
that holds a primary ``TopoChanger`` and an optional ``DynamicMeshDistributor``
and checks their combination against the capability catalog before export.

Supported compositions (as of OF13 evidence):
  ✓ meshToMesh only
  ✓ refiner only
  ✓ refiner + distributor
  ✓ refiner + loadBalancer
  ✗ meshToMesh + refiner         (not confirmed in any OF13 tutorial)
  ✗ meshToMesh + distributor     (not confirmed in any OF13 tutorial)

Unknown combinations produce a warning; they do not block export but should
be confirmed with expert raw dict mode.
"""
from __future__ import annotations

from dataclasses import dataclass, field as dataClassField
from typing import List, Optional, Tuple

from foamflow.base.dynamic_mesh.topo_changer import TopoChanger, TopoChangerType
from foamflow.base.dynamic_mesh.distributor import DynamicMeshDistributor, DistributorType


# Confirmed combinations: (TopoChangerType, DistributorType) -> evidence
_CONFIRMED_COMBINATIONS: dict = {
    (TopoChangerType.NONE,        DistributorType.NONE):         'trivial',
    (TopoChangerType.MESH_TO_MESH, DistributorType.NONE):        'engine2Valve2D, movingCone',
    (TopoChangerType.REFINER,     DistributorType.NONE):         'damBreak3D',
    (TopoChangerType.REFINER,     DistributorType.DISTRIBUTOR):  'floatingObject, rotatingCube',
    (TopoChangerType.REFINER,     DistributorType.LOAD_BALANCER):'cyclone (inferred)',
    (TopoChangerType.NONE,        DistributorType.LOAD_BALANCER):'aachenBomb, counterFlowFlame2D',
    (TopoChangerType.NONE,        DistributorType.DISTRIBUTOR):  'floatingObject (base)',
}

# Blocked combinations: cannot coexist
_BLOCKED_COMBINATIONS: List[Tuple] = [
    (TopoChangerType.MESH_TO_MESH, DistributorType.DISTRIBUTOR),
    (TopoChangerType.MESH_TO_MESH, DistributorType.LOAD_BALANCER),
]


@dataclass
class TopoChangerComposition:
    """Validated composition of topoChanger + distributor.

    Holds the two model objects and provides compatibility checking.
    The actual dictionary output is delegated to each model's ``asDict()``.

    Attributes:
        topoChanger:   Primary topology changer (meshToMesh or refiner).
        distributor:   Optional dynamic distributor/loadBalancer.
    """

    topoChanger:  TopoChanger            = dataClassField(default_factory=TopoChanger)
    distributor:  DynamicMeshDistributor = dataClassField(default_factory=DynamicMeshDistributor)

    # ── Compatibility checks ──────────────────────────────────────────────

    @property
    def combination_key(self) -> Tuple:
        return (self.topoChanger.changerType, self.distributor.distributorType)

    @property
    def is_confirmed(self) -> bool:
        """True when this combination has tutorial evidence."""
        return self.combination_key in _CONFIRMED_COMBINATIONS

    @property
    def is_blocked(self) -> bool:
        """True when this combination is explicitly known to be incompatible."""
        return self.combination_key in _BLOCKED_COMBINATIONS

    def evidence(self) -> str:
        return _CONFIRMED_COMBINATIONS.get(self.combination_key, '')

    def compatibility_errors(self) -> List[str]:
        """Return list of error strings for invalid combinations."""
        errors = []
        if self.is_blocked:
            tc = self.topoChanger.changerType.value
            dt = self.distributor.distributorType.value
            errors.append(
                f'The combination of topoChanger "{tc}" and distributor "{dt}" '
                f'is not confirmed in any OpenFOAM 13 tutorial. '
                f'Use expert raw dictionary mode if this is intentional.'
            )
        return errors

    def compatibility_warnings(self) -> List[str]:
        """Return list of warnings for unconfirmed-but-not-blocked combinations."""
        warnings = []
        if not self.is_confirmed and not self.is_blocked:
            tc = self.topoChanger.changerType.value
            dt = self.distributor.distributorType.value
            warnings.append(
                f'The combination of topoChanger "{tc}" and distributor "{dt}" '
                f'has no OpenFOAM 13 tutorial evidence. Proceed with caution.'
            )
        return warnings

    # ── Dict output ───────────────────────────────────────────────────────

    def topo_dict(self) -> Optional[dict]:
        """Return the topoChanger dict or None if disabled."""
        if not self.topoChanger.enabled:
            return None
        from foamflow.base.dynamic_mesh.refiner import RefinerTopoChanger
        if self.topoChanger.changerType == TopoChangerType.REFINER:
            if self.topoChanger.refiner is not None and isinstance(
                self.topoChanger.refiner, RefinerTopoChanger
            ):
                return self.topoChanger.refiner.asDict()
        if self.topoChanger.changerType == TopoChangerType.MESH_TO_MESH:
            # Delegate to the writer for meshToMesh (needs timesInclude etc.)
            return None  # writer handles this path directly
        return dict(getattr(self.topoChanger, 'rawCoeffs', None) or {})

    def distributor_dict(self) -> Optional[dict]:
        """Return the distributor dict or None if disabled."""
        if not self.distributor.enabled:
            return None
        return self.distributor.asDict()
