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

    # 4. Mapped film patch has no neighbor region or neighbor patch assigned
    db = coredb.CoreDB()
    if film_region in db.getRegions():
        for bcid, name, bctype in db.getBoundaryConditions(film_region):
            film_bc = ModelsDB.getFilmBoundary(bcid)
            if film_bc.get('p') == 'mappedPressure' or film_bc.get('T') == 'coupledTemperature':
                n_reg = film_bc.get('neighborRegion', '').strip()
                n_pat = film_bc.get('neighborPatch', '').strip()
                if not n_reg or not n_pat:
                    errors.append(QCoreApplication.translate(
                        'ThinFilmValidator',
                        f"Mapped boundary condition on patch '{name}' requires neighbor region and neighbor patch references."
                    ))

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
        try:
            if db.getValue('/models/lagrangianModels/enabled') == 'true':
                has_dpm = True
        except Exception:
            pass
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
            m_model = ModelsDB.getMultiphaseModel().value
            if m_model not in ('volumeOfFluid', 'compressibleVoF'):
                errors.append(QCoreApplication.translate(
                    'ThinFilmValidator',
                    'Film-VoF transfer requires VoF multiphase flow to be active.'
                ))
        except Exception:
            pass

    return '\n'.join(errors)
