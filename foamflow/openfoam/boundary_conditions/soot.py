#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""0/soot -- the input field the mixtureFraction soot model reads.

mixtureFraction.C:63-72 constructs its soot_ field with IOobject::MUST_READ, so
selecting the mixtureFraction soot model without a 0/soot file aborts the run
before the first iteration (finding RAD-C-12). Every other radiation field had
a writer (radiation_g.py, radiation_idefault.py, radiation_qr.py); this one did
not, so the soot option could never have produced a running case.

Shape follows v13's own smallPoolFire2D: a dimensionless field, zero
internally, `calculated` on every patch because the model computes it from the
mixture fraction, and the usual topological types where the mesh demands them.
"""

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition; from foamflow.openfoam.boundary_conditions.constraint_patch_fields import constraint_entry  # noqa: E702


class SootField(BoundaryCondition):
    """Boundary condition writer for the soot mass-fraction field."""

    # smallPoolFire2D writes `dimensions [];`, OpenFOAM's shorthand for the
    # all-zero set. The explicit form is written here so the file states its
    # dimensions rather than relying on a shorthand.
    #
    # This was once also a READ-side workaround: the vendored PyFoam grammar
    # could not parse `[]` at all, so writing the shorthand produced a file the
    # GUI could not read back. That hole is closed at the reader (FF-0093,
    # ParsedParameterFile.p_dimension now carries a `'[' ']'` alternative), so
    # the explicit form here is a statement of style, not a workaround, and
    # nothing depends on it being kept.
    DIMENSIONS = '[0 0 0 0 0 0 0]'

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'soot')
        self._initialValue = 0

    def build0(self):
        if self._data is not None:
            return self

        self._data = {
            'dimensions': self.DIMENSIONS,
            'internalField': ('uniform', self._initialValue),
            'boundaryField': self._constructBoundaryField(),
        }
        return self

    def _constructBoundaryField(self):
        field = {}

        for bcid, name, type_ in self._region.boundaries:
            BoundaryDB.getXPath(bcid)

            if type_ == BoundaryType.EMPTY.value:
                field[name] = self._constructEmpty()
            elif type_ == BoundaryType.SYMMETRY.value:
                field[name] = self._constructSymmetry()
            elif type_ == BoundaryType.WEDGE.value:
                field[name] = self._constructWedge()
            elif type_ in (BoundaryType.CYCLIC.value,
                           BoundaryType.POROUS_JUMP.value,
                           BoundaryType.FAN.value):
                field[name] = self._constructCyclic()
            elif type_ == BoundaryType.NON_CONFORMAL_CYCLIC.value:
                field[name] = self._constructNonConformalCyclic()
            else:
                # v13 uses `calculated` everywhere else: soot is produced by the
                # model from the mixture fraction, never prescribed at a patch.
                field[name] = constraint_entry(self, bcid, type_) or self._constructCalculated()  # FF-0896

        return field
