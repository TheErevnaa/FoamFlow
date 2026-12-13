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
"""

# S4-6: the rules live in foamflow/commands/run/design_record.py; the names stay here
from foamflow.commands.run.design_record import (  # noqa: F401
    ATTRIBUTE,
    RECORD_VERSION,
    _METHOD_LABELS,
    _tr,
    _storePath,
    readRecord,
    writeRecord,
    newRecord,
    edited,
    recordAfterImport,
    designLine,
    logger,
)
