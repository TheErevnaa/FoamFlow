# -*- coding: utf-8 -*-
from __future__ import annotations

from dataclasses import dataclass
from foamflow.openfoam.backend import get_backend, OpenFoamBackend

@dataclass(frozen=True)
class BackendCapabilities:
    supports_codedFunctionObject: bool
    requires_utilityFunctionObjectsLib: bool

def get_capabilities() -> BackendCapabilities:
    backend = get_backend()
    if backend == OpenFoamBackend.OPENFOAM_V13:
        return BackendCapabilities(
            supports_codedFunctionObject=True,
            requires_utilityFunctionObjectsLib=True,
        )
    else:
        return BackendCapabilities(
            supports_codedFunctionObject=False,
            requires_utilityFunctionObjectsLib=False,
        )
