#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""DisplayControl add-ons (P4 gfxa): representation, shading and overlays.

Installed onto ``DisplayControl`` by the EOF seam of display_control.py, so
no line of that file moves.  The settings live in ``DisplayItem.properties``
(keys in ``foamflow.base.render.representation``) and are written by the
Display Filters panel (Classic), the graphics editor's Display tab
(workspace) and the context menu's Display Mode > Points / Outline.

After the base pipeline ran (``executePipeline``), ``afterPipeline``:
  * adds point normals for Smooth / Phong shading           (GFX-31)
  * colours by curvature with its own diverging table        (GFX-38)
  * swaps in a surface-LIC mapper for the LIC option         (GFX-23)
  * replaces the drawn data by its outline for Outline       (GFX-17)
  * rebuilds the feature-edge and normal-glyph overlays      (GFX-18 / GFX-38)
``_applyDisplayMode`` additionally applies points/outline, shading and
specular to the actor property (GFX-17 / GFX-31).
"""
from __future__ import annotations

import logging

from vtkmodules.vtkRenderingCore import vtkActor, vtkPolyDataMapper

from foamflow.base.graphic import props_xml as P
from foamflow.base.render import representation as R

logger = logging.getLogger(__name__)

OVERLAYS = ('featureEdges', 'normals')


def _overlays(control) -> dict:
    d = getattr(control, '_p4Overlays', None)
    if d is None:
        d = control._p4Overlays = {}
    return d


def _removeOverlay(control, name):
    actor = _overlays(control).pop(name, None)
    if actor is not None:
        control._removeActor(actor)


def _addOverlay(control, name, polyData, colour, width=1.0, lit=False):
    _removeOverlay(control, name)
    if polyData is None or polyData.GetNumberOfPoints() == 0:
        return None
    mapper = vtkPolyDataMapper()
    mapper.SetInputData(polyData)
    mapper.ScalarVisibilityOff()
    actor = vtkActor()
    actor.SetMapper(mapper)
    prop = actor.GetProperty()
    prop.SetColor(*colour)
    prop.SetLineWidth(float(width))
    if not lit:
        prop.LightingOff()
    actor.SetObjectName(str(control._did))
    actor.SetVisibility(bool(control._displayItem.visibility))
    actor.PickableOff()
    _overlays(control)[name] = actor
    control._addActor(actor)
    return actor


def overlayActor(control, name):
    return _overlays(control).get(name)


def _syncOverlayVisibility(control, visible=None):
    if visible is None:
        visible = bool(control._displayItem.visibility)
    for actor in _overlays(control).values():
        actor.SetVisibility(visible)


# ---------------------------------------------------------------- pipeline
def afterPipeline(control) -> None:
    """Runs at the end of DisplayControl.executePipeline (see module doc)."""
    if getattr(control, '_closed', False):
        return
    props = control._displayItem.properties
    base = control._fullResMapperData
    shown = base
    try:
        if base is not None and R.wantsPointNormals(props):
            shown = R.withPointNormals(shown)
        curvatureRange = None
        mode = P.getStr(props, R.CURVATURE, '')
        if base is not None and mode in R.CURVATURES and mode:
            shown, curvatureRange = R.curvatureOf(shown, mode)
        rep = R.representation(props)
        licField = ''
        if base is not None and P.getBool(props, R.LIC_ON) and rep == '':
            cfg = R.LicConfig.fromProps(props)
            licField = R.licVectorField(shown, cfg.field)
            if licField:
                shown = R.licInputOf(shown, licField)
        if base is not None and rep == 'outline':
            shown = R.outlineOf(base)
        _useLicMapper(control, bool(licField))
        if licField:
            R.configureLic(control._scaffoldMapper, R.LicConfig.fromProps(props), licField)
        control._fullResMapperData = shown
        if not control._lodInteracting:
            control._scaffoldMapper.SetInputData(shown)
        if curvatureRange is not None and rep != 'outline':
            _colourByCurvature(control, curvatureRange)
        control._scaffoldMapper.Update()
        _updateOverlays(control, base, props)
    except Exception:   # an add-on never breaks the base display
        logger.exception('display add-ons failed for %s', control._did)
        from foamflow.view.results.graphics import results_notice
        results_notice.tell('The display add-ons (curvature, LIC, overlays) could not be applied.')


def _useLicMapper(control, want: bool) -> None:
    current = control._scaffoldMapper
    if R.isLicMapper(current) == want:
        return
    new = R.makeLicMapper() if want else vtkPolyDataMapper()
    R.swapMapper(current, new)
    control._scaffoldMapper = new
    control._scaffoldActor.SetMapper(new)


def _colourByCurvature(control, valueRange) -> None:
    if control._displayItem.solidColor:
        return
    lut = getattr(control, '_p4CurvatureLut', None)
    if lut is None:
        lut = control._p4CurvatureLut = R.curvatureLookupTable()
    lut.SetTableRange(*valueRange)
    m = control._scaffoldMapper
    m.SetScalarModeToUsePointFieldData()
    m.SelectColorArray(R.CURVATURE_ARRAY)
    m.SetLookupTable(lut)
    m.UseLookupTableScalarRangeOff()
    m.SetScalarRange(*valueRange)
    m.ScalarVisibilityOn()


def _updateOverlays(control, base, props) -> None:
    if base is not None and P.getBool(props, R.FE_ON):
        edges = R.featureEdgesOf(base, P.getFloat(props, R.FE_ANGLE, R.DEFAULTS[R.FE_ANGLE]))
        _addOverlay(control, 'featureEdges', edges,
                    R._rgb(P.getStr(props, R.FE_COLOR, ''), R.DEFAULTS[R.FE_COLOR]),
                    P.getFloat(props, R.FE_WIDTH, R.DEFAULTS[R.FE_WIDTH]))
    else:
        _removeOverlay(control, 'featureEdges')
    if base is not None and P.getBool(props, R.NORMALS_ON):
        glyphs = R.normalGlyphsOf(base, P.getFloat(props, R.NORMALS_SCALE, R.DEFAULTS[R.NORMALS_SCALE]),
                                  P.getInt(props, R.NORMALS_MAX, R.DEFAULTS[R.NORMALS_MAX]))
        _addOverlay(control, 'normals', glyphs, (0.9, 0.5, 0.1), lit=True)
    else:
        _removeOverlay(control, 'normals')


# ---------------------------------------------------------------- install
def install(cls) -> None:
    """Wrap DisplayControl methods (idempotent)."""
    if getattr(cls, '_p4gfxaInstalled', False):
        return
    cls._p4gfxaInstalled = True

    baseApply = cls._applyDisplayMode

    def _applyDisplayMode(self):
        baseApply(self)
        R.applyProperty(self._scaffoldActor.GetProperty(), self._displayItem.properties)
        _syncOverlayVisibility(self)
    cls._applyDisplayMode = _applyDisplayMode

    baseExecute = cls.executePipeline

    async def executePipeline(self):
        generation = self._pipelineGeneration + 1
        await baseExecute(self)
        if self._closed or generation != self._pipelineGeneration:
            return
        afterPipeline(self)
        if not self._highlighted:
            self._applyDisplayMode()
    cls.executePipeline = executePipeline

    baseClose = cls.close

    def close(self):
        for name in list(_overlays(self)):
            _removeOverlay(self, name)
        baseClose(self)
    cls.close = close

    baseActors = cls.actors

    def actors(self):
        return baseActors(self) + list(_overlays(self).values())
    cls.actors = actors

    baseVisible = cls.setActorVisible

    async def setActorVisible(self, visibility):
        await baseVisible(self, visibility)
        _syncOverlayVisibility(self)
    cls.setActorVisible = setActorVisible

    baseScene = cls.applySceneDisplay

    def applySceneDisplay(self, visible, opacity):
        baseScene(self, visible, opacity)
        _syncOverlayVisibility(self, bool(visible) and bool(self._displayItem.visibility))
    cls.applySceneDisplay = applySceneDisplay

    baseSetMode = cls.setDisplayMode

    async def setDisplayMode(self, mode):
        """Wireframe / Surface / Surface with Edges clear Points / Outline."""
        previous = R.representation(self._displayItem.properties)
        self._displayItem.properties.pop(R.REP, None)
        await baseSetMode(self, mode)
        if previous == 'outline':
            await self.executePipeline()
    cls.setDisplayMode = setDisplayMode

    async def setRepresentation(self, rep: str):
        """Display Mode > Points / Outline ('' = back to the edges/faces mode)."""
        rep = rep if rep in R.REPRESENTATIONS else ''
        previous = R.representation(self._displayItem.properties)
        if rep:
            self._displayItem.properties[R.REP] = rep   # edges/faces kept for the way back
        else:
            self._displayItem.properties.pop(R.REP, None)
        await _gfx.item_apply(self._displayItem)
        if 'outline' in (rep, previous):
            await self.executePipeline()
        elif not self._highlighted:
            self._applyDisplayMode()
    cls.setRepresentation = setRepresentation

    # a class attribute, not a model write (the assignment-hop census reads ``x.field =``)
    setattr(cls, 'representation', property(lambda self: R.representation(self._displayItem.properties)))


def syncRepresentationActions(view, controls) -> None:
    """Context-menu check marks: Points / Outline, and the three classic modes
    unchecked while one of them is active."""
    reps = {R.representation(c.displayItem.properties) for c in controls}
    for rep, name in (('points', '_pointsDisplayAction'), ('outline', '_outlineDisplayAction')):
        action = getattr(view, name, None)
        if action is not None:
            action.setChecked(reps == {rep})
    if reps - {''}:
        for name in ('_wireFrameDisplayAction', '_surfaceDisplayAction',
                     '_surfaceEdgeDisplayAction'):
            action = getattr(view, name, None)
            if action is not None and reps != {''}:
                action.setChecked(False)


# S6A (S6-3): the graphic's persists go through the command layer
# (results.graphic_edit.*).
from foamflow.commands.results_graphics import client as _gfx  # noqa: E402
