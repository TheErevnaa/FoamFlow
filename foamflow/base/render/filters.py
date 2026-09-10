# -*- coding: utf-8 -*-
"""Pluggable filters for the Results pipeline. No Qt imports."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum
from typing import Optional, Tuple

from vtkmodules.vtkCommonDataModel import (vtkPlane, vtkBox, vtkSphere,
                                           vtkDataObject)
from vtkmodules.vtkFiltersCore import (vtkThreshold, vtkGlyph3D, vtkMaskPoints,
                                       vtkTubeFilter, vtkContourFilter,
                                       vtkArrayCalculator)
from vtkmodules.vtkFiltersGeneral import vtkTableBasedClipDataSet, vtkWarpScalar, vtkWarpVector
from vtkmodules.vtkFiltersModeling import vtkRibbonFilter, vtkBandedPolyDataContourFilter
from vtkmodules.vtkFiltersSources import vtkArrowSource, vtkConeSource, vtkLineSource, vtkSphereSource

logger = logging.getLogger(__name__)


# ====================================================================== #
# Clip (G-F1)
# ====================================================================== #
class ClipShape(Enum):
    PLANE = 'plane'
    BOX = 'box'
    SPHERE = 'sphere'


@dataclass
class ClipConfig:
    shape: ClipShape = ClipShape.PLANE
    origin: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    normal: Tuple[float, float, float] = (1.0, 0.0, 0.0)
    bounds: Tuple[float, float, float, float, float, float] = (0, 1, 0, 1, 0, 1)
    radius: float = 0.5
    invert: bool = False
    crinkle: bool = False


def makeClipFunction(cfg: ClipConfig):
    if cfg.shape == ClipShape.PLANE:
        fn = vtkPlane()
        fn.SetOrigin(*cfg.origin)
        fn.SetNormal(*cfg.normal)
        return fn
    if cfg.shape == ClipShape.BOX:
        fn = vtkBox()
        fn.SetBounds(*cfg.bounds)
        return fn
    fn = vtkSphere()
    fn.SetCenter(*cfg.origin)
    fn.SetRadius(cfg.radius)
    return fn


def makeClipFilter(cfg: ClipConfig) -> vtkTableBasedClipDataSet:
    clip = vtkTableBasedClipDataSet()
    clip.SetClipFunction(makeClipFunction(cfg))
    clip.SetInsideOut(bool(cfg.invert))
    # NOTE crinkle clip: vtkTableBasedClipDataSet has no crinkle mode;
    # for crinkle use vtkExtractGeometry with ExtractBoundaryCellsOn —
    # handled by caller when cfg.crinkle is True.
    return clip


def makeCrinkleClip(cfg: ClipConfig):
    from vtkmodules.vtkFiltersExtraction import vtkExtractGeometry
    ex = vtkExtractGeometry()
    ex.SetImplicitFunction(makeClipFunction(cfg))
    ex.SetExtractInside(not cfg.invert)
    ex.ExtractBoundaryCellsOn()
    return ex


# ====================================================================== #
# Threshold / Iso-volume (G-F2, G-F3)
# ====================================================================== #
def makeThreshold(arrayName: str, lower: float, upper: float,
                  useNodeValues: bool = True) -> vtkThreshold:
    th = vtkThreshold()
    assoc = (vtkDataObject.FIELD_ASSOCIATION_POINTS if useNodeValues
             else vtkDataObject.FIELD_ASSOCIATION_CELLS)
    th.SetInputArrayToProcess(0, 0, 0, assoc, arrayName)
    th.SetLowerThreshold(float(lower))
    th.SetUpperThreshold(float(upper))
    th.SetThresholdFunction(vtkThreshold.THRESHOLD_BETWEEN)
    return th


# ====================================================================== #
# Streamline representation (G-P4)
# ====================================================================== #
class LineStyle(Enum):
    LINE = 'line'
    RIBBON = 'ribbon'
    TUBE = 'tube'


@dataclass
class TubeConfig:
    radius: float = 0.005
    sides: int = 12
    radiusByArray: Optional[str] = None     # e.g. 'U' magnitude scaling
    radiusFactor: float = 4.0


def makeTubeFilter(cfg: TubeConfig) -> vtkTubeFilter:
    tube = vtkTubeFilter()
    tube.SetRadius(cfg.radius)
    tube.SetNumberOfSides(max(3, cfg.sides))
    tube.CappingOn()
    if cfg.radiusByArray:
        tube.SetInputArrayToProcess(0, 0, 0, 0, cfg.radiusByArray)
        tube.SetVaryRadiusToVaryRadiusByScalar()
        tube.SetRadiusFactor(cfg.radiusFactor)
    return tube


def makeRibbonFilter(width: float = 0.01, twistByVorticity: bool = True) -> vtkRibbonFilter:
    ribbon = vtkRibbonFilter()
    ribbon.SetWidth(width)
    if twistByVorticity:
        # vtkStreamTracer with ComputeVorticity provides 'AngularVelocity'
        ribbon.SetInputArrayToProcess(0, 0, 0, 0, 'AngularVelocity')
        ribbon.UseDefaultNormalOff()
        ribbon.SetVaryWidth(False)
    return ribbon


# ====================================================================== #
# Glyphs (vectors G-V*, particles G-D2)
# ====================================================================== #
class GlyphStyle(Enum):
    ARROW = 'arrow'
    CONE = 'cone'
    LINE = 'line'
    SPHERE = 'sphere'


@dataclass
class GlyphConfig:
    style: GlyphStyle = GlyphStyle.ARROW
    vectorArray: Optional[str] = 'U'        # None -> non-oriented (spheres)
    scaleArray: Optional[str] = None        # None -> uniform scale factor
    scaleFactor: float = 1.0
    fixedLength: bool = False
    maxPoints: int = 1000
    randomSampling: bool = True
    stride: int = 1                          # used when randomSampling False


def makeGlyphSource(style: GlyphStyle):
    if style == GlyphStyle.ARROW:
        src = vtkArrowSource()
        src.SetTipResolution(12)
        src.SetShaftResolution(12)
        return src
    if style == GlyphStyle.CONE:
        src = vtkConeSource()
        src.SetResolution(12)
        return src
    if style == GlyphStyle.LINE:
        return vtkLineSource()
    src = vtkSphereSource()
    src.SetThetaResolution(12)
    src.SetPhiResolution(12)
    return src


def makeGlyphPipeline(cfg: GlyphConfig):
    """Returns (mask, glyph) — connect mask.SetInputConnection(upstream),
    then glyph is downstream output."""
    mask = vtkMaskPoints()
    mask.SetMaximumNumberOfPoints(max(1, cfg.maxPoints))
    if cfg.randomSampling:
        mask.SetRandomModeType(1)
        mask.RandomModeOn()
    else:
        mask.SetOnRatio(max(1, cfg.stride))
        mask.RandomModeOff()

    glyph = vtkGlyph3D()
    glyph.SetSourceConnection(makeGlyphSource(cfg.style).GetOutputPort())
    glyph.SetInputConnection(mask.GetOutputPort())

    if cfg.vectorArray:
        glyph.SetInputArrayToProcess(1, 0, 0, 0, cfg.vectorArray)  # vectors
        glyph.SetVectorModeToUseVector()
        glyph.OrientOn()
    else:
        glyph.OrientOff()

    if cfg.fixedLength or cfg.vectorArray is None and cfg.scaleArray is None:
        glyph.SetScaleModeToDataScalingOff()
    elif cfg.scaleArray:
        glyph.SetInputArrayToProcess(0, 0, 0, 0, cfg.scaleArray)   # scalars
        glyph.SetScaleModeToScaleByScalar()
    else:
        glyph.SetScaleModeToScaleByVector()
    glyph.SetScaleFactor(cfg.scaleFactor)
    return mask, glyph


def makeInPlaneProjector(normal: Tuple[float, float, float], vectorArray: str = 'U'):
    """Project a vector array onto the plane with the given normal:
    U_t = U - (U·n)n   (G-V4). Returns a configured vtkArrayCalculator."""
    nx, ny, nz = normal
    calc = vtkArrayCalculator()
    calc.AddVectorArrayName(vectorArray)
    calc.SetResultArrayName(f'{vectorArray}_inPlane')
    calc.SetFunction(
        f'{vectorArray} - (({vectorArray}.iHat*{nx}+{vectorArray}.jHat*{ny}+{vectorArray}.kHat*{nz})'
        f'*({nx}*iHat+{ny}*jHat+{nz}*kHat))')
    return calc


# ====================================================================== #
# Contours (G-C1, G-C2)
# ====================================================================== #
def makeContourLines(arrayName: str, values, useNodeValues: bool = True) -> vtkContourFilter:
    cf = vtkContourFilter()
    assoc = 0 if useNodeValues else 1
    cf.SetInputArrayToProcess(0, 0, 0, assoc, arrayName)
    cf.SetNumberOfContours(len(values))
    for i, v in enumerate(values):
        cf.SetValue(i, float(v))
    return cf


def makeBandedContours(arrayName: str, values) -> vtkBandedPolyDataContourFilter:
    bf = vtkBandedPolyDataContourFilter()
    bf.SetInputArrayToProcess(0, 0, 0, 0, arrayName)
    bf.SetNumberOfContours(len(values))
    for i, v in enumerate(values):
        bf.SetValue(i, float(v))
    bf.SetScalarModeToValue()
    bf.GenerateContourEdgesOn()
    return bf


def levelValues(vmin: float, vmax: float, bands: int):
    """N+1 level boundaries for N bands."""
    bands = max(1, int(bands))
    step = (vmax - vmin) / bands
    return [vmin + i * step for i in range(bands + 1)]


# ====================================================================== #
# Warp (G-C5, G-C6)
# ====================================================================== #
def makeWarpByScalar(arrayName: str, factor: float) -> vtkWarpScalar:
    w = vtkWarpScalar()
    w.SetInputArrayToProcess(0, 0, 0, 0, arrayName)
    w.SetScaleFactor(float(factor))
    return w


def makeWarpByVector(arrayName: str, factor: float) -> vtkWarpVector:
    w = vtkWarpVector()
    w.SetInputArrayToProcess(0, 0, 0, 0, arrayName)
    w.SetScaleFactor(float(factor))
    return w


# ====================================================================== #
# Iso-volume (G-F3): region between two values
# ====================================================================== #
def makeIsoVolume(arrayName: str, lower: float, upper: float,
                  useNodeValues: bool = True):
    """Two chained thresholds keep cells with lower <= value <= upper."""
    t = makeThreshold(arrayName, lower, upper, useNodeValues)
    return t


# ====================================================================== #
# Feature edges / outline mode (G-M2)
# ====================================================================== #
def makeFeatureEdges(angle: float = 30.0):
    from vtkmodules.vtkFiltersCore import vtkFeatureEdges
    fe = vtkFeatureEdges()
    fe.SetFeatureAngle(angle)
    fe.BoundaryEdgesOn()
    fe.FeatureEdgesOn()
    fe.ManifoldEdgesOff()
    fe.NonManifoldEdgesOn()
    fe.ColoringOff()
    return fe


# ====================================================================== #
# Labeled contour lines (G-C2)
# ====================================================================== #
def makeLabeledContourPipeline(arrayName: str, values, useNodeValues: bool = True):
    """Returns (contourFilter, stripper, labeledMapper). Wire:
    contour.SetInputConnection(upstream); actor uses labeledMapper."""
    from vtkmodules.vtkFiltersCore import vtkStripper
    from vtkmodules.vtkRenderingLabel import vtkLabeledContourMapper
    contour = makeContourLines(arrayName, values, useNodeValues)
    stripper = vtkStripper()
    stripper.SetInputConnection(contour.GetOutputPort())
    mapper = vtkLabeledContourMapper()
    mapper.SetInputConnection(stripper.GetOutputPort())
    mapper.LabelVisibilityOn()
    return contour, stripper, mapper


# ====================================================================== #
# Transform-copy surfaces (S-9): mirror / translate / rotate
# ====================================================================== #
def makeTransformCopy(mirrorNormal=None, mirrorOrigin=(0.0, 0.0, 0.0),
                      translate=None, rotateAxis=None, rotateAngle=0.0):
    """vtkTransformPolyDataFilter configured for mirror/translate/rotate."""
    from vtkmodules.vtkCommonTransforms import vtkTransform
    from vtkmodules.vtkFiltersGeneral import vtkTransformPolyDataFilter
    t = vtkTransform()
    t.PostMultiply()
    if mirrorNormal is not None:
        nx, ny, nz = mirrorNormal
        ox, oy, oz = mirrorOrigin
        t.Translate(-ox, -oy, -oz)
        # Householder reflection as scale in rotated frame: use matrix
        from vtkmodules.vtkCommonMath import vtkMatrix4x4
        import math as _m
        norm = _m.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
        nx, ny, nz = nx / norm, ny / norm, nz / norm
        m = vtkMatrix4x4()
        vals = [1 - 2 * nx * nx, -2 * nx * ny, -2 * nx * nz, 0,
                -2 * nx * ny, 1 - 2 * ny * ny, -2 * ny * nz, 0,
                -2 * nx * nz, -2 * ny * nz, 1 - 2 * nz * nz, 0,
                0, 0, 0, 1]
        for r in range(4):
            for c in range(4):
                m.SetElement(r, c, vals[r * 4 + c])
        t.Concatenate(m)
        t.Translate(ox, oy, oz)
    if rotateAxis is not None and rotateAngle:
        t.RotateWXYZ(rotateAngle, *rotateAxis)
    if translate is not None:
        t.Translate(*translate)
    f = vtkTransformPolyDataFilter()
    f.SetTransform(t)
    return f
