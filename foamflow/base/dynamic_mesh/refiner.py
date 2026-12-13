#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Structured model for the v13 ``refiner`` topoChanger block.

OpenFOAM Foundation v13 evidence: ``damBreak3D``, ``floatingObject``,
``rotatingCube``, ``sloshingTank3D3DoF``.

The ``refiner`` topoChanger refines and coarsens mesh cells dynamically
based on a scalar field threshold.  Key parameters:

- ``field``             : the scalar field to drive refinement (e.g. alpha.water)
- ``lowerRefineLevel``  : cells below this value are marked for coarsening
- ``upperRefineLevel``  : cells above this value are marked for refinement
- ``unrefineLevel``     : point-based unrefinement threshold
- ``nBufferLayers``     : buffer layers between refinement levels
- ``maxRefinement``     : maximum refinement level depth
- ``maxCells``          : maximum total cell count (safety cap)
- ``dumpLevel``         : write refinement level field to disk (0 = off)
- ``correctFluxes``     : list of (flux-field, correction-method) pairs
- ``cellZone``          : optional cell zone to restrict refinement to
- ``rawCoeffs``         : expert passthrough for unknown coefficients

``correctFluxes`` example (VOF case)::

    correctFluxes
    (
        (phi none)
        (nHatf none)
        (rhoPhi none)
        (alphaPhi0.water none)
        (ghf none)
        (flux(alpha.water) none)
    );

Use :meth:`PRESET_VOF` or :meth:`PRESET_SINGLE_PHASE` for common defaults.
"""
from __future__ import annotations

from dataclasses import dataclass, field as dataClassField
from typing import List, Tuple

from foamflow.coredb.libdb import E, nsmap
from foamflow.base.dynamic_mesh.dict_utils import load_dict_text as _loadDictText, dump_dict_text as _dumpDictText

# ── Flux-correction presets ────────────────────────────────────────────────────

#: Common flux pairs for incompressible single-phase cases
CORRECT_FLUXES_SINGLE_PHASE: List[Tuple[str, str]] = [
    ('phi', 'none'),
]

#: Common flux pairs for VOF two-phase cases (alpha.water phase)
CORRECT_FLUXES_VOF: List[Tuple[str, str]] = [
    ('phi', 'none'),
    ('nHatf', 'none'),
    ('rhoPhi', 'none'),
    ('alphaPhi0.water', 'none'),
    ('ghf', 'none'),
    ('flux(alpha.water)', 'none'),
]


def _default_correct_fluxes() -> List[Tuple[str, str]]:
    return []


@dataclass
class RefinerTopoChanger:
    """Structured model for the OpenFOAM v13 ``refiner`` topoChanger.

    Attributes:
        field:              Scalar field used as the refinement indicator.
        lowerRefineLevel:   Cells with field < this value are candidates for coarsening.
        upperRefineLevel:   Cells with field > this value are candidates for refinement.
        unrefineLevel:      Unrefinement threshold (point-based, typically 10).
        nBufferLayers:      Number of buffer layers between refinement levels (≥ 1).
        maxRefinement:      Maximum refinement depth from the base mesh.
        maxCells:           Hard cap on total cell count (safety limit).
        dumpLevel:          If > 0, write refinement level field to time directories.
        correctFluxes:      List of (flux-field-name, correction-method) pairs.
        cellZone:           Restrict refinement to this cell zone (empty = whole mesh).
        rawCoeffs:          Expert passthrough dict for unsupported coefficients.
    """

    field: str = 'alpha.water'
    refineInterval: int = 1
    lowerRefineLevel: float = 0.001
    upperRefineLevel: float = 0.999
    unrefineLevel: float = 10.0
    nBufferLayers: int = 1
    maxRefinement: int = 2
    maxCells: int = 200000
    dumpLevel: int = 0
    correctFluxes: List[Tuple[str, str]] = dataClassField(default_factory=_default_correct_fluxes)
    cellZone: str = ''
    # refiner_fvMeshTopoChanger.C:1398-1420 (SMC-044): per-region refinement entries
    refinementRegions: dict = dataClassField(default_factory=dict)
    # fvMeshTopoChanger.C:53: extra fields mapped as velocities
    velocityFields: List[str] = dataClassField(default_factory=list)
    rawCoeffs: dict = dataClassField(default_factory=dict)

    # ── Presets ──────────────────────────────────────────────────────────

    @classmethod
    def PRESET_VOF(cls, field: str = 'alpha.water', **kwargs) -> 'RefinerTopoChanger':
        """Return a pre-populated refiner for a VOF two-phase case."""
        fluxes = list(CORRECT_FLUXES_VOF)
        # Patch the phase-specific flux name to match field
        phase = field.split('.')[-1] if '.' in field else field
        fluxes = [
            (f.replace('alpha.water', field).replace('water', phase), m)
            for f, m in fluxes
        ]
        return cls(field=field, correctFluxes=fluxes, **kwargs)

    @classmethod
    def PRESET_SINGLE_PHASE(cls, **kwargs) -> 'RefinerTopoChanger':
        """Return a pre-populated refiner for a single-phase case."""
        return cls(correctFluxes=list(CORRECT_FLUXES_SINGLE_PHASE), **kwargs)

    # ── Serialization ─────────────────────────────────────────────────────

    @classmethod
    def fromElement(cls, e) -> 'RefinerTopoChanger':
        if e is None:
            return cls()

        # Parse correctFluxes list of space-separated pairs
        fluxes: List[Tuple[str, str]] = []
        for fe in e.findall('fluxPair', namespaces=nsmap):
            field_name = fe.findtext('name', default='', namespaces=nsmap) or ''
            method = fe.findtext('method', default='none', namespaces=nsmap) or 'none'
            if field_name:
                fluxes.append((field_name, method))

        return cls(
            field=e.findtext('field', default='alpha.water', namespaces=nsmap) or 'alpha.water',
            refineInterval=int(e.findtext('refineInterval', default='1', namespaces=nsmap) or 1),
            lowerRefineLevel=float(e.findtext('lowerRefineLevel', default='0.001', namespaces=nsmap) or 0.001),
            upperRefineLevel=float(e.findtext('upperRefineLevel', default='0.999', namespaces=nsmap) or 0.999),
            unrefineLevel=float(e.findtext('unrefineLevel', default='10.0', namespaces=nsmap) or 10.0),
            nBufferLayers=int(e.findtext('nBufferLayers', default='1', namespaces=nsmap) or 1),
            maxRefinement=int(e.findtext('maxRefinement', default='2', namespaces=nsmap) or 2),
            maxCells=int(e.findtext('maxCells', default='200000', namespaces=nsmap) or 200000),
            dumpLevel=int(e.findtext('dumpLevel', default='0', namespaces=nsmap) or 0),
            correctFluxes=fluxes,
            cellZone=e.findtext('cellZone', default='', namespaces=nsmap) or '',
            refinementRegions=_loadDictText(e.findtext('refinementRegions', default='', namespaces=nsmap)),
            velocityFields=(e.findtext('velocityFields', default='', namespaces=nsmap) or '').split(),
            rawCoeffs=_loadDictText(e.findtext('rawCoeffs', default='', namespaces=nsmap)),
        )

    def toElement(self):
        el = E('refiner',
               E('field', self.field),
               E('refineInterval', str(self.refineInterval)),
               E('lowerRefineLevel', str(self.lowerRefineLevel)),
               E('upperRefineLevel', str(self.upperRefineLevel)),
               E('unrefineLevel', str(self.unrefineLevel)),
               E('nBufferLayers', str(self.nBufferLayers)),
               E('maxRefinement', str(self.maxRefinement)),
               E('maxCells', str(self.maxCells)),
               E('dumpLevel', str(self.dumpLevel)),
               E('cellZone', self.cellZone),
               E('rawCoeffs', _dumpDictText(self.rawCoeffs)),
               *([E('refinementRegions', _dumpDictText(self.refinementRegions))]
                 if self.refinementRegions else []),
               *([E('velocityFields', ' '.join(self.velocityFields))] if self.velocityFields else []),
               )
        for flux_name, method in self.correctFluxes:
            el.append(E('fluxPair',
                        E('name', flux_name),
                        E('method', method)))
        return el

    # ── Validation helpers ─────────────────────────────────────────────────

    def validate(self) -> List[str]:
        """Return a list of validation error strings; empty means OK."""
        errors = []
        if not self.field.strip():
            errors.append("Refinement field must not be empty.")
        if self.lowerRefineLevel >= self.upperRefineLevel:
            errors.append(
                f"lowerRefineLevel ({self.lowerRefineLevel}) must be strictly less "
                f"than upperRefineLevel ({self.upperRefineLevel})."
            )
        if self.refineInterval < 1:
            errors.append(f"refineInterval must be >= 1 (got {self.refineInterval}).")
        if self.nBufferLayers < 1:
            errors.append(f"nBufferLayers must be ≥ 1 (got {self.nBufferLayers}).")
        if self.maxRefinement < 1:
            errors.append(f"maxRefinement must be ≥ 1 (got {self.maxRefinement}).")
        if self.maxCells < 1000:
            errors.append(
                f"maxCells ({self.maxCells}) is unusually small. "
                "Typical values are ≥ 10000."
            )
        return errors

    # ── Dict building (for the writer) ────────────────────────────────────

    def asDict(self) -> dict:
        """Return the OpenFOAM dictionary representation."""
        d: dict = {
            'type': 'refiner',
            'libs': ['"libfvMeshTopoChangers.so"'],
            'refineInterval': self.refineInterval,
            'field': self.field,
            'lowerRefineLevel': self.lowerRefineLevel,
            'upperRefineLevel': self.upperRefineLevel,
            # MA-066 (user decision "Drop it"): v13's refiner does not read
            # unrefineLevel, so it is no longer written to dynamicMeshDict.
            'nBufferLayers': self.nBufferLayers,
            'maxRefinement': self.maxRefinement,
            'maxCells': self.maxCells,
            'dumpLevel': self.dumpLevel,
        }
        if self.correctFluxes:
            d['correctFluxes'] = [[fn, m] for fn, m in self.correctFluxes]
        if self.cellZone.strip():
            d['cellZone'] = self.cellZone
        if self.refinementRegions:
            d['refinementRegions'] = self.refinementRegions
        if self.velocityFields:
            d['velocityFields'] = list(self.velocityFields)
        # Raw coefficients last (expert passthrough)
        if self.rawCoeffs:
            for k, v in self.rawCoeffs.items():
                if k != 'type':
                    d.setdefault(k, v)
        return d
