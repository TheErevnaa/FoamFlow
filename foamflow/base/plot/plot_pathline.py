#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Results > Plots: the trajectory of a massless particle from a seed point
(PLOT-20), for "Along a curve" to sample along.

``tracePathline`` integrates the velocity field of one written time with
``vtkStreamTracer`` (Runge-Kutta 4-5): in a steady (or frozen) flow this is
the pathline a particle released at the seed follows. The points come back
in the order a particle passes them (upstream end first when tracing both
ways) and thinned to at most ``maxPoints``, so the curve's table stays
readable; the curve is then sampled as a polyline.
"""
from __future__ import annotations

import numpy as np

DIRECTIONS = (('forward', 'Downstream of the seed'), ('backward', 'Upstream of the seed'),
              ('both', 'Both ways (through the seed)'))


def tracePathline(dataset, seed, field: str = 'U', direction: str = 'forward',
                  maxLength: float | None = None, maxPoints: int = 200) -> np.ndarray:
    """``(n, 3)`` points of the trajectory through ``seed`` in ``dataset``'s
    ``field``. Raises ValueError when the seed is outside the mesh or the
    trajectory has fewer than two points (a stagnant seed).

    R11.14 A2.4 P3: the trace is the volume operation ``pathline.trace``
    (``foamflow.volume_ops.flow_ops``), run where the volume is; ``dataset``
    is a ``VolumeRef`` or (report phase) the internal mesh itself."""
    from foamflow.volume_ops import flow_ops
    if direction not in ('forward', 'backward', 'both'):
        raise ValueError(f'direction must be forward, backward or both, got {direction!r}')
    params = {'seed': [float(v) for v in np.asarray(seed, dtype=float).reshape(3)],
              'field': field, 'direction': direction,
              'maxLength': float(maxLength) if maxLength else 0.0, 'maxPoints': int(maxPoints)}
    return flow_ops.call('pathline.trace', params, dataset).value['points']
