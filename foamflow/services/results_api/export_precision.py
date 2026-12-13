# -*- coding: utf-8 -*-
"""How many significant digits a report value can really carry (R6 R5-REP-02).

A report number is read from the ``.dat`` file a function object writes, and
OpenFOAM writes that file at ``IOstream::defaultPrecision()``, which Time sets
from ``writePrecision`` in the case's ``system/controlDict`` (Time/TimeIO.C:
152-160; writeFile.C takes ``IOstream::defaultPrecision()`` for the columns) and
leaves at 6 when the entry is absent.  An export at "17 significant digits" of
such a value therefore holds ``writePrecision`` digits followed by nothing: the
export said 17 and the file had 12.  The Quantities page now says so.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

DEFAULT_WRITE_PRECISION = 6      # IOstream::defaultPrecision_ when controlDict has no writePrecision

_WRITE_PRECISION = re.compile(r'^\s*writePrecision\s+(\d+)\s*;', re.MULTILINE)


def writePrecision(caseRoot) -> Optional[int]:
    """The case's ``writePrecision`` (6 when absent); None when there is no readable controlDict."""
    if caseRoot is None:
        return None
    try:
        text = (Path(caseRoot) / 'system' / 'controlDict').read_text(encoding='utf-8', errors='replace')
    except OSError:
        return None
    found = _WRITE_PRECISION.search(re.sub(r'//[^\n]*', '', text))
    return int(found.group(1)) if found else DEFAULT_WRITE_PRECISION


def precisionNote(requested: int, caseRoot) -> str:
    """A sentence when ``requested`` digits exceed what the report files hold; '' otherwise."""
    held = writePrecision(caseRoot)
    if held is None or requested <= held:
        return ''
    return (f'Precision {requested} asked for, but the report values come from files OpenFOAM wrote '
            f'with writePrecision {held}: digits beyond {held} are not in the file. '
            f'Raise Data write precision in Run Conditions and run again for more.')


def noteFor(options: dict, caseRoot) -> str:
    """A newline and the note for a definition's ``exportPrecision`` option, or ''."""
    try:
        requested = int(float(options.get('exportPrecision') or 6))
    except (TypeError, ValueError):
        return ''
    note = precisionNote(requested, caseRoot)
    return '\n' + note if note else ''
