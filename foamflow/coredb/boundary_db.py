#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import Enum
import warnings

from PySide6.QtCore import QCoreApplication

import foamflow.coredb.libdb as xml
from foamflow.coredb import coredb
from foamflow.coredb.material_db import IMaterialObserver
from foamflow.coredb.region_db import IRegionMaterialObserver, RegionDB, REGION_XPATH
from foamflow.coredb.scalar_model_db import IUserDefinedScalarObserver
from foamflow.view.widgets.multi_selector_dialog import SelectorItem


BOUNDARY_CONDITION_XPATH = REGION_XPATH + '/boundaryConditions/boundaryCondition'


class BoundaryType(Enum):
    # Inlet
    VELOCITY_INLET	    = 'velocityInlet'
    FLOW_RATE_INLET	    = 'flowRateInlet'
    PRESSURE_INLET	    = 'pressureInlet'
    INTAKE_FAN          = 'intakeFan'
    ABL_INLET	        = 'ablInlet'
    OPEN_CHANNEL_INLET  = 'openChannelInlet'
    FREE_STREAM	        = 'freeStream'
    FAR_FIELD_RIEMANN	= 'farFieldRiemann'
    SUBSONIC_INLET	    = 'subsonicInlet'
    SUPERSONIC_INFLOW	= 'supersonicInflow'
    SUPERSONIC_FREESTREAM = 'supersonicFreestream'
    # Mass-flow supply plenum chamber (acoustic, e.g. helmholtzResonance): p uses
    # plenumPressure (a lumped 0-D chamber model), U uses pressureInletVelocity.
    PLENUM              = 'plenum'
    # Wave boundary (OpenFOAM waves library, e.g. waveSubSurface): U uses
    # waveVelocity; the wave train is defined in constant/waveProperties.
    WAVE                = 'wave'
    # Outlet
    VELOCITY_OUTLET     = 'velocityOutlet'
    FLOW_RATE_OUTLET    = 'flowRateOutlet'
    PRESSURE_OUTLET	    = 'pressureOutlet'
    EXHAUST_FAN         = 'exhaustFan'
    OPEN_CHANNEL_OUTLET = 'openChannelOutlet'
    OUTFLOW	            = 'outflow'
    SUBSONIC_OUTFLOW	= 'subsonicOutflow'
    SUPERSONIC_OUTFLOW	= 'supersonicOutflow'
    # Wall
    WALL	            = 'wall'
    THERMO_COUPLED_WALL	= 'thermoCoupledWall'
    POROUS_JUMP	        = 'porousJump'
    FAN	                = 'fan'
    # Internal
    SYMMETRY	        = 'symmetry'
    INTERFACE	        = 'interface'
    EMPTY	            = 'empty'
    CYCLIC	            = 'cyclic'
    CYCLIC_ACMI         = 'cyclicACMI'
    NON_CONFORMAL_CYCLIC = 'nonConformalCyclic'
    NON_CONFORMAL_ERROR = 'nonConformalError'
    WEDGE	            = 'wedge'


class GeometricalType(Enum):
    PATCH       = 'patch'
    WALL        = 'wall'
    MAPPED_WALL = 'mappedWall'
    CYCLIC      = 'cyclic'
    CYCLIC_AMI  = 'cyclicAMI'
    CYCLIC_ACMI  = 'cyclicACMI'
    NON_CONFORMAL_CYCLIC = 'nonConformalCyclic'
    NON_CONFORMAL_ERROR = 'nonConformalError'
    SYMMETRY    = 'symmetry'
    EMPTY       = 'empty'
    WEDGE       = 'wedge'
    # Zero-face placeholder patch (e.g. aachenBomb 'internalFaces'). Fields must
    # carry the 'internal' constraint patchField for it; any physical BC fatals.
    INTERNAL    = 'internal'


TYPE_MAP = {
    BoundaryType.VELOCITY_INLET       : GeometricalType.PATCH,
    BoundaryType.FLOW_RATE_INLET      : GeometricalType.PATCH,
    BoundaryType.PRESSURE_INLET       : GeometricalType.PATCH,
    BoundaryType.INTAKE_FAN           : GeometricalType.PATCH,
    BoundaryType.ABL_INLET            : GeometricalType.PATCH,
    BoundaryType.OPEN_CHANNEL_INLET   : GeometricalType.PATCH,
    BoundaryType.FREE_STREAM          : GeometricalType.PATCH,
    BoundaryType.FAR_FIELD_RIEMANN    : GeometricalType.PATCH,
    BoundaryType.SUBSONIC_INLET       : GeometricalType.PATCH,
    BoundaryType.PLENUM               : GeometricalType.PATCH,
    BoundaryType.WAVE                 : GeometricalType.PATCH,
    BoundaryType.SUPERSONIC_INFLOW    : GeometricalType.PATCH,
    BoundaryType.SUPERSONIC_FREESTREAM: GeometricalType.PATCH,
    BoundaryType.VELOCITY_OUTLET      : GeometricalType.PATCH,
    BoundaryType.FLOW_RATE_OUTLET     : GeometricalType.PATCH,
    BoundaryType.PRESSURE_OUTLET      : GeometricalType.PATCH,
    BoundaryType.EXHAUST_FAN          : GeometricalType.PATCH,
    BoundaryType.OPEN_CHANNEL_OUTLET  : GeometricalType.PATCH,
    BoundaryType.OUTFLOW              : GeometricalType.PATCH,
    BoundaryType.SUBSONIC_OUTFLOW     : GeometricalType.PATCH,
    BoundaryType.SUPERSONIC_OUTFLOW   : GeometricalType.PATCH,
    BoundaryType.WALL                 : GeometricalType.WALL,
    BoundaryType.THERMO_COUPLED_WALL  : GeometricalType.MAPPED_WALL,
    BoundaryType.POROUS_JUMP          : GeometricalType.CYCLIC,
    BoundaryType.FAN                  : GeometricalType.CYCLIC,
    BoundaryType.SYMMETRY             : GeometricalType.SYMMETRY,
    BoundaryType.INTERFACE            : GeometricalType.CYCLIC_AMI,
    BoundaryType.EMPTY                : GeometricalType.EMPTY,
    BoundaryType.CYCLIC               : GeometricalType.CYCLIC,
    BoundaryType.CYCLIC_ACMI          : GeometricalType.CYCLIC_ACMI,
    BoundaryType.NON_CONFORMAL_CYCLIC : GeometricalType.NON_CONFORMAL_CYCLIC,
    BoundaryType.NON_CONFORMAL_ERROR  : GeometricalType.NON_CONFORMAL_ERROR,
    BoundaryType.WEDGE                : GeometricalType.WEDGE,
}


# WS-A1a: physical boundary types removed for OpenFOAM v13 because they expand to
# NextFOAM-only patch fields (farfieldRiemann / subsonicInlet / subsonicOutflow)
# that do not exist in Foundation v13 — the solver fatals with "Unknown
# patchField type" at read time. They are no longer offered in the picker, but a
# hand-edited or imported project could still carry one, so the case generator
# guards against them (see CaseGenerator._validate) rather than silently emitting
# an invalid patch field.
#
# NOTE: Supersonic Inflow/Outflow are intentionally NOT here — they expand to
# valid stock fixedValue/zeroGradient (decision A5), so they remain generatable
# even though they were trimmed from the picker.
UNSUPPORTED_V13_BOUNDARY_TYPES = frozenset({
    BoundaryType.FAR_FIELD_RIEMANN,
    BoundaryType.SUBSONIC_INLET,
    BoundaryType.SUBSONIC_OUTFLOW,
})


class WallMotion(Enum):
    STATIONARY_WALL = 'stationaryWall'
    MOVING_WALL = 'movingWall'


class MovingWallMotion(Enum):
    TRANSLATIONAL_MOTION = 'translationalMotion'
    ROTATIONAL_MOTION = 'rotationalMotion'
    MESH_MOTION = 'meshMotion'
    # Wall stationary in a rotating MRF cellZone's frame (rotates in the absolute
    # frame with the zone). Emits the OpenFOAM `MRFnoSlip` patch field.
    MRF_NO_SLIP = 'mrfNoSlip'
    # Free-surface floating object oscillating with a prescribed normal velocity
    # (sine, linearly ramped in): emits fixedNormalInletOutletVelocity.
    PRESCRIBED_NORMAL_VELOCITY = 'prescribedNormalVelocity'


class ShearCondition(Enum):
    NO_SLIP = 'noSlip'
    SLIP = 'slip'
    MAXWELL_SLIP = 'maxwellSlip'


class WallHeatTransferMode(Enum):
    ADIABATIC = 'adiabatic'
    CONSTANT_TEMPERATURE = 'constantTemperature'
    TEMPERATURE_DISTRIBUTION = 'temperatureDistribution'
    CONSTANT_HEAT_FLUX = 'constantHeatFlux'
    CONVECTION = 'convection'
    SMOLUCHOWSKI_JUMP = 'smoluchowskiJump'
    EXTERNAL_COUPLED = 'externalCoupled'


class InterfaceMode(Enum):
    INTERNAL_INTERFACE = 'internalInterface'
    ROTATIONAL_PERIODIC = 'rotationalPeriodic'
    TRANSLATIONAL_PERIODIC = 'translationalPeriodic'
    REGION_INTERFACE = 'regionInterface'


class StructuralConstraint(Enum):
    CLAMPED = 'clamped'         # fixedValue (0 0 0) — no displacement
    TRACTION = 'traction'       # tractionDisplacement — applied load
    FREE = 'free'               # zeroGradient — unconstrained
    SYMMETRY = 'symmetry'       # symmetry plane



class SpalartAllmarasSpecification(Enum):
    MODIFIED_TURBULENT_VISCOSITY = 'modifiedTurbulentViscosity'
    TURBULENT_VISCOSITY_RATIO = 'turbulentViscosityRatio'


class ContactAngleModel(Enum):
    DISABLE = 'none'
    CONSTANT = 'constantContactAngle'
    DYNAMIC = 'dynamicContactAngle'


class ContactAngleLimit(Enum):
    NONE = 'none'
    GRADIENT = 'gradient'
    ZERO_GRADIENT = 'zeroGradient'
    ALPHA = 'alpha'


class FlowDirectionSpecificationMethod(Enum):
    DIRECT = 'direct'
    SURFACE_NORMAL = 'surfaceNormal'


class BoundaryDB:
    BOUNDARY_CONDITIONS_XPATH = '/regions/region/boundaryConditions'
    ABL_INLET_CONDITIONS_XPATH = '/general/atmosphericBoundaryLayer'

    _coupledBoundaryType = {
        BoundaryType.THERMO_COUPLED_WALL,
        BoundaryType.POROUS_JUMP,
        BoundaryType.FAN,
        BoundaryType.INTERFACE,
        BoundaryType.CYCLIC,
        BoundaryType.CYCLIC_ACMI,
        BoundaryType.NON_CONFORMAL_CYCLIC,
    }

    @classmethod
    def getXPath(cls, bcid):
        return f'{BOUNDARY_CONDITION_XPATH}[@bcid="{bcid}"]'

    @classmethod
    def getXPathByName(cls, rname, bcname):
        return f'{REGION_XPATH}[name="{rname}"]/boundaryConditions/boundaryCondition[name="{bcname}"]'

    @classmethod
    def getBoundaryName(cls, bcid):
        return coredb.CoreDB().getValue(cls.getXPath(bcid) + '/name')

    @classmethod
    def getBoundaryRegion(cls, bcid):
        return coredb.CoreDB().getValue(cls.getXPath(bcid) + '/../../name')

    @classmethod
    def getBoundaryText(cls, bcid):
        rname = cls.getBoundaryRegion(bcid)
        r = '' if rname == '' else rname + ':'
        return f'{r}{cls.getBoundaryName(bcid)}' if bcid else ''

    @classmethod
    def getGeometryType(cls, bctype: BoundaryType)->GeometricalType:
        return TYPE_MAP.get(bctype, GeometricalType.WALL)

    @classmethod
    def getBoundaryType(cls, bcid)->BoundaryType:
        return BoundaryType(coredb.CoreDB().getValue(cls.getXPath(bcid) + '/physicalType'))

    @classmethod
    def getBoundaryTypeByName(cls, rname, bcname):
        return coredb.CoreDB().getValue(
            f'/regions/region[name="{rname}"]/boundaryConditions/boundaryCondition[name="{bcname}"]/physicalType')

    @classmethod
    def needsCoupledBoundary(cls, bctype: BoundaryType):
        return bctype in cls._coupledBoundaryType

    @classmethod
    def getCoupledBoundary(cls, bcid: str):
        return coredb.CoreDB().getValue(cls.getXPath(bcid) + '/coupledBoundary')

    @classmethod
    def cyclingBoundaries(cls, rname: str)->list[tuple[str, str]]:
        boundaries: dict[str, tuple[str, str]] = {}
        db = coredb.CoreDB()
        for bcid, bcname, ptype in db.getBoundaryConditions(rname):
            if str(bcid) in boundaries:
                continue

            if BoundaryType(ptype) in [BoundaryType.POROUS_JUMP, BoundaryType.FAN, BoundaryType.INTERFACE, BoundaryType.CYCLIC, BoundaryType.CYCLIC_ACMI, BoundaryType.NON_CONFORMAL_CYCLIC]:
                cpid = cls.getCoupledBoundary(str(bcid))
                if cpid == '0':
                    continue

                cpname = cls.getBoundaryName(cpid)
                boundaries[cpid] = (bcname, cpname)

        return list(boundaries.values())

    @classmethod
    def dbBoundaryTypeToText(cls, bctype:BoundaryType):
        return {
            # Inlet
            BoundaryType.VELOCITY_INLET:     QCoreApplication.translate('BoundaryDB', 'Velocity Inlet'),
            BoundaryType.FLOW_RATE_INLET:    QCoreApplication.translate('BoundaryDB', 'Flow Rate Inlet'),
            BoundaryType.PRESSURE_INLET:     QCoreApplication.translate('BoundaryDB', 'Pressure Inlet'),
            BoundaryType.INTAKE_FAN:         QCoreApplication.translate('BoundaryDB', 'Intake Fan'),
            BoundaryType.ABL_INLET:          QCoreApplication.translate('BoundaryDB', 'ABL Inlet'),
            BoundaryType.OPEN_CHANNEL_INLET: QCoreApplication.translate('BoundaryDB', 'Open Channel Inlet'),
            BoundaryType.PLENUM:             QCoreApplication.translate('BoundaryDB', 'Plenum Chamber'),
            BoundaryType.WAVE:               QCoreApplication.translate('BoundaryDB', 'Wave'),
            BoundaryType.FREE_STREAM:        QCoreApplication.translate('BoundaryDB', 'Free Stream'),
            BoundaryType.FAR_FIELD_RIEMANN:  QCoreApplication.translate('BoundaryDB', 'Far-Field Riemann'),
            BoundaryType.SUBSONIC_INLET:     QCoreApplication.translate('BoundaryDB', 'Subsonic Inlet'),
            BoundaryType.SUPERSONIC_INFLOW:  QCoreApplication.translate('BoundaryDB', 'Supersonic Inflow'),
            BoundaryType.SUPERSONIC_FREESTREAM: QCoreApplication.translate('BoundaryDB', 'Supersonic Freestream'),
            # Outlet
            BoundaryType.VELOCITY_OUTLET:     QCoreApplication.translate('BoundaryDB', 'Velocity Outlet'),
            BoundaryType.FLOW_RATE_OUTLET:    QCoreApplication.translate('BoundaryDB', 'Flow Rate Outlet'),
            BoundaryType.PRESSURE_OUTLET:     QCoreApplication.translate('BoundaryDB', 'Pressure Outlet'),
            BoundaryType.EXHAUST_FAN:         QCoreApplication.translate('BoundaryDB', 'Exhaust Fan'),
            BoundaryType.OPEN_CHANNEL_OUTLET: QCoreApplication.translate('BoundaryDB', 'Open Channel Outlet'),
            BoundaryType.OUTFLOW:             QCoreApplication.translate('BoundaryDB', 'Outflow'),
            BoundaryType.SUBSONIC_OUTFLOW:    QCoreApplication.translate('BoundaryDB', 'Subsonic Outflow'),
            BoundaryType.SUPERSONIC_OUTFLOW:  QCoreApplication.translate('BoundaryDB', 'Supersonic Outflow'),
            # Wall
            BoundaryType.WALL:                QCoreApplication.translate('BoundaryDB', 'Wall'),
            BoundaryType.THERMO_COUPLED_WALL: QCoreApplication.translate('BoundaryDB', 'Thermo-Coupled Wall'),
            BoundaryType.POROUS_JUMP:         QCoreApplication.translate('BoundaryDB', 'Porous Jump'),
            BoundaryType.FAN:                 QCoreApplication.translate('BoundaryDB', 'FAN'),
            # Internal
            BoundaryType.SYMMETRY:  QCoreApplication.translate('BoundaryDB', 'Symmetry'),
            BoundaryType.INTERFACE: QCoreApplication.translate('BoundaryDB', 'Interface'),
            BoundaryType.EMPTY:     QCoreApplication.translate('BoundaryDB', 'Empty'),
            BoundaryType.CYCLIC:      QCoreApplication.translate('BoundaryDB', 'Cyclic'),
            BoundaryType.CYCLIC_ACMI: QCoreApplication.translate('BoundaryDB', 'CyclicACMI'),
            BoundaryType.NON_CONFORMAL_CYCLIC: QCoreApplication.translate('BoundaryDB', 'Non-Conformal Cyclic'),
            BoundaryType.NON_CONFORMAL_ERROR: QCoreApplication.translate('BoundaryDB', 'Non-Conformal Error'),
            BoundaryType.WEDGE:       QCoreApplication.translate('BoundaryDB', 'Wedge'),
        }.get(bctype, 'Unknown Type')

    # ─────────────────────────────────────────────────────────────────────
    # Typed setters for boundary condition mutations.
    # These replace raw db.setValue() calls in view dialog files.
    # All accept an optional db= parameter; omitting it emits a
    # DeprecationWarning to support incremental migration.
    # ─────────────────────────────────────────────────────────────────────

    @classmethod
    def _get_db(cls, db, method_name):
        """Return db instance, issuing deprecation warning if db is None."""
        if db is None:
            warnings.warn(
                f"BoundaryDB.{method_name}() called without explicit db= is deprecated",
                DeprecationWarning, stacklevel=3
            )
            return coredb.CoreDB()
        return db

    # ── Velocity ──

    @classmethod
    def setWallMotionType(cls, bcid, motion_type, db=None):
        """Set wall motion type (stationaryWall / movingWall)."""
        db = cls._get_db(db, 'setWallMotionType')
        xpath = cls.getXPath(bcid) + '/velocity/wallMotion/type'
        db.setValue(xpath, motion_type if isinstance(motion_type, str) else motion_type.value)

    @classmethod
    def setAtmosphericWall(cls, bcid, enabled, db=None):
        """Set whether this wall uses atmospheric wall treatment."""
        db = cls._get_db(db, 'setAtmosphericWall')
        xpath = cls.getXPath(bcid) + '/velocity/wallMotion/stationaryWall/atmosphericWall'
        db.setValue(xpath, 'true' if enabled else 'false')

    @classmethod
    def setMovingWallMotion(cls, bcid, motion, db=None):
        """Set moving wall motion type (translational/rotational/meshMotion)."""
        db = cls._get_db(db, 'setMovingWallMotion')
        xpath = cls.getXPath(bcid) + '/velocity/wallMotion/movingWall/motion'
        db.setValue(xpath, motion if isinstance(motion, str) else motion.value)

    @classmethod
    def setTranslationalWallVelocity(cls, bcid, x, y, z, db=None):
        """Set translational moving wall velocity vector."""
        db = cls._get_db(db, 'setTranslationalWallVelocity')
        base = cls.getXPath(bcid) + '/velocity/translationalMovingWall/velocity'
        db.setValue(f'{base}/x', str(x))
        db.setValue(f'{base}/y', str(y))
        db.setValue(f'{base}/z', str(z))

    @classmethod
    def setRotationalWallSpeed(cls, bcid, speed, db=None):
        """Set rotational moving wall speed."""
        db = cls._get_db(db, 'setRotationalWallSpeed')
        xpath = cls.getXPath(bcid) + '/velocity/rotationalMovingWall/speed'
        db.setValue(xpath, str(speed))

    @classmethod
    def setRotationAxisOrigin(cls, bcid, x, y, z, db=None):
        """Set rotation axis origin point."""
        db = cls._get_db(db, 'setRotationAxisOrigin')
        base = cls.getXPath(bcid) + '/velocity/rotationalMovingWall/rotationAxisOrigin'
        db.setValue(f'{base}/x', str(x))
        db.setValue(f'{base}/y', str(y))
        db.setValue(f'{base}/z', str(z))

    @classmethod
    def setRotationAxisDirection(cls, bcid, x, y, z, db=None):
        """Set rotation axis direction vector."""
        db = cls._get_db(db, 'setRotationAxisDirection')
        base = cls.getXPath(bcid) + '/velocity/rotationalMovingWall/rotationAxisDirection'
        db.setValue(f'{base}/x', str(x))
        db.setValue(f'{base}/y', str(y))
        db.setValue(f'{base}/z', str(z))

    # ── Shear ──

    @classmethod
    def setShearCondition(cls, bcid, condition, db=None):
        """Set wall shear condition (noSlip / slip)."""
        db = cls._get_db(db, 'setShearCondition')
        xpath = cls.getXPath(bcid) + '/velocity/shearCondition'
        db.setValue(xpath, condition if isinstance(condition, str) else condition.value)

    @classmethod
    def setWallRoughness(cls, bcid, height, constant, db=None):
        """Set wall roughness parameters."""
        db = cls._get_db(db, 'setWallRoughness')
        base = cls.getXPath(bcid) + '/velocity/wallRoughness'
        db.setValue(f'{base}/height', str(height))
        db.setValue(f'{base}/constant', str(constant))

    # ── Contact Angles ──

    @classmethod
    def setContactAngleModel(cls, bcid, model, db=None):
        """Set wall adhesion contact angle model."""
        db = cls._get_db(db, 'setContactAngleModel')
        xpath = cls.getXPath(bcid) + '/wallAdhesions/model'
        db.setValue(xpath, model if isinstance(model, str) else model.value)

    @classmethod
    def setContactAngleLimit(cls, bcid, limit, db=None):
        """Set contact angle limit type."""
        db = cls._get_db(db, 'setContactAngleLimit')
        xpath = cls.getXPath(bcid) + '/wallAdhesions/limit'
        db.setValue(xpath, limit if isinstance(limit, str) else limit.value)

    # ── Radiation ──

    @classmethod
    def setWallEmissivity(cls, bcid, emissivity, db=None):
        """Set wall emissivity for radiation."""
        db = cls._get_db(db, 'setWallEmissivity')
        xpath = cls.getXPath(bcid) + '/radiation/wallEmissivity'
        db.setValue(xpath, str(emissivity))

    # ── Turbulence ──

    @classmethod
    def setWallFunction(cls, bcid, wall_function, db=None):
        """Set turbulence wall function type."""
        db = cls._get_db(db, 'setWallFunction')
        xpath = cls.getXPath(bcid) + '/turbulence/wallFunction'
        db.setValue(xpath, str(wall_function))

    @classmethod
    def setTurbulenceCoefficients(cls, bcid, *, cmu=None, kappa=None,
                                   e=None, roughness_factor=None, db=None):
        """Set turbulence wall function coefficients."""
        db = cls._get_db(db, 'setTurbulenceCoefficients')
        base = cls.getXPath(bcid) + '/turbulence'
        if cmu is not None:
            db.setValue(f'{base}/Cmu', str(cmu))
        if kappa is not None:
            db.setValue(f'{base}/kappa', str(kappa))
        if e is not None:
            db.setValue(f'{base}/E', str(e))
        if roughness_factor is not None:
            db.setValue(f'{base}/roughnessFactor', str(roughness_factor))

    # ── Interface ──

    @classmethod
    def setInterfaceMode(cls, bcid, mode, db=None):
        """Set interface mode (internalInterface/rotational/translational/region)."""
        db = cls._get_db(db, 'setInterfaceMode')
        xpath = cls.getXPath(bcid) + '/interface/mode'
        db.setValue(xpath, mode if isinstance(mode, str) else mode.value)

    @classmethod
    def getBoundarySelectorItems(cls, types=None) -> list[SelectorItem]:
        db = coredb.CoreDB()

        items = []
        for rname in db.getRegions():
            r = '' if rname == '' else rname + ':'
            for bcid, bcname, ptype in db.getBoundaryConditions(rname):
                if types is None or BoundaryType(ptype) in types:
                    items.append(SelectorItem(f'{r}{bcname}', bcname, str(bcid)))

        return items

    @classmethod
    def getBoundarySelectorItemsForCoupling(cls, coupleBcid, inRegion=True):
        db = coredb.CoreDB()

        items = []
        regions = [cls.getBoundaryRegion(coupleBcid)] if inRegion else db.getRegions()
        for rname in regions:
            r = '' if rname == '' or inRegion else rname + ':'
            for id_, bcname, ptype in db.getBoundaryConditions(rname):
                bcid = str(id_)
                if bcid != coupleBcid:
                    items.append(SelectorItem(f'{r}{bcname}', bcname, bcid))

        return items

    @classmethod
    def getBoundaryConditionsByType(cls, physicalType: BoundaryType, rname=None) -> list[tuple[int, str]]:
        """Returns list of boundary conditions in the region

        Returns list of boundary conditions for the type

        Args:
            physicalType: physical type
            rname: region name, None or '' for all regions

        Returns:
            List of boundary conditions in tuple, '(bcid, name)'
        """
        regionXPath = RegionDB.getXPath(rname) if rname else REGION_XPATH

        return [
            # (int(e.attrib['bcid']), e.find('name', namespaces=nsmap).text)
            (int(e.attrib['bcid']), xml.getText(e, 'name'))
            for e
            in coredb.CoreDB().getElements(
                f'{regionXPath}/boundaryConditions/boundaryCondition[physicalType="{physicalType.value}"]')]


def getBoundaryElements(rname):
    return coredb.CoreDB().getElements(f'{RegionDB.getXPath(rname)}/boundaryConditions/boundaryCondition')


class MaterialObserver(IMaterialObserver):
    def materialRemoving(self, db, mid: str):
        for wallAdhesion in db.getElements(
                f'{BOUNDARY_CONDITION_XPATH}/wall/wallAdhesions/wallAdhesion[mid="{mid}"]'):
            wallAdhesion.getparent().remove(wallAdhesion)

        for volumeFraction in db.getElements(
                f'{BOUNDARY_CONDITION_XPATH}/volumeFractions/volumeFraction[material="{mid}"]'):
            volumeFraction.getparent().remove(volumeFraction)

    def specieAdded(self, db, mid: str, mixtureID: str):
        for mixture in db.getElements(f'{BOUNDARY_CONDITION_XPATH}/species/mixture[mid="{mixtureID}"]'):
            mixture.append(xml.createElement('<specie xmlns="https://foamflow.org">'
                                             f' <mid>{mid}</mid><value>0</value>'
                                             '</specie>'))

    def specieRemoving(self, db, mid: str, primarySpecie):
        for boundaryCondition in db.getElements(BOUNDARY_CONDITION_XPATH):
            for specie in xml.getElements(boundaryCondition, f'species/mixture/specie[mid="{mid}"]'):
                self._removeSpecieInComposition(primarySpecie, specie)


class RegionMaterialObserver(IRegionMaterialObserver):
    def materialsUpdating(self, db, rname: str, primary: str, secondaries: list[str], species):
        def addWallAdhesion(parent, mid1, mid2):
            if xml.getElement(parent, f'wallAdhesion[mid="{mid1}"][mid="{mid2}"]') is None:
                parent.append(xml.createElement('<wallAdhesion xmlns="https://foamflow.org"> '
                                                f'  <mid>{mid1}</mid>'
                                                f'  <mid>{mid2}</mid>'
                                                '   <contactAngle>90</contactAngle>'
                                                '   <advancingContactAngle>90</advancingContactAngle>'
                                                '   <recedingContactAngle>90</recedingContactAngle>'
                                                '   <characteristicVelocityScale>0.001</characteristicVelocityScale>'
                                                '</wallAdhesion>'))

        speicesXML = f'''<mixture xmlns="https://foamflow.org">
                            <mid>{primary}</mid>{self._specieRatiosXML(species)}
                         </mixture>'''

        for boundaryCondtion in getBoundaryElements(rname):
            wallAdhesions = xml.getElement(boundaryCondtion, 'wall/wallAdhesions')
            volumeFractions = xml.getElement(boundaryCondtion, 'volumeFractions')
            # wallAdhesions.clear()
            # volumeFractions.clear()

            for i in range(len(secondaries)):
                addWallAdhesion(wallAdhesions, primary, secondaries[i])
                for j in range(i + 1, len(secondaries)):
                    addWallAdhesion(wallAdhesions, secondaries[i], secondaries[j])

                if xml.getElement(volumeFractions, f'volumeFraction[material="{secondaries[i]}"]') is None:
                    volumeFractions.append(xml.createElement('<volumeFraction xmlns="https://foamflow.org">'
                                                             f' <material>{secondaries[i]}</material>'
                                                             f' <fraction>0</fraction>'
                                                             '</volumeFraction>'))

            speciesElement = xml.getElement(boundaryCondtion, 'species')
            speciesElement.clear()
            if species:
                speciesElement.append(xml.createElement(speicesXML))


class ScalarObserver(IUserDefinedScalarObserver):
    def scalarAdded(self, db, scalarID):
        scalarXML = f'''<scalar xmlns="https://foamflow.org">
                            <scalarID>{scalarID}</scalarID>
                            <value>0</value>
                        </scalar>'''

        for scalars in db.getElements(BOUNDARY_CONDITION_XPATH + '/userDefinedScalars'):
            scalars.append(xml.createElement(scalarXML))

    def scalarRemoving(self, db, scalarID):
        for scalars in db.getElements(BOUNDARY_CONDITION_XPATH + '/userDefinedScalars'):
            xml.removeElement(scalars, f'scalar[scalarID="{scalarID}"]')
