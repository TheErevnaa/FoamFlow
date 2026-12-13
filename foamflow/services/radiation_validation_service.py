#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.coredb.models_db import ModelsDB, RadiationModel
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.services.view_factor_preprocess_service import ViewFactorPreprocessService


class RadiationValidationService:
    """Validates the workspace radiation setup for conflicts and structural errors."""

    @classmethod
    def validate_setup(cls) -> list:
        """Run all validation rules and return a list of diagnostics.

        Each diagnostic is a dictionary:
        {
            'severity': 'error' | 'warning',
            'tab': 'Model' | 'View Factor' | 'Solar Load' | 'Boundaries',
            'message': str
        }
        """
        messages = []
        db = CoreDBReader()

        # 1. Energy Model Gate
        if ModelsDB.isRadiationModelOn() and not ModelsDB.isEnergyModelOn():
            messages.append({
                'severity': 'error',
                'tab': 'Model',
                'message': 'Radiation requires the Energy model to be enabled to evaluate temperature source terms.'
            })

        # 2. fvDOM wedge boundary check
        if ModelsDB.getRadiationModel() == RadiationModel.FVDOM:
            if cls._has_wedge_boundaries(db):
                messages.append({
                    'severity': 'error',
                    'tab': 'Model',
                    'message': 'fvDOM cannot be run on cases with wedge boundaries. Use P1 or viewFactor instead.'
                })

        # 3. viewFactor participating patch checks
        if ModelsDB.getRadiationModel() == RadiationModel.VIEW_FACTOR:
            vf_params = ModelsDB.getViewFactorParams()
            enabled_patches = vf_params.get('enabledPatches', '').split()
            if not enabled_patches:
                messages.append({
                    'severity': 'error',
                    'tab': 'View Factor',
                    'message': 'viewFactor radiation model is enabled, but no boundary patches are configured as participating.'
                })
            else:
                # Check for viewFactor precalculated files
                for rname in db.getRegions():
                    if not ViewFactorPreprocessService.validate_artifacts(rname):
                        messages.append({
                            'severity': 'warning',
                            'tab': 'View Factor',
                            'message': f'View factor matrix artifacts are missing for region "{rname}". Ensure preprocessing is run before solving.'
                        })

        # 4. FA-A75-2: solar load no longer goes through P1 (it is a wall heat
        # source with any model), so the old P1 "approximation" warning is gone.
        if ModelsDB.getSolarLoadEnabled():
            # 5. Solar source physical-range validation
            messages.extend(cls._validate_solar_source(ModelsDB.getSolarLoadParams()))

        return messages

    @classmethod
    def _validate_solar_source(cls, p: dict) -> list:
        """Range-check solar geographic and irradiance inputs."""
        msgs = []

        def _err(msg):
            msgs.append({'severity': 'error', 'tab': 'Solar Load', 'message': msg})

        lat = p.get('latitude', 0.0)
        lon = p.get('longitude', 0.0)
        tz = p.get('timezone', 0.0)
        if not -90.0 <= lat <= 90.0:
            _err(f'Solar latitude {lat} is out of range (expected -90 to 90 degrees).')
        if not -180.0 <= lon <= 180.0:
            _err(f'Solar longitude {lon} is out of range (expected -180 to 180 degrees).')
        if not -12.0 <= tz <= 14.0:
            _err(f'Solar timezone {tz} is out of range (expected -12 to 14 hours).')
        for key in ('DNI', 'DHI', 'GHI'):
            val = p.get(key, 0.0)
            if val < 0.0:
                _err(f'Solar irradiance {key} must be non-negative (got {val}).')
        albedo = p.get('albedo', 0.2)
        if not 0.0 <= albedo <= 1.0:
            _err(f'Solar ground albedo {albedo} is out of range (expected 0 to 1).')
        return msgs

    @classmethod
    def _has_wedge_boundaries(cls, db: CoreDBReader) -> bool:
        """Check if any region contains a boundary with wedge type."""
        for rname in db.getRegions():
            for bcid, name, ptype in db.getBoundaryConditions(rname):
                if ptype == 'wedge':
                    return True
        return False


def fvdom_ray_divisions(nPhi, nTheta):
    """(nPhi, nTheta) as ints, else ValueError (FA-A78-17).

    OpenFOAM 13 fvDOM.C:76 makes 4*nPhi*nTheta rays on a 3D mesh, so either
    division below 1 leaves no rays and the radiation is silently empty; the
    ray count is a label, so it must fit a 32-bit integer.
    """
    nPhi, nTheta = int(nPhi), int(nTheta)
    if nPhi < 1 or nTheta < 1:
        raise ValueError(f'fvDOM nPhi and nTheta must be at least 1 (got {nPhi}, {nTheta})')
    if 4 * nPhi * nTheta > FVDOM_MAX_RAYS:
        raise ValueError(f'fvDOM ray count 4*nPhi*nTheta = {4 * nPhi * nTheta} is above '
                         f'the OpenFOAM label limit {FVDOM_MAX_RAYS}')
    return nPhi, nTheta


FVDOM_MAX_RAYS = 2**31 - 1


# FA-RA-14: the combustion radiation sub-models live in libcombustionModels
# (src/combustionModels/Make/files:33), which only the multicomponentFluid
# module links, and they look up the combustion model object:
# greyMeanCombustion.C:83 and wideBandCombustion.C:94 take its Qdot;
# mixtureFraction.C:84 needs a singleStepCombustion (diffusion,
# infinitelyFastChemistry, FSD) for its single reaction.
COMBUSTION_RADIATION_CHOICES = ('greyMeanCombustion', 'wideBandCombustion', 'mixtureFraction')
_SINGLE_STEP_COMBUSTION = ('diffusion', 'infinitelyFastChemistry', 'fsd')


def combustion_radiation_problem(choice: str, region: str = None) -> str:
    """'' when `choice` can run in this case (in `region`, when given), else the reason it cannot."""
    if choice not in COMBUSTION_RADIATION_CHOICES:
        return ''
    module = _combustion_module(region)  # RX2-011: foamMultiRun runs one module per region
    if module != 'multicomponentFluid':
        return (f'{choice} needs the multicomponentFluid solver with a combustion '
                'model: it is built from libcombustionModels and reads the '
                'combustion model.')
    from foamflow.coredb.combustion_model_db import CombustionModelDB
    from foamflow.openfoam.v13.combustion_registry import effective_combustion_model
    key = CombustionModelDB.getCombustionModel().value
    if key == 'off':
        return f'{choice} needs a combustion model (Models > Species/Combustion).'
    if choice == 'mixtureFraction' and effective_combustion_model(key) not in _SINGLE_STEP_COMBUSTION:
        return ('The mixtureFraction soot model needs a single-step combustion model '
                '(diffusion, infinitely fast chemistry or FSD).')
    return ''


def _combustion_module(region=None) -> str:
    """RX2-011: the solver module that builds the radiation model of `region`.

    A single-region case runs its case solver module. A multi-region case runs
    foamMultiRun, which constructs each region's own module from regionSolvers
    (applications/solvers/foamMultiRun/regionSolvers/regionSolvers.C:32-48); a
    fluid region of a case with species is multicomponentFluid, the same rule
    as foamflow/openfoam/system/control_dict.py regionSolvers. The radiation of
    a region is region-local (radiationModel is constructed from the region's
    own constant/radiationProperties), so the combustion radiation sub-models
    are judged per fluid region. Without `region` (the Radiation dialog), the
    answer is multicomponentFluid when any fluid region runs it."""
    try:
        from foamflow.openfoam.solver import findSolver
        module = findSolver().solver_module
    except Exception:
        module = ''
    if module == 'multicomponentFluid':
        return module
    try:
        from foamflow.coredb.coredb import CoreDB
        from foamflow.coredb.models_db import ModelsDB
        from foamflow.coredb.region_db import RegionDB
        db = CoreDB()
        if not RegionDB.isMultiRegion() or not ModelsDB.isSpeciesModelOn(db):
            return module
        film = ModelsDB.getFilmParams().get('filmRegionName', 'film') if ModelsDB.isFilmModelOn() else None
        names = [region] if region is not None else db.getRegions()
        for rname in names:
            try:
                if rname != film and RegionDB.getRegionProperties(rname).isFluid():
                    return 'multicomponentFluid'
            except (LookupError, ValueError, TypeError, AttributeError):
                continue
    except Exception:
        import logging
        logging.getLogger(__name__).debug('per-region solver module lookup failed', exc_info=True)
    return module


# ---------------------------------------------- T8-M3 item 5 (module tail): mixtureFraction reasons cite v13
# rx2_combustion-0016 (combustion off) and 0041 (PaSR) were refused with no OpenFOAM 13 citation and, for
# 0016, a remedy that did not say which combustion models work. What v13 does (ref_OpenFOAM-13 tag 20260212):
# mixtureFraction.C:83-87 looks the combustion model up as a singleStepCombustion and takes its single
# reaction; only diffusion, infinitelyFastChemistry and FSD derive from it (diffusion.H:55,
# infinitelyFastChemistry.H:55, FSD.H:81). With combustion off multicomponentFluid builds noCombustion
# (combustionModelNew.C:51, multicomponentFluid.C:56), which is not one, so the lookup is fatal. mixtureFraction
# is the only soot model besides none (src/combustionModels/radiationModels/sootModels).
MIXTURE_FRACTION_SOOT_REFUSAL = (
    'The mixtureFraction soot model takes its single reaction from a single-step combustion model: OpenFOAM 13 '
    'mixtureFraction.C:83-87 looks up a singleStepCombustion, which only diffusion, infinitely fast chemistry '
    'and FSD are (diffusion.H:55, infinitelyFastChemistry.H:55, FSD.H:81); {what}. Accepted with one of those '
    'three chosen in Models > Species/Combustion, or with the soot model off.')

_combustion_radiation_problem_before_cite = combustion_radiation_problem


def combustion_radiation_problem(choice: str, region: str = None) -> str:  # noqa: F811 -- T8-M3 item 5
    problem = _combustion_radiation_problem_before_cite(choice, region)
    if choice != 'mixtureFraction' or not problem or 'multicomponentFluid solver' in problem:
        return problem
    from foamflow.coredb.combustion_model_db import CombustionModelDB
    key = CombustionModelDB.getCombustionModel().value
    what = ('no combustion model is selected (multicomponentFluid then builds noCombustion, '
            'combustionModelNew.C:51)' if key == 'off' else f'the selected model ({key}) is not one')
    return MIXTURE_FRACTION_SOOT_REFUSAL.format(what=what)


# ---------------------------------------------- FF-0733 tail (owner decision 2026-11-24): combustion off is allowed
# greyMeanCombustion and wideBandCombustion were refused with the combustion model off. OpenFOAM 13 runs them
# (ref_OpenFOAM-13 tag 20260212): with no combustion model multicomponentFluid builds noCombustion
# (combustionModelNew.C:51), so the combustionModel lookup of greyMeanCombustion.C:83 and
# wideBandCombustion.C:94 succeeds, and noCombustion::Qdot is zero (noCombustion.C:89-97): the EhrrCoeff
# heat-release emission adds nothing and they act as plain greyMean / wideBand. The owner decided: allow them,
# with a note. The other refusals stay (a solver other than multicomponentFluid; mixtureFraction with
# combustion off or a model that is not single-step).
COMBUSTION_OFF_ALLOWED = {'greyMeanCombustion': 'greyMean', 'wideBandCombustion': 'wideBand'}
COMBUSTION_OFF_NOTE = (
    '{choice} with no combustion model: OpenFOAM 13 multicomponentFluid then builds noCombustion '
    '(combustionModelNew.C:51), whose heat release rate Qdot is zero (noCombustion.C:89-97), so the '
    'EhrrCoeff emission term ({where}) adds nothing and {choice} behaves like plain {plain}. Choose a '
    'combustion model in Models > Species/Combustion for the heat-release emission, or choose {plain}.')
_COMBUSTION_OFF_WHERE = {'greyMeanCombustion': 'greyMeanCombustion.C:83',
                         'wideBandCombustion': 'wideBandCombustion.C:94'}


def _combustion_off() -> bool:
    try:
        from foamflow.coredb.combustion_model_db import CombustionModelDB
        return CombustionModelDB.getCombustionModel().value == 'off'
    except Exception:                                    # noqa: BLE001 - no case read: not judged
        return False


_combustion_radiation_problem_before_ff0733 = combustion_radiation_problem


def combustion_radiation_problem(choice: str, region: str = None) -> str:  # noqa: F811 -- FF-0733 tail
    if (choice in COMBUSTION_OFF_ALLOWED and _combustion_module(region) == 'multicomponentFluid'
            and _combustion_off()):
        return ''
    return _combustion_radiation_problem_before_ff0733(choice, region)


combustion_radiation_problem.__wrapped__ = _combustion_radiation_problem_before_ff0733


def combustion_radiation_note(choice: str, region: str = None) -> str:
    """FF-0733: '' or the non-blocking note for greyMeanCombustion / wideBandCombustion saved with the
    combustion model off (accepted; they behave like plain greyMean / wideBand)."""
    if (choice not in COMBUSTION_OFF_ALLOWED or not _combustion_off()
            or _combustion_module(region) != 'multicomponentFluid'):
        return ''
    return COMBUSTION_OFF_NOTE.format(choice=choice, plain=COMBUSTION_OFF_ALLOWED[choice],
                                      where=_COMBUSTION_OFF_WHERE[choice])


# --------------------------------------------------------------------------- NEW-L9-2 (AB1.C2-FIX L12)
# fvDOM ray divisions by the mesh's solution dimensions (OpenFOAM-13 tag 20260212):
# * both constructors read nTheta and nPhi in every case, mandatory, any label, no bound:
#   src/radiationModels/radiationModels/fvDOM/fvDOM.C:290-291 and :384-385 (coeffs_.lookup<label>);
# * fvDOM::initialise() uses them by mesh_.nSolutionD(), fvDOM.C:73-171:
#     3D (:74-79)   nRay = 4*nPhi*nTheta, deltaPhi = pi/(2 nPhi), deltaTheta = pi/nTheta, loop n = 1..nTheta;
#     2D (:109-115) theta fixed at pi/2, nRay = 4*nPhi, deltaPhi = pi/(2 nPhi): nTheta is read, never used;
#     1D (:140-146) nRay = 2, deltaPhi = pi: neither division is used;
# * nSolutionD counts the directions that the non-empty `empty` patches do not knock out (sum of |face area|
#   components, a component above 1e-6 of the unit sum is knocked out): src/OpenFOAM/meshes/polyMesh/polyMesh.C
#   :67-124 and :1038-1041. A wedge does not reduce it (and fvDOM refuses wedges, fvDOM.C:55-70).
# So nTheta >= 1 is a rule of a 3D mesh only, nPhi >= 1 of a 2D or 3D mesh; both stay mandatory integers.

FVDOM_DIMENSION_WORDS = {3: '3D', 2: '2D', 1: '1D'}


_DIMENSIONS_CACHE = {}


def _polymesh_solution_dimensions(directory):
    """nSolutionD of the polyMesh in ``directory`` (cached on the mesh files' size and mtime)."""
    import os
    key = [str(directory)]
    for name in ('boundary', 'points', 'faces', 'points.gz', 'faces.gz'):
        try:
            st = os.stat(os.path.join(str(directory), name))
            key.append((name, st.st_mtime_ns, st.st_size))
        except OSError:
            pass
    key = tuple(key)
    if key not in _DIMENSIONS_CACHE:
        if len(_DIMENSIONS_CACHE) > 64:
            _DIMENSIONS_CACHE.clear()
        _DIMENSIONS_CACHE[key] = _read_solution_dimensions(directory)
    return _DIMENSIONS_CACHE[key]


def _read_solution_dimensions(directory):
    """nSolutionD of the polyMesh in ``directory`` by polyMesh.C:67-124, or None when it cannot be read.
    Only the boundary is read when it has no non-empty ``empty`` patch."""
    import numpy as np
    from foamflow.services.dynamic_mesh.remesh import polymesh_io as pio
    try:
        patches = pio._read_boundary(str(directory))
    except (OSError, ValueError):
        return None
    empty = [p for p in patches if p.type == 'empty' and p.nFaces > 0]
    if not empty:
        return 3
    try:
        points = pio._read_points(str(directory))
        faces = pio._read_faces(str(directory))
    except (OSError, ValueError):
        return 2        # an empty patch knocks out at least one direction (binary or unreadable geometry)
    total = np.zeros(3)
    for p in empty:
        for face in faces[p.startFace:p.startFace + p.nFaces]:
            pts = points[np.asarray(face, dtype=np.int64)]
            c = pts.mean(axis=0)
            area = np.zeros(3)
            for i in range(len(pts)):
                area += np.cross(pts[i] - c, pts[(i + 1) % len(pts)] - c)
            total += np.abs(0.5 * area)
    norm = float(np.linalg.norm(total))
    if norm <= 0.0:
        return 2
    return 3 - int(np.sum(total / norm > 1e-6))


def mesh_solution_dimensions(rname: str = ''):
    """nSolutionD of region ``rname``: from its polyMesh when the case has one, else from the boundary
    types the project stores (an ``empty`` boundary -> 2, none -> 3); None when neither is known."""
    try:
        from foamflow.openfoam.file_system import FileSystem
        if FileSystem.hasCase():   # caseRoot() is Path('.') until a case is set (FF-H650)
            n = _polymesh_solution_dimensions(FileSystem.polyMeshPath(rname))
            if n is not None:
                return n
    except Exception:       # noqa: BLE001 - no case root: fall back to the stored boundary types
        pass
    try:
        bcs = CoreDBReader().getBoundaryConditions(rname)
    except Exception:       # noqa: BLE001
        return None
    if not bcs:
        return None
    return 2 if any(ptype == 'empty' for _b, _n, ptype in bcs) else 3


def _region_is_solid(rname: str) -> bool:
    try:
        from foamflow.coredb.region_db import RegionDB
        from foamflow.coredb.material_db import MaterialDB
        from foamflow.base.material.material import Phase
        mid = RegionDB.getMaterial(rname)
        return mid is not None and MaterialDB.getPhase(mid) == Phase.SOLID
    except Exception:       # noqa: BLE001
        return False


def fvdom_solution_dimensions() -> int:
    """The highest nSolutionD over the regions that get fvDOMCoeffs (solid regions get opaqueSolid,
    radiation_properties.py); 3 when no mesh or boundary is known (the strict rule)."""
    try:
        regions = CoreDBReader().getRegions() or ['']
    except Exception:       # noqa: BLE001
        regions = ['']
    dims = [mesh_solution_dimensions(r) for r in regions if not _region_is_solid(r)]
    dims = [d for d in dims if d is not None]
    return max(dims) if dims else 3


def fvdom_ray_divisions_for(nPhi, nTheta, nSolutionD: int):
    """(nPhi, nTheta) as ints for a mesh of ``nSolutionD`` solution directions, else ValueError with the
    reason and what makes the value accepted (fvDOM.C:73-171, block comment above)."""
    nPhi, nTheta = int(nPhi), int(nTheta)
    where = FVDOM_DIMENSION_WORDS.get(nSolutionD, f'{nSolutionD}D')
    if nSolutionD >= 3:
        if nPhi < 1 or nTheta < 1:
            raise ValueError(f'fvDOM nPhi and nTheta must be at least 1 on a 3D mesh (got {nPhi}, {nTheta}): '
                             f'OpenFOAM 13 solves 4*nPhi*nTheta rays there, so a division below 1 leaves no '
                             f'rays. Enter nPhi and nTheta of 1 or more (on a 2D mesh, one with empty front '
                             f'and back patches, nTheta is read but not used).')
        rays = 4 * nPhi * nTheta
    elif nSolutionD == 2:
        if nPhi < 1:
            raise ValueError(f'fvDOM nPhi must be at least 1 on a 2D mesh (got {nPhi}): OpenFOAM 13 solves '
                             f'4*nPhi rays there, so nPhi below 1 leaves no rays. Enter nPhi of 1 or more '
                             f'(nTheta is read but not used on a 2D mesh; any integer is accepted).')
        rays = 4 * nPhi
    else:
        rays = 2
    # The project keeps nPhi as a positive and nTheta as a non-negative integer (foamflow.cfg.xsd fvDOM); a
    # division v13 does not use is still written (it reads both, fvDOM.C:290-291), so it is kept in that range.
    if nSolutionD < 3 and nTheta < 0:
        raise ValueError(f'fvDOM nTheta must be at least 0 on a {where} mesh (got {nTheta}): OpenFOAM 13 reads '
                         f'it there but does not use it, and the project keeps it as 0 or more. Enter 0 or a '
                         f'positive integer.')
    if nSolutionD < 2 and nPhi < 1:
        raise ValueError(f'fvDOM nPhi must be at least 1 (got {nPhi}): on a 1D mesh OpenFOAM 13 reads it but '
                         f'does not use it, and the project keeps it as 1 or more. Enter 1 or more.')
    if rays > FVDOM_MAX_RAYS:
        raise ValueError(f'fvDOM ray count on this {where} mesh is {rays}, above the OpenFOAM label limit '
                         f'{FVDOM_MAX_RAYS}; enter smaller divisions')
    return nPhi, nTheta


def fvdom_ray_count(nPhi: int, nTheta: int, nSolutionD: int) -> int:
    """The number of rays fvDOM solves (fvDOM.C:76, :113, :144)."""
    return 4 * nPhi * nTheta if nSolutionD >= 3 else 4 * nPhi if nSolutionD == 2 else 2
