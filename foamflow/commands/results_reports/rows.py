# -*- coding: utf-8 -*-
"""Report tables as text and files (moved, unchanged, from
``foamflow/view/results/reports/report_export.py``, which imports them back).

A report dialog's Copy, Export CSV and Export Markdown buttons render the
dialog's table with these functions; ``results.reports.rows_text`` and
``results.reports.rows_export`` run them for any caller.
"""
from __future__ import annotations

import csv
import io
import numbers
import os
import tempfile
from pathlib import Path


def rowsToCsv(headers, rows) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(headers)
    writer.writerows(rows)
    return buf.getvalue()


def _mdCell(value) -> str:
    """FA-A78-19: a pipe would add a column and a line break would split the row."""
    text = str(value).replace('|', r'\|')
    return ' '.join(text.splitlines()) if text.splitlines() else text


def rowsToMarkdown(headers, rows) -> str:
    lines = [
        '| ' + ' | '.join(_mdCell(h) for h in headers) + ' |',
        '| ' + ' | '.join('---' for _ in headers) + ' |',
    ]
    for row in rows:
        lines.append('| ' + ' | '.join(_mdCell(c) for c in row) + ' |')
    return '\n'.join(lines)


def _formatCell(value, precision: int):
    """A report number at the export precision (D-27).

    Every real that is not an integer counts -- numpy.float64/float32 from a
    parsed post file included; labels (int, bool) and text pass through, and a
    missing value (None, a failed boundary) exports as an empty cell.
    """
    if value is None:
        return ''
    if isinstance(value, numbers.Real) and not isinstance(value, (bool, numbers.Integral)):
        return f'{float(value):.{precision}g}'
    return value


def _formatRows(rows, precision: int):
    return [[_formatCell(cell, precision) for cell in row] for row in rows]


def _unitsFromHeaders(headers, rows=None):
    """The units row: a header's trailing '[unit]' or '(unit)'; a 'value' column
    takes the unit a 'unit' column of the rows gives when every row agrees
    (GH U-2: the classic reports export their unit as a column)."""
    units = []
    for header in headers:
        text = str(header).strip()
        if text.endswith(']') and '[' in text:
            units.append(text[text.rfind('[') + 1:-1])
        elif '(' in text and ')' in text and text.rfind(')') > text.rfind('('):
            units.append(text[text.rfind('(') + 1:text.rfind(')')])
        else:
            units.append('')
    names = [str(h).strip().lower() for h in headers]
    if rows and 'unit' in names and 'value' in names:
        iu, iv = names.index('unit'), names.index('value')
        found = {str(r[iu]) for r in rows if iu < len(r) and r[iu] not in (None, '')}
        if len(found) == 1 and not units[iv]:
            units[iv] = found.pop()
    return units


def _selectColumns(headers, rows, columns):
    headers = [headers[i] for i in columns if 0 <= i < len(headers)]
    selectedRows = []
    for row in rows:
        selectedRows.append([row[i] if i < len(row) else '' for i in columns])
    return headers, selectedRows


def _selectRows(rows, options):
    scope = options.get('rowScope', 'all')
    if scope == 'nonempty':
        # FA-RR1-4: a None cell (no value) is empty, not the text 'None'
        return [row for row in rows if any(cell is not None and str(cell).strip() for cell in row)]
    if scope == 'range':
        start = min(options.get('rowStart', 0), options.get('rowEnd', 0))
        end = max(options.get('rowStart', 0), options.get('rowEnd', 0))
        return rows[max(0, start):max(0, end) + 1]
    return rows


def copyText(headers, rows, sep='\t') -> str:
    """The text Copy puts on the clipboard (numbers at 9 significant digits)."""
    lines = [sep.join(str(h) for h in headers)]
    lines.extend(sep.join(str(c) for c in row) for row in _formatRows(rows, 9))
    return '\n'.join(lines)


def renderExport(headers, rows, options, existingSize: int = 0) -> str:
    """The text an export writes; raises ValueError before any file is touched."""
    headers, rows = _selectColumns(headers, rows, options['columns'])
    rows = _selectRows(rows, options)
    rows = _formatRows(rows, options['precision'])
    unitRow = _unitsFromHeaders(headers, rows) if options['units'] else None
    append = bool(options['append']) and existingSize > 0
    if options['kind'] == 'csv':
        delimiter = options['delimiter']
        if not isinstance(delimiter, str) or len(delimiter) != 1:
            raise ValueError('The CSV delimiter must be exactly one character.')
        buf = io.StringIO(newline='')
        writer = csv.writer(buf, delimiter=delimiter)
        if options['headers']:
            writer.writerow(headers)
        if unitRow is not None:
            writer.writerow(unitRow)
        writer.writerows(rows)
        return buf.getvalue()
    if options['kind'] == 'txt':
        lines = []
        if options['headers']:
            lines.append('\t'.join(str(h) for h in headers))
        if unitRow is not None:
            lines.append('\t'.join(str(u) for u in unitRow))
        lines.extend('\t'.join(str(c) for c in row) for row in rows)
        return ('\n' if append else '') + '\n'.join(lines)
    markdownRows = rows
    if unitRow is not None:
        markdownRows = [unitRow] + markdownRows
    return ('\n\n' if append else '') + rowsToMarkdown(
        headers if options['headers'] else [''] * len(headers), markdownRows)


def writeExport(path: Path, headers, rows, options):
    """Render first, then write: a replaced file goes through a temp file."""
    path = Path(path)
    existingSize = path.stat().st_size if path.exists() else 0
    text = renderExport(headers, rows, options, existingSize)
    newline = '' if options['kind'] == 'csv' else None
    if options['append'] and existingSize:
        with path.open('a', newline=newline, encoding='utf-8') as f:
            f.write(text)
        return
    fd, tmp = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp',
                               dir=str(path.parent))
    try:
        with os.fdopen(fd, 'w', newline=newline, encoding='utf-8') as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# The export options a caller gives (ReportExportDialog.options() without 'path').
EXPORT_DEFAULTS = {'kind': 'csv', 'headers': True, 'units': False, 'columns': None, 'rowScope': 'all',
                   'rowStart': 0, 'rowEnd': 0, 'append': False, 'delimiter': ',', 'precision': 9}
EXPORT_KINDS = ('csv', 'md', 'txt')
ROW_SCOPES = ('all', 'nonempty', 'range')


def export_options_refusals(options: dict, column_count: int) -> list:
    """Plain-dict rule: what is wrong with an export option set ([] when fine).
    Each item is (key, code, message)."""
    out = []
    o = options
    if o.get('kind') not in EXPORT_KINDS:
        out.append(('kind', 'not_a_choice', f'kind must be one of {", ".join(EXPORT_KINDS)}'))
    if o.get('rowScope') not in ROW_SCOPES:
        out.append(('rowScope', 'not_a_choice', f'rowScope must be one of {", ".join(ROW_SCOPES)}'))
    for key in ('rowStart', 'rowEnd', 'precision'):
        v = o.get(key)
        if isinstance(v, bool) or not isinstance(v, int):
            out.append((key, 'not_an_integer', f'{key} must be a whole number'))
    if isinstance(o.get('precision'), int) and not isinstance(o.get('precision'), bool) \
            and not 1 <= o['precision'] <= 16:
        out.append(('precision', 'out_of_range', 'precision must be 1..16 (the dialog offers 1..16)'))
    cols = o.get('columns')
    if not isinstance(cols, (list, tuple)) or not all(isinstance(c, int) and not isinstance(c, bool)
                                                      for c in cols):
        out.append(('columns', 'wrong_type', 'columns must be a list of column indices'))
    for key in ('headers', 'units', 'append'):
        if not isinstance(o.get(key), bool):
            out.append((key, 'wrong_type', f'{key} must be true or false'))
    return out


def complete_options(options: dict, column_count: int) -> dict:
    """``options`` over the defaults; no columns (or none ticked) means every column,
    as the dialog does."""
    o = dict(EXPORT_DEFAULTS)
    o.update({k: v for k, v in (options or {}).items() if k != 'path'})
    if not o.get('columns'):
        o['columns'] = list(range(column_count))
    return o


__all__ = ['rowsToCsv', 'rowsToMarkdown', 'renderExport', 'writeExport', 'copyText',
           'export_options_refusals', 'complete_options', 'EXPORT_DEFAULTS', 'EXPORT_KINDS', 'ROW_SCOPES']
