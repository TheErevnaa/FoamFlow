from enum import Enum

class OpenFoamBackend(Enum):
    OPENFOAM_V13 = "openfoam_v13"


_active_backend = OpenFoamBackend.OPENFOAM_V13

def get_backend() -> OpenFoamBackend:
    return _active_backend

def set_backend(b: OpenFoamBackend):
    global _active_backend
    _active_backend = b
