# -*- coding: utf-8 -*-
"""The two rules of the Cell Zone Condition dialog that live in foamflow/view
and that the command needs (the command package may not import foamflow/view):

* ``turbulence_fields()`` -- the turbulence source / fixed-value rows the
  dialog shows for the case's turbulence model
  (view/setup/cell_zone_conditions/turbulence_fields.py getTurbulenceFields);
* ``zone_type_visible(rname)`` -- which zone types the dialog offers
  (view/setup/cell_zone_conditions/model_availability.py availability_for,
  ``zone_types``; fail open).

Both mirror the view's tables; tests/test_app_cmd_s3_cell_zone_condition_commands.py
checks them against the view's for every turbulence model and region kind.
"""
from __future__ import annotations


class Field:
    """One turbulence row: the store element name, the label name and symbol."""

    def __init__(self, field, symbol, xpath_name, label):
        self.field, self.symbol, self.xpathName, self._label = field, symbol, xpath_name, label

    def name(self):
        from PySide6.QtCore import QCoreApplication
        return QCoreApplication.translate('TurbulenceModel', self._label)


def _table():
    from foamflow.coredb.turbulence_model_db import TurbulenceFields as F
    return {
        F.K: Field(F.K, 'k', 'turbulentKineticEnergy', 'Turbulent Kinetic Energy'),
        F.EPSILON: Field(F.EPSILON, 'ε', 'turbulentDissipationRate', 'Turbulent Dissipation Rate'),
        F.OMEGA: Field(F.OMEGA, 'ω', 'specificDissipationRate', 'Specific Dissipation Rate'),
        F.NU_TILDA: Field(F.NU_TILDA, 'ν', 'modifiedTurbulentViscosity', 'Modified Turbulent Viscosity'),
    }


def turbulence_fields() -> list:
    from foamflow.coredb.turbulence_model_db import TurbulenceFields as F, TurbulenceModel as M, TurbulenceModelsDB
    rows = {M.SPALART_ALLMARAS: [F.NU_TILDA], M.K_EPSILON: [F.K, F.EPSILON], M.K_OMEGA: [F.K, F.OMEGA],
            M.TRANSITION_SST: [F.K, F.OMEGA]}
    model = TurbulenceModelsDB.getModel()
    if model == M.DES:
        model = TurbulenceModelsDB.getRASModel()
    table = _table()
    return [table[f] for f in rows.get(model, [])]


def _safe(fn):
    try:
        result = fn()
    except Exception:                                  # noqa: BLE001 - unknown -> fail open, as the view
        return None
    return None if result is None else bool(result)


def zone_type_visible(rname) -> dict:
    """{'none' | 'mrf' | 'porous' | 'actuatorDisk': offered}; a zone type is
    hidden only on a confident True, as the view's policy."""
    def solid():
        from foamflow.coredb.coredb_reader import CoreDBReader
        return CoreDBReader().getRegionProperties(rname).isSolid()

    def solver(name):
        def call():
            from foamflow.openfoam import solver as s
            return getattr(s, name)()
        return _safe(call)

    is_solid = _safe(solid) is True
    non_fluid = any(solver(n) is True for n in ('is_structural_solid',  # FF-0886: film asked of the region
                                                 'is_dense_particle_solver')) or _safe(lambda: __import__('foamflow.openfoam.solver', fromlist=['x']).is_film_region_module(rname)) is True
    return {'none': True,
            'mrf': not (is_solid or non_fluid or solver('is_density_based') is True),
            'porous': not is_solid,
            'actuatorDisk': not is_solid}


# FF-0769: a structural (solidDisplacement) region of a multi-region case is asked by its own module
# (solver.is_structural_solid(rname)); the case answer stays for a single-region case. A structural region is a
# solid region, so the zone types it hides are the solid ones (no flux, no MRF / porous / actuator disk).
_zone_type_visible_before_ff0769 = zone_type_visible


def zone_type_visible(rname) -> dict:  # noqa: F811
    out = _zone_type_visible_before_ff0769(rname)

    def structural():
        from foamflow.openfoam.solver import is_structural_solid
        return is_structural_solid(rname or None)
    if _safe(structural) is True:
        out.update(mrf=False, porous=False, actuatorDisk=False)
    return out


zone_type_visible.__wrapped__ = _zone_type_visible_before_ff0769
