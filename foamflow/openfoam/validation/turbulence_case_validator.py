# -*- coding: utf-8 -*-
from PySide6.QtCore import QCoreApplication
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB

def validate_v13_turbulence(rname: str = '') -> str:
    """Perform pre-generation validation for OpenFOAM v13 turbulence.
    
    Returns error string if validation fails, or empty string if it passes.
    """
    errors = []
    
    sim_type = TurbulenceModelsDB.getSimulationType()
    is_transient = GeneralDB.isTimeTransient()
    
    # 1. Steady-state vs LES/DES compatibility: LES/DES must be transient
    if sim_type == 'LES' and not is_transient:
        errors.append(QCoreApplication.translate(
            'TurbulenceValidator',
            'LES and DES simulation types require transient calculation. Please change time mode to transient.'
        ))
        
    # 2. Check expert overrides conflicts
    raw_momentum = TurbulenceModelsDB.getRawMomentumTransport()
    if raw_momentum:
        forbidden = ['simulationType', 'model', 'turbulence']
        for word in forbidden:
            if _has_key_ff0903(raw_momentum, word):  # FF-0903: a whole dictionary key, not a substring
                errors.append(QCoreApplication.translate(
                    'TurbulenceValidator',
                    f"Raw expert override cannot contain the forbidden keyword '{word}'."
                ))
                
    return '\n'.join(errors)


# ---- FF-0903: a forbidden word counts only as a whole dictionary key ('model' must not hit 'models') -------
def _has_key_ff0903(text, word):
    import re
    return re.search(r'(?:^|[;{}])\s*' + re.escape(word) + r'(?=[\s{;]|$)', text or '', re.MULTILINE) is not None
