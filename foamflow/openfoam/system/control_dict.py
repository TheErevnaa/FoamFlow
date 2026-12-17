#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow_core.math import calculateDirectionsByRotation; from foamflow.openfoam.generation_report import writer_fault
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.openfoam.system.writers.base import DictWriter
from foamflow.openfoam.system.writers.control_dict_writers import V13ControlDictWriter

class _LazyApp:  # FF-0201: resolve the foamflow.app singleton on first use, so importing this module stays headless
    def __getattr__(self, name):
        from foamflow.app import app as _app
        return getattr(_app, name)


app = _LazyApp()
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
from foamflow.coredb.run_calculation_db import RunCalculationDB, TimeSteppingMethod, getTimeControl
from foamflow.coredb.scalar_model_db import ScalarSpecificationMethod, UserDefinedScalarsDB
from foamflow.mesh.vtk_loader import isPointInDataSet
from foamflow.openfoam.file_system import FileSystem
from foamflow.openfoam.function_objects.collateral_fields import foAgeMonitor, foAgeCollateral, _additionalEntriesForMonitor, foHeatTransferCoefficientMonitor
from foamflow.openfoam.function_objects.collateral_fields import foMachNumberMonitor, foQMonitor
from foamflow.openfoam.function_objects.collateral_fields import foTotalPressureMonitor, foVorticityMonitor
from foamflow.openfoam.function_objects.collateral_fields import foWallHeatFluxMonitor, foWallShearStressMonitor
from foamflow.openfoam.function_objects.collateral_fields import foWallYPlusMonitor, foCelsiusTemperatureMonitor
from foamflow.openfoam.function_objects.cadence import monitorInterval, applyCadence  # R2-fix5 GFOS BFS-078
from foamflow.openfoam.function_objects.components import foComponentsMonitor
from foamflow.openfoam.function_objects.force_coeffs import foForceCoeffsMonitor
from foamflow.openfoam.function_objects.forces import foForcesMonitor
from foamflow.openfoam.function_objects.mag import foMagMonitor
from foamflow.openfoam.function_objects.patch_probes import foPatchProbesMonitor
from foamflow.openfoam.function_objects.probes import foProbesMonitor
from foamflow.openfoam.function_objects.surface_field_value import SurfaceReportType, foSurfaceFieldValueMonitor
from foamflow.openfoam.function_objects.vol_field_value import VolumeType, foVolFieldValueMonitor, densityWeightField
from foamflow.openfoam.solver import findSolver
from foamflow.openfoam.solver_field import getAvailableFlowFields, getSolverFieldName
from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService

from .fv_options import generateSourceTermField, generateFixedValueField


def _getSolverInfoFields(rname: str)->list[str]:
    db = coredb.CoreDB()

    solveFlow = True    # FA-RG-5: the Advanced Flow / Energy boxes are gone; PIMPLE flow /
    solveEnergy = True  # thermophysics (fluidSolutionControl.C:47-49) are the v13 switches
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
        from foamflow.openfoam.system.scalar_transport import written_scalars
        for _, fieldName in written_scalars(CoreDBReader()):  # FA-RP4-1
            fields.append(fieldName)

    return fields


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

    def _buildWithoutFinalTime(self):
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
            # Generation writes ASCII: the setup tools (setFields, mapFields, potentialFoam,
            # topoSet, mesh repair) then write ASCII start-time fields and meshes, the files the
            # GUI edits. FF-1114q (R11.14 A2.2): the /dataWriteFormat setting (default binary)
            # is written just before the solver starts and set back to ascii when it exits
            # (foamflow/openfoam/solver_write_format.py).
            'writeFormat': 'ascii',
            'writePrecision': self._db.getValue(xpath + '/dataWritePrecision'),
            'writeCompression': 'off',
            'timeFormat': 'general',
            'timePrecision': self._db.getValue(xpath + '/timePrecision'),
            'runTimeModifiable': 'yes',
            'adjustTimeStep': adjustTimeStep,
            # FA-RG3-13: solidDisplacement reads no maxCo (only the fluid/film modules do)
            **({} if getattr(solver_key, 'solver_module', None) == 'solidDisplacement'
               else {'maxCo': self._db.getValue(xpath + '/maxCourantNumber')}),
            # GG-211/GG-247: v13 never reads `maxDi` (readTimeControls.H takes only
            # maxCo, maxAlphaCo and maxDeltaT), so it is written only where the Run
            # Conditions page offers the field -- a multi-region adaptive case.
            # FA-RG-8: maxDi is no longer written at all (solid.C:55-58 reads only
            # maxDeltaT); the Run Conditions field is gone.
            'functions': {}
        }

        # GAP-V01-7/8/9/10/11/12/14: the optional time controls of the Run Conditions page.
        # startFrom firstTime / latestTime make v13 read no startTime (Time.C:101-131);
        # stopAt nextWrite still takes endTime when present (Time.C:177-181); the
        # clockTime / cpuTime / timeStep intervals are seconds / seconds / steps (Time.C:1193-1233,
        # TimeIO.C:57-72); timeFormat is general, fixed or scientific (TimeIO.C:87-99).
        _tc = getTimeControl(self._db)
        if _tc['startFrom'] != 'startTime':
            self._data['startFrom'] = _tc['startFrom']
            del self._data['startTime']
        if _tc['stopAt'] != 'endTime':
            self._data['stopAt'] = _tc['stopAt']
        if _tc['writeControl'] != 'auto':
            self._writeControl = self._data['writeControl'] = _tc['writeControl']
            if _tc['writeControl'] != 'runTime':
                _interval = str(_tc['writeInterval']).strip()
                if _tc['writeControl'] == 'timeStep':
                    if not _interval.isdigit() or int(_interval) < 1:
                        raise ValueError('writeControl timeStep needs a write interval of at least 1 time step.')
                elif not _interval:
                    raise ValueError(f"writeControl {_tc['writeControl']} needs a write interval in seconds.")
                self._writeInterval = self._data['writeInterval'] = _interval
        if _tc['timeFormat'] != 'general':
            self._data['timeFormat'] = _tc['timeFormat']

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
            # GG-211: 1e30 is the v13 default (`great`, readTimeControls.H:38-39),
            # which the page writes because it rejects a blank field; writing it
            # adds a key the reference case does not have and bounds nothing.
            try:
                _is_unbounded = float(_max_dt) >= 1e30
            except (TypeError, ValueError):
                _is_unbounded = False
            if _max_dt is not None and str(_max_dt).strip() and not _is_unbounded:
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
            # R11.18 red2: the wrapper is read through its one getter, GeneralDB.getSolverWrapper (T9 C2 raw
            # read of /general/solverWrapper in two modules); an absent leaf reads '' there, as it did here.
            # (GeneralDB is the module-level import; a local import here would shadow it for the whole method.)
            wrapper = GeneralDB.getSolverWrapper()
            if wrapper == 'functions' and self._data.get('solver') and self._data['solver'] != 'functions':
                self._data['subSolver'] = self._data['solver']
                self._data['solver'] = 'functions'
        except Exception:
            import logging
            logging.getLogger(__name__).exception('Failed to apply solverWrapper; using resolved solver as-is.')

        # FA-RG3-9: only VoFSolver reads maxAlphaCo (VoFSolver.C:185-186), not multiphaseEuler
        if ModelsDB.anyVoFSolverRegion():
            self._data['maxAlphaCo'] = self._db.getValue(xpath + '/VoFMaxCourantNumber')

        libs = []
        if (BoundaryDB.getBoundaryConditionsByType(BoundaryType.ABL_INLET)
                or any([isAtmosphericWall(bcid)
                        for bcid, _ in BoundaryDB.getBoundaryConditionsByType(BoundaryType.WALL)])):
            libs.append('atmosphericModels')
        elif _customBCUsesAtmosphericModels():  # FA-A79-19
            libs.append('atmosphericModels')

        # MOD-030: models whose class lives in a library foamRun does not
        # autoload (kEpsilonLopesdaCosta -> libatmosphericModels) declare it in
        # the turbulence registry; load it at case level.
        try:
            from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB
            from foamflow.openfoam.v13.turbulence_registry import TurbulenceRegistry
            _tm = TurbulenceRegistry.instance().get_model(TurbulenceModelsDB.getModelKey(self._db))
            for _lib in (_tm.libs if _tm else []):
                if _lib not in libs:
                    libs.append(_lib)
        except (LookupError, AttributeError, ValueError, TypeError):
            import logging
            logging.getLogger(__name__).debug('turbulence model libs probe failed', exc_info=True)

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
            _root = coredb.CoreDB().getRoot()
            if not _needs:
                for _el in _root.iter('{https://foamflow.org}phaseFieldBC'):
                    _t = _el.text or ''
                    if 'specieTransfer' in _t or 'semiPermeableBaffle' in _t:
                        _needs = True
                        break
            # AUD-010: the boundary thermalExtras/membraneEnabled leaf makes the
            # T / specie writers emit specieTransferTemperature and
            # semiPermeableBaffleMassFraction (gbcs_thermal.membrane_*).
            if not _needs:
                for _el in _root.iter('{https://foamflow.org}membraneEnabled'):
                    if (_el.text or '').strip().lower() == 'true':
                        _needs = True
                        break
            # D9 GAP-V03-2: an adsorbing wall writes adsorptionMassFraction and
            # specieTransferVelocity / Temperature (libspecieTransfer).
            if not _needs and next(_root.iter('{https://foamflow.org}adsorption'), None) is not None:
                _needs = True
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
        # libLagrangianCloud.so: no solver module links it. Named here, then moved
        # into the cloud entry's own `libs` by _buildMovingCloudLibraries (end of
        # file, D-LIBCLOUD): at case level decomposePar loads it and aborts.
        try:
            from foamflow.base.model.DPM_model import DPMModelManager, DPMParticleType
            from foamflow.openfoam.lagrangian.cloud_placement import one_way_region_entry
            from foamflow.openfoam.lagrangian.v13_writers import v13_cloud_type_name
            if DPMModelManager.particleType() != DPMParticleType.NONE:
                for _c in (DPMModelManager.properties().clouds or []):
                    if (getattr(_c, 'framework', '') != 'v13Lagrangian'
                            or _c.coupling_mode == 'twoWayFvModel'):
                        continue
                    # `region <carrier>;` in a multi-region case: cloud_functionObject.H:57 is a regionFunctionObject
                    self._data['functions'][_c.name] = {
                        'type': v13_cloud_type_name(_c.cloud_type), 'executeControl': 'timeStep', 'writeControl': 'writeTime',
                        **one_way_region_entry(_c, self._db.getRegions())}
                    if 'LagrangianCloud' not in libs:
                        libs.append('LagrangianCloud')
        except (AssertionError, LookupError, AttributeError, ValueError):
            import logging
            logging.getLogger(__name__).debug(
                'v13 Lagrangian cloud function-object probe failed', exc_info=True)

        # Parcel clouds as the `fvModel` function object (one-way coupling, or
        # the frozen-flow `functions` wrapper): v13 fvModelFunctionObject.H and
        # tutorials/incompressibleFluid/hopperParticles system/functions.
        try:
            from foamflow.base.model.DPM_model import DPMModelManager
            if DPMModelManager.cloudsAsFunctionObject():
                _fvm = {'type': 'clouds', 'libs': ['"liblagrangianParcel.so"']}
                _names = [c.name for c in DPMModelManager.properties().clouds
                          if getattr(c, 'framework', '') != 'v13Lagrangian']
                if len(_names) > 1:
                    _fvm['clouds'] = _names
                self._data['functions']['clouds'] = {'type': 'fvModel', 'fvModel': _fvm}
        except (AssertionError, LookupError, AttributeError, ValueError):
            import logging
            logging.getLogger(__name__).debug('cloud fvModel function-object probe failed', exc_info=True)

        if len(libs) > 0:
            self._data['libs'] = self._writer.adjust_libs(libs)

        if RegionDB.isMultiRegion():
            # T8-S1 (D1, D2, D3, SP-005): every region's module comes from the
            # one shared rule, coredb/region_solver_rule.py, which the
            # foamMultiRun label, CaseSpec and the CHT region adapter also read:
            #   film region first (FA-A46-2: film.C:36 and isothermalFilm.C:47
            #   register two modules) -> its film module; solid -> solid;
            #   premixedXi -> XiFluid (XiFluid.C:37); a fluid whose OWN material
            #   is a mixture with species on -> multicomponentFluid (WB-089:
            #   v13 multiRegion/CHT/reverseBurner runs 'gas multicomponentFluid;');
            #   any other fluid -> fluid. v13 has no case-wide species switch:
            #   foamMultiRun builds each region from its own entry
            #   (regionSolvers.C:36-46, :154).
            from foamflow.coredb.region_solver_rule import region_solver_modules
            region_solvers = region_solver_modules(self._db.getRegions(), self._db)
            self._data['regionSolvers'] = region_solvers
            self._data.update(self._writer.multi_region_application())

        # calling order is important for these three function objects
        # scalar transport FO should be called first so that monitoring and residual can refer the scalar fields

        if self._db.getBool(NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/advanced/equations/UDS'):
            self._appendScalarTransportFunctionObjects()

        self._appendCollateralFieldsFunctionObjects(
            NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/advanced/collateralFields')

        self._appendMonitoringFunctionObjects()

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
            if val.get('type') in ('scalarTransport', 'phaseScalarTransport'):  # FA-RP4-1
                ordered_funcs[key] = val

        # 2. Then all expression FOs (coded, exprField, or having _generated_field)
        for key, val in self._data['functions'].items():
            if val.get('type') in ('scalarTransport', 'phaseScalarTransport'):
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

        return _mergeUserFunctionObjects(self)._appendFunctionObjectLibraries()  # FF-0105: last; user FOs first

    def _appendScalarTransportFunctionObjects(self):
        from foamflow.openfoam.system.scalar_transport import written_scalars, phase_of
        for scalarID, fieldName in written_scalars(self._db):  # FA-RP4-1: <name>.<phase> for a phase scalar
            # FA-RL2-8: per-cell-zone scalar sources and fixed values are not written here.
            # OpenFOAM 13 scalarTransport (src/functionObjects/solvers/scalarTransport/
            # scalarTransport.C:227-231) solves its equation with the mesh-level
            #     fvModels::New(mesh_) and fvConstraints::New(mesh_),
            # so a 'fvModels' sub-dictionary inside the function object is never read.
            # The zone entries go to:
            #   - constant/fvModels      scalarSource_<zone>_<field>
            #     (FvModelsConstant._addScalarSources, semiImplicitSource on <field>);
            #   - system/fvConstraints   fixedValue_<zone>_<field>
            #     (FvConstraints._addScalarFixedValues, fixedValueConstraint on <field>).
            # Both are written per region for every enabled user-defined scalar, using
            # the same generateSourceTermField / generateFixedValueField builders that
            # this method used before, so the stored zone settings are unchanged.
            # Nothing else in the function object depends on them; the diffusivity
            # block below is unchanged.
            self._data['functions'][fieldName] = {
                'type': 'scalarTransport',
                'field': fieldName,
                'schemesField': 'scalar',
                # LWB-002: v13 default; i<=nCorr_ solves (scalarTransport.C:195-199,243), not the PISO count.
                # AUD-029: the key is nCorrectors (nCorr is the deprecated spelling,
                # lookupOrDefaultBackwardsCompatible at :195-197); scalarTransport reads no `tolerance`.
                'nCorrectors': '0',
                'writeControl': self._writeControl,
                'writeInterval': self._writeInterval,
            }

            # FA-RL2-8: no 'fvModels' key is attached to the function object
            # (scalarTransport.C:227-231 reads the mesh-level fvModels and
            # fvConstraints only; see the note at the top of this loop).

            xpath = UserDefinedScalarsDB.getXPath(scalarID)
            specificationMethod = self._db.getValue(xpath + '/diffusivity/specificationMethod')
            if specificationMethod == ScalarSpecificationMethod.CONSTANT.value:
                coeff = float(self._db.getValue(xpath + '/diffusivity/constant'))  # DF-22: as entered,
                self._data['functions'][fieldName]['D'] = coeff  # D 0 is v13-valid (scalarTransport.C:185-187)
            # elif specificationMethod == ScalarSpecificationMethod.TURBULENT_VISCOSITY.value:
            #     self._data['functions'][fieldName]['nut'] = 'nut'
            elif specificationMethod == ScalarSpecificationMethod.LAMINAR_AND_TURBULENT_VISCOSITY.value:
                coeff = float(self._db.getValue(xpath + '/diffusivity/laminarAndTurbulentViscosity/laminarViscosityCoefficient'))
                self._data['functions'][fieldName]['alphaD'] = coeff  # DF-22: as entered (no 1e-10 rewrite)
                coeff = float(self._db.getValue(xpath + '/diffusivity/laminarAndTurbulentViscosity/turbulentViscosityCoefficient'))
                self._data['functions'][fieldName]['alphaDt'] = coeff  # scalarTransport.C:189-191

            if rname := self._db.getValue(xpath + '/region'):
                self._data['functions'][fieldName]['region'] = rname

            # FA-RP4-1 / GAP-V06-7: a Material target (multiphase run only, FF-0209) is
            # solved by phaseScalarTransport, which reads the phase from the field name
            # `<name>.<phase>` and takes alpha.<phase> / alphaPhi.<phase> from it; v13
            # scalarTransport reads no `phase` (phaseScalarTransport.C:282-305, 325-336).
            if phase_of(self._db, scalarID):
                self._data['functions'][fieldName]['type'] = 'phaseScalarTransport'

    def _appendMonitoringFunctionObjectsAll(self):
        for monitor in MonitorManager.getForceMonitors():
            patches = [BoundaryDB.getBoundaryName(bcid) for bcid in monitor.boundaries]
            self._data['functions'][monitor.monitorBase.functionName + '_forces'] = self._generateForces(
                monitor, patches)
            if getattr(monitor, 'coefficients', True):  # GG-807/WB-297: no companion forceCoeffs when off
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
                self._mergeExpressionFOs(expr_funcs)  # X1a D3: a shared expression keeps the finest cadence

            spec = registry.get(monitor.functionObjectKey)
            dotted = spec.writer_functions.get('monitor')
            if dotted and spec.gui.monitor_group == 'Cloud' and self._cloudReportCloudMissing(monitor):  # GG-796
                continue
            if dotted:
                module_name, func_name = dotted.rsplit('.', 1)
                module = importlib.import_module(module_name)
                writer_func = getattr(module, func_name)

                sig = inspect.signature(writer_func)
                args = []
                for param_name, param in sig.parameters.items():
                    if param_name == 'fields':
                        args.append(list(dict.fromkeys(monitor.fields + expr_fields)))  # fx4: no duplicate columns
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
                    elif param_name == 'functionObjectKey':  # R2-fix5 KFOS: the typed function objects share one writer
                        args.append(monitor.functionObjectKey)
                    elif param_name == 'options':  # R2-fix2 K
                        args.append({k: v for k, v in monitor.options.items() if k != 'cadence'})  # GFOS: cadence is applied below
                    elif param.default is not inspect.Parameter.empty:
                        args.append(param.default)
                    else:
                        if param_name == 'cofr':
                            args.append([0, 0, 0])
                        elif param_name == 'pRef':
                            args.append(0.0)
                        else:
                            raise ValueError(f"Unknown parameter {param_name} for writer function {dotted}")

                if (written := writer_func(*args)) is None:  # GG-265: v13 could not run it on this case
                    continue
                applyCadence(written, monitor.options.get('cadence'))  # R2-fix5 GFOS: any function object, any write control
                self._data['functions'][monitor.monitorBase.functionName] = written
                if spec.key in ('custom', 'rigidBodyForces') or spec.gui.monitor_group in ('Cloud', 'Typed'):  # R2-fix2 K, GG-796: its library goes case-level (FF-0105)
                    from foamflow.openfoam.function_objects.custom import librariesForCustomTypes
                    libs = list(self._data.get('libs', []))
                    if new := [lib for lib in self._writer.adjust_libs(
                            librariesForCustomTypes([monitor.options.get('type') or spec.type])) if lib not in libs]:
                        self._data['libs'] = libs + new

    @staticmethod
    def _cloudReportCloudMissing(monitor) -> bool:
        """GG-796: a cloud report of a cloud the case no longer has would stop v13 at start; say so and leave it out."""
        from foamflow.openfoam.function_objects.cloud_reports import v13CloudNames
        cloud = str(monitor.options.get('cloud') or '').strip()
        if cloud and cloud in v13CloudNames():
            return _cloudReportMassRefused(monitor, cloud)  # F5610 F5: a mass report on a kinematic cloud (end of module)
        from foamflow.openfoam.generation_report import GenerationReport
        GenerationReport.current().warn(
            f'The cloud report "{monitor.monitorBase.name}" is not written: "{cloud}" is not a v13 Lagrangian '
            f'cloud of this case. Choose another cloud for it in Monitors.')
        return True

    def _mergeExpressionFOs(self, expr_funcs):
        # X1a D3: monitors of different intervals share one expression FO; update() let the last
        # one win, so a faster consumer read a field refreshed less often than it samples.
        from math import gcd
        functions = self._data['functions']
        for name, fo in expr_funcs.items():
            old = functions.get(name)
            if old is not None:
                for key in ('executeInterval', 'writeInterval'):
                    if key in old and key in fo:
                        fo[key] = gcd(int(old[key]), int(fo[key]))
            functions[name] = fo

    def _appendExpressionFO(self, monitorField, rname):
        # X1a: a saved expression as a monitor field: its coded FO must run before the monitor,
        # every step (the collateral convention), so the monitor never samples a stale field.
        from foamflow.openfoam.function_objects.expression_resolver import build_expression_function_objects
        field = monitorField.field
        funcs, _ = build_expression_function_objects([field.expressionUuid], fallback_region=rname, interval=1)
        self._mergeExpressionFOs(funcs)

    def _appendAdditionalFO(self, monitorField, rname):
        # GFX-028: the collateral field (vorticity, wallShearStress, ...) is generated FIRST,
        if getattr(monitorField.field, 'expressionUuid', None):  # X1a: ExpressionField
            self._appendExpressionFO(monitorField, rname)
            if monitorField.field.type == FieldType.VECTOR:
                _appendVectorDerivedFO(self._data['functions'], monitorField, rname)
            return
        self._appendCollateralFO(monitorField, rname)  # then mag/components on its SOLVER name
        if monitorField.field.type == FieldType.VECTOR:
            _appendVectorDerivedFO(self._data['functions'], monitorField, rname)

    def _appendCollateralFOSinglePhase(self, monitorField, rname):
        # only a COLLATERAL field needs a function object to exist at all;
        # FieldType.VECTOR ones are then read through mag/components (GFX-028)
        field = monitorField.field

        if field.category != FieldCategory.COLLATERAL:
            return

        foName = collateralFOName(field, rname)
        if foName in self._data['functions']:
            if field == AGE and self._data['functions'][foName].get('executeControl') == 'writeTime':
                # FF-1114i: the ticked collateral age runs at write time; a monitor reads it at every step
                # (volFieldValue aborts on a missing field), so the monitor's cadence wins.
                self._data['functions'][foName].update(_additionalEntriesForMonitor(rname, 1))
                self._data['functions'][foName].pop('executeAtStart', None)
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

    def _generateForcesBeforeR2(self, monitor: ForceMonitorConfiguration, patches):
        referencePressure = float(self._db.getValue(ReferenceValuesDB.REFERENCE_VALUES_XPATH + '/pressure'))
        operatingPressure = float(self._db.getValue(GeneralDB.OPERATING_CONDITIONS_XPATH + '/pressure'))
        pRef = forcesPRef(referencePressure, operatingPressure, monitor.region)  # REP-01

        data = dict(foForcesMonitor(  # rho/rhoInf: see _forcesRhoEntries (GFX-006)
            patches, monitor.centerOfRotation.toFloatList(), pRef, monitor.region, monitorInterval(monitor.monitorBase),
            writeControl=monitor.monitorBase.writeControl, options=monitor.monitorBase.options), **_forcesRhoEntries())

        return data

    def _generateForceMonitorBeforeR2(self, monitor: ForceMonitorConfiguration, patches):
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
        pRef = forcesPRef(referencePressure, operatingPressure, monitor.region)  # REP-01

        data = foForceCoeffsMonitor(patches, aRef, lRef, magUInf, rhoInf, dragDir, liftDir,
                                    monitor.centerOfRotation.toFloatList(), pRef, monitor.region,
                                    monitorInterval(monitor.monitorBase), pitchAxis=_monitorPitchAxis(monitor, dragDir, liftDir), rho=_forcesRhoEntries()['rho'],
                                    writeControl=monitor.monitorBase.writeControl, options=monitor.monitorBase.options)

        return data

    def _generatePointMonitor(self, monitor: PointMonitorConfiguration):
        if monitor.snapOntoBoundary == '0':
            if not monitor.region and (app.internalMeshActorsLoaded() or '' not in self._db.getRegions()):  # '' is the single-region case's region (P-RMEX-21)
                for name in (self._db.getRegions() if app.internalMeshActorsLoaded() else self._noMeshToLocate(monitor)):
                    if isPointInDataSet(monitor.coordinate.toFloatList(), _locatableMesh(monitor, name)):
                        monitor.region = name
                        MonitorManager.updatePointMonitorRegion(monitor.monitorBase.uuid, name)
                        break
                else:
                    return None

            self._appendAdditionalFO(monitor.field, monitor.region)
            data = foProbesMonitor(
                monitor.field.openfoamField(), monitor.coordinate.toFloatList(), monitor.region,
                monitorInterval(monitor.monitorBase), writeControl=monitor.monitorBase.writeControl,
                fixedLocations=monitor.fixedLocations, interpolationScheme=monitor.interpolationScheme,
                options=monitor.monitorBase.options)  # MA-034
        else:
            boundary = BoundaryDB.getBoundaryName(monitor.snapOntoBoundary)
            rname = BoundaryDB.getBoundaryRegion(monitor.snapOntoBoundary)
            self._appendAdditionalFO(monitor.field, rname)
            data = foPatchProbesMonitor(
                boundary, monitor.field.openfoamField(), monitor.coordinate.toFloatList(), rname,
                monitorInterval(monitor.monitorBase), writeControl=monitor.monitorBase.writeControl, options=monitor.monitorBase.options, fixedLocations=monitor.fixedLocations)  # FA-A08-1

        return data

    def _generateSurfaceMonitorBeforeR2(self, monitor: SurfaceMonitorConfiguration):
        patchName = BoundaryDB.getBoundaryName(monitor.surface)
        rname = BoundaryDB.getBoundaryRegion(monitor.surface)

        if monitor.reportType == SurfaceReportType.MASS_FLOW_RATE:
            from foamflow.openfoam.function_objects.surface_field_value import liveMassFlowField
            fieldText = liveMassFlowField(rname)  # AH MON P1-09: the report's flux basis
        elif monitor.reportType == SurfaceReportType.VOLUME_FLOW_RATE:
            fieldText = 'U'
        else:
            fieldText = monitor.field.openfoamField()

        self._appendAdditionalFO(monitor.field, rname)
        data = foSurfaceFieldValueMonitor(
            patchName, fieldText, monitor.reportType, rname, monitorInterval(monitor.monitorBase),
            writeControl=monitor.monitorBase.writeControl, options=monitor.monitorBase.options)
        from foamflow.openfoam.function_objects.surface_field_value import addSurfaceWeightCompanions
        addSurfaceWeightCompanions(self._data['functions'], monitor.monitorBase.functionName, data,
                                   monitor.reportType, rname, monitor.monitorBase.options)  # AH MON P1-08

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
            monitorInterval(monitor.monitorBase), weightField=densityWeightField(),  # D-19
            writeControl=monitor.monitorBase.writeControl, options=monitor.monitorBase.options)

        return data

    def _appendCollateralFieldsFunctionObjectsBeforeR2(self, xpath):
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
                        self._data['functions'][collateralFOName(AGE, rname)] = foAgeCollateral(rname)  # FF-1114i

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

    def _appendFunctionObjectLibraries(self):
        """Load the libraries the emitted function objects need (FF-0105).

        foamRun links neither libfieldFunctionObjects.so nor
        libutilityFunctionObjects.so, and every type in them is registered
        with requiresExplicitLibs / linkedByDefaultIn []. A Surface or Volume
        monitor authored in the GUI emits surfaceFieldValue / volFieldValue
        and used to name no library anywhere, so the solver aborted on the
        first timestep with an unknown-type error -- the monitor could not be
        run at all, and neither could vorticity, yPlus or wallShearStress from
        the collateral fields page.

        It is called by the `return` at the end of build(), LAST, because it
        reads the FINISHED function objects: the case-level `libs` list is
        finalised in build() before monitors, residuals, expressions and the
        collateral fields are assembled.

        One case-level entry, not eighteen per-function-object ones:
        adjust_function_object deletes `libs` for every type outside
        ('coded', 'age', 'scalarTransport'), so a per-FO entry would be thrown
        away, and the case-level list is where atmosphericModels and
        LagrangianCloud already live. The types are read off the finished
        dict rather than listed here, so this cannot go stale when a writer
        starts or stops emitting one. Returns self, for build().
        """
        from foamflow.openfoam.system.function_object_libraries import (
            librariesForFunctionObjects)

        emitted = {fo.get('type')
                   for fo in self._data.get('functions', {}).values()
                   if isinstance(fo, dict)}
        needed = librariesForFunctionObjects(emitted)
        if not needed:
            return self

        entries = list(self._data.get('libs', []))
        for entry in self._writer.adjust_libs(needed):
            if entry not in entries:
                entries.append(entry)
        self._data['libs'] = entries
        return self

    @staticmethod
    def _noMeshToLocate(monitor: PointMonitorConfiguration):
        # A point monitor saved without a region is located here through the mesh
        # actors; with none loaded that was a bare TypeError (FF-H1047). Say why.
        raise RuntimeError(
            f'Point monitor "{monitor.monitorBase.name}" has no region, and no mesh loaded '
            f'to locate its point in one. Open or load the mesh, then generate the case again.')


    # R2-fix wave folds (E-control_dict-fold): former module-tail wrappers, now class methods.

    def _appendCollateralFO(self, monitorField, rname):
        from foamflow.base.field import PhaseCollateralField
        from foamflow.openfoam.function_objects.collateral_fields import (
            _additionalEntriesForMonitor, phaseCollateralFunctionObjects)

        field = monitorField.field
        if not isinstance(field, PhaseCollateralField):
            return self._appendCollateralFOSinglePhase(monitorField, rname)
        if not self._db.getRegionProperties(rname).isFluid():
            return None
        for name, fo in phaseCollateralFunctionObjects(field, rname, _additionalEntriesForMonitor(rname, 1)).items():
            self._data['functions'].setdefault(name, fo)
        return None

    def _appendMonitoringFunctionObjects(self):
        module = globals()
        manager = module['MonitorManager']
        if isinstance(manager, _EnabledMonitorView):       # re-entrant call
            return self._appendMonitoringFunctionObjectsAll()
        module['MonitorManager'] = _EnabledMonitorView(manager)
        try:
            return self._appendMonitoringFunctionObjectsAll()
        finally:
            module['MonitorManager'] = manager

    def _buildSavingFinalTime(self):
        built = self._data is not None
        result = self._buildWithoutFinalTime()
        if built or self._data is None:
            return result
        if self._data.get('stopAt', 'endTime') != 'endTime':
            return result
        from foamflow.openfoam.backend_capabilities import get_capabilities
        if get_capabilities().supports_codedFunctionObject and not _solverRunsAsRoot():
            functions = self._data.setdefault('functions', {})
            if FINAL_TIME_FO not in functions:
                functions[FINAL_TIME_FO] = finalTimeFunctionObject()
                # A multi-region case has no region0 mesh: the coded object then
                # aborts foamMultiRun at start ("request for objectRegistry region0
                # ... failed"). It only reads the shared Time, so any region will do.
                regionSolvers = self._data.get('regionSolvers')
                if isinstance(regionSolvers, dict) and regionSolvers:
                    functions[FINAL_TIME_FO]['region'] = next(iter(regionSolvers))
                self._appendFunctionObjectLibraries()
            return result
        last = _finalTimeOffSchedule(self._data)
        if last:
            from foamflow.openfoam.generation_report import GenerationReport
            GenerationReport.current().warn(
                f"The final time will not be saved: end time {self._data['endTime']} is not a multiple of the write "
                f"interval {self._data['writeInterval']}, so the last saved time will be {last}. Set End Time or the "
                f"write interval under Run Conditions so that they line up.")
        return result

    def _generateForces(self, monitor, patches):
        return _r2_force_entry(self._generateForcesBeforeR2(monitor, patches), monitor)

    def _generateForceMonitor(self, monitor, patches):
        return _r2_force_entry(self._generateForceMonitorBeforeR2(monitor, patches), monitor)

    def _generateSurfaceMonitor(self, monitor):
        """A flow-rate report integrates phi / U itself; the monitor's display
        field (U magnitude by default) is not read, so no mag1 for it (LWB-053)."""
        if monitor.reportType not in _FLOW_RATE_REPORTS:
            return _flowSplitMonitor(self, monitor) or self._generateSurfaceMonitorBeforeR2(monitor)  # noqa: E501 AK P303
        self._appendAdditionalFO = lambda *_a, **_k: None
        try:
            return self._generateSurfaceMonitorBeforeR2(monitor)
        finally:
            del self._appendAdditionalFO

    def _appendCollateralFieldsFunctionObjects(self, xpath):
        result = self._appendCollateralFieldsFunctionObjectsBeforeR2(xpath)
        _r2_wall_heat_flux_at_write_time(self._data['functions'], self._db.getRegions())
        return result

    def build(self):
        built = self._data is not None
        result = self._buildSavingFinalTime()
        if built or self._data is None:
            return result
        try:
            from foamflow.base.model.DPM_model import DPMModelManager, DPMParticleType
            if DPMModelManager.particleType() == DPMParticleType.NONE:
                return _withCloudLibrariesPerFunctionObject(self, result)  # D-LIBCLOUD
            properties = DPMModelManager.properties()
            if getattr(properties, 'post_size_distribution', None):
                _r2_cloud_distributions(self._data, properties.clouds or [], self._writer.adjust_libs)
        except (AssertionError, LookupError, AttributeError, ValueError):
            import logging
            logging.getLogger(__name__).debug('cloud distribution probe failed', exc_info=True)
        return _withCloudLibrariesPerFunctionObject(self, result)  # D-LIBCLOUD


# Solver modules whose `p` is kinematic (p/rho). On them forcesBase must be told
# `rho rhoInf;` and given `rhoInf`: any other `rho` name is looked up as a field,
# and an incompressibleFluid case has none, so the solver aborts at start with
# "Could not find rho" (OpenFOAM 13 forcesBase.C) -- for the force monitor's
# `_forces` companion and for its forceCoeffs alike (GFX-006: reproduced on OF13
# once pitchAxis was emitted). Every other module carries a `rho` field and a
# dynamic `p`, and keeps `rho rho`.
_KINEMATIC_PRESSURE_MODULES = ('incompressibleFluid', 'incompressibleDenseParticleFluid')


def _forcesRhoEntries() -> dict:
    """`rho`/`rhoInf` entries for a forces or forceCoeffs FO on this case."""
    try:
        module = findSolver().solver_module
    except Exception as exc:
        writer_fault('control_dict._forcesRhoEntries', exc); module = None
    if module in _KINEMATIC_PRESSURE_MODULES:
        return {'rho': 'rhoInf',
                'rhoInf': float(CoreDBReader().getValue(ReferenceValuesDB.REFERENCE_VALUES_XPATH + '/density'))}
    return {'rho': 'rho'}


def _derivedFOName(kind, solverName, rname, functions=None):
    """`mag1` / `components1` for the velocity (the names saved cases and tests
    already carry) unless another region already owns that name; one name per
    field and region else, so a second region's U is not silently skipped.

    GFX-FU-018: a name is reused only when its owner IS this function object
    (same type, field and region).  A user-defined scalar's scalarTransport is
    keyed by its field name, and `mag1` / `components1` are valid field names;
    reusing the name on region alone dropped `mag(U)` / `U` components."""
    functions = functions or {}

    def ours(name):
        owner = functions.get(name)
        return owner is None or (owner.get('type') == kind and owner.get('field') == solverName
                                 and owner.get('region', '') == (rname or ''))

    if solverName == 'U' and ours(f'{kind}1'):
        return f'{kind}1'
    name = f'{kind}1_{solverName}' + (f'_{rname}' if rname else '')
    candidate, n = name, 1
    while not ours(candidate):
        n += 1
        candidate = f'{name}_{n}'
    return candidate


def _appendVectorDerivedFO(functions, monitorField, rname):
    """GFX-028: the `mag(<f>)` / `<f>x|y|z` field a vector monitor reads, made
    from the monitored field's SOLVER name (`U`, `vorticity`, `wallShearStress`,
    ...), once per field and region, after the field itself exists.  A
    magnitude monitor asks for `mag` only; a component monitor for
    `components` only."""
    solverName = getSolverFieldName(monitorField.field)
    if monitorField.component == VectorComponent.MAGNITUDE:
        name = _derivedFOName('mag', solverName, rname, functions)
        if name not in functions:
            functions[name] = foMagMonitor(solverName, rname, 1)
    else:
        name = _derivedFOName('components', solverName, rname, functions)
        if name not in functions:
            functions[name] = foComponentsMonitor(solverName, rname, 1)


# ------------------------------------------------------------ user function objects
def _mergeUserFunctionObjects(controlDict):
    """Merge the function objects Results > Surfaces and Results > Plots stored
    in the project (``UserFunctionObjectsDB``) into ``functions``, so a
    regenerated controlDict keeps them.  Called by the ``return`` of build(),
    after every GUI-generated function object is finished and adjusted, and
    before _appendFunctionObjectLibraries, which then loads the libraries their
    types need (``mag`` / ``components`` companions: fieldFunctionObjects).

    A user function object never replaces one FoamFlow generates (or an earlier
    user one with different content): it is written under the next free
    ``<name>_user`` / ``<name>_user<N>``, the clash is logged as a warning, and
    it is listed in ``controlDict.userFunctionObjectClashes`` as
    ``(stored name, written name, origin)``; the rule is
    ``user_function_objects.userName``, which the front ends' direct write into
    the case file uses too.  An identical entry under the same name (a companion
    two surfaces share) is written once.  A per-function-object
    ``libs`` entry (``libsampling.so`` for ``sets`` / ``surfaces``) goes to the
    case-level ``libs``, because adjust_function_object deletes it (FF-0105).
    Returns ``controlDict``, for build()."""
    import logging
    from foamflow.coredb.user_function_objects_db import UserFunctionObjectsDB
    from foamflow.openfoam.system.user_function_objects import userName

    log = logging.getLogger(__name__)
    clashes = []
    controlDict.userFunctionObjectClashes = clashes
    try:
        stored = UserFunctionObjectsDB.functionObjects()
    except Exception as exc:
        writer_fault('control_dict._mergeUserFunctionObjects', exc, dropped=True); log.exception('user function objects could not be read; none merged into controlDict')
        return controlDict
    if not stored:
        return controlDict

    functions = controlDict._data.setdefault('functions', {})
    caseLibs = list(controlDict._data.get('libs', []))
    have = {str(lib).strip('"') for lib in caseLibs}
    for fo in stored:
        body = fo.functionDict()
        for lib in body.get('libs') or []:
            bare = str(lib).strip().strip('"')
            if bare and bare not in have:
                caseLibs.extend(controlDict._writer.adjust_libs([bare]))
                have.add(bare)
        entry = controlDict._writer.adjust_function_object(fo.name, body)
        # the generated final-time object (added after this merge) owns its name
        name = userName(fo.name, {**functions, FINAL_TIME_FO: functions.get(FINAL_TIME_FO, {})}
                        if fo.name == FINAL_TIME_FO else functions, entry)
        if name in functions:          # the same entry is there already
            continue
        if name != fo.name:
            log.warning('controlDict: the %s function object "%s" has the name of another function '
                        'object in this case; it is written as "%s" and the other one is kept. '
                        'Rename the %s to keep the names apart.', fo.origin, fo.name, name, fo.origin)
            clashes.append((fo.name, name, fo.origin))
        functions[name] = entry
    if caseLibs:
        controlDict._data['libs'] = caseLibs
    return controlDict

# --------------------------------------------------------------------------- #
# W3-P2: a monitor on a per-phase collateral field (multiphaseEuler) gets the
# per-phase function objects; every other field is handled as before.
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# W4 MON-EXPR (API_CONTRACTS G14, MON-11): a disabled monitor is not written.
#
# The monitor generators read the module-global `MonitorManager`; for the
# duration of the call that name is a view whose five list getters drop
# monitors whose `enabled` leaf is false.  A disabled monitor therefore emits
# no function object, no `<name>_forces` companion and no expression
# producers of its own, and an invalid disabled monitor cannot fail case
# generation.  `_appendMonitoringFunctionObjectsAll` is the original.
# --------------------------------------------------------------------------- #
_MONITOR_LIST_GETTERS = frozenset({'getForceMonitors', 'getPointMonitors', 'getSurfaceMonitors',
                                   'getVolumeMonitors', 'getFunctionObjectMonitors'})


class _EnabledMonitorView:
    """MonitorManager with disabled monitors left out of the list getters."""

    def __init__(self, manager):
        self._manager = manager

    def __getattr__(self, name):
        attr = getattr(self._manager, name)
        if name in _MONITOR_LIST_GETTERS:
            return lambda: [m for m in attr() if getattr(m.monitorBase, 'enabled', True)]
        return attr


# --------------------------------------------------------------------------- #
# W4 MON-EXPR: solverInfo fields on multiphaseEuler.  `_getSolverInfoFields`
# named the mixture fields U, k, epsilon, ... which multiphaseEuler never
# registers (it solves U.<phase>, k.<phase>, ...); solverInfo then reported
# nothing for them.  On an Euler case each plain basic flow field is replaced
# by its per-phase names; p / p_rgh stay shared.
# --------------------------------------------------------------------------- #
_getSolverInfoFieldsSinglePhase = _getSolverInfoFields


def _getSolverInfoFields(rname: str) -> list[str]:  # noqa: F811
    fields = _getSolverInfoFieldsSinglePhase(rname)
    try:
        if not _eulerRegion(rname):
            return fields
    except Exception as exc:  # noqa: BLE001 -- no models database: single phase
        writer_fault('control_dict._getSolverInfoFields', exc); return fields
    from foamflow.base.field import PRESSURE
    from foamflow.openfoam.solver_field import phaseBasicFields

    plain = {}
    for f in getAvailableFlowFields():
        if f == PRESSURE:               # p / p_rgh are shared by the phases
            continue
        plain[getSolverFieldName(f)] = f
    out = []
    for name in fields:
        base = plain.get(name)
        per_phase = [getSolverFieldName(pf) for pf in phaseBasicFields(base, rname or None)] if base is not None else []
        for n in (per_phase or [name]):
            if n not in out:
                out.append(n)
    return out


# --------------------------------------------------------------------------- #
# W4 MON-EXPR (API_CONTRACTS MON-05): the function objects of given monitors,
# exactly as `build` writes them, without writing anything.
#
# A ControlDict shell (no case file, `_data={'functions':{}}`) runs the
# original generator over a MonitorManager view whose five list getters return
# only `monitors`.  A point monitor without a region is located as in build,
# but the view records the region instead of writing it (a plan is read-only).
# --------------------------------------------------------------------------- #
class _PlanMonitorView:
    """MonitorManager whose list getters return the planned configurations only."""

    _KIND_GETTERS = {'getForceMonitors': ForceMonitorConfiguration,
                     'getPointMonitors': PointMonitorConfiguration,
                     'getSurfaceMonitors': SurfaceMonitorConfiguration,
                     'getVolumeMonitors': VolumeMonitorConfiguration}

    def __init__(self, manager, monitors):
        self._manager = manager
        self._monitors = list(monitors)
        self.regionUpdates = []

    def __getattr__(self, name):
        if name in self._KIND_GETTERS:
            cls = self._KIND_GETTERS[name]
            return lambda: [m for m in self._monitors if isinstance(m, cls)]
        if name == 'getFunctionObjectMonitors':
            from foamflow.base.monitor.monitor import FunctionObjectMonitorConfiguration
            return lambda: [m for m in self._monitors if isinstance(m, FunctionObjectMonitorConfiguration)]
        if name == 'updatePointMonitorRegion':
            return lambda uuid, region: self.regionUpdates.append((uuid, region))
        return getattr(self._manager, name)


def plan_monitor_functions(monitors) -> dict:
    """{functionName: dict} that `ControlDict.build` emits for `monitors` (enabled or not)."""
    shell = ControlDict.__new__(ControlDict)
    shell._data = {'functions': {}}
    shell._db = CoreDBReader()
    shell._writeControl = 'runTime'
    shell._writeInterval = None
    shell._writer = DictWriter.for_backend(V13ControlDictWriter)
    module = globals()
    manager = module['MonitorManager']
    module['MonitorManager'] = _PlanMonitorView(manager, monitors)
    try:
        shell._appendMonitoringFunctionObjectsAll()
    finally:
        module['MonitorManager'] = manager
    # build's backend pass (fieldMinMax -> coded on v13, libs stripped): a plan is the written entry
    return {name: shell._writer.adjust_function_object(name, body)
            for name, body in shell._data['functions'].items()}

# ---- Save the final time when a run ends on its own (2026-10-27) ----------------------------------------------------
# OpenFOAM 13 has no `writeAtEnd`: the key was inherited and v13 ignores it, so a run whose end time is not on the
# write schedule (endTime 1000, writeInterval 300) exits without saving its last time -- the Results show 900 and
# Continue restarts from 900. v13 saves only on the write schedule or on `stopAt writeNow` (Save and Stop).
#
# The fix stays inside the case and uses only stock v13: a `coded` function object whose codeEnd -- the last call v13
# makes before a run exits -- saves the current time when it was not already saved and the user did not press Stop
# without saving (`stopAt noWriteNow`). v13 compiles it into the case's own dynamicCode/ like the coded boundary
# conditions; nothing in the OpenFOAM installation changes. Verified on v13 (serial, 2-rank parallel, Continue, Stop
# without saving). v13 refuses to compile coded code as root, so when the solver is known to run as root the function
# object is left out and Generate warns when the final time will not be saved.
FINAL_TIME_FO = 'foamflowSaveFinalTime'

_FINAL_TIME_CODE_END = '''#{
        Time& runTime_ = const_cast<Time&>(mesh().time());
        const word stopAt_
        (
            runTime_.controlDict().lookupOrDefault<word>("stopAt", "endTime")
        );
        if (!runTime_.writeTime() && stopAt_ != "noWriteNow")
        {
            Info<< "foamflowSaveFinalTime: saving the final time "
                << runTime_.name() << endl;
            runTime_.writeNow();
        }
    #}'''


def _solverRunsAsRoot() -> bool:
    """True only when the configured solver user is known to be root."""
    try:
        from foamflow.coredb.app_settings import AppSettings
        mode = AppSettings.getV13ExecMode()
        if mode == 'wsl':
            return AppSettings.getV13WslUser().strip() == 'root'
        if mode == 'native':
            import os
            return hasattr(os, 'geteuid') and os.geteuid() == 0
    except Exception:
        import logging
        logging.getLogger(__name__).debug('Could not read the solver user', exc_info=True)
    return False


def _finalTimeOffSchedule(data) -> str:
    """The last saved time, as text, when endTime is not on the write schedule; '' when it is or cannot be told."""
    if data.get('writeControl') not in ('runTime', 'adjustableRunTime'):
        return ''
    try:
        start = float(data.get('startTime') or 0)
        end = float(data['endTime'])
        interval = float(data['writeInterval'])
    except (KeyError, TypeError, ValueError):
        return ''
    if interval <= 0 or end <= start:
        return ''
    steps = (end - start) / interval
    if abs(steps - round(steps)) <= 1e-6 * max(1.0, abs(steps)):
        return ''
    return f'{start + int(steps) * interval:g}'


def finalTimeFunctionObject() -> dict:
    from PyFoam.Basics.DataStructures import Unparsed
    return {
        'type': 'coded',
        'name': FINAL_TIME_FO,
        'codeEnd': Unparsed(_FINAL_TIME_CODE_END),
    }


def forcesPRef(referencePressure, operatingPressure, rname):
    """REP-01: case_density.forcesPRef (operating pressure only where p is absolute)."""
    from foamflow.openfoam.function_objects.case_density import forcesPRef as _forcesPRef
    return _forcesPRef(referencePressure, operatingPressure, rname)


# ---------------------------------------------------------------- R2-fix A
# Monitor/cloud function-object post-passes (round-2 tutorial comparison).
# Appended rather than edited in place so the register's line citations into
# this file keep landing.
_R2A_CONTROL_DICT = True


def _vectorText(vector):
    """`(x y z)` as entered. PyFoam prints a float, and a float-looking string,
    with %g, so a CofR of 0.0123456789 came out as 0.0123457 (LWB-130)."""
    from PyFoam.Basics.DataStructures import Unparsed
    parts = [str(getattr(vector, axis)).strip() for axis in ('x', 'y', 'z')]
    return Unparsed('(' + ' '.join(parts) + ')')


def _losesPrecision(vector) -> bool:
    """True when %g (PyFoam's float format) would change an entered component."""
    try:
        return any(float('%g' % float(getattr(vector, a))) != float(getattr(vector, a))
                   for a in ('x', 'y', 'z'))
    except (TypeError, ValueError):
        return False


def _r2_force_entry(fo, monitor):
    """forces / forceCoeffs of a force monitor: CofR at the entered precision
    (LWB-130) and `log true`, which every v13 forces tutorial writes (e.g.
    incompressibleFluid/motorBike, propeller)."""
    if isinstance(fo, dict):
        if 'CofR' in fo and _losesPrecision(monitor.centerOfRotation):
            fo['CofR'] = _vectorText(monitor.centerOfRotation)
        if 'log' in fo:
            fo['log'] = 'true'
    return _r2_force_phase(fo, monitor)  # D-FMPH


_FLOW_RATE_REPORTS = (SurfaceReportType.MASS_FLOW_RATE, SurfaceReportType.VOLUME_FLOW_RATE)


def _r2_wall_heat_flux_at_write_time(functions, regions):
    """The wallHeatFlux collateral field is a field to save, as in v13's
    etc/caseDicts/functions/fields/wallHeatFlux (writeControl writeTime); it
    was written every time step (LWB-106)."""
    for rname in regions:
        # R2-fix2 K WB-040 WB-309: MachNo and wallShearStress too (v13
        # etc/caseDicts/functions/fields/{MachNo,wallShearStress}: writeControl
        # writeTime). executeControl stays timeStep: a monitor may read the field.
        # R2-fix3 T GG-986: Q too (etc/caseDicts/functions/fields/Q: writeControl writeTime).
        for field in (WALL_HEAT_FLUX, MACH_NUMBER, WALL_SHEAR_STRESS, Q):
            fo = functions.get(collateralFOName(field, rname))
            if isinstance(fo, dict):
                fo['writeControl'] = 'writeTime'
                fo.pop('writeInterval', None)


def cloudDistributionFunctionObject(cloud_name: str) -> dict:
    """incompressibleFluid/TJunction system/functions `cloudDistribution`."""
    return {
        'type': 'LagrangianDistribution',
        'Lagrangian': cloud_name,
        'fields': ['d'],
        'nBins': 20,
        'setFormat': 'raw',
        'writeControl': 'writeTime',
    }


def _r2_cloud_distributions(data, clouds, adjust_libs):
    """Report Cloud Field Size Distributions on a one-way v13 Lagrangian cloud
    writes the TJunction distribution FO; only the legacy cloudProperties
    writer read the tick before (LWB-099)."""
    functions = data.setdefault('functions', {})
    added = False
    for cloud in clouds:
        if (getattr(cloud, 'framework', '') != 'v13Lagrangian'
                or getattr(cloud, 'coupling_mode', '') == 'twoWayFvModel'
                or cloud.name not in functions):
            continue
        name = cloud.name + 'Distribution'
        if name not in functions:
            functions[name] = cloudDistributionFunctionObject(cloud.name)
            added = True
    if added:
        lib = adjust_libs(['LagrangianFunctionObjects'])[0]
        libs = list(data.get('libs') or [])
        if lib not in libs:
            data['libs'] = libs + [lib]


def _flowSplitMonitor(owner, monitor):
    """AK P303: the net-flow entry of a Flow Split surface monitor, after adding its absolute-flow
    companion `<functionName>_absolute` to `functions`; None for every other report type, whose
    entry is written as before. Both sum the flux field of the flux-basis resolver (the field a
    Mass Flow monitor sums); the reader computes forward and reverse from the two."""
    if monitor.reportType != SurfaceReportType.FLOW_SPLIT:
        return None
    from foamflow.openfoam.function_objects.surface_field_value import (
        FLOW_ABSOLUTE_SUFFIX, flowSplitMonitorFunctions, liveMassFlowField)
    rname = BoundaryDB.getBoundaryRegion(monitor.surface)
    entries = flowSplitMonitorFunctions(
        BoundaryDB.getBoundaryName(monitor.surface), liveMassFlowField(rname), rname,
        monitorInterval(monitor.monitorBase), writeControl=monitor.monitorBase.writeControl,
        options=monitor.monitorBase.options)
    owner._data['functions'][monitor.monitorBase.functionName + FLOW_ABSOLUTE_SUFFIX] = entries[FLOW_ABSOLUTE_SUFFIX]  # noqa: E501
    return entries['']


# FA-A79-19. OpenFOAM 13 holds nutkAtmRoughWallFunction and the
# atmBoundaryLayerInlet{Velocity,K,Epsilon} patch fields only in
# src/atmosphericModels, which foamRun does not autoload. A custom-BC override
# of one of these types (no ABL inlet, no atmospheric wall flag) must load it.
_ATMOSPHERIC_BC_TYPES = ('nutkAtmRoughWallFunction', 'atmBoundaryLayerInlet')


def _customBCUsesAtmosphericModels() -> bool:
    try:
        import json as _json
        from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition
        _store = BoundaryCondition._get_custom_bc_store()
        # RV-X2-1: the fields each boundary writes, resolved as the writer
        # resolves them (a linked preset supplies its fields).
        _txt = _json.dumps([_store.effective_field_bcs(_bcid)
                            for _bcid in list(getattr(_store, '_instances', {}))], default=str)
        if any(t in _txt for t in _ATMOSPHERIC_BC_TYPES):
            return True
        for _el in coredb.CoreDB().getRoot().iter('{https://foamflow.org}phaseFieldBC'):
            if any(t in (_el.text or '') for t in _ATMOSPHERIC_BC_TYPES):
                return True
    except Exception:
        import logging
        logging.getLogger(__name__).debug('atmosphericModels custom-BC probe failed', exc_info=True)
    return False


def _eulerRegion(rname) -> bool:
    """MRMP (FF-0841): solverInfo of system/<region>/controlDict follows that region's module;
    the case controlDict ('' / None) lists per-phase names when any region is multiphaseEuler."""
    if not rname:
        return ModelsDB.anyEulerEulerRegion()
    return RegionDB.isEulerEulerRegion(rname)


def _monitorPitchAxis(monitor, dragDir, liftDir):
    """DF-23: the force monitor's own pitch axis, never replaced (forceCoeffs.C:167-168 has no default); a blank
    or zero axis stops the case write with the reason (force_coeffs.monitorPitchAxis); an in-plane one is written."""
    from foamflow.openfoam.function_objects.force_coeffs import monitorPitchAxis
    return monitorPitchAxis(monitor, dragDir, liftDir)


# FF-1116o, at the tail so no cited line moves (FF-H712).
def _locatableMesh(monitor: PointMonitorConfiguration, rname):
    # FF-1116o (R11.14 A2 server switch): with the data server running the window never reads the cells
    # itself.  While the server is still reading them, say so instead of locating against no mesh (that
    # silently dropped the monitor) or reading 9-13 s on the GUI thread (the old fallback).
    from foamflow.openfoam.polymesh.polymesh_loader import cellsStillReading
    info = app.internalMeshActor(rname)
    if cellsStillReading(info):
        raise RuntimeError(
            f'Point monitor "{monitor.monitorBase.name}" has no region yet: the mesh cells are still being '
            f'read in the background. Wait until the mesh has finished loading, then generate the case again.')
    return info.dataSet


# ---- D-LIBCLOUD (r1119-b): the cloud libraries go per function object --------------------------------------------
# Defined at the end so no cited line moves; called from ControlDict.build. decomposePar loads controlDict's
# case-level `libs`; with libLagrangianCloud loaded the `carrier` source of 0/Lagrangian/<cloud>/U aborts ("is not a
# cloud, it is a objectRegistry"). v13 TJunction loads it inside the cloud function object (system/functions), which
# only the solver constructs. Runs after every path that adds a library (cloud entry, reports, custom and user FOs).
def _withCloudLibrariesPerFunctionObject(controlDict, result):
    if controlDict._data is not None:
        from foamflow.openfoam.system.function_object_libraries import moveCloudLibrariesIntoFunctionObjects
        moveCloudLibrariesIntoFunctionObjects(controlDict._data, controlDict._writer.adjust_libs)
    return result


# ---- D-FMPH (r1119-b): a force monitor on a multiphaseEuler region names its phase ------------------------------
# Defined at the end so no cited line moves; called from _r2_force_entry. v13 forcesBase looks up
# groupName(U|p|rho, phase) (forcesBase.C:658-680) and stops "Could not find U, p" without `phase` on
# multiphaseEuler; see forces.applyMultiphaseForces.
def _r2_force_phase(fo, monitor):
    rname = getattr(monitor, 'region', None)
    if rname is None:  # a monitor record without a region (preview stubs): nothing to look up
        return fo
    from foamflow.openfoam.function_objects.forces import applyMultiphaseForces
    options = getattr(getattr(monitor, 'monitorBase', None), 'options', None) or {}
    return applyMultiphaseForces(fo, rname, options.get('phase', ''))


# -- R11.19 r1119-g F5 (F5610), appended so that no cited line moves.
def _cloudReportMassRefused(monitor, cloud: str) -> bool:
    """cloudMass / cloudMassFlux / cloudBoundaryCollisionForce on a cloud that is not massive stop v13 at start
    (cloudMass.C:83, cloudMassFlux.C:56, cloudBoundaryCollisionForce.C:61): say so and leave the report out."""
    from foamflow.openfoam.function_objects.cloud_reports import massiveCloudRefusal
    if not (why := massiveCloudRefusal(monitor.functionObjectKey, cloud)):
        return False
    from foamflow.openfoam.generation_report import GenerationReport
    GenerationReport.current().warn(f'The cloud report "{monitor.monitorBase.name}" is not written: {why}')
    return True
