#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Graphics editor Display tab rows added in P4 (gfxa).

The rows reuse the embedded Display Filters panel's widgets (as the Ambient /
Diffuse rows do), so the Classic dialog and the editor write the same keys
through ``FiltersPanel.applyToItem``.  The Volume rows are graphic-level and
write ``Graphic.renderOptions`` through ``VolumeControls``.
"""
from __future__ import annotations

from foamflow.base.render import representation as R

MODES = ('Points', 'Outline')
_MODE_REP = {'Points': 'points', 'Outline': 'outline'}


def currentMode(item) -> str:
    """'Points' / 'Outline' when the item uses one, else ''."""
    rep = R.representation(item.properties)
    return {v: k for k, v in _MODE_REP.items()}.get(rep, '')


def writeMode(item, text) -> bool:
    """Store the representation for the Display mode ``text``; True for
    Points / Outline (their item keeps ``faces`` on)."""
    rep = _MODE_REP.get(text, '')
    if rep:
        item.properties[R.REP] = rep
    else:
        item.properties.pop(R.REP, None)
    return bool(rep)


def addLightingRows(f, fp) -> None:
    f.row('Shading', fp._shading)
    f.row('Specular', [fp._specular, fp._specularPower])
    f.row('Specular colour', fp._specularColor,
          when=lambda: fp._specular.value() > 0.0)


def addRenderingRows(editor, f, fp, display) -> None:
    if fp is not None:
        f.row('Point size', fp._pointSize, when=lambda: display.currentData() == 'Points')
        f.section('Feature edges')
        f.row('Feature edges', fp._featureEdges)
        f.row('Feature angle', fp._featureAngle)
        f.row('Edge colour · width', [fp._featureColor, fp._featureWidth])
        f.section('Curvature and normals')
        f.row('Curvature', fp._curvature)
        f.row('Normals', fp._normalGlyphs)
        f.row('Normal length · max', [fp._normalScale, fp._normalMax])
        f.section('Surface LIC')
        f.row('LIC', fp._licOn)
        f.row('Vector field', fp._licField)
        f.row('Steps · step size', [fp._licSteps, fp._licStepSize])
        f.row('Enhance contrast', fp._licContrast)
        f.row('Enhanced LIC', fp._licEnhanced)
        f.row('LIC intensity', fp._licIntensity)
    graphic = getattr(editor, '_graphic', None)
    if graphic is None:
        return
    from foamflow.view.results.graphics.volume_panel import VolumeControls
    controls = VolumeControls(editor, graphic.renderOptions)
    f.section('Volume rendering')
    for label, widget in controls.rows():
        f.row(label, widget)

    def check(problems):
        problems.extend(controls.problems())
    editor._checks.append(check)
    editor._apply.append(lambda: controls.write(graphic.renderOptions))
