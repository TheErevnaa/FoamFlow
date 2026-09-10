#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

from foamflow.base.constants import VectorComponent
from foamflow.base.field import AGE, COORDINATE, DENSITY, HEAT_TRANSFER_COEFF, MACH_NUMBER, INTERMITTENCY
from foamflow.base.field import MODIFIED_TURBULENT_VISCOSITY, PRESSURE, Q, SPECIFIC_DISSIPATION_RATE
from foamflow.base.field import TEMPERATURE, TOTAL_PRESSURE, TURBULENT_DISSIPATION_RATE, TURBULENT_KINETIC_ENERGY
from foamflow.base.field import VELOCITY, VORTICITY, WALL_HEAT_FLUX, WALL_SHEAR_STRESS, WALL_Y_PLUS
from foamflow.base.field import CELSIUS_TEMPERATURE, TRANSITION_ONSET_MOMENTUM_THICKNESS_RE
from foamflow.base.field import (
    TURBULENT_VISCOSITY, REYNOLDS_STRESS, VELOCITY_VARIANCE,
    ELLIPTIC_RELAXATION_FACTOR, Q_FIELD, ZETA_FIELD, LAMINAR_KINETIC_ENERGY,
    TURBULENT_THERMAL_DIFFUSIVITY
)
from foamflow.base.field import BasicField, CollateralField, Field, GeometryField, PhaseField, SpecieField
from foamflow.base.field import UserScalarField
from foamflow.base.material.material import Phase
from foamflow.coredb import coredb
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.scalar_model_db import UserDefinedScalarsDB
from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB
from foamflow.openfoam.solver import usePrgh

logger = logging.getLogger(__name__)


SOLVER_FIELDS = {
    COORDINATE                              : 'coord',
    PRESSURE                                : 'p',
    VELOCITY                                : 'U',
    TURBULENT_KINETIC_ENERGY                : 'k',
    TURBULENT_DISSIPATION_RATE              : 'epsilon',
    SPECIFIC_DISSIPATION_RATE               : 'omega',
    MODIFIED_TURBULENT_VISCOSITY            : 'nuTilda',
    INTERMITTENCY                           : 'gammaInt',
    TRANSITION_ONSET_MOMENTUM_THICKNESS_RE  : 'ReThetat',
    TURBULENT_VISCOSITY                     : 'nut',
    REYNOLDS_STRESS                         : 'R',
    VELOCITY_VARIANCE                       : 'v2',
    ELLIPTIC_RELAXATION_FACTOR              : 'f',
    Q_FIELD                                 : 'q',
    ZETA_FIELD                              : 'zeta',
    LAMINAR_KINETIC_ENERGY                  : 'kl',
    TURBULENT_THERMAL_DIFFUSIVITY           : 'alphat',
    TEMPERATURE                             : 'T',
    CELSIUS_TEMPERATURE                     : 'TCelsius',
    DENSITY                                 : 'rho',
    AGE                                     : 'age',
    HEAT_TRANSFER_COEFF                     : 'heatTransferCoeff',
    MACH_NUMBER                             : 'Mach',
    Q                                       : 'Q',
    TOTAL_PRESSURE                          : 'totalPressure',
    VORTICITY                               : 'vorticity',
    WALL_HEAT_FLUX                          : 'wallHeatFlux',
    WALL_SHEAR_STRESS                       : 'wallShearStress',
    WALL_Y_PLUS                             : 'yPlus'
}


def getSolverFieldName(field: Field) -> str:
    if isinstance(field, GeometryField) or isinstance(field, BasicField) or isinstance(field, CollateralField):
        if field == PRESSURE:
            try:
                if usePrgh():
                    return 'p_rgh'
            except RuntimeError as e:
                logger.warning(f'usePrgh check failed, defaulting to p: {e}')

        return SOLVER_FIELDS[field]
    elif isinstance(field, PhaseField):
        return 'alpha.' + MaterialDB.getOpenfoamName(field.codeName)
    elif isinstance(field, SpecieField):
        return MaterialDB.getOpenfoamName(field.codeName)
    elif isinstance(field, UserScalarField):
        return UserDefinedScalarsDB.getFieldName(field.codeName)


def getSolverComponentName(field: Field, component: VectorComponent) -> str:
    solverFieldName = getSolverFieldName(field)
    if component == VectorComponent.MAGNITUDE:
        return f'mag({solverFieldName})'
    elif component == VectorComponent.X:
        return f'{solverFieldName}x'
    elif component == VectorComponent.Y:
        return f'{solverFieldName}y'
    elif component == VectorComponent.Z:
        return f'{solverFieldName}z'
    else:  # No way to reach here
        return ''


def getAvailableFlowFields():
    fields = [PRESSURE, VELOCITY]

    model_key = TurbulenceModelsDB.getModelKey()
    energy_on = ModelsDB.isEnergyModelOn()

    from foamflow.openfoam.v13.turbulence_fields import get_turbulence_fields
    active_names = get_turbulence_fields(model_key, energy_on=energy_on)

    name_to_field = {
        'k': TURBULENT_KINETIC_ENERGY,
        'epsilon': TURBULENT_DISSIPATION_RATE,
        'omega': SPECIFIC_DISSIPATION_RATE,
        'nuTilda': MODIFIED_TURBULENT_VISCOSITY,
        'gammaInt': INTERMITTENCY,
        'ReThetat': TRANSITION_ONSET_MOMENTUM_THICKNESS_RE,
        'nut': TURBULENT_VISCOSITY,
        'R': REYNOLDS_STRESS,
        'v2': VELOCITY_VARIANCE,
        'f': ELLIPTIC_RELAXATION_FACTOR,
        'q': Q_FIELD,
        'zeta': ZETA_FIELD,
        'kl': LAMINAR_KINETIC_ENERGY,
        'alphat': TURBULENT_THERMAL_DIFFUSIVITY,
    }

    for name in active_names:
        field_obj = name_to_field.get(name)
        if field_obj and field_obj not in fields:
            fields.append(field_obj)

    # Material fields on multiphase model
    if ModelsDB.isMultiphaseModelOn():
        for mid, _, _, phase in MaterialDB.getMaterials():
            if phase == Phase.SOLID.value:
                continue

            field = PhaseField(mid)
            fields.append(field)

    elif ModelsDB.isSpeciesModelOn():
        for mixture, _ in RegionDB.getMixturesInRegions():
            for sid in MaterialDB.getSpecies(mixture):
                fields.append(SpecieField(sid))

    return fields


def getAvailableFields(includeCoordinate=False) -> list[Field]:
    fields = getAvailableFlowFields()

    # Always available fields

    if includeCoordinate:
        fields.append(COORDINATE)

    fields.append(Q)
    fields.append(TOTAL_PRESSURE)
    fields.append(VORTICITY)
    fields.append(WALL_HEAT_FLUX)
    fields.append(WALL_SHEAR_STRESS)
    fields.append(WALL_Y_PLUS)

    if not GeneralDB.isTimeTransient():
        fields.append(AGE)

    # Fields depending on the energy model
    energyOn = ModelsDB.isEnergyModelOn()
    if energyOn:
        fields.append(TEMPERATURE)
        fields.append(CELSIUS_TEMPERATURE)
        fields.append(DENSITY)
        fields.append(HEAT_TRANSFER_COEFF)
        fields.append(MACH_NUMBER)

    for sid, _ in coredb.CoreDB().getUserDefinedScalars():
        fields.append(UserScalarField(str(sid)))

    return fields


