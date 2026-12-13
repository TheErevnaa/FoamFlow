"""Reusable whole-cell selections: definition model, zone map and evaluator.

Pure package: no Qt, no CoreDB.  A matching cell counts with its full volume.
"""
from foamflow.base.selection.cell_selection import (VERSION, Bound, CellSelectionDefinition, Condition,
                                                    DefinitionFormatError, Quantity, Scope, decode, describe,
                                                    encode, validate)
from foamflow.base.selection.cell_selection_eval import (FieldReduction, SelectionEvaluation, evaluate, exterior,
                                                         extract, reduce)

__all__ = ['VERSION', 'Bound', 'CellSelectionDefinition', 'Condition', 'DefinitionFormatError', 'Quantity',
           'Scope', 'decode', 'describe', 'encode', 'validate', 'FieldReduction', 'SelectionEvaluation',
           'evaluate', 'exterior', 'extract', 'reduce']
