#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass
from enum import Enum

from PySide6.QtCore import QObject

import foamflow.coredb.libdb as xml
from foamflow.base.constants import FieldCategory
from foamflow.coredb import coredb
from foamflow.coredb.configurations import ConfigurationException
from foamflow.coredb.material_db import IMaterialObserver, MaterialDB


USER_DEFINED_SCALAR_XPATH = 'models/userDefinedScalars/scalar'


class ScalarSpecificationMethod(Enum):
    CONSTANT = 'constant'
    # TURBULENT_VISCOSITY = 'turbulentViscosity'
    LAMINAR_AND_TURBULENT_VISCOSITY = 'laminarAndTurbulentViscosity'
    # DF-22 (2026-12-07): v13's third diffusivity type, pure advection (scalarTransport.C:180-183)
    NONE = 'none'


def specificationMethodOf(text):
    """DF-22: the stored method, or None while it is not chosen yet (the template
    starts unchosen; scalarTransport.C:178 has no default for `diffusivity`)."""
    return ScalarSpecificationMethod(text) if text else None


@dataclass
class UserDefinedScalar:
    scalarID: int
    fieldName: str
    rname: str
    material: str
    specificationMethod: ScalarSpecificationMethod
    constantDiffusivity: str
    laminarViscosityCoefficient: str
    turbulentViscosityCoefficient: str
    # GG-333 / WB-115: scalarTransport settings group (defaults = today's output).
    schemesField: str = 'scalar'    # 'scalar' | 'field' (scalarTransport.C:176)
    nCorr: str = '0'                # scalarTransport.C:195-199, default 0


class IUserDefinedScalarObserver(QObject):
    def scalarAdded(self, db, scalarID):
        pass

    def scalarRemoving(self, db, scalarID):
        pass


def _rootElement():
    return coredb.CoreDB().getElement(UserDefinedScalarsDB.SCALAR_XPATH)


class UserDefinedScalarsDB:
    SCALAR_XPATH = 'models/userDefinedScalars'

    _observers = []

    @classmethod
    def registerObserver(cls, observer):
        cls._observers.append(observer)

    @classmethod
    def hasDefined(cls):
        return len(coredb.CoreDB().getUserDefinedScalars()) > 0

    @classmethod
    def getXPath(cls, scalarID):
        return f'{cls.SCALAR_XPATH}/scalar[@scalarID="{scalarID}"]'

    @classmethod
    def getFieldName(cls, scalarID):
        return coredb.CoreDB().getValue(f'{cls.SCALAR_XPATH}/scalar[@scalarID="{scalarID}"]/fieldName')

    @classmethod
    def getRegion(cls, scalarID):
        return coredb.CoreDB().getValue(f'{cls.SCALAR_XPATH}/scalar[@scalarID="{scalarID}"]/region')

    @classmethod
    def getUserDefinedScalar(cls, scalarID) -> UserDefinedScalar:
        db = coredb.CoreDB()
        xpath = cls.getXPath(scalarID)

        return UserDefinedScalar(
            scalarID=scalarID,
            fieldName=db.getValue(xpath + '/fieldName'),
            rname=db.getValue(xpath + '/region'),
            material=db.getValue(xpath + '/material'),
            specificationMethod=specificationMethodOf(db.getValue(xpath + '/diffusivity/specificationMethod')),
            constantDiffusivity=db.getValue(xpath + '/diffusivity/constant'),
            laminarViscosityCoefficient=db.getValue(
                xpath + '/diffusivity/laminarAndTurbulentViscosity/laminarViscosityCoefficient'),
            turbulentViscosityCoefficient=db.getValue(
                xpath + '/diffusivity/laminarAndTurbulentViscosity/turbulentViscosityCoefficient'),
            **cls._transport(db, xpath))

    @staticmethod
    def _transport(db, xpath):
        out = {}
        for leaf in ('schemesField', 'nCorr'):  # FA-RE-012: no tolerance
            try:
                if db.exists(f'{xpath}/transport/{leaf}'):
                    out[leaf] = str(db.getValue(f'{xpath}/transport/{leaf}') or '')
            except (LookupError, ValueError, TypeError):
                pass
        return out

    @classmethod
    def addUserDefinedScalar(cls, db, scalar):
        newID = db.availableID(USER_DEFINED_SCALAR_XPATH, 'scalarID')

        scalars = _rootElement()
        scalars.append(
            xml.createElement(
                f'<scalar scalarID="{newID}" xmlns="https://foamflow.org">'
                f'  <fieldName>{scalar.fieldName}</fieldName>'
                f'  <region>{scalar.rname}</region>'
                f'  <material>{scalar.material}</material>'
                '   <diffusivity>'
                f'      <specificationMethod>{scalar.specificationMethod.value}</specificationMethod>'
                f'      <constant>{scalar.constantDiffusivity}</constant>'
                '       <laminarAndTurbulentViscosity>'
                f'          <laminarViscosityCoefficient>{scalar.laminarViscosityCoefficient}</laminarViscosityCoefficient>'
                f'          <turbulentViscosityCoefficient>{scalar.turbulentViscosityCoefficient}</turbulentViscosityCoefficient>'
                '       </laminarAndTurbulentViscosity>'
                '  </diffusivity>'
                '   <transport>'
                f'      <schemesField>{scalar.schemesField}</schemesField>'
                f'      <nCorr>{scalar.nCorr}</nCorr>'
                '   </transport>'
                '</scalar>'))

        for observer in cls._observers:
            observer.scalarAdded(db, newID)

        db.increaseConfigCount()

    @classmethod
    def updateUserDefinedScalar(cls, db, scalar):
        """Edit path: every field the Add path writes, including the <transport> group
        (schemesField, nCorr; R6 CORE-a: Edit used to drop them)."""
        xpath = cls.getXPath(scalar.scalarID)
        db.setValue(xpath + '/region', scalar.rname)
        db.setValue(xpath + '/material', scalar.material)
        db.setValue(xpath + '/diffusivity/specificationMethod', scalar.specificationMethod.value)
        if scalar.specificationMethod == ScalarSpecificationMethod.CONSTANT:
            db.setValue(xpath + '/diffusivity/constant', scalar.constantDiffusivity)
        elif scalar.specificationMethod == ScalarSpecificationMethod.NONE:
            pass                                  # DF-22: none reads no coefficient; the stored ones stay
        else:
            db.setValue(xpath + '/diffusivity/laminarAndTurbulentViscosity/laminarViscosityCoefficient',
                        scalar.laminarViscosityCoefficient)
            db.setValue(xpath + '/diffusivity/laminarAndTurbulentViscosity/turbulentViscosityCoefficient',
                        scalar.turbulentViscosityCoefficient)
        for leaf in ('schemesField', 'nCorr'):  # FA-RE-012: no tolerance
            leafPath = f'{xpath}/transport/{leaf}'
            if db.exists(leafPath):
                db.setValue(leafPath, getattr(scalar, leaf))
            else:
                # a project saved before GG-333 has no <transport> group
                cls._ensureTransport(db, xpath, scalar)
                break

    @staticmethod
    def _ensureTransport(db, xpath, scalar):
        element = db.getElement(xpath)
        for old in xml.getElements(element, 'transport'):
            element.remove(old)
        element.append(xml.createElement(
            '<transport xmlns="https://foamflow.org">'
            f'<schemesField>{scalar.schemesField}</schemesField>'
            f'<nCorr>{scalar.nCorr}</nCorr>'
            '</transport>'))

    @classmethod
    def removeUserDefinedScalar(cls, db, scalarID):
        scalars = _rootElement()

        scalar = xml.getElement(scalars, f'scalar[@scalarID="{scalarID}"]')
        if scalar is None:
            raise LookupError

        for observer in cls._observers:
            observer.scalarRemoving(db, scalarID)

        scalars.remove(scalar)

        db.increaseConfigCount()

    @classmethod
    def clearUserDefinedScalars(cls, db):
        # A2-01: a write, so in a transaction of its own (nested when the
        # caller holds one); polymesh_loader._clearForNewMesh calls it bare.
        with db:
            removed = False

            scalars = _rootElement()
            for scalar in xml.getElements(scalars, 'scalar'):
                if xml.getAttribute(scalar, 'scalarID') != '0':
                    scalars.remove(scalar)
                    removed = True

            if removed:
                db.increaseConfigCount()

    @classmethod
    def isReferenced(cls, scalarID):
        return (int(scalarID)
                and coredb.CoreDB().exists(
                    f'monitors/*/*[fieldCategory="{FieldCategory.USER_SCALAR.value}"][fieldCodeName="{scalarID}"]'))


class MaterialObserver(IMaterialObserver):
    def materialRemoving(self, db, mid: str):
        scalars = [xml.getText(e, 'fieldName') for e in db.getElements(f'{USER_DEFINED_SCALAR_XPATH}[material="{mid}"]')]
        if scalars:
            raise ConfigurationException(
                self.tr('{} is referenced by user-defined scalars {}').format(
                    MaterialDB.getName(mid), ' '.join(scalars)))
