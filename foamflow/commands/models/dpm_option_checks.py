"""``models.dpm.save`` refusals of parcel-cloud options (T8-S10, RX2-008 and
RX2-009). The checks live in ``foamflow.openfoam.v13.parcel_option_checks``,
which case generation repeats as a backstop; this module turns the first
finding into the operation's refusal."""
from __future__ import annotations

from ..errors import FieldError, PreconditionFailed, ValidationFailed


def refuse_parcel_options(props) -> list:
    """Raise for the first unoffered sub-model value (a value v13 never
    registers: ValidationFailed) or the first parcel liquid without its carrier
    specie (PreconditionFailed, with its reason and remedy). Returns [] (so the
    save can chain it after ``forbidden_targets``)."""
    from foamflow.openfoam.v13.parcel_option_checks import (
        liquidsWithoutCarrierSpecie, unofferedModels)
    bad = unofferedModels(props)
    if bad:
        b = bad[0]
        path = f"properties.clouds.{b['index']}.lagrangian_models.{b['key']}"
        raise ValidationFailed(f"{path}: {b['message']}",
                               errors=[FieldError(path, 'not_a_choice', f"{path}: {b['message']}", reason='unoffered_option')])
    missing = liquidsWithoutCarrierSpecie(props)
    if missing:
        m = missing[0]
        raise PreconditionFailed(m['message'], reason='parcel_liquid_not_in_carrier',
                                 cloud=m['cloud'], material=m['material'], region=m['region'],
                                 formula=m['formula'])
    return []
