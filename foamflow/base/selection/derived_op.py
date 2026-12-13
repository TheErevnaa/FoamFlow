#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The derived surface operation ``cellSelection`` (a saved whole-cell selection).

A saved cell selection is one ``derivedScaffold`` record with
``operation = 'cellSelection'``, no sources, and ``params`` holding exactly
``cell_selection.encode(definition)`` (the storage contract of build CS).  Its
reference everywhere else is ``scaffold:<uuid>``.

This module registers the operation with ``derived_scaffold`` by adding to its
tables (``OPERATIONS``, ``DEFAULTS``) and by giving the operation its own
``errors()``, ``getDataSet()`` and ``getExportDataSet()``: ``DerivedScaffold``
dispatches on ``operation`` inside those methods, so the three are wrapped at
the end of this module and hand every other operation to the original method
untouched.  ``derived_scaffold`` imports this module on its last line, so the
operation exists whenever derived surfaces do.

Graphics see the outer surface of the selected cells (``exterior``); the
surface export writes the selected volume cells with their ``Volume`` array
(``extract``).  Whole-cell semantics: a matching cell counts with its full
volume.

It also registers the expression reference slot ``cellSelection``: an
expression used in a condition cannot be deleted while a saved selection
uses it.
"""
from __future__ import annotations

import functools
import json

from foamflow.base.scaffold import derived_scaffold as _ds
from foamflow.base.selection.cell_selection import (CellSelectionDefinition, DefinitionFormatError, decode,
                                                    encode, validate)

OPERATION = 'cellSelection'
LABEL = 'Cell selection (whole cells)'
NAME_PREFIX = 'cell-selection'

# The "+ New" menu section the GUI appends after the derived section (stream D
# installs it; the view tuple DERIVED_NEW_MENU is not edited here).
NEW_MENU_SECTION = ('Volumes', ((LABEL, OPERATION),))

# Owner kind of the expression reference slot.
EXPRESSION_SLOT = 'cellSelection'


def defaultDefinition() -> CellSelectionDefinition:
    """The definition of a fresh selection: the whole (single) region."""
    return CellSelectionDefinition()


# ---------------------------------------------------------------- registration
def register() -> None:
    """Add the operation to the derived-surface tables (idempotent).

    ``DEFAULTS[OPERATION]`` is the default definition as a dict whose key order
    is ``encode``'s, so ``newDerivedScaffold`` (``json.dumps(DEFAULTS[op])``)
    stores exactly ``encode(defaultDefinition())``."""
    _ds.OPERATIONS[OPERATION] = (LABEL, NAME_PREFIX, 'CSL-05')
    _ds.DEFAULTS[OPERATION] = json.loads(encode(defaultDefinition()))


def isCellSelection(scaffold) -> bool:
    return isinstance(scaffold, _ds.DerivedScaffold) and scaffold.operation == OPERATION


def definitionOf(scaffold) -> CellSelectionDefinition:
    """The stored definition; ValueError with a readable message when it cannot be decoded."""
    try:
        return decode(scaffold.params or '')
    except DefinitionFormatError as e:
        raise ValueError(f'The cell selection definition is not readable: {e}') from None


def selectionErrors(scaffold) -> list:
    """Why the stored selection cannot be evaluated (empty = fine)."""
    errors = []
    if scaffold.sourceUuids():
        errors.append('A cell selection is built from the mesh, not from other surfaces.')
    try:
        defn = definitionOf(scaffold)
    except ValueError as e:
        return errors + [str(e)]
    return errors + list(validate(defn))


# ---------------------------------------------------------------- mesh lookup
def _named(mBlock) -> dict:
    from vtkmodules.vtkCommonDataModel import vtkCompositeDataSet, vtkMultiBlockDataSet
    out = {}
    if not isinstance(mBlock, vtkMultiBlockDataSet):
        return out
    for i in range(mBlock.GetNumberOfBlocks()):
        if mBlock.HasMetaData(i) and mBlock.GetMetaData(i).Has(vtkCompositeDataSet.NAME()):
            out[mBlock.GetMetaData(i).Get(vtkCompositeDataSet.NAME())] = mBlock.GetBlock(i)
    return out


def regionMesh(mBlock, region: str) -> tuple:
    """(region block, internal mesh) of ``region`` in a reader output.

    ``mBlock`` may be a whole multi-region reader output (the child named
    ``region`` is taken), a single region's block (it holds ``internalMesh``
    itself) or a single-region case.  ValueError names the regions read when
    ``region`` is not there."""
    from vtkmodules.vtkCommonDataModel import vtkMultiBlockDataSet
    children = _named(mBlock)
    if region and isinstance(children.get(region), vtkMultiBlockDataSet):
        block = children[region]
    elif 'internalMesh' in children:
        block = mBlock
    else:
        regions = sorted(n for n, b in children.items()
                         if isinstance(b, vtkMultiBlockDataSet) and 'internalMesh' in _named(b))
        if not region:
            raise ValueError('This case has several regions; the cell selection must name one '
                             f'({", ".join(regions)}).')
        raise ValueError(f'Region "{region}" is not in the mesh that was read'
                         + (f' (regions: {", ".join(regions)})' if regions else '') + '.')
    internal = _named(block).get('internalMesh')
    if internal is None:
        raise ValueError(f'Region "{region}" has no internal mesh in what was read.')
    return block, internal


def caseRoot():
    """The open case's folder, or None (a cell-set scope then reports it)."""
    try:
        from foamflow.openfoam.file_system import FileSystem
        return FileSystem.caseRoot() if FileSystem.hasCase() else None
    except Exception:       # noqa: BLE001 - no case machinery: the set scope says so
        return None


# ---------------------------------------------------------------- expressions
def _expressionTable() -> list:
    from foamflow.base.expression.expression import ExpressionManager
    return list(ExpressionManager.getExpressions())


def resolveExpression(expressionId: str, region: str = '', expressions=None) -> tuple:
    """(output array name | None, reason) of a saved expression for ``region``.

    The array name is the expression's output field name (what its function
    object writes and the reader returns).  Whether the field exists at a time
    is checked by the evaluator on the mesh it reads."""
    try:
        table = _expressionTable() if expressions is None else list(expressions)
    except Exception as e:      # noqa: BLE001 - no CoreDB / no project: unavailable, with why
        return None, f'expression "{expressionId}" cannot be looked up here ({e})'
    x = next((e for e in table if str(e.uuid) == str(expressionId)), None)
    if x is None:
        return None, f'expression "{expressionId}" no longer exists'
    own = getattr(x, 'region', '') or ''
    if region and own and own != region:
        return None, f'expression "{x.name}" belongs to region "{own}", not to region "{region}"'
    from foamflow.openfoam.function_objects.expression_resolver import expression_field_name
    return expression_field_name(x), ''


def makeExpressionResolver(defn: CellSelectionDefinition, expressions=None):
    """A ``fieldResolver(expressionId) -> (arrayName | None, reason)`` for the
    expression conditions of ``defn``.

    Every id is looked up NOW (on the calling thread, where CoreDB may be
    read) and the answers are kept, so the evaluator can call the resolver from
    the VTK worker thread without touching CoreDB."""
    ids = {c.quantity.expressionId for c in defn.conditions if c.quantity.kind == 'expression'}
    answers = {i: resolveExpression(i, defn.region, expressions) for i in ids if i}

    def resolve(expressionId):
        if expressionId in answers:
            return answers[expressionId]
        return resolveExpression(expressionId, defn.region, expressions)
    return resolve


def _expressionConsumers(expression) -> list:
    """Expression reference slot: the saved selections that use ``expression``."""
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    key = str(expression.uuid)
    out = []
    for s in list(ScaffoldsDB().getScaffolds().values()):
        if not isCellSelection(s):
            continue
        try:
            defn = decode(s.params or '')
        except DefinitionFormatError:
            continue
        if any(c.quantity.kind == 'expression' and c.quantity.expressionId == key for c in defn.conditions):
            out.append((EXPRESSION_SLOT, str(s.uuid), s.name, 'conditions'))
    return out


def registerExpressionSlot() -> None:
    from foamflow.base.expression import expression
    expression.register_reference_slot(EXPRESSION_SLOT, _expressionConsumers)


# ---------------------------------------------------------------- building
async def _runVtk(fn):
    """Run ``fn`` in the VTK worker thread when the GUI's VTK lock exists,
    inline otherwise (a headless caller without an event-loop lock)."""
    from foamflow_core import vtk_threads
    if vtk_threads.vtkThreadLock is None:
        return fn()
    return await vtk_threads.vtk_run_in_thread(fn)


async def _selection(scaffold, mBlock):
    """(internal mesh, evaluation) of the stored selection on ``mBlock``."""
    from foamflow.base.selection.cell_selection_eval import evaluate
    errors = selectionErrors(scaffold)
    if errors:
        raise ValueError(errors[0])
    defn = definitionOf(scaffold)
    block, internal = regionMesh(mBlock, defn.region)
    root = caseRoot()
    resolver = makeExpressionResolver(defn)

    def build():
        return evaluate(defn, block, internal, caseRoot=root, fieldResolver=resolver)
    evaluation = await _runVtk(build)
    if evaluation.status == 'unavailable':
        raise ValueError(f'{scaffold.name}: {evaluation.reason}')
    return internal, evaluation


async def selectionSurface(scaffold, mBlock):
    """The outer surface of the selected cells (what a graphic shows)."""
    from foamflow.base.selection.cell_selection_eval import exterior
    internal, evaluation = await _selection(scaffold, mBlock)
    return await _runVtk(lambda: exterior(internal, evaluation))


async def selectionCells(scaffold, mBlock):
    """The selected volume cells with every array plus ``Volume`` (what Export writes)."""
    from foamflow.base.selection.cell_selection_eval import extract
    internal, evaluation = await _selection(scaffold, mBlock)
    return await _runVtk(lambda: extract(internal, evaluation))


# ---------------------------------------------------------------- dispatch seam
def _install() -> None:
    cls = _ds.DerivedScaffold
    if getattr(cls, '_cellSelectionInstalled', False):
        return
    plainErrors, plainGetDataSet, plainExport = cls.errors, cls.getDataSet, cls.getExportDataSet

    @functools.wraps(plainErrors)
    def errors(self):
        if self.operation == OPERATION:
            return selectionErrors(self)
        return plainErrors(self)

    @functools.wraps(plainGetDataSet)
    async def getDataSet(self, mBlock):
        if self.operation == OPERATION:
            return await selectionSurface(self, mBlock)
        return await plainGetDataSet(self, mBlock)

    @functools.wraps(plainExport)
    async def getExportDataSet(self, mBlock):
        if self.operation == OPERATION:
            return await selectionCells(self, mBlock)
        return await plainExport(self, mBlock)

    cls.errors = errors
    cls.getDataSet = getDataSet
    cls.getExportDataSet = getExportDataSet
    cls._cellSelectionInstalled = True


register()
_install()
registerExpressionSlot()
