#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio; from foamflow.openfoam.generation_report import writer_fault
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
from foamflow.openfoam.constant.dynamic_mesh_dict import DynamicMeshDict; from foamflow.services.dynamic_mesh.remesh import case_zones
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
from foamflow.openfoam.constant.turbulence_properties import TurbulenceProperties
from foamflow.openfoam.boundary_conditions.alpha import Alpha
from foamflow.openfoam.boundary_conditions.alphat import Alphat
from foamflow.openfoam.boundary_conditions.dynamic_lagrangian_fields import Flm, Fmm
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
from foamflow.openfoam.system.map_fields_dict import MapFieldsDict, mapFieldsCommand, mapFieldsSettings

logger = logging.getLogger(__name__)

# Solver modules that consume the VOLUMETRIC flux potentialFoam writes. Anything
# else works in mass flux, so the file potentialFoam leaves behind is not the
# quantity that solver reads.
_VOLUMETRIC_PHI_MODULES = {
    'incompressibleFluid', 'incompressibleVoF', 'incompressibleDriftFlux',
    'incompressibleMultiphaseVoF', 'incompressibleDenseParticleFluid',
}

# STB-17: the case files are built in a worker thread that reads the settings
# tree, so the GUI must not edit it meanwhile. Listeners are called with True
# before the worker starts and with False after it ends (the main window locks
# its input). STB-04: autosave waits while any generation runs.
_workerReadListeners = []
_activeGenerations = 0


def addWorkerReadListener(listener):
    if listener not in _workerReadListeners:
        _workerReadListeners.append(listener)


def removeWorkerReadListener(listener):
    if listener in _workerReadListeners:
        _workerReadListeners.remove(listener)


def generationActive() -> bool:
    return _activeGenerations > 0


def _notifyWorkerRead(active: bool):
    for listener in list(_workerReadListeners):
        try:
            listener(active)
        except Exception:
            logger.warning('A case-generation listener failed', exc_info=True)


def structuralTimeSchemeError():
    """The one time-scheme selection a solidDisplacement case cannot carry.

    FF-0130.  A module-level function rather than a method so that a test can
    drive the guard itself instead of reading it as source; every other guard
    on this path is asserted by text, which is the weaker of the two shapes.

    It answers None for anything that is not that exact combination -- LTS on a
    fluid case is not merely allowed, it is the selection three fvSchemes
    generators exist to honour.
    """
    from foamflow.openfoam.solver import is_structural_solid
    try:
        if not is_structural_solid():
            return None
        db = CoreDBReader()
        if (_effectiveDdtDefault(db)  # the ddt default v13 reads, override rows included
                != 'localEuler'):
            return None
    except (LookupError, ValueError, TypeError, AttributeError):
        logger.debug('structural time-scheme probe failed', exc_info=True)
        return None
    return QCoreApplication.translate(
        'CaseGenerator',
        'The ddt default is "Local Euler (LTS)" (time scheme or a Scheme Overrides ddt row), which a structural '
        '(solidDisplacement) case cannot run: it has no flux and no Courant '
        'number, and its time derivative is written to d2dt2Schemes. Choose '
        'First or Second Order Implicit and no localEuler ddt override on the Numerical Conditions page, or '
        'switch the analysis type away from structural.')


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
        if errors := case_zones.prepare_generation(self): return errors  # moving-body remesh zones; refuses when ineligible
        # Files that can be in case root folder or region folders
        if missing := _missingAttachmentErrors(): return missing  # AJ AT P1-03: every missing external data file is named before any file is written; GW.7 pf: own name, so a clean gather still returns '' (was None)
        from foamflow.openfoam.backend import get_backend, OpenFoamBackend
        is_v13 = get_backend() == OpenFoamBackend.OPENFOAM_V13
        spec = None
        adapter = None
        if is_v13:
            from foamflow.openfoam.v13.case_spec import CaseSpec
            from foamflow.openfoam.v13.adapters import get_adapter
            spec = CaseSpec.from_db()
            adapter = get_adapter(spec.physics_family)
        self._spec = spec; self._adapter = adapter  # FF-0100: kept so _generateFiles can clear what this family forbids
        regions = self._db.getRegions()
        self._files = []
        self._files.extend(_solidification_alpha_files(self._db))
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
                self._files.append(DynamicMeshDict(rname, case_zones.cap_for(self, rname)))
                self._appendDynamicMeshCompanionFiles(rname)
                self._appendSolidPhasePhysicalProperties(rname)
            else:
                if not (is_v13 and region.isFluid() and not ModelsDB.isEnergyModelOn()):
                    self._files.append(ThermophysicalProperties(rname))
                self._files.append(OperatingConditions(rname))
                if not is_v13:
                    self._files.append(MRFProperties(rname))
                self._files.append(DynamicMeshDict(rname, case_zones.cap_for(self, rname)))
                self._appendDynamicMeshCompanionFiles(rname)

                if region.isFluid():
                    self._files.append(TurbulenceProperties(rname))
                    self._files.append(TransportProperties(rname))
                    if is_v13 and _mrmpRegionDB().isMultiphaseRegion(rname):  # MRMP: the region's own model
                        if _mrmpRegionDB().isEulerEulerRegion(rname):
                            self._files.append(PhasePropertiesEuler(rname))
                        elif _mrmpRegionDB().isDriftFluxRegion(rname):
                            self._files.append(PhasePropertiesDriftFlux(rname))
                        else:
                            self._files.append(PhaseProperties(rname))

            if is_v13:
                self._files.append(MRFProperties(rname))
                self._files.append(RotatingZoneProperties(rname))
                if region.isFluid():
                    self._files.append(WaveProperties(rname))

            self._files.extend([Boundary(rname), *Boundary.meshSequenceBoundaries(rname)])  # WB-088: + constant/meshes/<t>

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
                self._files.extend(_withPointMotionField(adapter.field_objects(spec, rname, time), spec, rname, region, time))
                # FA-RL1-8: 0/Phi carries the potential-flow patch treatments
                # (potentialFoam createFields.H:76-100 READ_IF_PRESENT); the
                # writer self-suppresses unless the region enabled it.
                if region.isFluid():
                    self._files.append(Phi(region, time, None))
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
            self._files.append(_regionFvModels(rname, self._files))
            from foamflow.openfoam.constant.alpha_blockage import alphaBlockageFiles  # GG-235/262
            self._files.extend(alphaBlockageFiles(self._db, region))
            self._files.append(SetFieldsDict(region))
            # GG-648: system/setAtmBoundaryLayerDict, only while the step is on.
            from foamflow.openfoam.system.set_atm_boundary_layer import SetAtmBoundaryLayerDict
            self._files.append(SetAtmBoundaryLayerDict(rname))
            # GG-789, GG-795: system/populationBalanceSetPhaseSizeDistribution
            # and constant/initialDistribution.<phase>, when authored.
            from foamflow.openfoam.system.population_balance_set_size_distribution import (
                PopulationBalanceSetSizeDistribution)
            self._files.append(PopulationBalanceSetSizeDistribution(rname))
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
                from foamflow.openfoam.lagrangian.cloud_placement import v13_clouds_in_region  # AH CL P1-06
                _v13_clouds = v13_clouds_in_region(_dpm_clouds, rname, regions)  # only clouds this region carries
                for _c in _v13_clouds:
                    _twoWay = _c.coupling_mode == 'twoWayFvModel'
                    for _fname in required_fields_for(_c.cloud_type):
                        self._files.append(LagrangianField(rname, _c, _fname, time))  # start-time dir, as the Eulerian fields
                    self._files.append(LagrangianModelsDict(rname, _c))
                    self._files.append(LagrangianPhysicalProperties(rname, _c))
                    self._files.append(LagrangianSchemesDict(rname, _c, _twoWay))
                    self._files.append(LagrangianSolutionDict(rname, _c, _twoWay))
                # The legacy writer must not also fire for a v13 cloud: it would
                # emit a constant/<name>Properties that nothing reads.
                from foamflow.openfoam.lagrangian.cloud_placement import legacy_clouds_in_region  # FA-RL2-12
                _dpm_clouds = legacy_clouds_in_region(_dpm_clouds, rname, regions)
                if not _dpm_clouds:
                    pass
                elif len(_dpm_clouds) > 1:
                    # Multi-cloud carrier-solver case (e.g. coal + limestone):
                    # one constant/<cloudName>Properties per cloud, registered via
                    # the fvModels clouds(...) list. Single-cloud/dense cases keep
                    # the legacy constant/cloudProperties (unchanged).
                    for _f in _legacy_multi_cloud_files(rname, _dpm_clouds):
                        self._files.append(_f)
                else:
                    self._files.append(CloudProperties(rname))

        # Files that should be created in case root folder in addition to the region folders.

        if len(regions) > 1:
            self._files.append(FvSolution())
            self._files.append(RegionProperties())

        # Files that should be in case root folder only

        # v13 buoyancy.C:36-45 reads g from the region's constant/; the case-root copy is read only without regions.
        if len(regions) <= 1:
            self._files.append(G())

        self._files.append(ControlDict())
        # GG-373: read by mapFields/mapFieldsPar from the case-root system/
        # whatever the region; written only while a region maps a previous case.
        self._files.append(MapFieldsDict())

        return errors

    def _appendSolidPhasePhysicalProperties(self, rname: str):
        """physicalProperties.<phase> for solidThermalEquilibrium fvModels.

        The v13 solidThermalEquilibrium cell-zone fvModel (fluid/blockedChannel)
        constructs a heSolidThermo for its named solidPhase and reads it from
        constant/physicalProperties.<phase>. The solid's properties come from
        the GUI-authored solid material whose name matches the phase (created
        on the Materials page); P1-05: _validate refuses a phase with no such
        solid material (solid_phase_preflight) before any file is written.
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

            if phases:
                # GG-263: the solidThermo also reads 0/T.<phase>
                # (blockedChannel/0/T.solid: uniform 300, calculated).
                from foamflow.coredb.run_calculation_db import RunCalculationDB
                from foamflow.openfoam.boundary_conditions.generic_field import PhaseQualifiedField
                region = self._db.getRegionProperties(rname)
                for phase in sorted(phases):
                    self._files.append(PhaseQualifiedField(
                        region, RunCalculationDB.getStartTime(), None,
                        base_name='T', phase_name=phase, dimensions='[0 0 0 1 0 0 0]',
                        initial_value=region.initialTemperature, all_calculated=True))
            for phase in sorted(phases):
                mid = None
                for m in MaterialDB.getMaterials():
                    m_mid, m_name = str(m[0]), str(m[1])
                    if m_name == phase and MaterialDB.getPhase(m_mid) == Phase.SOLID:
                        mid = m_mid
                        break
                if mid is None:
                    # FA-A56-10: the solver reads physicalProperties.<phase>;
                    # stop generation instead of writing a case without it.
                    raise ValueError(
                        f"solidThermalEquilibrium phase '{phase}' has no matching solid "
                        f"material, so physicalProperties.{phase} cannot be written. Add a "
                        f"solid material named '{phase}' on the Materials page.")
                self._files.append(SolidPhasePhysicalProperties(rname, phase, mid))
        except Exception:
            logger.exception('solid-phase physicalProperties scan failed')
            raise  # FA-A56-10

    def _appendDynamicMeshCompanionFiles(self, rname: str):
        from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService

        root = DynamicMeshService().getDynamicMesh()
        mesh = root.motionForRegion(rname) if rname else root
        sequence = getattr(mesh, 'meshSequence', None)
        if sequence is not None and sequence.enabled:
            self._files.append(MeshTimesFile(sequence, rname))
            self._files.append(RawMeshSet(sequence, rname))
        if root.remeshForRegion(rname).enabled:
            from foamflow.openfoam.system.remesh_dict import RemeshDict
            self._files.extend(case_zones.companion_files(self, rname, RemeshDict))

    def _generateFiles(self):
        # P1-01: write and prune as one staged set. The previous generated files
        # are kept aside and restored (bytes and times) on a write or prune error
        # or a Cancel (then setupCase raises CanceledException as before). The
        # prunes keep their order: LWB-101, FF-0100, WB-028.
        from foamflow.openfoam.generation_publish import publishGeneratedFiles
        publishGeneratedFiles(self, lambda: (_pruneUnwrittenTurbulenceFields(self._files), self._pruneForbiddenConstantFiles(), _pruneUnwrittenPRef(self._files, self._db.getRegions()), _pruneUnwrittenEnergyFiles(self._files, self._db.getRegions()), _pruneCaseRootFilesUnreadWithRegions(self._files, self._db.getRegions()), case_zones.prune_stale_remesh_dicts(self._files, self._db.getRegions())))  # FA-A78-6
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

        # FF-0046. Stage into <case>/chemkin/ (the dir build_command names; it runs with cwd=caseRoot) and normalise line endings.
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

    async def _runZeroDimensionalMesh(self):
        """FA-RD-1: the zero-dimensional reactor needs a mesh with no
        geometric direction (v13 zeroDimensionalFixedPressureConstraint.C:155-161);
        v13 builds it with zeroDimensionalMesh in place of blockMesh
        (tutorials/multicomponentFluid/nc7h16/Allrun:7)."""
        from foamflow.openfoam.zero_dimensional_reactor import (
            ZERO_DIMENSIONAL_MESHER, reactorEnabled)
        if not reactorEnabled(self._db):
            return
        caseRoot = FileSystem.caseRoot()
        self.progress.emit(self.tr('Building the zero-dimensional mesh...'))
        self._cm = RunUtility(ZERO_DIMENSIONAL_MESHER, '-case', caseRoot, cwd=caseRoot)
        await self._cm.start()
        result = await self._cm.wait()
        self._cm = None
        if self._canceled:
            raise CanceledException
        if result != 0:
            raise RuntimeError(self.tr('zeroDimensionalMesh failed.'))

    async def _createNonConformalCouples(self):
        """Couple the non-conformal Interface pairs (FF-P006 b10-8).

        A pair whose patches do not match face for face is coupled by v13's
        createNonConformalCouples, which adds the nonConformalCyclic and
        nonConformalError patches to polyMesh/boundary and (fields yes) their
        entries to every field. Run it once per region (and once more for
        the couples that join two regions), after the boundary and
        field files are written and only for couples the mesh does not yet
        carry, so regenerating the case never adds a couple twice.
        """
        from foamflow.openfoam.polymesh import non_conformal_interface as nci

        caseRoot = FileSystem.caseRoot()
        for rname in self._db.getRegions():
            couples = nci.pendingCouples(self._db, rname, caseRoot)
            if not couples:
                continue
            path = nci.dictPath(caseRoot, rname)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(nci.couplesDictText(couples), encoding='utf-8')

            self.progress.emit(self.tr('Creating non-conformal couples...'))
            args = ['-case', caseRoot] + (['-region', rname] if rname else [])
            self._cm = RunUtility('createNonConformalCouples', *args, cwd=caseRoot)
            await self._cm.start()
            result = await self._cm.wait()
            self._cm = None
            if self._canceled:
                raise CanceledException
            if result != 0:
                raise RuntimeError(self.tr('createNonConformalCouples failed for the non-conformal '
                                           'interface pairs {0}.').format(', '.join(couples)))

        # GG-231: couples between two regions live in ONE case-level dict
        # (owner / neighbour entries naming their regions), run once without -region.
        regionCouples = nci.pendingRegionCouples(self._db, caseRoot)
        if regionCouples:
            path = nci.regionDictPath(caseRoot)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(nci.regionCouplesDictText(regionCouples), encoding='utf-8')

            self.progress.emit(self.tr('Creating non-conformal couples between regions...'))
            self._cm = RunUtility('createNonConformalCouples', '-case', caseRoot, cwd=caseRoot)
            await self._cm.start()
            result = await self._cm.wait()
            self._cm = None
            if self._canceled:
                raise CanceledException
            if result != 0:
                raise RuntimeError(self.tr('createNonConformalCouples failed for the region '
                                           'interface pairs {0}.').format(', '.join(regionCouples)))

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
                from foamflow.openfoam.v13.services.lagrangian_validation_service import LagrangianValidationService; from foamflow.openfoam.v13.parcel_option_checks import parcelOptionErrors  # T8-S10
                lagrangian_errors = LagrangianValidationService.validate_config() + parcelOptionErrors()
                if lagrangian_errors:
                    return "\n".join(lagrangian_errors)

            from foamflow.openfoam.validation.cell_zone_conditions_validator import CellZoneConditionsValidator; from foamflow.openfoam.solid_phase_preflight import solidPhaseMaterialErrors
            cell_zone_errors = CellZoneConditionsValidator.validate_config(self._db) + self._speciesCombustionErrors() + solidPhaseMaterialErrors(self._db)  # P1-05
            if cell_zone_errors:
                return "\n".join(cell_zone_errors)

            # FF-0130. "Local Euler (LTS)" is withdrawn from the Numerical
            # Conditions page for a structural case, but withdrawing a combo
            # item does not unset a leaf: the value is global, durable, and can
            # have been authored before the solver was switched. So the "say
            # so" half of the register's second remedy goes here, where a
            # generation cannot miss it -- _validate runs at the head of
            # _gatherFiles, before a single writer is constructed.
            structural_ddt_err = structuralTimeSchemeError() or filmTimeSchemeError() or alphaDdtSubCycleError(self._db) or steadyDdtError(self._db) or structuralMaterialError() or structuralThermalAnchorError()  # FF-0103 on the load route
            if structural_ddt_err:
                return structural_ddt_err
            if (pc_err := impurePhaseChangeError(self._db)): return pc_err  # noqa: E701  (heatTransferLimited on a non-pure pair)
            if (sm_err := solidificationMeltingError(self._db)): return sm_err  # noqa: E701  (conflicts, gates, PCM in a solid region)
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
            granular_err = self._granularMomentumTransportError() or self._combustionSpeciesError() or self._greyMeanAbsorptionError()  # FF-0131; FF-0042, FF-0067 (this order; see those methods)
            if turbulence_err or granular_err:
                return turbulence_err or granular_err
        # Step O1 (owner yes, 24-11): no steady refusal for VoF cavitation or multiphase VoF. A steady VoF
        # case is written as local time stepping (ddt localEuler, fv_schemes.py), which OpenFOAM 13 runs:
        # incompressibleVoF.H:42, compressibleVoF.H:42, incompressibleMultiphaseVoF.H:40 "pseudo-transient
        # and steady simulations"; twoPhaseSolver/alphaPredictor.C:65-68 accepts localEuler (fatal only for
        # other schemes, :94-98); VoFSolver.C:150-160, 226-229 (LTS trDeltaT); tutorial DTCHull. The two
        # sentences that stood here ("... supports time transient calculation only") had no v13 source.
        # The LTS controls v13 reads for VoF are written to PIMPLE by fv_solution_writers.finalize.
        #
        #

        errors = ''
        # WS-A1a: fail loudly on a removed-in-v13 physical type rather than emit
        # an unknown NextFOAM patch field the solver rejects at read time.
        errors += self._unsupportedBoundaryTypeErrors(self._db)
        errors += self._waveConditionErrors()  # FA-RE-004

        regions = self._db.getRegions()
        for rname in regions:
            boundaries = self._db.getBoundaryConditions(rname)
            for bcid, bcname, bctype in boundaries:
                xpath = BoundaryDB.getXPath(bcid)

                if BoundaryDB.needsCoupledBoundary(BoundaryType(bctype)) and self._db.getValue(xpath + '/coupledBoundary') == '0':
                    errors += QCoreApplication.translate(
                        'CaseGenerator',
                        f'{BoundaryDB.dbBoundaryTypeToText(BoundaryType(bctype))} boundary "{bcname}" needs a coupled boundary.\n')

                # cyclicACMI removed (T9 R1): v13 has no cyclicACMI patch; offered route is nonConformalCyclic





                if BoundaryType(bctype) == BoundaryType.WALL:
                    errors += self._wallVelocityConditionErrors(rname, bcname, xpath)

        return errors or _tabulatedMaterialErrors()  # v70: (p, T) tables against the case states

    def _waveConditionErrors(self):
        """FA-RE-004: waveAlpha / waveVelocity read constant/waveProperties
        (waveSuperpositionNew.C:43-49, MUST_READ). It is written only from
        enabled Wave Conditions, so a wave boundary without them is refused."""
        from foamflow.openfoam.constant.wave_properties import _waveXPath  # MRMP: each region's own conditions
        if not (_missing := [r for r in self._db.getRegions() if not _mrmpWavesOn(self._db, _waveXPath(r))]):
            return ''
        names = [bcname for rname in _missing
                 for _bcid, bcname, bctype in self._db.getBoundaryConditions(rname)
                 if bctype == BoundaryType.WAVE.value]
        if not names:
            return ''
        return QCoreApplication.translate(
            'CaseGenerator',
            f'Wave boundary "{", ".join(names)}" needs Wave Conditions '
            f'(Models > Multiphase > Wave Conditions) for constant/waveProperties.\n')

    def _wallVelocityConditionErrors(self, rname, bcname, xpath):
        """Wall velocity conditions v13 accepts only in some case states
        (FF-P006 b9-9): report them here, before any file is written."""
        from foamflow.coredb.boundary_db import MovingWallMotion, ShearCondition, WallMotion
        from foamflow.openfoam.v13.wall_bc_availability import (
            maxwellSlipAvailable, mrfNoSlipFrameError, wallMrfZone)
        vpath = xpath + '/wall/velocity'
        motion = self._db.getValue(vpath + '/wallMotion/type')
        reason = ''
        if motion == WallMotion.STATIONARY_WALL.value:
            if (not self._db.getBool(vpath + '/wallMotion/stationaryWall/atmosphericWall')
                    and self._db.getValue(vpath + '/shearCondition') == ShearCondition.MAXWELL_SLIP.value):
                reason = maxwellSlipAvailable()[1]
        elif self._db.getValue(vpath + '/wallMotion/movingWall/motion') == MovingWallMotion.MRF_NO_SLIP.value:
            # GG-357: the wall dialog saves this before the zone is MRF; check here.
            reason = mrfNoSlipFrameError(rname, wallMrfZone(self._db, xpath), self._db)
        if not (reason := reason or _adsorptionAbsentError(self._db, xpath)):  # RX1-002 backstop
            return ''
        return QCoreApplication.translate('CaseGenerator', f'Wall "{bcname}": {reason}\n')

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
        self._files.append(Flm(region, time, processorNo))  # MOD-008 dynamicLagrangian
        self._files.append(Fmm(region, time, processorNo))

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

        if _mrmpRegionDB().isMultiphaseRegion(region.rname):  # MRMP: the region's own model
            for mid in region.secondaryMaterials:
                self._files.append(Alpha(region, time, processorNo, mid))
            if is_vof_multiphase(region.rname):  # multiphaseInterFoam requires field file for all the phases
                self._files.append(Alpha(region, time, processorNo, region.mid))

        elif ModelsDB.isSpeciesModelOn():
            for mid, name in MaterialDB.getSpecies(region.mid).items():
                self._files.append(Specie(region, time, processorNo, mid, name))

        from foamflow.openfoam.system.scalar_transport import written_scalars  # FA-RP4-1: 0/<name>.<phase>
        for scalarID, fieldName in written_scalars(self._db, region.rname):
            self._files.append(Scalar(region, time, processorNo, scalarID, fieldName))

        if ModelsDB.isRadiationModelOn() and ModelsDB.isEnergyModelOn():
            from foamflow.coredb.models_db import RadiationModel
            rad_model = ModelsDB.getRadiationModel()
            if rad_model == RadiationModel.P1:
                self._files.append(RadiationG(region, time, processorNo))
            elif rad_model == RadiationModel.FVDOM:
                self._files.append(RadiationIDefault(region, time, processorNo))

    async def setupCase(self):
        global _activeGenerations
        _activeGenerations += 1
        try:
            self._canceled = False
            self.progress.emit(self.tr('Generating case'))

            caseRoot = FileSystem.caseRoot()

            self.progress.emit(self.tr('Generating Files...'))

            if errors := self._gatherFiles():
                raise GenerationRefused(errors)  # SP-012 (S3) + T8-S5 P-RF1: GenerationRefused subclasses GenerationRefusal, a RuntimeError shown as a refusal

            hasInitiailied = False
            boundaryConditionsPath = FileSystem.boundaryConditionsPath(self._db.getRegions()[0])
            if boundaryConditionsPath.is_dir() and any(boundaryConditionsPath.iterdir()):
                hasInitiailied = True

            _notifyWorkerRead(True)
            try:
                await asyncio.to_thread(self._generateFiles)
            finally:
                _notifyWorkerRead(False)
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

            await self._createNonConformalCouples()
            if self._canceled:
                raise CanceledException

            await self._runZeroDimensionalMesh()  # FA-RD-1
            await self._runViewFactorPreprocessing()  # FA-RA-1
            if self._canceled:
                raise CanceledException

            if not hasInitiailied:
                self.progress.emit(self.tr('Initialize Case...'))
                await self.initialize(reset_cancel=False)  # WB-077/WB-111: keep a Cancel pressed during generation
            else:
                self._reportInitializationOutOfDate(caseRoot)  # D9 FA-A80-11
        finally:
            _activeGenerations -= 1

    async def _runViewFactorPreprocessing(self):
        """FA-RA-1: run faceAgglomerate and viewFactorsGen as the Radiation dialog says.

        OpenFOAM 13 viewFactor MUST_READs finalAgglom (written by
        faceAgglomerate.C:68-80) and subMap, constructMap, constructMapDim, F
        and globalFaceFaces (written by viewFactorsGen) at viewFactor.C:87-157,
        :244-252, so the solver aborts without them. Each ticked utility runs
        per fluid region after the case files (viewFactorsDict, qr) are
        written; "Reuse existing" skips a region whose artifacts are all
        present. A region left without them is refused here, by name, instead
        of in the solver.
        """
        from foamflow.coredb.models_db import RadiationModel
        from foamflow.coredb.region_db import RegionDB
        from foamflow.services.view_factor_preprocess_service import ViewFactorPreprocessService
        if ModelsDB.getRadiationModel() != RadiationModel.VIEW_FACTOR:
            return
        params = ModelsDB.getViewFactorParams()
        caseRoot = FileSystem.caseRoot()
        for rname in self._db.getRegions():
            if RegionDB.getRegionProperties(rname).isSolid():
                continue
            if params.get('reuseExisting') and ViewFactorPreprocessService.validate_artifacts(rname):
                continue
            # FA-RA-3: in Manual mode FoamFlow does not write system/viewFactorsDict
            # (faceAgglomerate.C:60-62 and viewFactorsGen read it with -region).
            vfDict = caseRoot / 'system' / rname / 'viewFactorsDict'
            if (params.get('dictMode') == 'manual'
                    and (params.get('runFaceAgglomerate') or params.get('runViewFactorsGen'))
                    and not vfDict.is_file()):
                raise RuntimeError(self.tr(
                    'View Factor dictionary mode is Manual, but {0} does not exist. Place your '
                    'viewFactorsDict there, or switch the mode to Auto.').format(vfDict))
            for utility, wanted in (('faceAgglomerate', params.get('runFaceAgglomerate')),
                                    ('viewFactorsGen', params.get('runViewFactorsGen'))):
                if not wanted:
                    continue
                self.progress.emit(self.tr('Running {}').format(utility))
                regionArgs = ('-region', rname) if rname else ()
                self._cm = RunParallelUtility(utility, '-case', caseRoot, *regionArgs,
                                              cwd=caseRoot, parallel=parallel.getEnvironment())
                await _startCapturingTail(self._cm)
                rc = await self._cm.wait()
                if rc != 0:
                    raise RuntimeError(_initialisationFailure(rname, rc, self._cm))
                if self._canceled:
                    raise CanceledException
            if missing := ViewFactorPreprocessService.missing_artifacts(rname):
                where = f'region "{rname}"' if rname else 'the case'
                raise RuntimeError(self.tr(
                    'The viewFactor radiation model needs {0} for {1}, which OpenFOAM reads at '
                    'start. Tick "Run Face Agglomerate Preprocessing" and "Run View Factors Gen '
                    'Preprocessing" in Models > Radiation > View Factor, or place the files from '
                    'an earlier run in the case.').format(', '.join(missing), where))

    async def initialize(self, *, reset_cancel=True):
        # setupCase() has already reset the flag and run its cancel checks; a
        # Cancel that arrived since must not be erased here (WB-077/WB-111), or
        # Generate & Run goes on to launch foamRun after the user pressed Cancel.
        if reset_cancel:
            self._canceled = False

        for rname in self._db.getRegions():
            if self._canceled:
                raise CanceledException
            if (rc := await self._initializeRegion(rname)) != 0:
                raise RuntimeError(_initialisationFailure(rname, rc, self._cm))
            if self._canceled:
                raise CanceledException
        self._recordInitialization(); _decompositionIsStaleAfterInitialisation()  # D9 FA-A80-11; D-PINIT

    # D9 FA-A80-11: Generate never re-runs setFields / mapFields on an initialised
    # case; it only says when the initial fields no longer match the settings.
    initializationOutOfDate = False

    def _recordInitialization(self):
        from foamflow.services import initialization_freshness
        initialization_freshness.record(FileSystem.caseRoot(), self._db)
        self.initializationOutOfDate = False

    def _reportInitializationOutOfDate(self, caseRoot):
        from foamflow.services import initialization_freshness
        try:
            stale = initialization_freshness.is_out_of_date(caseRoot, self._db)
        except Exception:
            logger.debug('initialisation freshness check failed', exc_info=True)
            stale = False
        self.initializationOutOfDate = stale
        if stale:
            text = initialization_freshness.notice()
            logger.warning(text)
            self.progress.emit(text)

    def cancel(self):
        self._canceled = True
        if self._cm is not None:
            self._cm.cancel()

    async def _initializeRegion(self, rname):
        from foamflow.openfoam.constant.dynamic_mesh_dict import createZonesArgs  # FA-RW2-2
        if cz := createZonesArgs(rname):
            self._cm = RunParallelUtility(*cz, '-case', FileSystem.caseRoot(), cwd=FileSystem.caseRoot(),
                                          parallel=_INIT_SERIAL)
            await _startCapturingTail(self._cm)
            if (rc := await self._cm.wait()) != 0:
                return rc
        # GG-373: map the fields of a previous case first, so the setFields
        # sections and Hybrid initialisation still apply on top of them.
        if (rc := await self._runMapFields(rname)) != 0:
            return rc

        # GG-648 (stackPlume Allrun): the ABL profile goes in first, so the
        # setFields sections below still win inside their zones.
        from foamflow.openfoam.system.set_atm_boundary_layer import copyOutletValues, setAtmBoundaryLayerArgs
        abl = setAtmBoundaryLayerArgs(rname)
        if abl:
            self.progress.emit(self.tr('Setting the atmospheric boundary layer'))
            caseRoot = FileSystem.caseRoot()
            self._cm = RunParallelUtility(*abl, '-case', caseRoot,
                                          cwd=caseRoot, parallel=_INIT_SERIAL)
            await _startCapturingTail(self._cm)
            rc = await self._cm.wait()
            if rc != 0:
                return rc
            copyOutletValues(rname)

        sectionNames: list[str] = coredb.CoreDB().getList(
            f'/regions/region[name="{rname}"]/initialization/advanced/sections/section/name')
        if len(sectionNames) > 0 or _hasDefaultScalarValues(rname):  # FA-RW2-1
            self.progress.emit(self.tr('Setting Section Values'))

            caseRoot = FileSystem.caseRoot()
            if rname:
                self._cm = RunParallelUtility('setFields', '-case', caseRoot, '-region', rname,
                                              cwd=caseRoot, parallel=_INIT_SERIAL)
            else:
                self._cm = RunParallelUtility('setFields', '-case', caseRoot,
                                              cwd=caseRoot, parallel=_INIT_SERIAL)

            await _startCapturingTail(self._cm)

            rc = await self._cm.wait()
            if rc != 0:
                return rc

        # GG-319, GG-337, GG-802: setWaves initialises the wave fields from
        # system/setWavesDict after setFields (the tutorials' Allrun order).
        from foamflow.openfoam.constant.wave_properties import setWavesArgs
        sw = setWavesArgs(rname)
        if sw:
            self.progress.emit(self.tr('Setting the wave fields'))
            caseRoot = FileSystem.caseRoot()
            self._cm = RunParallelUtility(*sw, '-case', caseRoot,
                                          cwd=caseRoot, parallel=_INIT_SERIAL)
            await _startCapturingTail(self._cm)
            rc = await self._cm.wait()
            if rc != 0:
                return rc

        # GG-789, GG-795 (t187 pipeBend Allrun): the population-balance size
        # distribution is set by foamPostProcess before the solver; the
        # function object acts only under foamPostProcess
        # (populationBalanceSetSizeDistribution.C:96-100).
        from foamflow.openfoam.system.population_balance_set_size_distribution import postProcessArgs
        pbe_args = postProcessArgs(rname)
        if pbe_args:
            self.progress.emit(self.tr('Setting the initial size distribution'))
            caseRoot = FileSystem.caseRoot()
            self._cm = RunParallelUtility(*pbe_args, '-case', caseRoot,
                                          cwd=caseRoot, parallel=_INIT_SERIAL)
            await _startCapturingTail(self._cm)
            rc = await self._cm.wait()
            if rc != 0:
                return rc

        # Hybrid initialisation runs AFTER setFields, on the fields it produced.
        # Previously nothing called it at all: `initialize()` ran setFields and
        # returned 0, so selecting Hybrid reported "Initialization Completed"
        # while producing no potential-flow U or phi whatsoever.
        return await self._runPotentialFlow(rname)

    async def _runMapFields(self, rname):
        """Run mapFields/mapFieldsPar when the region initialises from a previous case.

        Returns 0 when mapping is off or succeeded. A non-zero return is fatal
        to initialisation, like a failed setFields.
        """
        settings = mapFieldsSettings(rname)
        if settings is None:
            return 0

        self.progress.emit(self.tr('Mapping Fields from Previous Case...'))
        caseRoot = FileSystem.caseRoot()
        # D-PINIT: serial on the case root (see _INIT_SERIAL)
        args = mapFieldsCommand(rname, settings, False)
        self._cm = RunParallelUtility(args[0], *args[1:], '-case', caseRoot,
                                      cwd=caseRoot, parallel=_INIT_SERIAL)
        await _startCapturingTail(self._cm)
        return await self._cm.wait()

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
            # FA-A81-6: say the reason in the message the user sees, as phiCollisionError does
            raise RuntimeError('Hybrid initialisation is not available for '
                               'multi-region cases: potentialFoam has no -region '
                               'option. Choose Standard initialisation.')

        args = potentialFlowCommand(rname)
        if not args:
            return 0

        self.progress.emit(self.tr('Potential-Flow Initialization...'))
        caseRoot = FileSystem.caseRoot()

        # AH HY / P1-04: back up what the run can really write -- the START-TIME
        # directory of the root and of every processor folder -- check the
        # outputs the chosen options promise in the directories of the actual
        # layout, and on failure or cancel restore the fields byte for byte and
        # remove what the run created. Restoration is reported only after the
        # directories were read back and found as they were.
        from foamflow.openfoam.hybrid_init_guard import HybridInitGuard, phiCollisionError
        from foamflow.openfoam.boundary_conditions.Phi import caseFilesystemIsCaseSensitive
        from foamflow.coredb.run_calculation_db import RunCalculationDB
        # D-PINIT: potentialFoam runs serially on the case root (see _INIT_SERIAL)
        sensitive = caseFilesystemIsCaseSensitive()
        if refusal := phiCollisionError(args, sensitive):
            raise RuntimeError(refusal)
        guard = HybridInitGuard(caseRoot, RunCalculationDB.getStartTime(), args,
                                False, sensitive)
        try:
            guard.snapshot()
        except OSError as e:
            raise RuntimeError('Hybrid initialisation did not start: the fields it '
                               f'would change could not be backed up ({e}). '
                               'Nothing was changed.') from e

        def _rollback(reason):
            left = guard.restore()
            if left:
                logger.error('Hybrid initialisation: %s; could NOT restore: %s', reason, left)
                return (reason + ' The previous fields could NOT be fully restored; '
                        'check these files: ' + ', '.join(left[:8])
                        + (' ...' if len(left) > 8 else ''))
            logger.error('Hybrid initialisation: %s; the previous fields were restored.', reason)
            return reason + ' The previous fields were restored.'

        try:
            self._cm = RunParallelUtility(args[0], *args[1:], '-case', caseRoot,
                                          cwd=caseRoot, parallel=_INIT_SERIAL)
            await _startCapturingTail(self._cm)
            rc = await self._cm.wait()
        except BaseException:
            _rollback('potentialFoam was interrupted.')
            raise

        if self._canceled:
            msg = _rollback('Hybrid initialisation was cancelled.')
            if msg.endswith('were restored.'):
                raise CanceledException
            raise RuntimeError(msg)
        if rc != 0:
            raise RuntimeError(_rollback(_initialisationFailure(rname, rc, self._cm)))
        try:
            missing = guard.missingOutputs()
        except OSError as e:
            missing = [f'(outputs unreadable: {e})']
        if missing:
            raise RuntimeError(_rollback(
                'Hybrid initialisation failed: potentialFoam returned 0 but did not '
                'write ' + ', '.join(missing) + '.'))

        # potentialFoam writes a VOLUMETRIC phi. A compressible or multiphase
        # solver expects a MASS flux, and handing it the wrong one is a
        # dimensional mismatch at start-up rather than a small error. Drop it
        # for those families and let the solver build its own on the first step;
        # keep it where the consuming solver wants volumetric flux.
        try:
            from foamflow.openfoam.solver import findSolver
            cmd = findSolver(rname)  # MRMP: the module of the region potentialFoam ran on
            module = getattr(cmd, 'solver_module', '') or ''
        except Exception:
            module = ''
        if module and module not in _VOLUMETRIC_PHI_MODULES:
            if failed := guard.removeVolumetricPhi():
                raise RuntimeError(_rollback(
                    'Hybrid initialisation failed: the volumetric phi potentialFoam '
                    f'wrote could not be removed ({", ".join(failed)}); {module} '
                    'expects a mass flux.'))
            logger.info('Removed the volumetric phi potentialFoam wrote: %s '
                        'expects a mass flux.', module)
        return 0

    def _speciesCombustionErrors(self):
        """The species and combustion validator's sentences, as a list.

        FF-0041. `validate_species_combustion()` already refuses, by name,
        chemistry with no reaction mechanism and an external mechanism with
        no reactions file -- two states v13 cannot run -- but its only caller
        was the pre-launch lint, which the product never calls (FF-0127). So
        `_validate` wrote both cases and the user met an OpenFOAM fatal
        instead of the product's own sentence. It is consulted here, beside
        the cell-zone validator, so it gates generation the way its siblings
        do. Workflow 'off' returns '' at the validator's first branch.
        """
        from foamflow.openfoam.validation.species_combustion_validator \
            import validate_species_combustion

        err = validate_species_combustion()
        return [err] if err else []

    def _granularMomentumTransportError(self):
        """The granular phase whose momentum transport was overridden away.

        FF-0131. A dispersed phase with kinetic theory enabled gets
        Johnson-Jackson wall conditions -- `JohnsonJacksonParticleSlip` on
        U and `JohnsonJacksonParticleTheta` on Theta -- chosen off the
        phase ROLE alone, and both read `kineticTheory:gs0.<phase>` out of
        the object registry with no check. Only a momentum-transport model
        of kineticTheory puts it there. The run therefore stops at
        boundary-condition evaluation, which is where this defect was
        found, with a lookup failure naming a field the user never typed.

        The requirement is not declared in a registry file the way FF-0066
        declares its own, and deliberately: it is not a property of a model
        the user picked from a list. It is a property of the override
        mechanism itself, which by design replaces everything the rest of
        the product decided. Called from _validate, beside FF-0066's guard;
        FF-0112 removed the Turbulence column's route to the same state.
        """
        from foamflow.openfoam.constant.momentum_transport_phase import (
            overriddenGranularPhases)

        for rname in self._db.getRegions():
            phases = overriddenGranularPhases(rname)
            if not phases:
                continue
            return QCoreApplication.translate(
                'CaseGenerator',
                f'Phase "{phases[0]}" has kinetic-theory granular flow '
                f'enabled, but a raw per-phase momentum transport override '
                f'replaces its momentumTransport file with one that does '
                f'not select kineticTheory. The granular wall conditions '
                f'on this phase look up kineticTheory:gs0.{phases[0]}, '
                f'which no other model registers, so OpenFOAM v13 stops at '
                f'boundary-condition evaluation. Either clear kinetic '
                f'theory for this phase in the Euler pair dialog on '
                f'Setup > Models > Multiphase, or remove the override.')
        return None

    # -- b25-salvage: FF-0100, FF-0042 and FF-0067 re-landed from e9044cce,
    # appended at the end of the class so that no line the register cites
    # moves. They are reached from their original sites by same-line calls.

    def _pruneForbiddenConstantFiles(self):
        """FF-0100. Remove the constant/ dicts the active family forbids.

        Not emitting them is not enough. Case generation targets an EXISTING
        case directory and `FileSystem.initRegionDirs` only makes directories,
        so a dict written by an earlier configuration stays live. The same
        hazard is spelled out on `cross_physics.radiation_writer_objects`,
        which solves it the other way -- by always writing an explicit `off`
        state -- and that answer is only available to a solver that can READ
        the dict. `solidDisplacement` cannot read `thermophysicalTransport` in
        any shape the GUI writes: present-and-fluid-shaped is a fatal
        `lookup("model")`, and absent selects the default and runs. So for the
        families that forbid a file, removal is the only correct state.

        Deliberately narrow: only the names an adapter DECLARES forbidden, only
        under constant/, only files. These are GUI-generated dictionaries that
        every regeneration rewrites; nothing here is a user asset.
        """
        adapter = getattr(self, '_adapter', None)
        spec = getattr(self, '_spec', None)
        if adapter is None or spec is None:
            return
        try:
            forbidden = set(adapter.forbidden_files(spec))
        except Exception as exc:
            writer_fault('case_generator._pruneForbiddenConstantFiles', exc); logger.exception('forbidden-file list unavailable; nothing pruned')
            return
        if not forbidden:
            return

        written = set()
        for f in self._files:
            p = getattr(f, 'fullPath', None)
            if callable(p):
                try:
                    p = p()
                except Exception:
                    p = None
            if p:
                written.add(str(p))

        roots = [FileSystem.constantPath()]
        roots.extend(FileSystem.constantPath(r) for r in spec.regions if r)
        for root in roots:
            for name in sorted(forbidden):
                target = root / name
                if not target.is_file():
                    continue
                if str(target) in written:
                    # A writer emitted a file its own family forbids. That is a
                    # contradiction inside the product, not a stale leftover,
                    # and deleting it silently would hide it.
                    logger.warning(
                        'FF-0100: %s was both written and forbidden by family '
                        '%s; removing it, but the writer list and the '
                        'forbidden list disagree.',
                        target,
                        spec.physics_family,
                    )
                try:
                    target.unlink()
                    logger.info('FF-0100: removed forbidden %s', target)
                except OSError:
                    logger.exception('could not remove forbidden %s', target); raise  # P1-01: a failed prune rolls the generation back

    def _combustionSpeciesError(self):
        """The combustion model's specie-name requirement, or None.

        FF-0042. Three of the models the Combustion page offers -- `diffusion`,
        `infinitelyFastChemistry` and `FSD` -- are v13's three derivations of
        `singleStepCombustion`, and that base class looks the oxidiser up BY
        NAME with an unguarded `HashTable::operator[]`:
        `singleStepCombustion.C:60` in `massAndAirStoichRatios()`, called from
        the constructor, and `:261` in `fresCorrect()`. A mixture whose
        oxidiser is called `oxygen` therefore stops with `O2 not found in
        table` -- and until now the product said nothing, because the Mixture
        page and the Combustion page never met.

        The `oxidant` keyword does not rescue it. `diffusion.C:61` reads
        `oxidant` for its own source term and guards it with
        `containsSpecie`; the base class it derives from still hardcodes `O2`
        and runs first. So this is a requirement on the mixture, not a setting.

        The requirement is DECLARED in
        `resources/configurations/openfoam_v13_combustion_models.yaml` as a
        `specie:` token and read back by `required_species()`, which routes
        through `effective_combustion_model()` so one of the three selected as
        a `zoneCombustion` child is answered like a direct selection. This
        method therefore knows nothing about which model it is guarding, and a
        model that declares no specie is never asked to have one.
        """
        from foamflow.base.material.material import MaterialType
        from foamflow.coredb.combustion_model_db import CombustionModelDB
        from foamflow.coredb.region_db import RegionDB
        from foamflow.openfoam.v13.combustion_registry import required_species

        model = CombustionModelDB.getCombustionModel().value
        required = required_species(model, self._db)
        if not required:
            return None

        regions = self._db.getRegions()
        messages = []
        for rname in regions:
            mid = RegionDB.getMaterial(rname)
            if MaterialDB.getType(mid) != MaterialType.MIXTURE:
                # A region with no mixture cannot satisfy this and cannot be
                # diagnosed by it either; the "combustion needs species"
                # guards own that case.
                continue
            names = list(MaterialDB.getSpecies(mid).values())
            missing = [name for name in required if name not in names]
            if not missing:
                continue
            where = (
                f' of region "{rname}"' if rname and len(regions) > 1 else ''
            )
            wanted = ', '.join('"%s"' % m for m in missing)
            has = ', '.join(names) or 'no species'
            messages.append(
                QCoreApplication.translate(
                    'CaseGenerator',
                    f'The "{model}" combustion model requires a specie named '
                    f'exactly '
                    f'{wanted}. '
                    f'OpenFOAM v13 builds this model on singleStepCombustion, '
                    f'which '
                    f'looks the oxidiser up by that name with no fallback, so '
                    f'the run '
                    f'stops with "{missing[0]} not found in table" whatever '
                    f'else is '
                    f'configured. The mixture{where} has: {has}. '
                    f'Rename the oxidiser to "{missing[0]}" on Setup > '
                    f'Materials, or '
                    f'choose a different model on '
                    f'Setup > Models > Species & Combustion.',
                )
            )
        return '\n'.join(messages) if messages else None

    def _greyMeanAbsorptionError(self):
        """The grey-mean absorption model's specie requirement, or None.

        FF-0067. `greyMean` and `greyMeanCombustion` carry their physics in
        the SUB-DICTIONARIES of the coefficients block, one per specie, and
        v13 discovers them by counting: `greyMean.C:76-87` walks the
        dictionary, keeps whatever is a dict, and never checks that it found
        any. Zero is a legal dictionary, so `aCont` accumulates over an empty
        table and the absorption coefficient stays at the zero it was
        initialised to. The model constructs, solves, writes and does nothing:
        the register's runtime proof measured mean irradiation 28351 with the
        sub-dicts present and 1872 without -- and 1837 is 4*sigma*T^4 at
        300 K, i.e. no absorption at all -- both arms reaching End, neither
        printing a word.

        The writer can now carry any specie whose NAME or chemical FORMULA is
        one of the five it has data for, which is what the default GUI path
        needed. What it cannot do is invent data for `hydrogen` and `helium`,
        and that is why this guard exists as well: the entry's correction is
        an either/or, and resolution alone would have left the one review pack
        in the corpus with neither still generating in silence.

        It stands down when the coefficients come from somewhere else -- a
        named `lookUpTableFileName`, which is where v13 reads them instead, or
        a raw block the user pasted in. `none` is not a table; it is v13's own
        word for "no table" (FF-0048).

        Unlike FF-0042's guard this one does NOT skip a non-mixture region.
        That one skips because a region with no mixture can neither satisfy
        its requirement nor be diagnosed by it. This one can be: no species at
        all is the same guaranteed zero, so it gets its own clause.
        """
        from foamflow.base.material.material import MaterialType
        from foamflow.coredb.region_db import RegionDB
        from foamflow.openfoam.constant import radiation_properties as rp

        if not ModelsDB.isRadiationModelOn(self._db):
            return None
        model = ModelsDB.getAbsorptionParams(self._db).get('model', 'none')
        if model not in ('greyMean', 'greyMeanCombustion'):
            return None

        xpath = (
            ModelsDB.RADIATION_MODELS_XPATH + '/absorptionEmission/greyMean'
        )
        table = (self._db.getValue(xpath + '/lookUpTableFileName')
                 or '').strip().strip('"')
        if table and table != 'none':
            return None
        if (self._db.getValue(xpath + '/rawCoeffs') or '').strip():
            return None

        known = ', '.join(sorted(rp.GREY_MEAN_COMBUSTION_ABSORPTION))
        regions = self._db.getRegions()
        messages = []
        for rname in regions:
            where = (
                f' of region "{rname}"' if rname and len(regions) > 1 else ''
            )
            mid = RegionDB.getMaterial(rname)
            if mid is not None and _region_is_solid(mid): continue  # RX2-012: a solid is opaqueSolid, no absorption
            if mid is None or MaterialDB.getType(mid) != MaterialType.MIXTURE:
                messages.append(
                    QCoreApplication.translate(
                        'CaseGenerator',
                        f'The "{model}" absorption model reads one absorption '
                        f'sub-dictionary per specie, and the material{where} '
                        f'is '
                        f'not a mixture, so there are no species to carry '
                        f'one. '
                        f'OpenFOAM v13 accepts the empty block -- '
                        f'greyMean.C:76-87 '
                        f'counts sub-dictionaries and does not check that it '
                        f'found '
                        f'any -- and the run then completes with absorption '
                        f'identically zero, exits 0 and prints nothing. '
                        f'Assign a '
                        f'mixture on Setup > Materials, or choose the '
                        f'"constant" '
                        f'absorption model on Setup > Models > Radiation.',
                    )
                )
                continue
            carried, missing = [], []
            for sid, name in MaterialDB.getSpecies(mid).items():
                if rp.greyMeanAbsorptionKey(
                        name, MaterialDB.getChemicalFormula(sid)):
                    carried.append(name)
                else:
                    missing.append(name)
            if carried:
                continue
            has = ', '.join(missing) or 'no species'
            messages.append(
                QCoreApplication.translate(
                    'CaseGenerator',
                    f'The "{model}" absorption model has no built-in '
                    f'absorption '
                    f'data for any specie in the mixture{where}: {has}. '
                    f'OpenFOAM v13 would accept the empty coefficients block '
                    f'that '
                    f'produces -- greyMean.C:76-87 counts the '
                    f'sub-dictionaries and '
                    f'does not check that it found any -- and the run would '
                    f'complete with absorption identically zero, exit 0 and '
                    f'print '
                    f'nothing. Built-in data exists for {known}, matched by '
                    f'specie '
                    f'name or by chemical formula. Set the chemical formula '
                    f'of the '
                    f'relevant species on Setup > Materials, or supply the '
                    f'coefficients yourself on Setup > Models > Radiation as '
                    f'a '
                    f'look-up table name or a raw coefficients block.',
                )
            )
        return '\n'.join(messages) if messages else None


def _withPointMotionField(fields, spec, rname, region, time):
    """Add the point-motion velocity field the configured motion solver reads
    (pointMotionU for velocityLaplacian, pointMotionU<c> for
    velocityComponentLaplacian) when the v13 adapter did not emit it.

    Only shockFluid / isothermalFluid / incompressibleFluid emit one
    themselves; every other adapter writes pointDisplacement only, so a
    velocity motion solver aborted on a missing MUST_READ point field. The
    name and class come from the single helper the adapters use, so an adapter
    that already wrote it is never duplicated."""
    from foamflow.openfoam.v13.point_motion_fields import point_motion_field_objects
    fields = list(fields)
    written = set()
    for f in fields:
        # An object with no FoamFile header names no field to deduplicate.
        header = getattr(f, '_header', None)
        if isinstance(header, dict) and header.get('object'):
            written.add(header['object'])
    for obj in point_motion_field_objects(spec, rname, region, time):
        if obj._header['object'] not in written:
            fields.append(obj)
    return fields


def alphaDdtSubCycleError(db=None):
    """FF-0103's refusal, at the one place a loaded project cannot bypass.

    v13 `twoPhaseSolver::alphaSolve` stops a two-phase VoF run at its first
    time step when `ddt(alpha)` resolves to CrankNicolson and the phase-fraction
    sub-cycle count is above one ("Sub-cycling is not supported with the
    CrankNicolson ddt scheme"). FF-0103 refuses that pair on the two authoring
    saves and moved the shipped sub-cycle default from 2 to 1, but a project
    whose file already holds the pair -- every project written while the
    default was 2 and a CrankNicolson override was set, which is how the Phase 7
    carrier test_152_wave (v13 incompressibleVoF/wave) reached the solver --
    passes through neither save. Same shape as FF-0130: withdrawing a choice at
    authoring does not unset a durable leaf, so generation says so.

    The pair is refused, not repaired: clamping the count to 1 would change the
    user's numerics without a word, which FF-0103 rejected by name. The message
    is the authoring routes' own (`NumericalDB.alphaDdtConflict`), so the three
    sites cannot drift. Returns None when there is nothing to say, and when the
    probe itself cannot answer -- a guard that cannot read the case must not
    block a case v13 may well accept.
    """
    from foamflow.coredb.numerical_db import NumericalDB
    try:
        return NumericalDB.alphaDdtConflict(
            CoreDBReader() if db is None else db) or None
    except (LookupError, ValueError, TypeError, AttributeError):
        logger.debug('alpha ddt / sub-cycle probe failed', exc_info=True)
        return None


def steadyDdtError(db=None):
    """A transient ddt default on a steady SIMPLE-only case, refused at
    generation for a project that already holds it (the Scheme Overrides
    dialog refuses it on save). v13 would otherwise stop with "keyword PIMPLE
    is undefined". The message is `NumericalDB.steadyDdtConflict`'s, so the
    two sites cannot drift; None when there is nothing to say or the probe
    cannot answer.
    """
    from foamflow.coredb.numerical_db import NumericalDB
    try:
        return NumericalDB.steadyDdtConflict(
            CoreDBReader() if db is None else db) or None
    except (LookupError, ValueError, TypeError, AttributeError):
        logger.debug('steady ddt probe failed', exc_info=True)
        return None


_TAIL_LINES = 40


async def _startCapturingTail(cm):
    """Start an initialisation utility and keep the last lines it prints.

    `RunSubprocess.wait()` emits every stdout/stderr line as a signal and
    nothing in initialisation was connected to either, so a utility that
    aborted (setFields, potentialFoam) left no trace anywhere the caller could
    report: `initialize()` then raised a RuntimeError with no message, and the
    user, the batch runner and the Phase 7 harness all saw "RuntimeError: "
    and nothing else. The tail is kept on the utility object so the failure
    sentence can quote OpenFOAM's own FATAL ERROR.
    """
    from collections import deque
    tail = deque(maxlen=_TAIL_LINES)
    cm.outputTail = tail
    # stderr alone as well: the usage text a bad option prints goes to
    # stdout and would otherwise interleave with the FATAL ERROR block.
    cm.errorTail = deque(maxlen=_TAIL_LINES)
    try:
        cm.output.connect(tail.append)
        cm.errorOutput.connect(tail.append)
        cm.errorOutput.connect(cm.errorTail.append)
    except (AttributeError, RuntimeError, TypeError):
        logger.debug('could not capture the utility output', exc_info=True)
    await cm.start()


def _initialisationFailure(rname, rc, cm=None) -> str:
    """The sentence `initialize()` raises when a region fails to initialise.

    Names the region, the utility and its exit code, and quotes OpenFOAM's
    FATAL ERROR block (or the last lines printed) when the utility printed
    one. Never empty: a bare RuntimeError is what made the setFields
    `-writeBoundaryFields` abort unreadable at L1.
    """
    where = f"region '{rname}'" if rname else 'the case'
    # The last utility started is the culprit only when it is the one that
    # returned `rc`: a refusal before any start (potentialFoam on a
    # multi-region case) leaves an earlier, successful utility in `cm`.
    if getattr(getattr(cm, '_proc', None), 'returncode', None) != rc:
        cm = None
    program = getattr(cm, '_program', None) or 'the initialisation step'
    msg = f'Initialisation of {where} failed: {program} returned {rc}.'
    if cm is None:
        msg += ' See the log for the reason.'
    def _lines(name):
        got = [str(t).rstrip() for t in (getattr(cm, name, None) or ())]
        return [t for t in got if t.strip()]
    tail = _lines('errorTail')
    if not any('FATAL' in t for t in tail):
        tail = _lines('outputTail')
    if tail:
        fatal = [i for i, t in enumerate(tail) if 'FATAL' in t]
        shown = tail[fatal[0]:fatal[0] + 8] if fatal else tail[-8:]
        msg += chr(10) + chr(10).join(shown)
    return msg


def structuralMaterialError():
    """Refuse a structural (solidDisplacement) case whose region material is
    not a solid.

    `analysisType = structural` selects solidDisplacement CASE-WIDE, and v13
    solidDisplacement solves every region as an elastic solid
    (solidDisplacementThermo reads E, nu and alphav from the region's
    physicalProperties). A gas or liquid material carries only the schema's
    default mechanical leaves, so the case was generated anyway: carrier
    test_60's air region wrote E 2.1e11 and nu 0.3 beside rho 1.225 -- a
    steel-stiff body with the density of air, a material that exists on no
    page of the GUI. The only
    report was the pre-launch lint (SolidDisplacementAdapter.validate), which
    runs after the files are written. Like structuralTimeSchemeError, this is
    a module-level function so a test drives the guard itself; it answers None
    for anything that is not a structural case.
    """
    from foamflow.openfoam.solver import is_structural_solid
    try:
        if not is_structural_solid():
            return None
        db = CoreDBReader()
        offenders = []
        for rname in db.getRegions():
            reg = db.getRegionProperties(rname)
            if reg.isSolid():
                continue
            try:
                mname = MaterialDB.getName(reg.mid)
            except (LookupError, ValueError, TypeError, AttributeError):
                mname = str(reg.mid)
            offenders.append((rname, mname))
    except (LookupError, ValueError, TypeError, AttributeError):
        logger.debug('structural material probe failed', exc_info=True)
        return None
    if not offenders:
        return None
    lines = [
        QCoreApplication.translate(
            'CaseGenerator',
            f'Region "{rname or "(default)"}" uses material "{mname}", which is '
            f'not a solid.')
        for rname, mname in offenders]
    lines.append(QCoreApplication.translate(
        'CaseGenerator',
        'The analysis type is set to structural, which solves every region '
        'as an elastic solid (solidDisplacement) and needs a solid material '
        'with Young\'s modulus and Poisson\'s ratio. Assign a solid material to '
        'the region on the Materials page, or switch the analysis type back to '
        'thermal.'))
    return '\n'.join(lines)


# BoundaryType values whose energy-on T patch fixes no temperature level: the
# constraint and coupled-to-itself types, and the outflow forms T.py writes as
# zeroGradient. Anything else (fixedValue inlets, inletOutlet, region
# interfaces, ...) is treated as anchoring, so the refusal below can only err
# toward letting a case through.
_T_NEUMANN_BOUNDARY_TYPES = frozenset(t.value for t in (
    BoundaryType.EMPTY, BoundaryType.SYMMETRY, BoundaryType.WEDGE,
    BoundaryType.CYCLIC,
    BoundaryType.NON_CONFORMAL_CYCLIC, BoundaryType.POROUS_JUMP,
    BoundaryType.FAN, BoundaryType.FLOW_RATE_OUTLET, BoundaryType.EXHAUST_FAN,
    BoundaryType.OUTFLOW, BoundaryType.SUPERSONIC_OUTFLOW))


def _regionAnchorsTemperature(db, rname):
    """True when at least one boundary of `rname` writes a T patch that fixes
    the temperature level (Dirichlet or Robin), mirroring T.build0's
    energy-on branch: an adiabatic wall is zeroGradient and a constant heat
    flux wall is externalTemperature with `q` only (a pure Neumann flux); every
    other wall mode (constant temperature, temperature distribution,
    convection, Smoluchowski jump, external coupling)
    holds a level. A patch whose T is a Custom dictionary is counted as
    anchoring, because its type is not known here."""
    from foamflow.coredb.boundary_db import WallHeatTransferMode
    from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition
    neumann_walls = (WallHeatTransferMode.ADIABATIC.value,
                     WallHeatTransferMode.CONSTANT_HEAT_FLUX.value)
    try:
        custom = BoundaryCondition._get_custom_bc_store()
    except Exception as exc:  # no custom store: nothing is Custom
        writer_fault('case_generator._regionAnchorsTemperature', exc); logger.debug('custom BC store unavailable', exc_info=True)
        custom = None
    for bcid, _bname, bctype in db.getBoundaryConditions(rname):
        if custom is not None:
            try:
                text = custom.effective_field_bcs(bcid).get('T')
            except Exception as exc:
                writer_fault('case_generator._regionAnchorsTemperature', exc); logger.debug('custom BC lookup failed', exc_info=True)
                text = None
            if text and text.strip():
                return True
        if bctype == BoundaryType.WALL.value:
            xpath = BoundaryDB.getXPath(bcid)
            # PF-23: an atmospheric wall has the heat transfer of any wall (v13 fluid/stackPlume/0/T: wall
            # zeroGradient), so it anchors the temperature only by its heat transfer mode, like the others.
            #
            #
            #
            if db.getValue(xpath + '/wall/heatTransfer/type') not in neumann_walls:
                return True
        elif bctype not in _T_NEUMANN_BOUNDARY_TYPES:
            return True
    return False


def structuralThermalAnchorError():
    """Refuse a steady structural case with thermal stress and energy on in
    which some region has no boundary that fixes the temperature level.

    v13 solidDisplacement solves the solid energy equation on `e` whenever
    thermalStress is on (solid::thermophysicalPredictor). With a steadyState
    ddt that equation is a pure laplacian; when every T patch is zeroGradient
    or a fixed heat flux it has no level and the matrix is singular. On
    carrier test_60 (hotRadiationRoom, all walls adiabatic) e diverged to
    6.5e50 within two steps and limitTemperature clipped T every step, while
    the run still reported success. A transient case is not refused: the
    ddt(rho, e) term gives the matrix a diagonal. Like structuralMaterialError,
    a module-level function, so a test drives the guard itself; it answers
    None for anything that is not that exact combination.
    """
    from foamflow.openfoam.solver import is_structural_solid
    from foamflow.coredb.structural_db import StructuralDB
    try:
        if not is_structural_solid():
            return None
        if not StructuralDB.isThermalStressEnabled():
            return None
        if not ModelsDB.isEnergyModelOn():
            return None
        if GeneralDB.isTimeTransient():
            return None
        db = CoreDBReader()
        unanchored = [rname for rname in db.getRegions()
                      if not _regionAnchorsTemperature(db, rname)]
    except (LookupError, ValueError, TypeError, AttributeError):
        logger.debug('structural thermal-anchor probe failed', exc_info=True)
        return None
    if not unanchored:
        return None
    lines = [
        QCoreApplication.translate(
            'CaseGenerator',
            f'Region "{rname or "(default)"}" has no boundary that fixes the '
            f'temperature: every wall is adiabatic or a fixed heat flux.')
        for rname in unanchored]
    lines.append(QCoreApplication.translate(
        'CaseGenerator',
        'A steady structural analysis with thermal stress solves the solid '
        'energy equation with no time derivative, so with no fixed-temperature '
        'boundary the temperature level is undetermined and the solution '
        'diverges. Set a constant temperature or a convection condition on at '
        'least one wall, make the analysis transient, or turn thermal stress '
        'off.'))
    return '\n'.join(lines)


from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile  # noqa: E402


# b118. A dense-particle solver (incompressibleDenseParticleFluid /
# denseParticleFluid) builds its clouds from parcelCloudList::cloudNames: it
# reads constant/clouds (a wordList) when present, otherwise
# constant/cloudProperties as the one cloud named `cloud`, and otherwise stops
# with FatalError "Cloud properties were not found in either ...". The dense
# path has no clouds fvModel (FvModelsConstant skips it), so with two or more
# legacy clouds -- one constant/<name>Properties each, no cloudProperties --
# nothing named the clouds and v13 could not construct any of them. Defined at
# the end of the module so no cited line above moves.
class DenseCloudList(DictionaryFile):
    """constant[/<region>]/clouds: the wordList parcelCloudList reads."""

    def __init__(self, rname: str, names):
        super().__init__(FileSystem.caseRoot(), self.constantLocation(rname), 'clouds')
        self._header['class'] = 'wordList'
        self._names = [str(n) for n in names]

    def build(self):
        if self._data is None:
            self._data = {'clouds': list(self._names)}
        return self

    def _write(self, processorNo=None):
        path = self.fullPath(processorNo)
        path.parent.mkdir(parents=True, exist_ok=True)
        header = '\n'.join(f'    {k:<12}{v};' if k != 'location' else f'    {k:<12}"{v}";'
                           for k, v in self._header.items())
        body = '\n'.join(f'    {n}' for n in self._names)
        path.write_text(f'FoamFile\n{{\n{header}\n}}\n\n{len(self._names)}\n(\n{body}\n)\n',
                        encoding='utf-8')


def _legacy_multi_cloud_files(rname, clouds):
    """One constant/<name>Properties per legacy cloud, plus constant/clouds
    when the case runs a dense-particle solver (see DenseCloudList)."""
    files = [CloudProperties(rname, cloud=c) for c in clouds]
    try:
        dense = DPMModelManager.particleType() == DPMParticleType.DENSE
    except (LookupError, AttributeError, ValueError, TypeError):
        dense = False
    if dense:
        files.append(DenseCloudList(rname, [c.name for c in clouds]))
    return files


def _effectiveDdtDefault(db) -> str:
    """The ddt default fvSchemes will write, a Scheme Overrides row included.

    FF-0162 follow-up: the structural LTS refusal read the time combo alone, so
    a `ddt / default / localEuler` override row reached v13, which stops with
    "solid solver does not support LTS" (test_21_plateHole). One helper decides
    the word for the writer and for this refusal.
    """
    from foamflow.openfoam.system.writers.fv_solution_writers import _effective_ddt_default
    return _effective_ddt_default(db)


def filmTimeSchemeError():
    """A standalone isothermalFilm case cannot carry a localEuler ddt (FF-0164).

    v13's isothermalFilm module creates no rDeltaT for its region, so
    "request for volScalarField rDeltaT from objectRegistry region0 failed".
    The case has no other region to take the selection, so it is refused. The
    coupled film keeps declining per region (FvSchemes._generateFilmSchemes).
    """
    from foamflow.openfoam.solver import findSolver
    try:
        if findSolver().physics_family != 'isothermal_film_standalone':
            return None
        if _effectiveDdtDefault(CoreDBReader()) != 'localEuler':
            return None
    except (LookupError, ValueError, TypeError, AttributeError):
        logger.debug('film time-scheme probe failed', exc_info=True)
        return None
    return QCoreApplication.translate(
        'CaseGenerator',
        'The ddt default is "Local Euler (LTS)" (time scheme or a Scheme Overrides ddt row), which a standalone '
        '(isothermalFilm) case cannot run: the film module creates no rDeltaT field '
        'for local time stepping. Choose First or Second Order Implicit and no localEuler ddt '
        'override on the Numerical Conditions page.')


def solidificationMeltingError(db):
    from foamflow.openfoam.constant.solidification_emit import solidificationMeltingError as _err
    sentence = _err(db)
    return QCoreApplication.translate('CaseGenerator', sentence) if sentence else ''


def impurePhaseChangeError(db):
    """heatTransferLimitedPhaseChange on a pair with a multicomponent phase.

    Refused in _validate so a loaded project that holds one is told why
    instead of meeting v13's phaseChange::setSpecies fatal; see
    phase_properties_euler.impurePhaseChangeError.
    """
    from foamflow.openfoam.constant.phase_properties_euler import (
        impurePhaseChangeError as _err)
    try:
        sentence = _err(db)
    except (LookupError, ValueError, TypeError, AttributeError):
        return ''
    return QCoreApplication.translate('CaseGenerator', sentence) if sentence else ''



# -- A coupled film region's fvModels (P6-B) ------------------------------------
# The film adapter (coupled family) writes constant/<film>/fvModels through
# FvModelsFilm; the region loop then appends FvModelsConstant for the same path,
# which is written later and, being empty for a film region, unlinked the file
# (DictionaryFile._write). One writer per path: FvModelsConstant's entries, then
# the film interactions on top, so a film interaction enabled in FilmDialog is
# generated and nothing FvModelsConstant authors is lost.

def _regionFvModels(rname: str, files: list):
    film = next((f for f in files if type(f).__name__ == 'FvModelsFilm'
                 and getattr(f, '_rname', None) == rname), None)
    if film is None:
        return FvModelsConstant(rname)
    files.remove(film)
    return _FilmRegionFvModels(rname, film)


class _FilmRegionFvModels(FvModelsConstant):
    def __init__(self, rname: str, film):
        super().__init__(rname)
        self._film = film

    def build(self):
        if self._data is not None:
            return self
        super().build()
        data = dict(self._data or {})
        data.update(self._film.build()._data or {})
        self._data = data
        return self


# -- W4 SETUP rules at generation (P-SET-1, P-SET-2) ---------------------------
# API_CONTRACTS 12.1: the setup rules (R5 positive absolute temperature, P1 zero
# polynomial, dynamic-mesh enabled) and the Free Stream offer are shared with
# case generation. They lived only in dialogs, so a case stored by another
# path (the API, an import, a hand edit, a model change after the dialog saved)
# was written as given: a 0 K temperature table, an all-zero density
# polynomial, a disabled dynamic-mesh region whose settings were silently
# dropped, a Free Stream patch in a case that does not offer it. Refuse them
# here, with a typed error (setup_api.rules.SetupRuleRefusal, a RuntimeError,
# so every caller that shows a generation failure shows it), before any file
# is written. End-of-file override so no cited line moves (FF-H712).
_gatherFilesBeforeSetupRules = CaseGenerator._gatherFiles


def _gatherFilesRefusingSetupRules(self):
    from foamflow.services.setup_api.rules import SetupRuleRefusal, generation_refusals
    refusals = generation_refusals()
    if refusals:
        raise SetupRuleRefusal(refusals)
    return _gatherFilesBeforeSetupRules(self)


CaseGenerator._gatherFiles = _gatherFilesRefusingSetupRules


def _pruneUnwrittenPRef(files, regions):
    """WB-028: remove a constant/pRef this generation did not write.

    pRef is written only while reference_pressure_required(); when that turns
    False (e.g. Operating Pressure set to 0 on a compressible case without
    gravity) the file from an earlier generation stayed live and the solver
    kept its stale value. Absent is the intended 0: v13 buoyancy.C:65-71
    reads pRef READ_IF_PRESENT with default dimensionedScalar(dimPressure, 0).
    pRef is a GUI-generated dict, never a user asset (same rule as FF-0100).
    """
    written = set()
    for f in files:
        p = getattr(f, 'fullPath', None)
        if callable(p):
            try:
                p = p()
            except Exception:
                p = None
        if p:
            written.add(str(p))
    for rname in regions:
        target = FileSystem.constantPath(rname) / 'pRef'
        if target.is_file() and str(target) not in written:
            try:
                target.unlink()
                logger.info('WB-028: removed stale %s', target)
            except OSError:
                logger.exception('could not remove stale %s', target); raise  # P1-01: a failed prune rolls the generation back


def _pruneUnwrittenEnergyFiles(files, regions):
    """FA-A28-1: with Energy off, remove the 0/T and constant/thermophysicalTransport an
    earlier generation (Energy on) left and this generation did not write.

    GUI-generated dicts, never user assets (same rule as WB-028 pRef). A writer that still
    owns one of them (solid regions, a family that needs T) is in `files` and is kept.
    """
    from foamflow.coredb.models_db import ModelsDB
    if ModelsDB.isEnergyModelOn():
        return
    written = set()
    for f in files:
        p = getattr(f, 'fullPath', None)
        if callable(p):
            try:
                p = p()
            except Exception:
                p = None
        if p:
            written.add(str(p))
    for rname in regions:
        for target in (FileSystem.boundaryConditionsPath(rname) / 'T',
                       FileSystem.constantPath(rname) / 'thermophysicalTransport'):
            if target.is_file() and str(target) not in written:
                try:
                    target.unlink()
                    logger.info('FA-A28-1: removed stale %s', target)
                except OSError:
                    logger.exception('could not remove stale %s', target); raise


def _pruneCaseRootFilesUnreadWithRegions(files, regions):
    """FA-RW2-10: on a multi-region case, remove the case-root constant/g and system/fvSchemes.

    v13 buoyancy.C:36-45 reads constant/<region>/g, and fvMesh.C:1796-1798 builds fvSchemes per
    region mesh from system/<region>/ (fvSchemes.C:304-314); foamMultiRun builds no case-root mesh.
    The root fvSchemes is the case-template copy and the root g a single-region leftover; neither
    is read. The root fvSolution stays (the outer PIMPLE loop of foamMultiRun reads it).
    """
    if len(regions) <= 1:
        return
    written = set()
    for f in files:
        p = getattr(f, 'fullPath', None)
        if callable(p):
            try:
                p = p()
            except Exception:
                p = None
        if p:
            written.add(str(p))
    for target in (FileSystem.constantPath() / 'g', FileSystem.systemPath() / 'fvSchemes'):
        if target.is_file() and str(target) not in written:
            try:
                target.unlink()
                logger.info('FA-RW2-10: removed unread case-root %s', target)
            except OSError:
                logger.exception('could not remove %s', target); raise  # P1-01: a failed prune rolls the generation back


def _pruneUnwrittenTurbulenceFields(files):
    """LWB-101 / WB-281: remove a 0/ turbulence field this generation did not write.

    Case generation targets an existing case directory. A writer that has nothing
    to write for the selected model (Epsilon under kOmegaSST, Omega under
    k-epsilon, nuTilda outside Spalart-Allmaras) used to leave the file of an
    earlier generation live. v13 kOmegaSST reads only k/omega/nut and k-epsilon
    only k/epsilon/nut, so the leftover is inert but wrong. The files are
    GUI-generated; a result-time field the writer preserved is never touched.
    """
    for f in files:
        if not isinstance(f, (K, Epsilon, Omega, NuTilda, GammaInt, ReThetat, Flm, Fmm)):
            continue
        if getattr(f, '_data', None) or getattr(f, '_preserveExisting', False):
            continue
        try:
            header = f._header
            if str(header.get('location')) != '0' and not str(header.get('location', '')).startswith('0/'):
                continue
            target = FileSystem.caseRoot() / header['location'] / header['object']
            if target.is_file():
                target.unlink()
                logger.info('LWB-101: removed stale %s', target)
        except OSError:  # P1-01: a failed prune rolls the generation back
            logger.exception('could not remove stale turbulence field of %r', f)
            raise
        except Exception as exc:
            writer_fault('case_generator._pruneUnwrittenTurbulenceFields', exc, dropped=True); logger.exception('could not remove stale turbulence field of %r', f)


# v70 (material library integration, 06_INTEGRATION_PLAN.md section 6 items 1, 2, 7).
# A material written from (p, T) tables -- Table specifications or the
# tabulated switch -- is refused by CaseGenerator._validate, before any writer
# runs, when v13 would refuse it or stop on it: a partial Table set
# (forTabulated.H builds the three together), a missing or invalid table, or a
# case state already set (operating + initial pressure, initial / inflow /
# fixed-wall temperature) at or beyond a table's upper bound (UniformTable2.C
# checkRange). The writer refuses the same states (tabulated_thermo); this is
# the validator half, with every sentence at once.
def _tabulatedMaterialErrors() -> str:
    from foamflow.openfoam.constant.tabulated_thermo import caseProblems
    try:
        problems = caseProblems()
    except Exception:  # noqa: BLE001 -- the writer still refuses; do not block on a reader fault
        logger.debug('tabulated material check could not run', exc_info=True)
        return ''
    return '\n'.join(problems)


def _solidification_alpha_files(db):
    from foamflow.openfoam.constant.solidification_emit import alpha_files
    return alpha_files(db)


def _missingAttachmentErrors():
    """AJ AT P1-03: the message naming every external data file that cannot be
    written, or None.  The chemistry adapters build their RawDataFile objects
    themselves, so without this check a missing file was found at write time,
    after earlier files of the case had been written."""
    from foamflow.openfoam.constant.external_attachments import AttachmentTargetOutsideCaseError, MissingAttachmentError, check_attachments  # noqa: E501 (RV-X4-4)
    try:
        check_attachments()
    except (MissingAttachmentError, AttachmentTargetOutsideCaseError) as e:
        return str(e)
    return None


def _hasDefaultScalarValues(rname) -> bool:
    """True when setFieldsDict carries domain-wide scalar defaultValues (FA-RW2-1).

    The same filter as SetFieldsDict.build: '@'-suffixed keys are internal-only
    overrides, not setFields targets. OpenFOAM 13 setFields.C:178 /
    setVolFields.C:238-270 apply defaultValues only when setFields is run.
    """
    from foamflow.coredb.initialization_db import InitializationDB
    return any('@' not in k for k in InitializationDB.getScalarFields(rname, None))


# T8-S1 (SP-011). A region whose material is a mixture while species transport
# is off is refused before any writer runs, with the reason and the remedy
# (coredb/region_solver_rule.species_off_mixture_refusals). End-of-file
# override so no cited line moves (FF-H712).
_validateBeforeRegionRule = CaseGenerator._validate


def _validateWithRegionRule(self, solver):
    from foamflow.openfoam.backend import get_backend, OpenFoamBackend
    if get_backend() == OpenFoamBackend.OPENFOAM_V13:
        from foamflow.coredb.region_solver_rule import species_off_mixture_refusals
        refusals = species_off_mixture_refusals()
        if refusals:  # T8-M: the other refusals of the same state follow (t9 savetime: each rule's text)
            return '\n'.join(refusals + [r for r in [_validateRestOrNone(self, solver)] if r])
    return _validateBeforeRegionRule(self, solver)


_validateWithRegionRule.__wrapped__ = _validateBeforeRegionRule
CaseGenerator._validate = _validateWithRegionRule


# SP-012: two refusals reached the user as Python exceptions instead of as
# generation refusals. (1) An all-zero initial species composition raised
# ValueError inside Region() (coredb_reader.py, FA-A40-5); v13 stops on it at
# multicomponentThermo construction (multicomponentThermo.C:60), so the refusal
# stays, but it is now returned like every _validate sentence, with its reason
# and its fix. (2) findSolver() raised SolverNotFound with the capability
# registry's conflict (e.g. premixed combustion on an incompressible or
# energy-off case) before _validate ran; the conflict text is now returned the
# same way. End-of-file override so no cited line moves (FF-H712).
def preSolverRefusals(db=None) -> str:
    from foamflow.coredb.initialization_db import InitializationDB
    from foamflow.coredb.region_db import RegionDB
    from foamflow.base.material.material import MaterialType
    from foamflow.openfoam.solver import SolverNotFound
    db = db if db is not None else CoreDBReader()
    errors = []
    for rname in db.getRegions():
        try:
            mid = RegionDB.getMaterial(rname)
            if not mid or MaterialDB.getType(mid) != MaterialType.MIXTURE:
                continue
            composition = MaterialDB.getMaterialComposition(
                InitializationDB.getXPath(rname) + '/initialValues/species', mid)
        except (LookupError, ValueError, TypeError):
            continue
        if composition and not sum(v for _, v in composition):
            shown = rname or '(single region)'
            errors.append(QCoreApplication.translate(
                'CaseGenerator',
                "Region '{0}' has an initial species composition that sums to 0. "
                "OpenFOAM v13 cannot construct the mixture from all-zero mass "
                "fractions. Set the initial mass fractions of the mixture so they "
                "sum to 1 (Setup > Initialization > species).").format(shown))
    try:
        findSolver()
    except SolverNotFound as e:
        message = str(e)
        if message.startswith('Premixed combustion requires compressible flow'):
            # XiFluid is psi-based with an energy equation (psiuMulticomponentThermo).
            message += (' Set General > Flow Type to Compressible and turn Energy on '
                        '(Setup > Models > Energy), or choose another combustion model '
                        'on Setup > Models > Species & Combustion.')
        errors.append(message)
    return '\n'.join(errors)


_gatherFilesBeforePreSolverRefusals = CaseGenerator._gatherFiles


def _gatherFilesRefusingPreSolver(self):
    if errors := preSolverRefusals(self._db):
        return errors
    return _gatherFilesBeforePreSolverRefusals(self)


CaseGenerator._gatherFiles = _gatherFilesRefusingPreSolver


# SP-012 (general): every refusal OpenFOAM v13 forces on a case reaches the
# user as a refusal with its reason and fix, never as a logged Python
# exception. The writers state their refusals by raising ValueError or
# RuntimeError with the v13 reason (fsd needs LES, wideBand needs its band
# dictionary, mixtureFraction soot needs a single-step model, a thermophysical
# transport model not registered for the regime, a fan curve not entered, an
# ABL inlet under a k-omega model, ...), and findSolver() raises SolverNotFound.
# These are typed here as GenerationRefusal (a RuntimeError, so every existing
# caller still sees a failure), which CanonicalConfigService logs without a
# traceback and returns as the generation's errors. Gather-time refusals are
# returned as text like every _validate sentence; write-time ones are raised
# after the staged set is rolled back (P1-01), so no partial case remains. A
# CHEMKIN import that cannot be converted is refused before any file is
# written. End-of-file overrides so no cited line moves (FF-H712).
class GenerationRefusal(RuntimeError):
    """A case OpenFOAM v13 cannot run, refused with its reason and fix."""


def _refusalTypes():
    from foamflow.openfoam.solver import SolverNotFound
    return (ValueError, RuntimeError, SolverNotFound)


def isGenerationRefusal(exc) -> bool:
    """True for a refusal (shown as its text), False for a fault (logged with
    its traceback). SetupRuleRefusal is a RuntimeError, so it is a refusal."""
    return isinstance(exc, _refusalTypes())


def chemkinRefusal(params=None) -> str:
    """The CHEMKIN import that convert-on-generate cannot run, or ''."""
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
    from foamflow.openfoam.chemkin_workflow import validate_chemkin_params
    try:
        params = params if params is not None else SpeciesCombustionModelDB.getChemkinParams()
    except (LookupError, ValueError, TypeError, AttributeError):
        return ''
    if not params.get('convertOnGenerate', False) or not (params.get('chemFile') or params.get('thermoFile')):
        return ''
    issues = validate_chemkin_params(params)
    if not issues:
        return ''
    return QCoreApplication.translate(
        'CaseGenerator',
        'CHEMKIN import: {0}. chemkinToFoam cannot convert the mechanism without them. Attach the '
        'files again (Setup > Models > Species & Combustion > CHEMKIN import), or turn off '
        'Convert on case generation.').format('; '.join(issues))


_gatherFilesBeforeRefusalTyping = CaseGenerator._gatherFiles


def _gatherFilesTypingRefusals(self):
    from foamflow.services.setup_api.rules import SetupRuleRefusal
    if errors := chemkinRefusal():
        return errors
    try:
        return _gatherFilesBeforeRefusalTyping(self)
    except SetupRuleRefusal:
        raise   # already typed; callers catch it by name
    except _refusalTypes() as e:
        return str(e)


CaseGenerator._gatherFiles = _gatherFilesTypingRefusals

_generateFilesBeforeRefusalTyping = CaseGenerator._generateFiles


def _generateFilesTypingRefusals(self):
    try:
        return _generateFilesBeforeRefusalTyping(self)
    except GenerationRefusal:
        raise
    except _refusalTypes() as e:
        raise GenerationRefusal(str(e)) from e


CaseGenerator._generateFiles = _generateFilesTypingRefusals


class GenerationRefused(GenerationRefusal):  # T8-M: S5 type kept beside S3 GenerationRefusal; a subclass so both contracts hold
    """T8-S5 P-RF1: a setup rule refused the case before any file was written (_gatherFiles returned the
    reason). Still a RuntimeError for every caller that catches one; CanonicalConfigService returns it as
    a refusal with its message instead of logging it as an exception. Appended so no cited line moves."""


# T8-S7 (2026-11-23), at the tail so no cited line moves (FF-H712).
#
# A5-2: every motion solver that derives from displacementMotionSolver (displacementLaplacian, the
# rigidBodyMotion mover, ...) reads 0/pointDisplacement MUST_READ (displacementMotionSolver.C:47-54).
# Most adapters list PointDisplacement in field_objects; multiphaseEuler, film and solidDisplacement
# did not, so a multiphaseEuler case with mesh motion stopped with 'cannot find file
# "0/pointDisplacement"'. One rule for every adapter: when the region has a motion and the adapter
# emitted no pointDisplacement, it is added here. PointDisplacement.build0 writes nothing for a motion
# that reads no displacement field (none, moving cell zone), exactly as in the adapters that list it.
_withPointMotionField_no_displacement = _withPointMotionField


def _withPointMotionField(fields, spec, rname, region, time):     # noqa: F811
    fields = _withPointMotionField_no_displacement(fields, spec, rname, region, time)
    if any(isinstance(getattr(f, '_header', None), dict) and f._header.get('object') == 'pointDisplacement'
           for f in fields):
        return fields
    from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
    if not DynamicMeshService().hasMotionForRegion(rname):
        return fields
    from foamflow.openfoam.boundary_conditions.pointDisplacement import PointDisplacement
    return fields + [PointDisplacement(region, time, None)]


_withPointMotionField.__wrapped__ = _withPointMotionField_no_displacement

# A5-1 / RX1-005 / RX1-006 backstop: a rigid body dynamics body whose stored deformation range
# OpenFOAM 13 cannot run (innerDistance / outerDistance required, rigidBodyMeshMotion.C:120-121;
# outerDistance - innerDistance divides at :263) or that has no joint (rigidBodyModel.C:201), and a
# multi-valve engine missing a value movingObject.C reads with no default (axis :273, motion :274,
# patches :275; an empty patch set is fatal at :325-328), refuse the generation with the rule's
# sentence (rbd_rules.stored_body_refusals, engine_rules.stored_engine_refusals); the dialogs and
# the operations refuse them first.
_CaseGenerator_validate_no_range = CaseGenerator._validate


def _CaseGenerator_validate(self, solver):
    if errors := _CaseGenerator_validate_no_range(self, solver):
        return errors
    from foamflow.commands.dynamic_mesh.engine_rules import stored_engine_refusals
    from foamflow.commands.dynamic_mesh.rbd_rules import stored_body_refusals
    from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
    dm = DynamicMeshService().getDynamicMesh()
    lines = [f'Rigid body "{name}": {sentence}' for name, sentence in stored_body_refusals(dm)]
    return '\n'.join(lines + stored_engine_refusals(dm))


_CaseGenerator_validate.__wrapped__ = _CaseGenerator_validate_no_range
CaseGenerator._validate = _CaseGenerator_validate


def _region_is_solid(mid) -> bool:
    """RX2-012: a solid region's radiationProperties is opaqueSolid
    (foamflow/openfoam/constant/radiation_properties.py, multiRegion CHT branch);
    v13 opaqueSolid reads no absorptionEmissionModel, so the greyMean per-specie
    check of a fluid region does not apply to it."""
    from foamflow.base.material.material import Phase
    try:
        return MaterialDB.getPhase(mid) == Phase.SOLID
    except (LookupError, ValueError, TypeError, AttributeError):
        return False


# RX1-002 (T8-S9): generation's backstop for the wall operation's save-time
# refusal (commands/boundary/adsorption.py): an adsorbing wall with nothing to
# adsorb divides 0/0 in v13 (specieTransferMassFractionFvPatchScalarField.C:217).
# The decision is openfoam.boundary_conditions.adsorption.absent_refusal.
def _adsorptionAbsentError(db, xpath) -> str:
    from foamflow.openfoam.boundary_conditions import adsorption
    if not adsorption.is_on(db, xpath):
        return ''
    return adsorption.absent_refusal(db, xpath) or ''


# T8-M (merge of S1 and T9 savetime): the SP-011 refusal returned alone, so a state that also breaks another
# rule (say a reacting cloud with species off, U-LAGRANGIAN-CARRIER) showed only the SP-011 sentence and the
# save-time rule's text never appeared at Generate. The rest of _validate now follows it. The rest was
# written for states SP-011 lets through; if it cannot read this one, the SP-011 refusal stands alone.
def _validateRestOrNone(self, solver):
    try:
        return _validateBeforeRegionRule(self, solver)
    except Exception:  # noqa: BLE001 -- SP-011 has already refused; only its sentence is then shown
        logger.debug('validate after the SP-011 refusal failed', exc_info=True)
        return None


# T8-M3 F-1 (2026-11-24), at the tail (FF-H712): Generate refuses rigid body dynamics or six-DoF
# motion in a named region of a multi-region case (rbd_rules.multi_region_rigid_refusal; v13
# rigidBodyMeshMotion.C:339-350, sixDoFRigidBodyMotionSolver.C:216-228, regionFunctionObject.C:55);
# the operations and the page Save refuse it first.
_CaseGenerator_validate_single_region = CaseGenerator._validate


def _CaseGenerator_validate_multi_region(self, solver):
    if errors := _CaseGenerator_validate_single_region(self, solver):
        return errors
    from foamflow.commands.dynamic_mesh.rbd_rules import stored_multi_region_refusals
    from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
    dm = DynamicMeshService().getDynamicMesh()
    return '\n'.join(f'Region "{region}": {sentence}' if region else sentence
                     for region, sentence in stored_multi_region_refusals(dm))


_CaseGenerator_validate_multi_region.__wrapped__ = _CaseGenerator_validate_single_region
CaseGenerator._validate = _CaseGenerator_validate_multi_region


# T8-M4 items 1 and 2 (2026-11-24), at the tail (FF-H712): Generate refuses rigid body motion with the
# multiphaseEuler module (rbd_rules.multiphase_rigid_refusal; v13 forcesBase.C:180-189, 658-672) and a
# refiner paired with a mover or motion solver without topoChange (topology_rules.mover_refiner_refusal;
# v13 fvMesh.C:1417-1420); the operations and the page Save refuse them first.
_CaseGenerator_validate_before_m4 = CaseGenerator._validate


def _CaseGenerator_validate_m4(self, solver):
    if errors := _CaseGenerator_validate_before_m4(self, solver):
        return errors
    from foamflow.commands.dynamic_mesh.rbd_rules import stored_combination_refusals
    from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
    dm = DynamicMeshService().getDynamicMesh()
    if errors := '\n'.join(f'Region "{region}": {sentence}' if region else sentence
                           for region, sentence in stored_combination_refusals(dm)):
        return errors
    # Q8 (owner decision 2026-12-02): the advanced fvModels v13 can never run with the region's solver,
    # refused by the cell-zone save's own decider (commands/cell_zones/condition.fv_model_refusals); the
    # writer (constant/fv_models_constant.py) emits what is stored and keeps no copy of the rule.
    from foamflow.coredb import coredb
    from foamflow.commands.cell_zones.condition import stored_fv_model_refusals
    return '\n'.join(stored_fv_model_refusals(coredb.CoreDB()))


_CaseGenerator_validate_m4.__wrapped__ = _CaseGenerator_validate_before_m4
CaseGenerator._validate = _CaseGenerator_validate_m4


# ---- MRMP / FF-0841 ------------------------------------------------------------------------------------
def _mrmpRegionDB():
    """RegionDB, for the per-region multiphase questions above (imported late: the module imports it lazily)."""
    from foamflow.coredb.region_db import RegionDB
    return RegionDB


def _mrmpWavesOn(db, xpath) -> bool:
    return db.exists(xpath) and db.getAttribute(xpath, 'disabled') != 'true'


# ---- FF-0769: structural solid regions of a multi-region case ------------------------------------------------
# The case-wide structural guards above answer None in a multi-region case (the case command is foamMultiRun, so
# is_structural_solid() is False there). The same v13 limits hold per structural region (a solid region whose
# regionSolvers module is solidDisplacement, region_solver_rule.region_solver_module):
#   * the solid constructor stops on a localEuler ddt (solid.C:87-93), and solidDisplacement derives from solid;
#   * solidDisplacementThermo is built on constSolidThermo, whose Kappa() is NotImplemented
#     (constSolidThermo.C:372-376): anisotropic conduction is refused (region_solver_rule.structural_region_refusals);
#   * steady + thermal stress on + no temperature level in the region: the singular-matrix guard of
#     structuralThermalAnchorError, per region (a coupled interface counts as an anchor, _regionAnchorsTemperature).
# A structural region always holds a solid material (StructuralDB.isStructuralRegion needs the solid role), so
# structuralMaterialError has nothing to add. Appended so no register-cited line moves.
def _structuralRegions():
    from foamflow.coredb.structural_db import StructuralDB
    from foamflow.coredb.region_solver_rule import is_structural_region  # AB1.FXQ: the one answer (T9 C2)
    try:
        db = CoreDBReader()
        if len(db.getRegions()) < 2:
            return []
        return [r for r in StructuralDB.structuralRegions(db) if is_structural_region(r, db)]
    except (LookupError, ValueError, TypeError, AttributeError):
        logger.debug('structural region probe failed', exc_info=True)
        return []


_structuralTimeSchemeErrorCase = structuralTimeSchemeError


def structuralTimeSchemeError():  # noqa: F811 - FF-0769: per structural region
    if (err := _structuralTimeSchemeErrorCase()):
        return err
    regions = _structuralRegions()
    if not regions:
        return None
    try:
        from foamflow.coredb.numerical_db import NumericalDB  # the combo never reaches the region: a row does
        if not any(o['family'] == 'ddt' and str(o['scheme'] or '').split()[:1] == ['localEuler']
                   for o in NumericalDB.iterSchemeOverrides(CoreDBReader())):
            return None
    except (LookupError, ValueError, TypeError, AttributeError):
        logger.debug('structural region time-scheme probe failed', exc_info=True)
        return None
    names = ', '.join(f'"{r}"' for r in regions)
    return QCoreApplication.translate(
        'CaseGenerator',
        f'A Scheme Overrides ddt row selects "Local Euler (LTS)", which is written into every region, and the '
        f'structural region {names} cannot run it: solidDisplacement derives from the solid module, whose '
        f'constructor stops on local time stepping (solid.C:87-93). Remove the localEuler ddt row on the Numerical '
        f'Conditions page, or make the region a plain solid.')


structuralTimeSchemeError.__wrapped__ = _structuralTimeSchemeErrorCase

_structuralMaterialErrorCase = structuralMaterialError


def structuralMaterialError():  # noqa: F811 - FF-0769: plus the structural region refusals (anisotropic)
    if (err := _structuralMaterialErrorCase()):
        return err
    if (err := structuralHydrostaticError()):
        return err
    if not _structuralRegions():
        return None
    from foamflow.coredb.region_solver_rule import structural_region_refusals
    try:
        refusals = structural_region_refusals(CoreDBReader())
    except (LookupError, ValueError, TypeError, AttributeError):
        logger.debug('structural region refusal probe failed', exc_info=True)
        return None
    return '\n'.join(refusals) or None


structuralMaterialError.__wrapped__ = _structuralMaterialErrorCase

_structuralThermalAnchorErrorCase = structuralThermalAnchorError


def structuralThermalAnchorError():  # noqa: F811 - FF-0769: per structural region
    if (err := _structuralThermalAnchorErrorCase()):
        return err
    regions = _structuralRegions()
    if not regions:
        return None
    from foamflow.coredb.structural_db import StructuralDB
    try:
        if not ModelsDB.isEnergyModelOn() or GeneralDB.isTimeTransient():
            return None
        db = CoreDBReader()
        unanchored = [r for r in regions
                      if StructuralDB.isThermalStressEnabled(r, db) and not _regionAnchorsTemperature(db, r)]
    except (LookupError, ValueError, TypeError, AttributeError):
        logger.debug('structural region thermal-anchor probe failed', exc_info=True)
        return None
    if not unanchored:
        return None
    lines = [QCoreApplication.translate(
        'CaseGenerator',
        f'Structural region "{r}" has no boundary that fixes the temperature: every wall is adiabatic or a fixed '
        f'heat flux, and no boundary couples it to a neighbour region.') for r in unanchored]
    lines.append(QCoreApplication.translate(
        'CaseGenerator',
        'A steady structural region with thermal stress solves the solid energy equation with no time derivative, '
        'so with no temperature level the matrix is singular and the solution diverges. Set a constant '
        'temperature or a convection condition on one of its walls, couple it to a neighbour region, make the '
        'analysis transient, or turn the region\'s thermal stress off.'))
    return '\n'.join(lines)


structuralThermalAnchorError.__wrapped__ = _structuralThermalAnchorErrorCase

_pruneForbiddenConstantFilesCase = CaseGenerator._pruneForbiddenConstantFiles


def _pruneForbiddenConstantFilesPerRegion(self):
    """FF-0100 per region (FF-0769 amendment 1): a structural region's adapter forbids thermophysicalTransport and
    the other dicts solidDisplacement cannot read; they are removed from that region's constant/ only, so the
    anisotropic plain solid next to it keeps its own. A plain solid region that was structural before (its
    structural element says thermal) loses the 0/<r>/D an earlier generation wrote; solid never reads it."""
    _pruneForbiddenConstantFilesCase(self)
    adapter = getattr(self, '_adapter', None)
    spec = getattr(self, '_spec', None)
    per_region = getattr(adapter, 'region_forbidden_files', None)
    if adapter is None or spec is None or per_region is None:
        return
    written = set()
    for f in self._files:
        p = getattr(f, 'fullPath', None)
        if callable(p):
            try:
                p = p()
            except Exception:  # noqa: BLE001 - as the case prune above
                p = None
        if p:
            written.add(str(p))
    targets = [FileSystem.constantPath(r) / name
               for r, names in per_region(spec).items() for name in sorted(set(names))]
    from foamflow.coredb.structural_db import StructuralDB
    modules = getattr(spec, 'region_solver_modules', None) or {}
    db = CoreDBReader()
    for r in spec.regions:
        if modules.get(r) == 'solid' and db.exists(StructuralDB.regionXPath(r)):
            targets.append(FileSystem.boundaryConditionsPath(r) / 'D')
    for target in targets:
        if not target.is_file() or str(target) in written:
            continue
        try:
            target.unlink()
            logger.info('FF-0769: removed %s (not read by the region\'s module)', target)
        except OSError:
            logger.exception('could not remove %s', target); raise


_pruneForbiddenConstantFilesPerRegion.__wrapped__ = _pruneForbiddenConstantFilesCase
CaseGenerator._pruneForbiddenConstantFiles = _pruneForbiddenConstantFilesPerRegion


# ---- FF-0769 (restored 12-04, amendment 6): hydrostaticDisplacement needs the case gravity and its three leaves ---
# hydrostaticDisplacementFvPatchVectorField.C:89-90 reads g, which FoamFlow writes from the operating-conditions
# gravity into constant/<region>/g (constant/g in a single-region case) and registers through a buoyancyForce entry
# (fv_models_constant.py). With gravity off or unset FoamFlow would have to invent g, so the case is refused; the
# three leaves are MUST_READ (C:41-46) and have no default. Single region: the case's region when the case runs
# solidDisplacement; multi-region: every structural region.
def structuralHydrostaticError():
    from foamflow.coredb.structural_db import StructuralDB
    from foamflow.openfoam.solver import is_structural_solid
    try:
        db = CoreDBReader()
        regions = db.getRegions()
        if len(regions) > 1:
            targets = _structuralRegions()
        else:
            targets = regions[:1] if is_structural_solid() else []
        found = [(r, bcid, name) for r in targets for bcid, name in StructuralDB.hydrostaticBoundaries(r, db)]
        if not found:
            return None
        gravity = StructuralDB.hydrostaticGravity(db)
        missing = [(r, name, StructuralDB.hydrostaticMissingLeaves(bcid, db)) for r, bcid, name in found]
    except (LookupError, ValueError, TypeError, AttributeError):
        logger.debug('structural hydrostatic probe failed', exc_info=True)
        return None

    def where(r, name):
        return f'Boundary "{name}" of region "{r}"' if r else f'Boundary "{name}"'
    lines = []
    if gravity is None:
        names = ', '.join(where(r, n).replace('Boundary ', '', 1) for r, _, n in found)
        lines.append(QCoreApplication.translate(
            'CaseGenerator',
            f'The hydrostatic displacement constraint on {names} reads the gravity vector g '
            f'(hydrostaticDisplacementFvPatchVectorField.C:89-90), and gravity is off or not set (0 0 0) in Operating '
            f'Conditions. Set the gravity vector, or choose another constraint.'))
    for r, name, leaves in missing:
        if leaves:
            lines.append(QCoreApplication.translate(
                'CaseGenerator',
                f'{where(r, name)} uses the hydrostatic displacement constraint without '
                f'{", ".join(leaves)} (liquid density, liquid surface pressure, liquid surface point "x y z"); '
                f'OpenFOAM 13 reads all three and has no default (hydrostaticDisplacementFvPatchVectorField.C:41-46).'))
    return '\n'.join(lines) or None



# ---- NEW-G3-1 (AB1.C2-FIX round 3 G5, owner 2026-12-07): a structural region needs the material's E and nu -------
# OpenFOAM 13 solidDisplacement reads E and nu from constant/<region>/physicalProperties with no default
# (applications/modules/solidDisplacement/solidDisplacementThermo/solidDisplacementThermo.C:47-48 readProperty;
# src/thermophysicalModels/solidThermo/constSolidThermo/constSolidThermoTemplates.C:37-53 subDict(name) + lookup
# "value"). FoamFlow used to write an invented E = 2e11 and nu = 0.3 for a material that has none; it no longer does,
# so a structural region (single region: the case's region when the case runs solidDisplacement; multi-region: every
# structural region) whose solid material has no E or nu is refused, here at Generate and at the save that makes the
# combination (save_rules U-STRUCTURAL-MECHANICAL). A non-solid material is structuralMaterialError's refusal.
# Appended so no register-cited line moves.
STRUCTURAL_MECHANICAL_REMEDY = ("Enter Young's modulus and Poisson's ratio for the material, or choose a library "
                                "material that has them.")


def _mechanicalNumber(db, xpath):
    try:
        text = db.getValue(xpath) if db.exists(xpath) else ''
        return float(str(text).strip()) if str(text or '').strip() else None
    except (TypeError, ValueError):
        return None


def structuralMechanicalMissing(db, mid) -> list:
    """The names of the solidDisplacement leaves the material lacks: E absent, blank or not > 0; nu absent or blank."""
    xpath = MaterialDB.getXPath(mid)
    missing = []
    E = _mechanicalNumber(db, xpath + '/mechanical/youngsModulus')
    if E is None or not E > 0:
        missing.append("Young's modulus E")
    if _mechanicalNumber(db, xpath + '/mechanical/poissonsRatio') is None:
        missing.append("Poisson's ratio nu")
    return missing


def structuralMechanicalText(rname, mname, missing) -> str:
    where = f'constant/{rname}/physicalProperties' if rname else 'constant/physicalProperties'
    return (f'Region "{rname or "(default)"}" runs solidDisplacement (structural), which reads Young\'s modulus E '
            f'and Poisson\'s ratio nu from {where} with no default (solidDisplacementThermo.C:47-48); material '
            f'"{mname}" has no {" and no ".join(missing)}. {STRUCTURAL_MECHANICAL_REMEDY}')


def structuralMechanicalError():
    from foamflow.openfoam.solver import is_structural_solid
    try:
        db = CoreDBReader()
        regions = db.getRegions()
        if len(regions) > 1:
            targets = _structuralRegions()
        else:
            targets = list(regions[:1]) if is_structural_solid() else []
        lines = []
        for rname in targets:
            reg = db.getRegionProperties(rname)
            if not reg.isSolid():
                continue                                    # structuralMaterialError refuses a non-solid material
            missing = structuralMechanicalMissing(db, reg.mid)
            if missing:
                try:
                    mname = MaterialDB.getName(reg.mid)
                except (LookupError, ValueError, TypeError, AttributeError):
                    mname = str(reg.mid)
                lines.append(QCoreApplication.translate('CaseGenerator',
                                                        structuralMechanicalText(rname, mname, missing)))
    except (LookupError, ValueError, TypeError, AttributeError):
        logger.debug('structural mechanical probe failed', exc_info=True)
        return None
    return '\n'.join(lines) or None


_structuralMaterialErrorFF0769 = structuralMaterialError


def structuralMaterialError():  # noqa: F811 - NEW-G3-1: plus the material's E and nu
    return _structuralMaterialErrorFF0769() or structuralMechanicalError()


structuralMaterialError.__wrapped__ = _structuralMaterialErrorCase


# Item 24 (owner 2026-12-08), at the tail (FF-H712): Generate refuses the Film Wall / Film Surface
# Patches of an imported film mesh that OpenFOAM 13 cannot run: a listed patch the film region does
# not have, a patch in both lists, two film surface patches (isothermalFilm.C:101-112), a film region
# with no film wall faces once the lists are applied (isothermalFilm.C:74-89) or fewer/more film wall
# faces than film cells (:74-82). models.film.save refuses the list problems first.
_CaseGenerator_validate_before_film_patches = CaseGenerator._validate


def _CaseGenerator_validate_film_patches(self, solver):
    if errors := _CaseGenerator_validate_before_film_patches(self, solver):
        return errors
    from foamflow.openfoam.polymesh.film_patch_types import caseRefusals
    try:
        return '\n'.join(caseRefusals())
    except (OSError, LookupError, ValueError, TypeError):
        logger.debug('film patch check could not read the film region', exc_info=True)
        return ''


_CaseGenerator_validate_film_patches.__wrapped__ = _CaseGenerator_validate_before_film_patches
CaseGenerator._validate = _CaseGenerator_validate_film_patches


# GW.7 PF-45 (FF-0973): a constant/<region>/fvMesh/polyFaces that does not belong to the mesh is moved aside
# (polyFaces.mismatched.<timestamp>, same folder; Generate never deletes a file it did not write) before
# any utility reads the mesh. v13 fvMesh reads polyFaces when present (fvMesh::postConstruct, fvMeshStitcher::
# connectThis) and stitches the nonConformalCyclic patches from it; written for another patch list it indexes the
# wrong faces, and the stitcher stops on a floating point exception in fvMeshStitcher::createCouplings under
# intersectNonConformalCyclic (replay f27, test_143 rotatingCube: polyFaces with nonCouple1/nonCouple2, which the
# polyMesh does not have; setFields at Generate). Without the file v13 stitches from the geometry, as after
# createNonConformalCouples. The file stays in place whenever its patches are those of polyMesh/boundary.
# Appended so no cited line moves (FF-H712).
import re  # noqa: E402
from pathlib import Path  # noqa: E402
_POLYFACES_PATCH = re.compile(r'^ {4}([A-Za-z_][\w.\-:]*)[ \t]*\r?\n {4}\{\s*type\s+\w+\s*;', re.MULTILINE)


def polyFacesPatchNames(path):
    """The patch names of a polyFaces file's boundaryField (header and entries are text in binary files too)."""
    text = Path(path).read_bytes().decode('latin-1')
    start = text.find('boundaryField')
    return [m.group(1) for m in _POLYFACES_PATCH.finditer(text, start if start >= 0 else 0)]


def staleMeshFacesFiles(caseRoot, regions):
    """polyFaces files whose patch list differs from their region's polyMesh/boundary."""
    from foamflow.openfoam.polymesh import non_conformal_interface as nci
    stale = []
    for rname in regions:
        polyFaces = Path(caseRoot) / 'constant' / (rname or '') / 'fvMesh' / 'polyFaces'
        boundary = nci.boundaryFile(caseRoot, rname)
        if not polyFaces.is_file() or not boundary.is_file():
            continue
        try:
            names = polyFacesPatchNames(polyFaces)
        except OSError:
            continue
        if names != list(nci.readBoundaryEntries(boundary)):
            stale.append(polyFaces)
    return stale


_createNonConformalCouples_beforePF45 = CaseGenerator._createNonConformalCouples


def moveMismatchedPolyFaces(caseRoot, regions):
    """Rename each mismatched polyFaces to polyFaces.mismatched.<timestamp>; returns [(old, new, differing)]."""
    import time
    from foamflow.openfoam.polymesh import non_conformal_interface as nci
    moved = []
    stamp = time.strftime('%Y%m%d-%H%M%S')
    for path in staleMeshFacesFiles(caseRoot, regions):
        rname = path.parent.parent.name if path.parent.parent.name != 'constant' else ''
        differing = sorted(set(polyFacesPatchNames(path)) ^ set(nci.readBoundaryEntries(nci.boundaryFile(caseRoot, rname))))
        target = path.with_name('polyFaces.mismatched.' + stamp)
        n = 1
        while target.exists():
            target = path.with_name('polyFaces.mismatched.%s.%d' % (stamp, n))
            n += 1
        path.rename(target)
        moved.append((path, target, differing))
    return moved


async def _createNonConformalCouples_PF45(self):
    for path, target, differing in moveMismatchedPolyFaces(FileSystem.caseRoot(), self._db.getRegions()):
        logger.warning('%s does not belong to the mesh (patches in only one of it and polyMesh/boundary: %s; '
                       'same patches in another order if none), so v13 would stitch the wrong faces. '
                       'Moved to %s; v13 stitches from the geometry.', path, ', '.join(differing) or 'none', target)
    return await _createNonConformalCouples_beforePF45(self)


_createNonConformalCouples_PF45.__wrapped__ = _createNonConformalCouples_beforePF45
CaseGenerator._createNonConformalCouples = _createNonConformalCouples_PF45


# ------------------------------------------------------- D-PINIT (R11.19 r1119-a; module tail, cited lines unmoved)
# Every initialisation utility (createZones, mapFields, setAtmBoundaryLayer, setFields, setWaves, the population-
# balance foamPostProcess, potentialFoam) runs SERIALLY on the case root, as the v13 Allrun scripts mostly do
# (setFields / setWaves before decomposePar).  Run with `-parallel` they wrote only processor*/0, or failed (setWaves
# "cannot find processor3/0/alpha.water": Initialize had removed processor*/0), and the next Generate & Run decomposed
# again from the untouched 0/, so the initial fields were thrown away (DTCHullMoving, planingHullW3, parshallFlume,
# DTCHullWave, membrane, depthCharge2D).  On the root 0/ they survive Generate (nonuniform fields are kept) and the
# re-decomposition carries them into processor*/0.
_INIT_SERIAL = None


def _decompositionIsStaleAfterInitialisation():
    """D-PINIT: the root 0/ changed, so a decomposed workspace no longer holds the initial fields; the next run
    decomposes again from 0/ (instead of refusing on a fingerprint mismatch or running the old processor*/0)."""
    try:
        if parallel.getNP() <= 1:
            return
        from foamflow.services.parallel_workspace_service import ParallelWorkspaceService
        ParallelWorkspaceService.invalidate('The initial fields were set on the case root by Initialize.')
    except Exception as exc:
        writer_fault('case_generator.initialize', exc)
        logger.warning('Could not mark the parallel workspace stale after initialisation', exc_info=True)


# ---- D-PHICASE (r1119-b): no velocity-potential template left in the start time on a case-insensitive folder -----
# Appended wrappers, so no cited line moves (see Phi.removePotentialTemplates for the v13 reasoning). Generate writes
# 0/Phi (FA-RL1-8); on a case-insensitive case folder it is the same entry as 0/phi, which the solver reads. So:
#   - after setupCase, the template is removed (a Generate that skipped initialisation left it for the solver);
#   - before potentialFoam it is written again from the settings, and after potentialFoam (success, failure or
#     cancel) whatever template is left is removed. A flux phi is never touched (header check).
def _phiCaseInsensitiveFolder():
    from foamflow.openfoam.boundary_conditions.Phi import caseFilesystemIsCaseSensitive
    return not caseFilesystemIsCaseSensitive()


def _removePotentialTemplatesOrRefuse():
    from foamflow.coredb.run_calculation_db import RunCalculationDB
    from foamflow.openfoam.boundary_conditions.Phi import removePotentialTemplates
    if failed := removePotentialTemplates(FileSystem.caseRoot(), RunCalculationDB.getStartTime()):
        raise RuntimeError(
            'The case folder does not tell Phi from phi (case-insensitive), and the potential-flow template '
            + ', '.join(failed) + ' could not be removed; the solver would read it as the flux phi. '
            'Remove the file, or move the case to a case-sensitive folder.')


_setupCase_keepingPhiTemplate = CaseGenerator.setupCase


async def _setupCase_D_PHICASE(self):
    await _setupCase_keepingPhiTemplate(self)
    if _phiCaseInsensitiveFolder():
        _removePotentialTemplatesOrRefuse()


_setupCase_D_PHICASE.__wrapped__ = _setupCase_keepingPhiTemplate
CaseGenerator.setupCase = _setupCase_D_PHICASE


_runPotentialFlow_withoutPhiTemplate = CaseGenerator._runPotentialFlow


def _startEntryNamedPhi(caseRoot, startTime):
    """The start-time entry whose name is phi in any case (one entry on this folder), or None."""
    from foamflow.openfoam.hybrid_init_guard import _resolveTimeName
    d = Path(caseRoot) / _resolveTimeName(Path(caseRoot), str(startTime))
    try:
        return next((e for e in d.iterdir() if e.name.lower() == 'phi'), None)
    except OSError:
        return None


async def _runPotentialFlow_D_PHICASE(self, rname):
    from foamflow.coredb.run_calculation_db import RunCalculationDB
    from foamflow.openfoam.boundary_conditions.Phi import (
        customPhiAllowed, potentialFlowEnabled, removePotentialTemplates)
    if not (potentialFlowEnabled(rname) and _phiCaseInsensitiveFolder()):
        return await _runPotentialFlow_withoutPhiTemplate(self, rname)
    caseRoot, start = FileSystem.caseRoot(), RunCalculationDB.getStartTime()
    wrote = False
    if customPhiAllowed() and _startEntryNamedPhi(caseRoot, start) is None:
        # A Generate removed it (above); potentialFoam reads it at construction (createFields.H, READ_IF_PRESENT).
        Phi(self._db.getRegionProperties(rname), start, None).build0().write()
        wrote = True
    try:
        rc = await _runPotentialFlow_withoutPhiTemplate(self, rname)
    except BaseException:
        # The guard restored the start time as it was; take back only the template written here, and show the
        # first error. A Generate removes a restored one before any solver run.
        if wrote:
            removePotentialTemplates(caseRoot, start)
        raise
    _removePotentialTemplatesOrRefuse()
    return rc


_runPotentialFlow_D_PHICASE.__wrapped__ = _runPotentialFlow_withoutPhiTemplate
CaseGenerator._runPotentialFlow = _runPotentialFlow_D_PHICASE


# -- R11.19 r1119-g F6 (F5610): a species composition far from summing to 1 is reported. v13 divides every
# mass fraction by their sum when the thermo is built (multicomponentThermo.C:38-70, correctMassFractions), so
# a composition summing to 2 (nc7h16: the seeded balancing specie left at 1 next to a full air/fuel mixture)
# silently starts as half that specie. The all-zero case stays a refusal (preSolverRefusals).
SPECIES_SUM_TOLERANCE = 1e-3


def speciesSumWarnings(db=None) -> list:
    """One sentence per region whose initial mass fractions sum to more than 0 but not to 1."""
    from foamflow.coredb.initialization_db import InitializationDB
    from foamflow.coredb.region_db import RegionDB
    from foamflow.base.material.material import MaterialType
    db = db if db is not None else CoreDBReader()
    out = []
    for rname in db.getRegions():
        try:
            mid = RegionDB.getMaterial(rname)
            if not mid or MaterialDB.getType(mid) != MaterialType.MIXTURE:
                continue
            composition = MaterialDB.getMaterialComposition(
                InitializationDB.getXPath(rname) + '/initialValues/species', mid)
            names = MaterialDB.getSpecies(mid)
        except (LookupError, ValueError, TypeError):
            continue
        total = sum(v for _, v in composition or [])
        if not total or abs(total - 1.0) <= SPECIES_SUM_TOLERANCE:
            continue
        shown = ', '.join(f'{names.get(sid, sid)} {v:g}' for sid, v in composition if v)
        out.append(
            f"Region '{rname or '(single region)'}': the initial species mass fractions sum to {total:g}, not 1 "
            f"({shown}). OpenFOAM v13 divides each by the sum, so the case starts from other fractions than the "
            f"ones entered. Set them so they sum to 1 (Setup > Initialization > species); the mixture's primary "
            f"specie is the balancing one (defaultSpecie).")
    return out


_gatherFilesBeforeSpeciesSum = CaseGenerator._gatherFiles


def _gatherFilesWarningSpeciesSum(self):
    from foamflow.openfoam.generation_report import GenerationReport
    try:
        for message in speciesSumWarnings(self._db):
            GenerationReport.current().warn(message)
    except Exception as exc:  # noqa: BLE001 -- the notice never stops a generation
        writer_fault('case_generator.speciesSumWarnings', exc)
    return _gatherFilesBeforeSpeciesSum(self)


CaseGenerator._gatherFiles = _gatherFilesWarningSpeciesSum
