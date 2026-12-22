#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The surface window starts from the case (R11.26).

* RG-149: the box of a bounded plane goes with the plane while it is typed or dragged.
* RG-131: a new iso-surface, iso-clip or threshold starts in the middle of its field's range, not at 0.
* RG-132: Compute, Compute range, Export and Plot along it read the mesh the preview reads, so they work with no
  graphic on the view.
* RG-143: streamlines list vector fields only and start on Velocity.  RG-130: "Offset from walls" lists walls only.
* Enter in a field no longer presses a button of the window (it opened Advanced).

Installed at the end of surface_editor.py, so no line of that module moves (FF-H712).
"""
from __future__ import annotations

import asyncio
import logging
import math

from PySide6.QtWidgets import QPushButton

logger = logging.getLogger(__name__)

RANGE_KINDS = ('isoSurface', 'isoClip', 'surfaceThreshold')


def middleOf(lo: float, hi: float) -> float:
    """The middle of (lo, hi) in four digits, or exactly where four digits leave the range."""
    middle = 0.5 * (lo + hi)
    short = float(f'{middle:.4g}')
    return short if lo < short < hi else middle


async def caseMesh(editor):
    """The mesh the preview cuts: the graphic's on the view, else the case's at its last time; None without results."""
    preview = editor.preview()
    mesh = preview._mesh()
    return await mesh.mesh() if hasattr(mesh, 'mesh') else mesh


def wallNames():
    """The case's wall patches; None when the case names no boundary types (no project open)."""
    try:
        from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
        if not BoundaryDB.getBoundarySelectorItems():
            return None
        walls = [t for t in BoundaryType if t in (BoundaryType.WALL, BoundaryType.THERMO_COUPLED_WALL)]
        return list(dict.fromkeys(item.text for item in BoundaryDB.getBoundarySelectorItems(walls)))
    except Exception:       # noqa: BLE001 - no project: the list the mesh gives
        logger.debug('wall patches unknown', exc_info=True)
        return None


def _running() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def install(se, derived) -> None:
    Editor = se.SurfaceEditor

    # ------------------------------------------------------- the box follows
    plainChanged = Editor._changed

    def _changed(self, *args):
        if not self._loading and self._kind == 'plane' and not getattr(self, '_movingBox', False):
            self._movingBox = True
            try:
                self._followWithBox()
            finally:
                self._movingBox = False
        return plainChanged(self, *args)

    def _followWithBox(self):
        try:
            origin, normal = self._planeGeometry()
        except Exception:       # noqa: BLE001 - half typed: the next good entry moves the box
            return
        follower = self._boxFollower
        if not self._edits['bound'].isChecked():
            follower.at(origin, normal)
            return
        try:
            box = follower.follow(origin, normal, self._vec('bmin', 'Box min'), self._vec('bmax', 'Box max'))
        except se.FormError:
            return
        if box is not None:
            self._setVec('bmin', *box[0])
            self._setVec('bmax', *box[1])

    # ----------------------------------------------------------- start values
    plainLoad = Editor.load

    def load(self, ref):
        from foamflow.base.scaffold.plane_scaffold import BoxFollower
        self._boxFollower = BoxFollower()
        self._startTexts = None
        done = plainLoad(self, ref)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        if done and self._isNew and self._kind in RANGE_KINDS:
            self._startTexts = self._valueTexts()
            for key in ('field', 'comp'):
                self._edits[key].currentIndexChanged.connect(self._startAgain)
            self._startAgain()
        return done

    def _valueTexts(self) -> dict:
        keys = ('val', 'list', 'from', 'to') if self._kind == 'isoSurface' else ('lo', 'hi')
        return {key: self._edits[key].text() for key in keys}

    def _startAgain(self, *_):
        if _running():
            self._run(self.startValuesAsync())

    async def startValuesAsync(self, mesh=None):
        """Put the middle of the field's range in a new surface whose values nobody typed; (lo, hi) or None."""
        scaffold = self._scaffold
        found = await self.fieldRangeAsync(mesh)
        if found is None or scaffold is not self._scaffold or self._valueTexts() != self._startTexts:
            return None         # closed, another surface, or the user typed a value meanwhile
        lo, hi = found
        middle = se._num(middleOf(lo, hi))
        texts = ({'val': middle, 'list': middle, 'from': se._num(lo), 'to': se._num(hi)}
                 if self._kind == 'isoSurface' else {'lo': middle, 'hi': se._num(hi)})
        for key, text in texts.items():
            self._edits[key].setText(text)
        self._startTexts = self._valueTexts()
        self._edits['drange'].setText(f'{se._num(lo)} … {se._num(hi)}')
        return found

    async def fieldRangeAsync(self, mesh=None):
        """(min, max) of the chosen field and component over the case at the time shown; None when it is not there."""
        from foamflow.base.constants import FieldType, VectorComponent
        from foamflow.openfoam.solver_field import getSolverFieldName
        from foamflow.volume_ops import scaffold_ops
        field = self._edits['field'].currentData() if 'field' in self._edits else None
        if field is None:
            return None
        component = None
        if field.type == FieldType.VECTOR:
            comp = self._edits['comp'].currentData()
            component = 'magnitude' if comp in (None, VectorComponent.MAGNITUDE) else se._COMPONENT_INDEX[comp.name]
        try:
            mesh = mesh if mesh is not None else await caseMesh(self)
            if mesh is None:
                return None
            value = (await scaffold_ops.run('field.range', {'field': getSolverFieldName(field), 'component': component,
                                                            'points': True}, mesh)).value
        except Exception:       # noqa: BLE001 - the field is not written at this time
            logger.debug('surface editor: no range for %s', field, exc_info=True)
            return None
        lo, hi = value.get('min'), value.get('max')
        if lo is None or hi is None or not (math.isfinite(lo) and math.isfinite(hi)):
            return None
        return float(lo), float(hi)

    # ----------------------------------------------- Compute without a graphic
    plainRange = Editor.computeRange

    def computeRange(self, *_):
        from foamflow.volume_ops import client
        shown = getattr(self._resultsMesh(), 'polyMesh', None)
        if (shown is not None and not client.serverActive()) or not _running():
            return plainRange(self)
        return self._run(self.computeRangeAsync())

    async def computeRangeAsync(self):
        kind, scaffold = self._kind, self._scaffold
        found = await self.fieldRangeAsync()
        if kind != self._kind or scaffold is not self._scaffold:
            return None
        label = self._edits['drange']
        if found is None:
            label.setText(self.tr('Not available: no results are loaded for this field.'))
            return None
        label.setText(f'{se._num(found[0])} … {se._num(found[1])}')
        if kind == 'isoSurface':
            for key, value in zip(('from', 'to'), found):
                if not self._edits[key].text().strip():
                    self._edits[key].setText(se._num(value))
        return found

    async def meshOr(self, mesh):
        return mesh if mesh is not None or derived._meshOf(self) is not None else await caseMesh(self)

    def onCaseMesh(name):
        plain = getattr(Editor, name)

        async def run(self, *args, mesh=None, **kwargs):
            if args and name != 'exportAsyncLocal':
                mesh, args = args[0], args[1:]
            return await plain(self, *args, mesh=await meshOr(self, mesh), **kwargs)
        run.__name__, run.__wrapped__ = name, plain
        setattr(Editor, name, run)
        command = getattr(Editor, name.removesuffix('Local'))
        if getattr(command, '__wrapped__', None) is plain:      # the window's method runs the kept body: this one now
            command.__wrapped__ = run

    for name in ('computeStatsAsync', 'plotAlongLinesAsync', 'exportAsyncLocal'):
        onCaseMesh(name)

    # ------------------------------------------------- the right list entries
    plainInput = Editor._makeInput

    def _makeInput(self, key, wkind, extra):
        made = plainInput(self, key, wkind, extra)
        if key == 'vfield':
            from foamflow.base.constants import FieldType
            from foamflow.base.field import VELOCITY
            combo = made[0]
            for i in reversed(range(combo.count())):
                field = combo.itemData(i)
                if field is None or field.type != FieldType.VECTOR:
                    combo.removeItem(i)
            for i in range(combo.count()):
                if combo.itemData(i) == VELOCITY:
                    combo.setCurrentIndex(i)
        return made

    # --------------------------------- handles of a box and of a cylinder
    plainGeometry, plainApply = Editor.widgetGeometry, Editor.applyWidget
    #: kind -> the form's two inputs behind its handle
    inputs = {'region': ('bmin', 'bmax'), 'resample': ('bmin', 'bmax'), 'implicit': ('c', 'axis')}

    def widgetGeometry(self):
        if self._kind not in inputs:
            return plainGeometry(self)
        from .surface_handles import geometryOf
        return geometryOf(self.previewDraft())

    def applyWidget(self, kind, payload):
        if self._kind not in inputs:
            return plainApply(self, kind, payload)
        for key, values in zip(inputs[self._kind], payload):
            self._setVec(key, *values)

    plainPatches = derived._patchNames

    def _patchNames(module):
        walls = wallNames()
        return walls if walls is not None else plainPatches(module)

    derived._patchNames = _patchNames
    for function in (_changed, _followWithBox, load, _valueTexts, _startAgain, startValuesAsync, fieldRangeAsync,
                     computeRange, computeRangeAsync, _makeInput, widgetGeometry, applyWidget):
        setattr(Editor, function.__name__, function)
