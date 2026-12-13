#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""NCC Workflow Validator.

Validates the NccInterfaceWorkflow model before ``createNonConformalCouples``
is called.  Checks patch pair completeness, name uniqueness, and — when a
boundary database is available — verifies that referenced patches exist.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Set


@dataclass
class NccValidationResult:
    errors: List[str]   = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


class NccWorkflowValidator:
    """Validate an :class:`~foamflow.base.dynamic_mesh.ncc_interface.NccInterfaceWorkflow`.

    Usage::

        from foamflow.services.dynamic_mesh.ncc_workflow_validator import NccWorkflowValidator
        result = NccWorkflowValidator().validate(workflow)
        if not result.ok:
            print(result.errors)
    """

    def validate(
        self,
        workflow,
        available_patches: Optional[Set[str]] = None,
    ) -> NccValidationResult:
        """Run all NCC validation checks.

        Args:
            workflow:          An :class:`NccInterfaceWorkflow` instance.
            available_patches: Set of patch names known to exist in the mesh.
                               When ``None``, patch-existence checks are skipped.
        """
        result = NccValidationResult()

        if not getattr(workflow, 'enabled', False):
            return result

        pairs = getattr(workflow, 'patchPairs', [])
        if not pairs:
            result.errors.append('NCC workflow is enabled but has no patch pairs.')
            return result

        # Structural checks (delegate to model)
        model_errors = workflow.validate()
        result.errors.extend(model_errors)
        if model_errors:
            return result   # don't go further if structurally broken

        # Patch-existence checks (optional)
        if available_patches is not None:
            for pair in pairs:
                for attr, label in (('ownerPatch', 'owner'), ('neighbourPatch', 'neighbour')):
                    pname = getattr(pair, attr, '')
                    if pname and pname not in available_patches:
                        result.errors.append(
                            f'NCC couple "{pair.coupleName}": {label} patch '
                            f'"{pname}" does not exist in the mesh boundary.'
                        )

        # Warn about pairs without a transform type when mesh is rotating
        for pair in pairs:
            from foamflow.base.dynamic_mesh.ncc_interface import NccTransformType
            if getattr(pair, 'transformType', None) == NccTransformType.NONE:
                result.warnings.append(
                    f'NCC couple "{pair.coupleName}": no transform type specified. '
                    'For rotating machinery, set transformType to "rotational".'
                )

        return result
