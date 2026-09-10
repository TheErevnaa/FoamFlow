# -*- coding: utf-8 -*-
"""
OpenFOAM v13 field naming conventions used by FOAMFlow adapters.

This module centralises OpenFOAM v13 field name constants so that fixed
OF v13 conventions are not scattered as magic strings across adapter files.

Porous non-LTE convention
─────────────────────────
In OpenFOAM v13, the porous solid-matrix temperature field is named
"T.solid".  The phase suffix "solid" is a fixed OF v13 convention taken
from the blockedChannel tutorial::

    tutorials/fluid/blockedChannel/0/T.solid   (foamRun + fluid module)

It is NOT a user-defined material phase name.  Do not derive it from the
phase / material DB; never let a user-supplied string control this suffix.

CompressibleVoF per-phase temperatures
───────────────────────────────────────
CompressibleVoF cases initialise a separate temperature field per phase
(e.g. "T.air", "T.water") rather than a single shared "T".  The phase
names come from the material DB; the base name "T" is fixed.
Evidence: tutorials/compressibleVoF/angledDuct/0/T.air + /0/T.water
"""

from __future__ import annotations

__all__ = [
    "POROUS_SOLID_PHASE_NAME",
    "POROUS_SOLID_T_FIELD",
    "phase_qualified_field_name",
]

# ---------------------------------------------------------------------------
# Porous non-local-thermal-equilibrium (non-LTE) conventions
# ---------------------------------------------------------------------------

POROUS_SOLID_PHASE_NAME: str = "solid"
"""
Phase suffix used by OpenFOAM v13 for the porous solid-matrix temperature
field.  The name "solid" is a fixed OpenFOAM convention.

Reference tutorial: tutorials/fluid/blockedChannel/0/T.solid
"""

POROUS_SOLID_T_FIELD: str = f"T.{POROUS_SOLID_PHASE_NAME}"
"""
Full OpenFOAM field name for the porous solid-matrix temperature: 'T.solid'.

Adapters that support porous non-LTE (fluid.py, single_phase_energy.py,
and CHT via FluidAdapter delegation) append this to required_initial_fields
when spec.solid_phase_temperature_enabled is True.
"""


# ---------------------------------------------------------------------------
# Generic helper
# ---------------------------------------------------------------------------

def phase_qualified_field_name(base_name: str, phase_name: str) -> str:
    """Return an OpenFOAM phase-qualified field name.

    Parameters
    ----------
    base_name:
        Root field name, e.g. ``"T"``, ``"U"``, ``"alpha"``.
    phase_name:
        Phase suffix, e.g. ``"solid"``, ``"water"``, ``"air"``.

    Returns
    -------
    str
        Combined field name, e.g. ``"T.solid"``, ``"U.water"``.

    Examples
    --------
    >>> phase_qualified_field_name("T", "solid")
    'T.solid'
    >>> phase_qualified_field_name("U", "water")
    'U.water'
    """
    return f"{base_name}.{phase_name}"
