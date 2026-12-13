# -*- coding: utf-8 -*-
from PySide6.QtCore import QCoreApplication
from foamflow.coredb import coredb
from foamflow.coredb.models_db import ModelsDB

def validate_thin_film() -> str:
    """Perform pre-generation validation for OpenFOAM v13 thin film.
    
    Returns error string if validation fails, or empty string if it passes.
    """
    errors = []
    if not ModelsDB.isFilmModelOn():
        return ""

    params = ModelsDB.getFilmParams()
    solver_module = params.get('solverModule', '')
    db = coredb.CoreDB()
    film_region = (db.getValue('/models/filmModels/filmRegionName') or '').strip()
    
    # 1. Active but no solver module
    if not solver_module:
        errors.append(QCoreApplication.translate(
            'ThinFilmValidator',
            'Thin film is enabled but no solver module is selected.'
        ))
        
    # 2. Film region name is missing
    if not film_region:
        errors.append(QCoreApplication.translate(
            'ThinFilmValidator',
            'Thin film is enabled but the film region name is missing.'
        ))

    # 3. Required fields (check fields block)
    fields = ModelsDB.getFilmFields()
    if not fields.get('delta'):
        errors.append(QCoreApplication.translate(
            'ThinFilmValidator',
            'Required field thickness "delta" is missing or empty.'
        ))
    if not fields.get('U'):
        errors.append(QCoreApplication.translate(
            'ThinFilmValidator',
            'Required field velocity "U" is missing or empty.'
        ))

    # 4. (FA-RE-008) A mapped film patch needs no neighbour entry: OpenFOAM 13
    #    takes it from the mapped patch (mappedFilmPressureFvPatchScalarField.C:76-78).

    # 5. Thermal film ("film") selected but energy model is disabled in the project
    if solver_module == 'film' and not ModelsDB.isEnergyModelOn():
        errors.append(QCoreApplication.translate(
            'ThinFilmValidator',
            'Thermal film requires the energy model to be enabled.'
        ))

    # 6. Film-cloud transfer enabled but target DPM cloud region is not active
    inter = ModelsDB.getFilmInteractions()
    fct = inter.get('filmCloudTransfer', {})
    if fct.get('enabled') and fct.get('ejectionModel') != 'none':
        has_dpm = False
        if not has_dpm:
            try:
                if db.getValue('/models/DPMModels/enabled') == 'true':
                    has_dpm = True
            except Exception:
                pass
        if not has_dpm:
            errors.append(QCoreApplication.translate(
                'ThinFilmValidator',
                'Film-cloud ejection model requires DPM/Lagrangian models to be active.'
            ))

    # 7. Film-VoF transfer enabled but VoF multiphase is not active
    fvt = inter.get('filmVoFTransfer', {})
    if fvt.get('enabled'):
        try:
            m_model = _targetVoFRegionModel(db, fvt)  # MRMP: the target region's own model
            if m_model not in ('volumeOfFluid', 'compressibleVoF'):
                errors.append(QCoreApplication.translate(
                    'ThinFilmValidator',
                    'Film-VoF transfer requires VoF multiphase flow to be active.'
                ))
        except Exception:
            pass

    return '\n'.join(errors)


def _targetVoFRegionModel(db, fvt) -> str:
    """MRMP / FF-0841: the multiphase model of the region the film-to-VoF transfer targets ('off' when that
    region does not exist). Whether that region runs compressibleVoF is region_solver_rule.
    film_vof_transfer_refusals (U-REGION-MODULE-COUPLING); this check only asks for VoF in the target."""
    from foamflow.coredb.region_db import RegionDB
    target = (fvt.get('targetVoFRegion') or '').strip()
    if target not in db.getRegions():
        return 'off'
    return RegionDB.getMultiphaseModel(target, db).value
