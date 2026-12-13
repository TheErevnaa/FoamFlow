#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Display representation, shading and surface overlays (P4 gfxa).

Qt-free VTK helpers behind the per-display-item settings in
``DisplayItem.properties``:

* GFX-17  ``display.representation`` -- '' (the edges/faces modes),
  ``points`` or ``outline`` (bounding-box outline); ``display.pointSize``.
* GFX-31  ``light.specular`` / ``light.specularPower`` / ``light.specularColor``
  and ``light.shading`` ('' legacy, ``flat``, ``smooth`` (Gouraud), ``phong``).
* GFX-18  ``featureEdges.on`` / ``.angle`` / ``.color`` / ``.width``: an outline
  overlay of boundary + feature edges sharper than the angle.
* GFX-38  ``curvature.mode`` ('' / gaussian / mean / maximum / minimum) colours
  the surface by its curvature; ``normals.glyphs`` / ``normals.scale`` /
  ``normals.max`` draw face-normal arrows.
* GFX-23  ``lic.*``: surface line integral convolution of a vector field.

Every helper returns a detached dataset so the caller may keep it across
pipeline re-runs.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from vtkmodules.vtkCommonCore import vtkLookupTable
from vtkmodules.vtkCommonDataModel import vtkDataObject, vtkPolyData

from foamflow.base.graphic import props_xml as P

# ---- property keys --------------------------------------------------------
REP = 'display.representation'
POINT_SIZE = 'display.pointSize'
SPECULAR = 'light.specular'
SPECULAR_POWER = 'light.specularPower'
SPECULAR_COLOR = 'light.specularColor'
SHADING = 'light.shading'
FE_ON = 'featureEdges.on'
FE_ANGLE = 'featureEdges.angle'
FE_COLOR = 'featureEdges.color'
FE_WIDTH = 'featureEdges.width'
CURVATURE = 'curvature.mode'
NORMALS_ON = 'normals.glyphs'
NORMALS_SCALE = 'normals.scale'
NORMALS_MAX = 'normals.max'
LIC_ON = 'lic.on'
LIC_FIELD = 'lic.field'
LIC_STEPS = 'lic.steps'
LIC_STEP_SIZE = 'lic.stepSize'
LIC_CONTRAST = 'lic.contrast'
LIC_ENHANCED = 'lic.enhanced'
LIC_INTENSITY = 'lic.intensity'

REPRESENTATIONS = ('', 'points', 'outline')
SHADINGS = ('', 'flat', 'smooth', 'phong')
CURVATURES = ('', 'gaussian', 'mean', 'maximum', 'minimum')
LIC_CONTRASTS = ('off', 'lic', 'color', 'both')

CURVATURE_ARRAY = 'Curvature'

DEFAULTS = {
    POINT_SIZE: 3.0, SPECULAR: 0.0, SPECULAR_POWER: 20.0, SPECULAR_COLOR: '#ffffff',
    FE_ANGLE: 30.0, FE_COLOR: '#000000', FE_WIDTH: 2.0,
    NORMALS_SCALE: 0.05, NORMALS_MAX: 2000,
    LIC_STEPS: 40, LIC_STEP_SIZE: 0.4, LIC_CONTRAST: 'off', LIC_INTENSITY: 0.8,
}


def representation(props) -> str:
    rep = P.getStr(props, REP, '')
    return rep if rep in REPRESENTATIONS else ''


def _rgb(text, default):
    text = (text or default).strip().lstrip('#')
    try:
        if len(text) != 6:
            raise ValueError(text)
        return tuple(int(text[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    except ValueError:
        return _rgb(default, '#000000') if text != default.lstrip('#') else (0.0, 0.0, 0.0)


# ---- GFX-17 / GFX-31: the actor property ------------------------------------
def applyProperty(prop, props) -> None:
    """Representation override + shading + specular on a vtkProperty.  Runs
    after the legacy edges/faces mode was applied, so '' keeps that mode."""
    rep = representation(props)
    if rep == 'points':
        prop.SetRepresentationToPoints()
        prop.EdgeVisibilityOff()
        prop.SetPointSize(max(1.0, P.getFloat(props, POINT_SIZE, DEFAULTS[POINT_SIZE])))
        prop.RenderPointsAsSpheresOff()  # VTK 9.5.2 draws nothing for sphere points on the AMD driver (see lagrangian.py, 7bb76af8)
    elif rep == 'outline':
        prop.SetRepresentationToSurface()
        prop.EdgeVisibilityOff()
        prop.RenderPointsAsSpheresOff()
    else:
        prop.RenderPointsAsSpheresOff()
    shading = P.getStr(props, SHADING, '')
    if shading == 'flat':
        prop.SetInterpolationToFlat()
    elif shading == 'phong':
        prop.SetInterpolationToPhong()
    else:  # '' (legacy) and smooth are Gouraud
        prop.SetInterpolationToGouraud()
    prop.SetSpecular(min(1.0, max(0.0, P.getFloat(props, SPECULAR, DEFAULTS[SPECULAR]))))
    prop.SetSpecularPower(max(1.0, P.getFloat(props, SPECULAR_POWER, DEFAULTS[SPECULAR_POWER])))
    prop.SetSpecularColor(*_rgb(P.getStr(props, SPECULAR_COLOR, ''), DEFAULTS[SPECULAR_COLOR]))


def wantsPointNormals(props) -> bool:
    return P.getStr(props, SHADING, '') in ('smooth', 'phong')


def _detach(output):
    copy = output.NewInstance()
    copy.DeepCopy(output)
    return copy


def _asPolyData(data):
    if data is None or isinstance(data, vtkPolyData):
        return data
    from vtkmodules.vtkFiltersGeometry import vtkGeometryFilter
    geo = vtkGeometryFilter()
    geo.SetInputDataObject(data)
    geo.Update()
    return _detach(geo.GetOutput())


def withPointNormals(data, featureAngle: float = 30.0):
    """Point normals (split at sharp edges) so Gouraud/Phong look smooth."""
    data = _asPolyData(data)
    if data is None or data.GetNumberOfPolys() == 0:
        return data
    from vtkmodules.vtkFiltersCore import vtkPolyDataNormals
    n = vtkPolyDataNormals()
    n.SetInputData(data)
    n.SetFeatureAngle(featureAngle)
    n.SplittingOn()
    n.ConsistencyOff()
    n.ComputePointNormalsOn()
    n.ComputeCellNormalsOff()
    n.Update()
    return _detach(n.GetOutput())


def outlineOf(data):
    """GFX-17 Outline: the dataset's bounding-box outline (12 lines)."""
    from vtkmodules.vtkFiltersSources import vtkOutlineSource
    src = vtkOutlineSource()
    src.SetBounds(data.GetBounds())
    src.Update()
    return _detach(src.GetOutput())


# ---- GFX-18 ---------------------------------------------------------------
def featureEdgesOf(data, angle: float):
    """Boundary + non-manifold + feature edges sharper than ``angle`` degrees."""
    from foamflow.base.render.filters import makeFeatureEdges
    data = _asPolyData(data)
    fe = makeFeatureEdges(float(angle))
    fe.SetInputData(data)
    fe.Update()
    return _detach(fe.GetOutput())


# ---- GFX-38 ---------------------------------------------------------------
_CURV_ARRAY = {'gaussian': 'Gauss_Curvature', 'mean': 'Mean_Curvature',
               'maximum': 'Maximum_Curvature', 'minimum': 'Minimum_Curvature'}


def curvatureOf(data, mode: str):
    """(polydata with point array ``Curvature``, (lo, hi) colour range) or
    (data, None) when the surface has no polygons."""
    from vtkmodules.vtkFiltersCore import vtkTriangleFilter
    from vtkmodules.vtkFiltersGeneral import vtkCurvatures
    from vtkmodules.util.numpy_support import vtk_to_numpy
    import numpy as np
    data = _asPolyData(data)
    if data is None or data.GetNumberOfPolys() == 0 or mode not in _CURV_ARRAY:
        return data, None
    tri = vtkTriangleFilter()
    tri.SetInputData(data)
    curv = vtkCurvatures()
    curv.SetInputConnection(tri.GetOutputPort())
    {'gaussian': curv.SetCurvatureTypeToGaussian, 'mean': curv.SetCurvatureTypeToMean,
     'maximum': curv.SetCurvatureTypeToMaximum,
     'minimum': curv.SetCurvatureTypeToMinimum}[mode]()
    curv.Update()
    out = _detach(curv.GetOutput())
    arr = out.GetPointData().GetArray(_CURV_ARRAY[mode])
    arr.SetName(CURVATURE_ARRAY)
    values = vtk_to_numpy(arr)
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return out, (0.0, 1.0)
    lo, hi = (float(x) for x in np.percentile(finite, (2.0, 98.0)))
    if mode in ('gaussian', 'mean'):          # signed: centre the diverging map on 0
        m = max(abs(lo), abs(hi)) or 1.0
        lo, hi = -m, m
    if hi <= lo:
        hi = lo + 1.0
    return out, (lo, hi)


def curvatureLookupTable() -> vtkLookupTable:
    """Blue-white-red diverging table for curvature (its own, not the graphic's)."""
    from vtkmodules.vtkRenderingCore import vtkColorTransferFunction
    ctf = vtkColorTransferFunction()
    ctf.SetColorSpaceToDiverging()
    ctf.AddRGBPoint(0.0, 0.230, 0.299, 0.754)
    ctf.AddRGBPoint(0.5, 0.865, 0.865, 0.865)
    ctf.AddRGBPoint(1.0, 0.706, 0.016, 0.150)
    lut = vtkLookupTable()
    lut.SetNumberOfTableValues(256)
    lut.Build()
    for i in range(256):
        r, g, b = ctf.GetColor(i / 255.0)
        lut.SetTableValue(i, r, g, b, 1.0)
    return lut


def normalGlyphsOf(data, scale: float, maxCount: int):
    """Arrows along the face normals at (up to ``maxCount``) cell centres;
    ``scale`` is a fraction of the bounding-box diagonal."""
    from vtkmodules.vtkFiltersCore import vtkGlyph3D, vtkMaskPoints, vtkPolyDataNormals
    from vtkmodules.vtkFiltersCore import vtkCellCenters
    from vtkmodules.vtkFiltersSources import vtkArrowSource
    data = _asPolyData(data)
    if data is None or data.GetNumberOfPolys() == 0:
        return None
    n = vtkPolyDataNormals()
    n.SetInputData(data)
    n.ComputeCellNormalsOn()
    n.ComputePointNormalsOff()
    n.SplittingOff()
    n.ConsistencyOff()
    n.AutoOrientNormalsOff()
    centres = vtkCellCenters()
    centres.SetInputConnection(n.GetOutputPort())
    centres.VertexCellsOn()
    centres.Update()
    pts = _detach(centres.GetOutput())
    normals = pts.GetPointData().GetArray('Normals')
    if normals is None:
        return None
    pts.GetPointData().SetNormals(normals)
    mask = vtkMaskPoints()
    mask.SetInputData(pts)
    mask.SetMaximumNumberOfPoints(max(1, int(maxCount)))
    mask.SetOnRatio(max(1, pts.GetNumberOfPoints() // max(1, int(maxCount))))
    mask.GenerateVerticesOff()
    arrow = vtkArrowSource()
    glyph = vtkGlyph3D()
    glyph.SetInputConnection(mask.GetOutputPort())
    glyph.SetSourceConnection(arrow.GetOutputPort())
    glyph.SetVectorModeToUseNormal()
    glyph.OrientOn()
    glyph.SetScaleModeToDataScalingOff()
    b = data.GetBounds()
    diag = math.sqrt(sum((b[2 * i + 1] - b[2 * i]) ** 2 for i in range(3))) or 1.0
    glyph.SetScaleFactor(max(1e-12, float(scale)) * diag)
    glyph.Update()
    return _detach(glyph.GetOutput())


# ---- GFX-23 ---------------------------------------------------------------
@dataclass
class LicConfig:
    field: str = ''
    steps: int = 40
    stepSize: float = 0.4
    contrast: str = 'off'
    enhanced: bool = True
    intensity: float = 0.8

    @classmethod
    def fromProps(cls, props) -> 'LicConfig':
        contrast = P.getStr(props, LIC_CONTRAST, 'off')
        return cls(field=P.getStr(props, LIC_FIELD, ''),
                   steps=max(1, P.getInt(props, LIC_STEPS, DEFAULTS[LIC_STEPS])),
                   stepSize=max(1e-3, P.getFloat(props, LIC_STEP_SIZE, DEFAULTS[LIC_STEP_SIZE])),
                   contrast=contrast if contrast in LIC_CONTRASTS else 'off',
                   enhanced=P.getBool(props, LIC_ENHANCED, True),
                   intensity=min(1.0, max(0.0, P.getFloat(props, LIC_INTENSITY,
                                                          DEFAULTS[LIC_INTENSITY]))))


def _vectorArrays(attrs):
    names = []
    for i in range(attrs.GetNumberOfArrays()):
        a = attrs.GetArray(i)
        if a is not None and a.GetNumberOfComponents() == 3 and a.GetName():
            names.append(a.GetName())
    return names


def licVectorField(data, wanted: str = '') -> str:
    """The vector array the LIC follows: ``wanted`` when the data has it,
    else U, else the first 3-component array; '' when there is none."""
    if data is None:
        return ''
    names = _vectorArrays(data.GetPointData()) + _vectorArrays(data.GetCellData())
    names = [n for n in names if n.lower() not in ('normals', 'coordinates', 'c', 'cc')] \
        or names
    for choice in (wanted, 'U'):
        if choice and choice in names:
            return choice
    return names[0] if names else ''


def licInputOf(data, field: str):
    """Data with ``field`` as point vectors (cell data is averaged to points)."""
    data = _asPolyData(data)
    if data is None or not field:
        return data
    if data.GetPointData().GetArray(field) is not None:
        out = _detach(data)
    else:
        from vtkmodules.vtkFiltersCore import vtkCellDataToPointData
        c2p = vtkCellDataToPointData()
        c2p.SetInputData(data)
        c2p.PassCellDataOn()
        c2p.Update()
        out = _detach(c2p.GetOutput())
    vec = out.GetPointData().GetArray(field)
    if vec is not None:
        out.GetPointData().SetVectors(vec)
    return out


def makeLicMapper():
    from vtkmodules.vtkRenderingLICOpenGL2 import vtkSurfaceLICMapper
    return vtkSurfaceLICMapper()


def isLicMapper(mapper) -> bool:
    return type(mapper).__name__ == 'vtkSurfaceLICMapper'


def configureLic(mapper, cfg: LicConfig, field: str) -> None:
    from vtkmodules.vtkRenderingLICOpenGL2 import vtkSurfaceLICInterface as I
    mapper.SetInputArrayToProcess(0, 0, 0, vtkDataObject.FIELD_ASSOCIATION_POINTS, field)
    lic = mapper.GetLICInterface()
    lic.SetEnable(1)
    lic.SetNumberOfSteps(int(cfg.steps))
    lic.SetStepSize(float(cfg.stepSize))
    lic.SetEnhancedLIC(1 if cfg.enhanced else 0)
    lic.SetEnhanceContrast({'off': I.ENHANCE_CONTRAST_OFF, 'lic': I.ENHANCE_CONTRAST_LIC,
                            'color': I.ENHANCE_CONTRAST_COLOR,
                            'both': I.ENHANCE_CONTRAST_BOTH}[cfg.contrast])
    lic.SetLICIntensity(float(cfg.intensity))


def swapMapper(old, new):
    """Copy the colouring state of ``old`` onto ``new`` (a LIC <-> plain swap).
    Field by field: vtkSurfaceLICMapper.ShallowCopy of a plain mapper crashes."""
    new.SetLookupTable(old.GetLookupTable())
    new.SetScalarVisibility(old.GetScalarVisibility())
    new.SetScalarMode(old.GetScalarMode())
    new.SetColorMode(old.GetColorMode())
    new.SetScalarRange(*old.GetScalarRange())
    new.SetUseLookupTableScalarRange(old.GetUseLookupTableScalarRange())
    new.SetInterpolateScalarsBeforeMapping(old.GetInterpolateScalarsBeforeMapping())
    new.SetArrayAccessMode(old.GetArrayAccessMode())
    new.SetArrayName(old.GetArrayName() or '')
    new.SetArrayComponent(old.GetArrayComponent())
    new.SetArrayId(old.GetArrayId())
    return new


def setNonDefault(props, key, value, default) -> None:
    """Store ``value`` unless it is the default and the key was never stored
    (so items saved before P4 keep their XML unchanged)."""
    text = value if isinstance(value, str) else (
        ('true' if value else 'false') if isinstance(value, bool) else str(value))
    dtext = default if isinstance(default, str) else (
        ('true' if default else 'false') if isinstance(default, bool) else str(default))
    if text == dtext and key not in props:
        return
    props[key] = text
