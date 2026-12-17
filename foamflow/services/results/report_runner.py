# -*- coding: utf-8 -*-
"""One compute path for the Results report dialogs (graphics fix plan W2-A).

The surface, volume, point, flux and function-object report dialogs used to
write ``{'functions': {...}}`` with the producers' raw ``onEnd`` time controls
through ``FoDict`` and run ``foamPostProcess`` with its output thrown away, so
on OpenFOAM 13 every Compute failed with a bare "Computing failed" and a
``0`` (GFX-020 / GFX-021), and the function-object report never read what the
function object wrote (GFX-027).

``runReport`` runs the dict through the shared standalone contract
(``foamflow.openfoam.post_processing.standalone.runStandalone``: direct
function-object entries, v13 time controls, the top-level ``libs``), then:

* reads ONLY files that THIS run wrote under the requested function object's
  own ``postProcessing/[<region>/]<foName>/`` directory (``freshFiles``), so a
  stale file from an earlier run can never be shown as the answer;
* parses every time-series file with the W2-B parser contract
  (``readPostFile``); a file that is not a time series is listed, not dropped;
* raises ``ReportError`` with a bounded, actionable message -- the refusal,
  the first ``FOAM FATAL`` / ``FOAM Warning`` block, the log tail, or "no
  output" -- instead of returning a number for a failed computation;
* always cleans up in ``finally``: the temporary dict (``runStandalone``),
  the ``log.<name>`` file, and every ``postProcessing`` directory a function
  object of this report created (directories that existed before are left
  alone); fields written into time directories are announced to the results
  service (``fields_written``) so cached reader blocks are refreshed.
"""
from __future__ import annotations

import logging
import math
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from foamflow.base.field_files import hasField

logger = logging.getLogger(__name__)

_MESSAGE_LIMIT = 2000
_LOG_TAIL_LINES = 25


class ReportError(RuntimeError):
    """A report computation that produced no usable value; the message says why."""


@dataclass
class ReportOutput:
    """What one report run wrote, read before its temporary files were removed.

    ``frames``         {'<time>/<file>': DataFrame} for each time-series file of
                       the requested function object
    ``tables``         {'<time>/<file>': (columns, rows)} for per-patch tables
                       (yPlus.dat, wallShearStress.dat): the rows of the LAST time,
                       label column first, numbers as float, vectors as text
    ``unread``         {'<time>/<file>': reason} for its files that are neither
    ``writtenFields``  ['<time>/<field>'] fresh files in the case time directories
    """
    foName: str
    frames: dict = field(default_factory=dict)
    tables: dict = field(default_factory=dict)
    unread: dict = field(default_factory=dict)
    writtenFields: list = field(default_factory=list)
    # FF-0814: {'<time>/<file>': {time: rows}} of each per-patch table at EVERY time it holds (``tables`` keeps
    # the last time only), so an over-time report of a per-patch quantity has its series
    tableTimes: dict = field(default_factory=dict)

    def frame(self, fileName: str) -> pd.DataFrame:
        """The parsed frame of the requested file (e.g. 'surfaceFieldValue.dat')."""
        for rel, df in self.frames.items():
            if Path(rel).name == fileName:
                return df
        if any(Path(rel).name == fileName for rel in self.unread):
            rel = next(rel for rel in self.unread if Path(rel).name == fileName)
            raise ReportError(f'{self.foName}: {rel} could not be read: {self.unread[rel]}')
        written = ', '.join(sorted(self.frames) + sorted(self.unread)) or 'nothing'
        raise ReportError(f'{self.foName} did not write {fileName} (it wrote {written}).')

    def lastRow(self, fileName: str) -> pd.Series:
        """The last data row of ``fileName``; ReportError when it has none."""
        df = self.frame(fileName)
        if df.empty:
            raise ReportError(
                f'{self.foName} wrote {fileName} without any data row. OpenFOAM evaluated the '
                f'function object but produced no value -- check that the field exists at the '
                f'latest time and that the selected surface/zone/point is inside the mesh.')
        return df.iloc[-1]


def firstValue(row: pd.Series) -> float:
    """The first value column of a report row, as a float."""
    if row.empty:
        raise ReportError('the report row has no value column')
    return float(row.iloc[0])


def formatValue(value) -> str:
    """Display text for a report number (9 significant digits, like the export default)."""
    if value is None:
        return ''
    try:
        value = float(value)
    except (TypeError, ValueError):
        return str(value)
    if math.isnan(value):
        return 'nan'
    return f'{value:.9g}'


def boundedText(text: str, limit: int = _MESSAGE_LIMIT) -> str:
    text = (text or '').strip()
    return text if len(text) <= limit else text[:limit] + '\n...'


def errorText(error: BaseException) -> str:
    """The bounded message a dialog shows for a failed Compute.

    A ReportError already says what went wrong; anything else is unexpected and
    is named by its type, so an exception with an empty message (a bare
    AssertionError) never shows an empty box.
    """
    if isinstance(error, ReportError):
        return boundedText(str(error))
    return boundedText(f'{type(error).__name__}: {error}'.rstrip(': '))


def _failureMessage(result) -> str:
    if result.error:
        detail = result.error
    else:
        tail = ''
        try:
            if result.logPath is not None and Path(result.logPath).exists():
                lines = Path(result.logPath).read_text(encoding='utf-8', errors='replace').splitlines()
                tail = '\n'.join(lines[-_LOG_TAIL_LINES:])
        except OSError:
            tail = ''
        detail = tail or 'no output'
    return boundedText(f'foamPostProcess exit code {result.rc}.\n{detail}')


def _outputDirs(ppRoot: Path) -> set:
    """postProcessing/<x> and postProcessing/<x>/<y> directories that exist now."""
    from foamflow.services.results import result_files   # W3-B
    return result_files.output_dirs(ppRoot)


def _foDir(path: Path, ppRoot: Path, names) -> tuple | None:
    """(function-object output dir, path below it) when ``path`` is under one of ``names``."""
    try:
        parts = path.relative_to(ppRoot).parts
    except ValueError:
        return None
    for depth in (0, 1):      # postProcessing/<fo>/... or postProcessing/<region>/<fo>/...
        if len(parts) > depth + 1 and parts[depth] in names:
            return ppRoot.joinpath(*parts[:depth + 1]), '/'.join(parts[depth + 1:])
    return None


def _isTime(name: str) -> bool:
    try:
        float(name)
        return True
    except ValueError:
        return False


def _cell(token: str):
    try:
        return float(token)
    except ValueError:
        return token


def readTableFile(path):
    """(columns, rows) of a tab-separated per-patch table at its last time, or None.

    OpenFOAM's yPlus/wallShearStress files carry one row per patch per time:
    ``# Time<TAB>patch<TAB>min<TAB>max...``.  The Time column is dropped, the
    rows of the last time are returned.
    """
    try:
        text = Path(path).read_text(encoding='utf-8', errors='replace')
    except OSError:
        return None
    header = None
    rows = []
    for line in text.splitlines():
        if line.startswith('#'):
            body = line[1:].strip()
            if body.split('\t')[0].strip() == 'Time':
                header = [c.strip() for c in body.split('\t') if c.strip()]
            continue
        if not line.strip() or header is None:
            continue
        cells = [c.strip() for c in line.split('\t') if c.strip()]
        if len(cells) != len(header):
            return None
        rows.append(cells)
    if header is None or len(header) < 3 or not rows:
        return None
    lastTime = rows[-1][0]
    last = [[_cell(c) for c in row[1:]] for row in rows if row[0] == lastTime]
    return header[1:], last


def readTableTimes(path) -> dict:
    """FF-0814: {time: rows} of a per-patch table at every time it holds (rows as readTableFile gives them),
    or {} when it is not such a table."""
    try:
        text = Path(path).read_text(encoding='utf-8', errors='replace')
    except OSError:
        return {}
    header, out = None, {}
    for line in text.splitlines():
        if line.startswith('#'):
            body = line[1:].strip()
            if body.split('\t')[0].strip() == 'Time':
                header = [c.strip() for c in body.split('\t') if c.strip()]
            continue
        if not line.strip() or header is None:
            continue
        cells = [c.strip() for c in line.split('\t') if c.strip()]
        if len(cells) != len(header):
            return {}
        try:
            t = float(cells[0])
        except ValueError:
            return {}
        out.setdefault(t, []).append([_cell(c) for c in cells[1:]])
    return out if header is not None and len(header) >= 3 else {}


def collectOutput(caseRoot: Path, foName: str, freshFiles) -> ReportOutput:
    """Read the fresh files of ``foName`` into a ReportOutput (no cleanup)."""
    from foamflow.openfoam.post_processing.post_file_reader import isPerPatchTable, readPostFile

    caseRoot = Path(caseRoot)
    ppRoot = caseRoot / 'postProcessing'
    output = ReportOutput(foName)
    for path in freshFiles:
        path = Path(path)
        owned = _foDir(path, ppRoot, (foName,))
        if owned is not None:
            rel = owned[1]
            try:
                if isPerPatchTable(path):      # FF-1114e: readPostFile folds patches into columns; reports keep rows
                    raise ValueError('a per-patch table')
                output.frames[rel] = readPostFile(path)
            except Exception as e:     # a per-patch table, raw/xy/vtk, or malformed
                table = readTableFile(path) or readProfileFile(path)    # FU-027: .xy profile
                if table is not None:
                    output.tables[rel] = table
                    series = readTableTimes(path)                      # FF-0814
                    if series:
                        output.tableTimes[rel] = series
                else:
                    output.unread[rel] = boundedText(str(e), 300)
            continue
        try:
            parts = path.relative_to(caseRoot).parts
        except ValueError:
            continue
        if len(parts) >= 2 and _isTime(parts[0]):
            output.writtenFields.append('/'.join(parts))
    output.writtenFields.sort()
    return output


def _cleanup(caseRoot: Path, result, names, before: set):
    ppRoot = Path(caseRoot) / 'postProcessing'
    if result is not None and result.logPath is not None:
        try:
            Path(result.logPath).unlink(missing_ok=True)
        except OSError:
            logger.warning('could not remove %s', result.logPath, exc_info=True)
    if result is None:
        # G18: a cancelled (or crashed) run has no freshFiles list; remove the
        # directories of this run's own function objects that did not exist before.
        for directory in sorted(_outputDirs(ppRoot) - set(before)):
            if directory.name in names and directory.is_dir():
                shutil.rmtree(directory, ignore_errors=True)
        return
    created = set()
    for path in result.freshFiles:
        owned = _foDir(Path(path), ppRoot, names)
        if owned is not None and owned[0] not in before:
            created.add(owned[0])
    for directory in sorted(created):
        shutil.rmtree(directory, ignore_errors=True)
        parent = directory.parent
        if parent != ppRoot and parent not in before:
            try:
                parent.rmdir()    # an emptied region directory this run created
            except OSError:
                pass


def _announceFields(writtenFields):
    if not writtenFields:
        return
    times = sorted({rel.split('/', 1)[0] for rel in writtenFields}, key=float)
    try:
        from foamflow.services.results.results_service import ResultsService
        ResultsService.instance().fields_written(times, 'report fields written')
    except Exception:
        logger.exception('results invalidation after a report failed')


async def runReport(functions: dict, foName: str, *, time='latest', region=None,
                    requireOutput: bool = True) -> ReportOutput:
    """Run ``functions`` once and return what ``foName`` wrote (module docstring).

    ``functions`` are the function objects in any shape ``standaloneFunctionsDict``
    accepts; ``foName`` is the one whose output is the report.
    """
    outputs = await runReports(functions, [foName], time=time, region=region,
                               requireOutput=requireOutput)
    return outputs[foName]


def _hasOutput(output: ReportOutput) -> bool:
    return bool(output.frames or output.tables or output.unread or output.writtenFields)


async def runReports(functions: dict, foNames, *, time='latest', region=None,
                     requireOutput: bool = True, receipt: dict | None = None, onProcess=None) -> dict:
    """Run ``functions`` once; {foName: ReportOutput} for each of ``foNames``.

    One foamPostProcess run serves several reports (the flux report's one
    surfaceFieldValue per boundary).  A failed run raises ReportError; with
    ``requireOutput`` a run in which NONE of ``foNames`` wrote anything raises
    too, and a single name without output is left for the caller to name
    (``ReportOutput.frame`` says what it wrote).

    ``receipt`` (W4 REP-11), when given, is filled before the cleanup with the
    ``command``, ``exit_code``, ``log_tail`` and the run's fresh ``files`` with
    their ``sha256`` (case-relative posix paths).  ``onProcess`` is handed to
    ``runStandalone`` (an API job's cancel hook receives the terminate, G18).
    """
    from foamflow.openfoam import parallel
    from foamflow.openfoam.post_processing.standalone import runStandalone
    from foamflow.services.workflow_api_facade import WorkflowAPIFacade

    foNames = list(foNames)
    caseRoot = Path(WorkflowAPIFacade.caseRoot())
    names = set((functions.get('functions') if isinstance(functions.get('functions'), dict)
                 else functions).keys()) | set(foNames)
    before = _outputDirs(caseRoot / 'postProcessing')
    result = None
    outputs = {}
    try:
        try:
            extra = {} if onProcess is None else {'onProcess': onProcess}
            result = await runStandalone(caseRoot, foNames[0], functions, parallel=parallel.getEnvironment(),
                                         time=time, region=region, **extra)
        except ValueError as e:      # a refusal, raised before anything is written
            raise ReportError(boundedText(str(e))) from e
        if receipt is not None:
            _fillReceipt(receipt, caseRoot, foNames[0], result, time, region)
        outputs = {name: collectOutput(caseRoot, name, result.freshFiles) for name in foNames}
        if not result.ok:
            raise ReportError(_failureMessage(result))
        if requireOutput and not any(_hasOutput(o) for o in outputs.values()):
            raise ReportError(boundedText(
                f'OpenFOAM finished without writing any output for {", ".join(foNames)}.\n'
                + _failureMessage(result)))
        return outputs
    finally:
        _cleanup(caseRoot, result, names, before)
        written = sorted({f for o in outputs.values() for f in o.writtenFields})
        _announceFields(written)


def readProfileFile(path):
    """(columns, rows) of a raw ``.xy`` profile, or None (GFX-FU-027).

    OpenFOAM 13 cutLayerAverage (``setFormat raw``) writes
    ``<time>/cutLayerAverage.xy``: one header line ``# distance x y z thickness
    <fields...>`` and one whitespace-separated row per point, with no Time
    column.  Every row is returned, the first column (the distance) as the row
    label; a row that does not match the header or is not numeric makes the
    file unreadable (None), so it is listed, never half-read.
    """
    path = Path(path)
    if path.suffix != '.xy':
        return None
    try:
        text = path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return None
    header = None
    rows = []
    for line in text.splitlines():
        if not line.strip():
            continue
        if line.startswith('#'):
            if not rows:
                header = line[1:].split()
            continue
        if header is None:
            return None
        cells = line.split()
        if len(cells) != len(header):
            return None
        try:
            rows.append([float(cell) for cell in cells])
        except ValueError:
            return None
    if header is None or len(header) < 2 or header[0] == 'Time' or not rows:
        return None
    return header, rows


# ---------------------------------------------------------------------------
# W4 REP: the API's receipt and export writer (services/results_api/reports.py)
def _receiptSolverArgs(args: list) -> list:
    """The ``-solver <module>`` that foamflow_core.run.runPostProcessUtility prepends
    on v13 (the region's own module first), so the receipt names the command run."""
    try:
        from foamflow_core.run import _regionSolverModule, get_solver_backend
        if get_solver_backend() != 'openfoam_v13':
            return []
        from foamflow.openfoam.solver import findSolver
        module = _regionSolverModule(args) or findSolver().solver_module
    except Exception:   # no solver resolvable: the run itself omits -solver too
        logger.debug('receipt: no solver module', exc_info=True)
        return []
    return ['-solver', str(module)] if module else []


def _fillReceipt(receipt: dict, caseRoot: Path, name: str, result, time, region) -> None:
    import hashlib
    import os
    from foamflow.openfoam.post_processing.standalone import standaloneCommandArgs
    try:
        args = [str(a) for a in standaloneCommandArgs(os.path.relpath(result.dictPath, caseRoot), time, region)]
        receipt['command'] = ' '.join(['foamPostProcess'] + _receiptSolverArgs(args) + args)
    except Exception:
        receipt['command'] = f'foamPostProcess (standalone dict {name})'
    receipt['exit_code'] = result.rc
    log = ''
    if result.logPath is not None and Path(result.logPath).exists():
        log = Path(result.logPath).read_text(encoding='utf-8', errors='replace')
    receipt['log_tail'] = log[-4096:]
    files, shas = [], {}
    for p in result.freshFiles:
        p = Path(p)
        try:
            rel = p.relative_to(caseRoot).as_posix()
        except ValueError:
            rel = p.as_posix()
        files.append(rel)
        try:
            shas[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
        except OSError:
            shas[rel] = ''
    receipt['files'] = files
    receipt['sha256'] = shas


def writeTextFile(path, text: str) -> bytes:
    """Write ``text`` (UTF-8) to ``path`` through a temp file + ``os.replace``;
    the old file is untouched on failure.  Returns the bytes written."""
    import os
    import tempfile
    path = Path(path)
    payload = text.encode('utf-8')
    fd, tmp = tempfile.mkstemp(prefix=f'.{path.name}.', suffix='.tmp', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(payload)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return payload


# ---------------------------------------------------------------------------
# W4 REP (S-OVR): helper function objects leave no fields in the case.
#
# A component or magnitude quantity plans a helper (``components`` / ``mag``)
# whose result the report's surfaceFieldValue / volFieldValue / probes reads.
# foamPostProcess writes every function object's fields in post-processing
# mode whatever its writeControl, so a "Velocity X" report left Ux/Uy/Uz (and
# mag(U)) in the time directory and announced them (fields_written -> a TIMES
# invalidation of the very time the report read), and the API delivered its
# own result as stale (A4, CAR-W4-CAVITY-MT).  When every reported function
# object only READS fields, the fresh time-directory files are by-products: the
# ones this run created are removed, none is announced.  A run that reports a
# field-writing function object (functionObject kind, collateral) is unchanged.
import contextvars as _contextvars  # noqa: E402

READING_FO_TYPES = frozenset({'surfaceFieldValue', 'volFieldValue', 'probes', 'patchProbes',
                              'forces', 'forceCoeffs', 'fieldMinMax'})
_w4ByproductRun = _contextvars.ContextVar('_w4ByproductRun', default=None)
_runReportsWritingFields = runReports
_announceFieldsAlways = _announceFields


def _reportsOnlyRead(functions: dict, foNames) -> bool:
    entries = functions.get('functions') if isinstance(functions.get('functions'), dict) else functions
    types = [str((entries.get(n) or {}).get('type', '')) for n in foNames]
    return bool(types) and all(t in READING_FO_TYPES for t in types)


def _timeDirFiles(caseRoot: Path) -> set:
    """'<time>/<file>' and '<time>/<region>/<file>' that exist now."""
    found = set()
    try:
        for timeDir in caseRoot.iterdir():
            if not (timeDir.is_dir() and _isTime(timeDir.name)):
                continue
            for p in timeDir.iterdir():
                if p.is_file():
                    found.add(f'{timeDir.name}/{p.name}')
                elif p.is_dir() and p.name != 'uniform':
                    found.update(f'{timeDir.name}/{p.name}/{q.name}' for q in p.iterdir() if q.is_file())
    except OSError:
        logger.debug('time directory listing failed', exc_info=True)
    return found


def _announceFields(writtenFields):
    run = _w4ByproductRun.get()
    if run is None:
        return _announceFieldsAlways(writtenFields)
    caseRoot, existed = run
    for rel in writtenFields or ():
        if rel not in existed:
            try:
                (caseRoot / rel).unlink(missing_ok=True)
            except OSError:
                logger.warning('could not remove the helper field %s', rel, exc_info=True)
    return None


async def runReports(functions: dict, foNames, *, time='latest', region=None,
                     requireOutput: bool = True, receipt: dict | None = None, onProcess=None) -> dict:
    kwargs = dict(time=time, region=region, requireOutput=requireOutput, receipt=receipt, onProcess=onProcess)
    foNames = list(foNames)
    if not _reportsOnlyRead(functions, foNames):
        return await _runReportsWritingFields(functions, foNames, **kwargs)
    from foamflow.services.workflow_api_facade import WorkflowAPIFacade
    caseRoot = Path(WorkflowAPIFacade.caseRoot())
    token = _w4ByproductRun.set((caseRoot, _timeDirFiles(caseRoot)))
    try:
        return await _runReportsWritingFields(functions, foNames, **kwargs)
    finally:
        _w4ByproductRun.reset(token)


runReports.__doc__ = _runReportsWritingFields.__doc__


# ---------------------------------------------------------------------------
# W4 REP (S-OVR): a report job's own field writes are announced after it is
# delivered.  A functionObject report such as wallShearStress WRITES its field
# at the time it reads; the announcement (TIMES <t>) intersected the job's read
# times and results().reports.compute delivered its own result as stale (A4,
# CAR-W4-CAVITY-MT).  While ``_w4HeldAnnouncements`` holds a list, this run's
# announcements are collected there; the caller announces them once its job
# has been judged (``announceHeld``).  Writes by anyone else still reach the
# results service at once and still make the job stale.
_w4HeldAnnouncements = _contextvars.ContextVar('_w4HeldAnnouncements', default=None)
_announceFieldsRemovingByproducts = _announceFields


def _announceFields(writtenFields):
    held = _w4HeldAnnouncements.get()
    if held is None or _w4ByproductRun.get() is not None:
        return _announceFieldsRemovingByproducts(writtenFields)
    held.extend(writtenFields or ())
    return None


def announceHeld(held):
    """Announce the fields a held run wrote (no-op when it wrote none)."""
    if held:
        _announceFieldsAlways(list(held))


# ---------------------------------------------------------------------------
# W4 REP (S-OVR): region-qualified reports run on their region's mesh.
#
# No caller passes ``region`` (the API's compute, the Classic dialogs, the
# inline form); the planners put ``region <name>`` into each function object
# instead.  On a multi-region case foamPostProcess then reads only the default
# mesh and every such function object aborts ("request for objectRegistry
# fluid from objectRegistry case failed ... 1(region0)", A4 on
# CAR-W4-MR-SPHERE).  With no explicit region, the function objects are grouped
# by their own ``region`` entry and each group runs with ``-region <name>``
# (which also selects the region's own -solver module).  Single-region cases and
# function objects without a region entry run exactly as before.
_runReportsOnOneMesh = runReports


def _entries(functions: dict) -> dict:
    return functions.get('functions') if isinstance(functions.get('functions'), dict) else functions


def _regionGroups(functions: dict) -> dict:
    groups = {}
    for name, body in _entries(functions).items():
        rname = str((body or {}).get('region') or '') if isinstance(body, dict) else ''
        groups.setdefault(rname, []).append(name)
    return groups


def _isMultiRegion() -> bool:
    try:
        from foamflow.coredb.region_db import RegionDB
        return bool(RegionDB.isMultiRegion())
    except Exception:
        logger.debug('region lookup failed; running on the default mesh', exc_info=True)
        return False


async def runReports(functions: dict, foNames, *, time='latest', region=None,
                     requireOutput: bool = True, receipt: dict | None = None, onProcess=None) -> dict:
    kwargs = dict(time=time, requireOutput=requireOutput, receipt=receipt, onProcess=onProcess)
    foNames = list(foNames)
    if region is not None or not _isMultiRegion():
        return await _runReportsOnOneMesh(functions, foNames, region=region, **kwargs)
    groups = _regionGroups(functions)
    if len(groups) == 1:
        (rname,) = groups
        return await _runReportsOnOneMesh(functions, foNames, region=rname or None, **kwargs)
    # Several regions: one run per region.  A region whose run fails or writes
    # nothing (a solid has no phi) leaves its names without output -- the
    # caller shows them failed -- and the other regions stand; only a run in
    # which NO region produced output raises, as the single run did.
    entries = _entries(functions)
    kwargs['requireOutput'] = False
    outputs, errors = {}, []
    for rname, names in groups.items():
        wanted = [n for n in foNames if n in names]
        if not wanted:
            continue
        sub = {n: entries[n] for n in names}
        if entries is not functions:
            sub = dict(functions, functions=sub)
        try:
            outputs.update(await _runReportsOnOneMesh(sub, wanted, region=rname or None, **kwargs))
        except ReportError as e:
            errors.append(f'{rname or "default"}: {e}')
            logger.warning('report run on region %s failed: %s', rname, e)
            from foamflow.services.workflow_api_facade import WorkflowAPIFacade
            caseRoot = Path(WorkflowAPIFacade.caseRoot())
            outputs.update({n: collectOutput(caseRoot, n, []) for n in wanted})
    if not any(_hasOutput(o) for o in outputs.values()) and (requireOutput or len(errors) == len(
            [r for r, ns in groups.items() if any(n in ns for n in foNames)])):
        raise ReportError(boundedText('No region wrote output for ' + ', '.join(foNames)
                                      + ('. ' + ' | '.join(errors) if errors else '.')))
    return outputs


runReports.__doc__ = _runReportsOnOneMesh.__doc__


# ---------------------------------------------------------------------------
# W4 REP (S-OVR): a report at a written time reports the field AS WRITTEN.
#
# foamPostProcess with `-solver` constructs the solver module first; on a p_rgh
# module (isothermalFluid without hydrostaticInitialisation) that resets
# p_rgh = p - rho*gh - pRef, so a p_rgh report differed from the p_rgh file
# Graphics and Plots read (A4, CAR-CMP-BUOY, 23 of 55 rows).  A run whose
# function objects only READ fields now runs without `-solver`
# (foamflow_core.run.postProcessReadFields): foamPostProcess reads the
# `-fields` list and each function object's fields() from the time
# directories.  The v13 source decides which types qualify:
#
#   type                          v13 fields()            mode
#   surfaceFieldValue/volFieldValue fields_ (fieldValueI.H) FILE; weightField(s)
#                                  are looked up, not declared -> added to -fields
#   probes / patchProbes           fields_ (probes.C)       FILE
#   fieldMinMax (our coded FO)     codeFields = fields      FILE
#   mag / components / vorticity / Q  fieldName_ (fieldExpression)  FILE
#   forces / forceCoeffs           none; viscous force needs the momentum
#                                  transport model          SOLVER
#   wallShearStress / wallHeatFlux / yPlus / wallHeatTransferCoeff
#                                  wordList::null(); need the momentum /
#                                  thermophysical transport  SOLVER
#   MachNo, pressure, expressions, anything else             SOLVER
#
# A FILE run also needs every field it reads on disk at every time it runs
# (a weightField rho on a rhoConst solid is not written): otherwise the run
# keeps `-solver`.  A run that keeps `-solver` on a p_rgh case and reads
# p_rgh is refused: it would report the re-initialised p_rgh, not the file.
FILE_READ_FO_TYPES = frozenset({'surfaceFieldValue', 'volFieldValue', 'probes', 'patchProbes',
                                'fieldMinMax', 'mag', 'components', 'vorticity', 'Q'})
_FIELD_EXPRESSION_DEFAULT = {'vorticity': 'U', 'Q': 'U'}
_runReportsWithSolver = _runReportsOnOneMesh


def _foFieldsRead(name: str, fo: dict) -> list | None:
    """Every field ``fo`` reads (fields, weight fields, the expression's field);
    None when its type is not a FILE type (see the table above)."""
    fo_type = str(fo.get('type', ''))
    if fo_type not in FILE_READ_FO_TYPES:
        return None
    if fo_type in ('volFieldValue', 'surfaceFieldValue'):
        try:   # the dict the run writes: a kinematic module drops weightField rho
            from foamflow.openfoam.post_processing.standalone import _density, caseSolverModule
            fo = _density(name, fo, caseSolverModule(), 1.0)
        except Exception:
            logger.debug('report %s: density adjustment not resolvable', name, exc_info=True)
    fields = fo.get('fields')
    out = [fields] if isinstance(fields, str) else list(fields or [])
    if fo_type in ('volFieldValue', 'surfaceFieldValue'):
        if fo.get('weightField'):
            out.append(fo['weightField'])
        weights = fo.get('weightFields')
        out += [weights] if isinstance(weights, str) else list(weights or [])
    if fo_type in ('mag', 'components', 'vorticity', 'Q'):
        out.append(fo.get('field') or _FIELD_EXPRESSION_DEFAULT.get(fo_type))
    out = [str(f) for f in out if f]
    return out if out else None


_COMPONENT_SUFFIXES = ('x', 'y', 'z', 'xx', 'xy', 'xz', 'yx', 'yy', 'yz', 'zx', 'zy', 'zz')


def _foFieldsProduced(fo: dict) -> set:
    """The fields a fieldExpression function object computes in the run (a later
    function object reads them from the registry, not from a file)."""
    fo_type = str(fo.get('type', ''))
    source = str(fo.get('field') or _FIELD_EXPRESSION_DEFAULT.get(fo_type, ''))
    if fo_type == 'components':
        return {source + s for s in _COMPONENT_SUFFIXES}
    if fo_type == 'mag':
        return {str(fo.get('result') or f'mag({source})')}
    if fo_type in ('vorticity', 'Q'):
        return {str(fo.get('result') or fo_type)}
    return set()


def _runTimes(root: Path, time) -> list:
    """The time directories under ``root`` the run reads (None: unresolvable)."""
    try:
        dirs = [p.name for p in root.iterdir() if p.is_dir() and _isTime(p.name)]
    except OSError:
        return None
    if not dirs:
        return None
    if time == 'latest':
        return [max(dirs, key=float)]
    if time is None:
        return sorted(dirs, key=float)
    wanted = [time] if isinstance(time, (str, int, float)) else list(time)
    out = []
    for t in wanted:
        match = [d for d in dirs if math.isclose(float(d), float(t), rel_tol=1e-9, abs_tol=1e-12)]
        if not match:
            return None
        out.append(match[0])
    return out


def fileReadFields(functions: dict, foNames, *, time='latest', region=None, caseRoot=None,
                   np: int = 1) -> list | None:
    """The `-fields` list when this run can read every field from the files
    (no `-solver`), else None.  Pure: it reads only the case's directory names."""
    entries = _entries(functions)
    fields = []
    produced = set()
    regions = set()
    for name, fo in entries.items():
        if not isinstance(fo, dict):
            return None
        read = _foFieldsRead(name, fo)
        if read is None:
            return None
        fields += [f for f in read if f not in produced]
        produced |= _foFieldsProduced(fo)
        regions.add(str(region or fo.get('region') or ''))
    if not fields or len(regions) != 1:
        return None
    (regionName,) = regions
    if caseRoot is None:
        from foamflow.services.workflow_api_facade import WorkflowAPIFacade
        caseRoot = WorkflowAPIFacade.caseRoot()
    root = Path(caseRoot) / ('processor0' if np > 1 else '')
    times = _runTimes(root, time)
    if not times:
        return None
    fields = list(dict.fromkeys(fields))
    for t in times:
        base = root / t / regionName if regionName else root / t
        if not all(hasField(base, f) for f in fields):   # FF-0809: f or f.gz, as v13 reads
            return None
    return fields


class SolverPrghRefusal(ReportError):
    """A report that must run with `-solver` would report the re-initialised p_rgh."""


def _readsPrghUnderSolver(functions: dict) -> bool:
    for name, fo in _entries(functions).items():
        if not isinstance(fo, dict):
            continue
        read = _foFieldsRead(name, fo)
        if read is None:
            texts = [fo.get('fields'), fo.get('field'), fo.get('expression'), fo.get('weightField')]
            read = [str(x) for t in texts for x in ([t] if isinstance(t, str) else list(t or []))]
        if any(f == 'p_rgh' or 'p_rgh' in f.split() for f in read):
            return True
    return False


def _casePrgh() -> bool:
    """A p_rgh case whose module re-initialises p_rgh at construction.

    In v13 only isothermalFluid.C (and the modules derived from it: fluid,
    multicomponentFluid, XiFluid) calls hydrostaticInitialisation; shockFluid
    solves p.  The VoF / multiphase modules read p_rgh as written."""
    try:
        from foamflow.openfoam.solver import findSolver, usePrgh
        if not usePrgh():
            return False
        module = str(findSolver().solver_module or '')
    except Exception:
        return False
    return not ('VoF' in module or 'multiphase' in module.lower() or 'Euler' in module)


async def _runReportsOnOneMesh(functions: dict, foNames, *, time='latest', region=None,
                               requireOutput: bool = True, receipt: dict | None = None, onProcess=None) -> dict:
    from foamflow_core.run import postProcessReadFields
    kwargs = dict(time=time, region=region, requireOutput=requireOutput, receipt=receipt, onProcess=onProcess)
    np = 1
    try:
        from foamflow.openfoam import parallel
        np = int(parallel.getEnvironment().np())
    except Exception:
        logger.debug('report run: parallel environment not resolvable', exc_info=True)
    fields = fileReadFields(functions, foNames, time=time, region=region, np=np)
    if fields is None:
        if _casePrgh() and _readsPrghUnderSolver(functions):
            raise SolverPrghRefusal(boundedText(
                'This report reads p_rgh but cannot read it from the written files (a field it needs is '
                'not written at this time, or its function object needs the solver).  Run with the solver, '
                'foamPostProcess re-initialises p_rgh = p - rho*gh - pRef at start-up, so the value would '
                'not be the p_rgh that was written.  Report Static Pressure (p) instead.'))
        return await _runReportsWithSolver(functions, foNames, **kwargs)
    token = postProcessReadFields.set(fields)
    try:
        return await _runReportsWithSolver(functions, foNames, **kwargs)
    finally:
        postProcessReadFields.reset(token)


_runReportsOnOneMesh.__doc__ = _runReportsWithSolver.__doc__
_receiptSolverArgsAlways = _receiptSolverArgs


def _receiptSolverArgs(args: list) -> list:
    """`-fields (...)` for a run that reads the written fields, else `-solver <module>`."""
    try:
        from foamflow_core.run import postProcessReadFields, readFieldsArgs, get_solver_backend
        fields = postProcessReadFields.get()
        if fields is not None and get_solver_backend() == 'openfoam_v13':
            return readFieldsArgs(fields)
    except Exception:
        logger.debug('receipt: read-fields mode not resolvable', exc_info=True)
    return _receiptSolverArgsAlways(args)



# ---------------------------------------------------------------------------
# A5A-P5 (Gate 4 fx1): a surface report on an iso-surface.
#
# v13 surfaceFieldValue builds its sampledSurface in the constructor
# (surfaceFieldValue::read -> moveMesh -> setSampledSurfaceFaces ->
# sampledIsoSurfaceSurface::update -> isoSurface::calcIsoSurf, which looks the
# iso field up in the registry), and foamPostProcess constructs the function
# objects (foamPostProcess.C:313) before it sets a time or reads any field
# (executeFunctionObjects).  With `-fields`, `-solver` or a readFields entry
# alike the run aborts: "request for volScalarField p from objectRegistry
# region0 failed".  The `surfaces` function object (sampledSurfaces) updates
# its surfaces lazily, in write(), after the fields are read.  So an
# iso-surface surfaceFieldValue runs as a `surfaces` entry of the same name
# (same isoSurface dict, same interpolate, the report field + the iso field,
# legacy-VTK ascii), and its ``surfaceFieldValue.dat`` frame is evaluated from
# the written surface with v13's own formulas (surfaceFieldValueTemplates.C
# processValuesTypeType; signs = 1 and weights = 1 on a sampled surface):
# face value = sample (interpolate false) or the mean of the face's
# interpolated point values (interpolate true, surfaceFieldValueTemplates.C
# getFieldValues); Sf = face::area (centre-point triangle fan).
# Cut planes and every other surface keep the native surfaceFieldValue.
_fx1IsoReports = _contextvars.ContextVar('_fx1IsoReports', default=None)
FILE_READ_FO_TYPES = FILE_READ_FO_TYPES | {'surfaces'}
READING_FO_TYPES = READING_FO_TYPES | {'surfaces'}
_ISO_SURFACE_KEY = 'iso'
_SURFACES_ENTRIES = ('region', 'executeControl', 'writeControl', 'executeInterval', 'writeInterval')


def _isIsoSurfaceReport(fo) -> bool:
    surface = fo.get('sampledSurface') if isinstance(fo, dict) else None
    return (fo.get('type') == 'surfaceFieldValue' if isinstance(fo, dict) else False) \
        and isinstance(surface, dict) and str(surface.get('type')) == 'isoSurface'


def _foFieldList(fo: dict) -> list:
    fields = fo.get('fields')
    return [str(fields)] if isinstance(fields, str) else [str(f) for f in (fields or [])]


def isoSurfaceSamplingFO(fo: dict) -> dict:
    """The `surfaces` entry that samples ``fo``'s iso-surface and its fields."""
    surface = dict(fo['sampledSurface'])
    isoField = str(surface.get('isoField') or '')
    sampling = {k: fo[k] for k in _SURFACES_ENTRIES if k in fo}
    sampling.update({
        'type': 'surfaces',
        'libs': ['"libsampling.so"'],
        'surfaceFormat': 'vtk',
        'formatOptions': {'vtk': {'format': 'ascii'}},
        'interpolationScheme': 'cellPoint',
        'fields': list(dict.fromkeys(_foFieldList(fo) + ([isoField] if isoField else []))),
        'surfaces': {_ISO_SURFACE_KEY: surface},
    })
    return sampling


_runReportsOnOneMeshNative = _runReportsOnOneMesh


async def _runReportsOnOneMesh(functions: dict, foNames, **kwargs) -> dict:
    entries = _entries(functions)
    iso = {n: fo for n, fo in entries.items() if _isIsoSurfaceReport(fo)}
    if not iso:
        return await _runReportsOnOneMeshNative(functions, foNames, **kwargs)
    sub = {n: (isoSurfaceSamplingFO(fo) if n in iso else fo) for n, fo in entries.items()}
    if entries is not functions:
        sub = dict(functions, functions=sub)
    specs = dict(_fx1IsoReports.get() or {})
    specs.update({n: (str(fo.get('operation') or 'none'), _foFieldList(fo)) for n, fo in iso.items()})
    token = _fx1IsoReports.set(specs)
    try:
        return await _runReportsOnOneMeshNative(sub, foNames, **kwargs)
    finally:
        _fx1IsoReports.reset(token)


_runReportsOnOneMesh.__doc__ = _runReportsOnOneMeshNative.__doc__


def readLegacyVtkSurface(path):
    """(points (n,3), faces [index arrays], pointData {name: (n,k)}, cellData {name: (m,k)})
    of an ASCII legacy-VTK POLYDATA file as OpenFOAM's vtk surface writer writes it."""
    import numpy as np
    tokens = Path(path).read_text(encoding='utf-8', errors='replace').split()
    i = 0
    points = np.zeros((0, 3))
    faces = []
    data = {'POINT_DATA': {}, 'CELL_DATA': {}}
    section = None

    def take(n):
        nonlocal i
        out = tokens[i:i + n]
        i += n
        return out
    while i < len(tokens):
        t = tokens[i]
        i += 1
        if t == 'POINTS':
            n = int(take(2)[0])
            points = np.asarray(take(3 * n), dtype=float).reshape(n, 3)
        elif t == 'POLYGONS':
            n, _size = (int(x) for x in take(2))
            for _ in range(n):
                k = int(take(1)[0])
                faces.append(np.asarray(take(k), dtype=int))
        elif t in ('POINT_DATA', 'CELL_DATA'):
            section = t
            take(1)
        elif t == 'FIELD' and section:
            nArrays = int(take(2)[1])
            for _ in range(nArrays):
                name, nComp, nTuples, _type = take(4)
                nComp, nTuples = int(nComp), int(nTuples)
                data[section][name] = np.asarray(take(nComp * nTuples), dtype=float).reshape(nTuples, nComp)
        elif t in ('SCALARS', 'VECTORS') and section:
            name = take(2)[0]
            nComp = 3 if t == 'VECTORS' else 1
            if t == 'SCALARS' and i < len(tokens) and tokens[i].isdigit():
                nComp = int(take(1)[0])
            if t == 'SCALARS' and i + 1 < len(tokens) and tokens[i] == 'LOOKUP_TABLE':
                take(2)
            n = len(points) if section == 'POINT_DATA' else len(faces)
            data[section][name] = np.asarray(take(nComp * n), dtype=float).reshape(n, nComp)
    return points, faces, data['POINT_DATA'], data['CELL_DATA']


def _faceAreas(points, faces):
    """OpenFOAM face::area: the triangle fan about the average point."""
    import numpy as np
    Sf = np.zeros((len(faces), 3))
    for fi, f in enumerate(faces):
        p = points[f]
        if len(f) == 3:
            Sf[fi] = 0.5 * np.cross(p[1] - p[0], p[2] - p[0])
            continue
        c = p.mean(axis=0)
        nxt = np.roll(p, -1, axis=0)
        Sf[fi] = 0.5 * np.cross(nxt - p, c - p).sum(axis=0)
    return Sf


def _protectedDivide(a: float, b: float) -> float:
    import math
    import sys
    big = sys.float_info.max / 10      # ScalarVGreat (v13 doubleScalar)
    return a / b if abs(a) / big < abs(b) else math.copysign(1.0, a) * math.copysign(1.0, b) * big


def surfaceOperation(op: str, values, Sf):
    """v13 surfaceFieldValue ``op`` of face ``values`` (m,k) on faces ``Sf`` (m,3),
    signs = weights = 1 (a sampled surface).  Returns a list of k numbers."""
    import numpy as np
    v = np.asarray(values, dtype=float).reshape(len(Sf), -1)
    magSf = np.linalg.norm(Sf, axis=1)
    if op in ('sum', 'orientedSum'):
        return list(v.sum(axis=0))
    if op == 'sumMag':
        return list(np.abs(v).sum(axis=0))
    if op == 'average':
        return list(v.sum(axis=0) / max(len(v), 1e-300))
    if op == 'areaAverage':
        return list((magSf[:, None] * v).sum(axis=0) / max(magSf.sum(), 1e-300))
    if op == 'areaIntegrate':
        return list((magSf[:, None] * v).sum(axis=0))
    if op == 'min':
        return list(v.min(axis=0))
    if op == 'max':
        return list(v.max(axis=0))
    if op in ('minMag', 'maxMag'):
        # FA-A78-3: surfaceFieldValueTemplates.C:198-207, gMin/gMax(mag(values)), one scalar
        mags = np.linalg.norm(v, axis=1)
        return [float(mags.min() if op == 'minMag' else mags.max())]
    if op in ('areaNormalIntegrate', 'areaNormalAverage') and v.shape[1] == 3:
        flux = float((v * Sf).sum())
        return [flux if op == 'areaNormalIntegrate' else flux / max(float(magSf.sum()), 1e-300)]
    if op in ('CoV', 'UI'):
        mean = (magSf[:, None] * v).sum(axis=0) / magSf.sum()
        out = []
        for d in range(v.shape[1]):
            if op == 'CoV':
                spread = float(np.sqrt((magSf * (v[:, d] - mean[d]) ** 2).sum() / magSf.sum()))
                out.append(_protectedDivide(spread, float(mean[d])))
            else:
                spread = float((magSf * np.abs(v[:, d] - mean[d])).sum() / magSf.sum())
                out.append(1 - 0.5 * _protectedDivide(spread, float(mean[d])))
        return out
    # FF-0811: the refusal names what is accepted
    raise ReportError(f'the {op} operation is not evaluated on an iso-surface; choose one that is: '
                      + ', '.join(ISO_SURFACE_OPERATIONS))


# FF-0811: the operations surfaceOperation evaluates (the refusal above lists them)
ISO_SURFACE_OPERATIONS = ('sum', 'orientedSum', 'sumMag', 'average', 'areaAverage', 'areaIntegrate', 'min', 'max',
                          'minMag', 'maxMag', 'areaNormalIntegrate', 'areaNormalAverage', 'CoV', 'UI')


_COMPONENT_NAMES = {3: ('x', 'y', 'z'), 6: ('xx', 'xy', 'xz', 'yy', 'yz', 'zz'),
                    9: ('xx', 'xy', 'xz', 'yx', 'yy', 'yz', 'zx', 'zy', 'zz')}


def isoSurfaceReportFrame(op: str, fields: list, surfaces: dict) -> pd.DataFrame:
    """The ``surfaceFieldValue.dat`` frame of an iso-surface report: one row per
    written time ({time: path of the written surface}), a time whose surface is
    empty gives no row (lastRow then says the surface is not inside the mesh)."""
    import numpy as np
    columns, rows = None, []
    for timeName in sorted(surfaces, key=float):
        points, faces, pointData, cellData = readLegacyVtkSurface(surfaces[timeName])
        if not faces:
            continue
        Sf = _faceAreas(points, faces)
        row, names = [float(timeName)], []
        for name in fields:
            if name in cellData:
                values = cellData[name]
            elif name in pointData:
                values = np.asarray([pointData[name][f].mean(axis=0) for f in faces])
            else:
                raise ReportError(f'the iso-surface sample did not write {name}')
            result = surfaceOperation(op, values, Sf)
            label = f'{op}({name})'
            names += [label] if len(result) == 1 else [f'{label}_{c}' for c in _COMPONENT_NAMES[len(result)]]
            row += [float(x) for x in result]
        columns = columns or names
        rows.append(row)
    if not rows:
        return pd.DataFrame(index=pd.Index([], dtype=float, name='Time'))
    data = np.asarray(rows, dtype=float)
    return pd.DataFrame(data[:, 1:], columns=columns, index=pd.Index(data[:, 0], name='Time'))


_collectOutputNative = collectOutput


def collectOutput(caseRoot: Path, foName: str, freshFiles) -> ReportOutput:
    output = _collectOutputNative(caseRoot, foName, freshFiles)
    spec = (_fx1IsoReports.get() or {}).get(foName)
    if spec is None:
        return output
    op, fields = spec
    ppRoot = Path(caseRoot) / 'postProcessing'
    surfaces = {}
    for path in freshFiles:
        owned = _foDir(Path(path), ppRoot, (foName,))
        if owned is None or not owned[1].endswith('.vtk'):
            continue
        timeName = owned[1].split('/')[0]
        if _isTime(timeName):
            surfaces[timeName] = Path(path)
            output.unread.pop(owned[1], None)
            output.tables.pop(owned[1], None)
    try:
        frame = isoSurfaceReportFrame(op, fields, surfaces)
    except (OSError, ValueError, IndexError) as e:
        output.unread['surfaceFieldValue.dat'] = boundedText(f'iso-surface sample unreadable: {e}', 300)
        return output
    first = min(surfaces, key=float) if surfaces else '0'
    output.frames[f'{first}/surfaceFieldValue.dat'] = frame
    return output


# ---------------------------------------------------------------------------
# P3 REP-07: one time series across the per-time output directories.
#
# On a moving mesh foamPostProcess (no -time selection) writes one
# postProcessing/<fo>/<t>/ directory per time, one row each.  The frames were
# keyed '<t>/<file>' and ReportOutput.frame returned the first by name (t = 0),
# so an over-time report had a one-row series and its single value was the
# t = 0 value.  Same-named frames of every time directory are now concatenated
# in time order (a repeated time keeps the later directory's row) under the
# earliest directory's key; a per-patch table keeps the latest directory's rows.
_collectOutputPerTimeDir = collectOutput


def _timeGroups(rels) -> dict:
    """{path below the time dir: [rel, ...] ordered by time} for '<time>/<rest>' keys."""
    groups = {}
    for rel in rels:
        head, sep, rest = rel.partition('/')
        if sep and _isTime(head):
            groups.setdefault(rest, []).append(rel)
    return {rest: sorted(rels_, key=lambda r: float(r.partition('/')[0])) for rest, rels_ in groups.items()}


def mergeTimeFrames(frames: dict) -> dict:
    """``frames`` with same-named '<time>/<file>' frames joined into one, in time order."""
    out = dict(frames)
    for rest, rels in _timeGroups(list(frames)).items():
        if len(rels) < 2:
            continue
        parts = [frames[r] for r in rels if frames[r] is not None]
        merged = pd.concat(parts) if parts else frames[rels[0]]
        if len(merged):
            merged = merged[~merged.index.duplicated(keep='last')]
            try:
                merged = merged.sort_index(kind='stable')
            except TypeError:       # a non-numeric index stays in directory order
                pass
        for r in rels:
            out.pop(r, None)
        out[rels[0]] = merged
    return out


def collectOutput(caseRoot: Path, foName: str, freshFiles) -> ReportOutput:
    output = _collectOutputPerTimeDir(caseRoot, foName, freshFiles)
    output.frames = mergeTimeFrames(output.frames)
    for rest, rels in _timeGroups(list(output.tables)).items():
        for r in rels[:-1]:
            output.tables.pop(r, None)
    return output


# ---------------------------------------------------------------------------
# P3 REP-03: v13's protectedDivide sentinel (+-ScalarVGreat ~ 1.8e307) is not a
# number to show.  CoV / UI of a zero-mean field return it; it showed as
# 1.797693e+307.  Display text says "undefined" instead.
SENTINEL_LIMIT = 1e300
_formatValueNumeric = formatValue


def isSentinel(value) -> bool:
    """True for OpenFOAM's VGreat-type sentinels (|v| >= 1e300) and infinities."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return False
    return not math.isnan(v) and abs(v) >= SENTINEL_LIMIT


def formatValue(value) -> str:
    """Display text for a report number (9 significant digits, like the export default)."""
    if not isinstance(value, (str, bool)) and isSentinel(value):
        return 'undefined'
    return _formatValueNumeric(value)


# ---------------------------------------------------------------------------
# P3 REP-20: a failed run shows a readable reason; the raw log stays available.
#
# _failureMessage appended the OpenFOAM log tail (FOAM FATAL text, /mnt/<d>/
# paths, source file and line) and every Compute showed it verbatim.  The
# outermost runReports now raises the same ReportError class with a one-line
# summary as its message and the original text in ``.details`` (errorDetails),
# which the Quantities page shows behind a Details button.
import re as _re  # noqa: E402

_ABS_PATH = _re.compile(r'"?(?:/mnt/[A-Za-z]|/home|/tmp|/opt|/root|/usr)(?:/[^\s"\']+)+"?')
_FATAL = _re.compile(r'FOAM FATAL (?:IO )?ERROR:?')
_EXIT = _re.compile(r'foamPostProcess exit code (-?\d+)')


def shortPath(match_or_text) -> str:
    """The last two components of an absolute POSIX path (case-relative in practice)."""
    text = match_or_text.group(0) if hasattr(match_or_text, 'group') else str(match_or_text)
    parts = [p for p in text.strip('"').split('/') if p]
    return '/'.join(parts[-2:]) if parts else text


def stripPaths(text: str) -> str:
    return _ABS_PATH.sub(shortPath, text or '')


def _fatalMessage(lines, start) -> str:
    out = []
    for line in lines[start + 1:]:
        s = line.strip()
        if not s:
            if out:
                break
            continue
        if s.startswith(('From function', 'From ', 'in file', 'file:', 'FOAM exiting', 'FOAM aborting')):
            break
        out.append(s)
        if len(out) >= 3:
            break
    return ' '.join(out)


_KNOWN = (
    (_re.compile(r'cannot find file "?([^"\s]+)"?', _re.I),
     lambda m: 'OpenFOAM cannot find the file {} (the field is not written at that time).'.format(
         shortPath(m.group(1)))),
    (_re.compile(r'request for (\w+) (\S+) from objectRegistry (\S+) failed'),
     lambda m: 'OpenFOAM cannot find the field {} ({}) in {}: it is not written at this time and no '
               'function object of this report creates it.'.format(m.group(2), m.group(1), m.group(3))),
    (_re.compile(r'(\S+) not found in table\.?\s*Valid entries:\s*\d*\s*\(([^)]*)\)'),
     lambda m: '{} is not accepted here. Valid entries: {}.'.format(m.group(1), ', '.join(m.group(2).split()))),
    (_re.compile(r'keyword (\S+) is undefined in dictionary "?([^"\s]+)"?'),
     lambda m: 'The entry {0} is missing from {1} (keyword {0} is undefined).'.format(
         m.group(1), shortPath(m.group(2)))),
    (_re.compile(r'number of faces = 0'),
     lambda m: 'The selected surface has no faces (an empty patch, or a cut that meets no cell), so there is nothing to report on it.'),
)


def summariseFailure(text: str) -> str:
    """One readable sentence for a failed report run (empty: no FOAM log in ``text``)."""
    text = text or ''
    fatal = _FATAL.search(text)
    if fatal is None and not _EXIT.search(text) and not _ABS_PATH.search(text):
        return ''
    lines = text.splitlines()
    message = ''
    where = text
    if fatal is not None:
        idx = next(i for i, line in enumerate(lines) if _FATAL.search(line))
        message = _fatalMessage(lines, idx)
        where = '\n'.join(lines[idx + 1:])
    else:
        warn = next((i for i, line in enumerate(lines) if 'FOAM Warning' in line), None)
        if warn is not None:
            message = _fatalMessage(lines, warn)
    for pattern, render in _KNOWN:
        m = pattern.search(where)
        if m is not None:
            message = render(m)
            break
    else:
        message = stripPaths(message)
    head = lines[0].strip() if lines else ''
    code = _EXIT.search(text)
    own = _re.match(r'(?!foamPostProcess|-->|FOAM|/)([^.:]+\.)\s', head + ' ')
    if head.startswith('OpenFOAM finished without writing'):
        lead = head
    elif own is not None:          # the runner's own sentence (e.g. 'No region wrote output for f, s.')
        lead = stripPaths(own.group(1))
    elif code is not None:
        lead = f'The OpenFOAM post-processing run failed (exit code {code.group(1)}).'
    else:
        lead = stripPaths(head)
    if not message:
        message = 'See Details for the OpenFOAM log.'
    return boundedText(f'{lead} {message}', 600)


def summarisedError(error: ReportError) -> ReportError:
    """``error`` re-raised with a readable message and its full text in ``.details``."""
    raw = str(error)
    if getattr(error, 'details', ''):
        return error
    summary = summariseFailure(raw)
    if not summary or summary == raw:
        return error
    try:
        new = type(error)(summary)
    except Exception:
        new = ReportError(summary)
    new.details = raw
    return new


def errorDetails(error: BaseException) -> str:
    """The full text behind a summarised error ('' when there is none)."""
    return str(getattr(error, 'details', '') or '')


_runReportsRawErrors = runReports


async def runReports(functions: dict, foNames, *, time='latest', region=None,
                     requireOutput: bool = True, receipt: dict | None = None, onProcess=None) -> dict:
    try:
        return await _runReportsRawErrors(functions, foNames, time=time, region=region,
                                          requireOutput=requireOutput, receipt=receipt, onProcess=onProcess)
    except ReportError as e:
        new = summarisedError(e)
        if new is e:
            raise
        raise new from e


runReports.__doc__ = _runReportsRawErrors.__doc__


# ---------------------------------------------------------------------------
# AH RF P2-02: on a multi-region case the function objects run grouped by their
# own ``region`` entry, and a group holding no requested report (only producers,
# e.g. an expression of another region) was skipped: the report then ran
# without the field it reads.  Such a run is now refused before anything runs,
# naming the producers and their region.  With an explicit ``region`` every
# producer (a function object that is not a requested report) must carry that
# region or none (foamPostProcess -region R cannot look up another region's mesh).
_runReportsSkippingForeignProducers = runReports


def regionRefusal(functions: dict, foNames, region=None) -> str:
    """Why the function objects cannot run as one report ('' when they can)."""
    entries = _entries(functions)
    if region:
        wanted = set(foNames)          # the requested reports run where the caller says
        foreign = [f"{n} (region '{r}')" for n, body in entries.items() if n not in wanted
                   and isinstance(body, dict) and (r := str(body.get('region') or '')) and r != str(region)]
        if foreign:
            return (f"The report runs in region '{region}', but {', '.join(foreign)} belong to another "
                    'region; a report can use only producers in its own region.')
        return ''
    if region is not None or not _isMultiRegion():
        return ''
    wanted = set(foNames)
    groups = _regionGroups(functions)
    used = sorted(r or 'default' for r, names in groups.items() if any(n in wanted for n in names))
    orphans = [(r, names) for r, names in groups.items() if not any(n in wanted for n in names)]
    if not orphans:
        return ''
    where = '; '.join(f"{', '.join(names)} in region '{r or 'default'}'" for r, names in orphans)
    return (f"No report of this run reads {where}; the report runs in region {', '.join(used) or 'default'}. "
            'A report can use only producers in its own region.')


async def runReports(functions: dict, foNames, *, time='latest', region=None,
                     requireOutput: bool = True, receipt: dict | None = None, onProcess=None) -> dict:
    refusal = regionRefusal(functions, list(foNames), region)
    if refusal:
        raise ReportError(boundedText(refusal))
    return await _runReportsSkippingForeignProducers(functions, foNames, time=time, region=region,
                                                     requireOutput=requireOutput, receipt=receipt,
                                                     onProcess=onProcess)


runReports.__doc__ = _runReportsSkippingForeignProducers.__doc__
