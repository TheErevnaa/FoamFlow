#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
import logging
import os
from pathlib import Path
import tempfile
import uuid

from foamflow_core.run import runPostProcessUtility

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.base.field import AGE, HEAT_TRANSFER_COEFF, MACH_NUMBER, Q, TOTAL_PRESSURE, VORTICITY, WALL_HEAT_FLUX
from foamflow.base.field import WALL_SHEAR_STRESS, WALL_Y_PLUS, CollateralField, Field, CELSIUS_TEMPERATURE
from foamflow.openfoam import parallel
from foamflow.openfoam.file_system import FileSystem
from foamflow.openfoam.function_objects import FoDict
from foamflow.openfoam.function_objects.collateral_fields import foAgeReport, foHeatTransferCoefficientReport
from foamflow.openfoam.function_objects.collateral_fields import foMachNumberReport, foQReport, foTotalPressureReport
from foamflow.openfoam.function_objects.collateral_fields import foVorticityReport, foWallHeatFluxReport
from foamflow.openfoam.function_objects.collateral_fields import foWallShearStressReport, foWallYPlusReport
from foamflow.openfoam.function_objects.collateral_fields import foCelsiusTemperatureReport


def collateralFieldDict(fields: list[Field], regions: list[str] = None) -> dict:  # GFX-FU-032
    functions = {}

    db = CoreDBReader()
    for rname in (db.getRegions() if regions is None else regions):  # FU-032: a report asks for its own region

        if HEAT_TRANSFER_COEFF in fields:
            plainWalls  = [bcname for _, bcname in BoundaryDB.getBoundaryConditionsByType(BoundaryType.WALL, rname)]
            thermowalls = [bcname for _, bcname in BoundaryDB.getBoundaryConditionsByType(BoundaryType.THERMO_COUPLED_WALL, rname)]
            patches = plainWalls + thermowalls
            functions[f'collateralHeatTransferCoefficient_{rname}'] = foHeatTransferCoefficientReport(rname, patches)

        if WALL_HEAT_FLUX in fields:
            functions[f'collateralWallHeatFlux_{rname}'] = foWallHeatFluxReport(rname)

        if CELSIUS_TEMPERATURE in fields:
            functions[f'celsiusTemperature_{rname}'] = foCelsiusTemperatureReport(rname)

        region = db.getRegionProperties(rname)

        if not region.isFluid():
            continue

        # Fields only in Fluids

        if AGE in fields:
            functions[f'collateralAge_{rname}'] = foAgeReport(rname)

        if MACH_NUMBER in fields:
            functions[f'collateralMachNumber_{rname}'] = foMachNumberReport(rname)

        if Q in fields:
            functions[f'collateralQ_{rname}'] = foQReport(rname)

        if TOTAL_PRESSURE in fields:
            functions[f'collateralTotalPressure_{rname}'] = foTotalPressureReport(rname)

        if VORTICITY in fields:
            functions[f'collateralVorticity_{rname}'] = foVorticityReport(rname)

        if WALL_SHEAR_STRESS in fields:
            functions[f'collateralWallShearStress_{rname}'] = foWallShearStressReport(rname)

        if WALL_Y_PLUS in fields:
            functions[f'collateralWallYPlus_{rname}'] = foWallYPlusReport(rname)

    return functions


async def _calculateAgeField(times: list[str] = None):
    data = postProcessDict(collateralFieldDict([AGE]))

    foDict = FoDict(f'delete_me_{str(uuid.uuid4())}').build(data)
    foDict.write()

    caseRoot = FileSystem.caseRoot()
    dictRelativePath = Path(os.path.relpath(foDict.fullPath(), caseRoot)).as_posix()  # "as_posix()": OpenFOAM cannot handle double backward slash separators in parallel processing

    if times is None:
        times = FileSystem.times(FileSystem.processorPath(0) or FileSystem.caseRoot())  # W1-B: raw solver-side listing

    try:   # W2-C (GFX-B-12 shape): the temporary dict goes on every exit
        for time in times:
            # v13: foamPostProcess -solver <module>; legacy: <solver> -postProcess
            with tempfile.TemporaryFile() as log:   # FF-H1057: keep the Warning text
                proc = await runPostProcessUtility(
                    '-time', time, '-dict', str(dictRelativePath),
                    parallel=parallel.getEnvironment(), cwd=caseRoot, stdout=log, stderr=asyncio.subprocess.STDOUT)
                rc = _keptLog(log, await proc.wait() or _resultsMissingCode([AGE], [time], log))
            if rc != 0:
                return rc
    finally:
        foDict.fullPath().unlink(missing_ok=True)

    return 0


async def calculateCollateralField(fields: list[Field], times: list[str] = None) -> int:
    if len(fields) == 0:
        raise AssertionError

    if not all([isinstance(f, CollateralField) for f in fields]):
        raise AssertionError

    if AGE in fields and (times is None or len(times) > 1):
        rc = await _calculateAgeField(times)
        fields = [f for f in fields if f != AGE]   # FF-0914: a copy; the caller's list is left alone
        if rc != 0 or not fields:   # FF-H1057: an Age failure is no longer dropped
            return rc

    data = postProcessDict(collateralFieldDict(fields))

    foDict = FoDict(f'delete_me_{str(uuid.uuid4())}').build(data)
    foDict.write()

    caseRoot = FileSystem.caseRoot()
    dictRelativePath = Path(os.path.relpath(foDict.fullPath(), caseRoot)).as_posix()  # "as_posix()": OpenFOAM cannot handle double backward slash separators in parallel processing

    # v13: foamPostProcess -solver <module>; legacy: <solver> -postProcess
    if times is None:
        args = ['-dict', str(dictRelativePath)]
    else:
        args = ['-time', ','.join(times), '-dict', str(dictRelativePath)]

    try:   # W2-C: the temporary dict goes on every exit
        with tempfile.TemporaryFile() as log:   # FF-H1057: keep the Warning text
            proc = await runPostProcessUtility(
                *args,
                parallel=parallel.getEnvironment(), cwd=caseRoot, stdout=log, stderr=asyncio.subprocess.STDOUT)
            rc = _keptLog(log, await proc.wait() or _resultsMissingCode(fields, times, log))
    finally:
        foDict.fullPath().unlink(missing_ok=True)

    return rc


# FF-H1054: defined at the end of the file so the lines above keep the
# numbers the register cites.
def postProcessDict(functions: dict) -> dict:
    """The `foamPostProcess -dict` file for `functions`. FF-H1054.

    v13's `functionObjectList::New` merges the -dict file's top level into the
    functions dictionary, so every top-level dictionary entry IS a function
    object. Wrapping them in `{'functions': {...}}` -- the controlDict shape --
    made v13 read `functions` as one function object with no `type`, and every
    collateral-field run from the Results tab ended rc=1 with "keyword type is
    undefined in dictionary .../system/functions/functions".

    `foamPostProcess` links neither libfieldFunctionObjects.so nor
    libutilityFunctionObjects.so, so the libraries go in a top-level `libs`
    entry -- `functionObjectList::readDict` opens it and skips it as a
    non-dictionary -- chosen from the emitted types by the same
    `librariesForFunctionObjects` the controlDict writer uses (FF-0105), which
    keeps the per-function-object `libs` absence the *NoLibs tests pin.
    """
    from foamflow.openfoam.system.function_object_libraries import librariesForFunctionObjects

    if 'functions' in functions or 'libs' in functions:
        raise ValueError('function object names must not be "functions" or "libs"')

    data = dict(functions)
    libs = librariesForFunctionObjects(fo.get('type') for fo in functions.values() if isinstance(fo, dict))
    if libs:
        data['libs'] = [f'"lib{lib}.so"' for lib in libs]

    return data


# FF-H1057 ------------------------------------------------------------------

logger = logging.getLogger(__name__)

# The fields collateralFieldDict asks for in every region; the rest are asked
# for in fluid regions only.
_ALL_REGION_FIELDS = (HEAT_TRANSFER_COEFF, WALL_HEAT_FLUX, CELSIUS_TEMPERATURE)


def missingCollateralResults(fields: list[Field], times: list[str] = None) -> list[str]:
    """The `<time>[/<region>]/<field>` results a collateral-field run should
    have written and did not. FF-H1057.

    v13 foamPostProcess catches an IOerror raised while it constructs the
    solver or executes the function objects, prints it as a Warning and
    still exits 0, so the exit code alone cannot say a field was written.

    A decomposed run (np > 1) writes into every processorN directory, so each
    of them is checked. A field counts as written at a time when it is in at
    least one of the regions it was requested for (a solid region need not
    produce it). With `times` None, foamPostProcess processes every time but
    0 (timeSelector's default), and only 0 when 0 is the only time.
    """
    from foamflow.openfoam.solver_field import getSolverFieldName

    environment = parallel.getEnvironment()
    caseRoot = Path(FileSystem.caseRoot())
    if environment is not None and environment.np() > 1:
        roots = sorted(FileSystem.processorFolders()) or [caseRoot / 'processor0']
    else:
        roots = [caseRoot]

    db = CoreDBReader()
    regions = list(db.getRegions())
    fluids = [rname for rname in regions if db.getRegionProperties(rname).isFluid()]

    missing = []
    for root in roots:
        selected = times
        if selected is None:
            present = FileSystem.times(root) if root.is_dir() else []
            selected = [t for t in present if float(t) != 0] or present
            if not selected:
                missing.append(f'{root.name}: no time directory')
                continue
        for time in selected:
            for field in fields:
                name = getSolverFieldName(field)
                where = regions if field in _ALL_REGION_FIELDS else fluids
                candidates = [root / time / rname / name for rname in where]
                if not any(c.is_file() or c.with_name(name + '.gz').is_file() for c in candidates):
                    missing.append(Path(root.name if root != caseRoot else '', time, name).as_posix())

    return missing


def _resultsMissingCode(fields: list[Field], times, log) -> int:
    """1 when a run that exited 0 left a requested field unwritten, logging
    the missing paths with the Warning text foamPostProcess printed; else 0."""
    missing = missingCollateralResults(fields, times)
    if not missing:
        return 0

    warning = ''
    try:
        log.seek(0)
        text = log.read().decode('utf-8', errors='replace')
        start = text.find('Warning')
        warning = text[start:start + 2000] if start >= 0 else text[-2000:]
    except (OSError, ValueError, AttributeError):
        pass
    logger.error('foamPostProcess exited 0 but did not write %s: %s', ', '.join(missing), warning)
    return 1


# --------------------------------------------------------------------------- #
# W1-B: collateral fields are written INTO existing time directories, so the
# cached blocks and the reader's field lists of those times are stale after a
# run (GFX-A-03).  Rebound here, at the end of the module, so the line numbers
# the register cites above stay where they are.
# --------------------------------------------------------------------------- #
_calculateCollateralFieldUnhooked = calculateCollateralField


async def calculateCollateralField(fields: list[Field], times: list[str] = None) -> int:  # noqa: F811
    try:
        return await _calculateCollateralFieldUnhooked(fields, times)
    finally:
        try:
            from foamflow.services.results.results_service import ResultsService
            ResultsService.instance().fields_written(times, 'collateral fields written')
        except Exception:
            logger.exception('results invalidation after collateral fields failed')

# --------------------------------------------------------------------------- #
# W3-P2: the Celsius Temperature entry of a collateral-field run is the v13
# `uniform` + `subtract` pair (see foCelsiusTemperatureSubtractReport), the
# offset ordered first so it exists when the subtraction executes. Rebound at
# the end of the module so the line numbers the register cites above stay.
# --------------------------------------------------------------------------- #
_collateralFieldDictCoded = collateralFieldDict


def collateralFieldDict(fields: list[Field], regions: list[str] = None) -> dict:  # noqa: F811
    from foamflow.openfoam.function_objects.collateral_fields import (
        foCelsiusTemperatureOffsetReport, foCelsiusTemperatureSubtractReport)

    functions = _collateralFieldDictCoded(fields, regions)
    if CELSIUS_TEMPERATURE not in fields:
        return functions

    out = {}
    for name, fo in functions.items():
        if name.startswith('celsiusTemperature_'):
            rname = name[len('celsiusTemperature_'):]
            out[f'celsiusTemperatureOffset_{rname}'] = foCelsiusTemperatureOffsetReport(rname)
            fo = foCelsiusTemperatureSubtractReport(rname)
        out[name] = fo
    return out


_collateralFieldDictSinglePhase = collateralFieldDict


def collateralFieldDict(fields: list[Field], regions: list[str] = None) -> dict:  # noqa: F811
    """W3-P2: plus the per-phase fields of a multiphaseEuler region
    (PhaseCollateralField), each in the fluid regions asked for."""
    from foamflow.base.field import PhaseCollateralField
    from foamflow.openfoam.function_objects.collateral_fields import (
        _additionalEntriesForReport, phaseCollateralFunctionObjects)

    phased = [f for f in fields if isinstance(f, PhaseCollateralField)]
    plain = [f for f in fields if not isinstance(f, PhaseCollateralField)]
    functions = _collateralFieldDictSinglePhase(plain, regions) if plain else {}
    if not phased:
        return functions

    db = CoreDBReader()
    for rname in (db.getRegions() if regions is None else regions):
        if not db.getRegionProperties(rname).isFluid():
            continue
        for field in phased:
            for name, fo in phaseCollateralFunctionObjects(
                    field, rname, _additionalEntriesForReport(rname)).items():
                functions.setdefault(name, fo)
    return functions

# W3-P2: in post-processing mode v13 writes every function object regardless of
# its writeControl (timeControlFunctionObject.C: `postProcess || ...`), so the
# `uniform` offset lands beside TCelsius. It is a helper, not a result: remove
# it from every time directory once the run is over.
_calculateCollateralFieldWithOffset = calculateCollateralField


async def calculateCollateralField(fields: list[Field], times: list[str] = None) -> int:  # noqa: F811
    celsius = CELSIUS_TEMPERATURE in fields or any(   # W3-P2: per-phase Celsius too
        getattr(f, 'base', None) == CELSIUS_TEMPERATURE for f in fields)
    try:
        return await _calculateCollateralFieldWithOffset(fields, times)
    finally:
        if celsius:
            removeCelsiusOffsetFields()


def removeCelsiusOffsetFields() -> list[Path]:
    """Delete `<time>[/<region>]/TCelsiusOffset` under the case and every
    processorN directory; returns what was removed."""
    from foamflow.openfoam.function_objects.collateral_fields import CELSIUS_OFFSET_FIELD

    removed = []
    try:
        caseRoot = Path(FileSystem.caseRoot())
        roots = [caseRoot] + sorted(caseRoot.glob('processor*'))
        for root in roots:
            for pattern in (f'*/{CELSIUS_OFFSET_FIELD}', f'*/*/{CELSIUS_OFFSET_FIELD}',
                            f'*/{CELSIUS_OFFSET_FIELD}.gz', f'*/*/{CELSIUS_OFFSET_FIELD}.gz'):
                for p in root.glob(pattern):
                    if p.is_file():
                        p.unlink(missing_ok=True)
                        removed.append(p)
    except Exception:
        logger.exception('removing the Celsius offset field failed')
    return removed

# --------------------------------------------------------------------------- #
# P3 REP-17: a failed collateral run was reported as an exit code only; the
# log (a TemporaryFile) is kept here so the Quantities refusal can say why.
# Defined at the end so the cited line numbers above stay.
# --------------------------------------------------------------------------- #
import contextvars as _p3_contextvars  # noqa: E402

lastRunLog = _p3_contextvars.ContextVar('lastCollateralRunLog', default='')


def _keptLog(log, rc):
    """Remember the run's log text (``lastRunLog``) and pass ``rc`` through."""
    try:
        log.seek(0)
        lastRunLog.set(log.read().decode('utf-8', errors='replace')[-20000:])
    except (OSError, ValueError, AttributeError):
        lastRunLog.set('')
    return rc


# FA-A72-2: the vortex fields have no foamPostProcess dict (collateralFieldDict has no branch
# for them, so the run wrote an empty dict and failed where the field was not already there).
# They are made by their own writers: vortex_fields (Lambda2) and vortex_measures (swirl, helicity).
_calculateCollateralFieldRouted = calculateCollateralField


async def calculateCollateralField(fields: list[Field], times: list[str] = None) -> int:  # noqa: F811
    from foamflow.base.field import Lambda2Field, VortexMeasureField
    vortex = [f for f in fields if isinstance(f, (Lambda2Field, VortexMeasureField))]
    if not vortex or times is None:
        return await _calculateCollateralFieldRouted(fields, times)
    from foamflow.base.render import vortex_measures
    from foamflow.services.results import vortex_fields
    root = FileSystem.caseRoot()
    try:
        for t in times:
            if any(isinstance(f, Lambda2Field) for f in vortex):
                await vortex_fields.ensure_lambda2(root, str(t))
            if any(isinstance(f, VortexMeasureField) for f in vortex):
                await vortex_measures.ensure_measures(root, str(t))
    except (vortex_fields.Lambda2Error, vortex_measures.VortexMeasureError) as exc:
        logger.error('vortex field not made: %s', exc)
        lastRunLog.set(str(exc))
        return 1
    try:
        from foamflow.services.results.results_service import ResultsService
        ResultsService.instance().fields_written(times, 'collateral fields written')
    except Exception:
        logger.exception('results invalidation after vortex fields failed')
    rest = [f for f in fields if f not in vortex]
    return await _calculateCollateralFieldRouted(rest, times) if rest else 0


# AB1.C2-FIX L10: on a multi-region case each region runs on its own mesh
# (collateral_regions.py says why); kept short so no cited line moves.
from foamflow.core_utils import collateral_regions as _l10  # noqa: E402
_calculateCollateralFieldOneMesh = _calculateCollateralFieldUnhooked
_calculateCollateralFieldUnhooked = _l10.calculateCollateralFieldRegionAware
# AB1.C2-FIX round 3 G2: HTC in fluid regions only (collateral_regions.htcInFluidRegionsOnly says why).
_collateralFieldDictEveryRegionHtc = collateralFieldDict
collateralFieldDict = _l10.htcInFluidRegionsOnly(_collateralFieldDictEveryRegionHtc)
