#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P1's request kinds: ``volume.meta``, ``field.range``, ``boundary.patches``, ``volume.release``."""
from __future__ import annotations

from foamflow.volume_ops import result as R
from foamflow.volume_ops import rules
from foamflow.volume_ops.registry import volume_op


@volume_op('volume.meta')
def volumeMeta(view, params):
    """Bounds, counts, cell-type census (polyhedra), field names of the volume."""
    meta = view.ref.meta.asDict()
    census = view.cellTypes
    meta['cellTypes'] = dict(census)
    meta['nPolyhedra'] = rules.polyhedraIn(census)
    meta['contourFilter'] = rules.contourFilterFor(census)
    meta['layout'] = view.layout
    return R.numbers(meta)


@volume_op('field.range')
def fieldRange(view, params):
    """``{'min', 'max', 'pointSource'}`` of ``params['field']``.

    params: ``field`` (str), ``component`` (None, 'magnitude' or an int),
    ``points`` (bool: point values, by the point-field rule)."""
    name = params['field']
    component = params.get('component')
    points = bool(params.get('points', False))
    lo, hi = view.range(name, component, points)
    out = {'min': lo, 'max': hi}
    if points:
        out['pointSource'] = rules.pointFieldSource(view.internal(), name)
    return R.numbers(out)


@volume_op('boundary.patches')
def boundaryPatches(view, params):
    """``name -> vtkPolyData`` of the boundary patches (``params['names']`` to pick some).

    Local mode: the patches of the held block.  Server mode forwards to A2.3's
    ``boundary`` request (FoamFlow's own boundary reader)."""
    patches = view.patches(params.get('region'))
    names = params.get('names')
    if names:
        patches = {n: patches[n] for n in names if n in patches}
    return R.blocks(patches)


@volume_op('volume.release')
def volumeRelease(view, params):
    """Drop the volume and its caches (merged mesh, point fields, ranges)."""
    view.release()
    return R.numbers({'released': True})
