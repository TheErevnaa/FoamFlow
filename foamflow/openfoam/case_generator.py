#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
import logging

from PySide6.QtCore import QCoreApplication, QObject, Signal

from foamflow_core.exception import CanceledException
from foamflow_core.run import RunUtility, RunParallelUtility

from foamflow.base.model.DPM_model import DPMModelManager
from foamflow.base.model.model import DPMParticleType
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, UNSUPPORTED_V13_BOUNDARY_TYPES
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.openfoam import parallel
from foamflow.openfoam.boundary_conditions.gamma_int import GammaInt
from foamflow.openfoam.boundary_conditions.Phi import Phi
from foamflow.openfoam.boundary_conditions.pointDisplacement import PointDisplacement
from foamflow.openfoam.boundary_conditions.re_thetat import ReThetat
from foamflow.openfoam.constant.cloud_properties import CloudProperties
from foamflow.openfoam.lagrangian.v13_writers import (
    LagrangianField, LagrangianModelsDict, LagrangianPhysicalProperties,
    LagrangianSchemesDict, LagrangianSolutionDict, required_fields_for)
from foamflow.openfoam.constant.dynamic_mesh_dict import DynamicMeshDict
from foamflow.openfoam.constant.g import G
from foamflow.openfoam.constant.mesh_times_file import MeshTimesFile
from foamflow.openfoam.constant.MRF_properties import MRFProperties, RotatingZoneProperties
from foamflow.openfoam.constant.wave_properties import WaveProperties
from foamflow.openfoam.constant.operating_conditions import OperatingConditions
from foamflow.openfoam.constant.raw_mesh_set import RawMeshSet
from foamflow.openfoam.constant.region_properties import RegionProperties
from foamflow.openfoam.constant.thermophysical_properties import ThermophysicalProperties
from foamflow.openfoam.constant.transport_properties import TransportProperties
from foamflow.openfoam.constant.phase_properties import PhaseProperties
from foamflow.openfoam.constant.phase_properties_euler import PhasePropertiesEuler
from foamflow.openfoam.constant.phase_properties_drift_flux import PhasePropertiesDriftFlux
from foamflow.openfoam.constant.radiation_properties import RadiationProperties
from foamflow.openfoam.constant.turbulence_properties import TurbulenceProperties
from foamflow.openfoam.boundary_conditions.alpha import Alpha
from foamflow.openfoam.boundary_conditions.alphat import Alphat
from foamflow.openfoam.boundary_conditions.epsilon import Epsilon
from foamflow.openfoam.boundary_conditions.k import K
from foamflow.openfoam.boundary_conditions.nut import Nut
from foamflow.openfoam.boundary_conditions.nuTilda import NuTilda
from foamflow.openfoam.boundary_conditions.omega import Omega
from foamflow.openfoam.boundary_conditions.p import P
from foamflow.openfoam.boundary_conditions.scalar import Scalar
from foamflow.openfoam.boundary_conditions.specie import Specie
from foamflow.openfoam.boundary_conditions.t import T
from foamflow.openfoam.boundary_conditions.radiation_g import RadiationG
from foamflow.openfoam.boundary_conditions.radiation_idefault import RadiationIDefault
from foamflow.openfoam.boundary_conditions.u import U
from foamflow.openfoam.file_system import FileSystem
from foamflow.openfoam.polymesh.boundary import Boundary
from foamflow.openfoam.solver import findSolver, is_vof_multiphase
from foamflow.openfoam.system.control_dict import ControlDict
from foamflow.openfoam.system.fv_constraints import FvConstraints
from foamflow.openfoam.system.fv_options import FvOptions
from foamflow.openfoam.constant.fv_models_constant import FvModelsConstant
from foamflow.openfoam.system.fv_schemes import FvSchemes
from foamflow.openfoam.system.fv_solution import FvSolution
from foamflow.openfoam.system.set_fields_dict import SetFieldsDict
from foamflow.openfoam.system.create_baffles_dict import CreateBafflesDict

logger = logging.getLogger(__name__)

# Solver modules that consume the VOLUMETRIC flux potentialFoam writes. Anything
# else works in mass flux, so the file potentialFoam leaves behind is not the
# quantity that solver reads.
_VOLUMETRIC_PHI_MODULES = {
    'incompressibleFluid', 'incompressibleVoF', 'incompressibleDriftFlux',
    'incompressibleMultiphaseVoF', 'incompressibleDenseParticleFluid',
}


class CaseGenerator(QObject):
    progress = Signal(str)

    def __init__(self):
        super().__init__()
        self._db = CoreDBReader()
        self._errors = None
        self._cm = None
        self._canceled: bool = False
        self._files = []

    def getErrors(self):
        return self._errors

    def get_generated_file_paths(self):
        """Public accessor returning the paths of files this generator would
        write. Gathers the file set (if not already gathered) and resolves each
        object's path, avoiding reliance on the private members from outside (H-3)."""
        from pathlib import Path
        if not self._files:
            self._gatherFiles()
        paths = []
        for file_obj in self._files:
            p = getattr(file_obj, "path", None) or getattr(file_obj, "_path", None)
            if p is not None:
                paths.append(Path(p))
        return paths

    def _gatherFiles(self):
        solver = findSolver()
        if errors := self._validate(solver):
            return errors

        # Files that can be in case root folder or region folders

        from foamflow.openfoam.backend import get_backend, OpenFoamBackend
        is_v13 = get_backend() == OpenFoamBackend.OPENFOAM_V13
        spec = None
        adapter = None
        if is_v13:
            from foamflow.openfoam.v13.case_spec import CaseSpec
            from foamflow.openfoam.v13.adapters import get_adapter
            spec = CaseSpec.from_db()
            adapter = get_adapter(spec.physics_family)

        regions = self._db.getRegions()
        self._files = []
        for rname in regions:
            region = self._db.getRegionProperties(rname)

            FileSystem.initRegionDirs(rname)

            if is_v13 and adapter:
                self._files.extend(adapter.writer_objects(spec, rname))
                if spec.region_roles.get(rname) == 'fluid':
                    if len(regions) > 1:
                        self._files.append(G(rname))
                elif spec.region_roles.get(rname) == 'film':
                    if len(regions) > 1:
                        self._files.append(G(rname))
                self._files.append(DynamicMeshDict(rname))
                self._appendDynamicMeshCompanionFiles(rname)
                self._appendSolidPhasePhysicalProperties(rname)
            else:
                if not (is_v13 and region.isFluid() and not ModelsDB.isEnergyModelOn()):
                    self._files.append(ThermophysicalProperties(rname))
                self._files.append(OperatingConditions(rname))
                if not is_v13:
                    self._files.append(MRFProperties(rname))
                self._files.append(DynamicMeshDict(rname))
                self._appendDynamicMeshCompanionFiles(rname)

                if region.isFluid():
                    self._files.append(TurbulenceProperties(rname))
                    self._files.append(TransportProperties(rname))
                    if is_v13 and ModelsDB.isMultiphaseModelOn():
                        if ModelsDB.isEulerEulerModel():
                            self._files.append(PhasePropertiesEuler(rname))
                        elif ModelsDB.isDriftFlux():
                            self._files.append(PhasePropertiesDriftFlux(rname))
                        else:
                            self._files.append(PhaseProperties(rname))

                    # Radiation properties (requires energy model)
                    if ModelsDB.isRadiationModelOn() and ModelsDB.isEnergyModelOn():
                        rad = RadiationProperties(rname)
                        rad_model = ModelsDB.getRadiationModel()
                        from foamflow.coredb.models_db import RadiationModel
                        if rad_model == RadiationModel.FVDOM:
                            params = ModelsDB.getFvDOMParams()
                            rad.build().set_fvdom_params(
                                n_phi=params['nPhi'],
                                n_theta=params['nTheta'],
                                max_iter=params['maxIter'],
                                tolerance=params['tolerance'],
                            )
                        elif rad_model == RadiationModel.VIEW_FACTOR:
                            rad.build().set_model('viewfactor')
                        else:  # P1
                            rad.build().set_model('p1')

                        abs_params = ModelsDB.getAbsorptionParams()
                        rad.set_absorption(
                            model_key=abs_params['model'],
                            absorptivity=abs_params['absorptivity'],
                            emissivity=abs_params['emissivity'],
                        )
                        self._files.append(rad)

            if is_v13:
                self._files.append(MRFProperties(rname))
                self._files.append(RotatingZoneProperties(rname))
                if region.isFluid():
                    self._files.append(WaveProperties(rname))

            self._files.append(Boundary(rname))

            # Boundary condition / initial field files (0/ directory).
            # These are generated from GUI state and must never target solver
            # result times, otherwise opening/saving an existing project can
            # overwrite restart data such as 100/U or 108/p.
            if is_v13 and adapter:
                # V13: adapter produces the exact field set for this physics family.
                # Initial fields go in the start-time directory (v47): '0' by
                # default, or e.g. '-180' for an engine crank-angle start so that
                # controlDict startFrom startTime; startTime -180 finds them.
                from foamflow.coredb.run_calculation_db import RunCalculationDB
                time = RunCalculationDB.getStartTime()
                self._files.extend(adapter.field_objects(spec, rname, time))
            else:
                # Legacy: generates all possible field files (each no-ops if irrelevant)
                self._gatherBoundaryConditionsFiles(region, FileSystem.caseRoot())
                from foamflow.coredb.run_calculation_db import RunCalculationDB
                time = RunCalculationDB.getStartTime()

            # Fields initialised from an existing solution directory. Appended
            # AFTER the ordinary field writers so an imported field wins over a
            # generated one for the same name -- importing it is the more
            # specific instruction. Also covers fields the GUI has no writer for
            # at all (pitzDailyScalarTransport's `phi` is a surfaceScalarField
            # and is not in the authored field set).
            from foamflow.openfoam.imported_fields import importedFieldWriters
            self._files.extend(importedFieldWriters(self._db, rname, time))

            self._files.append(FvSchemes(rname))
            self._files.append(FvSolution(rname))
            self._files.append(FvConstraints(rname))
            self._files.append(FvOptions(rname))
            self._files.append(FvModelsConstant(rname))
            self._files.append(SetFieldsDict(region))
            self._files.append(CreateBafflesDict(rname))

            if DPMModelManager.particleType() != DPMParticleType.NONE:
                _dpm_clouds = DPMModelManager.properties().clouds or []
                # OpenFOAM 13 Lagrangian framework (TJunction, stackPlume). A
                # different file set entirely from constant/<name>Properties:
                # per-parcel 0/ fields, constant/Lagrangian/<name>/ models, and
                # the two system/Lagrangian/<name>/ dictionaries — the latter
                # both MUST_READ, so once the cloud is activated a missing one
                # aborts the run. Activation itself lives in FvModelsConstant
                # (two-way) / ControlDict (one-way).
                _v13_clouds = [c for c in _dpm_clouds
                               if getattr(c, 'framework', '') == 'v13Lagrangian']
                for _c in _v13_clouds:
                    _twoWay = _c.coupling_mode == 'twoWayFvModel'
                    for _fname in required_fields_for(_c.cloud_type):
                        self._files.append(LagrangianField(rname, _c, _fname))
                    self._files.append(LagrangianModelsDict(rname, _c))
                    self._files.append(LagrangianPhysicalProperties(rname, _c))
                    self._files.append(LagrangianSchemesDict(rname, _c, _twoWay))
                    self._files.append(LagrangianSolutionDict(rname, _c, _twoWay))
                # The legacy writer must not also fire for a v13 cloud: it would
                # emit a constant/<name>Properties that nothing reads.
                _dpm_clouds = [c for c in _dpm_clouds
                               if getattr(c, 'framework', '') != 'v13Lagrangian']
                if not _dpm_clouds:
                    pass
                elif len(_dpm_clouds) > 1:
                    # Multi-cloud carrier-solver case (e.g. coal + limestone):
                    # one constant/<cloudName>Properties per cloud, registered via
                    # the fvModels clouds(...) list. Single-cloud/dense cases keep
                    # the legacy constant/cloudProperties (unchanged).
                    for _c in _dpm_clouds:
                        self._files.append(CloudProperties(rname, cloud=_c))
                else:
                    self._files.append(CloudProperties(rname))

        # Files that should be created in case root folder in addition to the region folders.

        if len(regions) > 1:
            self._files.append(FvSolution())
            self._files.append(RegionProperties())

        # Files that should be in case root folder only

        self._files.append(G())

        self._files.append(ControlDict())

        return errors

    def _appendSolidPhasePhysicalProperties(self, rname: str):
        """physicalProperties.<phase> for solidThermalEquilibrium fvModels.

        The v13 solidThermalEquilibrium cell-zone fvModel (fluid/blockedChannel)
        constructs a heSolidThermo for its named solidPhase and reads it from
        constant/physicalProperties.<phase>. The solid's properties come from
        the GUI-authored solid material whose name matches the phase (created
        on the Materials page); if no such material exists the file is skipped
        and the solver surfaces the gap.
        """
        try:
            from foamflow.coredb.cell_zone_db import CellZoneDB
            from foamflow.coredb.material_db import MaterialDB
            from foamflow.base.material.material import Phase
            from foamflow.openfoam.constant.solid_phase_physical_properties import (
                SolidPhasePhysicalProperties)

            phases = set()
            for czid, _czname in self._db.getCellZones(rname):
                zone_settings = CellZoneDB.getConstantFvModels(czid, self._db)
                equilibrium = zone_settings.get('solidThermalEquilibrium') or {}
                if equilibrium.get('enabled'):
                    phases.add(equilibrium.get('solidPhase') or 'solid')

            for phase in sorted(phases):
                mid = None
                for m in MaterialDB.getMaterials():
                    m_mid, m_name = str(m[0]), str(m[1])
                    if m_name == phase and MaterialDB.getPhase(m_mid) == Phase.SOLID:
                        mid = m_mid
                        break
                if mid is None:
                    logger.warning(
                        "solidThermalEquilibrium phase '%s' has no matching solid "
                        "material — physicalProperties.%s not generated. Add a solid "
                        "material named '%s' on the Materials page.",
                        phase, phase, phase)
                    continue
                self._files.append(SolidPhasePhysicalProperties(rname, phase, mid))
        except Exception:
            logger.exception('solid-phase physicalProperties scan failed')

    def _appendDynamicMeshCompanionFiles(self, rname: str):
        from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService

        root = DynamicMeshService().getDynamicMesh()
        mesh = root.motionForRegion(rname) if rname else root
        sequence = getattr(mesh, 'meshSequence', None)
        if sequence is not None and sequence.enabled:
            self._files.append(MeshTimesFile(sequence, rname))
            self._files.append(RawMeshSet(sequence, rname))

    def _generateFiles(self):
        for file in self._files:
            if self._canceled:
                return
            file.build().write()

    async def _runChemkinConversion(self):
        """Run chemkinToFoam when CHEMKIN import + convert-on-generate is
        configured, producing constant/<reactions> and constant/<speciesThermo>
        from the imported CHEMKIN sources. Reuses the same command builder the
        dialog previews, so preview == execution."""
        from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
        from foamflow.openfoam.chemkin_workflow import (
            build_chemkin_command, validate_chemkin_params)
        from foamflow.openfoam.chemkin_to_foam import ChemkinToFoam

        params = SpeciesCombustionModelDB.getChemkinParams()
        if not params.get('convertOnGenerate', False):
            return
        # Nothing configured yet — leave any existing constant/reactions as-is.
        if not params.get('chemFile') and not params.get('thermoFile'):
            return

        issues = validate_chemkin_params(params)
        if issues:
            raise RuntimeError(self.tr('CHEMKIN import: ') + '; '.join(issues))

        caseRoot = FileSystem.caseRoot()
        self.progress.emit(self.tr('Converting CHEMKIN mechanism...'))

        # Stage the source files into constant/chemkin/ and normalise line endings.
        svc = ChemkinToFoam(str(caseRoot))
        svc.copy_sources(params['chemFile'], params['thermoFile'],
                         params.get('transportFile', ''))
        svc.normalize_crlf()

        cmd = build_chemkin_command(params).split()
        self._cm = RunUtility(cmd[0], *cmd[1:], cwd=caseRoot)
        await self._cm.start()
        result = await self._cm.wait()
        self._cm = None
        if self._canceled:
            raise CanceledException
        if result != 0:
            raise RuntimeError(self.tr('CHEMKIN conversion (chemkinToFoam) failed.'))

    @staticmethod
    def _unsupportedBoundaryTypeErrors(db) -> str:
        """WS-A1a: report boundaries whose physical type was removed for v13.

        Such a type (Far-Field Riemann / Subsonic Inlet / Subsonic Outflow) would
        expand to a NextFOAM-only patch field that OpenFOAM v13 rejects at read
        time. They are gone from the picker, but a hand-edited or imported project
        could still carry one — surface a clear error before generation instead of
        writing an unknown patch field.
        """
        errors = ''
        for rname in db.getRegions():
            for bcid, bcname, bctype in db.getBoundaryConditions(rname):
                if BoundaryType(bctype) in UNSUPPORTED_V13_BOUNDARY_TYPES:
                    errors += QCoreApplication.translate(
                        'CaseGenerator',
                        f'Boundary "{bcname}" uses "{BoundaryDB.dbBoundaryTypeToText(BoundaryType(bctype))}", '
                        f'which is not supported in OpenFOAM v13. '
                        f'Change its type in the Boundary Conditions page.\n')
        return errors

    def _combustionTurbulenceError(self):
        """The combustion model's momentum-transport requirement, or None.

        FF-0066. Some v13 combustion models are written against one
        simulationType and reach into the object registry for it without
        checking. FSD is the only one in v13 today: `FSD.C` does
        `lookupObject<compressible::LESModel>` and calls `.delta()` on the
        result one line later, so a RAS or laminar case stops in the registry
        with a C++ type name instead of anything a user can act on.

        The requirement is DECLARED in
        `resources/configurations/openfoam_v13_combustion_models.yaml` and read
        back by `required_simulation_type()`, which routes through
        `effective_combustion_model()` so FSD selected as a `zoneCombustion`
        child is answered the same way as a direct selection. This method
        therefore knows nothing about which model it is guarding, and a model
        that declares no simulationType token is never asked to have one.
        """
        from foamflow.coredb.combustion_model_db import CombustionModelDB
        from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB
        from foamflow.openfoam.v13.combustion_registry import required_simulation_type

        model = CombustionModelDB.getCombustionModel().value
        required = required_simulation_type(model, self._db)
        if not required:
            return None

        # No db argument: `getSimulationType` falls through to `db.exists`
        # for a registry entry without a simulationType, and CoreDBReader
        # has getValue but not exists. The live CoreDB is what the GUI is
        # about to generate from either way.
        actual = TurbulenceModelsDB.getSimulationType() or ''
        if actual.lower() == required.lower():
            return None

        shown = actual or 'laminar'
        return QCoreApplication.translate(
            'CaseGenerator',
            f'The "{model}" combustion model is only defined for {required} '
            f'and this case is configured as "{shown}". '
            f'OpenFOAM v13 looks the {required} model up while constructing '
            f'the combustion model and stops if it is not there. '
            f'Select an {required} model on Setup > Models > Turbulence, or '
            f'choose a different model on '
            f'Setup > Models > Species & Combustion.')

    def _validate(self, solver):
        from foamflow.openfoam.backend import get_backend, OpenFoamBackend
        if get_backend() == OpenFoamBackend.OPENFOAM_V13:
            solver_name = solver if isinstance(solver, str) else getattr(solver, 'executable', '')
            if solver_name in ('TSLAeroFoam', 'UTSLAeroFoam'):
                return QCoreApplication.translate(
                    'CaseGenerator',
                    'Density-based solvers (TSLAeroFoam/UTSLAeroFoam) '
                    'are not supported with OpenFOAM Foundation v13. '
                    'Please switch to a pressure-based solver.')

            # Run Lagrangian validations if enabled
            from foamflow.base.model.DPM_model import DPMModelManager
            if DPMModelManager.properties().enabled:
                from foamflow.openfoam.v13.services.lagrangian_validation_service import LagrangianValidationService
                lagrangian_errors = LagrangianValidationService.validate_config()
                if lagrangian_errors:
                    return "\n".join(lagrangian_errors)

            from foamflow.openfoam.validation.cell_zone_conditions_validator import CellZoneConditionsValidator
            cell_zone_errors = CellZoneConditionsValidator.validate_config(self._db)
            if cell_zone_errors:
                return "\n".join(cell_zone_errors)

            # FF-0066. A combustion model may require a particular
            # momentum-transport simulationType, and until now nothing in the
            # product knew it: the Combustion page offered FSD whatever the
            # Turbulence page said, and the two pages never met. v13's FSD
            # looks an LESModel up in the object registry unguarded, so the
            # diagnostic a RAS or laminar case gave the user was an
            # objectRegistry fatal about a C++ type name. The requirement is
            # declared in openfoam_v13_combustion_models.yaml and read from
            # there, so this branch does not have to know which model it is
            # about.
            turbulence_err = self._combustionTurbulenceError()
            if turbulence_err:
                return turbulence_err

        if not GeneralDB.isTimeTransient():
            is_cavitation = (solver == 'interPhaseChangeFoam' or solver == 'interPhaseChangeDyMFoam') or (not isinstance(solver, str) and solver.physics_family == 'vof_cavitation')
            is_multiphase = (solver == 'multiphaseInterFoam') or (not isinstance(solver, str) and solver.physics_family == 'vof_multiphase')
            if is_cavitation:
                return QCoreApplication.translate('CaseGenerator',
                                                     'interPhaseChangeFoam supports time transient calculation only.')
            if is_multiphase:
                return QCoreApplication.translate('CaseGenerator',
                                                  'multiphaseInterFoam supports time transient calculation only.')

        errors = ''
        # WS-A1a: fail loudly on a removed-in-v13 physical type rather than emit
        # an unknown NextFOAM patch field the solver rejects at read time.
        errors += self._unsupportedBoundaryTypeErrors(self._db)

        regions = self._db.getRegions()
        for rname in regions:
            boundaries = self._db.getBoundaryConditions(rname)
            for bcid, bcname, bctype in boundaries:
                xpath = BoundaryDB.getXPath(bcid)

                if BoundaryDB.needsCoupledBoundary(BoundaryType(bctype)) and self._db.getValue(xpath + '/coupledBoundary') == '0':
                    errors += QCoreApplication.translate(
                        'CaseGenerator',
                        f'{BoundaryDB.dbBoundaryTypeToText(BoundaryType(bctype))} boundary "{bcname}" needs a coupled boundary.\n')

                if BoundaryType(bctype) == BoundaryType.CYCLIC_ACMI:
                    if self._db.getValue(xpath + '/fallbackBoundary') == '0':
                        errors += QCoreApplication.translate(
                            'CaseGenerator',
                            f'{BoundaryDB.dbBoundaryTypeToText(BoundaryType(bctype))} boundary "{bcname}" needs a fallback boundary.\n')

        return errors

    def _gatherBoundaryConditionsFiles(self, region, path, processorNo=None):
        time = '0'

        self._files.append(Alphat(region, time, processorNo))

        self._files.append(K(region, time, processorNo))
        self._files.append(Nut(region, time, processorNo))
        self._files.append(Epsilon(region, time, processorNo))
        self._files.append(Omega(region, time, processorNo))
        self._files.append(NuTilda(region, time, processorNo))
        self._files.append(GammaInt(region, time, processorNo))
        self._files.append(ReThetat(region, time, processorNo))

        self._files.append(P(region, time, processorNo, 'p_rgh'))
        self._files.append(P(region, time, processorNo, 'p'))
        self._files.append(U(region, time, processorNo))
        self._files.append(T(region, time, processorNo))

        # 0/Phi — the velocity potential potentialFoam reads. Written only when
        # the region asked for potential-flow initialisation (the writer
        # self-suppresses otherwise), so a case that does not use it gains no
        # file its reference lacks.
        self._files.append(Phi(region, time, processorNo))

        self._files.append(PointDisplacement(region, time, processorNo))

        if ModelsDB.isMultiphaseModelOn():
            for mid in region.secondaryMaterials:
                self._files.append(Alpha(region, time, processorNo, mid))
            if is_vof_multiphase():  # multiphaseInterFoam requires field file for all the phases
                self._files.append(Alpha(region, time, processorNo, region.mid))

        elif ModelsDB.isSpeciesModelOn():
            for mid, name in MaterialDB.getSpecies(region.mid).items():
                self._files.append(Specie(region, time, processorNo, mid, name))

        for scalarID, fieldName in self._db.getUserDefinedScalarsInRegion(region.rname):
            self._files.append(Scalar(region, time, processorNo, scalarID, fieldName))

        if ModelsDB.isRadiationModelOn() and ModelsDB.isEnergyModelOn():
            from foamflow.coredb.models_db import RadiationModel
            rad_model = ModelsDB.getRadiationModel()
            if rad_model == RadiationModel.P1:
                self._files.append(RadiationG(region, time, processorNo))
            elif rad_model == RadiationModel.FVDOM:
                self._files.append(RadiationIDefault(region, time, processorNo))

    async def setupCase(self):
        self._canceled = False
        self.progress.emit(self.tr('Generating case'))

        caseRoot = FileSystem.caseRoot()

        self.progress.emit(self.tr('Generating Files...'))

        if errors := self._gatherFiles():
            raise RuntimeError(errors)

        hasInitiailied = False
        boundaryConditionsPath = FileSystem.boundaryConditionsPath(self._db.getRegions()[0])
        if boundaryConditionsPath.is_dir() and any(boundaryConditionsPath.iterdir()):
            hasInitiailied = True

        await asyncio.to_thread(self._generateFiles)
        if self._canceled:
            raise CanceledException

        # Convert an imported CHEMKIN mechanism into constant/reactions +
        # constant/speciesThermo. The dialog stores the source files and a
        # "Convert on case generation" flag, but nothing ran the conversion — so
        # the advertised checkbox was a no-op and the reactions/thermo never
        # appeared. Runs after files are written (chemkin sources are in place)
        # and before decomposition/initialisation.
        await self._runChemkinConversion()
        if self._canceled:
            raise CanceledException

        if not hasInitiailied:
            self.progress.emit(self.tr('Initialize Case...'))
            await self.initialize()

    async def initialize(self):
        self._canceled = False

        for rname in self._db.getRegions():
            if await self._initializeRegion(rname) != 0:
                raise RuntimeError
            if self._canceled:
                raise CanceledException

    def cancel(self):
        self._canceled = True
        if self._cm is not None:
            self._cm.cancel()

    async def _initializeRegion(self, rname):
        sectionNames: list[str] = coredb.CoreDB().getList(
            f'/regions/region[name="{rname}"]/initialization/advanced/sections/section/name')
        if len(sectionNames) > 0:
            self.progress.emit(self.tr('Setting Section Values'))

            caseRoot = FileSystem.caseRoot()
            if rname:
                self._cm = RunParallelUtility('setFields', '-writeBoundaryFields', '-case', caseRoot, '-region', rname,
                                              cwd=caseRoot, parallel=parallel.getEnvironment())
            else:
                self._cm = RunParallelUtility('setFields', '-writeBoundaryFields', '-case', caseRoot,
                                              cwd=caseRoot, parallel=parallel.getEnvironment())

            await self._cm.start()

            rc = await self._cm.wait()
            if rc != 0:
                return rc

        # Hybrid initialisation runs AFTER setFields, on the fields it produced.
        # Previously nothing called it at all: `initialize()` ran setFields and
        # returned 0, so selecting Hybrid reported "Initialization Completed"
        # while producing no potential-flow U or phi whatsoever.
        return await self._runPotentialFlow(rname)

    async def _runPotentialFlow(self, rname):
        """Run potentialFoam for a region that selected Hybrid initialisation.

        Returns 0 when there is nothing to do or the run succeeded. A non-zero
        return is fatal to initialisation: the case would otherwise continue
        from a half-written U that nobody chose.
        """
        from pathlib import Path
        from foamflow.openfoam.boundary_conditions.Phi import (
            potentialFlowCommand, potentialFlowEnabled)

        if not potentialFlowEnabled(rname):
            return 0

        # potentialFoam has no `-region` option (verified against the binary's
        # own option list, OpenFOAM-13 build 13-58ed5c2046ef), so it cannot be
        # aimed at one region of a multi-region case. Refuse rather than run it
        # against the wrong mesh.
        if rname and len(self._db.getRegions()) > 1:
            logger.error('Hybrid initialisation is not available for '
                         'multi-region cases: potentialFoam has no -region '
                         'option.')
            return 1

        args = potentialFlowCommand(rname)
        if not args:
            return 0

        self.progress.emit(self.tr('Potential-Flow Initialization...'))
        caseRoot = FileSystem.caseRoot()

        # Back up the fields potentialFoam overwrites. It rewrites U before it
        # has finished, so a failure part-way leaves a field that is neither the
        # initialised one nor what the user set.
        backups = {}
        zero = Path(caseRoot) / '0'
        for name in ('U', 'phi'):
            src = zero / name
            if src.is_file():
                try:
                    backups[src] = src.read_bytes()
                except OSError:
                    logger.debug('could not back up 0/%s', name, exc_info=True)

        self._cm = RunParallelUtility(args[0], *args[1:], '-case', caseRoot,
                                      cwd=caseRoot,
                                      parallel=parallel.getEnvironment())
        await self._cm.start()
        rc = await self._cm.wait()

        # potentialFoam writes a VOLUMETRIC phi. A compressible or multiphase
        # solver expects a MASS flux, and handing it the wrong one is a
        # dimensional mismatch at start-up rather than a small error. Drop it
        # for those families and let the solver build its own on the first step;
        # keep it where the consuming solver wants volumetric flux.
        if rc == 0:
            try:
                from foamflow.openfoam.solver import findSolver
                cmd = findSolver()
                module = getattr(cmd, 'solver_module', '') or ''
            except Exception:
                module = ''
            if module and module not in _VOLUMETRIC_PHI_MODULES:
                stale = zero / 'phi'
                if stale.is_file():
                    try:
                        stale.unlink()
                        logger.info('Removed the volumetric phi potentialFoam '
                                    'wrote: %s expects a mass flux.', module)
                    except OSError:
                        logger.debug('could not remove 0/phi', exc_info=True)

        if rc != 0 or not (zero / 'U').is_file():
            for path, data in backups.items():
                try:
                    path.write_bytes(data)
                except OSError:
                    logger.debug('could not restore %s', path, exc_info=True)
            logger.error('Potential-flow initialisation failed (rc=%s). The '
                         'previous 0/ fields have been restored.', rc)
            return rc or 1
        return 0
