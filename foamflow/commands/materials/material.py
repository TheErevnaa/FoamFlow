# -*- coding: utf-8 -*-
"""The Material dialog (S3-1): ``foamflow/view/setup/materials/material_dialog.py``
(a material card's Edit) with what it hosts.

Part a, the library actions (material_library_actions.py, property_fit_dialog.py):

* ``materials.material.apply_fit`` -- "Use in case" of the property fit
  dialog: a fit (form, coefficients, temperature range) written into the
  material, the specification switched when the case can hold it;
* ``materials.material.snapshot`` / ``materials.material.restore`` -- the
  material element as text, taken before the first fit of a dialog session and
  put back when the dialog is cancelled after a fit.
"""
from __future__ import annotations

from ..errors import FieldError, NotFound, ValidationFailed
from ..operations import Operation, Param
from .cards import FAMILY, REFUSED

DIALOG = 'foamflow.view.setup.materials.material_dialog.MaterialDialog'
ACTIONS = 'foamflow.view.setup.materials.material_library_actions.MaterialLibraryActions'
FIT_DIALOG = 'foamflow.view.setup.materials.property_fit_dialog.PropertyFitDialog'
NOT_ADMITTED = 'thermos_not_admitted'
PROPERTIES = ('rho', 'Cp', 'mu', 'kappa')
KINDS = ('nonmixture', 'specie')


def _refused(field, message, code='refused', cause=None, reason=REFUSED):
    from .vocabulary import refusal; return refusal(field, code, message, cause=cause, reason=reason)  # noqa: E702


def _target(mid) -> dict:
    """A material the Material dialog edits (a non-mixture or a specie)."""
    from foamflow.coredb.material_db import MaterialDB
    from ..transaction import require_case
    db = require_case()
    xpath = MaterialDB.getXPath(str(mid)) if isinstance(mid, str) and mid else None
    if xpath is None or not db.exists(xpath):
        raise NotFound(f'no material {mid}', field='mid')
    type_ = db.getValue(xpath + '/type')
    if type_ not in KINDS:
        raise ValidationFailed(errors=[FieldError('mid', 'not_a_choice', f'material {mid} is a {type_} (the Mixture '
                                                                          'dialog edits it)')])
    return {'mid': str(mid), 'xpath': xpath, 'type': type_, 'phase': db.getValue(xpath + '/phase')}


# ------------------------------------------------------------------ apply_fit
def _fit_result(form, coeffs, t_range):
    """The parts of a fitting.FitResult that the case writer reads."""
    import math
    from foamflow.base.material import fitting
    t = (math.nan, math.nan) if t_range is None else tuple(float(x) for x in t_range)
    return fitting.FitResult(form=form, coeffs=coeffs, T_range=t)


def _check_coeffs(form, coeffs):
    """The coefficient shape each written form needs."""
    keys = {'Boussinesq': ('rho0', 'T0', 'beta'), 'sutherland': ('As', 'Ts'),
            'janaf': ('Tlow', 'Tcommon', 'Thigh', 'lowCpCoeffs', 'highCpCoeffs')}.get(form)
    num = (int, float)

    def isnum(v):
        return isinstance(v, num) and not isinstance(v, bool)

    def isnums(v):
        return isinstance(v, (list, tuple)) and v and all(isnum(x) for x in v)

    if keys is None:
        ok = isnums(coeffs) and (form != 'const' or len(coeffs) >= 1)
        want = 'an array of numbers'
    else:
        ok = isinstance(coeffs, dict) and all(k in coeffs for k in keys) and all(
            isnums(coeffs[k]) if k.endswith('Coeffs') else isnum(coeffs[k]) for k in keys)
        want = f'an object {{{", ".join(keys)}}}'
    if not ok:
        raise ValidationFailed(errors=[FieldError('coeffs', 'wrong_type', f'{form}: {want}')])


def _admission(target, prop, spec, selections) -> str | None:
    """The fit dialog's ``admitted`` check: None when switching ``prop`` to
    ``spec`` keeps a thermo combination the case can hold, against the other
    specifications (``selections``, default the stored ones)."""
    from foamflow.base.material.database import materialsBase
    from foamflow.base.material.material import (
        DensitySpecification, MaterialType, Phase, SpecificHeatSpecification, TransportSpecification)
    from foamflow.coredb import coredb
    if target['type'] == 'specie':
        return None
    db = coredb.CoreDB()
    x = target['xpath']
    current = {'density': db.getValue(x + '/density/specification'),
               'specific_heat': db.getValue(x + '/specificHeat/specification'),
               'transport': db.getValue(x + '/transport/specification')}
    current.update({k: v for k, v in (selections or {}).items() if v is not None})
    try:
        density = DensitySpecification(current['density'])
        cp = SpecificHeatSpecification(current['specific_heat'])
        transport = TransportSpecification(current['transport'])
    except ValueError as exc:
        raise ValidationFailed(errors=[FieldError('selections', 'not_a_choice', str(exc))]) from None
    if prop == 'rho':
        density = spec
    elif prop == 'Cp':
        cp = spec
    else:
        transport = spec
    try:
        if materialsBase.validateThermos(MaterialType(target['type']), Phase(target['phase']), density, cp, transport):
            return None
    except Exception:                                   # noqa: BLE001 - as the window: the OK checks again
        return None
    return ('OpenFOAM v13 has no thermo for {0} + {1} + {2} here. Change the other models first, '
            'or pick another form.').format(density.value, cp.value, transport.value)


def apply_fit(mid, prop, form, coeffs, T_range=None, selections=None) -> dict:
    """``PropertyFitDialog.useInCase``: {leaves, specification, note}."""
    from foamflow.base.material import case_library
    from foamflow.base.material.material import Phase
    from foamflow.coredb import coredb, libdb
    target = _target(mid)
    if prop not in PROPERTIES:
        raise ValidationFailed(errors=[FieldError('prop', 'not_a_choice', f'one of {list(PROPERTIES)}')])
    forms = case_library.writableForms(prop)
    if form not in forms:
        raise ValidationFailed(errors=[FieldError('form', 'not_a_choice', f'one of {forms} for {prop}')])
    _check_coeffs(form, coeffs)
    if T_range is not None and not (isinstance(T_range, (list, tuple)) and len(T_range) == 2 and all(
            isinstance(t, (int, float)) and not isinstance(t, bool) for t in T_range)):
        raise ValidationFailed(errors=[FieldError('T_range', 'wrong_type', '[T low, T high]')])
    allowed = ('density', 'specific_heat', 'transport')
    if selections is not None:
        bad = [FieldError(f'selections.{k}', 'unknown_field', f'one of {list(allowed)}') for k in selections
               if k not in allowed]
        if bad:
            raise ValidationFailed(errors=bad)
    spec = case_library.specificationFor(prop, form)
    if (reason := _admission(target, prop, spec, selections)) is not None:
        raise ValidationFailed(reason, errors=[FieldError('form', 'not_a_choice', reason)], reason=NOT_ADMITTED)
    db = coredb.CoreDB()
    try:
        outcome = case_library.applyFit(db, target['xpath'], prop, _fit_result(form, coeffs, T_range),
                                        phase=Phase(target['phase']))
    except case_library.CaseLibraryError as exc:
        raise _refused('form', str(exc), cause=exc)
    except (libdb.ValueException, libdb.DocumentInvalid) as exc:
        raise _refused('coeffs', libdb.validationErrorToMessage(exc), cause=exc)
    return {'leaves': dict(outcome.leaves),
            'specification': None if outcome.specification is None else outcome.specification.value,
            'note': outcome.note}


# ------------------------------------------------------------------ snapshot / restore
def snapshot(mid) -> dict:
    """``MaterialLibraryActions._takeSnapshot``: the material element as text."""
    from lxml import etree
    from foamflow.coredb import coredb
    target = _target(mid)
    return {'mid': target['mid'], 'xml': etree.tostring(coredb.CoreDB().getElement(target['xpath']),
                                                        encoding='unicode', with_tail=False)}


def restore(mid, xml) -> dict:
    """``MaterialLibraryActions.restoreCase``: the material element becomes
    ``xml`` (a ``materials.material.snapshot`` of the same material)."""
    from lxml import etree
    from foamflow.coredb import coredb, libdb
    target = _target(mid)
    try:
        element = etree.fromstring(xml.encode('utf-8'))
    except (etree.XMLSyntaxError, ValueError) as exc:
        raise _refused('xml', f'not a material element: {exc}', code='invalid', cause=exc)
    tag = etree.QName(element).localname
    if tag != 'material' or element.get('mid') != target['mid']:
        raise _refused('xml', f'the snapshot is not material {target["mid"]} (got {tag} {element.get("mid")!r})',
                       code='not_a_choice')
    db = coredb.CoreDB()
    element.tail = db.getElement(target['xpath']).tail       # the document's layout around it stays
    try:
        db.replaceElement(target['xpath'], element)
    except (libdb.ValueException, libdb.DocumentInvalid) as exc:
        raise _refused('xml', libdb.validationErrorToMessage(exc), cause=exc)
    return {'mid': target['mid']}


# ------------------------------------------------------------------ operations
def operations() -> list:
    mid = Param('mid', 'string', description='the material id (mid) of a non-mixture material or a specie')
    write = dict(result='object', writes=True, transaction='command', refused_while_solver_runs=True)
    return [
        Operation('materials.material.apply_fit', FAMILY, apply_fit,
                  (mid, Param('prop', 'string', choices=PROPERTIES, description='rho, Cp, mu or kappa'),
                   Param('form', 'string', description='the fitted form (case_library.writableForms(prop)): const, '
                                                       'polynomial, rPolynomial, Boussinesq, janaf or sutherland'),
                   Param('coeffs', 'any', description='the fit coefficients as the fit answers them: an array '
                                                      '(const, polynomial, rPolynomial) or an object (Boussinesq '
                                                      '{rho0, T0, beta}, sutherland {As, Ts}, janaf {Tlow, Tcommon, '
                                                      'Thigh, lowCpCoeffs, highCpCoeffs})'),
                   Param('T_range', 'array', required=False, default=None, nullable=True,
                         description='[T low, T high] of the fit (a fresh Sutherland block takes Pr from the case '
                                     'at its middle)'),
                   Param('selections', 'object', required=False, default=None, nullable=True,
                         description='{density, specific_heat, transport} the admission check uses for the other '
                                     'properties (the window passes its unsaved choices); default the stored ones')),
                  errors=('validation_failed', 'not_found', 'persistence_failed', 'no_case'),
                  description='"Use in case" of the property fit dialog: the fit is written into the material and '
                              'its specification switched when the case can hold it (a polynomial transport waits '
                              'for both mu and kappa). A combination the case cannot hold is validation_failed '
                              'reason thermos_not_admitted with the message the window shows: {leaves {sub-xpath: '
                              'text}, specification (value or null when unchanged), note}',
                  source=FIT_DIALOG + '.useInCase', **write),
        Operation('materials.material.snapshot', FAMILY, snapshot, (mid,), result='object',
                  errors=('validation_failed', 'not_found', 'no_case'),
                  description='the material element as XML text, what the Material dialog keeps before its first '
                              '"Use in case": {mid, xml}', source=ACTIONS + '._takeSnapshot'),
        Operation('materials.material.restore', FAMILY, restore,
                  (mid, Param('xml', 'string', description='a materials.material.snapshot of this material')),
                  errors=('validation_failed', 'not_found', 'persistence_failed', 'no_case'),
                  description='Cancel of the Material dialog after a fit was used in the case: the material '
                              'element is put back as the snapshot holds it: {mid}',
                  source=ACTIONS + '.restoreCase', **write),
    ]
