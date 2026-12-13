"""Validated warp-filter construction (P0: native crash in vtkWarpVector).

vtkWarpVector reads 3 components per point.  Handing it a 1-component array
(for example the graphic's own scalar field, or a field left over from scalar
mode) reads out of bounds and kills the process with an access violation.
vtkWarpScalar likewise needs exactly one component.  This module checks the
array against the dataset before any VTK warp filter is built.
"""
import logging

from vtkmodules.vtkFiltersCore import vtkPassThrough

from foamflow.base.render import filters as rfilters

logger = logging.getLogger(__name__)


def _leaves(data):
    """Yield the non-composite leaf datasets of ``data``."""
    if data is None:
        return
    if data.IsA('vtkCompositeDataSet'):
        it = data.NewIterator()
        it.InitTraversal()
        while not it.IsDoneWithTraversal():
            yield from _leaves(it.GetCurrentDataObject())
            it.GoToNextItem()
    else:
        yield data


def pointArrayComponents(data) -> dict:
    """{name: components} of the point arrays present in every leaf that has
    points (an array absent from some leaf is reported as missing)."""
    result = None
    for leaf in _leaves(data):
        if not hasattr(leaf, 'GetPointData') or leaf.GetNumberOfPoints() == 0:
            continue
        pd = leaf.GetPointData()
        here = {}
        for i in range(pd.GetNumberOfArrays()):
            arr = pd.GetAbstractArray(i)
            if arr is not None and arr.GetName():
                here[arr.GetName()] = arr.GetNumberOfComponents()
        if result is None:
            result = here
        else:
            result = {k: v for k, v in result.items() if here.get(k) == v}
    return result or {}


def resolveWarpField(data, mode: str, field: str):
    """Return a field name valid for ``mode`` ('vector' needs 3 components,
    anything else 1), or None when none can be found."""
    need = 3 if mode == 'vector' else 1
    comps = pointArrayComponents(data)
    if field and comps.get(field) == need:
        return field
    if need == 3:
        for name in ('U', 'velocity', 'Velocity'):
            if comps.get(name) == 3:
                return name
        for name, n in comps.items():
            if n == 3:
                return name
    reason = ('missing' if field not in comps else
              f'has {comps[field]} component(s), need {need}')
    logger.warning("warp (%s): field %r %s; no valid default", mode,
                   field, reason)
    return None


def makeValidatedWarp(data, mode: str, field: str, factor: float):
    """A warp filter for a validated array, else a vtkPassThrough (no warp)."""
    name = resolveWarpField(data, mode, field)
    if name is None:
        return vtkPassThrough()
    if name != field:
        logger.warning("warp (%s): field %r invalid, using %r", mode, field, name)
    if mode == 'vector':
        return rfilters.makeWarpByVector(name, factor)
    return rfilters.makeWarpByScalar(name, factor)
