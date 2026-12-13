#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Structured model for the v13 ``distributor`` / ``loadBalancer`` blocks.

OpenFOAM Foundation v13 evidence:
- ``type distributor``   : floatingObject, rotatingCube
- ``type loadBalancer``  : cyclone, aachenBomb, counterFlowFlame2D_GRI

These are two *distinct* OpenFOAM types with different parameter sets:

distributor (floatingObject, rotatingCube)::

    distributor
    {
        type                    distributor;
        redistributionInterval  10;
        maxImbalance            0.1;
        libs                    (fvMeshDistributors);
    }

loadBalancer (cyclone, aachenBomb)::

    distributor
    {
        type                    loadBalancer;
        redistributionInterval  10;
        multiConstraint         true;
        libs                    (fvMeshDistributors);
    }

Both types must only be used in parallel runs.  The model emits a
validation warning for serial configurations.
"""
from __future__ import annotations

from dataclasses import dataclass, field as dataClassField
from enum import Enum
from typing import List

from foamflow.coredb.libdb import E, nsmap
from foamflow.base.dynamic_mesh.dict_utils import load_dict_text as _loadDictText, dump_dict_text as _dumpDictText


class DistributorType(Enum):
    """Parallel dynamic mesh distributor/load-balancer type."""
    NONE         = 'none'
    DISTRIBUTOR  = 'distributor'
    LOAD_BALANCER = 'loadBalancer'


@dataclass
class DynamicMeshDistributor:
    """Structured model for the OpenFOAM v13 distributor block.

    Attributes:
        distributorType:        DISTRIBUTOR or LOAD_BALANCER (or NONE).
        redistributionInterval: How often (in time steps) to check balance.
        maxImbalance:           Imbalance threshold for ``distributor`` type.
        multiConstraint:        Enable multi-constraint balancing for ``loadBalancer``.
        libs:                   Runtime library list (default: fvMeshDistributors).
        rawCoeffs:              Expert passthrough for unknown coefficients.
    """

    distributorType: DistributorType = DistributorType.NONE
    redistributionInterval: int = 10
    maxImbalance: float = 0.1
    multiConstraint: bool = True  # loadBalancer_fvMeshDistributor.C:58 default
    libs: List[str] = dataClassField(default_factory=lambda: ['fvMeshDistributors'])
    rawCoeffs: dict = dataClassField(default_factory=dict)
    # fvMeshDistributor optional `velocityFields` (fvMeshDistributor.C:53); written only when set.
    velocityFields: List[str] = dataClassField(default_factory=list)

    @property
    def enabled(self) -> bool:
        return self.distributorType != DistributorType.NONE

    # ── Serialization ─────────────────────────────────────────────────────

    @classmethod
    def fromElement(cls, e) -> 'DynamicMeshDistributor':
        if e is None:
            return cls()

        type_text = e.findtext('distributorType', default='none', namespaces=nsmap) or 'none'
        try:
            dist_type = DistributorType(type_text)
        except ValueError:
            dist_type = DistributorType.NONE

        libs_text = e.findtext('libs', default='', namespaces=nsmap) or ''
        libs = [l.strip() for l in libs_text.split() if l.strip()] or ['fvMeshDistributors']

        return cls(
            distributorType=dist_type,
            redistributionInterval=int(
                e.findtext('redistributionInterval', default='10', namespaces=nsmap) or 10
            ),
            maxImbalance=float(
                e.findtext('maxImbalance', default='0.1', namespaces=nsmap) or 0.1
            ),
            multiConstraint=(
                e.findtext('multiConstraint', default='true', namespaces=nsmap) == 'true'
            ),
            libs=libs,
            velocityFields=(e.findtext('velocityFields', default='', namespaces=nsmap) or '').split(),
            rawCoeffs=_loadDictText(
                e.findtext('rawCoeffs', default='', namespaces=nsmap)
            ),
        )

    def toElement(self):
        extra = [E('velocityFields', ' '.join(self.velocityFields))] if self.velocityFields else []
        return E('distributor',
                 E('distributorType', self.distributorType.value),
                 E('redistributionInterval', str(self.redistributionInterval)),
                 E('maxImbalance', str(self.maxImbalance)),
                 E('multiConstraint', 'true' if self.multiConstraint else 'false'),
                 E('libs', ' '.join(self.libs)),
                 E('rawCoeffs', _dumpDictText(self.rawCoeffs)),
                 *extra)

    # ── Validation helpers ─────────────────────────────────────────────────

    def validate(self, is_parallel: bool = True) -> List[str]:
        """Return a list of validation error strings; empty means OK."""
        errors = []
        if not self.enabled:
            return errors
        if not is_parallel:
            errors.append(
                f"'{self.distributorType.value}' requires a parallel run. "
                "Disable the distributor for serial cases."
            )
        if self.redistributionInterval < 1:
            errors.append(
                f"redistributionInterval must be ≥ 1 (got {self.redistributionInterval})."
            )
        if self.distributorType in (DistributorType.DISTRIBUTOR, DistributorType.LOAD_BALANCER):  # FA-A06-7
            if self.maxImbalance <= 0 or self.maxImbalance >= 1:
                errors.append(
                    f"maxImbalance should be between 0 and 1 "
                    f"(got {self.maxImbalance})."
                )
        return errors

    # ── Dict building (for the writer) ────────────────────────────────────

    def asDict(self) -> dict:
        """Return the OpenFOAM dictionary representation."""
        if not self.enabled:
            return {}

        d: dict = {
            'type': self.distributorType.value,
            'redistributionInterval': self.redistributionInterval,
            'libs': [f'"{lib}"' for lib in self.libs],
        }

        # FA-A06-7: loadBalancer derives from distributor and uses maxImbalance (loadBalancer_fvMeshDistributor.C:57,182)
        d['maxImbalance'] = self.maxImbalance
        if self.distributorType == DistributorType.LOAD_BALANCER:
            # v13 defaults to true, so a False choice must be written explicitly (AUD-123)
            d['multiConstraint'] = 'true' if self.multiConstraint else 'false'

        if self.velocityFields:
            d['velocityFields'] = list(self.velocityFields)

        # Expert passthrough
        if self.rawCoeffs:
            for k, v in self.rawCoeffs.items():
                if k not in ('type', 'libs'):
                    d.setdefault(k, v)

        return d
