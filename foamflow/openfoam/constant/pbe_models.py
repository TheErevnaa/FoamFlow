# -*- coding: utf-8 -*-
"""Population-balance model catalogue (KPBE: MOD-024/025/026, MA-014).

One table of the v13 multiphaseEuler population-balance models and the
dictionary keys each one reads, so the dialog offers them as structured
choices and the writer emits exactly those keys. Source tree:
applications/modules/multiphaseEuler/populationBalance/ of OpenFOAM-13.

Entry layout (per model)::

    {'switches': [key, ...],        # required on/off words (dict.lookup)
     'coeffs':   [(key, default, required, sample), ...]}

``default`` is the v13 lookupOrDefault value (shown as a placeholder; blank
means the key is not written), ``required`` marks keys read with no default,
``sample`` is the tutorial value used to pre-fill a required key where a v13
tutorial supplies one.
"""

# --- coalescenceModels (coalescenceModels/<dir>/<dir>.C, TypeName) ---------
COALESCENCE = {
    # AdachiStuartFokkink.C:61 -- reads nothing (pipeBend: `{}`)
    'AdachiStuartFokkink': {'switches': [], 'coeffs': []},
    # BrownianCollisions.C:63-66
    'BrownianCollisions': {'switches': [], 'coeffs': [
        ('A1', '2.514', False, ''), ('A2', '0.8', False, ''),
        ('A3', '0.55', False, ''), ('sigma', '', True, '')]},
    # ballisticCollisions.C:60 -- reads nothing
    'ballisticCollisions': {'switches': [], 'coeffs': []},
    # CoulaloglouTavlarides.C:60-61
    'CoulaloglouTavlarides': {'switches': [], 'coeffs': [
        ('C1', '2.8', False, ''), ('C2', '1.83e9', False, '')]},
    # DahnekeInterpolation.C:61,73 builds BrownianCollisions + ballisticCollisions
    # from the same dict (titaniaSynthesis: sigma 340e-12)
    'DahnekeInterpolation': {'switches': [], 'coeffs': [
        ('A1', '2.514', False, ''), ('A2', '0.8', False, ''),
        ('A3', '0.55', False, ''), ('sigma', '', True, '340e-12')]},
    # constantCoalescence.C:59 (TypeName "constant")
    'constant': {'switches': [], 'coeffs': [('rate', '', True, '')]},
    # hydrodynamic.C:52 -- reads nothing
    'hydrodynamic': {'switches': [], 'coeffs': []},
    # LiaoCoalescence.C:62-75,92 (TypeName "Liao")
    'Liao': {'switches': ['turbulence', 'buoyancy', 'laminarShear',
                          'eddyCapture', 'wakeEntrainment'],
             'coeffs': [('PMax', '0.8', False, ''), ('AH', '3.7e-20', False, ''),
                        ('CEff', '2.5', False, ''), ('CTurb', '1', False, ''),
                        ('CBuoy', '1', False, ''), ('CShear', '1', False, ''),
                        ('CEddy', '1', False, ''), ('CWake', '1', False, ''),
                        ('CPackMax', '1e5', False, '')]},
    # Luo.C:63-64
    'Luo': {'switches': [], 'coeffs': [
        ('beta', '2.05', False, ''), ('C1', '1', False, '')]},
    # turbulentShear.C:60
    'turbulentShear': {'switches': [], 'coeffs': [('C', '', True, '')]},
}

# --- binaryBreakupModels ----------------------------------------------------
BINARY_BREAKUP = {
    # Liao.C:63-70
    'Liao': {'switches': ['turbulence', 'laminarShear', 'turbulentShear',
                          'interfacialFriction'],
             'coeffs': [('BTurb', '1', False, ''), ('BShear', '1', False, ''),
                        ('BEddy', '1', False, ''), ('BFric', '0.25', False, '')]},
    # LuoSvendsen.C:63-65
    'LuoSvendsen': {'switches': [], 'coeffs': [
        ('C4', '0.923', False, ''), ('beta', '2.05', False, ''),
        ('minEddyRatio', '11.4', False, '')]},
    # powerLawUniformBinary.C:59
    'powerLawUniformBinary': {'switches': [], 'coeffs': [('power', '', True, '')]},
}

# --- breakupModels (non-binary; each also needs a daughterSizeDistributionModel,
# breakupModel.C:80 via daughterSizeDistributionModel.C:52) -----------------
BREAKUP = {
    # Kusters.C:60-63 (pipeBend: B 50e-7, dP 250e-9, Df 2.4, C4 2 is read
    # by the Laakkonen daughter model)
    'Kusters': {'switches': [], 'coeffs': [
        ('B', '', True, '50e-7'), ('dP', '', True, '250e-9'),
        ('kc', '1', False, ''), ('Df', '', True, '2.4')]},
    # Laakkonen.C:60-62
    'Laakkonen': {'switches': [], 'coeffs': [
        ('C1', '2.25', False, ''), ('C2', '0.04', False, ''),
        ('C3', '0.01', False, '')]},
    # exponential.C:53-54
    'exponential': {'switches': [], 'coeffs': [
        ('exponent', '', True, ''), ('C', '', True, '')]},
    # powerLaw.C:53
    'powerLaw': {'switches': [], 'coeffs': [('power', '', True, '')]},
}

# --- daughterSizeDistributionModels -----------------------------------------
DAUGHTER = {
    # uniformBinary.C:59 -- reads nothing
    'uniformBinary': {'switches': [], 'coeffs': []},
    # LaakkonenDaughterSizeDistribution.C:60 (TypeName "Laakkonen"; pipeBend
    # sets C4 2 beside the Kusters keys)
    'Laakkonen': {'switches': [], 'coeffs': [('C4', '18.25', False, '')]},
}

STACKS = {'coalescence': COALESCENCE, 'binaryBreakup': BINARY_BREAKUP,
          'breakup': BREAKUP}

# Models whose group already exists in the dialog under its original widgets.
LEGACY_COALESCENCE = ('PrinceBlanch', 'LehrMilliesMewes')


def missing_required(kind: str, model: str, values: dict) -> list:
    """Required keys of a catalogue model that ``values`` leaves blank.

    AUD-019: the ``required`` flag marks keys v13 reads with no default
    (constantCoalescence.C:59 rate, turbulentShear.C:60 C, exponential.C:53-54,
    powerLaw.C:53, powerLawUniformBinary.C:59, BrownianCollisions sigma, Kusters
    B/dP/Df). A blank one used to be dropped silently and v13 then aborted with
    an undefined keyword. ``kind`` is a STACKS key or ``'daughter'``.
    """
    spec = DAUGHTER.get(model) if kind == 'daughter' else STACKS.get(kind, {}).get(model)
    if spec is None:
        return []
    out = []
    for key, _default, required, _sample in spec['coeffs']:
        if not required:
            continue
        v = values.get(key)
        if v is None or (isinstance(v, str) and not v.strip()):
            out.append(key)
    return out


def model_keys(kind: str, model: str) -> list:
    """All dictionary keys the model reads (switches first)."""
    spec = STACKS[kind].get(model)
    if spec is None:
        return []
    return list(spec['switches']) + [c[0] for c in spec['coeffs']]
