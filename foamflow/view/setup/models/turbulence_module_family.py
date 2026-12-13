# -*- coding: utf-8 -*-
"""Which turbulence-registry family the active v13 solver MODULE links.

S1-4 (2026-11-18): the rule lives in foamflow/commands/models/turbulence_family.py
(models.turbulence.get reads it); the dialog and the tests keep this import path.
"""

from foamflow.commands.models.turbulence_family import (  # noqa: F401
    INCOMPRESSIBLE_TABLE_MODULES, PHASE_INCOMPRESSIBLE_TABLE_MODULES,
    _isDenseParticleFluid, _moduleSolverFamily_before_table, moduleSolverFamily)
