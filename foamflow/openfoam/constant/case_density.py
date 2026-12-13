# -*- coding: utf-8 -*-
"""A material's density at the case's initial temperature and pressure.

WB-070 follow-up (handover from F; same behaviour and signature as
phase_physical_properties.case_density on r2fix2-F -- reconcile at merge).
The writers evaluated density at T = 0 K and p = 0 (getDensity(..., 0, 0)); a
perfectGas material then divided by zero (rho = p*MW / (R*T)) and Generate
aborted. getDensity adds the operating pressure to the gauge pressure it is
given. A missing or non-positive temperature falls back to 300 K.
"""
from foamflow.coredb.region_db import RegionDB


def case_density(db, rname, mid) -> float:
    base = RegionDB.getXPath(rname) + '/initialization/initialValues'

    def read(tag, default):
        try:
            return float(db.getValue(base + '/' + tag))
        except (LookupError, ValueError, TypeError):
            return default
    t = read('temperature', 300.0)
    if t <= 0:
        t = 300.0
    return db.getDensity([(mid, 1)], t, read('pressure', 0.0))


# T8-S2 SP-007: a mixture material takes the composition this region stores
# (coredb_reader.mixture_composition); getDensity then evaluates its species.
_case_density_before_mixtures = case_density


def case_density(db, rname, mid) -> float:  # noqa: F811 -- end-of-file override
    from foamflow.coredb.coredb_reader import _expand_mixtures
    base = RegionDB.getXPath(rname) + '/initialization/initialValues'
    try:
        t = float(db.getValue(base + '/temperature'))
    except (LookupError, ValueError, TypeError):
        t = 300.0
    if t <= 0:
        t = 300.0
    try:
        p = float(db.getValue(base + '/pressure'))
    except (LookupError, ValueError, TypeError):
        p = 0.0
    return db.getDensity(_expand_mixtures(db, [(mid, 1)], rname), t, p)
