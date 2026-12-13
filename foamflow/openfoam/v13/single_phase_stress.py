# -*- coding: utf-8 -*-
"""LWB-088 / WB-263: single-phase laminar stress models (Maxwell / Giesekus /
lambdaThixotropic) chosen on the material's Stress Model row.

The per-phase VoF writer (phase_momentum_transport.py) already honoured the
material's stressModel; the single-phase constant/momentumTransport writer did
not, so planarContraction/planarCouette/planarPoiseuille ran as Stokes.

v13: laminarModel::New reads `laminar { model <type>; }` and each model reads
its coefficients from optionalSubDict(typeName + "Coeffs")
(MomentumTransportModels/momentumTransportModels/laminar/Maxwell/Maxwell.C),
which is how the tutorials spell it. Maxwell constructs `sigma` (no phase
group for a single-phase case) with MUST_READ, so 0/sigma must exist.
"""
from __future__ import annotations

from foamflow.coredb.region_db import RegionDB


def _single_phase_material(rname: str):
    if RegionDB.getSecondaryMaterials(rname):
        return None
    return RegionDB.getMaterial(rname)


def stress_model_laminar_block(rname: str):
    """The `laminar { ... }` dict for a non-Newtonian single-phase material whose
    stress model is not generalisedNewtonian (that one is written from the
    transport specification), or None."""
    from foamflow.coredb.stress_model_db import StressModelDB
    from foamflow.openfoam.v13.stress_model_registry import StressModelRegistry
    from foamflow.openfoam.constant.phase_momentum_transport import build_stress_model_data
    mid = _single_phase_material(rname)
    if mid is None:
        return None
    entry = StressModelRegistry.instance().get(StressModelDB.getModel(mid))
    if entry is None or entry.family in ('newtonian', 'generalisedNewtonian'):
        return None
    flat = build_stress_model_data(mid).get('laminar')
    if not flat:
        return None
    model = flat.pop('model')
    return {'model': model, **flat} if model in ('Giesekus', 'PTT') else {'model': model, f'{model}Coeffs': flat}  # T8-S5 F1: Giesekus/PTT coefficients inline (Maxwell.C:139 reads them while type() is "Maxwell"; climbingRod tutorial form)


def parse_modes(text: str) -> list:
    """'0.01:0.05; 0.04:0.2' -> [('0.01', '0.05'), ('0.04', '0.2')]; the part
    after ':' is the per-mode alphaG / epsilon and may be omitted."""
    out = []
    for chunk in (text or '').replace(chr(10), ';').split(';'):
        chunk = chunk.strip()
        if not chunk:
            continue
        lam, _, extra = chunk.partition(':')
        out.append((lam.strip(), extra.strip()))
    return out


def _positive(value) -> bool:
    try:
        return float(str(value).strip()) > 0
    except (TypeError, ValueError):
        return False


def _extend_flat(flat: dict, mid: str, entry) -> None:
    """MOD-001/002/012, MA-025: PTT epsilon, multi-mode `modes`, and the
    optional lambdaThixotropic residualAlpha / sigmay. Every addition is
    absent at its default, so existing projects write the same dict."""
    from foamflow.coredb.stress_model_db import StressModelDB
    if entry.family == 'viscoelastic':
        extra = StressModelDB.getExtraViscoelastic(mid)
        # per-mode coefficient: Giesekus alphaG / PTT epsilon (v13 reads it
        # through readModeCoefficients, Maxwell.C:129-133)
        coef = {'Giesekus': 'alphaG', 'PTT': 'epsilon'}.get(entry.openfoam_type)
        if entry.openfoam_type == 'PTT':
            flat['epsilon'] = extra['epsilon']
        modes = parse_modes(extra['modes'])
        if modes:
            # with a `modes` list v13 ignores (and warns about) the scalar
            # lambda / alphaG / epsilon entries (Maxwell.C:51-56)
            fallback = flat.pop(coef, None) if coef else None
            flat.pop('lambda', None)
            lst = []
            for lam, c in modes:
                d = {'lambda': lam}
                if coef:
                    d[coef] = c or fallback
                lst.append(d)
            flat['modes'] = lst
        # FA-A26-2: Maxwell.C:98 and :367 divide by lambda (Giesekus and PTT
        # derive from Maxwell), so a lambda <= 0 is refused at generation.
        lams = ([d.get('lambda') for d in flat['modes']] if 'modes' in flat
                else [flat.get('lambda')])
        for lam in lams:
            if not _positive(lam):
                raise ValueError(
                    f'{entry.openfoam_type} stress model: the relaxation time lambda must be '
                    f'greater than 0 (got "{lam}"); OpenFOAM divides by it. Enter lambda in '
                    'the material dialog.')
    elif entry.openfoam_type == 'lambdaThixotropic':
        flat.update(StressModelDB.getThixotropicExtras(mid))


def apply_stress_model(data: dict, rname: str) -> None:
    """Replace data['laminar'] with the material's stress model, if any."""
    block = stress_model_laminar_block(rname)
    if block is not None and data is not None:
        data['laminar'] = block


def stress_field_objects(region: str, reg_prop, time, processor_no=None) -> list:
    """[0/sigma] when the single-phase material's stress model solves one."""
    from foamflow.coredb.stress_model_db import StressModelDB
    mid = _single_phase_material(region)
    if mid is not None and StressModelDB.needsLambdaField(mid):
        # FA-RL1-16: lambdaThixotropic:lambda (lambdaThixotropic.C:78-90)
        from foamflow.openfoam.boundary_conditions.thixotropic_lambda import ThixotropicLambda
        return [ThixotropicLambda(reg_prop, time, processor_no)]
    if mid is None or not StressModelDB.needsStressField(mid):
        return []
    return [SinglePhaseSigma(reg_prop, time, processor_no, mid)]


def _sigma_class():
    from foamflow.openfoam.boundary_conditions.sigma import Sigma
    return Sigma


def SinglePhaseSigma(reg_prop, time, processor_no, mid):
    """The Sigma field writer under the single-phase name `sigma`."""
    from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition
    from foamflow_core.openfoam.dictionary.dictionary_file import DataClass
    Sigma = _sigma_class()
    obj = Sigma.__new__(Sigma)
    BoundaryCondition.__init__(obj, reg_prop, time, processor_no, 'sigma',
                               DataClass.CLASS_VOL_SYMM_TENSOR_FIELD)
    obj._mid = mid
    obj._initialValue = Sigma.ZERO
    return obj
