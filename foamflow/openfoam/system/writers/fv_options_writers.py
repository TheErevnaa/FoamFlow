from abc import abstractmethod
from foamflow.openfoam.system.writers.base import DictWriter

class FvOptionsWriter(DictWriter):
    @abstractmethod
    def file_name(self) -> str: ...
    @abstractmethod
    def source_term_type(self) -> str: ...
    @abstractmethod
    def fixed_value_type(self) -> str: ...
    @abstractmethod
    def porosity_type(self) -> str: ...
    @abstractmethod
    def selection_keyword(self) -> str: ...
    @abstractmethod
    def wrap_porosity_coeffs(self, coeffs: dict, czname: str) -> dict: ...
    @abstractmethod
    def actuator_disk_type(self) -> str: ...
    @abstractmethod
    def format_injection_rate(self, field_type: str, value_type: str, xpath: str, db) -> dict: ...

class V13FvOptionsWriter(FvOptionsWriter):
    def file_name(self) -> str: return 'fvModels'
    def source_term_type(self) -> str: return 'semiImplicitSource'
    def fixed_value_type(self) -> str: return 'fixedValue'
    def porosity_type(self) -> str: return 'porosityForce'
    def selection_keyword(self) -> str: return 'cellZone'
    def wrap_porosity_coeffs(self, coeffs: dict, czname: str) -> dict:
        coeffs = dict(coeffs)
        coeffs.setdefault('cellZone', 'all' if czname == 'All' else czname)
        data = {
            'type': self.porosity_type(),
            'porosityForceCoeffs': coeffs
        }
        return data
    def actuator_disk_type(self) -> str: return 'actuationDisk'
    def format_injection_rate(self, field_type: str, value_type: str, xpath: str, db) -> dict:
        # MA-057: optional per-block Sp coefficient (semiImplicitSource.C:60-90); absent = 0.
        try:
            implicit = (db.getValue(xpath + '/implicit') or '').strip() or 0
        except (LookupError, ValueError, TypeError, AttributeError):
            implicit = 0
        if value_type == 'constant':
            value = db.getValue(xpath + '/constant')
            return {
                field_type: {
                    'explicit': value,
                    'implicit': implicit
                }
            }
        elif value_type == 'piecewiseLinear':
            t = db.getValue(xpath + '/piecewiseLinear/t').split()
            v = db.getValue(xpath + '/piecewiseLinear/v').split()
            value = [[t[i], v[i]] for i in range(len(t))]
            return {
                field_type: {
                    'explicit': ('table', value),
                    'implicit': implicit
                }
            }
        elif value_type == 'polynomial':
            value = []
            v = db.getValue(xpath + '/polynomial').split()
            for i in range(len(v)):
                value.append(v[i])  # FA-A23-1: Polynomial1.H:36-48 takes the plain coefficient list
            return {
                field_type: {
                    'explicit': ('polynomial', value),
                    'implicit': implicit
                }
            }
        return {}
