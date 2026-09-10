#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Model for the Non-Conformal Coupling (NCC) sliding interface workflow.

OpenFOAM v13 evidence: ballValve, impellerMixer, mixerVessel2D,
propellerInCavitatingFluid tutorials all call ``createNonConformalCouples``
before the solver.

IMPORTANT: NCC is NOT a dynamicMeshDict feature.  It is a pre-processing
utility workflow executed via ``createNonConformalCouples`` with a separate
``createNonConformalCouplesDict`` in the system/ directory.

This model captures the GUI-side authoring of:
1. Patch pair definitions (owner / neighbour patches)
2. Couple names
3. Transform / rotation context (cyclic NCC)
4. The generated ``createNonConformalCouplesDict`` content

The model does NOT emit ``dynamicMeshDict`` entries.
"""
from __future__ import annotations

from dataclasses import dataclass, field as dataClassField
from enum import Enum
from typing import List

from foamflow.coredb.libdb import E, nsmap


class NccTransformType(Enum):
    """Transformation type for the coupled interface."""
    NONE           = 'none'           # Arbitrary / translational NCC
    ROTATIONAL     = 'rotational'     # Rotating machinery (impeller, propeller)
    CYCLIC         = 'cyclic'         # Cyclic / periodic interface


@dataclass
class NccPatchPair:
    """A single owner–neighbour patch pair forming one NCC interface.

    Attributes:
        coupleName:   The name of the created non-conformal couple.
        ownerPatch:   Patch name on the owner side (typically the rotating region).
        neighbourPatch: Patch name on the neighbour side (typically the stationary region).
        transformType: How the interface is connected geometrically.
        rotationAxis:  Axis vector string for rotational transform (e.g. "(0 0 1)").
        rotationCentre: Centre point string for rotational transform (e.g. "(0 0 0)").
    """

    coupleName: str        = ''
    ownerPatch: str        = ''
    neighbourPatch: str    = ''
    transformType: NccTransformType = NccTransformType.NONE
    rotationAxis: str      = '(0 0 1)'
    rotationCentre: str    = '(0 0 0)'

    @classmethod
    def fromElement(cls, e) -> 'NccPatchPair':
        if e is None:
            return NccPatchPair()
        t_text = e.findtext('transformType', default='none', namespaces=nsmap) or 'none'
        try:
            transform = NccTransformType(t_text)
        except ValueError:
            transform = NccTransformType.NONE
        return NccPatchPair(
            coupleName=e.findtext('coupleName', default='', namespaces=nsmap) or '',
            ownerPatch=e.findtext('ownerPatch', default='', namespaces=nsmap) or '',
            neighbourPatch=e.findtext('neighbourPatch', default='', namespaces=nsmap) or '',
            transformType=transform,
            rotationAxis=e.findtext('rotationAxis', default='(0 0 1)', namespaces=nsmap) or '(0 0 1)',
            rotationCentre=e.findtext('rotationCentre', default='(0 0 0)', namespaces=nsmap) or '(0 0 0)',
        )

    def toElement(self):
        return E('patchPair',
                 E('coupleName', self.coupleName),
                 E('ownerPatch', self.ownerPatch),
                 E('neighbourPatch', self.neighbourPatch),
                 E('transformType', self.transformType.value),
                 E('rotationAxis', self.rotationAxis),
                 E('rotationCentre', self.rotationCentre))

    def validate(self) -> List[str]:
        errors = []
        if not self.coupleName.strip():
            errors.append('NCC couple name must not be empty.')
        if not self.ownerPatch.strip():
            errors.append(f'NCC couple "{self.coupleName}": owner patch must not be empty.')
        if not self.neighbourPatch.strip():
            errors.append(f'NCC couple "{self.coupleName}": neighbour patch must not be empty.')
        if self.ownerPatch == self.neighbourPatch and self.ownerPatch:
            errors.append(
                f'NCC couple "{self.coupleName}": owner and neighbour patches must differ.'
            )
        return errors

    def asDict(self) -> dict:
        """Return the sub-dict for this pair in createNonConformalCouplesDict."""
        d: dict = {
            'owner':     self.ownerPatch,
            'neighbour': self.neighbourPatch,
        }
        if self.transformType != NccTransformType.NONE:
            d['transform'] = self.transformType.value
            if self.transformType == NccTransformType.ROTATIONAL:
                d['rotationAxis']   = self.rotationAxis
                d['rotationCentre'] = self.rotationCentre
        return d


@dataclass
class NccInterfaceWorkflow:
    """GUI model for the createNonConformalCouples utility workflow.

    Attributes:
        enabled:     Whether this NCC workflow is active.
        patchPairs:  Ordered list of owner-neighbour patch pair definitions.
    """

    enabled: bool     = False
    patchPairs: list  = dataClassField(default_factory=list)   # list[NccPatchPair]

    @property
    def couple_names(self) -> List[str]:
        return [p.coupleName for p in self.patchPairs if p.coupleName]

    @classmethod
    def fromElement(cls, e) -> 'NccInterfaceWorkflow':
        if e is None:
            return NccInterfaceWorkflow()
        pairs = []
        pairsEl = e.find('patchPairs', namespaces=nsmap)
        if pairsEl is not None:
            for pEl in pairsEl.findall('patchPair', namespaces=nsmap):
                pairs.append(NccPatchPair.fromElement(pEl))
        return NccInterfaceWorkflow(
            enabled=e.findtext('enabled', default='false', namespaces=nsmap) == 'true',
            patchPairs=pairs,
        )

    def toElement(self):
        pairsEl = E('patchPairs')
        for p in self.patchPairs:
            pairsEl.append(p.toElement())
        return E('nccWorkflow',
                 E('enabled', 'true' if self.enabled else 'false'),
                 pairsEl)

    def validate(self) -> List[str]:
        errors = []
        if not self.enabled:
            return errors
        if not self.patchPairs:
            errors.append('NCC workflow is enabled but has no patch pairs defined.')
            return errors
        seen_couples: set = set()
        for pair in self.patchPairs:
            errors.extend(pair.validate())
            name = pair.coupleName
            if name:
                if name in seen_couples:
                    errors.append(f'Duplicate NCC couple name "{name}".')
                seen_couples.add(name)
        return errors

    def generate_dict(self) -> dict:
        """Generate the ``createNonConformalCouplesDict`` content as a Python dict.

        This dict can be serialised by the case writer into
        ``system/createNonConformalCouplesDict``.
        """
        couples = {}
        for pair in self.patchPairs:
            if pair.coupleName:
                couples[pair.coupleName] = pair.asDict()
        return {'nonConformalCouples': couples}

    def generate_command_line(self, case_path: str = '.') -> str:
        """Return the shell command to run the NCC utility.

        This is informational / for the GUI command preview panel.
        """
        return f'createNonConformalCouples -case {case_path}'
