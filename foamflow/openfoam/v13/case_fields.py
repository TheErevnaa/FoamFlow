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


class FieldListReadError(RuntimeError):
    """STB-09: the editable-field list could not be read (raised only with ``strict=True``).

    ``reason`` is a short, one-line cause for the user, not a traceback.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _shortReason(error) -> str:
    """One line, at most 200 characters, naming what failed and why."""
    cause = getattr(error, 'cause', None) or error
    region = getattr(error, 'region', '')
    where = f'region {region}' if region else 'the case'
    detail = ' '.join(f'{type(cause).__name__}: {cause}'.split())
    reason = f'the active fields of {where} could not be resolved ({detail})'
    return reason if len(reason) <= 200 else reason[:197] + '...'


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


def editable_fields(db=None, *, strict=False) -> list:
    """The standard fields the current case actually produces, in display order.

    Falls back to the full standard set if the case state can't be read.
    With ``strict=True`` a resolver fault of the active field set raises
    ``FieldListReadError`` instead of leaving those fields out (STB-09); every
    other result is the same as without it.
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

        fields += _active_multiphase_fields(strict=strict) + _user_scalar_fields(db)
        # De-duplicate, preserving order.
        return list(dict.fromkeys(fields))
    except FieldListReadError:
        raise
    except Exception:
        logger.debug('Could not derive case fields; using full standard set', exc_info=True)
        return ['U', 'p', 'T', 'k', 'epsilon', 'omega', 'nut', 'alphat', 'nuTilda']


# Fields of the active set that take a boundary condition but are not standard flow/turbulence fields: the
# phase fractions alpha.<phase> and the buoyancy-corrected pressures (GG-335, GG-377, LWB-127).
_ACTIVE_BC_BASES = frozenset({'alpha', 'p_rgh', 'ph_rgh'})


def _active_multiphase_fields(strict=False) -> list:
    """alpha.<phase>, p_rgh, ph_rgh as the adapter's active field set lists them (output-only fields excluded).

    A resolver fault returns [] (after a WARNING), or raises ``FieldListReadError`` when ``strict``.
    """
    from foamflow.openfoam.v13.active_field_resolver import ActiveFieldResolutionError, ActiveFieldResolver
    try:
        from foamflow.openfoam.v13.adapters import get_adapter
        from foamflow.openfoam.v13.case_spec import CaseSpec
        spec = CaseSpec.from_db()
        adapter = get_adapter(spec.physics_family)
        if not adapter:
            return []
        resolver = ActiveFieldResolver(adapter, spec)
        names = []
        for region in (spec.regions or ['']):
            # FA-RP1-5: multiphaseEuler phase files (U.air, T.air, alphat.air)
            # take their own Custom BC.
            names += [f.canonical_name for f in resolver.resolve_strict(region)
                      if not f.is_output_only
                      and (f.base_name in _ACTIVE_BC_BASES
                           or (f.base_name in ('U', 'T', 'alphat')
                               and '.' in f.canonical_name))]
        return list(dict.fromkeys(names))
    except ActiveFieldResolutionError as e:
        # STB-09: a resolver fault, not a case without multiphase fields.
        logger.warning('Could not resolve the active fields; alpha/p_rgh overrides are not offered',
                       exc_info=True)
        if strict:
            raise FieldListReadError(_shortReason(e)) from e
        return []
    except Exception:
        logger.debug('Could not read the active field set for the editable fields', exc_info=True)
        return []


def _user_scalar_fields(db) -> list:
    """User-defined scalars (W4 fx4 P-A5B-6): fields the case writes, in scalarID order."""
    try:
        from foamflow.coredb.coredb_reader import CoreDBReader
        reader = db if db is not None else CoreDBReader()
        from foamflow.openfoam.system.scalar_transport import written_scalars  # FA-RP4-1
        return [name for _sid, name in sorted(written_scalars(reader)) if name]
    except Exception:
        logger.debug('Could not read user-defined scalars for the editable fields', exc_info=True)
        return []
