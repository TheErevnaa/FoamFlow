#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass

from foamflow.app import app
from foamflow.base.boundary.boundary import PatchInteraction
from foamflow.base.boundary.boundary_data import BoundaryData
from foamflow.base.boundary.wall import WallHeatTransfer, _withSmoluchowski
from foamflow.base.model.DPM_model import DPMModelManager
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
from foamflow.coredb.coredb import CoreDB
from foamflow.coredb.coredb_writer import CoreDBWriter
from foamflow.coredb.libdb import ValueException, dbErrorToMessage, nsmap
from foamflow.services.region.region_service import RegionService


@dataclass
class BoundaryTypeAndCouplePatch:
    bcid: str
    bctype: BoundaryType = None
    coupledBoundary: str = None

    def applyToDB(self, db):
        xpath = BoundaryDB.getXPath(self.bcid)

        if self.bctype is not None:
            db.setValue(xpath + '/physicalType', self.bctype.value)

        if self.coupledBoundary is not None:
            db.setValue(xpath + '/coupledBoundary', self.coupledBoundary)


class BoundaryService:
    @classmethod
    def updateBoundaryCondition(cls, bcid, condition, writer: CoreDBWriter = None):
        boundary = cls.getBoundary(bcid).boundary

        couplingAffected = None
        if BoundaryDB.needsCoupledBoundary(boundary.bctype):
            couplingAffected = cls.makePatchToUpdateCouple(boundary, cls.getBoundary(condition.coupledBoundary).boundary)

        try:
            with CoreDB() as db:
                condition.applyToDB(db, bcid)

                if writer is not None:
                    writer.updateInDB(db)

                if couplingAffected is not None:
                    for a in couplingAffected:
                        cls.updateTypeAndCoupleWithPatch(db, a)

                db.increaseConfigCount()
        except ValueException as e:
            raise ValueError(dbErrorToMessage(e)) from e
        finally:
            if couplingAffected is None:
                RegionService.reloadBoundary(bcid)
            else:
                for a in couplingAffected:
                    RegionService.reloadBoundary(a.bcid)

    @staticmethod
    def updateTypeAndCoupleWithPatch(db, patch: BoundaryTypeAndCouplePatch):
        patch.applyToDB(db)
        if patch.bctype is not None:
            interactionType = DPMModelManager.getDefaultPatchInteractionType(patch.bctype)
            db.setValue(BoundaryDB.getXPath(patch.bcid) + '/patchInteraction/type', interactionType.value)

    @staticmethod
    def makePatchToUpdateCouple(boundary: BoundaryData, partner: BoundaryData):
        if boundary.coupledBoundary == partner.bcid:
            return None

        affected = [BoundaryTypeAndCouplePatch(bcid=boundary.bcid,
                                               coupledBoundary=partner.bcid),
                    BoundaryTypeAndCouplePatch(bcid=partner.bcid,
                                               coupledBoundary=boundary.bcid,
                                               bctype=boundary.bctype if boundary.bctype != partner.bctype else None)]

        if boundary.coupledBoundary != '0':
            affected.append(BoundaryTypeAndCouplePatch(bcid=boundary.coupledBoundary,
                                                       coupledBoundary='0'))
        if partner.coupledBoundary != '0':
            affected.append(BoundaryTypeAndCouplePatch(bcid=partner.coupledBoundary,
                                                       coupledBoundary='0'))

        return affected

    @staticmethod
    def patchInteraction(bcid: str):
        return PatchInteraction.fromElement(CoreDB().getElement(BoundaryDB.getXPath(bcid) + '/patchInteraction'))

    @staticmethod
    def updatePatchInteractionInDB(db, bcid, patchInteraction):
        db.replaceElement(BoundaryDB.getXPath(bcid) + '/patchInteraction', patchInteraction.toElement())
        db.increaseConfigCount()

    @staticmethod
    def updateWallHeatTransferInDB(db, bcid, new: WallHeatTransfer):
        boundary = RegionService.getBoundary(bcid).boundary
        boundary.wall.heatTransfer.update(new)

        try:
            wall = db.getElement(BoundaryDB.getXPath(bcid) + '/wall')
            current = wall.find('heatTransfer', namespaces=nsmap)
            # R2-fix2 I (WB-308): the wall dialog writes the Rarefied Gas
            # group's smoluchowskiJump block just before this call; the cached
            # heatTransfer predates it, so carry the block from the document.
            _withSmoluchowski(boundary.wall.heatTransfer, current)
            wall.replace(current, boundary.wall.heatTransfer.toElement())

            db.increaseConfigCount()
        except ValueException as e:
            raise ValueError(e)

    @staticmethod
    def getBoundary(bcid):
        return RegionService.getBoundary(bcid)

    @staticmethod
    def getBoundaries():
        return RegionService.getBoundaries()

    @staticmethod
    def getBoundariesIn(rname):
        return RegionService.getBoundariesIn(rname)

    @staticmethod
    def getZoneAverageDirectionForFan(bcid, bcidOfCouple):
        boundary = RegionService.getBoundary(bcid)
        couple = RegionService.getBoundary(bcidOfCouple)

        master = boundary if boundary.startFace < couple.startFace else couple
        if master.zoneAverageDirection is None and not app.meshModelLoaded():
            # The direction is measured on the display mesh; with none loaded (its load
            # was cancelled or failed) that was a bare AttributeError. Say what is missing.
            raise RuntimeError(
                f'Fan boundary "{master.name}": its zone-average direction is measured on the '
                f'mesh, and no mesh is loaded. Open or load a mesh first.')
        if master.zoneAverageDirection is None:
            master.zoneAverageDirection = app.meshModel().actorInfo(int(master.bcid)).getZoneAverageDirection()

        return master.zoneAverageDirection
