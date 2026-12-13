# -*- coding: utf-8 -*-
"""Premixed Xi parameter presets (U1).

Qt-free preset definitions consumed by the SpeciesCombustionDialog "apply preset"
buttons. Each preset returns a partial premixed-Xi params dict suitable for
SpeciesCombustionModelDB.setPremixedXiParams / dialog control population.
"""

# Every model value here is an OpenFOAM v13 TypeName, matching the four
# runtime-selection tables the premixed page drives (SuModel, laminarFlameSpeed,
# XiModel, XiEqModel). The v8 names 'algebraic'/'fixed'/'Gulders' that these
# presets used to carry do not exist in v13.
PREMIXED_XI_PRESETS = {
    'constantSu': {
        'label': 'Constant Su',
        'params': {
            'flameSpeedCorrelation': 'constant',
            'suModel': 'unstrained',
            'xiEqModel': 'constant',
            'xiModel': 'equilibrium',
            'constantSu': 0.4,
            'xiCoeff': 0.62,
            'xiShapeCoeff': 1.0,
            'uPrimeCoeff': 1.0,
        },
    },
    'gulders': {
        'label': 'Gulder',
        'params': {
            'flameSpeedCorrelation': 'Gulder',
            'suModel': 'unstrained',
            'xiEqModel': 'Gulder',
            'xiModel': 'equilibrium',
            'gulders': {'W': 0.446, 'eta': 0.12, 'xi': 4.95, 'alpha': 1.77, 'beta': -0.2},
            'xiCoeff': 0.62,
            'xiShapeCoeff': 1.0,
            'uPrimeCoeff': 1.0,
        },
    },
    'transportXi': {
        'label': 'Transport Xi',
        'params': {
            'xiModel': 'transport',
            'xiCoeff': 0.62,
            'xiShapeCoeff': 1.0,
            'uPrimeCoeff': 1.0,
        },
    },
    'equilibriumXi': {
        'label': 'Equilibrium Xi',
        'params': {
            'xiModel': 'equilibrium',
            'xiCoeff': 0.62,
            'xiShapeCoeff': 1.0,
            'uPrimeCoeff': 1.0,
        },
    },
    'uniformConstantXi': {
        'label': 'Uniform Constant Xi',
        'params': {
            'xiModel': 'uniformConstant',
            'xiCoeff': 0.62,
            'xiShapeCoeff': 1.0,
            'uPrimeCoeff': 1.0,
        },
    },
}


def get_preset_keys() -> list:
    return list(PREMIXED_XI_PRESETS.keys())


def get_preset_params(key: str) -> dict:
    """Return a copy of the preset's params dict (empty if unknown)."""
    preset = PREMIXED_XI_PRESETS.get(key)
    if not preset:
        return {}
    import copy
    return copy.deepcopy(preset['params'])
