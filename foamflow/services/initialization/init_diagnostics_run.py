#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Running the initial-field diagnostics for the Initialization page (AK P302).

``init_diagnostics.diagnose`` is pure and reads files only. This module adds
what the page needs around it:

* the kept Standard field of a Hybrid run. ``HybridInitGuard.snapshot`` holds
  the bytes of the start-time ``U`` and ``phi`` before potentialFoam runs, but
  only in memory and only for the run. It hands them to ``keepStandardCopy``,
  which writes them to a folder BESIDE the case folder (``<parent>/.<case>
  .hybrid_standard``), so nothing inside the case changes. A failed or
  cancelled run removes the copy again (``HybridInitGuard.restore``); the page
  removes it when the next initialization starts.
* ``DiagnosticsRequest``: everything the worker needs, read from CoreDB on
  the GUI thread, so the worker touches files only.
* ``runDiagnostics``: Standard (and Hybrid) results plus the ``compare`` rows.
"""
from __future__ import annotations

import logging
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from foamflow.services.initialization.init_diagnostics import (
    COURANT_UNIT, PERCENT_UNIT, SPEED_UNIT, VOLUME_UNIT, DiagnosticValue, InitDiagnostics,
    compare, diagnose)

logger = logging.getLogger(__name__)

# The speed threshold the panel starts with [m/s].
DEFAULT_SPEED_THRESHOLD = 1.0

STANDARD_COPY_FILES = ('U', 'phi')


class DiagnosticsCancelled(Exception):
    """The request was superseded or cancelled before it finished."""


# ---------------------------------------------------------------------------
# The kept Standard field
# ---------------------------------------------------------------------------


def standardCopyDir(caseRoot) -> Path:
    """The folder that holds the Standard field of the last Hybrid run."""
    root = Path(caseRoot)
    return root.parent / f'.{root.name}.hybrid_standard'


def removeStandardCopy(caseRoot) -> bool:
    """Delete the kept Standard field. True when none is left."""
    d = standardCopyDir(caseRoot)
    try:
        if d.is_symlink() or d.is_file():
            d.unlink()
        elif d.is_dir():
            shutil.rmtree(d)
    except OSError as e:
        logger.warning('Could not remove the kept Standard field %s: %s', d, e)
    return not d.exists()


def keepStandardCopy(caseRoot, files: dict) -> bool:
    """Write {name: bytes} as the kept Standard field (replacing any older
    one). Never raises: a copy that cannot be written only costs the
    Standard column of the diagnostics."""
    removeStandardCopy(caseRoot)
    if not files:
        return False
    d = standardCopyDir(caseRoot)
    try:
        d.mkdir(parents=True, exist_ok=True)
        for name, data in files.items():
            (d / name).write_bytes(data)
        return True
    except OSError as e:
        logger.warning('Could not keep the Standard field for the diagnostics in %s: %s', d, e)
        removeStandardCopy(caseRoot)
        return False


# ---------------------------------------------------------------------------
# Request and result
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DiagnosticsRequest:
    caseDir: str
    timeName: str
    region: str
    speedThreshold: Optional[float]
    deltaT: Optional[float]
    hybrid: bool                       # the field was made by Hybrid initialization
    courantReason: str = ''            # set when there is no time step to use
    unavailableReason: str = ''        # set when the field cannot be read at all


@dataclass(frozen=True)
class DiagnosticsResult:
    request: DiagnosticsRequest
    standard: InitDiagnostics
    hybrid: Optional[InitDiagnostics]
    rows: list                         # compare rows (Standard, Hybrid or Standard twice)


def unavailable(request: DiagnosticsRequest, reason: str, time: str = '') -> InitDiagnostics:
    """A result where every quantity is unknown for ``reason``."""
    def u(unit):
        return DiagnosticValue(None, unit, reason)
    return InitDiagnostics(
        caseDir=request.caseDir, time=time or request.timeName, region=request.region, cellCount=None,
        totalVolume=u(VOLUME_UNIT), speedP50=u(SPEED_UNIT), speedP95=u(SPEED_UNIT),
        speedP99=u(SPEED_UNIT), peakSpeed=u(SPEED_UNIT), peakLocation=None,
        speedThreshold=request.speedThreshold, volumeAbove=u(VOLUME_UNIT),
        fractionAbove=u(PERCENT_UNIT), patchFluxes=(), netFlux=u(''), deltaT=request.deltaT,
        courantMax=u(COURANT_UNIT), courantLocation=None)


def _withCourantReason(result: InitDiagnostics, reason: str) -> InitDiagnostics:
    if not reason or result.courantMax.value is not None:
        return result
    from dataclasses import replace
    return replace(result, courantMax=DiagnosticValue(None, COURANT_UNIT, reason))


def _diagnose(request: DiagnosticsRequest, time: str) -> InitDiagnostics:
    result = diagnose(request.caseDir, time, request.region, speedThreshold=request.speedThreshold,
                      deltaT=request.deltaT)
    return _withCourantReason(result, request.courantReason)


def runDiagnostics(request: DiagnosticsRequest,
                   cancelled: Callable[[], bool] = lambda: False) -> DiagnosticsResult:
    """Diagnose the initial field (and, after Hybrid, the kept Standard field).

    Runs on a worker thread: reads files only. Raises DiagnosticsCancelled
    between the two fields when ``cancelled()`` turns true."""
    if request.unavailableReason:
        std = unavailable(request, request.unavailableReason)
        hyb = unavailable(request, request.unavailableReason) if request.hybrid else None
        return DiagnosticsResult(request, std, hyb, compare(std, hyb or std))
    if not request.hybrid:
        std = _diagnose(request, request.timeName)
        if cancelled():
            raise DiagnosticsCancelled()
        return DiagnosticsResult(request, std, None, compare(std, std))
    hyb = _diagnose(request, request.timeName)
    if cancelled():
        raise DiagnosticsCancelled()
    copy = standardCopyDir(request.caseDir)
    if (copy / 'U').is_file():
        std = _diagnose(request, os.path.relpath(copy, request.caseDir))
    else:
        std = unavailable(request, 'the Standard field of this Hybrid run was not kept', time='')
    if cancelled():
        raise DiagnosticsCancelled()
    return DiagnosticsResult(request, std, hyb, compare(std, hyb))


# ---------------------------------------------------------------------------
# Reading the request from the open case (GUI thread)
# ---------------------------------------------------------------------------


def requestFromCase(region: str, speedThreshold: Optional[float],
                    hybrid: Optional[bool] = None) -> DiagnosticsRequest:
    """The request for the initial field of ``region`` in the open case.

    ``hybrid`` None reads the method from the case settings (right after an
    Initialize); the panel passes the method of that run on later re-runs."""
    from foamflow.coredb.coredb_reader import CoreDBReader
    from foamflow.coredb.general_db import GeneralDB
    from foamflow.coredb.run_calculation_db import RunCalculationDB
    from foamflow.openfoam import parallel
    from foamflow.openfoam.boundary_conditions.Phi import potentialFlowCommand
    from foamflow.openfoam.file_system import FileSystem
    from foamflow.openfoam.hybrid_init_guard import _resolveTimeName

    caseRoot = Path(FileSystem.caseRoot())
    timeName = _resolveTimeName(caseRoot, RunCalculationDB.getStartTime())
    db = CoreDBReader()  # a read: the reader, not the editable singleton
    regions = [r for r in db.getRegions() if r]
    if hybrid is None:
        hybrid = len(regions) <= 1 and bool(potentialFlowCommand(region))

    deltaT, courantReason = None, ''
    try:
        if GeneralDB.isTimeTransient():
            deltaT = float(db.getValue(RunCalculationDB.RUN_CALCULATION_XPATH
                                       + '/runConditions/timeStepSize'))
        else:
            courantReason = 'steady-state case: there is no physical time step'
    except (LookupError, TypeError, ValueError) as e:
        courantReason = f'the planned time step could not be read ({e})'

    unavailableReason = ''
    try:
        env = parallel.getEnvironment()
        if env.isParallelOn() and any(p.is_dir() for p in caseRoot.glob('processor[0-9]*')):
            unavailableReason = ('the initial field was written to the decomposed case '
                                 '(processor folders); these diagnostics read the '
                                 'reconstructed case only')
    except Exception:
        logger.debug('parallel environment unavailable', exc_info=True)

    return DiagnosticsRequest(str(caseRoot), timeName, region, speedThreshold, deltaT, hybrid,
                              courantReason, unavailableReason)


__all__ = ['DEFAULT_SPEED_THRESHOLD', 'DiagnosticsCancelled', 'DiagnosticsRequest',
           'DiagnosticsResult', 'keepStandardCopy', 'removeStandardCopy', 'requestFromCase',
           'runDiagnostics', 'standardCopyDir', 'unavailable']
