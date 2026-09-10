#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.base.model import observer as model_observer

from foamflow.coredb import region_db, scalar_model_db, boundary_db, cell_zone_db, initialization_db, monitor_db
from foamflow.coredb import material_db
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.scalar_model_db import UserDefinedScalarsDB
from foamflow.coredb.specie_model_db import SpecieModelDB
from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB


def registerObservers():
    # Clear observer lists first to prevent duplicate registrations and ensure clean state across test isolation
    TurbulenceModelsDB._modelObservers.clear()
    SpecieModelDB._observers.clear()
    MaterialDB._observers.clear()
    RegionDB._materialObservers.clear()
    UserDefinedScalarsDB._observers.clear()

    TurbulenceModelsDB.registerModelObserver(material_db.TurbulenceModelObserver())

    SpecieModelDB.registerObserver(region_db.SpecieModelObserver())

    # MaterialDB.registerObserver(general_db.MaterialObserver())
    MaterialDB.registerObserver(boundary_db.MaterialObserver())
    MaterialDB.registerObserver(region_db.MaterialObserver())
    MaterialDB.registerObserver(cell_zone_db.MaterialObserver())
    MaterialDB.registerObserver(initialization_db.MaterialObserver())
    MaterialDB.registerObserver(monitor_db.MaterialObserver())
    MaterialDB.registerObserver(scalar_model_db.MaterialObserver())
    MaterialDB.registerObserver(model_observer.MaterialObserver())

    RegionDB.registerMaterialObserver(boundary_db.RegionMaterialObserver())
    RegionDB.registerMaterialObserver(cell_zone_db.RegionMaterialObserver())
    RegionDB.registerMaterialObserver(initialization_db.RegionMaterialObserver())
    RegionDB.registerMaterialObserver(model_observer.RegionMaterialObserver())

    # UserDefinedScalarsDB.registerObserver(general_db.ScalarObserver())
    UserDefinedScalarsDB.registerObserver(boundary_db.ScalarObserver())
    UserDefinedScalarsDB.registerObserver(cell_zone_db.ScalarObserver())
    UserDefinedScalarsDB.registerObserver(initialization_db.ScalarObserver())
