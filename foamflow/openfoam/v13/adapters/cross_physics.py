# -*- coding: utf-8 -*-
from typing import List, Optional, Any; from foamflow.openfoam.generation_report import writer_fault
from foamflow.openfoam.v13.case_spec import CaseSpec
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

def radiation_writer_objects(spec: CaseSpec, region: str) -> List[DictionaryFile]:
    """Always author radiationProperties, including the explicit off state.

    Case generation can target an existing case. Omitting the writer when the
    GUI selects Off leaves a prior P1/fvDOM/viewFactor dictionary live and the
    solver silently runs the old physics. RadiationProperties.build() already
    has the correct ``radiation off; radiationModel none;`` representation.
    """

    from foamflow.openfoam.constant.radiation_properties import RadiationProperties
    rad_props = RadiationProperties(region)
    rad_props.build()
    writers = [rad_props]
    from foamflow.coredb.models_db import ModelsDB, RadiationModel
    # FA-RA-3: Manual dictionary mode means the user supplies system/viewFactorsDict.
    if (ModelsDB.getRadiationModel() == RadiationModel.VIEW_FACTOR
            and ModelsDB.getViewFactorParams().get('dictMode', 'auto') != 'manual'
            and not rad_props._region_is_solid()):  # FA-RW2-10: a solid is opaqueSolid
        from foamflow.openfoam.system.face_agglomerate_dict import FaceAgglomerateDict
        writers.append(FaceAgglomerateDict(region).build())
    return writers


def radiation_field_objects(spec: CaseSpec, region: str, time: str, processor_no: Optional[int] = None) -> List[Any]:
    """Return boundary condition files for radiation fields."""
    if not spec.active_gui_models.get('radiation', False):
        return []

    from foamflow.coredb.coredb_reader import CoreDBReader
    db = CoreDBReader()
    reg_prop = db.getRegionProperties(region)

    from foamflow.coredb.models_db import ModelsDB, RadiationModel

    rad_model_enum = ModelsDB.getRadiationModel()

    def _with_soot(fields):
        # mixtureFraction.C:63-72 constructs soot_ with IOobject::MUST_READ, so
        # the soot model needs a 0/soot input regardless of which radiation
        # model is carrying it (finding RAD-C-12).
        try:
            if ModelsDB.getSootModel() == 'mixtureFraction':
                from foamflow.openfoam.boundary_conditions.soot import SootField
                fields.append(SootField(reg_prop, time, processor_no))
        except (LookupError, ValueError, TypeError, AttributeError):
            pass
        return fields

    if rad_model_enum == RadiationModel.P1:
        from foamflow.openfoam.boundary_conditions.radiation_g import RadiationG
        return _with_soot([RadiationG(reg_prop, time, processor_no)])
    elif rad_model_enum == RadiationModel.FVDOM:
        # IDefault is the per-ray intensity input v13 actually consumes:
        # radiativeIntensityRay.C:176-227 looks for ILambda_<ray>_<band> and,
        # when it is absent, demand-loads IDefault (MUST_READ) and copies it
        # into every ray. FoamFlow used to also write ILambda0..N behind a
        # writeExplicitIntensityFields switch -- but that keyword does not
        # exist in Foundation v13 (finding RAD-C-03) and those file names do
        # not match v13's ILambda_<ray>_<band> pattern (finding RAD-C-14), so
        # the files were never read and the switch never did anything.
        from foamflow.openfoam.boundary_conditions.radiation_idefault import RadiationIDefault
        return _with_soot([RadiationIDefault(reg_prop, time, processor_no)])
    elif rad_model_enum == RadiationModel.VIEW_FACTOR:
        from foamflow.openfoam.boundary_conditions.radiation_qr import RadiationQR
        return _with_soot([RadiationQR(reg_prop, time, processor_no)])

    return []


def user_scalar_field_objects(spec: CaseSpec, region: str, time: str, processor_no: Optional[int] = None) -> List[Any]:
    """Return boundary condition files for user-defined scalars in the region."""
    from foamflow.coredb.coredb import CoreDB
    from foamflow.coredb.coredb_reader import CoreDBReader
    from foamflow.openfoam.boundary_conditions.scalar import Scalar

    db = CoreDBReader()
    reg_prop = db.getRegionProperties(region)
    core_db = CoreDB()

    from foamflow.openfoam.system.scalar_transport import written_scalars  # FA-RP4-1
    scalars = written_scalars(core_db, region)
    field_objs = []
    for scalar_id, name in scalars:
        field_objs.append(Scalar(reg_prop, time, processor_no, scalar_id, name))
    return field_objs


def species_field_objects(spec: CaseSpec, region: str, time: str, processor_no: Optional[int] = None) -> List[Any]:
    """Return boundary condition files for species if species models are active."""
    if not spec.species_on:
        return []

    from foamflow.coredb.coredb_reader import CoreDBReader
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.base.material.material import MaterialType
    from foamflow.openfoam.boundary_conditions.specie import Specie

    db = CoreDBReader()
    reg_prop = db.getRegionProperties(region)
    mid = reg_prop.mid

    field_objs = []
    if mid and _speciesRegion(region):  # T8-S1 D1: the shared rule (coredb/region_solver_rule.py)
        species = MaterialDB.getSpecies(mid)  # {sid: name}
        for sid, name in species.items():
            field_objs.append(Specie(reg_prop, time, processor_no, sid, name))
    return field_objs


def external_data_writer_objects(region: str) -> list:
    """Copy every file attached under Models > External Data Files.

    Only the chemistry-family adapters copied them, so an incompressibleFluid
    case with timeVaryingMappedFixedValue lost constant/boundaryData/<patch>/*
    and foamRun aborted "file constant/boundaryData/inlet/points does not
    exist" (LWB-087, WB-255, t107_pitzDailySteadyExperimentalInlet).
    """
    from foamflow.openfoam.constant.external_attachments import (
        AttachmentTargetOutsideCaseError, MissingAttachmentError, check_attachments)
    try:
        from foamflow.openfoam.constant.raw_data_file import (
            RawDataFile, external_data_files_as_written)
        files = external_data_files_as_written()
        # P1-03 (AJ AT): refuse before any file is written, naming the missing ones.
        check_attachments(files)
        return [RawDataFile(info['src'], info['target'], region)
                for info in files.values()]
    except (MissingAttachmentError, AttachmentTargetOutsideCaseError):
        raise
    except Exception as exc:
        writer_fault('cross_physics.external_data_writer_objects', exc, dropped=True); return []


def _speciesRegion(region) -> bool:
    """T8-S1 (D1): 0/<r>/<specie> are written exactly for the regions whose OWN
    material is a mixture (coredb/region_solver_rule.region_mixture_material),
    the same rule that names multicomponentFluid in regionSolvers and writes
    the region's own mixture into constant/<r>/physicalProperties."""
    from foamflow.coredb.region_solver_rule import region_mixture_material
    return region_mixture_material(region) is not None
