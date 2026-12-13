#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Scene light colour and position (P4 GFX-31).  Qt-free.

Extends the Lights dialog keys (``lights.headlight`` intensity,
``lights.ambient``) in Graphic.renderOptions with:

  lights.color      '#rrggbb' colour of the main light (default white)
  lights.elevation  degrees above the view direction   (default 0)
  lights.azimuth    degrees right of the view direction (default 0)

Elevation = azimuth = 0 keeps the classic headlight (a light at the camera).
Otherwise the light becomes a camera light at those angles, so it keeps its
direction relative to the view while the model is rotated (ParaView's
"light kit" convention).
"""
from __future__ import annotations

from foamflow.base.graphic import props_xml as P

COLOR = 'lights.color'
ELEVATION = 'lights.elevation'
AZIMUTH = 'lights.azimuth'


def _rgb(text):
    text = (text or '#ffffff').strip().lstrip('#')
    try:
        return tuple(int(text[i:i + 2], 16) / 255.0 for i in (0, 2, 4)) if len(text) == 6 \
            else (1.0, 1.0, 1.0)
    except ValueError:
        return (1.0, 1.0, 1.0)


def mainLight(renderer):
    lights = renderer.GetLights()
    lights.InitTraversal()
    light = lights.GetNextItem()
    if light is None:
        renderer.CreateLight()
        lights = renderer.GetLights()
        lights.InitTraversal()
        light = lights.GetNextItem()
    return light


def applySceneLight(renderer, options) -> None:
    """Colour and direction of the renderer's main light from ``options``."""
    if renderer is None:
        return
    light = mainLight(renderer)
    if light is None:
        return
    options = options or {}
    light.SetColor(*_rgb(P.getStr(options, COLOR, '#ffffff')))
    elevation = P.getFloat(options, ELEVATION, 0.0)
    azimuth = P.getFloat(options, AZIMUTH, 0.0)
    if abs(elevation) < 1e-9 and abs(azimuth) < 1e-9:
        light.SetLightTypeToHeadlight()
        return
    light.SetLightTypeToCameraLight()
    light.SetFocalPoint(0.0, 0.0, 0.0)
    light.SetDirectionAngle(elevation, azimuth)
