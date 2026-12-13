# -*- coding: utf-8 -*-
"""constant/<solid region>/thermophysicalTransport (R2-fix5 GMOD1 / MOD-013).

v13 ThermophysicalTransportModels/solid selects the model by `model`
(solidThermophysicalTransportModel.C:69) and falls back to isotropic when the
file is absent, so nothing is written unless the region stores a
`solidTransport` element. The `anisotropic` model reads, from
optionalSubDict("anisotropicCoeffs") (top level here, as the .H example):
  coordinateSystem { type; origin; coordinateRotation {...} }   (.C ctor)
  boundaryAligned  Switch, default false                        (.C ctor)
  zones { <cellZone> { type; origin; coordinateRotation {...} } } (.C ctor)
coordinateRotation is `axesRotation` (needs a pair, axesRotation.C operator=) or
`cylindrical` (axis/e3).
"""
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.region_db import RegionDB
from foamflow.openfoam.file_system import FileSystem


class SolidThermophysicalTransport(DictionaryFile):
    def __init__(self, rname: str):
        super().__init__(FileSystem.caseRoot(), self.constantLocation(rname),
                         'thermophysicalTransport')
        self._rname = rname
        self._db = CoreDBReader()

    def _coordinate_system(self, xp):
        db = self._db
        cs = {'type': 'cartesian', 'origin': db.getVector(xp + '/origin')}
        rot_type = db.getValue(xp + '/rotationType') or 'axes'
        e3 = db.getVector(xp + '/e3')
        if rot_type == 'axes':
            if not db.exists(xp + '/e1'):
                raise ValueError(
                    f"Solid region '{self._rname}': an 'axes' coordinate "
                    "rotation needs both e3 and e1 (axesRotation reads a pair)")
            # FA-RP3-2: axesRotation.H:99 TypeName("axesRotation"); 'axes' is fatal
            # in coordinateRotationNew.C:42-55.
            cs['coordinateRotation'] = {'type': 'axesRotation', 'e3': e3,
                                        'e1': db.getVector(xp + '/e1')}
        else:
            cs['coordinateRotation'] = {'type': 'cylindrical', 'e3': e3}
        return cs

    def build(self):
        if self._data is not None:
            return self
        db = self._db
        xp = RegionDB.getXPath(self._rname) + '/solidTransport'
        if not db.exists(xp):
            self._data = {}
            return self
        model = db.getValue(xp + '/model') or 'isotropic'
        data = {'model': model}
        if model == 'anisotropic' and _requireAnisotropicMaterial(db, self._rname):  # FA-RP4-2
            if db.exists(xp + '/boundaryAligned') and db.getBool(xp + '/boundaryAligned'):
                data['boundaryAligned'] = 'yes'
            if db.exists(xp + '/coordinateSystem'):
                data['coordinateSystem'] = self._coordinate_system(xp + '/coordinateSystem')
            zones = {}
            i = 1
            while db.exists(f'{xp}/zone[{i}]'):
                zx = f'{xp}/zone[{i}]'
                zones[db.getValue(zx + '/name')] = self._coordinate_system(zx + '/coordinateSystem')
                i += 1
            if zones:
                data['zones'] = zones
        self._data = data
        return self


def _requireAnisotropicMaterial(db, rname) -> bool:
    """FA-RP4-2: the anisotropic model rotates the material's vector Kappa (anisotropic.C:221-240,
    thermo.Kappa()). An isotropic solid fills only kappa and leaves Kappa at zero (SolidThermo.C:69-77),
    so the solid would conduct nothing. The region's material must be constAnisoSolidThermo or use
    constAnisoSolid transport."""
    from foamflow.openfoam.constant.material_extras import _leaf, solidModel
    mid = db.getValue(f'/regions/region[name="{rname}"]/material')
    path = f'/materials/material[@mid="{mid}"]'
    if solidModel(db, path) == 'constAnisoSolidThermo' or _leaf(db, path, 'solidTransport') == 'constAnisoSolid':
        return True
    raise ValueError(
        f"Solid region '{rname}': the anisotropic thermophysical transport model needs an anisotropic "
        "material (constAnisoSolidThermo, or constAnisoSolid transport with Kappa 'kx ky kz'); with an "
        "isotropic material the solid conductivity is zero. Choose an anisotropic material or the "
        "isotropic model.")
