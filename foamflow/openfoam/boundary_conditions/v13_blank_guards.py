#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Case-write guards for entries v13 reads with no default (GW.6 DF-14 / DF-16, owner yes 2026-12-07).

A blank entry reaching the case write is refused with the v13 reason, never written as 0 or replaced by an
invented value (the Save already refuses it: commands/boundary/outlets.py supersonic_inflow_refusal,
commands/boundary/coupled.py pj_blank_refusal).
"""

SSI_VALUE_C = 'src/finiteVolume/fields/fvPatchFields/fvPatchField/fvPatchField.C:89-103'
PJ_C = ('src/MomentumTransportModels/momentumTransportModels/derivedFvPatchFields/porousBafflePressure/'
        'porousBafflePressureFvPatchField.C')
SSI_LEAVES = (('velocity/x', 'the velocity (x)'), ('velocity/y', 'the velocity (y)'),
              ('velocity/z', 'the velocity (z)'), ('staticPressure', 'the static pressure'),
              ('staticTemperature', 'the static temperature'))
PJ_LEAVES = (('darcyCoefficient', 'D', 56), ('inertialCoefficient', 'I', 62), ('porousMediaThickness', 'length', 68))


def _blank(db, path) -> bool:
    return not str(db.getValue(path) or '').strip()  # read as the writer reads it


def _name(db, bcXpath) -> str:
    return str(db.getValue(bcXpath + '/name')) if db.exists(bcXpath + '/name') else bcXpath


def supersonic_inflow_blank(db, bcXpath):
    """Raise ValueError when a supersonic-inflow value of the boundary at `bcXpath` is blank."""
    for leaf, what in SSI_LEAVES:
        if _blank(db, f'{bcXpath}/supersonicInflow/{leaf}'):
            raise ValueError(f'Supersonic inflow patch "{_name(db, bcXpath)}": {what} is blank, and OpenFOAM 13 '
                             f"reads the fixedValue 'value' with no default ({SSI_VALUE_C}). Enter it in the "
                             f'supersonic inflow dialog.')


def porous_jump_blank(db, pjXpath):
    """Raise ValueError when a porous-jump coefficient under `pjXpath` (<bc>/porousJump) is blank."""
    for leaf, entry, line in PJ_LEAVES:
        if _blank(db, f'{pjXpath}/{leaf}'):
            raise ValueError(f'Porous jump patch "{_name(db, pjXpath.rsplit("/", 1)[0])}": {entry} is blank, and '
                             f'OpenFOAM 13 reads it with no default ({PJ_C}:{line}). Enter it in the porous jump '
                             f'dialog (the v13 tutorial damBreakPorousBaffle uses D 10, I 5, length 0.15).')


#: per writer class: the supersonic-inflow leaves that field reads (u.py:179, p.py, t.py)
SSI_FIELD_LEAVES = {'U': ('velocity/x', 'velocity/y', 'velocity/z'), 'P': ('staticPressure',),
                    'T': ('staticTemperature',)}


def _supersonic_bcids(self, module):
    """The bcids of this region's supersonic-inflow boundaries, read as the writer itself reads them."""
    if hasattr(self._region, 'boundaries'):
        for bcid, _n, type_ in self._region.boundaries:
            if getattr(type_, 'value', type_) == 'supersonicInflow':
                yield bcid
        return
    for model in module.BoundaryService.getBoundariesIn(self._region.rname):
        bcid = model.boundary.bcid
        if getattr(module.BoundaryDB.getBoundaryType(bcid), 'value', None) == 'supersonicInflow':
            yield bcid


def install_supersonic_inflow_guard(cls):
    """Check the supersonic-inflow leaves `cls` writes (U velocity, p static pressure, T static temperature) of
    every supersonic-inflow boundary of the region before `cls` builds its boundaryField."""
    import sys
    module = sys.modules[cls.__module__]
    leaves = SSI_FIELD_LEAVES[cls.__name__]
    what = dict(SSI_LEAVES)
    original = cls._constructBoundaryField

    def _constructBoundaryField(self, *args, **kwargs):
        for bcid in _supersonic_bcids(self, module):
            xp = module.BoundaryDB.getXPath(bcid)
            for leaf in leaves:
                if not str(self._db.getValue(f'{xp}/supersonicInflow/{leaf}') or '').strip():
                    raise ValueError(f'Supersonic inflow patch "{_name(self._db, xp)}": {what[leaf]} is blank, and '
                                     f"OpenFOAM 13 reads the fixedValue 'value' with no default ({SSI_VALUE_C}). "
                                     f'Enter it in the supersonic inflow dialog.')
        return original(self, *args, **kwargs)

    _constructBoundaryField.__wrapped__ = original
    cls._constructBoundaryField = _constructBoundaryField
