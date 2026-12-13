#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Deterministic turbulence inlet-value conversions for OpenFOAM v13 (Foundation).

Foundation v13 has no runtime "viscosity ratio" inlet boundary condition (those
were NextFOAM custom patches). The GUI still lets users specify turbulence by a
ratio, so we convert the ratio to a concrete, stock-native field value/parameter
in the writer:

  * Spalart-Allmaras: the input is the *modified* turbulent viscosity ratio
    nuTilda/ν, so ``nuTilda = ratio * ν`` exactly (no fv1 inversion).

  * k-ε / k-ω: the input is the turbulent viscosity ratio νt/ν. Because νt/ν is
    coupled to the runtime k, it cannot be held exactly by a stock value; we
    convert it to an equivalent turbulence length scale (mixing length) and emit
    the native ``turbulentMixingLength{DissipationRate,Frequency}Inlet`` BCs,
    which track the runtime k. The ratio is matched at the reference k.

All functions are pure and unit-tested.
"""

from math import sqrt

CMU = 0.09  # standard k-ε/k-ω model constant


def nutilda_from_modified_ratio(ratio, nu):
    """nuTilda from the modified turbulent viscosity ratio (nuTilda/ν).

    Exact: ``nuTilda = ratio * ν``.
    """
    return float(ratio) * float(nu)


def mixing_length_from_viscosity_ratio(viscosity_ratio, nu, k_ref, cmu=CMU):
    """Turbulence length scale L equivalent to a turbulent viscosity ratio.

    From νt = r·ν and the mixing-length relations
    ``ε = Cμ^0.75 k^1.5 / L`` and ``ω = √k / (Cμ^0.25 L)`` (both give
    ``νt = Cμ^0.25 √k · L``), solving for L:

        L = r·ν / (Cμ^0.25 · √k_ref)

    Same L reproduces the ratio for both ε and ω at ``k_ref``.
    """
    r = float(viscosity_ratio)
    nu = float(nu)
    k = float(k_ref)
    if k <= 0.0:
        raise ValueError('k_ref must be positive to derive a mixing length')
    return r * nu / (cmu ** 0.25 * sqrt(k))
