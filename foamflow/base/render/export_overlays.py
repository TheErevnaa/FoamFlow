#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Export-time scene state: background snapshot/restore and the temporary
removal of the legend / annotations / time stamp, plus the Qt-free screenshot
export that uses them (Wave 4 GFX, API_CONTRACTS §3 seam "scene_tools overlay
helpers").

Moved from ``view/results/graphics/scene_tools.py`` (0 register-cited
lines, S-MOVE); scene_tools keeps module aliases (``_snapshotBackground`` ...)
so callers and tests that patch them are unchanged.  No QtWidgets import:
the results API (``media.screenshot``) and the Scenes/Classic dialogs share
one export path.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def backgroundRenderers(sceneManager):
    renderers = getattr(sceneManager, 'renderers', None)
    if callable(renderers):
        try:
            return [r for r in renderers() if r is not None]
        except Exception:
            logger.debug('scene renderers() failed', exc_info=True)
    renderer = getattr(sceneManager, '_renderer', None)
    return [renderer] if renderer is not None else []


def snapshotBackground(sceneManager):
    """Exact background state of every scene renderer (GFX-E-23)."""
    state = []
    for renderer in backgroundRenderers(sceneManager):
        state.append((renderer, tuple(renderer.GetBackground()),
                      tuple(renderer.GetBackground2()),
                      bool(renderer.GetGradientBackground())))
    return state


def restoreBackground(state):
    for renderer, color1, color2, gradient in state:
        renderer.SetBackground(*color1)
        renderer.SetBackground2(*color2)
        if gradient:
            renderer.GradientBackgroundOn()
        else:
            renderer.GradientBackgroundOff()


def windowRenderers(window) -> list:
    """Every renderer of a render window (overlay layers included)."""
    out = []
    try:
        renderers = window.GetRenderers()
        renderers.InitTraversal()
        # bounded by the count: a traversal that never returns None (a stand-in window) cannot loop forever
        for _index in range(int(renderers.GetNumberOfItems())):
            renderer = renderers.GetNextItem()
            if renderer is None:
                break
            out.append(renderer)
    except Exception:
        logger.debug('window renderers unavailable', exc_info=True)
    return out


# The legend is the graphic view's vtkScalarBarWidget (its representation
# draws a vtkScalarBarActor) plus overlay graphics' own vtkScalarBarActors;
# the triad is a vtkOrientationMarkerWidget's vtkAxesActor in its own
# renderer.  None of them is reachable through SceneManager._scalarBar
# (SCN-10, SCN-22), so they are found by class.
LEGEND_CLASSES = ('vtkScalarBarRepresentation', 'vtkScalarBarActor')
AXES_CLASSES = ('vtkAxesActor', 'vtkAnnotatedCubeActor')


def _isA(prop, classes) -> bool:
    try:
        return any(prop.IsA(name) for name in classes)
    except Exception:
        return False


def propsOfClass(renderers, classes) -> list:
    found = []
    for renderer in renderers:
        try:
            props = renderer.GetViewProps()
            props.InitTraversal()
            for _index in range(int(props.GetNumberOfItems())):     # bounded: see windowRenderers
                prop = props.GetNextProp()
                if prop is None:
                    break
                if _isA(prop, classes) and prop not in found:
                    found.append(prop)
        except Exception:
            logger.debug('view props unavailable', exc_info=True)
    return found


def hideProps(props):
    """Switch the visible ``props`` off; returns the function that puts them back."""
    saved = []
    for prop in props:
        try:
            if prop.GetVisibility():
                saved.append(prop)
                prop.SetVisibility(0)
        except Exception:
            logger.debug('could not hide %r', prop, exc_info=True)

    def restore():
        for prop in reversed(saved):
            try:
                prop.SetVisibility(1)
            except Exception:
                logger.debug('could not show %r', prop, exc_info=True)
    return restore


def hideWindowOverlays(window, legend: bool = True, axes: bool = True,
                       stamp: bool = True, annotations: bool = True,
                       sceneManager=None):
    """Hide what an export excludes: the legend bars and the axes triad (by
    class, in every renderer of ``window``) and, through ``sceneManager``, the
    time stamp and the text annotations.  Returns the undo."""
    renderers = windowRenderers(window) if window is not None else []
    props = []
    if not legend:
        props += propsOfClass(renderers, LEGEND_CLASSES)
    if not axes:
        props += propsOfClass(renderers, AXES_CLASSES)
    if sceneManager is not None:
        if not stamp:
            stampActor = getattr(sceneManager, '_timeStamp', None)
            if stampActor is not None:
                props.append(stampActor)
        if not annotations:
            props += list((getattr(sceneManager, '_textAnnotations', None) or {}).values())
    return hideProps(props)


def setWindowBackground(window, rgb):
    """A plain ``rgb`` (0..1 floats) background on every base-layer renderer
    of ``window`` for an export; returns the undo (SCN-09)."""
    saved = []
    for renderer in windowRenderers(window):
        try:
            if renderer.GetLayer() != 0:
                continue
            saved.append((renderer, tuple(renderer.GetBackground()),
                          bool(renderer.GetGradientBackground()),
                          bool(renderer.GetTexturedBackground())))
            renderer.SetBackground(*rgb)
            renderer.GradientBackgroundOff()
            renderer.TexturedBackgroundOff()
        except Exception:
            logger.debug('could not set the export background', exc_info=True)

    def restore():
        for renderer, color, gradient, textured in saved:
            renderer.SetBackground(*color)
            renderer.SetGradientBackground(gradient)
            renderer.SetTexturedBackground(textured)
    return restore


def temporarilyApplyExportOverlays(sceneManager, includeLegend: bool = True,
                                   includeAnnotations: bool = True):
    """Remove the legend and/or annotations + time stamp for an export;
    returns the function that puts them back."""
    restoreLegendBars = _hideViewLegend(sceneManager, includeLegend)
    restoreOverlays = _temporarilyApplyExportOverlays(sceneManager, includeLegend,
                                                      includeAnnotations)

    def restore():
        try:
            restoreOverlays()
        finally:
            restoreLegendBars()
    return restore


def _hideViewLegend(sceneManager, includeLegend: bool):
    """SCN-22: the view's own legend (scalar-bar widget and overlay bars)."""
    if includeLegend:
        return lambda: None
    renderer = getattr(sceneManager, '_renderer', None)
    getWindow = getattr(renderer, 'GetRenderWindow', None)
    window = getWindow() if callable(getWindow) else None
    if window is None:
        return hideProps(propsOfClass(backgroundRenderers(sceneManager), LEGEND_CLASSES))
    return hideWindowOverlays(window, legend=False)


def _temporarilyApplyExportOverlays(sceneManager, includeLegend: bool = True,
                                    includeAnnotations: bool = True):
    renderer = getattr(sceneManager, '_renderer', None)
    removedScalarBar = None
    removedAnnotations = None
    removedTimeStamp = None

    if renderer is not None and not includeLegend:
        removedScalarBar = getattr(sceneManager, '_scalarBar', None)
        if removedScalarBar is not None:
            renderer.RemoveActor2D(removedScalarBar)
            sceneManager._scalarBar = None

    if renderer is not None and not includeAnnotations:
        annotations = getattr(sceneManager, '_textAnnotations', None)
        if annotations:
            removedAnnotations = dict(annotations)
            for actor in removedAnnotations.values():
                renderer.RemoveActor2D(actor)
            annotations.clear()
        removedTimeStamp = getattr(sceneManager, '_timeStamp', None)
        if removedTimeStamp is not None:
            renderer.RemoveActor2D(removedTimeStamp)
            sceneManager._timeStamp = None

    def restore():
        if renderer is None:
            return
        if removedScalarBar is not None:
            renderer.AddActor2D(removedScalarBar)
            sceneManager._scalarBar = removedScalarBar
        if removedAnnotations:
            for key, actor in removedAnnotations.items():
                renderer.AddActor2D(actor)
                sceneManager._textAnnotations[key] = actor
        if removedTimeStamp is not None:
            renderer.AddActor2D(removedTimeStamp)
            sceneManager._timeStamp = removedTimeStamp

    return restore


def exportScreenshot(renderWindow, sceneManager, refresh, options, *,
                     save=None, snapshot=None, restore=None, overlays=None):
    """Save one screenshot with ``ScreenshotDialog.options()``-shaped options.

    The background and overlays are always restored (and the view refreshed)
    before this returns or raises.  Returns the saved path; raises on any
    failure (the caller decides how to show it).  ``save``/``snapshot``/
    ``restore``/``overlays`` default to this module's functions and
    ``exporters.saveScreenshot`` (the view passes its patchable aliases)."""
    if save is None:
        from foamflow.base.render.exporters import saveScreenshot as save
    snapshot = snapshot or snapshotBackground
    restore = restore or restoreBackground
    overlays = overlays or temporarilyApplyExportOverlays
    background = snapshot(sceneManager)
    restoreOverlays = lambda: None  # noqa: E731
    try:
        if options['whitePaper']:
            sceneManager.applyBackgroundPreset('white-paper')
        restoreOverlays = overlays(
            sceneManager,
            includeLegend=options['includeLegend'],
            includeAnnotations=options['includeAnnotations'])
        refresh()
        return save(renderWindow, options['path'],
                    magnification=options['scale'],
                    transparentBackground=options['transparent'],
                    quality=options['quality'],
                    samples=options['samples'],
                    dpi=options['dpi'])
    finally:
        try:
            restoreOverlays()
        finally:
            restore(background)
            refresh()
