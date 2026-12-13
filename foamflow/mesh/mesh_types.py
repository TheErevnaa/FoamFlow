# -*- coding: utf-8 -*-
"""The mesh file types the window imports and the OpenFOAM converter of each (FF-0428).

Pure: no Qt and no project import, so the command layer can build the choices of
``mesh.import.convert`` without loading ``foamflow.coredb.project`` (whose graphics
import pulls PySide6.QtGui, forbidden by tests/test_app_cmd_guard.py).
``foamflow.mesh.mesh_manager`` re-exports both names.
"""
from enum import Enum, auto

from foamflow.mesh.flument_to_foam_control import FLUENT_CONVERTER


class MeshType(Enum):
    FOAMMESH = auto()       # HO3 G2: a FoamMesh file (.foammesh), first in the import list
    POLY_MESH = auto()
    FLUENT = auto()
    STAR_CCM = auto()
    GMSH = auto()
    IDEAS = auto()
    NAMS_PLOT3D = auto()


OPENFOAM_MESH_CONVERTERS = {
    MeshType.FOAMMESH: None,     # unpacked by foamflow.mesh.foammesh_import, no converter
    MeshType.POLY_MESH: None,
    MeshType.FLUENT: FLUENT_CONVERTER,
    MeshType.STAR_CCM: ('ccmToFoam',),
    MeshType.GMSH: ('gmshToFoam',),
    MeshType.IDEAS: ('ideasUnvToFoam',),
    MeshType.NAMS_PLOT3D: ('plot3dToFoam',),
}
