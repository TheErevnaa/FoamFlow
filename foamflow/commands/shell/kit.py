# -*- coding: utf-8 -*-
"""Shared pieces of the presentation families (viewport, scene, display,
images, shell, console, docks).

* ``live(...)`` -- an ``Operation`` whose body is one method of a provider of
  the open window (``host.call``); the flags default to what a presentation
  action is: reads the window, writes nothing to the store, needs no case
  (the window refuses with ``no_window`` instead), runs while the solver runs.
* ``vec3`` / ``choice`` -- value checks the providers share, raising
  ``validation_failed`` with the field-level code.
* ``output_path`` -- the shape of a file an operation writes (absolute, its
  type, an existing folder). Which folders are allowed is the transport's
  rule (``foamflow/local_api/allow_roots.py``): the parameter is declared
  ``Param(kind='path_out')``.
* ``text_lines`` -- one page of a text source (``from_line``, ``max_lines``).
"""
from __future__ import annotations

from pathlib import Path
from typing import Iterable, Optional

from ..errors import FieldError, ValidationFailed
from ..operations import Operation, Param
from . import host

def live(op_id: str, part: str, method: str, params: Iterable[Param] = (), *, result: str = 'object',
         description: str = '', errors: Iterable[str] = (), writes: bool = False,
         transaction: str = 'none', destructive: bool = False, plan_op: str = '',
         long_running: bool = False, refused_while_solver_runs: bool = False,
         needs_case: bool = False, source: str = '', check=None, text_source: bool = False,
         paths_declared: bool = True) -> Operation:
    """``check(**kwargs)`` (optional) validates the values before the window
    is asked and returns the kwargs to pass on (``None``: unchanged)."""
    def fn(**kwargs):
        if check is not None:
            kwargs = check(**kwargs) or kwargs
        return host.call(part, method, **kwargs)
    fn.__name__ = op_id.replace('.', '_')
    fn.__qualname__ = fn.__name__
    errs = set(errors) | {'precondition_failed'}
    if params:
        errs.add('validation_failed')
    return Operation(op_id, op_id.split('.')[0], fn, tuple(params), result=result,
                     errors=tuple(sorted(errs)), description=description, reads=True, writes=writes,
                     destructive=destructive, needs_case=needs_case,
                     refused_while_solver_runs=refused_while_solver_runs, long_running=long_running,
                     transaction=transaction, plan_op=plan_op, text_source=text_source,
                     paths_declared=paths_declared, source=source or f'window:{part}.{method}')


def bad(field: str, code: str, message: str, **extra) -> ValidationFailed:
    return ValidationFailed(errors=[FieldError(field, code, message, **extra)])


def vec3(value, field: str, *, nonzero: bool = False) -> tuple:
    """Three finite numbers (a point or a direction)."""
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise bad(field, 'wrong_type', f'expected three numbers')
    out = []
    for v in value:
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise bad(field, 'not_a_number', f'{v!r} is not a number')
        f = float(v)
        if f != f or f in (float('inf'), float('-inf')):
            raise bad(field, 'out_of_range', f'{v!r} is not finite')
        out.append(f)
    if nonzero and not any(out):
        raise bad(field, 'out_of_range', f'the vector has zero length')
    return tuple(out)


def rgb(value, field: str) -> tuple:
    """Three numbers in [0, 1]."""
    out = vec3(value, field)
    if any(c < 0.0 or c > 1.0 for c in out):
        raise bad(field, 'out_of_range', f'each component is between 0 and 1')
    return out


def number(value, field: str, *, lo: Optional[float] = None, hi: Optional[float] = None,
           lo_open: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise bad(field, 'not_a_number', f'{value!r} is not a number')
    f = float(value)
    if f != f or (lo is not None and (f < lo or (lo_open and f == lo))) or (hi is not None and f > hi):
        raise bad(field, 'out_of_range', f'{value!r} is outside [{lo}, {hi}]')
    return f


def output_path(path, field: str = 'path', suffixes: Iterable[str] = ()) -> Path:
    """An absolute path with an existing parent and one of ``suffixes``
    (case-insensitive) when given. The allowed folders are checked by the
    transport (the parameter's kind is ``path_out``)."""
    if not isinstance(path, str) or not path.strip():
        raise bad(field, 'empty', f'a file path is required')
    p = Path(path)
    if not p.is_absolute():
        raise bad(field, 'wrong_type', f'the path must be absolute')
    sfx = tuple(s.lower() for s in suffixes)
    if sfx and p.suffix.lower() not in sfx:
        raise bad(field, 'not_a_choice', f'the file type must be one of {list(sfx)}')
    p = p.resolve()
    if not p.parent.is_dir():
        raise bad(field, 'not_a_choice', f'the folder {p.parent} does not exist')
    return p


def text_params() -> list:
    """The two parameters of every text source."""
    return [Param('from_line', 'integer', required=False, default=0,
                  description='first line to return (0: the first line still held; negative: '
                              'counted back from the end)'),
            Param('max_lines', 'integer', required=False, default=500, description='at most this many lines (1-5000)')]


def check_page(from_line=0, max_lines=500, **rest):
    """``check`` of a text source: the page values, before the window is asked."""
    text_lines([], from_line, max_lines)
    return None


def text_lines(lines: list, from_line: int = 0, max_lines: int = 500, first_line: int = 0) -> dict:
    """One page of ``lines`` (``first_line``: the number of the first line
    still held, when older lines were dropped)."""
    if isinstance(max_lines, bool) or not isinstance(max_lines, int) or not 1 <= max_lines <= 5000:
        raise bad('max_lines', 'out_of_range', '1 to 5000')
    if isinstance(from_line, bool) or not isinstance(from_line, int):
        raise bad('from_line', 'not_an_integer', 'an integer')
    end = first_line + len(lines)
    start = end + from_line if from_line < 0 else from_line
    start = min(max(start, first_line), end)
    page = [str(x) for x in lines[start - first_line:start - first_line + max_lines]]
    nxt = start + len(page)
    return {'lines': page, 'from_line': start, 'next_line': nxt, 'first_line': first_line,
            'end_line': end, 'truncated': nxt < end}


__all__ = ['live', 'bad', 'vec3', 'rgb', 'number', 'output_path', 'text_params', 'text_lines', 'check_page', 'Param']
