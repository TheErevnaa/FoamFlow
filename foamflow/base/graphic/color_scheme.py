#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import Enum
import json

from PySide6.QtCore import QCoreApplication
from vtkmodules.vtkRenderingCore import vtkColorTransferFunction

from resources import resource


# The value of enumeration corresponds to VTK "ColorMaps.json" name.
# LOOK-17: the order is the order every scheme list shows; the rainbow map is
# kept for saved graphics and old habits but listed last, as legacy (it is not
# perceptually uniform and hides features from colour-blind readers).
class ColormapScheme(Enum):
    CoolToWarm = 'Cool to Warm'
    Gray    = 'Grayscale'
    Inferno = 'Inferno (matplotlib)'
    Jet     = 'Jet'
    Plasma  = 'Plasma (matplotlib)'
    RainbowBlendedWhite = 'Rainbow Blended White'
    Reds    = 'Reds'
    Turbo   = 'Turbo'
    Viridis = 'Viridis (matplotlib)'
    BlueToRedRainbow = 'Blue to Red Rainbow'


# LOOK-17: the colour map of a NEW graphic (perceptually uniform, colour-blind
# safe).  A saved graphic always keeps the map it was saved with.
DEFAULT_COLORMAP = ColormapScheme.Viridis
LEGACY_COLORMAPS = frozenset({ColormapScheme.BlueToRedRainbow})


colormapName = {
    ColormapScheme.BlueToRedRainbow: QCoreApplication.translate('Colormap', u'Blue to Red Rainbow (legacy)'),
    ColormapScheme.CoolToWarm: QCoreApplication.translate('Colormap', u'Cool to Warm'),
    ColormapScheme.Gray:    QCoreApplication.translate('Colormap', u'Gray'),
    ColormapScheme.Inferno: QCoreApplication.translate('Colormap', u'Inferno'),
    ColormapScheme.Jet:     QCoreApplication.translate('Colormap', u'Jet'),
    ColormapScheme.Plasma:  QCoreApplication.translate('Colormap', u'Plasma'),
    ColormapScheme.RainbowBlendedWhite: QCoreApplication.translate('Colormap', u'Rainbow Blended White'),
    ColormapScheme.Reds:    QCoreApplication.translate('Colormap', u'Reds'),
    ColormapScheme.Turbo:   QCoreApplication.translate('Colormap', u'Turbo'),
    ColormapScheme.Viridis: QCoreApplication.translate('Colormap', u'Viridis'),
}


vtkMaps = {}


def getColorTable(scheme: ColormapScheme, numberOfValues: int):

    if scheme.value not in vtkMaps:
            raise AssertionError

    ctf = vtkColorTransferFunction()
    ctf.HSVWrapOff()

    vtkSchemeInfo = vtkMaps[scheme.value]
    if 'ColorSpace' not in vtkSchemeInfo:
         raise AssertionError

    if vtkSchemeInfo['ColorSpace'] == 'RGB':
        ctf.SetColorSpaceToRGB()
    elif vtkSchemeInfo['ColorSpace'] == 'HSV':
        ctf.SetColorSpaceToHSV()
    elif vtkSchemeInfo['ColorSpace'] == 'Diverging':
        ctf.SetColorSpaceToDiverging()
    elif vtkSchemeInfo['ColorSpace'] == 'Lab':
        ctf.SetColorSpaceToLab()
    else:
        raise AssertionError

    rgbPoints = vtkSchemeInfo['RGBPoints']

    for i in range(0, len(rgbPoints), 4):
        ctf.AddRGBPoint(rgbPoints[i], rgbPoints[i+1], rgbPoints[i+2], rgbPoints[i+3])

    rMin, rMax = ctf.GetRange()
    table = [0.0] * numberOfValues * 3
    ctf.GetTable(rMin, rMax, numberOfValues, table)

    return table


def initializeFoamFlowPresetColorSchemes():
    path = resource.file('ColorMaps.json')
    with open(path, "r") as file:
        maps = json.load(file)

    for cmap in maps:
         vtkMaps[cmap['Name']] = cmap


# Backward-compat alias; remove once all callers migrate.
initializeBaramPresetColorSchemes = initializeFoamFlowPresetColorSchemes


def __getattr__(name):  # FF-0201: ColorbarWidget lives in the view layer; keep the old import path working lazily
    if name == 'ColorbarWidget':
        from foamflow.view.results.graphics.colorbar_widget import ColorbarWidget
        return ColorbarWidget
    raise AttributeError(name)
