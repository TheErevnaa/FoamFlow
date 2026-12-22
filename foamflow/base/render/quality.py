# -*- coding: utf-8 -*-
"""Live 3D viewport quality: anti-aliasing and transparency (GH S12, LOOK-04).

Qt-free.  One :class:`ViewportQuality` is attached to a render window.  It sets

* anti-aliasing: Off, FXAA (a cheap screen-space pass that works with any GL),
  or MSAA x4 / x8 (multisampled framebuffer);
* "better transparency": depth peeling, switched on per renderer only while
  that renderer shows at least one translucent actor, with a bounded number
  of peels.  Peeling costs extra passes, so it stays off otherwise.

Defaults come from measured frame rates (see the S12 report).  VTK's own
default, which the view used before this module, is MSAA x8; several export
paths (clipboard copy, animations, montages) capture the live window without
setting samples, so they inherit it.  MSAA x8 stays the default: on a heavy
(19 M triangle) scene its cost is lost in noise, and only fill-bound light
scenes slow down (45 fps against 87 with FXAA).  FXAA is the cheap choice and
is used instead of MSAA on a software renderer, and while peeling is on.  Peeling with a translucent
actor costs about 44 % on a fill-bound scene, peeling with only opaque actors
nothing, so it is on by default but only while something is translucent.

Image and animation export set ``SetMultiSamples`` on the window for the
capture and restore it afterwards, except while something translucent is shown
(``keepsOwnSamples``).  While an export holds other samples than
the ones set here, they are left alone, FXAA is not added on top, and peeling
is used only if the export asked for no multisamples.
"""
from __future__ import annotations

import logging
import weakref
from typing import Callable, Optional

from vtkmodules.vtkCommonCore import vtkCommand

logger = logging.getLogger(__name__)

AA_OFF = 'off'
AA_FXAA = 'fxaa'
AA_MSAA4 = 'msaa4'
AA_MSAA8 = 'msaa8'
AA_MODES = (AA_OFF, AA_FXAA, AA_MSAA4, AA_MSAA8)
AA_LABELS = {AA_OFF: 'Off', AA_FXAA: 'FXAA', AA_MSAA4: 'MSAA x4', AA_MSAA8: 'MSAA x8'}
_MSAA_SAMPLES = {AA_MSAA4: 4, AA_MSAA8: 8}

DEFAULT_ANTI_ALIASING = AA_MSAA8
DEFAULT_BETTER_TRANSPARENCY = True

MAX_PEELS = 4            # bounded peel count: 4 layers cover most CFD overlaps
OCCLUSION_RATIO = 0.0    # exact; peeling stops early at MAX_PEELS anyway

_live = weakref.WeakSet()   # every attached ViewportQuality, for applyToAll()


def normaliseMode(mode) -> str:
    mode = str(mode or '').strip().lower()
    return mode if mode in AA_MODES else DEFAULT_ANTI_ALIASING


def msaaSamples(mode) -> int:
    return _MSAA_SAMPLES.get(normaliseMode(mode), 0)


def hasVisibleTranslucentActor(renderer) -> bool:
    """True when ``renderer`` shows an actor with opacity below 1.

    Reads only actor flags and property opacity, never the mapper's data, so
    the cost does not grow with mesh size (about 0.3 ms for 200 actors).
    """
    actors = renderer.GetActors()
    actors.InitTraversal()
    for _ in range(actors.GetNumberOfItems()):
        actor = actors.GetNextActor()
        if actor is None or not actor.GetVisibility():
            continue
        if actor.GetForceTranslucent():
            return True
        prop = actor.GetProperty()
        if prop is not None and prop.GetOpacity() < 1.0:
            return True
    return False


class ViewportQuality:
    """Anti-aliasing and depth peeling for one live render window.

    The window's multisamples belong to this object while they hold the value
    it last set.  When something else changes them (an export capture), it
    leaves them alone until they are restored.

    Depth peeling and MSAA are never combined: on the tested driver (VTK 9.5,
    AMD) translucent actors vanish from a multisampled peeled frame.  So while
    a translucent actor is visible and "better transparency" is on, an MSAA
    mode draws with FXAA and peeling instead, and goes back to MSAA after.
    """

    def __init__(self, renderWindow, antiAliasing: str = DEFAULT_ANTI_ALIASING,
                 betterTransparency: bool = DEFAULT_BETTER_TRANSPARENCY,
                 softwareGL: bool = False, onChanged: Optional[Callable[[], None]] = None):
        self._window = renderWindow
        self._onChanged = onChanged
        self._mode = normaliseMode(antiAliasing)
        self._betterTransparency = bool(betterTransparency)
        self._softwareGL = bool(softwareGL)
        self._observer: Optional[int] = None
        self._appliedSamples: Optional[int] = None

    # ------------------------------------------------------------------ #
    def attach(self) -> 'ViewportQuality':
        self._appliedSamples = None      # take ownership of the samples
        if self._observer is None:
            self._observer = self._window.AddObserver(vtkCommand.StartEvent, self._onStartRender)
        _live.add(self)
        self.update()
        return self

    def detach(self) -> None:
        if self._observer is not None and self._window is not None:
            self._window.RemoveObserver(self._observer)
        self._observer = None
        _live.discard(self)

    def antiAliasing(self) -> str:
        return self._mode

    def betterTransparency(self) -> bool:
        return self._betterTransparency

    def effectiveMode(self) -> str:
        """The mode in use: MSAA falls back to FXAA on a software renderer,
        where multisampling costs a lot of CPU for each frame."""
        if self._softwareGL and self._mode in _MSAA_SAMPLES:
            return AA_FXAA
        return self._mode

    def setAntiAliasing(self, mode: str) -> None:
        self._mode = normaliseMode(mode)
        self._appliedSamples = None
        self._changed()

    def setBetterTransparency(self, on: bool) -> None:
        self._betterTransparency = bool(on)
        self._changed()

    def setSoftwareGL(self, on: bool) -> None:
        self._softwareGL = bool(on)
        self.setAntiAliasing(self._mode)

    def _changed(self) -> None:
        self.update()
        if self._onChanged is not None:
            try:
                self._onChanged()
            except Exception:
                logger.warning('Viewport redraw after a quality change failed', exc_info=True)

    # ------------------------------------------------------------------ #
    def update(self) -> None:
        """Set multisamples, FXAA and peeling for the next frame.

        Runs before each render (StartEvent), so renderers added later (split
        viewports) and opacity changes made anywhere are picked up.
        """
        window = self._window
        if window is None:
            return
        renderers = []
        collection = window.GetRenderers()
        collection.InitTraversal()
        for _ in range(collection.GetNumberOfItems()):
            renderer = collection.GetNextItem()
            if renderer is not None:
                renderers.append(renderer)
        translucent = {id(r): self._betterTransparency and hasVisibleTranslucentActor(r)
                       for r in renderers}

        current = window.GetMultiSamples()
        owned = self._appliedSamples is None or current == self._appliedSamples
        mode = self.effectiveMode()
        if owned:
            if mode in _MSAA_SAMPLES and any(translucent.values()):
                mode = AA_FXAA                       # peeling needs a single-sample frame
            samples = msaaSamples(mode)
            if current != samples:
                window.SetMultiSamples(samples)
            self._appliedSamples = samples
        else:
            samples = current                        # an export's capture setting
        fxaa = mode == AA_FXAA and samples == 0      # never FXAA on top of MSAA
        for renderer in renderers:
            if bool(renderer.GetUseFXAA()) != fxaa:
                renderer.SetUseFXAA(fxaa)
            peel = translucent[id(renderer)] and samples == 0
            if bool(renderer.GetUseDepthPeeling()) != peel:
                renderer.SetUseDepthPeeling(peel)
                if peel:
                    renderer.SetMaximumNumberOfPeels(MAX_PEELS)
                    renderer.SetOcclusionRatio(OCCLUSION_RATIO)

    def _onStartRender(self, *_):
        try:
            self.update()
        except Exception:
            logger.warning('Viewport quality update failed', exc_info=True)


def keepsOwnSamples(window) -> bool:
    """A picture of ``window`` keeps the view's own smoothing (RG-177).

    While something see-through is shown the view draws with peeling and FXAA. Samples set for a picture would
    switch both off: jagged lines, and the see-through parts in the wrong order."""
    for quality in list(_live):
        if quality._window is window and quality._betterTransparency:
            renderers = window.GetRenderers()
            renderers.InitTraversal()
            return any(hasVisibleTranslucentActor(renderers.GetNextItem())
                       for _ in range(renderers.GetNumberOfItems()))
    return False


def applyToAll(antiAliasing: str, betterTransparency: bool) -> int:
    """Apply new settings to every open viewport; returns how many were changed."""
    count = 0
    for quality in list(_live):
        quality._betterTransparency = bool(betterTransparency)
        quality.setAntiAliasing(antiAliasing)
        count += 1
    return count
