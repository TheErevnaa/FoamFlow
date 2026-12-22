#!/usr/bin/env python
# -*- coding: utf-8 -*-


from PySide6.QtCore import QCoreApplication

from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.scalar_model_db import UserDefinedScalarsDB
from .constants import FieldCategory, FieldType, VectorComponent


class Field:
    def __init__(self, category: FieldCategory, codeName: str, type_: FieldType):
        self._category = category
        self._codeName = codeName
        self._type = type_

    @property
    def category(self) -> FieldCategory:
        return self._category

    @property
    def codeName(self) -> str:
        return self._codeName

    @property
    def type(self) -> FieldType:
        return self._type

    @property
    def text(self) -> str:
        raise NotImplementedError

    # To make all Field instances with same category and codeName equal
    def __hash__(self):
        return hash((self._category, self._codeName))

    # To make all Field instances with same category and codeName equal
    def __eq__(self, other):
        if other is None:
            return False

        return (self._category, self._codeName) == (other._category, other._codeName)


class GeometryField(Field):
    def __init__(self, codeName: str, type_: FieldType = FieldType.SCALAR):
        super().__init__(FieldCategory.GEOMETRY, codeName, type_)

    @property
    def text(self) -> str:
        return _getPredefinedFieldText(self)

class BasicField(Field):
    def __init__(self, codeName: str, type_: FieldType = FieldType.SCALAR):
        super().__init__(FieldCategory.BASIC, codeName, type_)

    @property
    def text(self) -> str:
        return _getPredefinedFieldText(self)

class CollateralField(Field):
    fields = []

    def __init__(self, codeName: str, type_: FieldType = FieldType.SCALAR):
        super().__init__(FieldCategory.COLLATERAL, codeName, type_)
        self.fields.append(self)

    @property
    def text(self) -> str:
        return _getPredefinedFieldText(self)

class PhaseField(Field):
    def __init__(self, codeName: str):
        super().__init__(FieldCategory.PHASE, codeName, FieldType.SCALAR)

    @property
    def text(self):
        return MaterialDB.getName(self._codeName)


class SpecieField(Field):
    def __init__(self, codeName: str):
        super().__init__(FieldCategory.SPECIE, codeName, FieldType.SCALAR)

    @property
    def text(self) -> str:
        return MaterialDB.getName(self._codeName)


class UserScalarField(Field):
    def __init__(self, codeName: str):
        super().__init__(FieldCategory.USER_SCALAR, codeName, FieldType.SCALAR)

    @property
    def text(self) -> str:
        return UserDefinedScalarsDB.getFieldName(self._codeName)


COORDINATE = GeometryField('Coordinate', FieldType.VECTOR)

PRESSURE   = BasicField('pressure')

VELOCITY = BasicField('Velocity', FieldType.VECTOR)


TURBULENT_KINETIC_ENERGY                = BasicField('turbulentKineticEnergy')
TURBULENT_DISSIPATION_RATE              = BasicField('turbulentDissipationRate')
SPECIFIC_DISSIPATION_RATE               = BasicField('specificDissipationRate')
MODIFIED_TURBULENT_VISCOSITY            = BasicField('modifiedTurbulentViscosity')
INTERMITTENCY                           = BasicField('intermittency')
TRANSITION_ONSET_MOMENTUM_THICKNESS_RE  = BasicField('transitionOnsetMomentumThicknessRe')
TURBULENT_VISCOSITY                     = BasicField('turbulentViscosity')
REYNOLDS_STRESS                         = BasicField('reynoldsStress')
VELOCITY_VARIANCE                       = BasicField('velocityVariance')
ELLIPTIC_RELAXATION_FACTOR              = BasicField('ellipticRelaxationFactor')
Q_FIELD                                 = BasicField('qField')
ZETA_FIELD                              = BasicField('zetaField')
LAMINAR_KINETIC_ENERGY                  = BasicField('laminarKineticEnergy')
TURBULENT_THERMAL_DIFFUSIVITY           = BasicField('turbulentThermalDiffusivity')

TEMPERATURE = BasicField('temperature')
DENSITY =     BasicField('density')

AGE                 = CollateralField('age')
HEAT_TRANSFER_COEFF = CollateralField('heatTransferCoeff')
MACH_NUMBER         = CollateralField('machNumber')
Q                   = CollateralField('Q')
TOTAL_PRESSURE      = CollateralField('totalPressure')
VORTICITY           = CollateralField('vorticity', FieldType.VECTOR)
WALL_HEAT_FLUX      = CollateralField('wallHeatFlux')
WALL_SHEAR_STRESS   = CollateralField('wallShearStress', FieldType.VECTOR)
WALL_Y_PLUS         = CollateralField('wallYPlus')
CELSIUS_TEMPERATURE = CollateralField('celsiusTemperature')


ALL_FIELDS: dict[tuple[FieldCategory, str], Field] = {
    (COORDINATE.category,                   COORDINATE.codeName):                   COORDINATE,
    (PRESSURE.category,                     PRESSURE.codeName):                     PRESSURE,
    (VELOCITY.category,                     VELOCITY.codeName):                     VELOCITY,
    (TURBULENT_KINETIC_ENERGY.category,     TURBULENT_KINETIC_ENERGY.codeName):     TURBULENT_KINETIC_ENERGY,
    (TURBULENT_DISSIPATION_RATE.category,   TURBULENT_DISSIPATION_RATE.codeName):   TURBULENT_DISSIPATION_RATE,
    (SPECIFIC_DISSIPATION_RATE.category,    SPECIFIC_DISSIPATION_RATE.codeName):    SPECIFIC_DISSIPATION_RATE,
    (MODIFIED_TURBULENT_VISCOSITY.category, MODIFIED_TURBULENT_VISCOSITY.codeName): MODIFIED_TURBULENT_VISCOSITY,
    (INTERMITTENCY.category,                INTERMITTENCY.codeName):                INTERMITTENCY,
    (TRANSITION_ONSET_MOMENTUM_THICKNESS_RE.category, TRANSITION_ONSET_MOMENTUM_THICKNESS_RE.codeName): TRANSITION_ONSET_MOMENTUM_THICKNESS_RE,
    (TURBULENT_VISCOSITY.category,          TURBULENT_VISCOSITY.codeName):          TURBULENT_VISCOSITY,
    (REYNOLDS_STRESS.category,              REYNOLDS_STRESS.codeName):              REYNOLDS_STRESS,
    (VELOCITY_VARIANCE.category,            VELOCITY_VARIANCE.codeName):            VELOCITY_VARIANCE,
    (ELLIPTIC_RELAXATION_FACTOR.category,   ELLIPTIC_RELAXATION_FACTOR.codeName):   ELLIPTIC_RELAXATION_FACTOR,
    (Q_FIELD.category,                      Q_FIELD.codeName):                      Q_FIELD,
    (ZETA_FIELD.category,                   ZETA_FIELD.codeName):                   ZETA_FIELD,
    (LAMINAR_KINETIC_ENERGY.category,       LAMINAR_KINETIC_ENERGY.codeName):       LAMINAR_KINETIC_ENERGY,
    (TURBULENT_THERMAL_DIFFUSIVITY.category, TURBULENT_THERMAL_DIFFUSIVITY.codeName): TURBULENT_THERMAL_DIFFUSIVITY,
    (TEMPERATURE.category,                  TEMPERATURE.codeName):                  TEMPERATURE,
    (DENSITY.category,                      DENSITY.codeName):                      DENSITY,
    (AGE.category,                          AGE.codeName):                          AGE,
    (HEAT_TRANSFER_COEFF.category,          HEAT_TRANSFER_COEFF.codeName):          HEAT_TRANSFER_COEFF,
    (MACH_NUMBER.category,                  MACH_NUMBER.codeName):                  MACH_NUMBER,
    (Q.category,                            Q.codeName):                            Q,
    (TOTAL_PRESSURE.category,               TOTAL_PRESSURE.codeName):               TOTAL_PRESSURE,
    (VORTICITY.category,                    VORTICITY.codeName):                    VORTICITY,
    (WALL_HEAT_FLUX.category,               WALL_HEAT_FLUX.codeName):               WALL_HEAT_FLUX,
    (WALL_SHEAR_STRESS.category,            WALL_SHEAR_STRESS.codeName):            WALL_SHEAR_STRESS,
    (WALL_Y_PLUS.category,                  WALL_Y_PLUS.codeName):                  WALL_Y_PLUS,
    (CELSIUS_TEMPERATURE.category,          CELSIUS_TEMPERATURE.codeName):          CELSIUS_TEMPERATURE,
}


def _getPredefinedFieldText(field: Field):
    FIELD_TEXTS = {  # This is created whenever it is called so that translation is updated
        COORDINATE: QCoreApplication.translate('PostField', 'Coordinate'),
        PRESSURE: QCoreApplication.translate('PostField', 'Pressure'),
        VELOCITY: QCoreApplication.translate('PostField', 'Velocity'),
        TURBULENT_KINETIC_ENERGY: QCoreApplication.translate('PostField', 'Turbulent Kinetic Energy'),
        TURBULENT_DISSIPATION_RATE: QCoreApplication.translate('PostField', 'Turbulent Dissipation Rate'),
        SPECIFIC_DISSIPATION_RATE: QCoreApplication.translate('PostField', 'Specific Dissipation Rate'),
        MODIFIED_TURBULENT_VISCOSITY: QCoreApplication.translate('PostField', 'Modified Turbulent Viscosity'),
        INTERMITTENCY: QCoreApplication.translate('PostField', 'Intermittency'),
        TRANSITION_ONSET_MOMENTUM_THICKNESS_RE: QCoreApplication.translate('PostField', 'Transition Onset Momentum Thickness Re'),
        TURBULENT_VISCOSITY: QCoreApplication.translate('PostField', 'Turbulent Viscosity'),
        REYNOLDS_STRESS: QCoreApplication.translate('PostField', 'Reynolds Stress'),
        VELOCITY_VARIANCE: QCoreApplication.translate('PostField', 'Velocity Variance'),
        ELLIPTIC_RELAXATION_FACTOR: QCoreApplication.translate('PostField', 'Elliptic Relaxation Factor'),
        Q_FIELD: QCoreApplication.translate('PostField', 'q Field'),
        ZETA_FIELD: QCoreApplication.translate('PostField', 'zeta Field'),
        LAMINAR_KINETIC_ENERGY: QCoreApplication.translate('PostField', 'Laminar Kinetic Energy'),
        TURBULENT_THERMAL_DIFFUSIVITY: QCoreApplication.translate('PostField', 'Turbulent Thermal Diffusivity'),
        TEMPERATURE: QCoreApplication.translate('PostField', 'Temperature'),
        DENSITY: QCoreApplication.translate('PostField', 'Density'),
        AGE: QCoreApplication.translate('PostField', 'Age'),
        HEAT_TRANSFER_COEFF: QCoreApplication.translate('PostField', 'Heat Transfer Coefficient'),
        MACH_NUMBER: QCoreApplication.translate('PostField', 'Mach Number'),
        Q: QCoreApplication.translate('PostField', 'Q'),
        TOTAL_PRESSURE: QCoreApplication.translate('PostField', 'Total Pressure'),
        VORTICITY: QCoreApplication.translate('PostField', 'Vorticity'),
        WALL_HEAT_FLUX: QCoreApplication.translate('PostField', 'Wall Heat Flux'),
        WALL_SHEAR_STRESS: QCoreApplication.translate('PostField', 'Wall Shear Stress'),
        WALL_Y_PLUS: QCoreApplication.translate('PostField', 'Wall Y Plus'),
        CELSIUS_TEMPERATURE: QCoreApplication.translate('PostField', 'Celsius Temperature'),
    }

    return FIELD_TEXTS[field]


VECTOR_COMPONENT_TEXTS = {
    VectorComponent.MAGNITUDE: QCoreApplication.translate('PostField', 'Magnitude'),
    VectorComponent.X: QCoreApplication.translate('PostField', 'X Component'),
    VectorComponent.Y: QCoreApplication.translate('PostField', 'Y Component'),
    VectorComponent.Z: QCoreApplication.translate('PostField', 'Z Component'),
}


def getFieldInstance(categoryStr: str, codeName: str):
    category = FieldCategory(categoryStr)
    if (category, codeName) in ALL_FIELDS:
        return ALL_FIELDS[(category, codeName)]
    elif category == FieldCategory.PHASE:
        return PhaseField(codeName)
    elif category == FieldCategory.SPECIE:
        return SpecieField(codeName)
    elif category == FieldCategory.USER_SCALAR:
        return UserScalarField(codeName)
    else:
        raise AssertionError

# --------------------------------------------------------------------------- #
# W3-P2: a collateral field of ONE phase of a multiphaseEuler region.
#
# v13 multiphaseEuler has no mixture U or T: every phase has its own U.<phase>
# and T.<phase>, so a collateral field computed from `U` or `T` finds nothing
# ("cannot find fields 1(T)") and every Results calculation on an Euler case
# failed. The field is offered per phase instead; its code name is
# `<collateral code name>.<material id>`, stored like any other collateral field
# (fieldCategory collateral, fieldCodeName free text in the schema).
# Defined at the end of the file so the lines the register cites stay put.
# --------------------------------------------------------------------------- #
class PhaseCollateralField(CollateralField):
    def __init__(self, base: CollateralField, mid: str):
        # Field.__init__, not CollateralField's: CollateralField.fields lists the
        # predefined fields only.
        Field.__init__(self, FieldCategory.COLLATERAL, f'{base.codeName}.{mid}', base.type)
        self._base = base
        self._mid = str(mid)

    @property
    def base(self) -> CollateralField:
        return self._base

    @property
    def mid(self) -> str:
        return self._mid

    @property
    def text(self) -> str:
        return f'{self._base.text} ({MaterialDB.getName(self._mid)})'


_getFieldInstancePredefined = getFieldInstance


def getFieldInstance(categoryStr: str, codeName: str):  # noqa: F811
    category = FieldCategory(categoryStr)
    if category == FieldCategory.COLLATERAL and (category, codeName) not in ALL_FIELDS and '.' in codeName:
        baseName, mid = codeName.rsplit('.', 1)
        base = ALL_FIELDS.get((category, baseName))
        if isinstance(base, CollateralField):
            return PhaseCollateralField(base, mid)
    return _getFieldInstancePredefined(categoryStr, codeName)


# W3-P2: a basic field of one multiphaseEuler phase (U.<phase>, T.<phase>,
# k.<phase>, ...): v13 multiphaseEuler has no mixture U / T / turbulence fields.
class PhaseBasicField(BasicField):
    def __init__(self, base: BasicField, mid: str):
        Field.__init__(self, FieldCategory.BASIC, f'{base.codeName}.{mid}', base.type)
        self._base = base
        self._mid = str(mid)

    @property
    def base(self) -> BasicField:
        return self._base

    @property
    def mid(self) -> str:
        return self._mid

    @property
    def text(self) -> str:
        return f'{self._base.text} ({MaterialDB.getName(self._mid)})'


_getFieldInstanceNoPhaseBasic = getFieldInstance


def getFieldInstance(categoryStr: str, codeName: str):  # noqa: F811
    category = FieldCategory(categoryStr)
    if category == FieldCategory.BASIC and (category, codeName) not in ALL_FIELDS and '.' in codeName:
        baseName, mid = codeName.rsplit('.', 1)
        base = ALL_FIELDS.get((category, baseName))
        if isinstance(base, BasicField):
            return PhaseBasicField(base, mid)
    return _getFieldInstanceNoPhaseBasic(categoryStr, codeName)

# W4 REP D-1: on a p_rgh module (buoyant fluid, VoF, multiphase) PRESSURE stands
# for the SOLVED pressure p_rgh; static pressure p is a distinct field token
# 'basic:staticPressure:'.  The saved token 'basic:pressure:' keeps its old
# meaning (the solved pressure: p on a non-buoyant case, p_rgh on a buoyant one);
# only its label now says which file it reads.
STATIC_PRESSURE = BasicField('staticPressure')
ALL_FIELDS[(STATIC_PRESSURE.category, STATIC_PRESSURE.codeName)] = STATIC_PRESSURE

_getPredefinedFieldTextUnqualified = _getPredefinedFieldText


def _pressureIsPrgh() -> bool:
    try:
        from foamflow.coredb import coredb
        if not coredb.loaded():   # usePrgh() answers True when it cannot tell
            return False
        from foamflow.openfoam.solver import usePrgh
        return bool(usePrgh())
    except Exception:   # no case / no solver yet: the plain label
        return False


def _getPredefinedFieldText(field: Field):  # noqa: F811
    if field == STATIC_PRESSURE:
        return QCoreApplication.translate('PostField', 'Static Pressure (p)')
    if field == PRESSURE and _pressureIsPrgh():
        return QCoreApplication.translate('PostField', 'Pressure (p_rgh)')
    return _getPredefinedFieldTextUnqualified(field)


# --------------------------------------------------------------------------- #
# W4-GFX-D9: the vortex lambda2 field.  OpenFOAM 13's Lambda2 function object
# writes ``Lambda2`` = -lambda2 (positive in vortex cores); the Results vortex
# graphic makes it on demand (foamflow.services.results.vortex_fields), so it
# is not one of the predefined fields the Collateral Fields dialog computes
# (Field.__init__, not CollateralField's, keeps it out of CollateralField.fields).
# Defined at the end of the file so the lines the register cites stay put.
# --------------------------------------------------------------------------- #
class Lambda2Field(CollateralField):
    def __init__(self):
        Field.__init__(self, FieldCategory.COLLATERAL, 'lambda2', FieldType.SCALAR)

    @property
    def text(self) -> str:
        return QCoreApplication.translate('PostField', 'Lambda2 (-λ2)')


LAMBDA2 = Lambda2Field()
ALL_FIELDS[(LAMBDA2.category, LAMBDA2.codeName)] = LAMBDA2


# --------------------------------------------------------------------------- #
# W4-GFX B1: the output field of a saved expression as a graphic field.
#
# Stored like any collateral field (fieldCategory collateral; fieldCodeName is
# free text in the schema) with the code name ``expression:<uuid>``, so the
# graphic follows the EXPRESSION, not its label: the OpenFOAM file name is the
# expression's effective output name (expression_field_name), pinned on the
# first graphic link (D-4, see foamflow/base/graphic/graphic.py).  Field.__init__
# (not CollateralField's) keeps it out of CollateralField.fields: the
# Collateral Fields dialog never computes it; expressions.materialize writes it.
# Defined at the end of the file so the lines the register cites stay put.
# --------------------------------------------------------------------------- #
EXPRESSION_FIELD_PREFIX = 'expression:'


def findExpression(expressionUuid):
    """The saved ExpressionConfiguration with ``expressionUuid``, or None."""
    try:
        from foamflow.base.expression.expression import ExpressionManager
        for x in ExpressionManager.getExpressions():
            if str(x.uuid) == str(expressionUuid):
                return x
    except Exception:   # no case loaded
        return None
    return None


def expressionResultType(expression) -> FieldType:
    """VECTOR when the expression's checked result type is a vector, else SCALAR."""
    try:
        from foamflow.base.expressions.ast_model import FType
        from foamflow.base.expressions.validation import make_field_resolver, validate
        res = validate(expression.expressionText, make_field_resolver(expression.region or ''),
                       expression.dimensions, expr_id=expression.uuid, name=expression.name,
                       region=expression.region or '')
        return FieldType.VECTOR if res.result_type == FType.VECTOR else FieldType.SCALAR
    except Exception:
        return FieldType.SCALAR


class ExpressionField(Field):
    def __init__(self, expressionUuid, type_: FieldType = None):
        uid = str(expressionUuid)
        if type_ is None:
            x = findExpression(uid)
            type_ = expressionResultType(x) if x is not None else FieldType.SCALAR
        Field.__init__(self, FieldCategory.COLLATERAL, EXPRESSION_FIELD_PREFIX + uid, type_)
        self.expressionUuid = uid

    @property
    def expression(self):
        return findExpression(self.expressionUuid)

    @property
    def text(self) -> str:
        x = self.expression
        name = x.name if x is not None else self.expressionUuid[:8]
        return QCoreApplication.translate('PostField', '{0} (expression)').format(name)


def isExpressionField(field) -> bool:
    return isinstance(field, ExpressionField)


_getFieldInstanceNoExpression = getFieldInstance


def getFieldInstance(categoryStr: str, codeName: str):  # noqa: F811
    if FieldCategory(categoryStr) == FieldCategory.COLLATERAL and str(codeName).startswith(EXPRESSION_FIELD_PREFIX):
        return ExpressionField(str(codeName)[len(EXPRESSION_FIELD_PREFIX):])
    return _getFieldInstanceNoExpression(categoryStr, codeName)


# --------------------------------------------------------------------------- #
# P3 G-09: the radiation fields OpenFOAM 13's radiation models write, read
# straight from the time directory (BasicField).  G = incident radiation
# (P1, fvDOM), qr = radiative heat flux (P1, fvDOM, viewFactor), qin / qem =
# incident / emitted radiative flux (fvDOM).  solver_field offers them only
# for the radiation model that writes them.
# Defined at the end of the file so the lines the register cites stay put.
# --------------------------------------------------------------------------- #
INCIDENT_RADIATION = BasicField('incidentRadiation')
RADIATIVE_HEAT_FLUX = BasicField('radiativeHeatFlux')
INCIDENT_RADIATIVE_FLUX = BasicField('incidentRadiativeFlux')
EMITTED_RADIATIVE_FLUX = BasicField('emittedRadiativeFlux')
RADIATION_FIELDS = (INCIDENT_RADIATION, RADIATIVE_HEAT_FLUX,
                    INCIDENT_RADIATIVE_FLUX, EMITTED_RADIATIVE_FLUX)
for _f in RADIATION_FIELDS:
    ALL_FIELDS[(_f.category, _f.codeName)] = _f

_getPredefinedFieldTextNoRadiation = _getPredefinedFieldText


def _getPredefinedFieldText(field: Field):  # noqa: F811
    texts = {
        INCIDENT_RADIATION: QCoreApplication.translate('PostField', 'Incident Radiation (G)'),
        RADIATIVE_HEAT_FLUX: QCoreApplication.translate('PostField', 'Radiative Heat Flux (qr)'),
        INCIDENT_RADIATIVE_FLUX: QCoreApplication.translate('PostField', 'Incident Radiative Flux (qin)'),
        EMITTED_RADIATIVE_FLUX: QCoreApplication.translate('PostField', 'Emitted Radiative Flux (qem)'),
    }
    if field in texts:
        return texts[field]
    return _getPredefinedFieldTextNoRadiation(field)


# P3 G-21: a phase fraction was listed by the bare phase name ("water"), which
# reads like the material itself; it is labelled "Phase Fraction (water)" like
# the per-phase fields ("Velocity (air)").  At the end of the file so the lines
# the register cites stay put.
def _phaseFractionText(self) -> str:
    return QCoreApplication.translate('PostField', 'Phase Fraction ({0})').format(
        MaterialDB.getName(self._codeName))


PhaseField.text = property(_phaseFractionText)


# --------------------------------------------------------------------------- #
# P4 gfxb GFX-22: swirling strength and helicity (vortex graphic).  Written on
# demand by foamflow.base.render.vortex_measures (like Lambda2: Field.__init__,
# not CollateralField's, keeps them out of the Collateral Fields dialog).
# Defined at the end of the file so the lines the register cites stay put.
# --------------------------------------------------------------------------- #
class VortexMeasureField(CollateralField):
    def __init__(self, codeName: str, label: str):
        Field.__init__(self, FieldCategory.COLLATERAL, codeName, FieldType.SCALAR)
        self._label = label

    @property
    def text(self) -> str:
        return QCoreApplication.translate('PostField', self._label)


SWIRLING_STRENGTH = VortexMeasureField('swirlingStrength', 'Swirling strength (λci)')
HELICITY = VortexMeasureField('helicity', 'Helicity (U·ω)')
NORMALISED_HELICITY = VortexMeasureField('normalisedHelicity', 'Normalised helicity')
for _f in (SWIRLING_STRENGTH, HELICITY, NORMALISED_HELICITY):
    ALL_FIELDS[(_f.category, _f.codeName)] = _f
del _f


# --------------------------------------------------------------------------- #
# AB1.C2-FIX2 F3 (owner decision 3, 2026-12-06): the result fields of a region
# solved by solidDisplacement.  v13 applications/modules/solidDisplacement/
# solidDisplacement.C writes D (:81-91, MUST_READ AUTO_WRITE) and, at every
# write time, sigma and sigmaEq (postSolve :251-285); T is solved only with
# thermalStress on (:160-176, :240-246).  sigma is a symmTensor, which no
# Results picker can draw yet (FieldType is scalar or vector): it is not offered
# until tensor components are built (register entry NEW-F3-2).
# Defined at the end of the file so the lines the register cites stay put.
# --------------------------------------------------------------------------- #
DISPLACEMENT = BasicField('displacement', FieldType.VECTOR)
EQUIVALENT_STRESS = BasicField('equivalentStress')
STRUCTURAL_FIELDS = (DISPLACEMENT, EQUIVALENT_STRESS)
for _f in STRUCTURAL_FIELDS:
    ALL_FIELDS[(_f.category, _f.codeName)] = _f
del _f

_getPredefinedFieldTextNoStructural = _getPredefinedFieldText


def _getPredefinedFieldText(field: Field):  # noqa: F811
    if field == DISPLACEMENT:
        return QCoreApplication.translate('PostField', 'Displacement (D)')
    if field == EQUIVALENT_STRESS:
        return QCoreApplication.translate('PostField', 'Equivalent Stress (sigmaEq)')
    return _getPredefinedFieldTextNoStructural(field)


# GW.7 n2: the fields of premixed combustion (XiFluid): the regress variable b (1 in the unburnt gas, 0 in the
# burnt gas), the laminar flame speed Su and the flame wrinkling Xi. solver_field offers them where the run
# writes them.  Defined at the end of the file so the lines the register cites stay put.
REGRESS_VARIABLE = BasicField('regressVariable')
LAMINAR_FLAME_SPEED = BasicField('laminarFlameSpeed')
FLAME_WRINKLING = BasicField('flameWrinkling')
for _f in (REGRESS_VARIABLE, LAMINAR_FLAME_SPEED, FLAME_WRINKLING):
    ALL_FIELDS[(_f.category, _f.codeName)] = _f
del _f

_getPredefinedFieldTextNoPremixed = _getPredefinedFieldText


def _getPredefinedFieldText(field: Field):  # noqa: F811
    if field == REGRESS_VARIABLE:
        return QCoreApplication.translate('PostField', 'Regress Variable (b)')
    if field == LAMINAR_FLAME_SPEED:
        return QCoreApplication.translate('PostField', 'Laminar Flame Speed (Su)')
    if field == FLAME_WRINKLING:
        return QCoreApplication.translate('PostField', 'Flame Wrinkling (Xi)')
    return _getPredefinedFieldTextNoPremixed(field)


# --------------------------------------------------------------------------- #
# R11.14 lane E (FF-1114h, closes NEW-F3-2): the components of a symmetric
# tensor field, each offered as a scalar (a Results picker draws scalars and
# vectors only).  Generic: symmTensorComponentFields() builds the six
# components (VTK order xx yy zz xy yz xz) and the magnitude of any v13
# volSymmTensorField; foamflow.base.tensor_components names them as v13's
# components / mag function objects do (sigmaxx, mag(sigma)) and adds them to
# the reader output.  First user: sigma of solidDisplacement
# (solidDisplacement.C:249-285), the stress whose sigmaEq is offered above.
# Defined at the end of the file so the lines the register cites stay put.
# --------------------------------------------------------------------------- #
class SymmTensorComponentField(BasicField):
    """Component ``component`` ('xx'.. 'xz', or 'mag') of the v13 symmTensor field ``tensorSolverName``."""

    def __init__(self, tensorCodeName: str, tensorSolverName: str, component: str, label: str):
        from foamflow.base import tensor_components
        suffix = 'Magnitude' if component == tensor_components.MAGNITUDE else component.upper()
        super().__init__(f'{tensorCodeName}{suffix}', FieldType.SCALAR)
        self.tensorCodeName = tensorCodeName
        self.tensorSolverName = tensorSolverName
        self.component = component
        self._label = label

    @property
    def solverName(self) -> str:
        from foamflow.base.tensor_components import componentName
        return componentName(self.tensorSolverName, self.component)

    @property
    def text(self) -> str:
        from foamflow.base.tensor_components import MAGNITUDE
        part = (QCoreApplication.translate('PostField', 'Magnitude') if self.component == MAGNITUDE
                else self.component.upper())
        return f'{QCoreApplication.translate("PostField", self._label)} {part} ({self.solverName})'


def symmTensorComponentFields(tensorCodeName: str, tensorSolverName: str, label: str) -> tuple:
    """The six components and the magnitude of a symmTensor field, registered in ALL_FIELDS."""
    from foamflow.base import tensor_components
    tensor_components.register(tensorSolverName)
    fields = tuple(SymmTensorComponentField(tensorCodeName, tensorSolverName, c, label)
                   for c in tensor_components.COMPONENTS + (tensor_components.MAGNITUDE,))
    for f in fields:
        ALL_FIELDS[(f.category, f.codeName)] = f
    return fields


#: sigma of solidDisplacement: stressXX .. stressXZ, stressMagnitude
STRESS_COMPONENT_FIELDS = symmTensorComponentFields('stress', 'sigma', 'Stress')


# --------------------------------------------------------------------------- #
# R11.15 t3 (FF-1117n..s): fields OpenFOAM v13 writes that had no field id.
# Ids (category:codeName) are stable; the MCP tool map names them:
#   basic:heatReleaseRate            Qdot (the Qdot function object, Qdot.C:93-108)
#   basic:heatReleaseRate.<mid>      Qdot.<phase> (Qdot function object with `phase`)
#   basic:turbulentKineticEnergyKt   kt (kkLOmega.C:282-290, MUST_READ AUTO_WRITE)
#   basic:sauterDiameter.<mid>       d.<phase> (IATE.C:86-94, velocityGroup.C:151-159, AUTO_WRITE)
#   basic:interfacialAreaDensity.<mid>  kappai.<phase> (IATE.C:71-79, AUTO_WRITE)
#   specie:<sid>.<mid>               <specie>.<phase>, a specie of a multiphaseEuler phase mixture
#   basic:liquidFraction:<fvModel>   <fvModel>:alpha1 (solidificationMelting.C:279-288, AUTO_WRITE)
# Defined at the end of the file so the lines the register cites stay put.
# --------------------------------------------------------------------------- #
HEAT_RELEASE_RATE = BasicField('heatReleaseRate')
TURBULENT_KINETIC_ENERGY_KT = BasicField('turbulentKineticEnergyKt')
SAUTER_DIAMETER = BasicField('sauterDiameter')
INTERFACIAL_AREA_DENSITY = BasicField('interfacialAreaDensity')
R1115_FIELDS = (HEAT_RELEASE_RATE, TURBULENT_KINETIC_ENERGY_KT, SAUTER_DIAMETER, INTERFACIAL_AREA_DENSITY)
for _f in R1115_FIELDS:
    ALL_FIELDS[(_f.category, _f.codeName)] = _f
del _f

_getPredefinedFieldTextNoR1115 = _getPredefinedFieldText


def _getPredefinedFieldText(field: Field):  # noqa: F811
    texts = {
        HEAT_RELEASE_RATE: QCoreApplication.translate('PostField', 'Heat Release Rate (Qdot)'),
        TURBULENT_KINETIC_ENERGY_KT: QCoreApplication.translate('PostField', 'Turbulent Kinetic Energy (kt)'),
        SAUTER_DIAMETER: QCoreApplication.translate('PostField', 'Sauter Mean Diameter (d)'),
        INTERFACIAL_AREA_DENSITY: QCoreApplication.translate('PostField', 'Interfacial Area Density (kappai)'),
    }
    if field in texts:
        return texts[field]
    return _getPredefinedFieldTextNoR1115(field)


class PhaseSpecieField(SpecieField):
    """Specie ``sid`` of the mixture of multiphaseEuler phase ``mid``: v13 names its mass
    fraction ``<specie>.<phase>`` (one multicomponent thermo per phase)."""

    def __init__(self, sid: str, mid: str):
        Field.__init__(self, FieldCategory.SPECIE, f'{sid}.{mid}', FieldType.SCALAR)
        self._sid = str(sid)
        self._mid = str(mid)

    @property
    def sid(self) -> str:
        return self._sid

    @property
    def mid(self) -> str:
        return self._mid

    @property
    def text(self) -> str:
        return f'{MaterialDB.getName(self._sid)} ({MaterialDB.getName(self._mid)})'


LIQUID_FRACTION_PREFIX = 'liquidFraction:'


class SolidificationFractionField(BasicField):
    """The liquid fraction ``<fvModel>:alpha1`` a solidificationMelting fvModel writes."""

    def __init__(self, modelName: str):
        Field.__init__(self, FieldCategory.BASIC, f'{LIQUID_FRACTION_PREFIX}{modelName}', FieldType.SCALAR)
        self._model = str(modelName)

    @property
    def modelName(self) -> str:
        return self._model

    @property
    def text(self) -> str:
        return QCoreApplication.translate('PostField', 'Liquid Fraction ({0})').format(f'{self._model}:alpha1')


_getFieldInstanceNoR1115 = getFieldInstance


def getFieldInstance(categoryStr: str, codeName: str):  # noqa: F811
    category = FieldCategory(categoryStr)
    codeName = str(codeName)
    if category == FieldCategory.BASIC and codeName.startswith(LIQUID_FRACTION_PREFIX):
        return SolidificationFractionField(codeName[len(LIQUID_FRACTION_PREFIX):])
    if category == FieldCategory.SPECIE and '.' in codeName:
        sid, mid = codeName.split('.', 1)
        return PhaseSpecieField(sid, mid)
    return _getFieldInstanceNoR1115(categoryStr, codeName)


# --------------------------------------------------------------------------- #
# RG-181: the mesh-quality fields FoamFlow writes (services/results/mesh_quality_fields.py)
# had no field id, so no graphic could be coloured by them.  basic:meshQuality.<file name>
# --------------------------------------------------------------------------- #
class MeshQualityField(BasicField):
    def __init__(self, fileName: str, label: str):
        super().__init__(f'meshQuality{fileName[0].upper()}{fileName[1:]}')
        self.fileName = fileName
        self._label = label

    @property
    def text(self) -> str:
        return QCoreApplication.translate('PostField', self._label)


MESH_QUALITY_FIELDS = tuple(MeshQualityField(name, label) for name, label in (
    ('nonOrthoAngle', 'Non-orthogonality [°]'), ('skewness', 'Skewness'), ('aspectRatio', 'Aspect Ratio'),
    ('cellVolume', 'Cell Volume'), ('cellDeterminant', 'Cell Determinant'), ('faceWeight', 'Face Weight')))
for _f in MESH_QUALITY_FIELDS:
    ALL_FIELDS[(_f.category, _f.codeName)] = _f
del _f
