#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Which standard solver fields a case actually has (WS-H8).

The custom-BC editor must only offer fields the case really produces — a custom
dictionary for a field the solver never writes (``T`` with energy off, ``nuTilda``
outside Spalart-Allmaras, ``omega`` under k-epsilon, …) silently does nothing.

The OpenFOAM-v13 field manifest (``field_manifest.py``) enumerates only
*specialised* fields per physics module, not the core flow/turbulence fields, so
the editable set is derived here from the turbulence model + energy state — the
same conditions the per-field writers self-gate on. Conservative for the common
RANS models (exact) and resolved by sub-model for DES/LES.
"""

import logging

from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB, TurbulenceModel

logger = logging.getLogger(__name__)

# Always present for the pressure-based fluid solvers.
_BASE_FIELDS = ['U', 'p']

# Fields whose presence/absence editable_fields() resolves authoritatively from
# the turbulence model + energy state. Only these may be used to *disable* a
# preset on a missing-required-field basis (others — multiphase alpha.*, scalars,
# gammaInt, … — are not gated, to avoid wrongly hiding valid presets).
GATEABLE_FIELDS = frozenset({'k', 'epsilon', 'omega', 'nuTilda', 'nut', 'T', 'alphat'})


def _turbulence_fields(db):
    """Return (fields, is_turbulent) for the active turbulence model."""
    model = TurbulenceModelsDB.getModel(db)

    if model in (TurbulenceModel.INVISCID, TurbulenceModel.LAMINAR):
        return [], False
    if model == TurbulenceModel.SPALART_ALLMARAS:
        return ['nuTilda', 'nut'], True
    if model == TurbulenceModel.K_EPSILON:
        return ['k', 'epsilon', 'nut'], True
    if model in (TurbulenceModel.K_OMEGA, TurbulenceModel.TRANSITION_SST):
        return ['k', 'omega', 'nut'], True
    if model == TurbulenceModel.DES:
        rans = TurbulenceModelsDB.getDESRansModel(db)
        if getattr(rans, 'value', '') == 'spalartAllmaras':
            return ['nuTilda', 'nut'], True
        return ['k', 'omega', 'nut'], True   # kOmegaSST-based DES
    if model == TurbulenceModel.LES:
        sgs = TurbulenceModelsDB.getLESSubgridScaleModel(db)
        if getattr(sgs, 'value', '') in ('kEqn', 'dynamicKEqn'):
            return ['k', 'nut'], True
        return ['nut'], True                 # algebraic SGS (Smagorinsky/WALE)
    # Unknown/new model — don't hide turbulence fields.
    return ['k', 'epsilon', 'omega', 'nuTilda', 'nut'], True


def editable_fields(db=None) -> list:
    """The standard fields the current case actually produces, in display order.

    Falls back to the full standard set if the case state can't be read.
    """
    try:
        fields = list(_BASE_FIELDS)
        energy = ModelsDB.isEnergyModelOn(db)
        if energy:
            fields.append('T')

        turb_fields, turbulent = _turbulence_fields(db)
        fields += turb_fields
        if energy and turbulent:
            fields.append('alphat')   # thermal wall-function field

        # De-duplicate, preserving order.
        return list(dict.fromkeys(fields))
    except Exception:
        logger.debug('Could not derive case fields; using full standard set', exc_info=True)
        return ['U', 'p', 'T', 'k', 'epsilon', 'omega', 'nut', 'alphat', 'nuTilda']
