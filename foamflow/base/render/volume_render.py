#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Volume rendering of the internal mesh (P4 GFX-25).  Qt-free.

The cell zone mesh (vtkUnstructuredGrid) is resampled onto a regular image
(``vtkResampleToImage``) and drawn with ``vtkSmartVolumeMapper``.  Colour
follows the graphic's lookup table; opacity follows a piecewise-linear
transfer function the user edits as ``value:opacity`` pairs on a 0..1 scale of
the colour range.

Graphic.renderOptions keys:
  volume.on          'true' draws the volume
  volume.field       array name ('' = the graphic's field)
  volume.resolution  samples along the longest box edge (16..512, default 64)
  volume.opacity     'x:a, x:a, ...' with x, a in [0, 1] (default ramp 0:0, 1:0.6)
  volume.shade       'true' shades the volume with the scene lights
"""
from __future__ import annotations

from dataclasses import dataclass

from foamflow.base.graphic import props_xml as P

ON = 'volume.on'
FIELD = 'volume.field'
RESOLUTION = 'volume.resolution'
OPACITY = 'volume.opacity'
SHADE = 'volume.shade'

DEFAULT_OPACITY = '0:0, 1:0.6'
DEFAULT_RESOLUTION = 64
OPACITY_PRESETS = (('Ramp up', '0:0, 1:0.6'), ('Ramp down', '0:0.6, 1:0'),
                   ('Flat', '0:0.2, 1:0.2'), ('Peak (mid range)', '0:0, 0.5:0.8, 1:0'),
                   ('High values only', '0:0, 0.7:0, 1:0.9'))
MAGNITUDE_SUFFIX = '_magnitude'


class OpacityError(ValueError):
    pass


def parseOpacityPoints(text: str) -> list[tuple[float, float]]:
    """'x:a, x:a' -> sorted [(x, a)]; raises OpacityError naming the bad part."""
    points = []
    for raw in (text or '').replace(';', ',').split(','):
        raw = raw.strip()
        if not raw:
            continue
        if ':' not in raw:
            raise OpacityError(f'"{raw}" is not value:opacity')
        xs, _, ys = raw.partition(':')
        try:
            x, a = float(xs), float(ys)
        except ValueError:
            raise OpacityError(f'"{raw}" is not two numbers') from None
        if not (0.0 <= x <= 1.0 and 0.0 <= a <= 1.0):
            raise OpacityError(f'"{raw}": value and opacity must be in 0..1')
        points.append((x, a))
    if len(points) < 2:
        raise OpacityError('give at least two value:opacity points')
    return sorted(points)


@dataclass
class VolumeConfig:
    on: bool = False
    field: str = ''
    resolution: int = DEFAULT_RESOLUTION
    opacity: str = DEFAULT_OPACITY
    shade: bool = False

    @classmethod
    def fromOptions(cls, options) -> 'VolumeConfig':
        options = options or {}
        return cls(on=P.getBool(options, ON),
                   field=P.getStr(options, FIELD, ''),
                   resolution=min(512, max(16, P.getInt(options, RESOLUTION, DEFAULT_RESOLUTION))),
                   opacity=P.getStr(options, OPACITY, DEFAULT_OPACITY) or DEFAULT_OPACITY,
                   shade=P.getBool(options, SHADE))

    def signature(self):
        return (self.on, self.field, self.resolution, self.opacity, self.shade)


def opacityFunction(points, lo: float, hi: float):
    from vtkmodules.vtkCommonDataModel import vtkPiecewiseFunction
    f = vtkPiecewiseFunction()
    span = (hi - lo) or 1.0
    for x, a in points:
        f.AddPoint(lo + x * span, a)
    return f


def colourFunction(lut, lo: float, hi: float, samples: int = 64, ownRange: bool = False):
    """Sample the graphic's lookup table into a colour transfer function.

    ``ownRange`` (FA-A59-1: a separate Volume field): the field's lo..hi is
    spread over the whole colour map, not read at the graphic field's range."""
    from vtkmodules.vtkRenderingCore import vtkColorTransferFunction
    ctf = vtkColorTransferFunction()
    span = (hi - lo) or 1.0
    rgb = [0.0, 0.0, 0.0]
    tableLo, tableHi = lut.GetTableRange() if lut is not None and ownRange else (lo, hi)
    for i in range(samples):
        v = lo + span * i / (samples - 1)
        if lut is not None:
            lut.GetColor(tableLo + (tableHi - tableLo) * i / (samples - 1) if ownRange else v, rgb)
        else:
            rgb = [i / (samples - 1)] * 3
        ctf.AddRGBPoint(v, *rgb)
    return ctf


def _pickArray(image, name):
    """(array name on the image's point data, its range) -- a vector becomes
    its magnitude."""
    from vtkmodules.util.numpy_support import numpy_to_vtk, vtk_to_numpy
    import numpy as np
    pd = image.GetPointData()
    arr = pd.GetArray(name)
    if arr is None:
        return None, None
    if arr.GetNumberOfComponents() > 1:
        mag = np.linalg.norm(vtk_to_numpy(arr).reshape(-1, arr.GetNumberOfComponents()), axis=1)
        out = numpy_to_vtk(np.ascontiguousarray(mag, dtype=np.float32), deep=1)
        out.SetName(name + MAGNITUDE_SUFFIX)
        pd.AddArray(out)
        arr = out
    mask = pd.GetArray('vtkValidPointMask')
    values = vtk_to_numpy(arr)
    if mask is not None:
        valid = vtk_to_numpy(mask).astype(bool)
        values = values[valid] if valid.any() else values
    return arr.GetName(), (float(np.min(values)), float(np.max(values))) if values.size else (0.0, 1.0)


def _blankOutside(image, name, lo, hi) -> float:
    """Samples outside the mesh (vtkValidPointMask == 0) get a value below
    the range whose opacity is 0; returns that value."""
    from vtkmodules.util.numpy_support import vtk_to_numpy
    sentinel = lo - ((hi - lo) or 1.0)
    pd = image.GetPointData()
    mask = pd.GetArray('vtkValidPointMask')
    arr = pd.GetArray(name)
    if mask is not None and arr is not None and arr.GetNumberOfComponents() == 1:
        values = vtk_to_numpy(arr)
        values[vtk_to_numpy(mask) == 0] = sentinel
        arr.Modified()
    return sentinel


def resample(mesh, resolution: int):
    """The mesh resampled onto a box-aligned image, ``resolution`` samples on
    its longest edge.

    R11.14 A2.4 P3: the volume operation ``volume.image``
    (``foamflow.volume_ops.flow_ops``), run where the volume is; ``mesh`` is a
    ``VolumeRef`` or (report phase) the internal mesh itself."""
    from foamflow.volume_ops import flow_ops
    return flow_ops.call('volume.image', {'resolution': int(resolution)}, mesh).value


async def resampleAsync(mesh, resolution: int):
    """``resample`` awaited: the voxel grid asked where the volume is (server
    mode: the data server's image answer), never computed on the window loop."""
    from foamflow.volume_ops import flow_ops
    return (await flow_ops.requestOn('volume.image', {'resolution': int(resolution)}, mesh)).value


def buildVolume(mesh, fieldName: str, cfg: VolumeConfig, lut=None, valueRange=None, image=None):
    """(vtkVolume, info dict) or (None, reason).  ``valueRange`` overrides the
    data range (the graphic's colour range).  ``image``: the voxel grid
    already asked for (``resampleAsync``); without it it is resampled here."""
    from vtkmodules.vtkRenderingCore import vtkVolume, vtkVolumeProperty
    from vtkmodules.vtkRenderingVolumeOpenGL2 import vtkSmartVolumeMapper
    if mesh is None or mesh.GetNumberOfCells() == 0:
        return None, 'no internal mesh'
    points = parseOpacityPoints(cfg.opacity)
    if image is None:
        image = resample(mesh, cfg.resolution)
    name, dataRange = _pickArray(image, fieldName)
    if name is None:
        return None, f'field "{fieldName}" is not on the internal mesh'
    lo, hi = valueRange if valueRange is not None and valueRange[1] > valueRange[0] else dataRange
    if name.endswith(MAGNITUDE_SUFFIX) and valueRange is not None and valueRange[0] < 0:
        lo, hi = dataRange
    sentinel = _blankOutside(image, name, lo, hi)
    image.GetPointData().SetActiveScalars(name)
    mapper = vtkSmartVolumeMapper()
    mapper.SetInputData(image)
    mapper.SetScalarModeToUsePointFieldData()
    mapper.SelectScalarArray(name)
    prop = vtkVolumeProperty()
    prop.SetColor(colourFunction(lut, lo, hi, ownRange=bool(getattr(cfg, 'field', ''))))
    opacity = opacityFunction(points, lo, hi)
    opacity.AddPoint(sentinel, 0.0)                       # outside the mesh: clear
    opacity.AddPoint(lo - 1e-6 * ((hi - lo) or 1.0), 0.0)
    prop.SetScalarOpacity(opacity)
    prop.SetInterpolationTypeToLinear()
    if cfg.shade:
        prop.ShadeOn()
    else:
        prop.ShadeOff()
    volume = vtkVolume()
    volume.SetMapper(mapper)
    volume.SetProperty(prop)
    return volume, {'array': name, 'range': (lo, hi),
                    'dimensions': image.GetDimensions(), 'points': points}
