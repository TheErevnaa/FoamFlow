#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.base.model.DPM_model import DPMModelManager
from foamflow.base.model.model import DPMParticleType
from foamflow.coredb.configurations import ConfigurationException
from foamflow.coredb.material_db import MaterialDB, IMaterialObserver
from foamflow.coredb.region_db import IRegionMaterialObserver, RegionDB


class  MaterialObserver(IMaterialObserver):
    def materialRemoving(self, db, mid: str):
        if DPMModelManager.inertParticle() == mid:
            if DPMModelManager.particleType() == DPMParticleType.INERT:
                raise ConfigurationException(
                    self.tr('Material {} is the inert particle of DPM Model, '
                            'so it cannot be changed to a different material.').format(MaterialDB.getName(mid)))

            DPMModelManager.removeInertParticle(db)

    def specieRemoving(self, db, mid: str, primarySpecie: str):
        if mid in DPMModelManager.dropletCompositionMaterials():
            if DPMModelManager.particleType() == DPMParticleType.DROPLET:
                raise ConfigurationException(
                    self.tr('Material {} is included in the droplet composition of DPM Model, '
                            'so it cannot be changed to a different material.').format(MaterialDB.getName(mid)))

            DPMModelManager.clearDropletComposition(db)


class RegionMaterialObserver(IRegionMaterialObserver):
    def materialsUpdating(self, db, rname, primary, secondaries, species):
        oldMaterial = RegionDB.getMaterial(rname)
        # FF-0008: nothing is changing (a phase is added or removed).
        if oldMaterial == primary:
            return
        # FF-0008: membership first, as specieRemoving does.
        composition = DPMModelManager.dropletCompositionMaterials()
        if oldMaterial in composition:
            if DPMModelManager.particleType() == DPMParticleType.DROPLET:
                raise ConfigurationException(
                    self.tr('Material {} is included in the droplet composition of DPM Model, '
                            'so it cannot be changed to a different material.').format(MaterialDB.getName(oldMaterial)))
        # FF-0008 remainder: the composition is case-wide (region-blind).
        DPMModelManager.clearDropletComposition(db)
