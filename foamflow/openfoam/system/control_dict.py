#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow_core.math import calculateDirectionsByRotation
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.openfoam.system.writers.base import DictWriter
from foamflow.openfoam.system.writers.control_dict_writers import V13ControlDictWriter

from foamflow.app import app
from foamflow.base.base import DirectionSpecificationMethod
from foamflow.base.constants import FieldType, VectorComponent, FieldCategory
from foamflow.base.dynamic_mesh.dynamic_mesh import MotionType
from foamflow.base.dynamic_mesh.moving_boundary import PointMotionType
from foamflow.base.field import HEAT_TRANSFER_COEFF, WALL_HEAT_FLUX, AGE, MACH_NUMBER, Q, TOTAL_PRESSURE, VORTICITY
from foamflow.base.field import WALL_SHEAR_STRESS, WALL_Y_PLUS, CELSIUS_TEMPERATURE
from foamflow.base.material.material import Phase
from foamflow.base.monitor.monitor import MonitorManager, ForceMonitorConfiguration, PointMonitorConfiguration
from foamflow.base.monitor.monitor import SurfaceMonitorConfiguration, VolumeMonitorConfiguration
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, WallMotion
from foamflow.coredb.cell_zone_db import CellZoneDB
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.numerical_db import NumericalDB
from foamflow.coredb.reference_values_db import ReferenceValuesDB
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.run_calculation_db import RunCalculationDB, TimeSteppingMethod
from foamflow.coredb.scalar_model_db import ScalarSpecificationMethod, UserDefinedScalarsDB
from foamflow.mesh.vtk_loader import isPointInDataSet
from foamflow.openfoam.file_system import FileSystem
from foamflow.openfoam.function_objects.collateral_fields import foAgeMonitor, foHeatTransferCoefficientMonitor
from foamflow.openfoam.function_objects.collateral_fields import foMachNumberMonitor, foQMonitor
from foamflow.openfoam.function_objects.collateral_fields import foTotalPressureMonitor, foVorticityMonitor
from foamflow.openfoam.function_objects.collateral_fields import foWallHeatFluxMonitor, foWallShearStressMonitor
from foamflow.openfoam.function_objects.collateral_fields import foWallYPlusMonitor, foCelsiusTemperatureMonitor
from foamflow.openfoam.function_objects.components import foComponentsMonitor
from foamflow.openfoam.function_objects.force_coeffs import foForceCoeffsMonitor
from foamflow.openfoam.function_objects.forces import foForcesMonitor
from foamflow.openfoam.function_objects.mag import foMagMonitor
from foamflow.openfoam.function_objects.patch_probes import foPatchProbesMonitor
from foamflow.openfoam.function_objects.probes import foProbesMonitor
from foamflow.openfoam.function_objects.surface_field_value import SurfaceReportType, foSurfaceFieldValueMonitor
from foamflow.openfoam.function_objects.vol_field_value import VolumeType, foVolFieldValueMonitor
from foamflow.openfoam.solver import findSolver
from foamflow.openfoam.solver_field import getAvailableFlowFields, getSolverFieldName
from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService

from .fv_options import generateSourceTermField, generateFixedValueField


def _getSolverInfoFields(rname: str)->list[str]:
    db = coredb.CoreDB()

    solveFlow = db.getBool(NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/advanced/equations/flow')
    solveEnergy = (db.getAttribute(NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/advanced/equations/energy', 'disabled') == 'false')
    solveUDS = db.getBool(NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/advanced/equations/UDS')

    mid = RegionDB.getMaterial(rname)
    phase = MaterialDB.getPhase(mid)

    fields: list[str] = []

    if solveFlow and phase != Phase.SOLID:
        for f in getAvailableFlowFields():
            fields.append(getSolverFieldName(f))

    if solveEnergy:
        if ModelsDB.isEnergyModelOn():
            fields.append('h')

    if solveUDS and phase != Phase.SOLID:
        for _, fieldName in CoreDBReader().getUserDefinedScalars():
            fields.append(fieldName)

    return fields


def getFieldValue(field) -> list:
    value = {
        'pressure': 'p',    # 'modifiedPressure': 'p_rgh',
        'speed': 'mag(U)',
        'xVelocity': 'Ux',  # Ux
        'yVelocity': 'Uy',  # Uy
        'zVelocity': 'Uz',  # Uz
        'turbulentKineticEnergy': 'k',
        'turbulentDissipationRate': 'epsilon',
        'specificDissipationRate': 'omega',
        'modifiedTurbulentViscosity': 'nuTilda',
        'temperature': 'T',
        'density': 'rho',
        'phi': 'phi',
        'material': '',
    }
    if field not in value:
        raise ValueError
    return [value[field]]


def getOperationValue(option) -> str:
    value = {
        # Surface
        'areaWeightedAverage': 'weightedAreaAverage',
        'Integral': 'areaIntegrate',
        'flowRate': 'sum',  # fields : phi
        'minimum': 'min',
        'maximum': 'max',
        'cov': 'CoV',
        # Volume
        'volumeAverage': 'volAverage',
        'volumeIntegral': 'volIntegrate',
    }
    if option not in value:
        raise ValueError
    return value[option]


def getRegionNumbers() -> dict:
    db = coredb.CoreDB()

    regionNum = {}
    regions = db.getRegions()
    for ii, dd in enumerate(regions):
        regionNum[dd] = ii
    return regionNum


def isAtmosphericWall(bcid):
    db = coredb.CoreDB()
    xpath = BoundaryDB.getXPath(bcid)

    return (db.getValue(xpath + '/wall/velocity/wallMotion/type') == WallMotion.STATIONARY_WALL.value
            and db.getBool(xpath + '/wall/velocity/wallMotion/stationaryWall/atmosphericWall'))


def collateralFOName(field, rname):
    return f'collateral_{field.codeName}_{rname}'


# ── Generic user-time (time-control) emitters (v46) ──────────────────────────
# Registry mapping a user-time TYPE to a callable that returns its controlDict
# `userTime` sub-dictionary. Adding a new user time = registering one emitter;
# no call site inspects the type. `real` returns {} so no block is written
# (default seconds behaviour — controlDict stays byte-unchanged for every
# non-user-time case).
_USER_TIME_EMITTERS = {
    'real':   lambda db: {},
    'engine': lambda db: {'type': 'engine', 'omega': RunCalculationDB.getEngineOmega(db)},
}


def _user_time_dict(db) -> dict:
    ut_type = RunCalculationDB.getUserTimeType(db)
    emitter = _USER_TIME_EMITTERS.get(ut_type)
    return emitter(db) if emitter else {}


class ControlDict(DictionaryFile):
    def __init__(self):
        super().__init__(FileSystem.caseRoot(), self.systemLocation(), 'controlDict')
        self._data = None
        self._db = None
        self._writeControl = 'runTime'
        self._writeInterval = None
        self._writer = DictWriter.for_backend(V13ControlDictWriter)

    def build(self):
        if self._data is not None:
            return self

        self._db = CoreDBReader()
        xpath = RunCalculationDB.RUN_CALCULATION_XPATH + '/runConditions'

        endTime = None
        deltaT = None
        adjustTimeStep = 'no'
        if GeneralDB.isTimeTransient():
            endTime = self._db.getValue(xpath + '/endTime')
            timeSteppingMethod = self._db.getValue(xpath + '/timeSteppingMethod')
            self._writeInterval = self._db.getValue(xpath + '/reportIntervalSeconds')
            if timeSteppingMethod == TimeSteppingMethod.FIXED.value:
                deltaT = self._db.getValue(xpath + '/timeStepSize')
            elif timeSteppingMethod == TimeSteppingMethod.ADAPTIVE.value:
                deltaT = self._db.getValue(xpath + '/timeStepSize')
                self._writeControl = 'adjustableRunTime'
                adjustTimeStep = 'yes'
        else:
            endTime = self._db.getValue(xpath + '/numberOfIterations')
            deltaT = 1
            self._writeInterval = self._db.getValue(xpath + '/reportIntervalSteps')

        purgeWrite = 0
        if self._db.getValue(xpath + '/retainOnlyTheMostRecentFiles') == 'true':
            purgeWrite = self._db.getValue(xpath + '/maximumNumberOfDataFiles')

        solver_key = findSolver()

        # Generation is always a fresh run from the GUI start time. Continue
        # is an explicit run mode that patches these entries before launch.
        startTime = RunCalculationDB.getStartTime(self._db)
        try:
            startTimeNonZero = float(startTime) != 0.0
        except (TypeError, ValueError):
            startTimeNonZero = False

        self._data = {
            **self._writer.application_fields(solver_key),
            'startFrom': 'startTime',
            'startTime': startTime if startTimeNonZero else 0,
            'stopAt': 'endTime',
            'endTime': endTime,
            'deltaT': deltaT,
            'writeControl': self._writeControl,
            'writeInterval': self._writeInterval,
            'purgeWrite': purgeWrite,
            # Force ASCII output: the GUI re-reads fields with PyFoam, which
            # cannot parse binary-format files. Writing ASCII keeps saved runs
            # readable and avoids the destructive regenerate-from-binary fallback.
            # (The /dataWriteFormat setting no longer selects binary.)  2026-06-23
            'writeFormat': 'ascii',
            'writePrecision': self._db.getValue(xpath + '/dataWritePrecision'),
            'writeCompression': 'off',
            'writeAtEnd': 'true',
            'timeFormat': 'general',
            'timePrecision': self._db.getValue(xpath + '/timePrecision'),
            'runTimeModifiable': 'yes',
            'adjustTimeStep': adjustTimeStep,
            'maxCo': self._db.getValue(xpath + '/maxCourantNumber'),
            'maxDi': self._db.getValue(xpath + '/maxDiffusionNumber'),
            'functions': {}
        }

        # maxDeltaT belongs beside maxCo: with adjustTimeStep on, OpenFOAM caps
        # the Courant-derived step at this value, and every tutorial that bounds
        # its step writes it HERE (biconic25-55Run35 pins maxDeltaT 1). The GUI
        # collected the value on the Run Conditions page and then never wrote it
        # to controlDict, so an adjustable run had no upper bound at all — which
        # is why fvSolution grew a shockFluid-only workaround emitting the pair
        # into PIMPLE instead.
        if adjustTimeStep == 'yes':
            try:
                _max_dt = self._db.getValue(xpath + '/maxDeltaT')
            except (LookupError, ValueError, TypeError):
                _max_dt = ''
            if _max_dt is not None and str(_max_dt).strip():
                self._data['maxDeltaT'] = _max_dt

        # graphFormat: read by randomProcesses' writeEk (the OU-forced isotropic
        # turbulence energy-spectrum output, boxTurb16). It has no default, so
        # the run aborts with "keyword graphFormat is undefined in dictionary
        # .../controlDict" when an OUForce case writes its spectrum. Emitted only
        # for that model so ordinary cases keep a lean controlDict.
        try:
            from foamflow.coredb.models_db import ModelsDB
            if (ModelsDB.getConstantFvModels(self._db)
                    .get('ouForce', {}).get('enabled')):
                self._data['graphFormat'] = 'raw'
        except (LookupError, ValueError, TypeError, AttributeError, KeyError, NameError):
            pass

        # v46: generic user-time (controlDict time-control). Emit a `userTime`
        # block via the type registry; `real` yields nothing (default seconds),
        # `engine` yields `{type engine; omega N [rpm];}`. Driven by the selected
        # user-time TYPE, never by the dynamic-mesh mover — so any transient case
        # can pick a user time and the two axes stay decoupled.
        userTime = _user_time_dict(self._db)
        if userTime:
            self._data['userTime'] = userTime

        # Frozen-flow wrapper (2026-06-12, Test 5 pitzDailyScalarTransport):
        # when /general/solverWrapper is 'functions', emit
        #   solver functions; subSolver <resolved module>;
        # so foamRun only executes function objects (e.g. scalarTransport)
        # over the frozen precursor fields, matching the stock tutorial.
        # The optional element is absent by default, so behavior is unchanged
        # for all other cases.
        try:
            from foamflow.coredb import coredb as _coredb
            _cdb = _coredb.CoreDB()
            if _cdb.exists('/general/solverWrapper'):
                wrapper = _cdb.getValue('/general/solverWrapper')
                if wrapper == 'functions' and self._data.get('solver') and self._data['solver'] != 'functions':
                    self._data['subSolver'] = self._data['solver']
                    self._data['solver'] = 'functions'
        except Exception:
            import logging
            logging.getLogger(__name__).exception('Failed to apply solverWrapper; using resolved solver as-is.')

        if ModelsDB.isMultiphaseModelOn():
            self._data['maxAlphaCo'] = self._db.getValue(xpath + '/VoFMaxCourantNumber')

        libs = []
        if (BoundaryDB.getBoundaryConditionsByType(BoundaryType.ABL_INLET)
                or any([isAtmosphericWall(bcid)
                        for bcid, _ in BoundaryDB.getBoundaryConditionsByType(BoundaryType.WALL)])):
            libs.append('atmosphericModels')

        dm = DynamicMeshService().getDynamicMesh()
        if dm.motionType == MotionType.MOVING_BOUNDARY:
            if any([mb.pointMotionType == PointMotionType.RIGID_BODY_MOTION  for mb in dm.movingBoundaries]):
                libs.append('sixDoFRigidBodyMotion')

        # specieTransfer*/semiPermeableBaffle* patchFields (membrane) live in
        # libspecieTransfer.so, which foamRun does NOT autoload — the tutorial
        # ships `libs ("libspecieTransfer.so")`. Detect them in the custom-BC
        # store and register the lib.
        try:
            import json as _json
            from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition
            _store = BoundaryCondition._get_custom_bc_store()
            _txt = _json.dumps({
                'instances': getattr(_store, '_instances', {}),
                'field_bcs': getattr(_store, '_field_bcs', {}),
                'presets': getattr(_store, '_presets', {}),
            }, default=str)
            _needs = 'specieTransfer' in _txt or 'semiPermeableBaffle' in _txt
            # The structured per_phase_bc path stores these BC types as coredb
            # phaseFieldBC elements (not the custom-BC store), so scan those too —
            # otherwise a membrane case authored through PerPhaseFieldBCWidget
            # loses `libs ("libspecieTransfer.so")` and the solver aborts with
            # "Unknown patchField type specieTransferTemperature".
            if not _needs:
                _root = coredb.CoreDB().getRoot()
                for _el in _root.iter('{https://foamflow.org}phaseFieldBC'):
                    _t = _el.text or ''
                    if 'specieTransfer' in _t or 'semiPermeableBaffle' in _t:
                        _needs = True
                        break
            if _needs and 'specieTransfer' not in libs:
                libs.append('specieTransfer')
        except Exception:
            import logging
            logging.getLogger(__name__).debug('specieTransfer lib probe failed', exc_info=True)

        # One-way v13 Lagrangian cloud. A cloud exists only because something
        # constructs it; for one-way coupling that something is a function
        # object, and its KEYWORD becomes the cloud name that names
        # {0,constant,system}/Lagrangian/<name>/. Without this entry the whole
        # Lagrangian tree is read by nothing and the case silently runs
        # single-phase — no error, no warning.
        #
        # It goes in controlDict's `functions`, NOT in a new system/functions
        # file: functionObjectList.C prefers system/functions when it exists and
        # then IGNORES controlDict's functions sub-dict with only a warning, so
        # creating that file would silently discard every monitor, probe and
        # expression FoamFlow authors. (TJunction's tutorial does use
        # system/functions; matching its FILE layout would cost the case all of
        # its other function objects.)
        #
        # libLagrangianCloud.so is registered at case level because the
        # controlDict serializer emits no per-FO `libs` entry; no solver module
        # links the library, so without this the FO type does not resolve.
        try:
            from foamflow.base.model.DPM_model import DPMModelManager, DPMParticleType
            if DPMModelManager.particleType() != DPMParticleType.NONE:
                for _c in (DPMModelManager.properties().clouds or []):
                    if (getattr(_c, 'framework', '') != 'v13Lagrangian'
                            or _c.coupling_mode == 'twoWayFvModel'):
                        continue
                    self._data['functions'][_c.name] = {
                        'type': _c.cloud_type,
                        'executeControl': 'timeStep',
                        'writeControl': 'writeTime',
                    }
                    if 'LagrangianCloud' not in libs:
                        libs.append('LagrangianCloud')
        except (AssertionError, LookupError, AttributeError, ValueError):
            import logging
            logging.getLogger(__name__).debug(
                'v13 Lagrangian cloud function-object probe failed', exc_info=True)

        if len(libs) > 0:
            self._data['libs'] = self._writer.adjust_libs(libs)

        if RegionDB.isMultiRegion():
            region_solvers = {}
            film_region_name = ModelsDB.getFilmParams().get('filmRegionName', 'film')
            for rname in self._db.getRegions():
                if ModelsDB.isFilmModelOn() and rname == film_region_name:
                    region_solvers[rname] = 'film'
                else:
                    region_props = self._db.getRegionProperties(rname)
                    if region_props.isFluid():
                        region_solvers[rname] = 'fluid'
                    else:
                        region_solvers[rname] = 'solid'
            self._data['regionSolvers'] = region_solvers
            self._data.update(self._writer.multi_region_application())

        # calling order is important for these three function objects
        # scalar transport FO should be called first so that monitoring and residual can refer the scalar fields

        if self._db.getBool(NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/advanced/equations/UDS'):
            self._appendScalarTransportFunctionObjects()

        self._appendCollateralFieldsFunctionObjects(
            NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/advanced/collateralFields')

        self._appendMonitoringFunctionObjects()

        self._appendResidualFunctionObjects()

        # NOTE: no wall-heat-flux functionObject is authored. The v13 `wallHeatFlux`
        # FO lives in libfieldFunctionObjects.so, but the controlDict functions
        # serializer does not emit the per-FO `libs` entry, so the lib never loads
        # and the solver aborts "Unknown function type wallHeatFlux" on every
        # radiation case. It is optional post-processing (the harness strips
        # system/functions anyway), so it is omitted rather than crash the run.
        # (Re-add once the controlDict writer emits `libs` for function objects.)

        # Reorder functions so that scalarTransport/expression/coded FOs run first, followed by consumers
        ordered_funcs = {}
        # 1. First keep scalarTransport FOs (if they exist)
        for key, val in self._data['functions'].items():
            if val.get('type') == 'scalarTransport':
                ordered_funcs[key] = val

        # 2. Then all expression FOs (coded, exprField, or having _generated_field)
        for key, val in self._data['functions'].items():
            if val.get('type') == 'scalarTransport':
                continue
            is_expr = (
                val.get('type') in ('coded', 'exprField') or
                '_generated_field' in val or
                key.startswith('expr_') or
                'TCelsius' in key
            )
            if is_expr:
                ordered_funcs[key] = val

        # 3. Then everything else (consumers)
        for key, val in self._data['functions'].items():
            if key not in ordered_funcs:
                ordered_funcs[key] = val

        self._data['functions'] = ordered_funcs

        # Call ordering assertion before writing
        from foamflow.openfoam.function_objects.expression_codegen import assert_expression_ordering
        assert_expression_ordering(self._data['functions'])

        # Adjust all function objects for backend compatibility (e.g., strip 'libs' for v13)
        for fo_name in list(self._data['functions']):
            self._data['functions'][fo_name] = self._writer.adjust_function_object(
                fo_name, self._data['functions'][fo_name])

        return self

    def _appendScalarTransportFunctionObjects(self):
        for scalarID, fieldName in self._db.getUserDefinedScalars():
            fvOptions = {}
            for rname in self._db.getRegions():
                for czid, czname in self._db.getCellZones(rname):
                    fullName = f'{rname}_{czname}' if rname else czname

                    sourceTermXPath = f'{CellZoneDB.getXPath(czid)}/sourceTerms/userDefinedScalars/scalarSource[scalarID="{scalarID}"]'
                    if self._db.getAttribute(sourceTermXPath, 'disabled') == 'false':
                        fvOptions[f'scalarSource_{fullName}_{fieldName}'] = generateSourceTermField(
                            czname, sourceTermXPath, fieldName)

                    fixedValueXPath = f'{CellZoneDB.getXPath(czid)}/fixedValues/userDefinedScalars/scalar[scalarID="{scalarID}"]/value'
                    if self._db.getAttribute(fixedValueXPath, 'disabled') == 'false':
                        fvOptions[f'fixedValue_{fullName}_{fieldName}'] = generateFixedValueField(
                            czname, fixedValueXPath, fieldName)

            self._data['functions'][fieldName] = {
                'type': 'scalarTransport',
                'field': fieldName,
                'schemesField': 'scalar',
                'nCorr': '0' if not GeneralDB.isTimeTransient() else self._db.getValue(NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/numberOfCorrectors'),
                'tolerance': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/momentum/absolute'),
                'writeControl': self._writeControl,
                'writeInterval': self._writeInterval,
            }

            if fvOptions:
                key = 'fvModels'
                self._data['functions'][fieldName][key] = fvOptions

            xpath = UserDefinedScalarsDB.getXPath(scalarID)
            specificationMethod = self._db.getValue(xpath + '/diffusivity/specificationMethod')
            if specificationMethod == ScalarSpecificationMethod.CONSTANT.value:
                coeff = float(self._db.getValue(xpath + '/diffusivity/constant'))
                self._data['functions'][fieldName]['D'] = coeff if coeff > 0 else '1e-10'
            # elif specificationMethod == ScalarSpecificationMethod.TURBULENT_VISCOSITY.value:
            #     self._data['functions'][fieldName]['nut'] = 'nut'
            elif specificationMethod == ScalarSpecificationMethod.LAMINAR_AND_TURBULENT_VISCOSITY.value:
                coeff = float(self._db.getValue(xpath + '/diffusivity/laminarAndTurbulentViscosity/laminarViscosityCoefficient'))
                self._data['functions'][fieldName]['alphaD'] = coeff if coeff > 0 else '1e-10'
                coeff = float(self._db.getValue(xpath + '/diffusivity/laminarAndTurbulentViscosity/turbulentViscosityCoefficient'))
                self._data['functions'][fieldName]['alphaDt'] = coeff if coeff > 0 else '1e-10'

            if rname := self._db.getValue(xpath + '/region'):
                self._data['functions'][fieldName]['region'] = rname

            mid = self._db.getValue(xpath + '/material')
            if mid != '0':
                self._data['functions'][fieldName]['phase'] = 'alpha.' + MaterialDB.getOpenfoamName(mid)

    def _appendMonitoringFunctionObjects(self):
        for monitor in MonitorManager.getForceMonitors():
            patches = [BoundaryDB.getBoundaryName(bcid) for bcid in monitor.boundaries]
            self._data['functions'][monitor.monitorBase.functionName + '_forces'] = self._generateForces(
                monitor, patches)
            self._data['functions'][monitor.monitorBase.functionName] = self._generateForceMonitor(monitor, patches)

        for monitor in MonitorManager.getPointMonitors():
            if monitorFunction := self._generatePointMonitor(monitor):
                self._data['functions'][monitor.monitorBase.functionName] = monitorFunction

        for monitor in MonitorManager.getSurfaceMonitors():
            if monitorFunction := self._generateSurfaceMonitor(monitor):
                self._data['functions'][monitor.monitorBase.functionName] = monitorFunction

        for monitor in MonitorManager.getVolumeMonitors():
            if monitorFunction := self._generateVolumeMonitor(monitor):
                self._data['functions'][monitor.monitorBase.functionName] = monitorFunction

        # Registry-backed function object monitors
        from foamflow.openfoam.function_objects.registry import get_function_object_registry
        from foamflow.openfoam.function_objects.expression_resolver import build_expression_function_objects
        import importlib
        import inspect

        registry = get_function_object_registry()
        for monitor in MonitorManager.getFunctionObjectMonitors():
            expr_fields = []
            if monitor.expressionRefs:
                expr_funcs, expr_fields = build_expression_function_objects(
                    monitor.expressionRefs,
                    fallback_region=monitor.region,
                    interval=int(monitor.monitorBase.writeInterval)
                )
                self._data['functions'].update(expr_funcs)

            spec = registry.get(monitor.functionObjectKey)
            dotted = spec.writer_functions.get('monitor')
            if dotted:
                module_name, func_name = dotted.rsplit('.', 1)
                module = importlib.import_module(module_name)
                writer_func = getattr(module, func_name)

                sig = inspect.signature(writer_func)
                args = []
                for param_name, param in sig.parameters.items():
                    if param_name == 'fields':
                        args.append(monitor.fields + expr_fields)
                    elif param_name == 'patches':
                        resolved_patches = []
                        for patch_ref in monitor.patches:
                            try:
                                resolved_patches.append(BoundaryDB.getBoundaryName(patch_ref))
                            except Exception:
                                resolved_patches.append(str(patch_ref))
                        args.append(resolved_patches)
                    elif param_name in ('region', 'rname'):
                        args.append(monitor.region)
                    elif param_name in ('interval', 'writeInterval'):
                        args.append(int(monitor.monitorBase.writeInterval))
                    elif param.default is not inspect.Parameter.empty:
                        args.append(param.default)
                    else:
                        if param_name == 'cofr':
                            args.append([0, 0, 0])
                        elif param_name == 'pRef':
                            args.append(0.0)
                        else:
                            raise ValueError(f"Unknown parameter {param_name} for writer function {dotted}")

                self._data['functions'][monitor.monitorBase.functionName] = writer_func(*args)

    def _appendResidualFunctionObjects(self):
        from foamflow.openfoam.backend import get_backend, OpenFoamBackend
        if get_backend() == OpenFoamBackend.OPENFOAM_V13:
            return

        regions = self._db.getRegions()
        regionNum = getRegionNumbers()

        for rname in regions:   # [''] is single region.
            rgid = regionNum[rname]

            residualsName = f'solverInfo_{rgid}'

            fields = _getSolverInfoFields(rname)

            if len(fields) == 0:
                continue

            self._data['functions'][residualsName] = {
                'type': 'solverInfo',
                'executeControl': 'timeStep',
                'executeInterval': '1',
                'writeResidualFields': 'no',
                'fields': fields
            }
            if rname != '':
                self._data['functions'][residualsName].update({'region': rname})

    def _appendAdditionalFO(self, monitorField, rname):
        field = monitorField.field

        if field.type == FieldType.VECTOR:
            if monitorField.component == VectorComponent.MAGNITUDE and 'mag1' not in self._data['functions']:
                self._data['functions']['mag1'] = foMagMonitor('U', rname, 1)
            elif 'components1' not in self._data['functions']:
                self._data['functions']['components1'] = foComponentsMonitor('U', rname, 1)

            return

        if field.category != FieldCategory.COLLATERAL:
            return

        foName = collateralFOName(field, rname)
        if foName in self._data['functions']:
            return

        if ModelsDB.isEnergyModelOn():
            if field == HEAT_TRANSFER_COEFF:
                plainWalls  = [bcname for _, bcname in BoundaryDB.getBoundaryConditionsByType(BoundaryType.WALL, rname)]
                thermowalls = [bcname for _, bcname in BoundaryDB.getBoundaryConditionsByType(BoundaryType.THERMO_COUPLED_WALL, rname)]
                patches = plainWalls + thermowalls
                self._data['functions'][foName] = foHeatTransferCoefficientMonitor(rname, patches, 1)
            elif field == WALL_HEAT_FLUX:
                self._data['functions'][foName] = foWallHeatFluxMonitor(rname, 1)
            elif field == CELSIUS_TEMPERATURE:
                self._data['functions'][foName] = foCelsiusTemperatureMonitor(rname, 1)

        if self._db.getRegionProperties(rname).isFluid():
            if not GeneralDB.isTimeTransient():
                if field == AGE:
                    self._data['functions'][foName] = foAgeMonitor(rname, 1)

            if ModelsDB.isEnergyModelOn():
                if field == MACH_NUMBER:
                    self._data['functions'][foName] = foMachNumberMonitor(rname, 1)

            if field == Q:
                self._data['functions'][foName] = foQMonitor(rname, 1)
            elif field == TOTAL_PRESSURE:
                self._data['functions'][foName] = foTotalPressureMonitor(rname, 1)
            elif field == VORTICITY:
                self._data['functions'][foName] = foVorticityMonitor(rname, 1)
            elif field == WALL_SHEAR_STRESS:
                self._data['functions'][foName] = foWallShearStressMonitor(rname, 1)
            elif field == WALL_Y_PLUS:
                self._data['functions'][foName] = foWallYPlusMonitor(rname, 1)

    def _generateForces(self, monitor: ForceMonitorConfiguration, patches):
        referencePressure = float(self._db.getValue(ReferenceValuesDB.REFERENCE_VALUES_XPATH + '/pressure'))
        operatingPressure = float(self._db.getValue(GeneralDB.OPERATING_CONDITIONS_XPATH + '/pressure'))
        pRef = referencePressure + operatingPressure

        data = foForcesMonitor(
            patches, monitor.centerOfRotation.toFloatList(), pRef, monitor.region, int(monitor.monitorBase.writeInterval))

        return data

    def _generateForceMonitor(self, monitor: ForceMonitorConfiguration, patches):
        aRef = float(self._db.getValue(ReferenceValuesDB.REFERENCE_VALUES_XPATH + '/area'))
        lRef = float(self._db.getValue(ReferenceValuesDB.REFERENCE_VALUES_XPATH + '/length'))
        magUInf = float(self._db.getValue(ReferenceValuesDB.REFERENCE_VALUES_XPATH + '/velocity'))
        rhoInf = float(self._db.getValue(ReferenceValuesDB.REFERENCE_VALUES_XPATH + '/density'))
        dragDir = monitor.forceDirection.dragDirection.toFloatList()
        liftDir = monitor.forceDirection.liftDirection.toFloatList()

        if monitor.forceDirection.specificationMethod == DirectionSpecificationMethod.AOA_AOS:
            dragDir, liftDir = calculateDirectionsByRotation(
                dragDir, liftDir,
                float(monitor.forceDirection.angleOfAttack), float(monitor.forceDirection.angleOfSideslip))

        referencePressure = float(self._db.getValue(ReferenceValuesDB.REFERENCE_VALUES_XPATH + '/pressure'))
        operatingPressure = float(self._db.getValue(GeneralDB.OPERATING_CONDITIONS_XPATH + '/pressure'))
        pRef = referencePressure + operatingPressure

        data = foForceCoeffsMonitor(patches, aRef, lRef, magUInf, rhoInf, dragDir, liftDir,
                                    monitor.centerOfRotation.toFloatList(), pRef, monitor.region,
                                    int(monitor.monitorBase.writeInterval))

        return data

    def _generatePointMonitor(self, monitor: PointMonitorConfiguration):
        if monitor.snapOntoBoundary == '0':
            if not monitor.region:
                for name in self._db.getRegions():
                    if isPointInDataSet(monitor.coordinate.toFloatList(), app.internalMeshActor(name).dataSet):
                        monitor.region = name
                        MonitorManager.updatePointMonitorRegion(monitor.monitorBase.uuid, name)
                        break
                else:
                    return None

            self._appendAdditionalFO(monitor.field, monitor.region)
            data = foProbesMonitor(
                monitor.field.openfoamField(), monitor.coordinate.toFloatList(), monitor.region,
                int(monitor.monitorBase.writeInterval))
        else:
            boundary = BoundaryDB.getBoundaryName(monitor.snapOntoBoundary)
            rname = BoundaryDB.getBoundaryRegion(monitor.snapOntoBoundary)
            self._appendAdditionalFO(monitor.field, rname)
            data = foPatchProbesMonitor(
                boundary, monitor.field.openfoamField(), monitor.coordinate.toFloatList(), rname,
                int(monitor.monitorBase.writeInterval))

        return data

    def _generateSurfaceMonitor(self, monitor: SurfaceMonitorConfiguration):
        patchName = BoundaryDB.getBoundaryName(monitor.surface)
        rname = BoundaryDB.getBoundaryRegion(monitor.surface)

        if monitor.reportType == SurfaceReportType.MASS_FLOW_RATE:
            fieldText = 'phi'
        elif monitor.reportType == SurfaceReportType.VOLUME_FLOW_RATE:
            fieldText = 'U'
        else:
            fieldText = monitor.field.openfoamField()

        self._appendAdditionalFO(monitor.field, rname)
        data = foSurfaceFieldValueMonitor(
            patchName, fieldText, monitor.reportType, rname, int(monitor.monitorBase.writeInterval))

        return data

    def _generateVolumeMonitor(self, monitor: VolumeMonitorConfiguration):
        region = CellZoneDB.getCellZoneRegion(monitor.volume)

        name = CellZoneDB.getCellZoneName(monitor.volume)
        if CellZoneDB.isRegion(name):
            volumeType = VolumeType.All
            volumeName = None
        else:
            volumeType = VolumeType.CELLZONE
            volumeName = name

        self._appendAdditionalFO(monitor.field, region)
        data = foVolFieldValueMonitor(
            volumeType, volumeName, monitor.field.openfoamField(), monitor.reportType, region,
            int(monitor.monitorBase.writeInterval))

        return data

    def _appendCollateralFieldsFunctionObjects(self, xpath):
        for rname in self._db.getRegions():

            if ModelsDB.isEnergyModelOn():
                if self._db.getBool(xpath + '/heatTransferCoefficient'):
                    plainWalls  = [bcname for _, bcname in BoundaryDB.getBoundaryConditionsByType(BoundaryType.WALL, rname)]
                    thermowalls = [bcname for _, bcname in BoundaryDB.getBoundaryConditionsByType(BoundaryType.THERMO_COUPLED_WALL, rname)]
                    patches = plainWalls + thermowalls
                    self._data['functions'][collateralFOName(HEAT_TRANSFER_COEFF, rname)] = foHeatTransferCoefficientMonitor(rname, patches, 1)
                elif self._db.getBool(xpath + '/wallHeatFlux'):
                    self._data['functions'][collateralFOName(WALL_HEAT_FLUX, rname)] = foWallHeatFluxMonitor(rname, 1)

            region = self._db.getRegionProperties(rname)

            if region.isFluid():

                if not GeneralDB.isTimeTransient():
                    if self._db.getBool(xpath + '/age'):
                        self._data['functions'][collateralFOName(AGE, rname)] = foAgeMonitor(rname, 1)

                if ModelsDB.isEnergyModelOn():
                    if self._db.getBool(xpath + '/machNumber'):
                        self._data['functions'][collateralFOName(MACH_NUMBER, rname)] = foMachNumberMonitor(rname, 1)

                if self._db.getBool(xpath + '/q'):
                    self._data['functions'][collateralFOName(Q, rname)] = foQMonitor(rname, 1)

                if self._db.getBool(xpath + '/totalPressure'):
                    self._data['functions'][collateralFOName(TOTAL_PRESSURE, rname)] = foTotalPressureMonitor(rname, 1)

                if self._db.getBool(xpath + '/vorticity'):
                    self._data['functions'][collateralFOName(VORTICITY, rname)] = foVorticityMonitor(rname, 1)

                if self._db.getBool(xpath + '/wallShearStress'):
                    self._data['functions'][collateralFOName(WALL_SHEAR_STRESS, rname)] = foWallShearStressMonitor(rname, 1)

                if self._db.getBool(xpath + '/wallYPlus'):
                    self._data['functions'][collateralFOName(WALL_Y_PLUS, rname)] = foWallYPlusMonitor(rname, 1)
