#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Structured model for the ``displacementLayeredMotion`` motion solver.

OpenFOAM Foundation v13 source evidence:
  src/motionSolvers/displacement/layeredSolver/

No v13 tutorial usage was confirmed during the V2 audit.  This model is
marked ``expert_only`` in the capability catalog and must not be presented
as a general-purpose Fluent-equivalent dynamic layering feature.

The field names in this model are taken directly from the OpenFOAM 13
source; any parameter not confirmed by source inspection should use
``rawCoeffs`` rather than a first-class field.
"""
from __future__ import annotations

from dataclasses import dataclass, field as dataClassField
from typing import List

from foamflow.coredb.libdb import E, nsmap
from foamflow.base.dynamic_mesh.dict_utils import (
    load_dict_text as _loadDictText,
    dump_dict_text as _dumpDictText,
)


@dataclass
class LayeredMotionSolver:
    """Structured model for ``displacementLayeredMotion`` motion solver.

    This solver moves mesh layers by interpolating displacement between
    a set of fixed-displacement patches.  It is distinct from Fluent's
    "dynamic layering" — it does not add or remove cell layers.

    Attributes:
        diffusivity:  Diffusivity scheme for the displacement field.
                      Typical value: "inverseDistance (patch1 patch2)".
        rawCoeffs:    Expert passthrough for any undocumented coefficients.
    """

    diffusivity: str = 'inverseDistance'
    rawCoeffs: dict  = dataClassField(default_factory=dict)

    @classmethod
    def fromElement(cls, e) -> 'LayeredMotionSolver':
        if e is None:
            return cls()
        return cls(
            diffusivity=e.findtext('diffusivity', default='inverseDistance',
                                   namespaces=nsmap) or 'inverseDistance',
            rawCoeffs=_loadDictText(
                e.findtext('rawCoeffs', default='', namespaces=nsmap)
            ),
        )

    def toElement(self):
        return E('layeredMotionSolver',
                 E('diffusivity', self.diffusivity),
                 E('rawCoeffs', _dumpDictText(self.rawCoeffs)))

    def validate(self) -> List[str]:
        errors = []
        if not self.diffusivity.strip():
            errors.append('displacementLayeredMotion: diffusivity must not be empty.')
        return errors

    def asDict(self) -> dict:
        """Return the OpenFOAM motionSolver coefficients dict."""
        d: dict = {
            'motionSolver': 'displacementLayeredMotion',
            'displacementLayeredMotionCoeffs': {
                'diffusivity': self.diffusivity,
            },
        }
        # Expert passthrough
        coeffs = d['displacementLayeredMotionCoeffs']
        for k, v in self.rawCoeffs.items():
            coeffs.setdefault(k, v)
        return d
