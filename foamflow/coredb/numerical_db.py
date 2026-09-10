#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import Enum


class PressureVelocityCouplingScheme(Enum):
    SIMPLE = 'SIMPLE'
    SIMPLEC = 'SIMPLEC'


class ImplicitDiscretizationScheme(Enum):
    FIRST_ORDER_IMPLICIT = 'firstOrderImplicit'
    SECOND_ORDER_IMPLICIT = 'secondOrderImplicit'
    # Local Time Stepping (localEuler ddt): pseudo-transient march to steady
    # state with per-cell local time steps (e.g. counterFlowFlame2DLTS).
    LOCAL_EULER = 'localEuler'


class UpwindDiscretizationScheme(Enum):
    FIRST_ORDER_UPWIND = 'firstOrderUpwind'
    SECOND_ORDER_UPWIND = 'secondOrderUpwind'
    # TVD limited-linear scheme (Gauss limitedLinear <psi>), required for e.g.
    # supersonic compressible flow and buoyancy-driven natural convection
    # (cf. tutorials fluid/forwardStep, fluid/buoyantCavity). 2026-06-12
    LIMITED_LINEAR = 'limitedLinear'
    VAN_LEER = 'vanLeer'
    VAN_LEER_VECTOR = 'vanLeerV'


class InterpolationScheme(Enum):
    LINEAR = 'linear'
    MOMENTUM_WEIGHTED_RECONSTRUC = 'momentumWeightedReconstruct'
    MOMENTUM_WEIGHTED = 'momentumWeighted'


# Formulation and FluxType stubs removed


class NumericalDB:
    NUMERICAL_CONDITIONS_XPATH = '/numericalConditions'
    CONVERGENCE_CRITERIA_XPATH = NUMERICAL_CONDITIONS_XPATH + '/convergenceCriteria'
    SCHEME_OVERRIDES_XPATH = NUMERICAL_CONDITIONS_XPATH + '/schemeOverrides'
    RELAXATION_OVERRIDES_XPATH = NUMERICAL_CONDITIONS_XPATH + '/relaxationOverrides'

    @staticmethod
    def _child_text(element, name: str, default: str = '') -> str:
        child = element.find(f'{{https://foamflow.org}}{name}')
        if child is None:
            child = element.find(name)
        if child is None or child.text is None:
            return default
        return child.text

    @staticmethod
    def iterSchemeOverrides(db) -> list[dict]:
        if not db.exists(NumericalDB.SCHEME_OVERRIDES_XPATH):
            return []

        overrides = []
        for element in db.getElements(NumericalDB.SCHEME_OVERRIDES_XPATH + '/override'):
            overrides.append({
                'family': element.get('family', ''),
                'key': element.get('key', ''),
                'scheme': NumericalDB._child_text(element, 'scheme'),
            })
        return overrides

    @staticmethod
    def iterRelaxationOverrides(db) -> list[dict]:
        if not db.exists(NumericalDB.RELAXATION_OVERRIDES_XPATH):
            return []

        overrides = []
        for element in db.getElements(NumericalDB.RELAXATION_OVERRIDES_XPATH + '/override'):
            overrides.append({
                'field': element.get('field', ''),
                'factor': NumericalDB._child_text(element, 'factor'),
                'finalFactor': NumericalDB._child_text(element, 'finalFactor'),
                'target': NumericalDB._child_text(element, 'target', 'auto') or 'auto',
            })
        return overrides
