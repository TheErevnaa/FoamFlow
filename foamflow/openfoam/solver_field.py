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
    HEAT_TRANSFER_COEFF                     : 'wallHeatTransferCoeff',
    MACH_NUMBER                             : 'Ma',  # R2-fix2 K GG-788 (MachNo.C:87)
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
        from foamflow.openfoam.system.scalar_transport import written_name  # FA-RP4-1: <name>.<phase>
        return written_name(coredb.CoreDB(), field.codeName)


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
    if ModelsDB.anyMultiphaseRegion():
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
        fields.append(WALL_HEAT_FLUX)  # FF-H1058: wallHeatFlux needs the thermophysical transport model
        fields.extend(_machNumberIfDefined())  # FF-H1056: only where the speed of sound is

    for sid, _ in coredb.CoreDB().getUserDefinedScalars():
        fields.append(UserScalarField(str(sid)))

    return fields




# FF-H1056 ------------------------------------------------------------------
# Defined at the end of the file so the lines above keep the numbers the
# register cites.

# v13 MachNo stores |U|/sqrt(gamma*p/rho) (MachNo.C) from the fluidThermo named
# `physicalProperties`. These equations of state have a non-zero
# compressibility psi, so the speed of sound is finite. rhoConst,
# incompressiblePerfectGas, icoPolynomial and Boussinesq have psi = 0: the
# "Mach number" is meaningless there, and on carrier 2db2859ea08740d6 (rhoConst,
# p = 0) foamPostProcess ended with SIGFPE.
MACH_EQUATIONS_OF_STATE = frozenset({
    'perfectGas', 'PengRobinsonGas', 'perfectFluid', 'adiabaticPerfectFluid', 'rPolynomial',
})


def _machNumberIfDefined() -> list[Field]:
    """[MACH_NUMBER] when every fluid region's thermo is compressible, else [].

    The equation of state is the one the case WRITES: `_constructFluid` is the
    thermophysicalProperties writer, which (for example) turns a constant-density
    gas into perfectGas in a compressible flow. A multiphase case is never
    offered Mach -- its thermos are per phase (`physicalProperties.<phase>`), so
    MachNo finds no `physicalProperties` and writes nothing.
    """
    if ModelsDB.anyMultiphaseRegion():
        return []

    from foamflow.openfoam.constant.thermophysical_properties import _constructFluid

    fluids = [rname for rname in coredb.CoreDB().getRegions()
              if MaterialDB.isFluid(RegionDB.getMaterial(rname))]
    if not fluids:
        return []

    for rname in fluids:
        try:
            eos = (_constructFluid(rname).get('thermoType') or {}).get('equationOfState')
        except Exception as e:  # the writer refuses what it cannot write; offer nothing then
            logger.debug(f'Mach number not offered: region {rname!r} thermo not built: {e}')
            return []
        if eos not in MACH_EQUATIONS_OF_STATE:
            return []

    return [MACH_NUMBER]

# --------------------------------------------------------------------------- #
# W3-P2: multiphaseEuler offers its collateral fields per phase.
#
# Which ones, from the v13 sources (src/functionObjects/field):
# - Q, vorticity (fieldExpression `field`/`result`), wallShearStress and yPlus
#   (`phase`, result <type>.<phase>): per MOVING phase -- a stationary phase
#   has no velocity of its own.
# - Celsius Temperature (`subtract` T.<phase> - 273.15 K): per phase, where the
#   energy model is on (as for a single-phase case).
# - wallHeatFlux (`phase`): per THERMAL phase only; an isothermal phase model
#   constructs no thermophysicalTransport.<phase> ("Unable to find
#   thermophysicalTransportModel thermophysicalTransport.liquid" on I12).
# Not offered on multiphaseEuler, because no single-velocity/single-density
# quantity exists there: Total Pressure (pressure FO: p + 0.5 rho |U|^2 with one
# rho and one U), Age (one phi and rho, no phase fraction), Heat Transfer
# Coefficient (wallHeatTransferCoeff reads the single `physicalProperties`
# thermo) and Mach Number (already never offered on a multiphase case).
# --------------------------------------------------------------------------- #
_PHASE_MOVING_COLLATERALS = (Q, VORTICITY, WALL_SHEAR_STRESS, WALL_Y_PLUS)


def _writtenEulerPhaseTypes(rname: str) -> dict:
    """{phase name: phase model type} from the case's written phaseProperties;
    {} when it cannot be read (no case yet, not written)."""
    try:
        from pathlib import Path
        from PyFoam.RunDictionary.ParsedParameterFile import ParsedParameterFile
        from foamflow.openfoam.file_system import FileSystem

        path = Path(FileSystem.caseRoot()) / 'constant' / rname / 'phaseProperties'
        if not path.is_file():
            return {}
        parsed = ParsedParameterFile(str(path), doMacroExpansion=False)
        out = {}
        for name in parsed.content.get('phases', []):
            entry = parsed.content.get(str(name))
            if hasattr(entry, 'get') and entry.get('type'):
                out[str(name)] = str(entry.get('type'))
        return out
    except Exception as e:  # noqa: BLE001 -- the fallback below is the answer then
        logger.debug(f'phaseProperties of region {rname!r} not read: {e}')
        return {}


def eulerPhaseKinds(rname: str) -> list[tuple[str, str, bool, bool]]:
    """[(material id, phase name, moving, thermal)] of a multiphaseEuler region.

    The phase model types come from the written phaseProperties (stationary /
    isothermal in the type name); without it every phase counts as moving and
    as thermal exactly when the energy model is on."""
    mids = [m for m in [RegionDB.getMaterial(rname)] + RegionDB.getSecondaryMaterials(rname) if m]
    types = _writtenEulerPhaseTypes(rname)
    energyOn = ModelsDB.isEnergyModelOn()
    out = []
    for mid in mids:
        name = MaterialDB.getOpenfoamName(mid)
        phaseType = types.get(name)
        if phaseType is None:
            moving, thermal = True, energyOn
        else:
            moving = 'Stationary' not in phaseType
            thermal = energyOn and 'Isothermal' not in phaseType
        out.append((str(mid), name, moving, thermal))
    return out


def phaseCollateralFields() -> list:
    from foamflow.base.field import PhaseCollateralField

    fields = []
    energyOn = ModelsDB.isEnergyModelOn()
    for rname in coredb.CoreDB().getRegions():
        if not RegionDB.getRegionProperties(rname).isFluid():
            continue
        for mid, _, moving, thermal in eulerPhaseKinds(rname):
            candidates = []
            if moving:
                candidates.extend(_PHASE_MOVING_COLLATERALS)
            if energyOn:
                candidates.append(CELSIUS_TEMPERATURE)
            if thermal:
                candidates.append(WALL_HEAT_FLUX)
            for base in candidates:
                field = PhaseCollateralField(base, mid)
                if field not in fields:
                    fields.append(field)
    return fields


_getSolverFieldNamePredefined = getSolverFieldName


def getSolverFieldName(field: Field) -> str:  # noqa: F811
    from foamflow.base.field import PhaseCollateralField

    if isinstance(field, PhaseCollateralField):
        return f'{SOLVER_FIELDS[field.base]}.{MaterialDB.getOpenfoamName(field.mid)}'
    return _getSolverFieldNamePredefined(field)


_getAvailableFieldsSinglePhase = getAvailableFields


def getAvailableFields(includeCoordinate=False) -> list[Field]:  # noqa: F811
    fields = _getAvailableFieldsSinglePhase(includeCoordinate)
    if not ModelsDB.anyEulerEulerRegion():
        return fields

    at = next((i for i, f in enumerate(fields) if isinstance(f, CollateralField)), len(fields))
    kept = [f for f in fields if not isinstance(f, CollateralField)]
    at = len([f for f in fields[:at] if not isinstance(f, CollateralField)])
    return kept[:at] + phaseCollateralFields() + kept[at:]


# --------------------------------------------------------------------------- #
# W3-P2: multiphaseEuler offers its BASIC fields per phase too.
#
# v13 multiphaseEuler registers no mixture U, T or turbulence fields: each phase
# has U.<phase> (not a stationary phase), T.<phase> (every phase thermo, also
# isothermal ones) and, where its momentumTransport.<phase> model has them,
# k.<phase>, omega.<phase>, nut.<phase>, alphat.<phase>, ...; p and p_rgh are
# shared and stay as they are, alpha.<phase> already is per phase.
# Density is not offered on multiphaseEuler: rhoThermo.C:41-45 registers
# rho.<phase> NO_WRITE, so no result file ever holds it.
# The turbulence fields of a phase are the ones the case's 0 directory holds
# for it; without a readable 0 directory every moving phase is offered the
# region-wide selection.
# --------------------------------------------------------------------------- #
_PHASE_SHARED_BASICS = (PRESSURE, COORDINATE)


def _writtenInitialFieldNames(rname: str):
    """Names in <case>/0[/<region>], or None when there is no such directory."""
    try:
        from pathlib import Path
        from foamflow.openfoam.file_system import FileSystem

        path = Path(FileSystem.caseRoot()) / '0'
        if rname:
            path = path / rname
        if not path.is_dir():
            return None
        return {p.name for p in path.iterdir() if p.is_file()}
    except Exception as e:  # noqa: BLE001 -- the fallback is the answer then
        logger.debug(f'0 directory of region {rname!r} not read: {e}')
        return None


def phaseBasicFields(base, region=None) -> list:
    """The per-phase fields standing for the plain basic field `base` on a
    multiphaseEuler case; [] when it has no per-phase form there."""
    from foamflow.base.field import PhaseBasicField

    if base == DENSITY or not isinstance(base, BasicField):
        return []
    fields = []
    for rname in ([region] if region is not None else coredb.CoreDB().getRegions()):
        if not RegionDB.getRegionProperties(rname).isFluid() or not _eulerRegionOrOnly(rname):
            continue
        written = _writtenInitialFieldNames(rname)
        for mid, name, moving, _ in eulerPhaseKinds(rname):
            if base == VELOCITY:
                offered = moving
            elif base == TEMPERATURE:
                offered = ModelsDB.isEnergyModelOn()
            elif written is not None:
                offered = f'{SOLVER_FIELDS[base]}.{name}' in written
            else:
                offered = moving
            field = PhaseBasicField(base, mid)
            if offered and field not in fields:
                fields.append(field)
    return fields


def perPhaseDefault(field):
    """A configuration default such as Graphic.field = VELOCITY, on a
    multiphaseEuler case: the first phase field standing for it (the field
    itself when there is none or the case is not Euler)."""
    try:
        from foamflow.base.field import PhaseBasicField
        if (isinstance(field, BasicField) and not isinstance(field, PhaseBasicField)
                and field not in _PHASE_SHARED_BASICS and ModelsDB.anyEulerEulerRegion()):
            fields = phaseBasicFields(field)
            if fields:
                return fields[0]
    except Exception as e:  # noqa: BLE001 -- no database yet: keep the default
        logger.debug(f'per-phase default for {field!r} not resolved: {e}')
    return field


_getSolverFieldNameNoPhaseBasic = getSolverFieldName


def getSolverFieldName(field: Field) -> str:  # noqa: F811
    from foamflow.base.field import PhaseBasicField

    if isinstance(field, PhaseBasicField):
        return f'{SOLVER_FIELDS[field.base]}.{MaterialDB.getOpenfoamName(field.mid)}'
    return _getSolverFieldNameNoPhaseBasic(field)


_getAvailableFieldsNoPhaseBasic = getAvailableFields


def getAvailableFields(includeCoordinate=False) -> list[Field]:  # noqa: F811
    from foamflow.base.field import PhaseBasicField

    fields = _getAvailableFieldsNoPhaseBasic(includeCoordinate)
    if ModelsDB.anyMultiphaseRegion():
        # alpha.<material> exists only for the phases of a region; getAvailableFlowFields
        # lists every non-solid material of the database (alpha.air on I12, never written).
        used = _regionPhaseMaterials()
        fields = [f for f in fields if not isinstance(f, PhaseField) or str(f.codeName) in used]
    if not ModelsDB.anyEulerEulerRegion():
        return fields

    out = []
    for f in fields:
        if (isinstance(f, BasicField) and not isinstance(f, PhaseBasicField)
                and f not in _PHASE_SHARED_BASICS):
            out.extend(g for g in ([f] if _anyNonEulerRegion() else []) + phaseBasicFields(f) if g not in out)
        else:
            out.append(f)
    return out

def _regionPhaseMaterials() -> set:
    used = set()
    for rname in coredb.CoreDB().getRegions():
        used.update(str(m) for m in [RegionDB.getMaterial(rname)]
                    + list(RegionDB.getSecondaryMaterials(rname)) if m)
    return used

# W4 REP D-1: static pressure p, offered next to PRESSURE (= p_rgh) on a p_rgh
# module.  getAvailableFields() is unchanged (monitors / graphics own their lists);
# the report surfaces read reportFields().
from foamflow.base.field import STATIC_PRESSURE  # noqa: E402

SOLVER_FIELDS[STATIC_PRESSURE] = 'p'
_PHASE_SHARED_BASICS = _PHASE_SHARED_BASICS + (STATIC_PRESSURE,)


def reportFields(includeCoordinate=False) -> list[Field]:
    """getAvailableFields() plus STATIC_PRESSURE right after PRESSURE when the
    case solves p_rgh (PRESSURE then reads p_rgh, so p needs its own token)."""
    fields = list(getAvailableFields(includeCoordinate))
    if PRESSURE in fields and STATIC_PRESSURE not in fields and coredb.loaded():
        try:
            prgh = usePrgh()
        except Exception as e:  # noqa: BLE001
            logger.debug(f'usePrgh check failed, no static pressure token: {e}')
            prgh = False
        if prgh:
            fields.insert(fields.index(PRESSURE) + 1, STATIC_PRESSURE)
    return fields


# W4-GFX-D9: OpenFOAM 13's Lambda2 function object writes the field ``Lambda2``.
# At the end of the file so the lines the register cites stay put.
from foamflow.base.field import LAMBDA2  # noqa: E402

SOLVER_FIELDS[LAMBDA2] = 'Lambda2'


# W4-GFX B1: an expression output field reads the file its expression writes
# (expression_field_name: the pinned fieldName, else the sanitised label).
# At the end of the file so the lines the register cites stay put.
from foamflow.base.field import ExpressionField  # noqa: E402

_getSolverFieldNameNoExpression = getSolverFieldName


def getSolverFieldName(field: Field) -> str:  # noqa: F811
    if isinstance(field, ExpressionField):
        x = field.expression
        if x is None:
            raise LookupError(f'expression {field.expressionUuid} does not exist')
        from foamflow.openfoam.function_objects.expression_resolver import expression_field_name
        return expression_field_name(x)
    return _getSolverFieldNameNoExpression(field)


# P3 G-09: the radiation fields, offered for the radiation model that writes
# them (energy on).  At the end of the file so the lines the register cites
# stay put.  They are mixture fields, so a multiphaseEuler case does not split
# them per phase.
from foamflow.base.field import (  # noqa: E402
    EMITTED_RADIATIVE_FLUX, INCIDENT_RADIATION, INCIDENT_RADIATIVE_FLUX, RADIATIVE_HEAT_FLUX)

SOLVER_FIELDS[INCIDENT_RADIATION] = 'G'
SOLVER_FIELDS[RADIATIVE_HEAT_FLUX] = 'qr'
SOLVER_FIELDS[INCIDENT_RADIATIVE_FLUX] = 'qin'
SOLVER_FIELDS[EMITTED_RADIATIVE_FLUX] = 'qem'
_PHASE_SHARED_BASICS = _PHASE_SHARED_BASICS + (
    INCIDENT_RADIATION, RADIATIVE_HEAT_FLUX, INCIDENT_RADIATIVE_FLUX, EMITTED_RADIATIVE_FLUX)


def radiationFields() -> list:
    """The radiation fields the case's radiation model writes ([] when off)."""
    from foamflow.coredb.models_db import RadiationModel
    try:
        if not ModelsDB.isEnergyModelOn():
            return []
        model = ModelsDB.getRadiationModel()
    except Exception as e:  # noqa: BLE001 -- no database: no radiation
        logger.debug(f'radiation model unavailable: {e}')
        return []
    if model == RadiationModel.FVDOM:
        return [INCIDENT_RADIATION, RADIATIVE_HEAT_FLUX, INCIDENT_RADIATIVE_FLUX, EMITTED_RADIATIVE_FLUX]
    if model == RadiationModel.P1:
        return [INCIDENT_RADIATION, RADIATIVE_HEAT_FLUX]
    if model == RadiationModel.VIEW_FACTOR:
        return [RADIATIVE_HEAT_FLUX]
    return []


_getAvailableFieldsNoRadiation = getAvailableFields


def getAvailableFields(includeCoordinate=False) -> list[Field]:  # noqa: F811
    fields = _getAvailableFieldsNoRadiation(includeCoordinate)
    return fields + [f for f in radiationFields() if f not in fields]


# P4 gfxb GFX-22: the swirl / helicity files vortex_measures writes.
from foamflow.base.field import HELICITY, NORMALISED_HELICITY, SWIRLING_STRENGTH  # noqa: E402

for _f in (SWIRLING_STRENGTH, HELICITY, NORMALISED_HELICITY):
    SOLVER_FIELDS[_f] = _f.codeName
del _f


def _anyNonEulerRegion() -> bool:
    """MRMP: a region that does not run multiphaseEuler exists (a solid, a single-phase or VoF fluid);
    its plain U/T/k... are written next to the Euler region's per-phase ones, so both are offered."""
    try:
        return any(not RegionDB.isEulerEulerRegion(r) for r in coredb.CoreDB().getRegions())
    except Exception as e:  # noqa: BLE001 -- no database yet
        logger.debug(f'region list not resolved: {e}')
        return False


def _eulerRegionOrOnly(rname) -> bool:
    """MRMP (FF-0841): per-phase basic fields exist only in a multiphaseEuler region; a
    single-region case keeps its one region (the caller already checked the case is Euler)."""
    if len(coredb.CoreDB().getRegions()) <= 1:
        return True
    return RegionDB.isEulerEulerRegion(rname)


# --------------------------------------------------------------------------- #
# AB1.C2-FIX2 F3 (owner decision 3, 2026-12-06): a region solved by
# solidDisplacement writes D, sigma, sigmaEq and T (v13 solidDisplacement.C
# :81-91, :251-285; T is the constSolidThermo field, MUST_READ and AUTO_WRITE);
# it writes no U, p or turbulence field.  Its Results fields are Displacement
# (D) and Equivalent Stress (sigmaEq), plus Temperature when thermalStress is
# on (T is solved only then, solidDisplacement.C:160-176; with it off T is the
# unchanged initial field).  sigma (symmTensor) waits for tensor components
# (NEW-F3-2).  A case whose every region is structural offers only these; a
# multi-region case with fluid regions offers both, and a caller that names a
# region (the graphic's region) gets that region's list.  Checked on v13 
# (v13 13-18870c24d21c): plateHole (thermalStress no) wrote D T sigma sigmaEq;
# I49 solid (thermalStress yes) wrote D D_0 T sigma sigmaEq.
# At the end of the file so the lines the register cites stay put.
# --------------------------------------------------------------------------- #
from foamflow.base.field import DISPLACEMENT, EQUIVALENT_STRESS, STRUCTURAL_FIELDS  # noqa: E402

SOLVER_FIELDS[DISPLACEMENT] = 'D'
SOLVER_FIELDS[EQUIVALENT_STRESS] = 'sigmaEq'


def structuralRegions() -> list:
    """The regions that run solidDisplacement ('' for a single-region structural
    case); [] when none does or no project is loaded."""
    try:
        from foamflow.openfoam.solver import is_structural_solid
        if not coredb.loaded():
            return []
        if not RegionDB.isMultiRegion():
            return [r for r in coredb.CoreDB().getRegions()[:1] if is_structural_solid()]
        return [r for r in coredb.CoreDB().getRegions() if is_structural_solid(r)]
    except Exception as e:  # noqa: BLE001 -- no solver resolvable: no structural region
        logger.debug(f'structural regions not resolved: {e}')
        return []


def _structuralThermalStress(rname) -> bool:
    from foamflow.coredb.structural_db import StructuralDB
    try:
        return bool(StructuralDB.isThermalStressEnabled(rname if RegionDB.isMultiRegion() else None))
    except Exception as e:  # noqa: BLE001
        logger.debug(f'thermal stress of region {rname!r} not read: {e}')
        return False


def structuralFields(regions, includeCoordinate=False) -> list:
    """The Results fields of the structural ``regions``: [Coordinate,] D, sigmaEq,
    and T when one of them has thermal stress on."""
    fields = [COORDINATE] if includeCoordinate else []
    fields.extend(STRUCTURAL_FIELDS)
    if any(_structuralThermalStress(r) for r in regions):
        fields.append(TEMPERATURE)
    return fields


_getAvailableFieldsNoStructural = getAvailableFields


def getAvailableFields(includeCoordinate=False, region=None) -> list[Field]:  # noqa: F811
    """``region`` None: the case's fields; a region name: the fields that region
    writes (the structural split only, the other lists stay case-wide)."""
    structural = structuralRegions()
    if not structural:
        return _getAvailableFieldsNoStructural(includeCoordinate)
    regions = list(coredb.CoreDB().getRegions())
    if region is not None and region != '' and region in regions:
        if region in structural:
            return structuralFields([region], includeCoordinate)
        return _getAvailableFieldsNoStructural(includeCoordinate)
    if len(structural) >= len(regions):
        return structuralFields(structural, includeCoordinate)
    fields = _getAvailableFieldsNoStructural(includeCoordinate)
    return fields + [f for f in structuralFields(structural) if f not in fields]


_perPhaseDefaultNoStructural = perPhaseDefault


def perPhaseDefault(field):  # noqa: F811
    """On a case whose every region is structural the Velocity default (Graphic
    field and vector field) becomes Displacement: no U is written there."""
    field = _perPhaseDefaultNoStructural(field)
    try:
        if field == VELOCITY:
            structural = structuralRegions()
            if structural and len(structural) >= len(coredb.CoreDB().getRegions()):
                return DISPLACEMENT
    except Exception as e:  # noqa: BLE001 -- no database yet: keep the default
        logger.debug(f'structural default for {field!r} not resolved: {e}')
    return field


_reportFieldsWithEquivalentStress = reportFields


def reportFields(includeCoordinate=False) -> list[Field]:  # noqa: F811
    """reportFields feeds the function objects (monitors, function-object reports,
    quantities).  sigmaEq is not offered there: v13 builds it as a local field in
    solidDisplacement::postSolve (solidDisplacement.C:269-284), writes it and
    destroys it at the end of postSolve, so a function object executed after
    that cannot find it.  The Results graphics read it from its file
    (getAvailableFields keeps it)."""
    return [f for f in _reportFieldsWithEquivalentStress(includeCoordinate) if f != EQUIVALENT_STRESS]


# GW.7 n2: the fields XiFluid writes.  b always (PsiuMulticomponentThermo.C:179 AUTO_WRITE; the tutorials monitor
# cellMin(b)); Su with the linearEquilibrium and transport models (linearEquilibrium_SuModel.C:64,
# transport_SuModel.C:72) and Xi with the transport model (transport.C:74).  The other models keep Su / Xi in
# memory only (SuModel.C, XiModel.C: NO_WRITE): a graphic or a report would have no file to read.
from foamflow.base.field import FLAME_WRINKLING, LAMINAR_FLAME_SPEED, REGRESS_VARIABLE  # noqa: E402

SOLVER_FIELDS[REGRESS_VARIABLE] = 'b'
SOLVER_FIELDS[LAMINAR_FLAME_SPEED] = 'Su'
SOLVER_FIELDS[FLAME_WRINKLING] = 'Xi'


def premixedFields(region=None) -> list:
    """The premixed-combustion fields the case (or ``region``) writes; [] when nothing runs XiFluid."""
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
    from foamflow.openfoam.function_objects.case_density import caseSolverModule
    if not coredb.loaded():
        return []
    regions = [region] if region else coredb.CoreDB().getRegions()
    if not any(caseSolverModule(r) == 'XiFluid' for r in regions):
        return []
    model = SpeciesCombustionModelDB.getPremixedXiParams()
    return ([REGRESS_VARIABLE]
            + ([LAMINAR_FLAME_SPEED] if model.get('suModel') in ('linearEquilibrium', 'transport') else [])
            + ([FLAME_WRINKLING] if model.get('xiModel') == 'transport' else []))


_getAvailableFieldsNoPremixed = getAvailableFields


def getAvailableFields(includeCoordinate=False, region=None) -> list[Field]:  # noqa: F811
    fields = _getAvailableFieldsNoPremixed(includeCoordinate, region)
    return fields + [f for f in premixedFields(region) if f not in fields]


# --------------------------------------------------------------------------- #
# R11.14 lane E (FF-1114h, closes NEW-F3-2): the stress tensor sigma of a
# solidDisplacement region is offered as its six components and its magnitude
# (base.field.STRESS_COMPONENT_FIELDS; names as v13's components / mag function
# objects make them: sigmaxx .. sigmaxz, mag(sigma)).
# - Results graphics (contours, iso-surfaces, clips, scaffolds): getAvailableFields
#   lists them after sigmaEq; the reader output carries the arrays
#   (base.tensor_components.addComponentArrays after every reader Update).
# - Results reports (foamPostProcess on the written times): postProcessReportFields
#   lists them and sigmaEq; foamPostProcess reads sigma / sigmaEq from their files
#   (foamPostProcess.C:142-147) and the report adds the components / mag object.
# - Run-time monitors and function objects: not offered (reportFields drops them,
#   as it drops sigmaEq).  v13 builds sigma and sigmaEq as local fields inside
#   solidDisplacement::postSolve at write times only (solidDisplacement.C:249-285)
#   and destroys them before any function object runs, so a components, mag,
#   volFieldValue, surfaceFieldValue or probes object finds no sigma.
# At the end of the file so the lines the register cites stay put.
# --------------------------------------------------------------------------- #
from foamflow.base.field import STRESS_COMPONENT_FIELDS, SymmTensorComponentField  # noqa: E402

for _f in STRESS_COMPONENT_FIELDS:
    SOLVER_FIELDS[_f] = _f.solverName
del _f

#: the fields v13 writes only inside solidDisplacement::postSolve (no run-time function object sees them)
POST_SOLVE_ONLY_FIELDS = (EQUIVALENT_STRESS,) + STRESS_COMPONENT_FIELDS

POST_SOLVE_ONLY_REASON = (
    'v13 solidDisplacement builds sigma and sigmaEq only at write times, as local fields inside postSolve '
    '(solidDisplacement.C:249-285), and destroys them before any function object runs, so a run-time monitor '
    'or function object cannot read them. Use a Results report or a contour on a written time instead '
    '(foamPostProcess reads them from their files).')


def isPostSolveOnly(name_or_field) -> bool:
    """True for a post-solve-only field, its code name, its solver name or the tensor 'sigma' itself."""
    if isinstance(name_or_field, Field):
        return name_or_field in POST_SOLVE_ONLY_FIELDS
    name = str(name_or_field or '')
    if name in ('sigma',):
        return True
    return any(name in (f.codeName, SOLVER_FIELDS.get(f)) for f in POST_SOLVE_ONLY_FIELDS)


def structuralFields(regions, includeCoordinate=False) -> list:  # noqa: F811
    """The Results fields of the structural ``regions``: [Coordinate,] D, sigmaEq,
    the components and magnitude of sigma, and T when one of them has thermal stress on."""
    fields = [COORDINATE] if includeCoordinate else []
    fields.extend(STRUCTURAL_FIELDS)
    fields.extend(STRESS_COMPONENT_FIELDS)
    if any(_structuralThermalStress(r) for r in regions):
        fields.append(TEMPERATURE)
    return fields


def postProcessReportFields(includeCoordinate=False) -> list[Field]:
    """The Results report list (reports run foamPostProcess on written times): reportFields
    plus the post-solve-only fields of the structural regions (sigmaEq, sigma components)."""
    return _reportFieldsWithEquivalentStress(includeCoordinate)


_reportFieldsWithPostSolveFields = reportFields


def reportFields(includeCoordinate=False) -> list[Field]:  # noqa: F811
    """reportFields without any post-solve-only field (see POST_SOLVE_ONLY_REASON)."""
    return [f for f in _reportFieldsWithPostSolveFields(includeCoordinate) if f not in POST_SOLVE_ONLY_FIELDS]


def symmTensorReportFunctions(field, rname) -> dict:
    """The function objects a foamPostProcess report runs before it reads ``field`` when that is a
    symmTensor component: ``components`` or ``mag`` of the tensor, else {}."""
    if not isinstance(field, SymmTensorComponentField):
        return {}
    import re
    from foamflow.base.tensor_components import MAGNITUDE
    tag = re.sub(r'\W', '_', f'{rname or "default"}_{field.tensorSolverName}')
    if field.component == MAGNITUDE:
        from foamflow.openfoam.function_objects.mag import foMagReport
        return {f'mag_{tag}': foMagReport(field.tensorSolverName, rname)}
    from foamflow.openfoam.function_objects.components import foComponentsReport
    return {f'components_{tag}': foComponentsReport(field.tensorSolverName, rname)}


def structuralRegionRefusal(field, rname) -> str:
    """'' when ``rname`` writes ``field``; else why not (a post-solve-only field read on a region
    that does not run solidDisplacement)."""
    if field not in POST_SOLVE_ONLY_FIELDS:
        return ''
    structural = [r or '' for r in structuralRegions()]
    if (rname or '') in structural:
        return ''
    return (f'{field.text} is written only by a region solved by solidDisplacement '
            f'({", ".join(r or "default region" for r in structural) or "none in this case"}); '
            f'region {rname or "default region"!r} does not write it.')


# --------------------------------------------------------------------------- #
# R11.15 t3 (FF-1117n..r): offer the fields v13 writes that had no field id, derived from the
# configured physics (base.field documents the ids):
# - FF-1117n multiphaseEuler: every phase has alpha.<phase>, a stationary (solid-material) phase too
#   (phaseModel.C constructs alpha MUST_READ AUTO_WRITE for every phase; bed tutorial 0/alpha.solid).
# - FF-1117n multiphaseEuler: a phase whose material is a mixture writes <specie>.<phase> for each of
#   its species (one multicomponent thermo per phase; bubbleColumnEvaporatingDissolving 0/air.gas,
#   water.gas).
# - FF-1117o multiphaseEuler: IATE writes d.<phase> and kappai.<phase> (IATE.C:71-94), velocityGroup
#   writes d.<phase> (velocityGroup.C:151-159); the other diameter models register no d field.
# - FF-1117o incompressibleDenseParticleFluid: the carrier fields are U.<c>, alpha.<c> and the
#   carrier's turbulence fields k.<c>, nut.<c> ... (incompressibleDenseParticleFluid.C:116-185,
#   cyclone tutorial 0/U.air k.air nut.air); no plain U / k / nut exists there.
# - FF-1117p kkLOmega writes kt (kkLOmega.C:282-290), named 'basic:turbulentKineticEnergyKt'.
# - FF-1117p the Qdot function object (a Qdot monitor) writes Qdot, or Qdot.<phase> with `phase`
#   (combustionModels/functionObjects/Qdot/Qdot.C:93-108); no solver writes Qdot by itself.
# - FF-1117q a solidificationMelting fvModel writes <name>:alpha1 in its region
#   (fvModels/general/solidificationMelting/solidificationMelting.C:279-288, AUTO_WRITE).
# At the end of the file so the lines the register cites stay put.
# --------------------------------------------------------------------------- #
from foamflow.base.field import (  # noqa: E402
    HEAT_RELEASE_RATE, INTERFACIAL_AREA_DENSITY, SAUTER_DIAMETER, TURBULENT_KINETIC_ENERGY_KT,
    PhaseSpecieField, SolidificationFractionField)

SOLVER_FIELDS[HEAT_RELEASE_RATE] = 'Qdot'
SOLVER_FIELDS[TURBULENT_KINETIC_ENERGY_KT] = 'kt'
SOLVER_FIELDS[SAUTER_DIAMETER] = 'd'
SOLVER_FIELDS[INTERFACIAL_AREA_DENSITY] = 'kappai'

_getSolverFieldNameNoR1115 = getSolverFieldName


def getSolverFieldName(field: Field) -> str:  # noqa: F811
    if isinstance(field, PhaseSpecieField):
        return f'{MaterialDB.getOpenfoamName(field.sid)}.{MaterialDB.getOpenfoamName(field.mid)}'
    if isinstance(field, SolidificationFractionField):
        from foamflow.base.solidification.entry import alpha1_field_name
        return alpha1_field_name(field.modelName)
    return _getSolverFieldNameNoR1115(field)


def _regionsOf(region) -> list:
    regions = list(coredb.CoreDB().getRegions())
    if region is not None and region in regions:
        return [region]
    return regions


def _eulerRegionMaterials(rname) -> list:
    return [str(m) for m in [RegionDB.getMaterial(rname)] + list(RegionDB.getSecondaryMaterials(rname)) if m]


def _writtenEulerDiameterModels(rname: str) -> dict:
    """{phase name: diameterModel} from the written phaseProperties, else from the stored pairs."""
    try:
        from pathlib import Path
        from PyFoam.RunDictionary.ParsedParameterFile import ParsedParameterFile
        from foamflow.openfoam.file_system import FileSystem

        path = Path(FileSystem.caseRoot()) / 'constant' / rname / 'phaseProperties'
        if path.is_file():
            parsed = ParsedParameterFile(str(path), doMacroExpansion=False)
            out = {}
            for name in parsed.content.get('phases', []):
                entry = parsed.content.get(str(name))
                if hasattr(entry, 'get') and entry.get('diameterModel'):
                    out[str(name)] = str(entry.get('diameterModel'))
            return out
    except Exception as e:  # noqa: BLE001 -- the stored pairs are the answer then
        logger.debug(f'phaseProperties diameter models of region {rname!r} not read: {e}')
    out = {}
    try:
        import foamflow.coredb.libdb as xml_         # the helper RegionDB.eulerIATEPhases reads pairs with
        db = coredb.CoreDB()
        base = RegionDB.getXPath(rname) + '/phaseInteractions/interactionModels/eulerEuler/pairs'
        if db.exists(base):
            for pair in db.getElements(base + '/pair'):
                model = (xml_.getText(pair, 'diameterModel') or '').strip()
                dispersed = xml_.getText(pair, 'dispersed')
                if model and dispersed:
                    out[MaterialDB.getOpenfoamName(dispersed)] = model
    except Exception as e:  # noqa: BLE001
        logger.debug(f'stored diameter models of region {rname!r} not read: {e}')
    return out


def eulerExtraFields(region=None) -> list:
    """FF-1117n/o: the multiphaseEuler fields the per-phase lists above leave out."""
    from foamflow.base.field import PhaseBasicField
    from foamflow.base.material.material import MaterialType
    fields = []
    for rname in _regionsOf(region):
        try:
            if not RegionDB.getRegionProperties(rname).isFluid() or not RegionDB.isEulerEulerRegion(rname):
                continue
        except Exception as e:  # noqa: BLE001
            logger.debug(f'region {rname!r} kind not resolved: {e}')
            continue
        mids = _eulerRegionMaterials(rname)
        for mid in mids:                                    # alpha.<phase> of every phase, stationary too
            if PhaseField(mid) not in fields:
                fields.append(PhaseField(mid))
        models = _writtenEulerDiameterModels(rname)
        for mid in mids:
            model = models.get(MaterialDB.getOpenfoamName(mid), '')
            if model in ('IATE', 'velocityGroup'):
                fields.append(PhaseBasicField(SAUTER_DIAMETER, mid))
            if model == 'IATE':
                fields.append(PhaseBasicField(INTERFACIAL_AREA_DENSITY, mid))
        for mid in mids:
            try:
                if MaterialDB.getType(mid) != MaterialType.MIXTURE:
                    continue
            except Exception as e:  # noqa: BLE001
                logger.debug(f'material {mid!r} type not read: {e}')
                continue
            for sid in MaterialDB.getSpecies(mid):
                f = PhaseSpecieField(sid, mid)
                if f not in fields:
                    fields.append(f)
    return fields


_DENSE_CACHE: dict = {}


def denseCarrier(rname='') -> tuple:
    """(material id, phase name) of the carrier of an incompressibleDenseParticleFluid region, or
    (None, None).  The phase name is the one physicalProperties writes as continuousPhaseName.
    Remembered per database and change count (every configuration change bumps it)."""
    try:
        db = coredb.CoreDB()
        key = (id(db), getattr(db, '_configCount', None), rname)
    except Exception:  # noqa: BLE001 -- no database
        return None, None
    # id() is reused once a closed project's database is freed, so the entry also holds a weak
    # reference and is used only while it still names this very database.
    hit = _DENSE_CACHE.get(key) if key[1] is not None else None
    if hit is not None and hit[0]() is db:
        return hit[1]
    found = _denseCarrier(rname)
    try:
        import weakref
        ref = weakref.ref(db)
    except TypeError:  # not weak-referenceable: do not remember
        return found
    if len(_DENSE_CACHE) > 64:
        _DENSE_CACHE.clear()
    _DENSE_CACHE[key] = (ref, found)
    return found


def _denseCarrier(rname='') -> tuple:
    try:
        from foamflow.openfoam.v13.euler_bc_policy import is_dense_particle_carrier, phase_mid
        if not is_dense_particle_carrier(rname=rname):
            return None, None
        from foamflow.base.model.DPM_model import DPMModelManager
        name = 'air'                                           # physical_properties.py default
        props = DPMModelManager.properties()
        if props.enabled and props.clouds:
            name = props.clouds[0].carrier_phase or name
        mid = phase_mid(rname, name) or RegionDB.getMaterial(rname)
        return (str(mid), name) if mid else (None, None)
    except Exception as e:  # noqa: BLE001 -- no solver resolvable: not a dense-particle region
        logger.debug(f'dense carrier of region {rname!r} not resolved: {e}')
        return None, None


def _carrierFieldsOf(fields, mid) -> list:
    """FF-1117o: the dense-particle carrier's fields, per phase: U and the turbulence fields become
    <name>.<carrier>; alpha.<carrier> is added after the pressure."""
    from foamflow.base.field import PhaseBasicField
    perPhase = {VELOCITY, TURBULENT_KINETIC_ENERGY, TURBULENT_DISSIPATION_RATE, SPECIFIC_DISSIPATION_RATE,
                MODIFIED_TURBULENT_VISCOSITY, TURBULENT_VISCOSITY, REYNOLDS_STRESS, VELOCITY_VARIANCE,
                ELLIPTIC_RELAXATION_FACTOR, LAMINAR_KINETIC_ENERGY, TURBULENT_KINETIC_ENERGY_KT}
    out = []
    for f in fields:
        if f in perPhase and not isinstance(f, PhaseBasicField):
            out.append(PhaseBasicField(f, mid))
        else:
            out.append(f)
    alpha = PhaseField(mid)
    if alpha not in out:
        at = out.index(PRESSURE) + 1 if PRESSURE in out else 0
        out.insert(at, alpha)
    return out


def qdotFields() -> list:
    """FF-1117p: Qdot / Qdot.<phase> of every configured Qdot function-object monitor."""
    from foamflow.base.field import PhaseBasicField
    try:
        if not coredb.loaded():
            return []
        from foamflow.base.monitor.monitor import MonitorManager
        monitors = MonitorManager.getFunctionObjectMonitors()
    except Exception as e:  # noqa: BLE001 -- no monitors readable: none
        logger.debug(f'function object monitors not read: {e}')
        return []
    fields = []
    for m in monitors:
        if m.functionObjectKey != 'Qdot':
            continue
        phase = str(((m.options or {}).get('params') or {}).get('phase') or '').strip()
        if not phase:
            f = HEAT_RELEASE_RATE
        else:
            from foamflow.openfoam.v13.euler_bc_policy import phase_mid
            mid = next((phase_mid(r, phase) for r in coredb.CoreDB().getRegions() if phase_mid(r, phase)), None)
            if mid is None:
                continue
            f = PhaseBasicField(HEAT_RELEASE_RATE, mid)
        if f not in fields:
            fields.append(f)
    return fields


def solidificationFields(region=None) -> list:
    """FF-1117q: <name>:alpha1 of the enabled solidificationMelting entries of the region(s)."""
    try:
        from foamflow.coredb.solidification_db import SolidificationDB
        entries = SolidificationDB.entries()
    except Exception as e:  # noqa: BLE001
        logger.debug(f'solidification entries not read: {e}')
        return []
    regions = _regionsOf(region)
    return [SolidificationFractionField(e.name) for e in entries
            if e.enabled and (e.region or '') in [r or '' for r in regions]]


def _hasKt() -> bool:
    try:
        from foamflow.openfoam.v13.turbulence_fields import get_turbulence_fields
        return 'kt' in get_turbulence_fields(TurbulenceModelsDB.getModelKey(),
                                             energy_on=ModelsDB.isEnergyModelOn())
    except Exception as e:  # noqa: BLE001
        logger.debug(f'turbulence fields not resolved: {e}')
        return False


_getAvailableFieldsNoR1115 = getAvailableFields


def getAvailableFields(includeCoordinate=False, region=None) -> list[Field]:  # noqa: F811
    fields = _getAvailableFieldsNoR1115(includeCoordinate, region)
    if not coredb.loaded():
        return fields
    try:
        if _hasKt() and not ModelsDB.anyEulerEulerRegion() and TURBULENT_KINETIC_ENERGY_KT not in fields:
            at = fields.index(TURBULENT_KINETIC_ENERGY) + 1 if TURBULENT_KINETIC_ENERGY in fields else len(fields)
            fields.insert(at, TURBULENT_KINETIC_ENERGY_KT)
        mid, _name = denseCarrier(region if region is not None else (coredb.CoreDB().getRegions() or [''])[0])
        if mid is not None:
            fields = _carrierFieldsOf(fields, mid)
        if ModelsDB.anyEulerEulerRegion():
            extra = eulerExtraFields(region)
            lastPhase = max((i for i, f in enumerate(fields) if isinstance(f, PhaseField)), default=None)
            at = len(fields) if lastPhase is None else lastPhase + 1
            new = [f for f in extra if f not in fields]
            fields = fields[:at] + new + fields[at:]
        fields += [f for f in qdotFields() + solidificationFields(region) if f not in fields]
    except Exception as e:  # noqa: BLE001 -- the configured list stays as it was
        logger.warning(f'R11.15 field offer not completed: {e}')
    return fields


_perPhaseDefaultNoDense = perPhaseDefault


def perPhaseDefault(field):  # noqa: F811
    """FF-1117o: on a dense-particle case the Velocity default is the carrier's U.<c>."""
    field = _perPhaseDefaultNoDense(field)
    try:
        from foamflow.base.field import PhaseBasicField
        if field == VELOCITY and coredb.loaded():
            mid, _name = denseCarrier((coredb.CoreDB().getRegions() or [''])[0])
            if mid is not None:
                return PhaseBasicField(VELOCITY, mid)
    except Exception as e:  # noqa: BLE001
        logger.debug(f'dense default for {field!r} not resolved: {e}')
    return field


def writtenOnlyFields(region=None) -> list:
    """FF-1117p: Results fields read from what is on disk although nothing configured writes them
    now (a Qdot file left by a run whose Qdot monitor was later removed).  The newest time
    directory that holds any field is looked at, in the case and in processor0."""
    try:
        from pathlib import Path
        from foamflow.base.field_files import hasField
        from foamflow.openfoam.file_system import FileSystem
        root = FileSystem.caseRoot()
        if root is None:
            return []
        out = []
        for rname in ([region] if region else list(coredb.CoreDB().getRegions()) or ['']):
            for base in (Path(root), Path(root) / 'processor0'):
                if not base.is_dir():
                    continue
                times = sorted((p for p in base.iterdir() if p.is_dir() and _isTime(p.name)),
                               key=lambda p: float(p.name), reverse=True)
                for t in times[:2]:
                    d = t / rname if rname else t
                    if hasField(d, 'Qdot') and HEAT_RELEASE_RATE not in out:
                        out.append(HEAT_RELEASE_RATE)
        return out
    except Exception as e:  # noqa: BLE001 -- nothing readable: nothing extra
        logger.debug(f'written-only fields not read: {e}')
        return []


def _isTime(text: str) -> bool:
    try:
        float(text)
    except ValueError:
        return False
    return True


_getSolverFieldNameNoDense = getSolverFieldName


def getSolverFieldName(field: Field) -> str:  # noqa: F811
    """FF-1117o: on a dense-particle region the carrier's per-phase fields carry the name
    physicalProperties writes as continuousPhaseName (clouds[0].carrier_phase), which can differ
    from the material's OpenFOAM name (Goldschmidt: material air1, continuousPhaseName air)."""
    from foamflow.base.field import PhaseBasicField
    if isinstance(field, (PhaseBasicField, PhaseField)) and coredb.loaded():
        mid = str(field.mid if isinstance(field, PhaseBasicField) else field.codeName)
        for rname in coredb.CoreDB().getRegions() or ['']:
            cmid, name = denseCarrier(rname)
            if cmid is not None and cmid == mid:
                if isinstance(field, PhaseField):
                    return f'alpha.{name}'
                return f'{SOLVER_FIELDS[field.base]}.{name}'
    return _getSolverFieldNameNoDense(field)


# RG-181: the mesh-quality fields, offered once their files are in a time of the case.
from foamflow.base.field import MESH_QUALITY_FIELDS  # noqa: E402

for _f in MESH_QUALITY_FIELDS:
    SOLVER_FIELDS[_f] = _f.fileName
del _f


def _graphicTimes() -> set:
    try:
        from foamflow.base.graphic.graphics_db import GraphicsDB
        return {str(g.time) for g in GraphicsDB().getVisualReports().values() if getattr(g, 'time', None)}
    except Exception:  # noqa: BLE001 -- no graphics: the newest times only
        return set()


def writtenQualityFields() -> list:
    """The mesh-quality fields written at one of the newest times or at the time of a graphic."""
    from pathlib import Path
    from foamflow.base.field_files import hasField
    from foamflow.openfoam.file_system import FileSystem
    root = FileSystem.caseRoot()
    if root is None:
        return []
    shown, found = _graphicTimes(), set()
    regions = list(coredb.CoreDB().getRegions()) or ['']
    for base in (Path(root), Path(root) / 'processor0'):
        if not base.is_dir():
            continue
        times = sorted((p for p in base.iterdir() if _isTime(p.name)), key=lambda p: float(p.name), reverse=True)
        for t in times[:2] + [p for p in times[2:] if p.name in shown]:
            for rname in regions:
                d = t / rname if rname else t
                found.update(f for f in MESH_QUALITY_FIELDS if f not in found and hasField(d, f.fileName))
    return [f for f in MESH_QUALITY_FIELDS if f in found]


_writtenOnlyFieldsNoQuality = writtenOnlyFields


def writtenOnlyFields(region=None) -> list:  # noqa: F811
    try:
        return _writtenOnlyFieldsNoQuality(region) + writtenQualityFields()
    except Exception as e:  # noqa: BLE001 -- nothing readable: nothing extra
        logger.debug(f'mesh-quality fields not read: {e}')
        return _writtenOnlyFieldsNoQuality(region)
