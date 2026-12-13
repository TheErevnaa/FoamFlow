# -*- coding: utf-8 -*-
"""Which case folder a monitoring read looks at, and the parameters every
monitoring read shares. No window needed: the open case comes from
``FileSystem.caseRoot()`` (set when a project is loaded), and any case folder
can be named with ``path``."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Optional

from ..errors import FieldError, NoCase, ValidationFailed
from ..operations import Param

PATH_PARAM = Param('path', 'string', required=False, default=None, nullable=True, kind='path',
                   description="a case folder to read (null: the open project's case)")
LOG_PARAM = Param('log_path', 'string', required=False, default=None, nullable=True, kind='path',
                  description="the solver log to read (null: the case's stdout.log, else its newest "
                              "log.foamRun* / log.foamMultiRun*)")
SINCE_TIME = Param('since_time', 'number', required=False, default=None, nullable=True,
                   description='only time steps after this solve time (an incremental read; null: from the start)')
SINCE_ROW = Param('since_row', 'integer', required=False, default=None, nullable=True,
                  description='only time steps from this index on (the next_row of the previous read; '
                              'null: from the start)')
MAX_ROWS = 100000
MAX_ROWS_PARAM = Param('max_rows', 'integer', required=False, default=10000,
                       description=f'at most this many time steps (1-{MAX_ROWS}); truncated says when more follow')


def refuse(field: str, code: str, message: str):
    raise ValidationFailed(errors=[FieldError(field, code, message)])


def case_folder(path: Optional[str] = None) -> Path:
    """The case folder to read: ``path`` when given (must be a folder), else
    the open project's case; ``no_case`` when neither."""
    if path is not None:
        p = Path(path)
        if not p.is_dir():
            refuse('path', 'not_a_choice', f'no case folder {path!r}')
        return p
    from foamflow.coredb import coredb
    root = None
    if coredb.loaded():
        from foamflow.openfoam.file_system import FileSystem
        root = FileSystem.caseRoot()
    if root is None:
        raise NoCase('no project is open: give path, a case folder to read')
    return Path(root)


def log_file(case: Path, log_path: Optional[str] = None) -> Optional[Path]:
    from .logparse import find_log
    if log_path is not None:
        p = Path(log_path)
        if not p.is_absolute():
            p = case / p
        if not p.is_file():
            refuse('log_path', 'not_a_choice', f'no log file {log_path!r}')
        return p
    return find_log(case)


def check_window(since_time, since_row, max_rows) -> None:
    if since_time is not None and not math.isfinite(float(since_time)):
        refuse('since_time', 'not_a_number', 'since_time must be a finite number')
    if since_row is not None and since_row < 0:
        refuse('since_row', 'out_of_range', 'since_row must be 0 or more')
    if not 1 <= max_rows <= MAX_ROWS:
        refuse('max_rows', 'out_of_range', f'max_rows must be from 1 to {MAX_ROWS}')


def num(value) -> Optional[float]:
    """A float for JSON: None for a missing or non-finite value."""
    if value is None:
        return None
    return value if math.isfinite(value) else None


__all__ = ['PATH_PARAM', 'LOG_PARAM', 'SINCE_TIME', 'SINCE_ROW', 'MAX_ROWS_PARAM', 'MAX_ROWS', 'case_folder',
           'log_file', 'check_window', 'refuse', 'num']
