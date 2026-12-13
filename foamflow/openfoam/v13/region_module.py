# -*- coding: utf-8 -*-
"""MRMP / FF-0841: what the constant/ writers ask about ONE region.

foamMultiRun builds every region from the module regionSolvers names for it, and each module reads
constant/<region>/ of its own mesh (applications/solvers/foamMultiRun/regionSolvers/regionSolvers.C:122-158).
A writer of constant/<region>/... therefore asks the REGION's module, not the case command (foamMultiRun) and
not the case-level flow type:

* region_command(rname)      the region's SolverCommand (openfoam/solver.findSolver(rname)); in a single-region
                             case the case command, unchanged
* region_module(rname)       its solver module name
* region_compressible(rname) a multiphase region of a multi-region case: its module builds a compressible
                             thermo; otherwise the case flow type (GeneralDB.isCompressible), unchanged
* region_solves_energy(rname) a multiphase region of a multi-region case: its module solves an energy equation
                             (region_solver_rule.MODULE_FACTS); otherwise the energy switch, unchanged
* writing_region()           the region a constant/ writer is building (set by thermophysical_properties'
                             _constructFluid for the helpers it calls that take no region)

Single-region answers are exactly the case-level ones the writers read before, so single-region output does
not move.
"""
from __future__ import annotations


def is_multi_region() -> bool:
    from foamflow.coredb.region_db import RegionDB
    try:
        return bool(RegionDB.isMultiRegion())
    except (LookupError, AttributeError):
        return False


def region_command(rname):
    from foamflow.openfoam.solver import findSolver
    return findSolver(rname)


def region_module(rname) -> str:
    cmd = region_command(rname)
    return (getattr(cmd, 'solver_module', '') or '') if cmd else ''


def is_multiphase_region(rname) -> bool:
    from foamflow.coredb.region_db import RegionDB
    return rname is not None and RegionDB.isMultiphaseRegion(rname)


def region_compressible(rname) -> bool:
    """A multiphase region of a multi-region case: its module builds a compressible thermo. Otherwise (a
    single-region case, a single-phase region, or no region) the case flow type, as before."""
    if not (rname and is_multi_region() and is_multiphase_region(rname)):
        from foamflow.coredb.general_db import GeneralDB
        return GeneralDB.isCompressible()
    from foamflow.openfoam.v13.case_spec import COMPRESSIBLE_REGION_MODULES
    return region_module(rname) in COMPRESSIBLE_REGION_MODULES


def region_solves_energy(rname) -> bool:
    from foamflow.coredb.models_db import ModelsDB
    if not (rname and is_multi_region() and is_multiphase_region(rname)):
        return bool(ModelsDB.isEnergyModelOn())
    from foamflow.coredb.region_solver_rule import MODULE_FACTS
    facts = MODULE_FACTS.get(region_module(rname))
    return bool(ModelsDB.isEnergyModelOn() and facts is not None and facts.solves_energy)


import contextvars as _contextvars  # noqa: E402

_WRITING_REGION = _contextvars.ContextVar('foamflow_mrmp_writing_region', default=None)


def writing_region():
    """The region whose constant/ file is being built, or None outside such a build."""
    return _WRITING_REGION.get()


class building_region:
    """``with building_region(rname): ...`` -- the helpers inside read the region's module."""

    def __init__(self, rname):
        self._rname = rname
        self._token = None

    def __enter__(self):
        self._token = _WRITING_REGION.set(self._rname)
        return self

    def __exit__(self, *exc):
        _WRITING_REGION.reset(self._token)
        return False


class RegionGeneral:
    """GeneralDB as one region sees it: isCompressible() is region_compressible(rname) (the region's module in a
    multi-region case, else the case flow type); every other name is GeneralDB's own."""

    def __init__(self, rname):
        self._rname = rname

    def isCompressible(self, *args, **kwargs):
        return region_compressible(self._rname)

    def __getattr__(self, name):
        from foamflow.coredb.general_db import GeneralDB
        return getattr(GeneralDB, name)
