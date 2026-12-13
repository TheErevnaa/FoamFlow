# -*- coding: utf-8 -*-
"""Glyph orientation and scale arrays chosen apart from the vector field (P4 GFX-09).

A vectors graphic used to draw glyphs only from its vector field: the vector
both oriented and scaled every glyph.  Two display-item properties now pick
each role on its own (the Glyphs tab of the graphics editor writes them):

``vector.orientField``
    ''      the graphic's vector field (legacy)
    'none'  no orientation: every glyph keeps the source's own axis, so a
            sphere / cone field of a SCALAR quantity can be drawn
    <name>  another vector point array orients the glyphs
``vector.scaleBy`` 'field' + ``vector.scaleField`` <name>
    each glyph is scaled by |<name>| (the magnitude of a vector array, the
    absolute value of a scalar), clipped by the Colour tab's clamp
    (``vector.clampMin`` / ``vector.clampMax``) when one is set.

``applyToControl`` runs after DisplayControl's own glyph set-up (its length
clamp, B-08) and before the glyph is updated.  Nothing changes for an item
without these keys.  No Qt imports.
"""
from __future__ import annotations

import logging
from typing import Optional

import numpy as np

logger = logging.getLogger(__name__)

ORIENT_KEY = 'vector.orientField'
SCALE_BY_KEY = 'vector.scaleBy'
SCALE_FIELD_KEY = 'vector.scaleField'
SCALE_ARRAY = '__ffGlyphFieldScale'
NO_ORIENTATION = 'none'

# vtkGlyph3D input-array indices (DisplayControl.Glyph3DArray)
_SCALARS, _VECTORS = 0, 1


def settings(props: dict) -> tuple[str, Optional[str]]:
    """(orient, scaleField) from the item properties; scaleField None unless
    ``vector.scaleBy`` is 'field' with a field named."""
    orient = str((props or {}).get(ORIENT_KEY, '') or '').strip()
    scaleField = None
    if str((props or {}).get(SCALE_BY_KEY, '') or '') == 'field':
        scaleField = str((props or {}).get(SCALE_FIELD_KEY, '') or '').strip() or None
    return orient, scaleField


def magnitudes(array) -> Optional[np.ndarray]:
    """|value| per tuple of a VTK data array (vector magnitude / scalar abs)."""
    if array is None:
        return None
    from vtkmodules.util.numpy_support import vtk_to_numpy
    values = vtk_to_numpy(array).astype(np.float64)
    if values.ndim == 1:
        return np.abs(values)
    return np.linalg.norm(values.reshape(len(values), -1), axis=1)


def scaleArray(data, field: str, clamp=None):
    """A copy of ``data`` (shallow) with the per-point glyph scale array, or
    None when ``data`` has no point array ``field``."""
    array = data.GetPointData().GetArray(field) if data is not None else None
    values = magnitudes(array)
    if values is None:
        return None
    if clamp is not None:
        values = np.clip(values, clamp[0], clamp[1])
    from vtkmodules.util.numpy_support import numpy_to_vtk
    out = data.NewInstance()
    out.ShallowCopy(data)
    scale = numpy_to_vtk(np.ascontiguousarray(values), deep=True)
    scale.SetName(SCALE_ARRAY)
    out.GetPointData().AddArray(scale)
    return out


def autoScaleFactor(length: float, data, field: str, typed: Optional[float]) -> Optional[float]:
    """G-16 rule for a scale field: ``typed`` when the user typed one, else the
    longest glyph is ``length`` (the control's fraction of the model diagonal)."""
    if typed is not None:
        return typed
    values = magnitudes(data.GetPointData().GetArray(field)) if data is not None else None
    if values is None or not len(values):
        return None
    top = float(np.nanmax(values))
    return length / top if top > 0.0 and np.isfinite(top) else None


def applyToControl(dc) -> bool:
    """Apply the orientation / scale arrays to ``dc`` (a DisplayControl) after
    its own glyph set-up.  True when anything was changed."""
    item = dc._displayItem
    orient, scaleField = settings(item.properties)
    if not orient and scaleField is None:
        return False
    from vtkmodules.vtkCommonDataModel import vtkDataObject
    points = vtkDataObject.FIELD_ASSOCIATION_POINTS
    glyph, mask = dc._vectorGlyph, dc._vectorMask
    if orient == NO_ORIENTATION:
        glyph.OrientOff()
    elif orient:
        data = item.dataSet
        if data is not None and data.GetPointData().GetArray(orient) is None:
            logger.warning('glyphs: no point array %r to orient by; using the vector field', orient)
        else:
            glyph.SetInputArrayToProcess(_VECTORS, 0, 0, points, orient)
            glyph.SetVectorModeToUseVector()
            glyph.OrientOn()
    if scaleField is None or dc._graphic.vectorFixedLength:
        return True
    mask.Update()
    clamp = getattr(dc, '_vectorClamp', None)
    scaled = scaleArray(mask.GetOutput(), scaleField, clamp)
    if scaled is None:
        logger.warning('glyphs: no point array %r to scale by', scaleField)
        return True
    glyph.SetInputData(scaled)
    glyph.SetInputArrayToProcess(_SCALARS, 0, 0, points, SCALE_ARRAY)
    glyph.SetScaleModeToScaleByScalar()
    factor = _controlScaleFactor(dc, scaleField)
    if factor is not None:
        glyph.SetScaleFactor(factor)
    return True


def _controlScaleFactor(dc, scaleField: str) -> Optional[float]:
    from foamflow.base.graphic.graphic import Graphic
    text = str(dc._graphic.vectorScaleFactor).strip()
    if text != Graphic.__dataclass_fields__['vectorScaleFactor'].default:
        return None        # typed: DisplayControl already set it
    data = item_data = dc._displayItem.dataSet
    mesh = getattr(dc._graphic, 'internalMesh', None) or item_data
    try:
        b = mesh.GetBounds()
    except Exception:   # noqa: BLE001
        return None
    diag = ((b[1] - b[0]) ** 2 + (b[3] - b[2]) ** 2 + (b[5] - b[4]) ** 2) ** 0.5
    if not diag > 0.0 or diag == float('inf'):
        return None
    return autoScaleFactor(dc.AUTO_VECTOR_SCALE_FRACTION * diag, data, scaleField, None)
