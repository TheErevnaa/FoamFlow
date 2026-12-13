#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Standalone (after-the-run) function-object evaluation on OpenFOAM 13 (W1-A).

One place that turns function-object dictionaries -- as the producers build
them, in the controlDict shape, or in a legacy saved form -- into a
`foamPostProcess -dict` file v13 actually runs, and that runs it.

Measured on OF13 (lane 0.2, `_logs/gfx/of13/standalone/`):

  * the -dict file's TOP LEVEL is the function list: a `functions {}` wrapper
    is read as one function object with no type ("keyword type is undefined");
  * foamPostProcess links no function-object library: without a `libs` entry
    every type is "Unknown function type"; a top-level `libs` list works;
  * `onEnd` is not a v13 time control ("not in enumeration"); `none` is;
  * forces/forceCoeffs live in libforces.so -- v13 has no libforceCoeffs
    (GFX-FU-011) -- and fail with the field library alone.

Contract
--------
Inputs
  functions   {name: foDict} or {'functions': {name: foDict}[, 'libs': [...]]}
  solverModule  OpenFOAM 13 solver module (`-solver`); default: the loaded case
  time        'latest' -> -latestTime | None -> every time | str / list -> -time a,b
  region      None/'' -> default region | name -> -region <name>
  The command is `foamPostProcess -solver <module> <time> [-region r] -dict system/<name>`;
  `-solver` is prepended by `foamflow_core.run.runPostProcessUtility`.

Dictionary (`standaloneFunctionsDict`)
  * direct function-object entries, no `functions {}` wrapper;
  * each entry passed through `V13ControlDictWriter.adjust_function_object`:
    onEnd -> none for executeControl and writeControl, v13 selectors
    (`patch`, `cellZone`, `sampledSurface {}`), forceCoeffs `pitchAxis`, the
    per-FO `libs` rule; `region` and every other execution entry are kept;
  * density made explicit for the solver (FU-012 / D-19, see case_density);
  * one top-level `libs` list: always libfieldFunctionObjects.so, the
    libraries the emitted types need, plus libforces.so for forces/forceCoeffs,
    merged with any already present;
  * idempotent -- feeding the output back in returns an equal dict -- and a
    valid modern entry comes back unchanged.
  Refusals raise `ValueError` subclasses BEFORE anything is written: a name
  `functions`/`libs` used for a function object, a sampled-surface report that
  needs the face flux phi, a density weighting the solver cannot provide.

Output (`StandaloneResult`)
  rc, the dict path, the log path, `freshFiles` (files under postProcessing/
  and the time directories modified by THIS run) and `error`: the first
  `FOAM FATAL` block, else the first `FOAM Warning` block about a function
  object (an unknown type is only a warning and leaves rc 0), bounded to 2000
  characters.  `ok` is rc == 0 and no error.  Whether the expected output
  appeared is the caller's check, against `freshFiles`.
"""
from __future__ import annotations

import asyncio
import contextlib
import os
import re
import time as _time
from dataclasses import dataclass, field
from pathlib import Path

from foamflow.openfoam.function_objects.case_density import (
    CASE, UnsupportedWeighting, caseReferenceDensity, caseSolverModule, isKinematicPressureModule)

FIELD_LIB = 'fieldFunctionObjects'
FORCES_LIB = 'forces'
_FORCES_TYPES = ('forces', 'forceCoeffs')
_DENSITY_INVARIANT_VOL_OPERATIONS = ('average', 'volAverage')
_ERROR_LIMIT = 2000


def _bare(lib) -> str:
    """'"libforces.so"' / 'libforces.so' / 'forces' -> 'forces'."""
    lib = str(lib).strip().strip('"')
    if lib.startswith('lib'):
        lib = lib[3:]
    if lib.endswith('.so'):
        lib = lib[:-3]
    return lib


def _split(functions: dict):
    """(function objects, existing top-level libs) of either accepted shape."""
    if not isinstance(functions, dict):
        raise TypeError('functions must be a dict')
    libs = []
    if isinstance(functions.get('functions'), dict):
        outer = {k: v for k, v in functions.items() if k != 'functions'}
        libs = list(outer.pop('libs', []) or [])
        if outer:
            raise ValueError(f'unexpected entries beside functions{{}}: {sorted(outer)}')
        functions = functions['functions']
    fos = {}
    for name, fo in functions.items():
        if name == 'libs' and not isinstance(fo, dict):
            libs += list(fo or [])
            continue
        if name in ('functions', 'libs'):
            raise ValueError('function object names must not be "functions" or "libs"')
        if not isinstance(fo, dict):
            raise ValueError(f'function object {name!r} is not a dictionary')
        fos[name] = fo
    return fos, libs


def _density(name: str, fo: dict, solverModule, rhoInf) -> dict:
    fo_type = refuseMixtureFields(name, fo, solverModule) or fo.get('type')  # REP-13
    if not isKinematicPressureModule(solverModule):
        return fo
    if fo_type in _FORCES_TYPES and str(fo.get('rho', 'rho')) != 'rhoInf':
        fo = dict(fo)
        fo['rho'] = 'rhoInf'
        if 'rhoInf' not in fo:
            fo['rhoInf'] = float(rhoInf if rhoInf is not None else caseReferenceDensity())
    elif fo_type == 'volFieldValue' and str(fo.get('weightField', '')) == 'rho':
        if str(fo.get('operation')) not in _DENSITY_INVARIANT_VOL_OPERATIONS:
            raise UnsupportedWeighting(
                f'{name}: weighted {fo.get("operation")} needs a rho field, which this solver does not have')
        fo = {k: v for k, v in fo.items() if k != 'weightField'}
    return fo


def _sampledCheck(name: str, fo: dict):
    if fo.get('type') != 'surfaceFieldValue' or 'sampledSurface' not in fo:
        return
    from foamflow.openfoam.function_objects.surface_field_value import UnsupportedSampledWeighting
    weights = [fo.get('weightField')] + list(fo.get('weightFields') or [])
    if 'phi' in weights or 'phi' in list(fo.get('fields') or []):
        raise UnsupportedSampledWeighting(
            f'{name}: phi is a surface field; only vol fields can be sampled onto a cut surface')


def standaloneFunctionsDict(functions: dict, *, solverModule=CASE, rhoInf=None) -> dict:
    """The `foamPostProcess -dict` content for `functions` (see module docstring)."""
    from foamflow.openfoam.system.function_object_libraries import librariesForFunctionObjects
    from foamflow.openfoam.system.writers.control_dict_writers import V13ControlDictWriter

    if solverModule is CASE:
        solverModule = caseSolverModule()
    fos, existing = _split(functions)
    writer = V13ControlDictWriter()

    data = {}
    for name, fo in fos.items():
        fo = writer.adjust_function_object(name, fo)
        fo = _density(name, fo, solverModule, rhoInf)
        _sampledCheck(name, fo)
        data[name] = fo

    types = [fo.get('type') for fo in data.values()]
    wanted = [_bare(lib) for lib in existing] + [FIELD_LIB] + list(librariesForFunctionObjects(types))
    if any(t in _FORCES_TYPES for t in types):
        wanted.append(FORCES_LIB)
    libs = list(dict.fromkeys(lib for lib in wanted if lib))
    if libs:
        data['libs'] = [f'"lib{lib}.so"' for lib in libs]
    return data


def standaloneCommandArgs(dictPath, time='latest', region=None) -> list[str]:
    """foamPostProcess arguments after `-solver <module>`."""
    args = []
    if time == 'latest':
        args.append('-latestTime')
    elif time is not None:
        times = [time] if isinstance(time, (str, int, float)) else list(time)
        args += ['-time', ','.join(str(t) for t in times)]
    if region:
        args += ['-region', str(region)]
    args += ['-dict', Path(dictPath).as_posix()]
    return args


_FATAL = re.compile(r'FOAM FATAL')
_WARNING = re.compile(r'FOAM Warning')


_ABOUT_A_FUNCTION_OBJECT = re.compile(r'function\s*object|function type', re.IGNORECASE)


def firstError(log: str):
    """The first FATAL block, else the first Warning block ABOUT A FUNCTION
    OBJECT, of a solver log. Other warnings (a mesh's clashing patchGroup, say)
    are not this run's error: counting them failed every report on such a mesh."""
    lines = log.splitlines()
    for pattern in (_FATAL, _WARNING):
        for i, line in enumerate(lines):
            if pattern.search(line):
                block = []
                for nxt in lines[i:i + 40]:
                    if block and not nxt.strip() and len(block) > 3:
                        break
                    block.append(nxt)
                text = '\n'.join(block)
                if pattern is _WARNING and not _ABOUT_A_FUNCTION_OBJECT.search(text):
                    continue
                return text[:_ERROR_LIMIT]
    return None


def freshFiles(caseRoot, since: float) -> list[Path]:
    """Result files (postProcessing/ and time directories) modified at or after `since`."""
    root = Path(caseRoot)
    out = []
    for top in root.iterdir() if root.is_dir() else []:
        if not top.is_dir():
            continue
        if top.name != 'postProcessing':
            try:
                float(top.name)
            except ValueError:
                continue
        for p in top.rglob('*'):
            try:
                if p.is_file() and p.stat().st_mtime >= since:
                    out.append(p)
            except OSError:
                continue
    return sorted(out)


@dataclass
class StandaloneResult:
    rc: int
    dictPath: Path
    logPath: Path | None = None
    freshFiles: list = field(default_factory=list)
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.rc == 0 and self.error is None


def writeStandaloneDict(caseRoot, name: str, functions: dict, **kwargs) -> Path:
    """Write `system/<name>` and return its path (raises before writing on a refusal)."""
    from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile
    data = standaloneFunctionsDict(functions, **kwargs)
    dictFile = DictionaryFile(Path(caseRoot), DictionaryFile.systemLocation(DictionaryFile), name, data=data)
    dictFile.write()
    return dictFile.fullPath()


async def runStandalone(caseRoot, name: str, functions: dict, *, parallel, time='latest', region=None,
                        solverModule=CASE, rhoInf=None, keepDict=False, onProcess=None) -> StandaloneResult:
    """Write the dict, run foamPostProcess on it, report per the module contract.

    Cancellation (G18): cancelling the awaiting task terminates the child
    process (then kills it after ``TERMINATE_GRACE_S``) before the
    ``CancelledError`` propagates, so no foamPostProcess outlives its caller.
    ``onProcess(terminate)`` receives a callable that does the same from
    outside the task (an API job's cancel hook)."""
    from foamflow_core.run import runPostProcessUtility

    caseRoot = Path(caseRoot)
    dictPath = writeStandaloneDict(caseRoot, name, functions, solverModule=solverModule, rhoInf=rhoInf)
    logPath = caseRoot / f'log.{name}'
    started = _time.time() - 1.0  # file-system mtime granularity
    try:
        with open(logPath, 'wb') as log:
            proc = await runPostProcessUtility(
                *standaloneCommandArgs(os.path.relpath(dictPath, caseRoot), time, region),
                parallel=parallel, cwd=caseRoot, stdout=log, stderr=log)
            if onProcess is not None:
                onProcess(lambda: terminateProcess(proc))
            try:
                rc = await proc.wait()
            except asyncio.CancelledError:
                await _terminateAndReap(proc)
                raise
    finally:
        if not keepDict:
            dictPath.unlink(missing_ok=True)
    text = logPath.read_text(encoding='utf-8', errors='replace') if logPath.exists() else ''
    fresh = [p for p in freshFiles(caseRoot, started) if p != logPath]
    return StandaloneResult(rc=rc, dictPath=dictPath, logPath=logPath, freshFiles=fresh, error=firstError(text))


# ---------------------------------------------------------------------------
# Cancellation (W4 G18): terminate, wait a grace period, then kill.
# ---------------------------------------------------------------------------
TERMINATE_GRACE_S = 5.0


def terminateProcess(proc) -> bool:
    """Ask a running child to stop; True if it was still running."""
    if proc is None or proc.returncode is not None:
        return False
    try:
        proc.terminate()
    except ProcessLookupError:
        return False
    return True


async def _terminateAndReap(proc, grace: float = None) -> None:
    grace = TERMINATE_GRACE_S if grace is None else grace
    if not terminateProcess(proc):
        return
    try:
        await asyncio.shield(asyncio.wait_for(proc.wait(), grace))
    except (asyncio.TimeoutError, asyncio.CancelledError):
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        with contextlib.suppress(Exception):
            await asyncio.shield(asyncio.wait_for(proc.wait(), grace))


# ---------------------------------------------------------------------------
# Frozen-flow cases (W4 MON-EXPR P-RMEX-16): a case whose solver is
# `functions` has its flow fields only at the start time, so foamPostProcess
# must not construct the flow solver (-solver); it loads exactly ``fields``.
# ---------------------------------------------------------------------------
async def runStandaloneWithoutSolver(caseRoot, name: str, functions: dict, *, parallel, time='latest',
                                     region=None, fields=()) -> StandaloneResult:
    """Like :func:`runStandalone` but without ``-solver``; ``-fields`` lists what the FOs read."""
    from foamflow_core.run import runParallelUtility

    caseRoot = Path(caseRoot)
    dictPath = writeStandaloneDict(caseRoot, name, functions, solverModule=None)
    logPath = caseRoot / f'log.{name}'
    started = _time.time() - 1.0  # file-system mtime granularity
    args = standaloneCommandArgs(os.path.relpath(dictPath, caseRoot), time, region)
    if fields:
        args += ['-fields', '(' + ' '.join(fields) + ')']
    try:
        with open(logPath, 'wb') as log:
            proc = await runParallelUtility('foamPostProcess', *args, parallel=parallel, cwd=caseRoot,
                                            stdout=log, stderr=log)
            try:
                rc = await proc.wait()
            except asyncio.CancelledError:
                await _terminateAndReap(proc)
                raise
    finally:
        dictPath.unlink(missing_ok=True)
    text = logPath.read_text(encoding='utf-8', errors='replace') if logPath.exists() else ''
    fresh = [p for p in freshFiles(caseRoot, started) if p != logPath]
    return StandaloneResult(rc=rc, dictPath=dictPath, logPath=logPath, freshFiles=fresh, error=firstError(text))


from foamflow.openfoam.function_objects.case_density import refuseMixtureFields  # noqa: E402  REP-13
