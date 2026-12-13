#!/usr/bin/env python
# -*- coding: utf-8 -*-

from threading import Lock

from PySide6.QtCore import QCoreApplication
from thermo import PR

from foamflow_core.math import calculateDirectionsByRotation, directionsAreParallel

from foamflow.base.base import DirectionSpecificationMethod
from foamflow.base.material.material import (
    UNIVERSAL_GAS_CONSTANT, Phase, DensitySpecification, SpecificHeatSpecification, TransportSpecification)
from foamflow.core_utils.calculation import AverageCalculator

from . import coredb
from .coredb import ValueException, DBError, _CoreDB
from .general_db import GeneralDB
from .initialization_db import InitializationDB
from .material_db import MaterialDB
from .reference_values_db import ReferenceValuesDB
from .region_db import RegionDB
from .turbulence_model_db import TurbulenceModel, TurbulenceModelsDB

_mutex = Lock()


class Region:
    def __init__(self, db, rname):
        self._rname = rname

        self._db = db

        self._mid = RegionDB.getMaterial(rname)
        self._secondaryMaterials = RegionDB.getSecondaryMaterials(rname)
        self._phase = MaterialDB.getPhase(self._mid)
        from .boundary_db import FIELD_TYPE_ALIASES
        # GG-876: a Mapped boundary is written as a velocity inlet in 0/*.
        self._boundaries = [(bcid, name, FIELD_TYPE_ALIASES.get(t, t))
                            for bcid, name, t in db.getBoundaryConditions(self._rname)]

        self._U = None
        self._t = None
        self._rho = None
        self._nu = None

        self._nut = None
        self._alphat = None
        self._k = None
        self._e = None
        self._w = None

        self._initialValuesXpath = InitializationDB.getXPath(rname) + '/initialValues'

        self._U = db.getVector(f'{self._initialValuesXpath}/velocity')
        self._t = float(db.getValue(f'{self._initialValuesXpath}/temperature'))

        if self.isFluid():
            p = float(db.getValue(f'{self._initialValuesXpath}/pressure'))
            v = float(db.getValue(f'{self._initialValuesXpath}/scaleOfVelocity'))
            i = (float(db.getValue(f'{self._initialValuesXpath}/turbulentIntensity')) / 100.0)
            b = float(db.getValue(f'{self._initialValuesXpath}/turbulentViscosity'))

            material = MaterialDB.getMaterialComposition(f'{self._initialValuesXpath}/species', self._mid)
            self._rho = db.getDensity(material, self._t, p)  # Density
            mu = db.getViscosity(material, self._t)  # Viscosity

            if not self._rho and material and not sum(v for _, v in material):
                # FA-A40-5: an all-zero composition, not the pressure.
                raise ValueError(
                    f"Region '{self._rname}' has an initial species composition "
                    f"that sums to 0. Set the initial mass fractions of the "
                    f"mixture so they sum to 1 (Initialization > species).")
            if not self._rho:
                # A perfect gas takes its density from (gauge + operating)
                # pressure, so both being zero gives rho = 0 and this divide
                # raised ZeroDivisionError deep inside CaseSpec.from_db(). The
                # generator caught it, reported NO_CONFIG, and the case produced
                # no files at all — which the config comparison then read as
                # "nothing differs". Say what is actually wrong instead.
                raise ValueError(
                    f"Region '{self._rname}' has zero density: a perfect-gas "
                    f"material takes rho from the initial gauge pressure plus "
                    f"the operating pressure, and both are 0. Set the operating "
                    f"pressure (General > Operating Conditions) to the case's "
                    f"absolute pressure.")
            nu = mu / self._rho  # Kinetic Viscosity
            self._nu = nu  # laminar kinematic viscosity (used by turbulence-ratio inlet BCs)
            pr = float(TurbulenceModelsDB.getWallPrandtlNumber(db))

            self._nut = b * nu

            self._alphat = self._rho * self._nut / pr

            self._k = 1.5 * (v*i) ** 2
            # Inviscid (mu=0) and zero-turbulence-seed cases give nut=0 (nut =
            # ratio * mu/rho). There is no turbulent viscosity to derive epsilon
            # (0.09*k^2/nut) or omega (k/nut) from, so seed them at 0 instead of
            # dividing by zero. The solver reads the 0/ fields as-is; inviscid/
            # laminar cases have no turbulence model consuming them.
            if self._nut > 0:
                self._e = 0.09 * self._k ** 2 / self._nut
                self._w = self._k / self._nut
            else:
                self._e = 0.0
                self._w = 0.0

            # Direct seeds win over the derivation. The intensity/ratio model
            # above describes a FLOW; a tutorial that simply states its seeds is
            # describing a FIELD, and the two are not interchangeable --
            # weirOverflow ships k 0.00414 with epsilon 4.39e-05, which no
            # (intensity, viscosity-ratio) pair reproduces exactly. omega is
            # especially stuck: under the derivation it is pinned to
            # epsilon/(0.09k), so a case wanting a particular k AND omega could
            # not express it at all.
            #
            # nut is re-derived from whichever pair is now authoritative, so the
            # turbulent viscosity stays consistent with the seeds actually
            # written to 0/ rather than with the ratio that was overridden.
            self._k = self._overrideInitialValue('turbulentKineticEnergy', self._k) if self._modelSolves('k') else self._k
            self._e = self._overrideInitialValue('turbulentDissipationRate', self._e) if self._modelSolves('epsilon') else self._e
            self._w = self._overrideInitialValue('specificDissipationRate', self._w) if self._modelSolves('omega') else self._w
            # R2-fix2 I (GG-216): take nut from the pair the user STATED. The
            # derived epsilon is always > 0, so k + omega stated re-derived nut
            # from the stale epsilon (engine2Valve2D: 3.19e6 m2/s, not k/omega
            # 2.3e-4). Both stated: the turbulence model picks.
            _eStated = self._statedInitialValue('turbulentDissipationRate') is not None and self._modelSolves('epsilon')
            _wStated = self._statedInitialValue('specificDissipationRate') is not None and self._modelSolves('omega')
            _useOmega = _wStated and (not _eStated or self._omegaFamily())
            if _useOmega and self._w > 0 and self._k > 0:
                self._nut = self._k / self._w
            elif self._e > 0 and self._k > 0:
                self._nut = 0.09 * self._k ** 2 / self._e
            elif self._w > 0 and self._k > 0:
                self._nut = self._k / self._w

            # nut STATED outright wins over every derivation above. A tutorial
            # that ships 0/nut with internalField 0 is describing the field, and
            # no (intensity, ratio) or (k, omega) pair reproduces it: k/omega
            # pins nut, and the ratio path cannot reach 0 without also zeroing
            # epsilon and omega. Blank means "derive"; unlike the seeds above an
            # explicit 0 is honoured, which is the whole point of the element.
            stated = self._statedInitialValue('turbulentViscosityValue')
            if stated is not None:
                self._nut = stated

            self._alphat = self._rho * self._nut / pr

    @property
    def boundaries(self):
        return self._boundaries

    @property
    def rname(self):
        return self._rname

    @property
    def mid(self):
        return self._mid

    @property
    def phase(self):
        return self._phase

    @property
    def density(self):
        return self._rho

    @property
    def kinematicViscosity(self):
        """Laminar kinematic viscosity ν = μ/ρ at the region's initial state.

        Used by the turbulence "viscosity ratio" inlet conditions to convert a
        ratio into a concrete field value (Foundation v13 has no runtime
        viscosity-ratio inlet BC). None for non-fluid regions.
        """
        return self._nu

    @property
    def initialNut(self):
        return self._nut

    @property
    def initialNuTilda(self):
        """The Spalart-Allmaras working variable's initial value.

        Falls back to nut, which is what the nuTilda writer used before this
        existed. That derivation runs through the intensity/viscosity-ratio
        model and lands three orders of magnitude away from what the SA
        tutorials state directly (airFoil2D wants 0.14 and got 1e-4), and no
        intensity/ratio pair fixes it -- nuTilda is not nut, it is the variable
        nut is reconstructed FROM via the fv1 damping function.
        """
        return self._overrideInitialValue('modifiedTurbulentViscosity',
                                          self._nut)

    @property
    def initialAlphat(self):
        return self._alphat

    @property
    def initialK(self):
        return self._k

    @property
    def initialEpsilon(self):
        return self._e

    @property
    def initialOmega(self):
        return self._w

    @property
    def initialTemperature(self):
        return self._t

    @property
    def initialVelocity(self):
        return self._U

    @property
    def initialIntermittency(self):
        return float(self._db.getValue(f'{self._initialValuesXpath}/intermittency'))

    @property
    def initialMomentumThicknessRe(self):
        return float(self._db.getValue(f'{self._initialValuesXpath}/momentumThicknessRe'))

    def _omegaFamily(self) -> bool:
        """True for a turbulence model that solves omega (kOmega, SST)."""
        try:
            model = TurbulenceModelsDB.getModel(self._db)
        except (LookupError, ValueError, TypeError, AttributeError):
            return False
        return model in (TurbulenceModel.K_OMEGA, TurbulenceModel.TRANSITION_SST)

    def _statedInitialValue(self, leaf_name: str):
        """An explicitly stated initial value, or None when left blank.

        Unlike :meth:`_overrideInitialValue`, 0 is a real value here rather than
        a "derive" sentinel — the element is xs:string so "unset" is expressible
        as the empty string.
        """
        leaf = f'{self._initialValuesXpath}/{leaf_name}'
        try:
            if not self._db.exists(leaf):
                return None
            raw = self._db.getValue(leaf)
        except (LookupError, ValueError, TypeError, AttributeError):
            return None
        if raw is None or str(raw).strip() == '':
            return None
        try:
            return float(raw)
        except (TypeError, ValueError):
            return None

    def _overrideInitialValue(self, leaf_name: str, derived: float) -> float:
        """An explicitly authored initial value, or the derived one.

        Optional element: ABSENT or empty means "derive", so a project that never
        touches these behaves exactly as it did before they existed. A value that
        is actually there is honoured, including 0 — which is what the field's own
        placeholder and tooltip promise ("Blank derives it..."), and what three
        tutorials need: pitzDailyLES/pitzDailyLESDevelopedInlet and diffuserIntake
        all ship 0/k with `internalField uniform 0`, and no (velocity scale,
        intensity) pair reaches zero. The seed edits only ever write non-blank
        text and create the leaf on demand, so absence stays the normal state.
        """
        leaf = f'{self._initialValuesXpath}/{leaf_name}'
        try:
            if not self._db.exists(leaf):
                return derived
            raw = self._db.getValue(leaf)
        except (LookupError, ValueError, TypeError, AttributeError):
            return derived
        if raw is None or str(raw).strip() == '':
            return derived
        try:
            value = float(raw)
        except (TypeError, ValueError):
            return derived
        return value

    @property
    def initialReynoldsStress(self):
        """Authored normal Reynolds stress for LRR/SSG, or None to derive 2k/3.

        R is an independent initial field for a Reynolds-stress model — it is not
        obliged to equal the isotropic 2k/3 implied by k (ductSecondaryFlow ships
        k=0.01 with R=0.00497). The element is optional, so an absent or zero
        value means "derive from k" and leaves existing projects untouched.
        """
        leaf = f'{self._initialValuesXpath}/reynoldsStress'
        if not self._db.exists(leaf):
            return None
        try:
            value = float(self._db.getValue(leaf) or 0)
        except (TypeError, ValueError):
            return None
        return value if value > 0 else None

    def initialScalar(self, scalarID):
        return self._db.getValue(f'{self._initialValuesXpath}/userDefinedScalars/scalar[scalarID="{scalarID}"]/value')

    def initialSpecie(self, mid):
        return self._db.getValue(
            f'{self._initialValuesXpath}/species/mixture[mid="{self._mid}"]/specie[mid="{mid}"]/value')

    @property
    def secondaryMaterials(self):
        return self._secondaryMaterials

    def isFluid(self):
        return self._phase != Phase.SOLID

    def isSolid(self):
        return self._phase == Phase.SOLID


class CoreDBReader(_CoreDB):
    def __new__(cls, *args, **kwargs):
        with _mutex:
            if not hasattr(cls, '_instance'):
                cls._instance = super(CoreDBReader, cls).__new__(cls, *args, **kwargs)

        return cls._instance

    def __init__(self):
        with _mutex:
            if hasattr(self, '_initialized'):
                return

        try:
            super().__init__()  # _CoreDB.__init__ sets _initialized itself

            self._xmlTree = coredb.CoreDB()._xmlTree
            self._arguments = {}  # case overrides only; see _resolvedParameters
        except Exception:
            # a failed first build (no project open) must not stick to the singleton
            self.__dict__.pop('_initialized', None)
            raise
        self._initialized = True

    def reloadCoreDB(self):
        self._xmlTree = coredb.CoreDB()._xmlTree

    def __enter__(self):
        raise RuntimeError("CoreDBReader is read-only")

    def __exit__(self, eType, eValue, eTraceback):
        raise RuntimeError("CoreDBReader is read-only")

    def markRollbackOnly(self):
        raise RuntimeError("CoreDBReader is read-only")

    def setAttribute(self, xpath: str, name: str, value: str):
        raise RuntimeError("CoreDBReader is read-only")

    def setValue(self, xpath: str, value: str, note=None):
        raise RuntimeError("CoreDBReader is read-only")

    def setBulk(self, xpath: str, value: dict):
        raise RuntimeError("CoreDBReader is read-only")

    def addRegion(self, rname: str):
        raise RuntimeError("CoreDBReader is read-only")

    def clearRegions(self):
        raise RuntimeError("CoreDBReader is read-only")

    def addCellZone(self, rname: str, zname: str) -> int:
        raise RuntimeError("CoreDBReader is read-only")

    def addBoundaryCondition(self, rname: str, bname: str, geometricalType: str, physicalType: str = 'wall') -> int:
        raise RuntimeError("CoreDBReader is read-only")

    def copyBoundaryConditions(self, sourceID, targetID):
        raise RuntimeError("CoreDBReader is read-only")

    def addElementFromString(self, xpath, text):
        raise RuntimeError("CoreDBReader is read-only")

    def addElement(self, xpath, element):
        raise RuntimeError("CoreDBReader is read-only")

    def removeElement(self, xpath):
        raise RuntimeError("CoreDBReader is read-only")

    def replaceElement(self, xpath, element):
        raise RuntimeError("CoreDBReader is read-only")

    def clearElement(self, xpath):
        raise RuntimeError("CoreDBReader is read-only")

    def addMaterial(self, template: str) -> str:
        raise RuntimeError("CoreDBReader is read-only")

    def removeMaterial(self, mid: str):
        raise RuntimeError("CoreDBReader is read-only")

    def addForceMonitor(self) -> str:
        raise RuntimeError("CoreDBReader is read-only")

    def removeForceMonitor(self, name: str):
        raise RuntimeError("CoreDBReader is read-only")

    def addPointMonitor(self) -> str:
        raise RuntimeError("CoreDBReader is read-only")

    def removePointMonitor(self, name: str):
        raise RuntimeError("CoreDBReader is read-only")

    def addSurfaceMonitor(self) -> str:
        raise RuntimeError("CoreDBReader is read-only")

    def removeSurfaceMonitor(self, name: str):
        raise RuntimeError("CoreDBReader is read-only")

    def addVolumeMonitor(self) -> str:
        raise RuntimeError("CoreDBReader is read-only")

    def removeVolumeMonitor(self, name: str):
        raise RuntimeError("CoreDBReader is read-only")

    def addFunctionObjectMonitor(self, functionObjectKey: str) -> str:
        raise RuntimeError("CoreDBReader is read-only")

    def removeFunctionObjectMonitor(self, name: str):
        raise RuntimeError("CoreDBReader is read-only")

    def increaseConfigCount(self):
        raise RuntimeError("CoreDBReader is read-only")

    def saveAs(self, path: str):
        raise RuntimeError("CoreDBReader is read-only")

    def save(self, path: str):
        raise RuntimeError("CoreDBReader is read-only")

    def load(self, path: str):
        raise RuntimeError("CoreDBReader is read-only")

    def loadDefault(self):
        raise RuntimeError("CoreDBReader is read-only")

    def setParameters(self, arguments=None):
        self._arguments = {}
        if arguments:
            self._arguments.update(arguments)

    def parameters(self):
        return self._resolvedParameters()

    def getValue(self, xpath):
        value = super().getValue(xpath)
        # A leading '$' marks a batch-parameter reference ($name), but OpenFOAM
        # variable-expansion syntax ('${VAR}', e.g. commsDir "${FOAM_CASE}/comms")
        # also starts with '$'. The two are distinct: a batch parameter is a bare
        # identifier, never '${...}'. Treat '${' as a literal value, not a param.
        if value == '' or value[0] != '$' or value.startswith('${'):
            return value

        parameter = value[1:]
        value = self._resolveParameter(xpath, parameter)
        try:
            if self.validate(xpath, value):
                return value
        except ValueException as ex:
            error, message = ex.args
            if error == DBError.OUT_OF_RANGE:
                message = 'out of range'
            elif error == DBError.FLOAT_ONLY:
                message = 'a float is required'

            raise ValueException(
                error, xpath,
                QCoreApplication.translate('CoreDBReader', 'Invalid value({0}) for parameter {1} - {2} for {3}')
                .format(value, parameter, message, xpath))

    def getDensity(self, materials, t: float, p: float) -> float:  # kg / m^3
        def density(mid_):
            operatingPressure = float(self.getValue(GeneralDB.OPERATING_CONDITIONS_XPATH + '/pressure'))
            xpath = MaterialDB.getXPath(mid_)
            spec = DensitySpecification(self.getValue(xpath + '/density/specification'))
            if spec == DensitySpecification.CONSTANT:
                return float(self.getValue(xpath + '/density/constant'))
            elif spec == DensitySpecification.PERFECT_GAS:
                r'''
                .. math:: \rho = \frac{MW \times P}{R \times T}
                '''
                mw = float(self.getValue(xpath + '/molecularWeight'))
                return (p + operatingPressure) * mw / (UNIVERSAL_GAS_CONSTANT * t)
            elif spec == DensitySpecification.POLYNOMIAL:
                coeffs = list(map(float, self.getValue(xpath + '/density/polynomial').split()))
                rho = 0.0
                for exp, c in enumerate(coeffs):
                    rho += c * t ** exp
                return rho
            elif spec == DensitySpecification.R_POLYNOMIAL:
                coeffs = list(map(float, self.getValue(xpath + '/density/rPolynomial/C').split()))
                # FF-0842: v13 rPolynomialI.H:65-67, 1/rho = C0 + C1 T + C2 T^2 - C3 p - C4 p T (p absolute)
                c0, c1, c2, c3, c4 = (coeffs + [0.0] * 5)[:5]
                pa = p + operatingPressure
                inverse = c0 + (c1 + c2 * t - c4 * pa) * t - c3 * pa
                if coeffs and inverse != 0:
                    return 1.0 / inverse
                raise KeyError
            elif spec == DensitySpecification.INCOMPRESSIBLE_PERFECT_GAS:
                r'''
                .. math:: \rho = \frac{MW \times P_{ref}}{R \times T}
                '''
                referencePressure = float(self.getValue(ReferenceValuesDB.REFERENCE_VALUES_XPATH + '/pressure'))
                mw = float(self.getValue(xpath + '/molecularWeight'))
                return (referencePressure + operatingPressure) * mw / (UNIVERSAL_GAS_CONSTANT * t)
            elif spec == DensitySpecification.BOUSSINESQ:
                return float(self.getValue(xpath + '/density/boussinesq/rho0'))
            elif spec == DensitySpecification.PERFECT_FLUID:
                return float(self.getValue(xpath + '/density/perfectFluid/rho0'))
            elif spec  == DensitySpecification.REAL_GAS_PENG_ROBINSON:
                eos = PR(Tc=float(self.getValue(xpath + '/criticalTemperature')),
                         Pc=float(self.getValue(xpath + '/criticalPressure')),
                         omega=float(self.getValue(xpath + '/acentricFactor')),
                         T=t, P=(p+operatingPressure))

                mw = float(self.getValue(xpath + '/molecularWeight'))

                return mw * eos.rho_g / 1000
            else:
                return _tableDensityOrRaise(self, xpath, spec)  # TABLE: the stored constant stands in (ml-forms)

        calculator = AverageCalculator()
        for mid, rate in materials:
            calculator.add(density(mid), rate)

        return calculator.average()

    def getViscosity(self, materials: list, t: float) -> float:
        def viscosity(mid_):
            xpath = MaterialDB.getXPath(mid_)
            spec = TransportSpecification(self.getValue(xpath + '/transport/specification'))
            if spec == TransportSpecification.CONSTANT:
                return float(self.getValue(xpath + '/transport/viscosity'))

            elif spec == TransportSpecification.POLYNOMIAL:
                coeffs = list(map(float, self.getValue(xpath + '/transport/polynomial/viscosity').split()))
                mu = 0.0
                for exp, c in enumerate(coeffs):
                    mu += c * t ** exp
                return mu

            elif spec == TransportSpecification.SUTHERLAND:
                r'''
                .. math:: \mu = \frac{C_1 T^{3/2}}{T+S}
                '''
                c1 = float(self.getValue(xpath + '/transport/sutherland/coefficient'))
                s = float(self.getValue(xpath + '/transport/sutherland/temperature'))

                return c1 * t ** 1.5 / (t+s)

            # FF-0842: nu0 * the material's density law at t (gauge 0); the writers' t = 0 (no state,
            # they divide by case_density themselves) keeps the stored constant
            rho = (self.getDensity([(mid_, 1)], t, 0.0) if t and t > 0
                   else float(self.getValue(xpath + '/density/constant')))

            if spec == TransportSpecification.CROSS_POWER_LAW:
                return rho * float(self.getValue(xpath + '/transport/cross/zeroShearViscosity'))

            elif spec == TransportSpecification.HERSCHEL_BULKLEY:
                return rho * float(self.getValue(xpath + '/transport/herschelBulkley/zeroShearViscosity'))

            elif spec == TransportSpecification.BIRD_CARREAU:
                return rho * float(self.getValue(xpath + '/transport/carreau/zeroShearViscosity'))

            elif spec == TransportSpecification.POWER_LAW:
                return rho * float(self.getValue(xpath + '/transport/nonNewtonianPowerLaw/consistencyIndex'))

            elif spec == TransportSpecification.CASSON:
                # Casson's zero-shear limit is nuMax: as strainRate -> 0 the
                # law diverges and v13 clips it there. That is the value
                # PhysicalProperties needs for `nu`, and the one v13 passes to
                # nu(nu0, strainRate).
                return rho * float(self.getValue(xpath + '/transport/casson/maximumViscosity'))

            elif spec == TransportSpecification.STRAIN_RATE_FUNCTION:
                # nu0 is the curve's value at zero strain rate: the constant if
                # that is the chosen form, otherwise the first table row. The
                # rows are written in ascending strain rate by the editor, and
                # v13 clamps below the first entry, so row 0 IS the zero-shear
                # value rather than an approximation of it.
                from foamflow.base.base import Function1Scalar
                from foamflow.base.constants import Function1Type
                fn = Function1Scalar.fromElement(
                    self.getElement(xpath + '/transport/strainRateFunction/function'))
                if fn.type == Function1Type.TABLE and fn.table:
                    return rho * float(fn.table[0].v)
                return rho * float(fn.constant.text)

            return _tableViscosityOrRaise(self, xpath, spec)  # TABLE: the stored constant stands in (ml-forms)

        calculator = AverageCalculator()
        for mid, rate in materials:
            calculator.add(viscosity(mid), rate)

        return calculator.average()

    def getSpecificHeat(self, materials, t: float) -> float:
        def specificHeat(mid_):
            xpath = MaterialDB.getXPath(mid_)
            spec = SpecificHeatSpecification(self.getValue(xpath + '/specificHeat/specification'))
            if spec == SpecificHeatSpecification.CONSTANT:
                return float(self.getValue(xpath + '/specificHeat/constant'))
            elif spec == SpecificHeatSpecification.POLYNOMIAL:
                coeffs = list(map(float, self.getValue(xpath + '/specificHeat/polynomial').split()))
                cp = 0.0
                for exp, c in enumerate(coeffs):
                    cp += c * t ** exp
                return cp
            elif spec == SpecificHeatSpecification.JANAF:
                janafXpath = xpath + '/specificHeat/janaf'
                tCommon = float(self.getValue(janafXpath + '/commonTemperature'))
                tHigh   = float(self.getValue(janafXpath + '/highTemperature'))
                tLow    = float(self.getValue(janafXpath + '/lowTemperature'))
                tc = min(max(t, tLow), tHigh)  # cap the temperature with low and high limits
                if tc < tCommon:
                    path = janafXpath + '/lowCoefficients'
                else:
                    path = janafXpath + '/highCoefficients'

                a = list(map(float, self.getValue(path).split()))
                mw = float(self.getValue(xpath + '/molecularWeight'))
                return (a[0] + a[1]*tc + a[2]*tc**2 + a[3]*tc**3 + a[4]*tc**4) * UNIVERSAL_GAS_CONSTANT / mw
            else:
                return _tableSpecificHeatOrRaise(self, xpath, spec)  # TABLE: the stored constant stands in for the average

        calculator = AverageCalculator()
        for mid, rate in materials:
            calculator.add(specificHeat(mid), rate)

        return calculator.average()

    def getMolecularWeight(self, materials) -> float:
        calculator = AverageCalculator()
        for mid, rate in materials:
            calculator.add(float(self.getValue(MaterialDB.getXPath(mid) + '/molecularWeight')), rate)

        return calculator.average()

    def getRegionProperties(self, rname):
        return Region(self, rname)

    def getFlowDirection(self, xpath):
        """The flow direction as three plain floats, whichever way it was entered.

        'direct' returns the typed vector; 'AoA_AoS' returns the drag direction turned by the
        angle of attack and sideslip. v13's freestreamVelocity reads only freestreamValue
        (freestreamVelocityFvPatchVectorField.C:40-41), so both inputs must end as one vector.
        R6 CORE-b: numpy scalars no longer leak out, and a degenerate input raises a
        ValueError that names the cause instead of a ZeroDivisionError at generate time."""
        if self.getValue(xpath + '/specificationMethod') == DirectionSpecificationMethod.DIRECT.value:
            direction = self.getVector(xpath + '/flowDirection')
            if not any(direction):
                raise ValueError('The flow direction is the zero vector; give a non-zero flow direction.')
            return direction

        dragIn = self.getVector(xpath + '/dragDirection')
        liftIn = self.getVector(xpath + '/liftDirection')
        if directionsAreParallel(dragIn, liftIn):
            raise ValueError('The drag and lift directions are zero or parallel; '
                             'the angle of attack needs two independent directions.')
        drag, lift = calculateDirectionsByRotation(dragIn, liftIn,
                                                   float(self.getValue(xpath + '/angleOfAttack')),
                                                   float(self.getValue(xpath + '/angleOfSideslip')))

        return [float(c) for c in drag]

    # FF-0149. The declared batch parameters are READ THROUGH from the live
    # tree on every resolution; `_arguments` holds only the case overrides
    # `setParameters` installs (a batch case's own values). Caching the
    # declared defaults made the reader current only while some caller with
    # no stated obligation to the cache (`Case.load`, the User Parameters
    # dialog) happened to refresh it, so a declaration or edit on any other
    # route was invisible and an absent name reached `validate` as None.
    # The list is one `findall` over a short element, so reading through
    # costs nothing measurable.
    def _resolvedParameters(self) -> dict:
        parameters = self.getBatchDefaults()
        parameters.update({name: value
                           for name, value in self._arguments.items()
                           if value is not None})
        return parameters

    def _resolveParameter(self, xpath, parameter):
        value = self._resolvedParameters().get(parameter)
        if value is None:
            raise ValueException(
                DBError.EMPTY, xpath,
                QCoreApplication.translate(
                    'CoreDBReader',
                    'Parameter {0} is not declared - required by {1}')
                .format(parameter, xpath))
        return value


def _tableSpecificHeatOrRaise(reader, xpath, spec):
    """Averaging path (getSpecificHeat): a Table specification has no closed form here, so the
    constant stored beside it stands in (it is a placeholder, the tables are the real data).
    Anything else is still a KeyError."""
    if spec == SpecificHeatSpecification.TABLE:
        return float(reader.getValue(xpath + '/specificHeat/constant'))
    raise KeyError(spec)


def _tableDensityOrRaise(reader, xpath, spec):
    """Averaging path (getDensity): a Table set has no closed form here, so the constant stored beside it
    (the library value at the window centre) stands in; the tables are the real data. Anything else is
    still a KeyError."""
    if spec == DensitySpecification.TABLE:
        return float(reader.getValue(xpath + '/density/constant'))
    raise KeyError(spec)


def _tableViscosityOrRaise(reader, xpath, spec):
    """Averaging path (getViscosity): a Table set has no closed form here, so the constant stored beside
    it stands in; the tables are the real data. Anything else is still a KeyError."""
    if spec == TransportSpecification.TABLE:
        return float(reader.getValue(xpath + '/transport/viscosity'))
    raise KeyError(spec)


# FA-RG2-8: a direct seed counts only for a field the active model solves; a stated omega in a
# k-epsilon case (or a stated k in Spalart-Allmaras) no longer re-derives 0/nut and 0/alphat.
def _Region_modelSolves(self, field: str) -> bool:
    try:
        from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB
        from foamflow.openfoam.v13.turbulence_registry import TurbulenceRegistry
        key = TurbulenceModelsDB.getModelKey(self._db)
        model = TurbulenceRegistry.instance().get_model(key)
    except Exception:   # no registry entry: keep the seed (previous behaviour)
        return True
    return model is None or field in model.required_fields


Region._modelSolves = _Region_modelSolves


# T8-S2 SP-007 (and its RX2 face, compressibleVoF with a mixture phase): a mixture
# material carries no molecularWeight or density of its own; its species do. getDensity
# used to read <mixture>/molecularWeight and raised LookupError at Generate. A mixture
# entry is now expanded into its species by mass fraction (the composition the region
# stores, as Region.__init__ reads it above; with none stored, the primary specie), and
# each specie's density is evaluated as before. End-of-file override so no cited line moves.
def mixture_composition(reader, mid: str, rname=None) -> list:
    """[(specie mid, mass fraction)] of mixture `mid`: the region's stored initial
    composition (`rname`, else the first region that stores one), else the primary specie."""
    regions = [rname] if rname is not None else list(reader.getRegions())
    for r in regions:
        try:
            comp = MaterialDB.getMaterialComposition(
                RegionDB.getXPath(r) + '/initialization/initialValues/species', mid)
        except (LookupError, ValueError, TypeError, AttributeError):
            comp = []
        comp = [(m, y) for m, y in comp if y > 0]
        if comp:
            return comp
    primary = MaterialDB.getPrimarySpecie(mid)
    if not primary:
        raise LookupError(f'mixture {mid} has no species to take its density from')
    return [(primary, 1.0)]


def _expand_mixtures(reader, materials, rname=None) -> list:
    from foamflow.base.material.material import MaterialType
    out = []
    for mid, rate in materials:
        try:
            mtype = reader.getValue(MaterialDB.getXPath(mid) + '/type')
        except (LookupError, ValueError, TypeError):
            mtype = None
        if mtype == MaterialType.MIXTURE.value:
            out.extend((smid, float(rate) * float(y)) for smid, y in mixture_composition(reader, mid, rname))
        else:
            out.append((mid, rate))
    return out


_CoreDBReader_getDensity_before_mixtures = CoreDBReader.getDensity


def _CoreDBReader_getDensity(self, materials, t: float, p: float) -> float:
    return _CoreDBReader_getDensity_before_mixtures(self, _expand_mixtures(self, materials), t, p)


CoreDBReader.getDensity = _CoreDBReader_getDensity
