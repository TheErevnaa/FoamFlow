#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.base.base import BatchableNumber, Vector, Function1Scalar, Function1Vector
from foamflow.base.constants import Function1Type
from foamflow.coredb.coredb_reader import CoreDBReader


class DictionaryHelper:
    def __init__(self):
        self._parameters = CoreDBReader().parameters()

    def boolValue(self, value: bool):
        return 'true' if value else 'false'

    def pFloatValue(self, value: BatchableNumber):
        if value.isParameter():
            return self._parameters[value.parameter()]

        return value.text

    def vectorValue(self, value: Vector):
        return [float(value.x), float(value.y), float(value.z)]

    # A Function1 `table` is a list of (t, value) PAIRS. Wrapping each scalar in
    # its own list makes PyFoam render `((0) (1e-05))` instead of `(0 1e-05)`,
    # and OpenFOAM rejects that with
    #     wrong token type - expected Scalar, found the punctuation token '('
    # The nesting had never been caught because no case in the corpus sets a
    # Function1 to `table` -- every one uses `constant`, whose branch is fine.
    # Found by running a generated momentumTransport in v13 rather than a
    # hand-written equivalent.
    def function1ScalarValue(self, value: Function1Scalar):
        if value.type == Function1Type.CONSTANT:
            return 'constant', self.pFloatValue(value.constant)
        elif value.type == Function1Type.TABLE:
            return 'table', [[r.t, r.v] for r in value.table]

    def function1VectorValue(self, value: Function1Vector):
        if value.type == Function1Type.CONSTANT:
            return 'constant', self.vectorValue(value.constant)
        elif value.type == Function1Type.TABLE:
            return 'table', [[r.t, [r.x, r.y, r.z]] for r in value.table]
