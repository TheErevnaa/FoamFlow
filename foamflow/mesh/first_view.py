#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The first look at a case (R11.26, RG-21, RG-62): a 2D case face on, any other one from a corner.

The canvas used to keep VTK's start direction (along -Z), so a pipe along Z opened end-on. The direction is chosen
once per case; a mesh that is loaded again (remesh, scale, move) keeps the view the user has turned to.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

ISOMETRIC = ((-1, -1, -1), (0, 0, 1))
#: axis across a 2D case -> look along, up on screen: the other two axes read left to right and bottom to top
FACE_ON = (((-1, 0, 0), (0, 0, 1)), ((0, 1, 0), (0, 0, 1)), ((0, 0, -1), (0, 1, 0)))
_SAMPLES = 400


def _acrossAxis(surfaces):
    """The axis the faces of these patches look along (area weighted over a sample), None without faces."""
    from vtkmodules.vtkCommonCore import vtkIdList
    from vtkmodules.vtkCommonDataModel import vtkPolygon
    weight = [0.0, 0.0, 0.0]
    for surface in surfaces:
        n = surface.GetNumberOfCells()
        for cell in range(0, n, max(1, n // _SAMPLES)):
            ids = vtkIdList()
            surface.GetCellPoints(cell, ids)
            normal = [0.0, 0.0, 0.0]
            area = vtkPolygon.ComputeArea(surface.GetPoints(), ids.GetNumberOfIds(),
                                          [ids.GetId(i) for i in range(ids.GetNumberOfIds())], normal)
            for i in range(3):
                weight[i] += abs(normal[i]) * area
    return weight.index(max(weight)) if max(weight) > 0 else None


def firstDirection(actorInfos) -> tuple:
    """(look along, up) for a mesh given as {boundary id: ActorInfo}."""
    from foamflow.coredb import coredb
    from foamflow.coredb.boundary_db import BoundaryType
    flat = []
    try:
        db = coredb.CoreDB()
        for region in db.getRegions():
            for bcid, _name, kind in db.getBoundaryConditions(region):
                if kind in (BoundaryType.EMPTY.value, BoundaryType.WEDGE.value):
                    flat.append(str(bcid))
        surfaces = [info.dataSet for bcid, info in actorInfos.items()
                    if str(bcid) in flat and info.isSurface() and info.dataSet is not None]
        axis = _acrossAxis(surfaces) if surfaces else None
    except Exception:  # noqa: BLE001 - no case settings: the ordinary view
        logger.debug('2D case not recognised', exc_info=True)
        axis = None
    return ISOMETRIC if axis is None else FACE_ON[axis]


def showFirst(view, actorInfos) -> bool:
    """Turn ``view`` (a RenderingView) for a case it has not shown yet, and fit. False: already shown."""
    from foamflow.openfoam.file_system import FileSystem
    canvas = view.view() if hasattr(view, 'view') else None
    case = str(FileSystem.caseRoot() or '')
    if not hasattr(canvas, 'lookAlong') or not actorInfos or getattr(canvas, '_ffFirstViewOf', None) == case:
        return False
    canvas._ffFirstViewOf = case
    canvas.lookAlong(*firstDirection(actorInfos))
    return True
