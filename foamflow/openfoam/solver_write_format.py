"""The solver's write format (R11.14 A2.2, FF-1114q).

Generation writes ``writeFormat ascii`` (control_dict.py), so every setup tool (setFields, mapFields,
potentialFoam, topoSet, createBaffles, mesh repair) writes the ASCII start-time fields and meshes that the
GUI edits. The Run Conditions ``/dataWriteFormat`` setting (Binary or ASCII; default Binary, an
owner-approved exception to the v13 default ``ascii``, Time.C:375) reaches the case only for the solver:

- :func:`apply_for_solver` writes it into ``system/controlDict`` just before the solver starts (after
  decomposition and the parallel-workspace refresh), for Generate & Run and Continue, and for a
  moving-body remeshing run. Run Existing Case keeps the user's own controlDict.
- A binary value is recorded in a marker beside the case. :func:`reset_after_solver` puts ``writeFormat
  ascii`` back when the solver exits (end, stop, crash, kill) and when the project is opened with no solver
  running (a crash of the GUI). ``runTimeModifiable yes`` makes v13 re-read controlDict, so the value is
  never reset while the solver runs.

v13 reads every file in the format its own header names (IOobjectReadHeader.C:80), so a case with ASCII
start-time files and binary result times is read correctly by v13 and by every FoamFlow reader
(foamflow/openfoam/foam_binary.py).
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

MARKER = '.foamflow_solver_writeFormat.json'
FORMATS = ('binary', 'ascii')
GENERATION_FORMAT = 'ascii'


def stored_format(db=None) -> str:
    """The Run Conditions /dataWriteFormat value ('binary' or 'ascii')."""
    try:
        if db is None:
            from foamflow.coredb import coredb
            db = coredb.CoreDB()
        from foamflow.coredb.run_calculation_db import RunCalculationDB
        value = str(db.getValue(RunCalculationDB.RUN_CALCULATION_XPATH + '/runConditions/dataWriteFormat'))
    except Exception:   # noqa: BLE001 - no project / no CoreDB: the solver keeps the generated value
        logger.debug('dataWriteFormat could not be read', exc_info=True)
        return GENERATION_FORMAT
    return value if value in FORMATS else GENERATION_FORMAT


def _control_dict(case_root) -> Path:
    return Path(case_root) / 'system' / 'controlDict'


def apply_for_solver(case_root, fmt: str | None = None) -> dict:
    """Write ``writeFormat <fmt>`` into controlDict before the solver starts; {key: value} of what changed.

    A non-ASCII value is recorded in the marker so that it is put back after the solver exits."""
    from foamflow.openfoam.control_dict_runtime import patch_control_dict
    fmt = fmt or stored_format()
    if fmt not in FORMATS:
        fmt = GENERATION_FORMAT
    root = Path(case_root)
    if not _control_dict(root).is_file():
        # no controlDict: nothing to switch, and the solver launch reports the missing file itself
        return {}
    if fmt != GENERATION_FORMAT:
        # the marker first: if the GUI dies between the two writes, the next open still resets
        (root / MARKER).write_text(json.dumps({'writeFormat': fmt}), encoding='utf-8')
    changed = patch_control_dict(_control_dict(root), {'writeFormat': fmt})
    if fmt == GENERATION_FORMAT:
        _drop_marker(root)
    return {key: fmt for key in changed}


def _drop_marker(root: Path) -> None:
    try:
        (root / MARKER).unlink()
    except FileNotFoundError:
        pass


def pending_reset(case_root) -> bool:
    """True when FoamFlow set a non-ASCII writeFormat for a solver run that has not been put back yet."""
    return case_root is not None and (Path(case_root) / MARKER).is_file()


def reset_after_solver(case_root, source: str = 'solver exit') -> bool:
    """Put ``writeFormat ascii`` back after a solver run FoamFlow set binary for; True when it was reset.

    Never raises. A failed put-back is recorded with the FA-A64-5 restore marker, so the next plain Run is
    held back with the reason (Generate & Run rewrites controlDict and clears it)."""
    if not pending_reset(case_root):
        return False
    root = Path(case_root)
    try:
        from foamflow.openfoam.control_dict_runtime import patch_control_dict
        path = _control_dict(root)
        if path.is_file():
            patch_control_dict(path, {'writeFormat': GENERATION_FORMAT})
        _drop_marker(root)
        logger.info('writeFormat set back to ascii after the solver run (%s) in %s', source, root)
        return True
    except Exception as exc:   # noqa: BLE001
        logger.error('writeFormat could not be set back to ascii (%s) in %s', source, root, exc_info=True)
        from foamflow.openfoam.control_dict_runtime import mark_restore_failed
        mark_restore_failed(root, f'the binary write format of the solver run ({source})', exc)
        return False
