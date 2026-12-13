#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""GG-648: the setAtmBoundaryLayer pre-processing step.

v13 ``applications/utilities/preProcessing/setAtmBoundaryLayer`` evaluates the
atmospheric-boundary-layer profile at the cell centres and at every NON-WALL
patch face and writes it into U, k and epsilon
(setAtmBoundaryLayer.C:86-143); the profile comes from
``system/setAtmBoundaryLayerDict`` (flowDir, zDir, Uref, Zref, z0, zGround and
the optional kappa/Cmu, atmBoundaryLayer.C:113-127).  The stackPlume tutorial
(``tutorials/fluid/stackPlume/Allrun``) runs it before the solver and then, with
its ``copyEntry``, copies the outlet ``value`` into ``freestreamValue`` (U) and
``inletValue`` (k, epsilon), so the outlet reference matches the profile.

The settings live in the optional ``<initialization>/<atmBoundaryLayer>`` block
of a region (schema v65): off when the block is absent or ``enabled`` is false,
so a project that never uses it writes and runs exactly what it did before.
The profile itself is the case-wide ABL inlet condition the ABL inlet boundary
already uses, so the inlet and the initial field cannot disagree.
"""
from __future__ import annotations

import logging; from foamflow.openfoam.generation_report import writer_fault
import re
from pathlib import Path

from PyFoam.Basics.FoamFileGenerator import FoamFileGenerator
from foamflow.coredb import coredb
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.region_db import RegionDB
from foamflow.openfoam.file_system import FileSystem
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

logger = logging.getLogger(__name__)

ABL_XPATH = '/general/atmosphericBoundaryLayer'

# tutorials/fluid/stackPlume/Allrun: copyEntry boundaryField/outlet/value
#   boundaryField/outlet/freestreamValue 0/U ; ... inletValue 0/k, 0/epsilon
OUTLET_COPIES = (('U', 'freestreamValue'), ('k', 'inletValue'), ('epsilon', 'inletValue'))


def atmBoundaryLayerXPath(rname: str) -> str:
    return RegionDB.getXPath(rname) + '/initialization/atmBoundaryLayer'


def atmBoundaryLayerSettings(rname: str, db=None):
    """``{'outletPatches': [..]}`` when the step is on for this region, else None."""
    db = db if db is not None else coredb.CoreDB()
    xpath = atmBoundaryLayerXPath(rname)
    try:
        if not db.exists(xpath) or db.getValue(xpath + '/enabled') != 'true':
            return None
        return {'outletPatches': (db.getValue(xpath + '/outletPatches') or '').split()}
    except LookupError:
        return None


def setAtmBoundaryLayerArgs(rname: str = ''):
    """The utility command line the initialiser runs, or None (step off)."""
    if atmBoundaryLayerSettings(rname) is None:
        return None
    return ['setAtmBoundaryLayer', '-region', rname] if rname else ['setAtmBoundaryLayer']


def _flowDirection(db, rname: str) -> str:
    from foamflow.coredb.boundary_db import BoundaryType, FlowDirectionSpecificationMethod
    method = FlowDirectionSpecificationMethod(db.getValue(ABL_XPATH + '/flowDirection/specMethod'))
    if method == FlowDirectionSpecificationMethod.DIRECT:
        return SetAtmBoundaryLayerDict._vec(db.getVector(ABL_XPATH + '/flowDirection/value'))
    # Surface-normal: the inward normal of the first ABL inlet patch, as the
    # inlet boundary conditions compute it.
    from foamflow.coredb.coredb_reader import CoreDBReader, Region
    from foamflow.openfoam.polymesh.patch_geometry import inwardPatchNormal, PatchGeometryError
    for _bcid, bname, btype in Region(CoreDBReader(), rname).boundaries:
        if btype == BoundaryType.ABL_INLET.value:
            try:
                return SetAtmBoundaryLayerDict._vec(
                    inwardPatchNormal(FileSystem.caseRoot(), rname, bname))
            except PatchGeometryError as e:
                raise ValueError(
                    f'setAtmBoundaryLayer: the surface-normal flow direction of patch "{bname}" '
                    f'cannot be computed ({e}). Specify the flow direction directly.') from e
    raise ValueError('setAtmBoundaryLayer: the flow direction is "surface normal" but the region has '
                     'no ABL inlet patch. Specify the flow direction directly.')


class SetAtmBoundaryLayerDict(DictionaryFile):
    """system/setAtmBoundaryLayerDict, written while the step is on.

    Same values the ABL inlet boundaries write (boundary_condition.py
    ``_constructAtmBoundaryLayerInlet``): z0 and zGround are scalar FIELDS in
    v13 ("z0 uniform 0.01;").
    """

    def __init__(self, rname: str = ''):
        super().__init__(FileSystem.caseRoot(), self.systemLocation(rname), 'setAtmBoundaryLayerDict')
        self._rname = rname

    @staticmethod
    def _vec(v) -> str:
        if isinstance(v, (list, tuple)):
            # AUD-132: the same 15-digit rule as the ABL inlet BC, so inlet and initial field agree
            return '(' + ' '.join(FoamFileGenerator._fixedNumber(c) for c in v) + ')'
        return str(v)

    def build(self):
        if self._data is not None:
            return self
        if atmBoundaryLayerSettings(self._rname) is None:
            return self
        # The writer tree reads through CoreDBReader (batch-resolving): the
        # roughness and ground height are batch-parameterisable leaves.
        db = CoreDBReader()
        self._data = {
            'flowDir': _flowDirection(db, self._rname),
            'zDir': self._vec(db.getVector(ABL_XPATH + '/groundNormalDirection')),
            'Uref': db.getValue(ABL_XPATH + '/referenceFlowSpeed'),
            'Zref': db.getValue(ABL_XPATH + '/referenceHeight'),
            'z0': 'uniform ' + db.getValue(ABL_XPATH + '/surfaceRoughnessLength'),
            'zGround': 'uniform ' + db.getValue(ABL_XPATH + '/minimumZCoordinate'),
        }
        # AUD-023: the optional profile constants the ABL inlet writes
        # (atmBoundaryLayer.C:115-127 lookupOrDefault), under the same rule: only
        # a value that differs from the v13 default, so the initial field and the
        # inlet agree and an untouched project writes what it always did.
        for _k, _d in (('kappa', 0.41), ('Cmu', 0.09), ('Ulower', 0.0),
                       ('kLower', 0.0), ('epsilonLower', 0.0)):
            if db.exists(ABL_XPATH + '/' + _k):
                _v = db.getValue(ABL_XPATH + '/' + _k)
                if str(_v).startswith('$') or float(_v) != _d:
                    self._data[_k] = _v
        return self


# ----------------------------------------------------------------------------
# copyEntry on a written field file
# ----------------------------------------------------------------------------
def _matching(text: str, open_at: int, opener: str, closer: str) -> int:
    """Index of the bracket closing the one at ``open_at`` (-1 when unbalanced)."""
    depth = 0
    for i in range(open_at, len(text)):
        c = text[i]
        if c == opener:
            depth += 1
        elif c == closer:
            depth -= 1
            if depth == 0:
                return i
    return -1


def _entry(block: str, key: str):
    """``(value_start, value_end)`` of ``key <value>;`` in a patch block body, or None.

    The value ends at the first ``;`` outside any ``()``/``{}`` (a nonuniform
    list is one entry).  ``key`` must be a whole word, so ``value`` does not match
    ``inletValue``.
    """
    m = re.search(r'(?<![\w.])' + re.escape(key) + r'(?=\s)\s*', block)
    if not m:
        return None
    start = m.end()
    depth = 0
    for i in range(start, len(block)):
        c = block[i]
        if c in '({':
            depth += 1
        elif c in ')}':
            depth -= 1
        elif c == ';' and depth == 0:
            return start, i
    return None


def copyPatchEntry(text: str, patch: str, src: str, dst: str) -> str:
    """``foamDictionary -entry boundaryField/<patch>/<dst> -set <value of src>``.

    Returns ``text`` unchanged when the patch, the source entry or the target
    entry is missing: only an entry the patch already has is replaced (the
    tutorial's ``copyEntry`` is silent about the rest).
    """
    b = re.search(r'\bboundaryField\s*\{', text)
    if not b:
        return text
    bEnd = _matching(text, b.end() - 1, '{', '}')
    if bEnd < 0:
        return text
    p = re.compile(r'(?<![\w.])' + re.escape(patch) + r'\s*\{').search(text, b.end(), bEnd)
    if not p:
        return text
    pOpen = p.end() - 1
    pEnd = _matching(text, pOpen, '{', '}')
    if pEnd < 0:
        return text
    body = text[pOpen + 1:pEnd]
    s = _entry(body, src)
    d = _entry(body, dst)
    if s is None or d is None:
        return text
    value = body[s[0]:s[1]]
    new = body[:d[0]] + value + body[d[1]:]
    return text[:pOpen + 1] + new + text[pEnd:]


def copyOutletValues(rname: str, caseRoot=None, time=None) -> int:
    """Run the tutorials' copyEntry lines on the written start-time fields.

    Returns how many files changed.  Nothing happens without outlet patches.
    """
    settings = atmBoundaryLayerSettings(rname)
    if not settings or not settings['outletPatches']:
        return 0
    root = Path(caseRoot if caseRoot is not None else FileSystem.caseRoot())
    if time is None:  # the utility reads the start-time directory
        try:
            from foamflow.coredb.run_calculation_db import RunCalculationDB
            time = RunCalculationDB.getStartTime()
        except Exception as exc:  # noqa: BLE001 - fall back to the usual 0
            writer_fault('set_atm_boundary_layer.copyOutletValues', exc); logger.debug('start time lookup failed', exc_info=True)
            time = '0'
    zero = root / str(time)
    if rname and (zero / rname).is_dir():
        zero = zero / rname
    changed = 0
    for field, target in OUTLET_COPIES:
        f = zero / field
        if not f.is_file():
            continue
        text = f.read_bytes().decode('utf8')  # bytes: keep the file's own line endings
        out = text
        for patch in settings['outletPatches']:
            out = copyPatchEntry(out, patch, 'value', target)
        if out != text:
            f.write_bytes(out.encode('utf8'))
            changed += 1
    return changed
