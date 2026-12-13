#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Model for the v13 dynamicMeshDict ``topoChanger`` block (first-class).

Supports:
- ``meshToMesh`` (remap fields onto pre-generated meshes at listed times,
  used by engine valve open/close events).
- ``refiner``    (AMR adaptive mesh refinement, via :class:`RefinerTopoChanger`).

The ``refiner`` field carries a fully-structured model so the writer and GUI
can work with individual coefficients rather than a raw dict.  The ``meshToMesh``
path remains structured (timesInclude, timesInline, repeat, timeDelta).

When ``changerType`` is REFINER, the ``refiner`` field holds the detail model;
``rawCoeffs`` is still available as an expert escape hatch.
"""
from __future__ import annotations

from dataclasses import dataclass, field as dataClassField
from enum import Enum
from typing import Optional

from foamflow.coredb.libdb import E, nsmap
from foamflow.base.dynamic_mesh.dict_utils import load_dict_text as _loadDictText, dump_dict_text as _dumpDictText


class TopoChangerType(Enum):
    NONE         = 'none'
    MESH_TO_MESH = 'meshToMesh'
    REFINER      = 'refiner'


@dataclass
class TopoChanger:
    """First-class topoChanger model.

    For ``meshToMesh``:
        Use ``timesInclude`` / ``timesInline`` / ``repeat`` / ``timeDelta``.

    For ``refiner``:
        Use the ``refiner`` field (a :class:`~foamflow.base.dynamic_mesh.refiner.RefinerTopoChanger`
        instance) populated via :meth:`RefinerTopoChanger.fromElement`.

    ``rawCoeffs`` provides an expert-only escape hatch for either type.
    """

    changerType: TopoChangerType = TopoChangerType.NONE

    # meshToMesh fields
    timesInclude: str = '$FOAM_CASE/constant/meshTimes'
    timesInline: list = dataClassField(default_factory=list)
    repeat: str = ''
    cycle: str = ''
    begin: str = ''
    timeDelta: str = '1e-6'

    # fvMeshTopoChanger optional `velocityFields` (fvMeshTopoChanger.C:53); written only when set.
    velocityFields: list = dataClassField(default_factory=list)

    # Structured refiner (populated when changerType == REFINER)
    refiner: Optional[object] = None  # RefinerTopoChanger | None

    # Expert passthrough
    rawCoeffs: dict = dataClassField(default_factory=dict)

    @property
    def enabled(self) -> bool:
        return self.changerType != TopoChangerType.NONE

    # ── Serialization ─────────────────────────────────────────────────────

    @classmethod
    def fromElement(cls, e) -> 'TopoChanger':
        if e is None:
            return TopoChanger()

        timesInline = []
        inlineEl = e.find('timesInline', namespaces=nsmap)
        if inlineEl is not None and inlineEl.text:
            timesInline = inlineEl.text.split()

        changerTypeText = e.findtext('changerType', default='none', namespaces=nsmap) or 'none'
        try:
            changerType = TopoChangerType(changerTypeText)
        except ValueError:
            changerType = TopoChangerType.NONE

        # Load structured refiner if present
        refiner = None  # D-DM3 (Q-RDM2-3): kept under any type, as toElement writes it
        refiner_el = e.find('refiner', namespaces=nsmap)
        if changerType == TopoChangerType.REFINER or refiner_el is not None:
            from foamflow.base.dynamic_mesh.refiner import RefinerTopoChanger
            refiner = RefinerTopoChanger.fromElement(refiner_el)

        return TopoChanger(
            changerType=changerType,
            timesInclude=e.findtext('timesInclude', default='$FOAM_CASE/constant/meshTimes',
                                    namespaces=nsmap) or '$FOAM_CASE/constant/meshTimes',
            timesInline=timesInline,
            repeat=e.findtext('repeat', default='', namespaces=nsmap) or '',
            cycle=e.findtext('cycle', default='', namespaces=nsmap) or '',
            begin=e.findtext('begin', default='', namespaces=nsmap) or '',
            timeDelta=e.findtext('timeDelta', default='1e-6', namespaces=nsmap) or '1e-6',
            refiner=refiner,
            velocityFields=(e.findtext('velocityFields', default='', namespaces=nsmap) or '').split(),
            rawCoeffs=_loadDictText(
                e.findtext('rawCoeffs', default='', namespaces=nsmap),
                {},  # D-DM3 (Q-RDM2-3): what toElement wrote, no 'type' added
            ),
        )

    def toElement(self):
        el = E('topoChanger',
               E('changerType', self.changerType.value),
               E('timesInclude', self.timesInclude),
               E('timesInline', ' '.join(str(t) for t in self.timesInline)),
               E('repeat', str(self.repeat)),
               E('cycle', str(self.cycle)),
               E('begin', str(self.begin)),
               E('timeDelta', str(self.timeDelta)),
               E('rawCoeffs', _dumpDictText(self.rawCoeffs)),
               )
        if self.velocityFields:
            el.append(E('velocityFields', ' '.join(self.velocityFields)))
        if self.refiner is not None:
            el.append(self.refiner.toElement())
        return el
