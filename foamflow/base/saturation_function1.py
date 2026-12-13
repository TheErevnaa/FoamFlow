"""The material ``saturationPressure``: a Function1Scalar that may also be an
Antoine / AntoineExtended saturation model (XSD saturationPressureFunction1Type).

The coefficients live in the optional ``<saturationModel>`` child; constant and
table materials carry no child and read/write exactly as Function1Scalar.
"""
from dataclasses import dataclass, field

from foamflow.base.base import Function1Scalar
from foamflow.base.constants import Function1Type
from foamflow.base.saturation_models import COEFFICIENTS, MaterialSaturationCoefficients
from foamflow.coredb.libdb import E, nsmap

ANTOINE_TYPES = (Function1Type.ANTOINE, Function1Type.ANTOINE_EXTENDED)


@dataclass
class SaturationPressureFunction1(Function1Scalar):
    coefficients: dict = field(default_factory=dict)

    @staticmethod
    def fromElement(e):
        base = Function1Scalar.fromElement(e)
        return SaturationPressureFunction1(
            type=base.type, constant=base.constant, table=base.table,
            coefficients=MaterialSaturationCoefficients.fromElement(e, nsmap).values)

    def modelCoefficients(self) -> dict:
        """The coefficients the current type uses (A B C or A .. F)."""
        if self.type not in ANTOINE_TYPES:
            return {}
        return {k: self.coefficients.get(k) for k in COEFFICIENTS[self.type.value]}

    def toElement(self, tag: str):
        element = Function1Scalar.toElement(self, tag)
        used = {k: v for k, v in self.modelCoefficients().items()
                if v is not None and str(v).strip() != ''}
        if used:
            element.append(E('saturationModel', *[E(k, str(used[k]).strip())
                                                  for k in COEFFICIENTS['AntoineExtended'] if k in used]))
        return element
