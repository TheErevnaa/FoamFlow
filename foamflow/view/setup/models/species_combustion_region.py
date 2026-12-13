"""Which region the Species & Combustion dialog works on, and when it may
re-point that region's material (AJ SC, P1-09).

The dialog used to take the FIRST region of the case and, on every OK, call
`RegionDB.updateMaterials(firstRegion, comboMixture, ...)`. In a conjugate
case whose first region is a solid, an untouched OK replaced the solid's
material with the gas mixture.

Rules kept here:
- the dialog works on an eligible FLUID region: a requested one when it is
  fluid, else the first fluid region holding a mixture, else the first fluid
  region; only a case with no fluid region falls back to the first region;
- a region assignment is written only when the user changed the workflow or
  the mixture in this dialog, the target region exists and is not solid, and
  the mixture differs from the region's current material.
"""
from foamflow.commands.models.species_combustion import (  # S1-2: the store rules are the command's
    assignment_allowed, resolve_region as resolveSpeciesRegion)

__all__ = ['resolveSpeciesRegion', 'regionChoice', 'regionAssignmentWanted']


def regionChoice(dialog):
    """What the user can change in the dialog that decides the region's
    material: the workflow and the mixture."""
    return (dialog._getActiveWorkflowType(), dialog._mixtureCombo.currentData())


def regionAssignmentWanted(dialog, mixture_mid) -> bool:
    """True only when OK should call RegionDB.updateMaterials: the store
    allows it (models.species_combustion `assignment_allowed`: the region
    exists, is not solid, and its material is not already the mixture) and the
    user changed the workflow or the mixture in this dialog."""
    if not assignment_allowed(getattr(dialog, '_rname', ''), mixture_mid):
        return False
    loaded = getattr(dialog, '_loadedRegionChoice', None)
    return loaded is None or regionChoice(dialog) != loaded
