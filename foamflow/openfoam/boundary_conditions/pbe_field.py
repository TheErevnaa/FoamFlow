#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.coredb.boundary_db import BoundaryType
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition; from foamflow.openfoam.boundary_conditions.constraint_patch_fields import constraint_entry  # noqa: E702


class PBEField(BoundaryCondition):
    DIMENSIONS = '[0 0 0 0 0 0 0]'

    def __init__(self, region, time, processorNo, field_name: str, initial_value: float = 0.0):
        super().__init__(region, time, processorNo, field_name)
        self._initialValue = initial_value

    def build0(self):
        self._data = {
            'dimensions': self.DIMENSIONS,
            'internalField': ('uniform', self._initialValue),
            'boundaryField': self._constructBoundaryField()
        }
        sources = _massSourceFieldSources(self._region.rname)  # R2-fix C LWB-094/136
        if sources:
            self._data['sources'] = sources
        return self

    def _constructBoundaryField(self):
        field = {}
        for bcid, name, type_ in self._region.boundaries:
            if type_ in (BoundaryType.VELOCITY_INLET.value,
                         BoundaryType.FLOW_RATE_INLET.value,
                         BoundaryType.PRESSURE_INLET.value,
                         BoundaryType.INTAKE_FAN.value):
                field[name] = self._constructFixedValue(self._initialValue)
            elif type_ == BoundaryType.EMPTY.value:
                field[name] = {'type': 'empty'}
            elif type_ == BoundaryType.SYMMETRY.value:
                field[name] = {'type': 'symmetry'}
            elif type_ == BoundaryType.WEDGE.value:
                field[name] = {'type': 'wedge'}
            elif type_ in _CONSTRAINT_BUILDERS:
                # FA-A22-4: a constraint patch takes its constraint patchField
                # (fvPatchFieldNew.C:147-170), as U, alpha and k do there.
                field[name] = _CONSTRAINT_BUILDERS[type_](self, bcid)
            else:
                field[name] = constraint_entry(self, bcid, type_) or self._constructZeroGradient()  # FF-0896
        return field


def _interface(bc, bcid):
    from foamflow.coredb.boundary_db import BoundaryDB, InterfaceMode
    if bc._db.getValue(BoundaryDB.getXPath(bcid) + '/interface/mode') == InterfaceMode.REGION_INTERFACE.value:
        return bc._constructZeroGradient()
    return bc._constructCyclicAMI()


_CONSTRAINT_BUILDERS = {
    BoundaryType.CYCLIC.value:               lambda bc, bcid: bc._constructCyclic(),
    BoundaryType.POROUS_JUMP.value:          lambda bc, bcid: bc._constructCyclic(),
    BoundaryType.FAN.value:                  lambda bc, bcid: bc._constructCyclic(),
    BoundaryType.NON_CONFORMAL_CYCLIC.value: lambda bc, bcid: bc._constructNonConformalCyclic(),
    BoundaryType.INTERFACE.value:            _interface,
}


def _massSourceFieldSources(rname) -> dict:
    """Default `sources` for a size-group fraction field (f<i>/fDefault).

    R2-fix C (LWB-094, LWB-136): with a massSource fvModel on the case, every
    size-group field the population balance reads needs a field source entry
    named after the fvModel, or the run stops looking it up. bubblePipe gives
    f0.air1, f2.air1, f5.air2 AND fDefault.air1/air2 the same
    `massSource { type uniformFixedValue; uniformValue 0; }` (the air2 groups
    included, although the source injects air1). The entry name is the
    generated fvModel name `massSource_<cellZone>`, as
    BoundaryCondition._normalise_field_source_names uses. Authored
    rawFieldSources still replace this (applied later in build()).
    """
    try:
        from foamflow.coredb.coredb_reader import CoreDBReader
        from foamflow.coredb.cell_zone_db import CellZoneDB
        db = CoreDBReader()
        out = {}
        for czid, czname in db.getCellZones(rname):
            settings = CellZoneDB.getConstantFvModels(czid, db)['massSource']
            if settings['enabled']:
                out['massSource' if czname == 'All' else f'massSource_{czname}'] = {'type': 'uniformFixedValue',  # FA-RL8-1: the fvModel name
                                               'uniformValue': 0}
        return out
    except Exception:
        import logging
        logging.getLogger(__name__).debug(
            'no massSource field sources for %s', rname, exc_info=True)
        return {}
