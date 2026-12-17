# -*- coding: utf-8 -*-
"""Per-phase field boundary-condition overrides of one boundary: the
``phaseFieldBC`` elements the multiphaseEuler boundary writer reads
(view/setup/boundary_conditions/per_phase_field_bc_widget.py, and the YAML
editor of the Custom BC dialog).

The overrides are a plain dict ``{field: {'type': ..., 'value'?: ...,
**options}}``, one ``phaseFieldBC`` element per field whose text is the
entry as YAML. Saving rule (one ``plan``): the dict is authoritative; every
stored override is removed, then each entry is added in order (a field left
out is removed).

``refusal`` is the table's check: a ``distributionSizeGroup`` needs a
positive ``distribution.value`` (the diameter, m), a ``singleSizeGroup`` a
whole-number ``index``.
"""
from __future__ import annotations

import logging
from typing import Optional

from ..inputs import _steps
from . import applies

logger = logging.getLogger(__name__)
NS = 'https://foamflow.org'


def elements(db, bc_xpath: str) -> list:
    """The phaseFieldBC children of a boundary condition element."""
    out = []
    for parent in db.getElements(bc_xpath) or []:
        out.extend(c for c in parent if isinstance(c.tag, str) and c.tag.endswith('phaseFieldBC'))
    return out


def read(db, bc_xpath: str) -> dict:
    """{field: entry} as stored (an unreadable entry is left out)."""
    import yaml
    data = {}
    for el in elements(db, bc_xpath):
        try:
            data[el.get('field')] = yaml.safe_load(el.text or '') or {}
        except Exception:                                   # noqa: BLE001 - the table skips it too
            logger.debug('Ignoring malformed phase-field BC for %s', el.get('field'), exc_info=True)
    return data


def element_xml(field_name, entry) -> str:
    import yaml
    from xml.sax.saxutils import escape as _esc
    body = yaml.safe_dump(entry, sort_keys=False)
    return f'<phaseFieldBC xmlns="{NS}" field="{_esc(str(field_name))}">{_esc(body)}</phaseFieldBC>'


def plan(bc_xpath: str, overrides: dict, stored_fields: list) -> list:
    """Remove every stored override (``stored_fields``: the ``field``
    attribute of each stored element, in order), then add ``overrides``."""
    steps = [_steps.remove(f'{bc_xpath}/phaseFieldBC[@field="{f}"]') for f in stored_fields]
    steps += [_steps.add(bc_xpath, element_xml(f, entry)) for f, entry in overrides.items()]
    return steps


def stored_fields(db, bc_xpath: str) -> list:
    return [el.get('field') for el in elements(db, bc_xpath)]


def refusal(overrides: dict) -> Optional[tuple]:
    """``(field, 'distribution' | 'index')`` of the first entry the table refuses."""
    for field_name, entry in overrides.items():
        if entry.get('type') == 'distributionSizeGroup':
            d = (entry.get('distribution') or {}).get('value', '')
            try:
                ok = float(d) > 0
            except (TypeError, ValueError):
                ok = False
            if not ok:
                return field_name, 'distribution'
        elif entry.get('type') == 'singleSizeGroup':
            if not str(entry.get('index', '')).strip().isdigit():
                return field_name, 'index'
    return None


MESSAGES = {
    'distribution': '{0}: distributionSizeGroup needs diameter=<d> with a positive diameter in m.',
    'index': "{0}: singleSizeGroup needs index=<i>, the whole-number index of the phase's size group.",
}


def get(bcid) -> dict:
    from ..transaction import require_case
    db = require_case()
    ctx = applies.require(db, bcid, what='phase-field overrides')
    return {'bcid': int(ctx['bcid']), 'overrides': read(db, ctx['xpath'])}


def set_(bcid, overrides: dict) -> dict:
    from foamflow.coredb import coredb
    from ..errors import FieldError, ValidationFailed
    db = coredb.CoreDB()
    ctx = applies.require(db, bcid, what='phase-field overrides')
    errors = []
    for f, entry in overrides.items():
        if not isinstance(entry, dict):
            errors.append(FieldError(f'overrides.{f}', 'wrong_type', f'the entry for {f} is not an object'))
        elif not isinstance(entry.get('type'), str) or not entry['type']:
            errors.append(FieldError(f'overrides.{f}', 'missing', f'the entry for {f} needs a type'))
        elif not str(f).strip():
            errors.append(FieldError('overrides', 'empty', 'a field name is empty'))
    if errors:
        raise ValidationFailed(errors=errors)
    refused = refusal(overrides)
    if refused:
        raise ValidationFailed(errors=[FieldError(f'overrides.{refused[0]}', 'out_of_range',
                                                  MESSAGES[refused[1]].format(refused[0]))])
    steps = plan(ctx['xpath'], overrides, stored_fields(db, ctx['xpath']))
    _steps.apply_in_command(db, steps)
    return {'bcid': int(ctx['bcid']), 'fields': list(overrides)}


def operations() -> list:
    from ..operations import Operation, Param
    bcid = Param('bcid', 'integer', description=applies.BCID_DESCRIPTION)
    errors = ('validation_failed', 'not_found', 'no_case')
    return [
        Operation('boundary.phase_fields.get', 'boundary', get, (bcid,), result='object', errors=errors,
                  description='{bcid, overrides}: the per-phase field BC overrides of a boundary '
                              '({field: {type, value?, options...}})', source=__name__),
        Operation('boundary.phase_fields.set', 'boundary', set_,
                  (bcid, Param('overrides', 'object', description='{field: {type, value?, options...}}; '
                               'replaces every stored override (a field left out is removed)',
                               schema={'type': 'object', 'additionalProperties': {
                                   'type': 'object', 'required': ['type'],
                                   'properties': {'type': {'type': 'string'}}}})),
                  result='object', errors=errors + ('persistence_failed', 'busy'), writes=True, transaction='command', refused_while_solver_runs=True,
                  description='replace the per-phase field BC overrides of a boundary in one transaction',
                  source=__name__),
    ]


__all__ = ['elements', 'read', 'element_xml', 'plan', 'stored_fields', 'refusal', 'MESSAGES', 'operations']


def xpath_literal(text):
    """FF-0326: ``text`` as a quoted predicate literal the store's path
    language reads (ElementPath: no ``concat``), or None when the text holds
    both quote kinds (no literal can say it)."""
    text = str(text)
    if '"' not in text:
        return f'"{text}"'
    if "'" not in text:
        return f"'{text}'"
    return None


def _plan_any_name(bc_xpath: str, overrides: dict, stored_fields: list) -> list:
    """Remove every stored override (``stored_fields``: the ``field``
    attribute of each stored element, in order), then add ``overrides``.
    FF-0326: each name is quoted with ``xpath_literal``; when one holds both
    quote kinds the stored elements are removed by position, last first
    (installed here, at the tail, so no cited line moves)."""
    literals = [xpath_literal(f) for f in stored_fields]
    if None in literals:
        steps = [_steps.remove(f'{bc_xpath}/phaseFieldBC[{i}]') for i in range(len(stored_fields), 0, -1)]
    else:
        steps = [_steps.remove(f'{bc_xpath}/phaseFieldBC[@field={q}]') for q in literals]
    steps += [_steps.add(bc_xpath, element_xml(f, entry)) for f, entry in overrides.items()]
    return steps


_plan_any_name.__wrapped__ = plan
plan = _plan_any_name

def _element_xml_any_name(field_name, entry) -> str:
    """FF-0326: the field attribute escaped for a quoted attribute value too
    (``quoteattr``), so a name holding a quote can be stored and read back."""
    import yaml
    from xml.sax.saxutils import escape as _esc, quoteattr as _qa
    body = yaml.safe_dump(entry, sort_keys=False)
    return f'<phaseFieldBC xmlns="{NS}" field={_qa(str(field_name))}>{_esc(body)}</phaseFieldBC>'


_element_xml_any_name.__wrapped__ = element_xml
element_xml = _element_xml_any_name


# ---- NEW-L11-4 (AB1.C2-FIX L11; module tail, FF-H712) -------------------------------------------------------------
# A per-phase override whose type reads ph_rgh is refused where v13 has no ph_rgh, by the outlet's own rule
# (bc_admissibility.totalHydrostaticBlocker, the reason the Outlet Pressure Form 'Total hydrostatic' gets).
# v13: prghTotalHydrostaticPressure reads the patch field of ph_rgh (prghTotalHydrostaticPressureFvPatchScalarField.C:
# 47 name, 95-96 lookupPatchField); ph_rgh is stored only by hydrostaticInitialisation (hydrostaticInitialisation.C:
# 55-61), which only isothermalFluid.C:195 (and shockFluid) call. The other hydrostatic types read hRef
# (PrghPressureFvPatchScalarField.C:99, uniformDensityHydrostaticPressureFvPatchScalarField.C:112), which every
# buoyant module has (buoyancy.C:48-58, READ_IF_PRESENT with default 0; multiphaseEuler uses buoyancy,
# cellPressureCorrector.C:52), so they are not refused. One check for boundary.phase_fields.set and the Custom BC
# dialog (table and YAML editor).
HYDROSTATIC_PH_RGH_TYPES = ('prghTotalHydrostaticPressure',)


def hydrostatic_refusal(overrides) -> Optional[tuple]:
    """``(field, message)`` of the first override v13 cannot run for want of ph_rgh, else None."""
    from foamflow.openfoam.v13.bc_admissibility import totalHydrostaticBlocker
    for field_name, entry in (overrides or {}).items():
        if isinstance(entry, dict) and entry.get('type') in HYDROSTATIC_PH_RGH_TYPES:
            why = totalHydrostaticBlocker()
            if why:
                return field_name, (f'{field_name} is refused: {why} Choose another type for {field_name} '
                                    '(prghPressure or prghTotalPressure).')
    return None


_set_without_hydrostatic_check = set_


def _set_refusing_hydrostatic(bcid, overrides: dict) -> dict:
    from ..errors import FieldError, ValidationFailed
    refused = hydrostatic_refusal(overrides if isinstance(overrides, dict) else {})
    if refused:
        raise ValidationFailed(errors=[FieldError(f'overrides.{refused[0]}', 'not_applicable', refused[1])])
    return _set_without_hydrostatic_check(bcid, overrides)


_set_refusing_hydrostatic.__wrapped__ = _set_without_hydrostatic_check
set_ = _set_refusing_hydrostatic
__all__ = __all__ + ['hydrostatic_refusal', 'HYDROSTATIC_PH_RGH_TYPES']


# ---- FF-1119j (R11.17 lane v4, owner YES 2026-12-16; module tail, FF-H712) -----------------------------------------
# A raw multiphaseEuler override whose type reads U / phi / rho by name but names none of them falls back to the v13
# default name, which on multiphaseEuler is not the phase's field. Saved as typed (not refused); the save answers
# with a NOTE per override naming the missing keys and what v13 then reads.
# v13 (tag 20260212), the names each type reads (dict.lookupOrDefault<word>(key, key)):
#   totalPressure U, phi (totalPressureFvPatchScalarField.C:43-44, :79-82) + rho (dynamicPressureFvPatchScalarField.C:
#     121, read at :53-60 when p has pressure dimensions, as multiphaseEuler's p_rgh has);
#   prgh* = makePrghPatchScalarField(base) (prghPressureFvPatchScalarFields.C:37-49) + rho (PrghPressureFvPatchScalarField.C:
#     44, :89-93): prghTotalPressure / prghUniformTotalPressure U, phi, rho; prghEntrainmentPressure
#     phi, rho; uniformTotalPressure U, phi, rho (uniformTotalPressureFvPatchScalarField.C:43-45); entrainmentPressure
#     phi + rho (entrainmentPressureFvPatchScalarField.C:41-42); prghTotalHydrostaticPressure U, phi, rho (:44-46);
#   freestreamPressure U (freestreamPressureFvPatchScalarField.C:41); totalTemperature U, phi
#   (totalTemperatureFvPatchScalarField.C:42-43); inletOutlet phi (inletOutletFvPatchField.C:56); outletInlet phi
#   (outletInletFvPatchField.C:56); pressureInletOutletVelocity phi (pressureInletOutletVelocityFvPatchVectorField.C:43).
# multiphaseEuler registers U.<phase> only (MovingPhaseModel.C:129), no field U: a default U stops the run at the
# first update ("request for volVectorField U from objectRegistry region0 failed", test_171/173/181, r1115 t1 D-PRGH);
# phi is the mixture flux (phaseSystem.C:219-229); rho is the mixture density (cellPressureCorrector.C:49,
# facePressureCorrector.C:114). v13 tutorials name the phase (multiphaseEuler/LBend/0/p_rgh:30-34 U.gas, phi.gas,
# rho.gas; multiphaseEuler/bed/0/T.air:24-25 phi.air; every multiphaseEuler inletOutlet names phi). prghPressure is left
# out: it reads rho only, and the v13 multiphaseEuler tutorials keep the mixture rho there (bubbleColumn/0/p_rgh:29-31).
NAMED_FIELD_READS = {
    'totalPressure': ('U', 'phi', 'rho'),
    'uniformTotalPressure': ('U', 'phi', 'rho'),
    'prghTotalPressure': ('U', 'phi', 'rho'),
    'prghUniformTotalPressure': ('U', 'phi', 'rho'),
    'prghTotalHydrostaticPressure': ('U', 'phi', 'rho'),
    'entrainmentPressure': ('phi', 'rho'),
    'prghEntrainmentPressure': ('phi', 'rho'),
    'freestreamPressure': ('U',),
    'totalTemperature': ('U', 'phi'),
    'inletOutlet': ('phi',),
    'outletInlet': ('phi',),
    'pressureInletOutletVelocity': ('phi',),
}
NAMED_FIELD_FALLBACK = {
    'U': 'U, which multiphaseEuler does not register (only U.<phase>): the run stops at the first update of {field} '
         '("request for volVectorField U ... failed")',
    'phi': 'phi, the mixture flux, not the phase\'s phi.<phase>',
    'rho': 'rho, the mixture density, not the phase\'s rho.<phase>',
}


def _phase_of(field_name: str) -> str:
    """The phase a per-phase field names (T.air -> air), else '<phase>'."""
    base, _, phase = str(field_name).partition('.')
    return phase if base and phase else '<phase>'


def missing_name_notes(overrides) -> list:
    """One NOTE per override whose type reads U / phi / rho by name and names some of them not (multiphaseEuler:
    the caller checks the module). Each names the missing keys, the v13 default each falls back to and the keys
    that follow the phase."""
    notes = []
    for field_name, entry in (overrides or {}).items():
        if not isinstance(entry, dict):
            continue
        reads = NAMED_FIELD_READS.get(str(entry.get('type') or ''))
        if not reads:
            continue
        missing = [k for k in reads if not str(entry.get(k) or '').strip()]
        if not missing:
            continue
        phase = _phase_of(field_name)
        falls = '; '.join(f'{k} -> {NAMED_FIELD_FALLBACK[k].format(field=field_name)}' for k in missing)
        add = ', '.join(f'{k}: {k}.{phase}' for k in missing)
        notes.append(f'Note: {field_name} ({entry["type"]}) names no {", ".join(missing)}. v13 then reads its default '
                     f'{"names" if len(missing) > 1 else "name"}: {falls}. Saved as typed; to follow the phase, add '
                     f'{add}.')
    return notes


def notes_for(bcid, overrides) -> list:
    """``missing_name_notes`` where the boundary's region runs multiphaseEuler, else []."""
    try:
        from foamflow.coredb.boundary_db import BoundaryDB
        from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
        if not is_multiphase_euler(rname=BoundaryDB.getBoundaryRegion(bcid)):
            return []
    except Exception:                                   # noqa: BLE001 - a note never blocks a save
        logger.debug('phase-field note check skipped for %s', bcid, exc_info=True)
        return []
    return missing_name_notes(overrides)


_set_without_notes = set_


def _set_with_notes(bcid, overrides: dict) -> dict:
    out = _set_without_notes(bcid, overrides)
    return {**out, 'notes': notes_for(bcid, overrides if isinstance(overrides, dict) else {})}


_set_with_notes.__wrapped__ = _set_without_notes
set_ = _set_with_notes
__all__ = __all__ + ['missing_name_notes', 'notes_for', 'NAMED_FIELD_READS']
