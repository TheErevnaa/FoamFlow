#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""AK FU2: how a batch design was made, stored with the batch table.

The record (method, seed, sample count, parameters) that the design-of-experiments
dialog builds is kept as an attribute of the ``BatchCases`` table in the project's
HDF5 file (the same node, written in the same store session style as the table).
Writing the table replaces the node, so a table write without a record clears it.

A study imported from a file, typed by hand or saved before this change has no
record and shows ``Design: not recorded``; a method is never guessed.  A table
changed after generation (cases added, changed or deleted) keeps its record marked
``edited``, since the stored values no longer equal the generated sequence.

S4-6: moved here from view/solution/run/batch_design_record.py (which re-exports
these names) so the run commands use it without importing the view package.
"""

import json
import logging
from pathlib import Path

import pandas as pd
from PySide6.QtCore import QCoreApplication


# the logger keeps the name it had in the view module
logger = logging.getLogger('foamflow.view.solution.run.batch_design_record')

ATTRIBUTE = 'foamflowDesignRecord'
RECORD_VERSION = 1

_METHOD_LABELS = {
    'lhs': 'Latin hypercube',
    'sobol': 'Sobol',
    'fullFactorial': 'Full factorial',
}


def _tr(text):
    return QCoreApplication.translate('BatchDesignRecord', text)


def _storePath(fileDB):
    """The working HDF5 file of a real FileDB, or None (test doubles have none)."""
    path = getattr(fileDB, 'workingCopyPath', None)
    return path if isinstance(path, Path) else None


def readRecord(fileDB, key):
    """The stored record of table *key*, or None when there is none."""
    path = _storePath(fileDB)
    if path is None or not path.is_file():
        return None
    try:
        with pd.HDFStore(path, mode='r') as store:
            if f'/{key}' not in store.keys():
                return None
            text = getattr(store.get_storer(key).attrs, ATTRIBUTE, None)
    except Exception:  # noqa: BLE001 -- an unreadable record is "not recorded"
        logger.warning('Could not read the batch design record', exc_info=True)
        return None
    if not text:
        return None
    try:
        record = json.loads(text)
    except (TypeError, ValueError):
        logger.warning('Batch design record is not valid JSON; shown as not recorded')
        return None
    return record if isinstance(record, dict) and record.get('method') else None


def writeRecord(fileDB, key, record) -> bool:
    """Store *record* on table *key* (which must already be written); None removes it.

    Returns False when the record could not be written; the table then shows
    ``not recorded`` (honest), never a stale record."""
    path = _storePath(fileDB)
    if path is None or not path.is_file():
        return False
    try:
        with pd.HDFStore(path) as store:
            if f'/{key}' not in store.keys():
                return False
            attrs = store.get_storer(key).attrs
            if record is None:
                if ATTRIBUTE in attrs._v_attrnames:
                    delattr(attrs, ATTRIBUTE)
            else:
                setattr(attrs, ATTRIBUTE, json.dumps(record, sort_keys=True))
        return True
    except Exception:  # noqa: BLE001
        logger.warning('Could not write the batch design record', exc_info=True)
        return False


def newRecord(design, caseCount):
    """The record to store for a design just generated (None when there is none)."""
    if not design or not design.get('method'):
        return None
    record = {k: v for k, v in dict(design).items()}
    record.setdefault('samples', int(caseCount))
    record['edited'] = False
    record['version'] = RECORD_VERSION
    return record


def edited(record):
    """*record* marked as changed after generation (None stays None)."""
    if record is None:
        return None
    record = dict(record)
    record['edited'] = True
    return record


def recordAfterImport(oldRecord, plan, design, hadCases):
    """The record after applying an import *plan*.

    A replacement, or an import into an empty list, takes the new design's record
    (None for a file import). An import merged into an existing list keeps the old
    record, marked edited when it added or changed cases."""
    if not plan.cases:
        return None
    if plan.replace or not hadCases:
        return newRecord(design, len(plan.cases))
    if oldRecord is None:
        return None
    if plan.added or plan.changed:
        return edited(oldRecord)
    return oldRecord


def designLine(record) -> str:
    """One read-only line, e.g. ``Design: Sobol, seed 42, 16 samples``."""
    if not record:
        return _tr('Design: not recorded')
    method = record.get('method')
    parts = [_METHOD_LABELS.get(method, str(method))]
    if method == 'fullFactorial':
        levels = [str(p.get('levels')) for p in record.get('parameters') or [] if p.get('levels')]
        if levels:
            parts.append(_tr('levels {0}').format(' x '.join(levels)))
    elif record.get('seed') is not None:
        parts.append(_tr('seed {0}').format(record['seed']))
    if record.get('samples') is not None:
        parts.append(_tr('{0} samples').format(record['samples']))
    text = _tr('Design: ') + ', '.join(parts)
    if record.get('edited'):
        text += _tr(' (table edited afterwards)')
    return text
