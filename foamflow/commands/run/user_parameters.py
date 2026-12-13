# -*- coding: utf-8 -*-
"""Rules of the batch (user) parameters dialog
(``solution/run/user_parameters_dialog.py``, work package S4-6): the OK
checks in the dialog's row order and the store write. No widget here; the
dialog and the ``run.user_parameters.set`` operation call these.

A row is ``{'name', 'value', 'added', 'removed'}``: the stored parameters
first (in stored order; ``removed`` is a hidden row), then the added rows.

Kept as the dialog does it:

* The rows are checked in order; the first refusal stops OK: an added row
  without a name, an added name already given a (non-empty) value above, a
  value that is not a finite float (nan and inf are refused since SHP3, SH-013). A
  removed row's value is not checked: it is not kept (FF-0357).
* The run-time parameters (the reader's case overrides kept, then
  ``UserParameters``) are set AFTER the store write, and only when the store
  took it: a refused write leaves them as they were (FF-0356).
"""
from __future__ import annotations

import math

XPATH = '/runCalculation/batch/parameters'

# the dialog's refusals (it shows them through tr())
EMPTY_NAME = 'Parameter name cannot be empty at line {}'
DUPLICATE = 'Duplicate parameter name - '
NOT_A_FLOAT = 'Value must be a float - '


def row(name, value, added=False, removed=False) -> dict:
    return {'name': name, 'value': value, 'added': added, 'removed': removed}


def check(rows) -> tuple:
    """(parameters, refusal) of the rows: parameters is name -> value (None:
    removed); refusal is None or {'code': empty_name | duplicate | not_a_float,
    'line', 'name'} for the first refused row."""
    parameters = {}
    for i, r in enumerate(rows):
        value = (r['value'] or '').strip()
        if r['added']:
            name = (r['name'] or '').strip()
            if not name:
                return parameters, {'code': 'empty_name', 'line': i + 1, 'name': ''}
            if parameters.get(name):
                return parameters, {'code': 'duplicate', 'line': i + 1, 'name': name}
            parameters[name] = value
        else:
            name = r['name']
            if name not in parameters:
                parameters[name] = None if r['removed'] else value
            if r['removed']:    # FF-0357: a removed row is not kept, so its value is not checked
                continue
        try:
            finite = math.isfinite(float(value))
        except ValueError:
            finite = False
        if not finite:          # nan / inf are not batch values (W3-D-081, SH-013)
            return parameters, {'code': 'not_a_float', 'line': i + 1, 'name': name}
    return parameters, None


def refusal_text(refusal: dict) -> str:
    """The dialog's message for a :func:`check` refusal (untranslated)."""
    if refusal['code'] == 'empty_name':
        return EMPTY_NAME.format(refusal['line'])
    if refusal['code'] == 'duplicate':
        return DUPLICATE + refusal['name']
    return NOT_A_FLOAT + refusal['name']


def _element(name, value) -> str:
    # the dialog's element text, whitespace included (the store keeps it)
    return (f'\n{" " * 32}<parameter xmlns="https://foamflow.org">\n{" " * 36}<name>{name}</name>\n'
            f'{" " * 36}<value>{value}</value>\n{" " * 32}</parameter>\n{" " * 30}')


def writer(parameters: dict, stored: dict):
    """The CoreDBWriter holding the dialog's store changes (not yet written).
    ``stored`` is name -> {'value', 'usages'} as the dialog opened."""
    from foamflow.coredb.coredb_writer import CoreDBWriter
    w = CoreDBWriter()
    for name, value in parameters.items():
        if value is None:
            if name in stored:
                w.removeElement(f'{XPATH}/parameter[name="{name}"]')
        elif name not in stored:
            w.addElement(XPATH, _element(name, value))
        elif value != stored[name]['value']:
            w.append(f'{XPATH}/parameter[name="{name}"]/value', value, name)
    return w


def set_runtime(parameters: dict) -> None:
    """The run-time parameters after OK: the edited values are defaults; the
    reader's case overrides of kept parameters stay (FA-A41-1)."""
    from foamflow.coredb.coredb_reader import CoreDBReader
    from foamflow.services.user_parameters import UserParameters
    overrides = {n: v for n, v in CoreDBReader()._arguments.items() if parameters.get(n) is not None}
    CoreDBReader().setParameters(overrides)
    UserParameters().setParameters({**{n: v for n, v in parameters.items() if v is not None}, **overrides})


def apply(parameters: dict, stored: dict):
    """OK of the dialog after :func:`check`: write the store, then set the
    run-time parameters when the store took the write (FF-0356: a refused
    write leaves them as they were). Returns the store's first error message,
    or None."""
    w = writer(parameters, stored)
    if w.write() > 0:
        return w.firstError().toMessage()
    set_runtime(parameters)
    return None


def rows_for(stored: dict, values: dict, remove) -> list:
    """The dialog rows for the operation's input: every stored parameter in
    stored order (its new value from ``values``; hidden when in ``remove``),
    then an added row for each name of ``values`` not stored, and for each
    removed name given a value again (the dialog's remove-then-add)."""
    remove = set(remove)
    rows, added = [], []
    for name, data in stored.items():
        if name in remove:
            rows.append(row(name, str(data['value']), removed=True))
            if name in values:
                added.append(row(name, str(values[name]), added=True))
        else:
            rows.append(row(name, str(values.get(name, data['value']))))
    added += [row(n, str(v), added=True) for n, v in values.items() if n not in stored]
    return rows + added


# ---- FF-0358: a lower-case (or otherwise invalid) name is refused with its own reason ----------
# Batch parameter names stay upper case (BATCH_PARAMETER_PATTERN): a name is used as $NAME in the
# case files, and upper case keeps it apart from OpenFOAM's own keywords, which are lower or camel
# case. The name box used to drop the keys it refused, so a lower-case name arrived empty and was
# refused as "cannot be empty". The box now takes the keys and this check gives the real reason.
INVALID_NAME = ('Parameter name "{name}"{where} is refused: batch parameter names must be upper case '
                '(letters A-Z, digits 0-9 and _, not starting with a digit), so they cannot collide '
                'with OpenFOAM keywords. Enter it in upper case, for example {example}.')


def _example_name(name: str) -> str:
    import re
    example = re.sub(r'[^A-Z0-9_]', '_', (name or '').strip().upper())
    if not example or example[0].isdigit():
        example = 'P_' + example
    return example


def invalid_name_text(name: str, line=None) -> str:
    where = ' at line %d' % line if line is not None else ''
    return INVALID_NAME.format(name=name, where=where, example=_example_name(name))


def _check_names_upper_case(rows) -> tuple:
    """:func:`check`, with an added row whose name breaks BATCH_PARAMETER_PATTERN
    refused as ``invalid_name`` (in row order with the other refusals)."""
    import re
    from foamflow.coredb.batch_parameter_db import BATCH_PARAMETER_EXPRESSION
    rows = list(rows)
    parameters, refusal = _check_names_upper_case.__wrapped__(rows)
    last = refusal['line'] - 1 if refusal is not None else len(rows)
    for i, r in enumerate(rows[:last]):
        name = (r['name'] or '').strip()
        if r['added'] and name and not re.match(BATCH_PARAMETER_EXPRESSION, name):
            return parameters, {'code': 'invalid_name', 'line': i + 1, 'name': name}
    return parameters, refusal


def _refusal_text_invalid_name(refusal: dict) -> str:
    if refusal['code'] == 'invalid_name':
        return invalid_name_text(refusal['name'], refusal.get('line'))
    return _refusal_text_invalid_name.__wrapped__(refusal)


_check_names_upper_case.__wrapped__ = check
check = _check_names_upper_case
_refusal_text_invalid_name.__wrapped__ = refusal_text
refusal_text = _refusal_text_invalid_name
