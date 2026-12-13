# -*- coding: utf-8 -*-
"""BND2 phase 3 (owner, 2026-11-19): the v13 value rule of the boundary family.

FoamFlow is only a GUI over OpenFOAM 13: every option, bound and default comes from the v13
source (tag 20260212, cited path:line relative to its root), never from FoamFlow.

- An entry v13 reads with no default starts blank and is required: a Save that leaves it blank
  is refused with the v13 reason and what to enter (:func:`required_text`). Old projects keep
  their stored values.
- Where v13 has a default, it is the value offered (cited where the seed is).
- A value is refused only when v13 stops on it (FatalError, a division by zero or a sqrt / log /
  pow of a negative it evaluates; FOAM_SIGFPE traps them, etc/bashrc:116 and
  src/OSspecific/POSIX/signals/sigFpe.C:159-169) or replaces it silently, with the reason and
  what to enter (:func:`stop_text`).
- A value v13 runs with but whose physics breaks is accepted with a warning naming the
  consequence (:func:`warning_text`); the warnings ride on the operation's result
  (``warnings``: [{field, code: 'v13_runs', message}]) and the window shows them after the save.
"""
from __future__ import annotations

import re
from typing import Callable, Dict, List, Optional, Tuple

V13 = None  # citations are relative to the OpenFOAM-13 source root (tag 20260212); the app never reads that tree
FFP = 'src/finiteVolume/fields/fvPatchFields/derived'


def required_text(label: str, entry: str, ref: str, enter: str = 'a number') -> str:
    """The refusal of a blank entry OpenFOAM 13 reads with no default."""
    return f'{label}: OpenFOAM 13 requires {entry} and has no default ({ref}); enter {enter}.'


def stop_text(label: str, why: str, ref: str, enter: str) -> str:
    """The refusal of a value OpenFOAM 13 stops on, or replaces silently."""
    return f'{label}: {why} ({ref}); enter {enter}.'


def warning_text(label: str, consequence: str, ref: str) -> str:
    """The warning for a value OpenFOAM 13 runs with but whose physics breaks."""
    return f'{label}: accepted, but {consequence} ({ref}).'


_NUMBER = re.compile(r'^\s*(?P<n>[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?)\s*(\[(?P<u>[^\[\]]+)\])?\s*$')


def number_of(text) -> Optional[float]:
    """The value of ``text`` (a number with an optional OpenFOAM unit tag; ``[%]`` is a hundredth),
    or None when it is blank or not a number. A unit other than % scales by a positive factor,
    so the sign and zero are those of the number."""
    if text is None:
        return None
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return float(text)
    m = _NUMBER.match(str(text))
    if not m:
        return None
    v = float(m.group('n'))
    return v / 100.0 if (m.group('u') or '').strip() == '%' else v


def blank(text) -> bool:
    return text is None or not str(text).strip()


# ---------------------------------------------------------------- warnings on the result
# table key -> fn(values: dict, env) -> [(field, message)]: the values v13 runs with but whose
# physics breaks; boundary.fields.set adds them to its result after the write.
WARNERS: Dict[str, Callable] = {}


def warnings_of(table_key: Optional[str], values: dict, env=None) -> List[dict]:
    fn = WARNERS.get(table_key or '')
    if fn is None:
        return []
    try:
        got = fn(values or {}, env) or []
    except (TypeError, ValueError, KeyError):
        return []
    return [{'field': f, 'code': 'v13_runs', 'message': m} for f, m in got]


__all__ = ['V13', 'FFP', 'required_text', 'stop_text', 'warning_text', 'number_of', 'blank', 'WARNERS',
           'warnings_of']
