# -*- coding: utf-8 -*-
"""AB1.C2-FIX L10: a collateral field on a multi-region case runs on each
region's own mesh.

collateralFieldDict (core_utils/collateral_fields.py) puts `region <name>` into
every function object, and its run was ONE foamPostProcess without `-region`.
OpenFOAM-13 foamPostProcess (applications/utilities/postProcessing/
foamPostProcess/foamPostProcess.C:286-310) constructs exactly one fvMesh, the
`-region` one (default `region0`), and a function object finds its `region`
mesh by runTime.lookupObject<objectRegistry>(region) (src/OpenFOAM/db/
functionObjects/regionFunctionObject/regionFunctionObject.C:53-55). On a
multi-region case region0 has no mesh and no other region mesh is ever
registered, so every collateral field of every region failed: on carrier I15
(rivuletPanel: fluid `film` run by the film module, solid `panel`) the
GraphicEditor's Save refused 'Wall Y Plus' (wallYPlus). v13 itself computes
yPlus there: the film module constructs filmCompressible::
momentumTransportModel (applications/modules/isothermalFilm/isothermalFilm.H:296,
isothermalFilm.C:397-408), a compressibleMomentumTransportModel registered as
`momentumTransport` (src/MomentumTransportModels/momentumTransportModels/
momentumTransportModel.C:111-112), which is what yPlus looks up
(src/functionObjects/field/yPlus/yPlus.C:166-172).

So, as the report runner already does (services/results/report_runner.py,
W4 REP S-OVR): on a multi-region case the function objects run once per region
with `-region <name>`; runPostProcessUtility then picks that region's own
-solver (foamflow_core.run._regionSolverModule). A region with no function
object (a solid asked for Q) is not run. A region whose run fails is logged and
the others stand; the result-file check (missingCollateralResults: written in
at least one region it was asked for) then decides, and a run in which every
region failed returns the failing exit code. Single-region cases run exactly as
before.

Every collateral_fields name is looked up at call time (``cu.<name>``), so the
module's own rebindings and the tests' patches apply here too.
"""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path
import tempfile
import uuid

logger = logging.getLogger(__name__)


def _cu():
    from foamflow.core_utils import collateral_fields
    return collateral_fields


def isMultiRegionCase() -> bool:
    try:
        from foamflow.coredb.region_db import RegionDB
        return bool(RegionDB.isMultiRegion())
    except Exception:   # noqa: BLE001 -- no database: the single-mesh run
        logger.debug('region count not resolved; running on one mesh', exc_info=True)
        return False


async def _runOnRegion(fields: list, rname: str, timeArgs: list, log):
    """One foamPostProcess -region `rname` for `fields`; None when the region
    has no function object for them, else the exit code."""
    cu = _cu()
    functions = cu.collateralFieldDict(fields, [rname])
    if not functions:
        return None

    foDict = cu.FoDict(f'delete_me_{str(uuid.uuid4())}').build(withMultiRunLibraries(cu.postProcessDict(functions)))
    foDict.write()

    caseRoot = cu.FileSystem.caseRoot()
    dictRelativePath = Path(cu.os.path.relpath(foDict.fullPath(), caseRoot)).as_posix()
    try:
        proc = await cu.runPostProcessUtility(
            '-region', rname, *timeArgs, '-dict', str(dictRelativePath),
            parallel=cu.parallel.getEnvironment(), cwd=caseRoot, stdout=log, stderr=asyncio.subprocess.STDOUT)
        rc = await proc.wait()
    finally:
        foDict.fullPath().unlink(missing_ok=True)
    if rc:
        logger.warning('collateral fields %s: foamPostProcess -region %s exited %s',
                       ', '.join(f.codeName for f in fields), rname, rc)
    return rc


async def _runOnEveryRegion(fields: list, timeArgs: list, log) -> int:
    """0 when a region ran and not every region that ran failed; else the
    first non-zero exit code (1 when no region has a function object)."""
    codes = []
    for rname in _cu().CoreDBReader().getRegions():
        rc = await _runOnRegion(fields, rname, timeArgs, log)
        if rc is not None:
            codes.append(rc)
    if not codes:
        logger.error('collateral fields %s: no region has a function object for them',
                     ', '.join(f.codeName for f in fields))
        return 1
    return codes[0] if all(codes) else 0


async def calculateCollateralFieldPerRegion(fields: list, times: list = None) -> int:
    cu = _cu()
    if len(fields) == 0:
        raise AssertionError
    if not all(isinstance(f, cu.CollateralField) for f in fields):
        raise AssertionError

    with tempfile.TemporaryFile() as log:
        if cu.AGE in fields and (times is None or len(times) > 1):
            ageTimes = times
            if ageTimes is None:
                ageTimes = cu.FileSystem.times(cu.FileSystem.processorPath(0) or cu.FileSystem.caseRoot())
            for time in ageTimes:   # Age runs one time at a time, as on one mesh
                rc = await _runOnEveryRegion([cu.AGE], ['-time', time], log) \
                    or cu._resultsMissingCode([cu.AGE], [time], log)
                if rc != 0:
                    return cu._keptLog(log, rc)
            fields = [f for f in fields if f != cu.AGE]
            if not fields:
                return cu._keptLog(log, 0)

        timeArgs = [] if times is None else ['-time', ','.join(times)]
        rc = await _runOnEveryRegion(fields, timeArgs, log) or cu._resultsMissingCode(fields, times, log)
        return cu._keptLog(log, rc)


async def calculateCollateralFieldRegionAware(fields: list, times: list = None) -> int:
    """collateral_fields._calculateCollateralFieldUnhooked (rebound there)."""
    if isMultiRegionCase():
        return await calculateCollateralFieldPerRegion(fields, times)
    return await _cu()._calculateCollateralFieldOneMesh(fields, times)


# AB1.C2-FIX round 3 G2: every region run opens the libraries foamMultiRun opens
# (foamflow_core.run.multiRunLibraries says why: census carrier I15's isothermal
# film region carries the solid module's coupledTemperature).
def withMultiRunLibraries(data: dict) -> dict:
    """``data`` (a postProcessDict) with ``"lib<module>.so"`` of every region module
    of a multi-region case added to its ``libs``; unchanged on one region."""
    from foamflow_core.run import multiRunLibraries
    extra = [f'"{lib}"' for lib in multiRunLibraries()]
    if not extra:
        return data
    out = dict(data)
    libs = list(out.get('libs') or [])
    out['libs'] = libs + [lib for lib in extra if lib not in libs]
    return out


# AB1.C2-FIX round 3 G2: the heat transfer coefficient is asked for in fluid
# regions only. OpenFOAM-13 wallHeatTransferCoeff::execute looks up the region's
# momentumTransportModel (src/functionObjects/field/wallHeatTransferCoeff/
# wallHeatTransferCoeff.C:164-165), which a solid region has none of: on census
# carriers I15 (panel) and I49 (solid) the solid run aborted with "request for
# momentumTransport momentumTransport from objectRegistry solid failed". Wall Heat
# Flux and Celsius Temperature stay in every region (wallHeatFlux reads the
# solid's thermophysical transport; Celsius reads T). Applied in
# collateral_fields (its tail rebinds collateralFieldDict with this).
def htcInFluidRegionsOnly(collateralFieldDict):
    """``collateralFieldDict`` without the heat-transfer-coefficient function
    object of a non-fluid region."""
    def fluidOnlyHtc(fields, regions=None):
        cu = _cu()
        functions = collateralFieldDict(fields, regions)
        if cu.HEAT_TRANSFER_COEFF not in fields:
            return functions
        db = cu.CoreDBReader()
        prefix = 'collateralHeatTransferCoefficient_'
        return {name: fo for name, fo in functions.items()
                if not name.startswith(prefix) or db.getRegionProperties(name[len(prefix):]).isFluid()}
    fluidOnlyHtc.__doc__ = collateralFieldDict.__doc__
    fluidOnlyHtc.__wrapped__ = collateralFieldDict
    return fluidOnlyHtc
