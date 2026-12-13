# -*- coding: utf-8 -*-
"""Case material <-> user library, and fit results -> case (06_INTEGRATION_PLAN sections 4 and 5).

No Qt. CoreDB is read through the ``db`` passed in; every write function here expects the
caller to hold the transaction (``with coredb.CoreDB() as db:``).

Section 4 ("Save to my library"):
    spec = specFromCase(db, mid, note='...', extra_models=..., data_points=...)
    catalog.user_library().save_new(spec, entry_id=...)

Section 5 ("Fit..." -> "Use in case"):
    forms = writableForms('mu', available_specs)        # only forms the writer can write
    applyFit(db, xpath, 'mu', result)                   # inside `with coredb.CoreDB() as db`
    key, model = libraryModelFromFit('mu', 'gas', result)   # the same fit as a user-library model

Which forms are writable is decided by what CoreDB stores and the case writer emits
(thermophysical_properties._mixtureEquationOfState / _mixtureThermo / _mixtureTransport):

| property | form        | CoreDB specification | leaves written                               |
|----------|-------------|----------------------|----------------------------------------------|
| rho      | const       | constant             | density/constant                             |
| rho      | polynomial  | polynomial           | density/polynomial (icoPolynomial rhoCoeffs<8>) |
| rho      | rPolynomial | rPolynomial          | density/rPolynomial/C (5)                    |
| rho      | Boussinesq  | boussinesq           | density/boussinesq/{rho0,T0,beta}            |
| Cp       | const       | constant             | specificHeat/constant                        |
| Cp       | polynomial  | polynomial           | specificHeat/polynomial (CpCoeffs<8>)        |
| Cp       | janaf       | janaf                | specificHeat/janaf/*                         |
| mu       | const       | constant             | transport/viscosity                          |
| mu       | polynomial  | polynomial           | transport/polynomial/viscosity (muCoeffs<8>) |
| mu       | sutherland  | sutherland           | transport/sutherland/{coefficient,temperature} |
| kappa    | const       | constant             | transport/thermalConductivity                |
| kappa    | polynomial  | polynomial           | transport/polynomial/thermalConductivity     |

Fluid transport ``polynomial`` needs both muCoeffs and kappaCoeffs: the specification is
switched only once both coefficient sets are non-zero (otherwise v13 would get a zero mu or
kappa); ``applyFit`` reports that in its return value.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from foamflow.base.material.material import (
    DensitySpecification, Phase, SpecificHeatSpecification, TransportSpecification)
from foamflow.base.material.library.entry import DataPoints, Table1D, Table2D
from foamflow.base.material.library.user_library import UserMaterialSpec

NS = 'https://foamflow.org'

PROPERTIES = ('rho', 'Cp', 'mu', 'kappa')

PROPERTY_LABELS = {
    'rho': ('Density', 'kg/m³'),
    'Cp': ('Specific heat Cp', 'J/(kg·K)'),
    'mu': ('Dynamic viscosity', 'Pa·s'),
    'kappa': ('Thermal conductivity', 'W/(m·K)'),
}

#: property -> field name in a library entry's isobar dict (MaterialEntry.isobar)
ISOBAR_FIELD = {'rho': 'rho', 'Cp': 'cp', 'mu': 'mu', 'kappa': 'kappa'}

#: property -> tabulated (p, T) table key in the case (foamflow.base.material.tabulated)
TABLE_FIELD = {'rho': 'rho', 'Cp': 'Cp', 'mu': 'mu', 'kappa': 'kappa'}

#: property -> {fit form: CoreDB specification}, in display order
WRITE_FORMS = {
    'rho': {'polynomial': DensitySpecification.POLYNOMIAL,
            'rPolynomial': DensitySpecification.R_POLYNOMIAL,
            'Boussinesq': DensitySpecification.BOUSSINESQ,
            'const': DensitySpecification.CONSTANT},
    'Cp': {'polynomial': SpecificHeatSpecification.POLYNOMIAL,
           'janaf': SpecificHeatSpecification.JANAF,
           'const': SpecificHeatSpecification.CONSTANT},
    'mu': {'polynomial': TransportSpecification.POLYNOMIAL,
           'sutherland': TransportSpecification.SUTHERLAND,
           'const': TransportSpecification.CONSTANT},
    'kappa': {'polynomial': TransportSpecification.POLYNOMIAL,
              'const': TransportSpecification.CONSTANT},
}

#: property -> the CoreDB specification sub-tree it belongs to
SPEC_PATH = {'rho': '/density/specification', 'Cp': '/specificHeat/specification',
             'mu': '/transport/specification', 'kappa': '/transport/specification'}


class CaseLibraryError(ValueError):
    """A user-facing refusal (bad fit for the case, missing input)."""


def writableForms(prop: str, available_specs=None) -> list[str]:
    """Fit forms valid for ``prop`` (fitting.PROPERTY_FORMS) that the case writer can write,
    restricted to ``available_specs`` (the specifications the material dialog offers) when given."""
    from foamflow.base.material import fitting
    if prop not in WRITE_FORMS:
        return []
    valid = set(fitting.PROPERTY_FORMS.get(prop, ()))
    out = []
    for form, spec in WRITE_FORMS[prop].items():
        if form not in valid:
            continue
        if available_specs is not None and spec not in set(available_specs):
            continue
        out.append(form)
    return out


def specificationFor(prop: str, form: str):
    try:
        return WRITE_FORMS[prop][form]
    except KeyError:
        raise CaseLibraryError(f'{form} cannot be written for {prop}') from None


def num(v) -> str:
    """A coefficient as written to CoreDB (9 significant digits, what the fit was checked with)."""
    return f'{float(v):.9g}'


def numList(values) -> str:
    return ' '.join(num(v) for v in values)


def caseLeaves(prop: str, result, *, phase: Phase | None = None) -> dict[str, str]:
    """{material sub-xpath: text} that ``result`` (a fitting.FitResult) writes for ``prop``."""
    form, c = result.form, result.coeffs
    specificationFor(prop, form)
    if form == 'const':
        target = {'rho': '/density/constant', 'Cp': '/specificHeat/constant',
                  'mu': '/transport/viscosity', 'kappa': '/transport/thermalConductivity'}[prop]
        return {target: num(c[0])}
    if form == 'polynomial':
        coeffs = list(c) + [0.0] * (8 - len(c))
        target = {'rho': '/density/polynomial', 'Cp': '/specificHeat/polynomial',
                  'mu': '/transport/polynomial/viscosity',
                  'kappa': '/transport/polynomial/thermalConductivity'}[prop]
        return {target: numList(coeffs[:8])}
    if form == 'rPolynomial':
        return {'/density/rPolynomial/C': numList(c)}
    if form == 'Boussinesq':
        return {'/density/boussinesq/rho0': num(c['rho0']), '/density/boussinesq/T0': num(c['T0']),
                '/density/boussinesq/beta': num(c['beta'])}
    if form == 'janaf':
        return {'/specificHeat/janaf/lowTemperature': num(c['Tlow']),
                '/specificHeat/janaf/commonTemperature': num(c['Tcommon']),
                '/specificHeat/janaf/highTemperature': num(c['Thigh']),
                '/specificHeat/janaf/lowCoefficients': numList(c['lowCpCoeffs']),
                '/specificHeat/janaf/highCoefficients': numList(c['highCpCoeffs'])}
    if form == 'sutherland':
        return {'/transport/sutherland/coefficient': num(c['As']),
                '/transport/sutherland/temperature': num(c['Ts'])}
    raise CaseLibraryError(f'{form} cannot be written for {prop}')


# Optional sub-trees the schema leaves out until first used: created with valid seed values.
_OPTIONAL_SUBTREES = {
    '/density/rPolynomial': ('/density', '<rPolynomial xmlns="{ns}"><C>0 0 0 0 0</C></rPolynomial>'),
    '/density/boussinesq': ('/density', '<boussinesq xmlns="{ns}"><rho0>1</rho0><T0>300</T0>'
                                        '<beta>0</beta></boussinesq>'),
    '/transport/sutherland': ('/transport', '<sutherland xmlns="{ns}"><coefficient>0</coefficient>'
                                            '<temperature>0</temperature><prandtlNumber>0</prandtlNumber>'
                                            '</sutherland>'),
}


def _ensure(db, xpath: str, sub: str):
    for root, (parent, text) in _OPTIONAL_SUBTREES.items():
        if sub.startswith(root + '/') and not db.exists(xpath + root):
            db.addElementFromString(xpath + parent, text.format(ns=NS))


def _isZeroList(text) -> bool:
    try:
        values = [float(t) for t in str(text or '').split()]
    except ValueError:
        return False
    return not any(values)


@dataclass
class ApplyOutcome:
    leaves: dict = field(default_factory=dict)       # sub-xpath -> text written
    specification: object = None                     # the specification now stored, or None if unchanged
    note: str | None = None                          # a user-facing remark (spec not switched, why)


def applyFit(db, xpath: str, prop: str, result, *, phase: Phase | None = None,
             setSpecification: bool = True, Pr: float | None = None) -> ApplyOutcome:
    """Write ``result`` into the material at ``xpath`` (caller holds ``with coredb.CoreDB()``).

    ``Pr`` is the Prandtl number a Sutherland transport needs (v13 reads ``Pr`` beside ``As`` and ``Ts``).
    Without it, a Sutherland block created here takes Pr = Cp mu / kappa from the case's own constants at
    the middle of the fitted range; if those are not usable the block stays at 0 and the writer refuses
    it with a message (no silent 0.7)."""
    leaves = caseLeaves(prop, result, phase=phase)
    fresh = result.form == 'sutherland' and not db.exists(xpath + '/transport/sutherland')
    for sub, text in leaves.items():
        _ensure(db, xpath, sub)
        db.setValue(xpath + sub, text)
    out = ApplyOutcome(leaves=leaves)
    if result.form == 'sutherland':
        if Pr is None and fresh:
            Pr = _sutherlandPrFromCase(db, xpath, result)
        if Pr is not None:
            db.setValue(xpath + '/transport/sutherland/prandtlNumber', num(Pr))
            leaves['/transport/sutherland/prandtlNumber'] = num(Pr)
        elif fresh:
            out.note = ('The Sutherland coefficients are stored, but the Prandtl number is not known: set it '
                        'in the Materials dialog (Pr = Cp mu / kappa) before running.')
    if not setSpecification:
        return out
    spec = specificationFor(prop, result.form)
    if (spec == TransportSpecification.POLYNOMIAL and phase != Phase.SOLID):
        other = '/transport/polynomial/thermalConductivity' if prop == 'mu' else '/transport/polynomial/viscosity'
        if _isZeroList(db.getValue(xpath + other)):
            out.note = ('The coefficients are stored, but the transport stays as it is: a polynomial '
                        'transport also needs {0} coefficients. Fit {0} with polynomial too.'
                        ).format('kappa' if prop == 'mu' else 'mu')
            return out
    db.setValue(xpath + SPEC_PATH[prop], spec.value)
    out.specification = spec
    return out


def _sutherlandPrFromCase(db, xpath: str, result):
    """Pr = Cp mu / kappa from the case's constant Cp and kappa and the fitted mu at mid-range, or None."""
    try:
        c = result.coeffs
        T = 0.5 * (float(result.T_range[0]) + float(result.T_range[1]))
        mu = float(c['As']) * T ** 0.5 / (1.0 + float(c['Ts']) / T)
        cp = float(db.getValue(xpath + '/specificHeat/constant'))
        kappa = float(db.getValue(xpath + '/transport/thermalConductivity'))
        pr = cp * mu / kappa
    except (KeyError, TypeError, ValueError, ZeroDivisionError, LookupError):
        return None
    return pr if 0.0 < pr < 1e4 else None


def libraryModelFromFit(prop: str, phase: str, result, *, source: str | None = None) -> tuple[str, dict]:
    """(model key, model dict) of a fit, for a UserMaterialSpec. Solids use the solid forms."""
    form, c = result.form, result.coeffs
    solid = phase == 'solid'
    meta = {'T_range': [float(result.T_range[0]), float(result.T_range[1])],
            'max_rel_err': float(result.max_rel_err), 'rms_rel_err': float(result.rms_rel_err),
            'meets_tolerance': bool(result.meets_tolerance), 'origin': 'user fit',
            'fit': {'form': form, 'tolerance': float(result.tolerance), 'property': prop,
                    **({'source': str(source)} if source else {})}}
    if result.order is not None:
        meta['order'] = int(result.order)
    pre = '' if solid else f'{phase}.'
    if prop == 'rho':
        if form == 'const':
            return f'{pre}rhoConst', {**meta, 'rho': float(c[0])}
        if form == 'polynomial':
            return f'{pre}icoPolynomial', {**meta, 'rhoCoeffs': [float(x) for x in c]}
        if form == 'rPolynomial':
            return f'{pre}rPolynomial', {**meta, 'C': [float(x) for x in c]}
        if form == 'Boussinesq':
            return f'{pre}Boussinesq', {**meta, 'rho0': float(c['rho0']), 'T0': float(c['T0']),
                                        'beta': float(c['beta'])}
    if prop == 'Cp':
        if form == 'const':
            return ('eConst', {**meta, 'Cv': float(c[0])}) if solid else (f'{pre}hConst', {**meta, 'Cp': float(c[0])})
        if form == 'polynomial':
            coeffs = [float(x) for x in c]
            return ('ePolynomial', {**meta, 'CvCoeffs': coeffs}) if solid else (f'{pre}hPolynomial', {**meta, 'CpCoeffs': coeffs})
        if form == 'janaf':
            return f'{pre}janaf', {**meta, 'Tlow': float(c['Tlow']), 'Thigh': float(c['Thigh']),
                                   'Tcommon': float(c['Tcommon']),
                                   'lowCpCoeffs': [float(x) for x in c['lowCpCoeffs']],
                                   'highCpCoeffs': [float(x) for x in c['highCpCoeffs']]}
    if prop == 'mu' and not solid:
        if form == 'const':
            return f'{pre}const', {**meta, 'mu': float(c[0])}
        if form == 'polynomial':
            return f'{pre}polynomial', {**meta, 'muCoeffs': [float(x) for x in c]}
        if form == 'sutherland':
            return f'{pre}sutherland', {**meta, 'As': float(c['As']), 'Ts': float(c['Ts'])}
    if prop == 'kappa':
        if form == 'const':
            return ('constIsoSolid', {**meta, 'kappa': float(c[0])}) if solid else (f'{pre}const', {**meta, 'kappa': float(c[0])})
        if form == 'polynomial':
            coeffs = [float(x) for x in c]
            return ('polynomialSolid', {**meta, 'kappaCoeffs': coeffs}) if solid else (f'{pre}polynomial', {**meta, 'kappaCoeffs': coeffs})
    raise CaseLibraryError(f'{form} of {prop} cannot be saved for a {phase} material')


def mergeModel(models: dict, key: str, model: dict) -> None:
    """Merge a fit model into ``models``; fluid ``const`` / ``polynomial`` transport hold mu and
    kappa together, so a fit of one keeps the other one's keyword."""
    old = models.get(key)
    if old and key.split('.')[-1] in ('const', 'polynomial'):
        merged = dict(old)
        merged.update(model)
        models[key] = merged
    else:
        models[key] = model


# ------------------------------------------------------------------------------- libraryOrigin

def readLibraryOrigin(db, xpath: str) -> dict | None:
    """The material's ``libraryOrigin`` as {tag: text} (attributes included), or None.

    The element is added by the "Add to case" work (06 section 3); until it exists in the schema
    this returns None. Read tolerantly: ``id`` (or ``libraryId``), ``source``, ``version``, ...
    """
    if not db.exists(xpath + '/libraryOrigin'):
        return None
    try:
        element = db.getElement(xpath + '/libraryOrigin')
    except LookupError:
        return None
    out = {k: v for k, v in element.attrib.items()}
    for child in element:
        tag = child.tag.split('}', 1)[-1] if isinstance(child.tag, str) else None
        if tag and len(child) == 0 and child.text is not None:
            out.setdefault(tag, child.text.strip())
    if 'id' not in out and 'libraryId' in out:
        out['id'] = out['libraryId']
    return out


def originEntry(catalog, origin: dict | None):
    """The catalog entry a libraryOrigin names, or None."""
    if not origin or not origin.get('id') or catalog is None:
        return None
    source = origin.get('source')
    try:
        item = catalog.get(origin['id'], source=source) if source in ('shipped', 'user', 'classic') \
            else catalog.get(origin['id'])
        return catalog.load_entry(item) if item is not None else None
    except Exception:       # a stale origin must not break the dialog
        return None


# ------------------------------------------------------------------------------- case -> spec

def _f(text):
    try:
        v = float(str(text).strip())
    except (TypeError, ValueError):
        return None
    return v if np.isfinite(v) else None


def _floats(text, n=None):
    try:
        values = [float(t) for t in str(text or '').split()]
    except ValueError:
        return None
    if n is not None:
        values = (values + [0.0] * n)[:n]
    return values if values and all(np.isfinite(values)) else None


def specFromCase(db, mid: str, *, name: str | None = None, note: str | None = None,
                 catalog=None, extra_models: dict | None = None, data_points=None,
                 references: dict | None = None, bib: dict | None = None) -> UserMaterialSpec:
    """A UserMaterialSpec holding the case material ``mid``: constants, the models of its stored
    specifications, enabled (p, T) tables, liquid Function1s, plus ``extra_models`` (fits) and
    ``data_points``. References and bib come from the libraryOrigin entry, if any, plus the given
    ones."""
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.base.material import tabulated

    xpath = MaterialDB.getXPath(mid)

    def get(sub, default=''):
        try:
            return db.getValue(xpath + sub) if db.exists(xpath + sub) else default
        except LookupError:
            return default

    phase = Phase(get('/phase', 'gas'))
    ph = phase.value
    solid = phase == Phase.SOLID
    pre = '' if solid else f'{ph}.'
    case_name = MaterialDB.getName(mid)

    constants = {}
    for key, sub in (('molWeight', '/molecularWeight'), ('Tc', '/criticalTemperature'),
                     ('pc', '/criticalPressure'), ('omega', '/acentricFactor'),
                     ('Ttriple', '/tripleTemperature'), ('ptriple', '/triplePressure'),
                     ('Tb', '/normalBoilingTemperature'),
                     ('classicCriticalSpecificVolume', '/criticalSpecificVolume'),
                     ('emissivity', '/emissivity')):   # FA-A30-3: a solid's emissivity travels with it
        v = _f(get(sub))
        if v:          # 0 is the schema's "not set"
            constants[key] = v
    hf = _f(get('/standardStateEnthalpy')) or 0.0
    tref = _f(get('/referenceTemperature')) or 298.15

    models: dict = {}
    cautions: list = []
    dps = list(data_points or [])
    meta = {'origin': 'FoamFlow case'}
    internal = get('/thermoType/energy') in ('sensibleInternalEnergy', 'internalEnergy')

    # density
    dspec = get('/density/specification', 'constant') or 'constant'
    if dspec == 'constant':
        rho = _f(get('/density/constant'))
        if rho is not None:
            models[f'{pre}rhoConst'] = {**meta, 'rho': rho}
            if solid:
                constants['rho'] = rho
    elif dspec == 'polynomial':
        c = _floats(get('/density/polynomial'), 8)
        if c:
            models[f'{pre}icoPolynomial'] = {**meta, 'rhoCoeffs': c}
    elif dspec == 'rPolynomial':
        c = _floats(get('/density/rPolynomial/C'), 5)
        if c:
            models[f'{pre}rPolynomial'] = {**meta, 'C': c}
    elif dspec == 'boussinesq':
        vals = {k: _f(get(f'/density/boussinesq/{k}')) for k in ('rho0', 'T0', 'beta')}
        if None not in vals.values():
            models[f'{pre}Boussinesq'] = {**meta, **vals}
    elif dspec == 'perfectFluid':
        rho0, T, beta = (_f(get(f'/density/perfectFluid/{k}')) for k in ('rho0', 'T', 'beta'))
        if rho0 and T and beta:
            models[f'{pre}perfectFluid'] = {**meta, 'rho0': rho0, 'R': 1.0 / (rho0 * T * beta)}
    elif dspec in ('perfectGas', 'incompressiblePerfectGas'):
        models[f'{pre}{dspec}'] = dict(meta)
    elif dspec == 'PengRobinsonGas':
        pr = {'Tc': constants.get('Tc'), 'Vc': constants.get('classicCriticalSpecificVolume'),
              'Pc': constants.get('pc'), 'omega': _f(get('/acentricFactor'))}
        models[f'{pre}PengRobinsonGas'] = {**meta, **{k: v for k, v in pr.items() if v is not None}}

    # specific heat
    cspec = get('/specificHeat/specification', 'constant') or 'constant'
    if cspec == 'constant':
        cp = _f(get('/specificHeat/constant'))
        if cp is not None:
            if solid:
                models['eConst'] = {**meta, 'Cv': cp, 'hf': hf}
                constants['cp'] = cp
            elif internal:
                models[f'{pre}eConst'] = {**meta, 'Cv': cp, 'hf': hf, 'Tref': tref}
            else:
                models[f'{pre}hConst'] = {**meta, 'Cp': cp, 'hf': hf, 'Tref': tref}
    elif cspec == 'polynomial':
        c = _floats(get('/specificHeat/polynomial'), 8)
        if c:
            if solid or internal:
                models[f'{pre}ePolynomial'] = {**meta, 'CvCoeffs': c, 'hf': hf}
            else:
                models[f'{pre}hPolynomial'] = {**meta, 'CpCoeffs': c, 'hf': hf}
    elif cspec == 'janaf':
        lo = _floats(get('/specificHeat/janaf/lowCoefficients'), 7)
        hi = _floats(get('/specificHeat/janaf/highCoefficients'), 7)
        T3 = [_f(get(f'/specificHeat/janaf/{k}Temperature')) for k in ('low', 'high', 'common')]
        if lo and hi and None not in T3 and any(lo):
            models[f'{pre}janaf'] = {**meta, 'Tlow': T3[0], 'Thigh': T3[1], 'Tcommon': T3[2],
                                     'lowCpCoeffs': lo, 'highCpCoeffs': hi}

    # transport
    tspec = get('/transport/specification', 'constant') or 'constant'
    kappa = _f(get('/transport/thermalConductivity'))
    if tspec == 'constant':
        if solid:
            if kappa is not None:
                models['constIsoSolid'] = {**meta, 'kappa': kappa}
                constants['kappa'] = kappa
        else:
            mu = _f(get('/transport/viscosity'))
            m = {**meta}
            if mu is not None:
                m['mu'] = mu
            if kappa is not None:
                m['kappa'] = kappa
            pr = _f(get('/transport/prandtlNumber'))
            if pr:
                m['Pr'] = pr
            if 'mu' in m:
                models[f'{pre}const'] = m
    elif tspec == 'polynomial':
        mu_c = _floats(get('/transport/polynomial/viscosity'), 8)
        k_c = _floats(get('/transport/polynomial/thermalConductivity'), 8)
        if solid:
            if k_c:
                models['polynomialSolid'] = {**meta, 'kappaCoeffs': k_c}
        elif mu_c or k_c:
            m = {**meta}
            if mu_c:
                m['muCoeffs'] = mu_c
            if k_c:
                m['kappaCoeffs'] = k_c
            models[f'{pre}polynomial'] = m
    elif tspec == 'sutherland':
        As, Ts = _f(get('/transport/sutherland/coefficient')), _f(get('/transport/sutherland/temperature'))
        if As and Ts:
            models[f'{pre}sutherland'] = {**meta, 'As': As, 'Ts': Ts,
                                          'notes': f"Pr = {get('/transport/sutherland/prandtlNumber', '0.7')}"}
    else:
        cautions.append(f'the case uses {tspec} (non-Newtonian) viscosity, which a library entry does not hold')

    # (p, T) tables
    try:
        tab = tabulated.load(db, xpath)
    except Exception as exc:
        tab = None
        cautions.append(f'the (p, T) tables of this material could not be read and are not saved: {exc}')   # FA-A64-8
    if tab is not None and tab.enabled and tab.problem() and not solid:   # FA-A64-8: a refused table is reported
        cautions.append(f'the enabled (p, T) tables are incomplete and are not saved: {tab.problem()}')
    if tab is not None and tab.enabled and not tab.problem() and not solid:
        def t2(key):
            t = tab.tables[key]
            return Table2D(low=(t.pLow, t.TLow), high=(t.pHigh, t.THigh), values=t.floats())
        models[f'{pre}rhoTabulated'] = {**meta, 'rho': t2('rho')}
        models[f'{pre}hTabulated'] = {**meta, 'hf': _f(tab.hf) or 0.0, 'sf': _f(tab.sf) or 0.0,
                                      'hs': t2('hs'), 'Cp': t2('Cp'), 'Cv': t2('Cv')}
        models[f'{pre}tabulated'] = {**meta, 'mu': t2('mu'), 'kappa': t2('kappa')}

    # liquid Function1s
    if phase == Phase.LIQUID:
        from foamflow.base.base import Function1Scalar
        from foamflow.base.constants import Function1Type
        for leaf, const_key, prop in (('saturationPressure', 'psat', 'pSat'),
                                      ('enthalpyOfVaporization', 'hvap', 'hl'),
                                      ('dropletSurfaceTension', 'sigma', 'sigma')):
            if not db.exists(xpath + '/' + leaf):
                continue
            try:
                data = Function1Scalar.fromElement(db.getElement(xpath + '/' + leaf))
            except Exception:
                cautions.append(f'{leaf} could not be read and is not saved')   # FA-A64-8
                continue
            if data.type == Function1Type.CONSTANT:
                v = _f(data.constant.text)
                if v:
                    constants[const_key] = v
            elif data.type == Function1Type.TABLE and len(data.table) >= 2:
                rows = sorted((_f(r.t), _f(r.v)) for r in data.table)
                if any(a is None or b is None for a, b in rows):
                    continue
                tbl = Table1D([a for a, _ in rows], [b for _, b in rows])
                if np.any(np.diff(tbl.x) <= 0):
                    continue
                if leaf == 'saturationPressure':
                    models['saturation.function1Temperature'] = {**meta, 'values': tbl}
                elif leaf == 'dropletSurfaceTension':
                    models['surfaceTension.temperatureDependent'] = {**meta, 'values': tbl}
                else:
                    dps.append(DataPoints(name='hl_case_table', property='hl', T=tbl.x, values=tbl.y,
                                          unit='J/kg', source='case table'))

    # solid mechanics
    if solid:
        E, nu = _f(get('/mechanical/youngsModulus')), _f(get('/mechanical/poissonsRatio'))
        alphav = _f(get('/thermal/thermalExpansionCoeff'))
        if E:
            sd = {**meta, 'E': E, 'nu': nu or 0.0}
            if alphav is not None:
                sd['alphav'] = alphav
            models['solidDisplacement'] = sd
            constants.update({'E': E, 'nu': nu or 0.0})
        if alphav is not None:
            constants['alphav'] = alphav

    for key, model in (extra_models or {}).items():
        mergeModel(models, key, model)

    origin_info = readLibraryOrigin(db, xpath)
    src = originEntry(catalog, origin_info)
    refs, bib_all = {}, {}
    category = 'solid' if solid else 'fluid/pure'
    aliases, cas, subcategory = [], None, None
    if src is not None:
        refs = dict(src.raw.get('references') or {})
        for ref in src.references:
            if ref.entry is not None:
                bib_all[ref.key] = ref.entry
        bib_all.update(getattr(src, 'bib', None) or {})
        if src.category not in ('classic',) and (src.category == 'solid' or src.category.startswith('solid')) == solid:
            category = src.category
        aliases, cas, subcategory = list(src.aliases), src.cas, src.subcategory
    refs.update(references or {})
    bib_all.update(bib or {})

    origin = {'case_material': case_name}
    if origin_info:
        origin['library_id'] = origin_info.get('id')
        for k in ('source', 'version', 'library_version', 'sha256'):
            if origin_info.get(k):
                origin[k if k != 'version' else 'library_version'] = origin_info[k]
        origin['modified_in_case'] = True

    formula = get('/chemicalFormula') or None
    phase_change = _casePhaseChange(db, mid, src, cautions)
    return UserMaterialSpec(
        name=name or case_name, category=category, phases=[ph], constants=constants, models=models,
        data_points=dps, references=refs, bib=bib_all, note=note, aliases=aliases, formula=formula,
        cas=cas, subcategory=subcategory, cautions=cautions, origin=origin, phase_change=phase_change)


def _casePhaseChange(db, mid, src, cautions):
    """The case material's solid/liquid block as a library ``phaseChange`` block (PCM plan 5.3): values left as
    the library had them keep their citations, edited or typed ones are graded ``user`` with no source. An invalid
    block is left out with a caution."""
    from foamflow.base.material.library import phase_change as PC
    from foamflow.coredb import material_phase_change as MPC
    sl = MPC.readSolidLiquid(db, mid)
    if sl is None:
        return None
    try:
        return PC.to_block(sl, previous=getattr(src, 'phase_change', None))
    except PC.PhaseChangeError as exc:
        cautions.append(f'The solid/liquid phase-change block was not saved: {exc}')
        return None
