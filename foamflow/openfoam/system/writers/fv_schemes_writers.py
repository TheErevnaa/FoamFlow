from abc import abstractmethod
from foamflow.openfoam.system.writers.base import DictWriter

class FvSchemesWriter(DictWriter):
    @abstractmethod
    def grad_schemes(self, db) -> dict: ...
    @abstractmethod
    def interpolation_schemes(self, db, is_compressible: bool) -> dict: ...
    @abstractmethod
    def should_generate_tsla(self) -> bool: ...
    @abstractmethod
    def laplacian_schemes(self, db) -> dict: ...

class V13FvSchemesWriter(FvSchemesWriter):
    def grad_schemes(self, db) -> dict:
        return {
            'default': 'Gauss linear',
            'momentumReconGrad': 'cellLimited Gauss linear 1.0',
            'energyReconGrad': 'cellLimited Gauss linear 1.0',
            'turbulenceReconGrad': 'cellLimited Gauss linear 1.0',
        }
    def interpolation_schemes(self, db, is_compressible: bool) -> dict:
        return {'default': 'linear'}
    def should_generate_tsla(self) -> bool:
        return False
    def laplacian_schemes(self, db) -> dict:
        from foamflow.coredb.numerical_db import NumericalDB
        relaxation_disabled = db.getAttribute(NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/highOrderTermRelaxation', 'disabled')
        rel_factor = db.getValue(NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/highOrderTermRelaxation/relaxationFactor')
        if relaxation_disabled == 'true':
            return {'default': 'Gauss linear corrected'}
        else:
            return {'default': f'Gauss linear limited corrected {rel_factor}'}
