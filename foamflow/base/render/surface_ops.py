#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Pure-VTK surface building for the derived surface kinds (P4 package surf).

Every function takes plain VTK data sets (the collected internal mesh, a
patch's polydata, the data set of another surface) and returns a new VTK data
set; nothing here reads the case, the CoreDB or Qt.  The scaffold class
``foamflow.base.scaffold.derived_scaffold.DerivedScaffold`` gathers the inputs
and calls these, so a graphic, the editor's live preview, a report and the
export all build one surface the same way.

Capabilities (gap_matrix ids):

* SURF-03  ``parallelOffsets`` + ``cutParallel``: N parallel planes.
* SURF-11  ``cutImplicit``: cylinder / cone cut of the mesh.
* SURF-14  ``thresholdSurface``: keep the part of a surface between two values.
* SURF-17  ``mergeSurfaces``: several surfaces as one.
* SURF-21  ``wallDistance`` + ``offsetFromWalls``: the surface at a distance
  from one or more patches (follows the wall shape).
* SURF-22  ``streamlines`` / ``longestLine``: traced lines as a surface.
* SURF-23  ``resampleToGrid`` + ``gridSurface``: structured (voxel) resample.
* SURF-24  ``cutParallel`` on a polydata: a saved surface sliced to lines.
* SURF-25  ``wallAdjacentCells``: the cells that touch the patches (N layers).
* SURF-18  ``surfaceStats``: cells, points, area, length, bounds.
"""
from __future__ import annotations

# R11.14 A2.4 P2: the functions live in foamflow.volume_ops.surface_build, where
# the volume ones run inside the ``scaffold.derived`` request (data server).
# This module keeps every name for its callers and tests.
from foamflow.volume_ops.surface_build import (  # noqa: F401
    DIRECTIONS, SurfaceOpError, _array, _cellConnectivity, _empty, _isEmpty, _unit, asPolyData,
    boundsAlong, cutImplicit, cutParallel, gridSurface, implicitFunction, linePolylines, longestLine,
    mergeSurfaces, offsetFromWalls, parallelOffsets, polylineLength, resampleToGrid, statsText,
    streamlines, surfaceStats, thresholdSurface, wallAdjacentCellIds, wallAdjacentCells, wallDistance)
