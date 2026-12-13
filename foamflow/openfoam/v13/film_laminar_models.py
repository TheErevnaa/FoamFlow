# -*- coding: utf-8 -*-
"""GAP-V05-40..44 (= GAP-V02-2..6): the laminar stress models of the film region.

OpenFOAM 13 registers six laminar models for the film momentum transport
(applications/modules/isothermalFilm/filmCompressibleMomentumTransportModels/
filmCompressibleMomentumTransportModels.C:63-79): Stokes, generalisedNewtonian,
lambdaThixotropic, Maxwell, Giesekus, PTT. Each model reads its coefficients
through coeffDict() = optionalSubDict(type() + "Coeffs") (laminarModel.C:169); Giesekus and PTT inline in `laminar` (T8-S5 F1, see laminar_block). Keywords:

* Maxwell (Maxwell.C:124-141): nuM [m^2/s] required, lambda [s] required (or a
  ``modes`` list of {lambda}); the stress field ``sigma`` is MUST_READ.
* Giesekus (Giesekus.C): Maxwell + alphaG [-] per mode.
* PTT (PTT.C): Maxwell + epsilon [-] per mode.
* lambdaThixotropic (lambdaThixotropic.C:63-87): a [1/s], b [-], d [-],
  c [s^(d-1)], nu0 [m^2/s], nuInf [m^2/s] required; sigmay [m^2/s^2] optional
  (its presence switches the Bingham plastic branch on); residualAlpha [-]
  default 1e-6; the field ``lambdaThixotropic:lambda`` is MUST_READ.
* generalisedNewtonian (generalisedNewtonian.C:58-63,
  generalisedNewtonianViscosityModelNew.C:39): viscosityModel and the
  ``<viscosityModel>Coeffs`` of the sub-model (strainRateViscosityModels/*.C).

The film momentum model is built with ``geometricOneField`` for alpha
(filmCompressibleMomentumTransportModel.C:40-49), so the field names carry no
phase group: ``sigma`` and ``lambdaThixotropic:lambda`` in 0/<film>/.
"""
from __future__ import annotations

FILM_MT = '/models/filmModels/momentumTransport'
COEFFS = FILM_MT + '/laminarCoeffs'

# (key, label) in the order v13 registers them (filmCompressibleMomentumTransportModels.C:63-79)
MODELS = (
    ('Stokes', 'Newtonian (Stokes)'),
    ('generalisedNewtonian', 'Generalised Newtonian'),
    ('lambdaThixotropic', 'Thixotropic (lambda)'),
    ('Maxwell', 'Viscoelastic - Maxwell'),
    ('Giesekus', 'Viscoelastic - Giesekus'),
    ('PTT', 'Viscoelastic - PTT (Phan-Thien-Tanner)'),
)
VISCOELASTIC = ('Maxwell', 'Giesekus', 'PTT')

# group -> [(leaf, label, unit, default, required)]; defaults from
# tutorials/incompressibleFluid/planarContraction/constant/momentumTransport
# (Maxwell family) and offsetCylinder (CrossPowerLaw).
VISCOELASTIC_COEFFS = (
    ('nuM', 'Polymer viscosity nuM', 'm²/s', '0.002', True),
    ('lambda', 'Relaxation time lambda', 's', '0.03', True),
    ('alphaG', 'Mobility alphaG', '-', '0.1', True),        # Giesekus only
    ('epsilon', 'Extensibility epsilon', '-', '0.25', True),  # PTT only
    ('modes', 'Modes (lambda[:alphaG|epsilon]; ...)', '', '', False),
)
THIXOTROPIC_COEFFS = (
    ('a', 'a', '1/s', '1', True),
    ('b', 'b', '-', '1', True),
    ('d', 'd', '-', '1', True),
    ('c', 'c', 's^(d-1)', '1', True),
    ('nu0', 'nu0 (lambda = 1)', 'm²/s', '1e-3', True),
    ('nuInf', 'nuInf (lambda = 0)', 'm²/s', '1e-5', True),
    ('sigmay', 'Yield stress sigmay', 'm²/s²', '', False),
    ('residualAlpha', 'residualAlpha', '-', '', False),
    ('lambdaInit', 'Initial structure lambda', '-', '1', True),  # value of 0/<film>/lambdaThixotropic:lambda
)
# sub-model -> [(leaf, label, unit, default, required)] (strainRateViscosityModels/*/*.C read())
GN_MODELS = {
    'Newtonian': (),
    'CrossPowerLaw': (
        ('nuInf', 'nuInf', 'm²/s', '1.5e-5', True),
        ('m', 'm', 's', '1', True),
        ('tauStar', 'tauStar (replaces m)', 'm²/s²', '', False),
        ('n', 'n', '-', '0.5', True),
    ),
    'BirdCarreau': (
        ('nuInf', 'nuInf', 'm²/s', '1e-5', True),
        ('k', 'k', 's', '1', True),
        ('tauStar', 'tauStar (replaces k)', 'm²/s²', '', False),
        ('n', 'n', '-', '0.5', True),
        ('a', 'a', '-', '2', False),
    ),
    'HerschelBulkley': (
        ('n', 'n', '-', '0.5', True),
        ('k', 'k', 'm²/s·s^(n-1)', '1e-3', True),
        ('tau0', 'tau0', 'm²/s²', '1', True),
    ),
    'Casson': (
        ('m', 'm', 'm²/s', '3.934986e-6', True),
        ('tau0', 'tau0', 'm²/s²', '2.9032e-6', True),
        ('nuMin', 'nuMin', 'm²/s', '3.9047e-6', True),
        ('nuMax', 'nuMax', 'm²/s', '13.3333e-6', True),
    ),
    'powerLaw': (
        ('k', 'k', 'm²/s', '1e-5', True),
        ('n', 'n', '-', '1', True),
        ('nuMin', 'nuMin', 'm²/s', '1e-5', True),
        ('nuMax', 'nuMax', 'm²/s', '1e-3', True),
    ),
}
# tauStar replaces m (CrossPowerLaw.C:86-93) or k (BirdCarreau.C:86-93)
_TAUSTAR_REPLACES = {'CrossPowerLaw': 'm', 'BirdCarreau': 'k'}


def _leaf(db, xp, default=''):
    try:
        if db.exists(xp):
            v = db.getValue(xp)
            return default if v is None else str(v)
    except (LookupError, ValueError, TypeError):
        pass
    return default


def stored_model(db=None) -> str:
    from foamflow.coredb import coredb
    db = db or coredb.CoreDB()
    m = _leaf(db, FILM_MT + '/model', 'none')
    return m if m in dict(MODELS) else 'Stokes'


def get_coeffs(db=None) -> dict:
    """{'viscoelastic': {...}, 'thixotropic': {...}, 'generalisedNewtonian':
    {'viscosityModel': ..., <sub-model>: {...}}} with the defaults filled in."""
    from foamflow.coredb import coredb
    db = db or coredb.CoreDB()
    out = {
        'viscoelastic': {n: _leaf(db, f'{COEFFS}/viscoelastic/{n}', d)
                         for n, _l, _u, d, _r in VISCOELASTIC_COEFFS},
        'thixotropic': {n: _leaf(db, f'{COEFFS}/thixotropic/{n}', d)
                        for n, _l, _u, d, _r in THIXOTROPIC_COEFFS},
    }
    gn = {'viscosityModel': _leaf(db, f'{COEFFS}/generalisedNewtonian/viscosityModel', 'Newtonian')}
    if gn['viscosityModel'] not in GN_MODELS:
        gn['viscosityModel'] = 'Newtonian'
    for sub, spec in GN_MODELS.items():
        gn[sub] = {n: _leaf(db, f'{COEFFS}/generalisedNewtonian/{sub}/{n}', d)
                   for n, _l, _u, d, _r in spec}
    out['generalisedNewtonian'] = gn
    return out


def _set(db, base: str, name: str, value: str):
    """Set base/name, creating the schema-optional parents and leaf on demand."""
    parts = base.split('/')
    for i in range(len(parts) - 1, 0, -1):
        parent = '/'.join(parts[:i])
        if parent and db.exists(parent):
            for j in range(i, len(parts)):
                xp = '/'.join(parts[:j + 1])
                if not db.exists(xp):
                    db.addElementFromString('/'.join(parts[:j]),
                                            f'<{parts[j]} xmlns="https://foamflow.org"/>')
            break
    xp = f'{base}/{name}'
    if db.exists(xp):
        db.setValue(xp, str(value))
    else:
        db.addElementFromString(base, f'<{name} xmlns="https://foamflow.org">{value}</{name}>')


def save(db, model: str, coeffs: dict) -> None:
    """Store the model key and the coefficients of every group (inside a CoreDB transaction)."""
    if model not in dict(MODELS):
        raise ValueError(f'unknown film laminar model {model!r}')
    if db.exists(FILM_MT + '/model'):
        db.setValue(FILM_MT + '/model', model)
    else:
        _set(db, FILM_MT, 'model', model)
    for group in ('viscoelastic', 'thixotropic'):
        for name, value in (coeffs.get(group) or {}).items():
            _set(db, f'{COEFFS}/{group}', name, value)
    gn = coeffs.get('generalisedNewtonian') or {}
    if 'viscosityModel' in gn:
        _set(db, f'{COEFFS}/generalisedNewtonian', 'viscosityModel', gn['viscosityModel'])
    for sub in GN_MODELS:
        for name, value in (gn.get(sub) or {}).items():
            _set(db, f'{COEFFS}/generalisedNewtonian/{sub}', name, value)


def _num(text: str):
    t = (text or '').strip()
    try:
        f = float(t)
    except ValueError:
        return t
    return int(f) if f.is_integer() and 'e' not in t.lower() and '.' not in t else f


def laminar_block(db=None):
    """The ``laminar { ... }`` dictionary of the stored model, or None for Stokes."""
    model = stored_model(db)
    if model == 'Stokes':
        return None
    c = get_coeffs(db)
    coeffs = {}
    if model in VISCOELASTIC:
        ve = c['viscoelastic']
        coeffs['nuM'] = _num(ve['nuM'])
        per_mode = {'Giesekus': 'alphaG', 'PTT': 'epsilon'}.get(model)
        from foamflow.openfoam.v13.single_phase_stress import parse_modes
        modes = parse_modes(ve.get('modes', ''))
        if modes:
            # with a `modes` list v13 ignores the scalar entries (Maxwell.C:50-56)
            lst = []
            for lam, extra in modes:
                d = {'lambda': _num(lam)}
                if per_mode:
                    d[per_mode] = _num(extra or ve[per_mode])
                lst.append(d)
            coeffs['modes'] = lst
        else:
            coeffs['lambda'] = _num(ve['lambda'])
            if per_mode:
                coeffs[per_mode] = _num(ve[per_mode])
    elif model == 'lambdaThixotropic':
        th = c['thixotropic']
        for name in ('a', 'b', 'd', 'c', 'nu0', 'nuInf'):
            coeffs[name] = _num(th[name])
        for name in ('sigmay', 'residualAlpha'):
            if (th.get(name) or '').strip():
                coeffs[name] = _num(th[name])
    else:  # generalisedNewtonian
        gn = c['generalisedNewtonian']
        sub = gn['viscosityModel']
        coeffs['viscosityModel'] = sub
        sub_coeffs = {}
        values = gn.get(sub, {})
        replaced = _TAUSTAR_REPLACES.get(sub) if (values.get('tauStar') or '').strip() else None
        for name, _l, _u, _d, required in GN_MODELS[sub]:
            if name == replaced:
                continue
            v = (values.get(name) or '').strip()
            if v or required:
                sub_coeffs[name] = _num(v)
        if sub_coeffs:
            coeffs[f'{sub}Coeffs'] = sub_coeffs
    return {'model': model, **coeffs} if model in ('Giesekus', 'PTT') else {'model': model, f'{model}Coeffs': coeffs}  # T8-S5 F1: Maxwell.C:139 reads nuM in the Maxwell base constructor, where type() is still "Maxwell", so a GiesekusCoeffs/PTTCoeffs block is never read; inline is read (climbingRod momentumTransport.liquid)


def apply(data: dict, db=None) -> None:
    """Replace data['laminar'] with the stored non-Stokes film model (v13 backend only)."""
    from foamflow.openfoam.backend import get_backend, OpenFoamBackend
    if data is None or get_backend() != OpenFoamBackend.OPENFOAM_V13:
        return
    if data.get('simulationType') != 'laminar':
        return
    block = laminar_block(db)
    if block is not None:
        data['laminar'] = block


# --- 0/<film> fields, schemes and solvers the chosen model needs -------------

LAMBDA_FIELD = 'lambdaThixotropic:lambda'


def _lambda_file_name(windows=None) -> str:
    """A colon in a Windows file name is an NTFS alternate data stream; the WSL
    drive mapping stores it as U+F03A (same rule as the solidification
    ``<model>:alpha1`` file, foamflow/base/solidification/entry.py)."""
    import os
    if windows is None:
        windows = os.name == 'nt'
    return LAMBDA_FIELD.replace(':', chr(0xF03A)) if windows else LAMBDA_FIELD


def field_objects(reg_prop, time, processor_no=None) -> list:
    model = stored_model()
    if model in VISCOELASTIC:
        from foamflow.openfoam.v13.single_phase_stress import SinglePhaseSigma
        return [SinglePhaseSigma(reg_prop, time, processor_no, None)]
    if model == 'lambdaThixotropic':
        return [FilmThixotropicLambda(reg_prop, time, processor_no)]
    return []


def field_names() -> list:
    """FF-0880: the 0/<film> field names ``field_objects`` writes (v13 names), for the manifest."""
    model = stored_model()
    if model in VISCOELASTIC:
        return ['sigma']
    if model == 'lambdaThixotropic':
        return [LAMBDA_FIELD]
    return []


def div_schemes() -> dict:
    """divSchemes the model adds to the film's `default none` table. The
    explicit stress terms (Maxwell.C:302-304; linearViscousStress.C:103-113)
    are covered by a linear default; the transported fields are upwinded like
    the other film transport terms."""
    model = stored_model()
    if model in VISCOELASTIC:
        return {'default': 'Gauss linear', 'div(alphaRhoPhi,sigma)': 'Gauss upwind'}  # Maxwell.C:381-385
    if model == 'lambdaThixotropic':
        return {'default': 'Gauss linear', f'div(alphaRhoPhi,{LAMBDA_FIELD})': 'Gauss upwind'}  # lambdaThixotropic.C:227
    if model == 'generalisedNewtonian':
        return {'default': 'Gauss linear'}
    return {}


def solvers() -> dict:
    """fvSolution solvers: sigmaEqn.solve("sigma") (Maxwell.C:395) and the lambda equation."""
    model = stored_model()
    s = {'solver': 'PBiCGStab', 'preconditioner': 'DILU', 'tolerance': 1e-10, 'relTol': 0}
    if model in VISCOELASTIC:
        return {'"sigma.*"': dict(s)}
    if model == 'lambdaThixotropic':
        return {f'"{LAMBDA_FIELD}.*"': dict(s)}
    return {}


def _bc_base():
    from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition
    return BoundaryCondition


class FilmThixotropicLambda(_bc_base()):
    """0/<film>/lambdaThixotropic:lambda, the structural parameter (dimless)."""

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, LAMBDA_FIELD)
        self._initialValue = get_coeffs()['thixotropic']['lambdaInit'] or '1'

    def fullPath(self, processorNo=None):
        processorDir = '' if processorNo is None else f'processor{processorNo}'
        return self._casePath / processorDir / self._header['location'] / _lambda_file_name()

    def build0(self):
        from foamflow.coredb.boundary_db import BoundaryType
        field = {}
        constraint = {BoundaryType.SYMMETRY.value, BoundaryType.CYCLIC.value,
                      BoundaryType.NON_CONFORMAL_CYCLIC.value,
                      BoundaryType.EMPTY.value, BoundaryType.WEDGE.value}
        for _bcid, name, type_ in self._region.boundaries:
            field[name] = None if type_ in constraint else self._constructZeroGradient()
        self._data = {
            'dimensions': '[0 0 0 0 0 0 0]',
            'internalField': ('uniform', self._initialValue),
            'boundaryField': field,
        }
        return self
