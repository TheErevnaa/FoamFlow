# -*- coding: utf-8 -*-
"""CoreDB accessors for per-phase laminar stress models (viscoelastic /
generalised Newtonian), stored on the phase material at
``<material>/stressModel/...`` and the region-level per-phase transport flag at
``regions/region/multiphase/perPhaseMomentumTransport`` (MRMP: per region).

Kept separate from material_db so the viscoelastic feature is self-contained.
"""
from __future__ import annotations


from foamflow.coredb import coredb
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.region_db import RegionDB
from foamflow.openfoam.v13.stress_model_registry import StressModelRegistry

def perPhaseFlagXPath(rname): return RegionDB.multiphaseXPath(rname) + '/perPhaseMomentumTransport'  # noqa: E704 - MRMP


def _db_or_none():
    """The active CoreDB instance, or None when no project is open (e.g. unit
    tests that mock RegionDB/MaterialDB without a real DB). Lets the stress-model
    accessors fall back to the Newtonian default instead of asserting."""
    try:
        return coredb.CoreDB()
    except Exception:
        return None


class StressModelDB:
    """Read/write the stress model assigned to a (phase) material."""

    @classmethod
    def _base(cls, mid: str) -> str:
        return MaterialDB.getXPath(mid) + '/stressModel'

    @classmethod
    def getModel(cls, mid: str) -> str:
        """Stress-model key for the material; 'Stokes' (Newtonian) by default."""
        db = _db_or_none()
        if db is None:
            return 'Stokes'
        xp = cls._base(mid) + '/model'
        if db.exists(xp):
            val = db.getValue(xp)
            if val and val.strip():
                return val.strip()
        return 'Stokes'

    @classmethod
    def setModel(cls, db, mid: str, key: str):
        """Set the stress-model key. Requires a write transaction (db)."""
        if StressModelRegistry.instance().get(key) is None:
            raise ValueError(f"Unknown stress model '{key}'")
        cls._ensureBlock(db, mid)
        db.setValue(cls._base(mid) + '/model', key)

    @classmethod
    def isNewtonian(cls, mid: str) -> bool:
        return cls.getModel(mid) == 'Stokes'

    @classmethod
    def hasNonNewtonianTransport(cls, mid: str) -> bool:
        """FA-RL1-18: the material's transport specification is a generalised-
        Newtonian law (Cross, Herschel-Bulkley, ...); on a VoF phase it is written
        as momentumTransport.<phase> laminar generalisedNewtonian."""
        db = _db_or_none()
        if db is None:
            return False
        xp = MaterialDB.getXPath(mid) + '/transport/specification'
        try:
            if not db.exists(xp):
                return False
            from foamflow.base.material.material import TransportSpecification
            return MaterialDB.isNonNewtonianSpecification(TransportSpecification(db.getValue(xp)))
        except (LookupError, ValueError):
            return False

    @classmethod
    def isViscoelastic(cls, mid: str) -> bool:
        return StressModelRegistry.instance().is_viscoelastic(cls.getModel(mid))

    @classmethod
    def needsStressField(cls, mid: str) -> bool:
        return StressModelRegistry.instance().needs_stress_field(cls.getModel(mid))

    @classmethod
    def needsLambdaField(cls, mid: str) -> bool:
        """FA-RL1-16: lambdaThixotropic reads its lambda field MUST_READ
        (lambdaThixotropic.C:78-90)."""
        entry = StressModelRegistry.instance().get(cls.getModel(mid))
        return entry is not None and entry.openfoam_type == 'lambdaThixotropic'

    @classmethod
    def getViscoelasticCoeffs(cls, mid: str) -> dict:
        """{'nuM':.., 'lambda':.., 'alphaG':..} read from the DB (with defaults)."""
        db = _db_or_none()
        if db is None:
            return {'nuM': '0', 'lambda': '0', 'alphaG': '0.1'}
        base = cls._base(mid) + '/viscoelastic'
        out = {}
        for name, default in (('nuM', '0'), ('lambda', '0'), ('alphaG', '0.1')):
            xp = f'{base}/{name}'
            out[name] = db.getValue(xp) if db.exists(xp) else default
        return out

    @classmethod
    def setViscoelasticCoeffs(cls, db, mid: str, nuM=None, lam=None, alphaG=None):
        cls._ensureBlock(db, mid)
        base = cls._base(mid) + '/viscoelastic'
        if not db.exists(base):
            db.addElementFromString(
                cls._base(mid),
                '<viscoelastic xmlns="https://foamflow.org">'
                '<nuM>0</nuM><lambda>0</lambda><alphaG>0.1</alphaG></viscoelastic>')
        if nuM is not None:
            db.setValue(base + '/nuM', str(nuM))
        if lam is not None:
            db.setValue(base + '/lambda', str(lam))
        if alphaG is not None:
            db.setValue(base + '/alphaG', str(alphaG))

    # ---- MOD-001 / MOD-002 / MOD-012 / MA-025: optional leaves ----

    @classmethod
    def _setOptionalLeaf(cls, db, base: str, name: str, value):
        """Set base/name, creating the (schema-optional) leaf when absent."""
        xp = f'{base}/{name}'
        if db.exists(xp):
            db.setValue(xp, str(value))
        else:
            db.addElementFromString(
                base, f'<{name} xmlns="https://foamflow.org">{value}</{name}>')

    @classmethod
    def getExtraViscoelastic(cls, mid: str) -> dict:
        """{'epsilon': PTT epsilon (default 0.25), 'modes': multi-mode text
        ('' = single mode)}. PTT.C:60-66 reads `epsilon` through
        readModeCoefficients; Maxwell.C:129-133 reads an optional `modes` list."""
        out = {'epsilon': '0.25', 'modes': ''}
        db = _db_or_none()
        if db is None:
            return out
        base = cls._base(mid) + '/viscoelastic'
        for name in out:
            xp = f'{base}/{name}'
            if db.exists(xp):
                val = db.getValue(xp)
                if val is not None and str(val).strip():
                    out[name] = str(val).strip()
        return out

    @classmethod
    def setExtraViscoelastic(cls, db, mid: str, epsilon=None, modes=None):
        cls.setViscoelasticCoeffs(db, mid)
        base = cls._base(mid) + '/viscoelastic'
        if epsilon is not None:
            cls._setOptionalLeaf(db, base, 'epsilon', epsilon)
        if modes is not None:
            if str(modes).strip() or db.exists(base + '/modes'):
                cls._setOptionalLeaf(db, base, 'modes', str(modes).strip())

    @classmethod
    def getThixotropicExtras(cls, mid: str) -> dict:
        """Optional lambdaThixotropic leaves that are written only when set:
        residualAlpha (lambdaThixotropic.C:78, default 1e-6) and sigmay (:71,
        its presence switches the Bingham-plastic branch on)."""
        out = {}
        db = _db_or_none()
        if db is None:
            return out
        base = cls._base(mid) + '/thixotropic'
        for name in ('residualAlpha', 'sigmay'):
            xp = f'{base}/{name}'
            if db.exists(xp):
                val = db.getValue(xp)
                if val is not None and str(val).strip():
                    out[name] = str(val).strip()
        return out

    @classmethod
    def setThixotropicExtras(cls, db, mid: str, residualAlpha=None, sigmay=None):
        cls._ensureBlock(db, mid)
        base = cls._base(mid) + '/thixotropic'
        if not db.exists(base):
            db.addElementFromString(
                cls._base(mid), '<thixotropic xmlns="https://foamflow.org"/>')
        for name, val in (('residualAlpha', residualAlpha), ('sigmay', sigmay)):
            if val is None:
                continue
            if str(val).strip():
                cls._setOptionalLeaf(db, base, name, str(val).strip())
            elif db.exists(f'{base}/{name}'):
                db.removeElement(f'{base}/{name}')

    # ---- MA-016: per-phase RAS/LES under incompressibleVoF twoPhaseTransport ----

    # The models phaseIncompressible registers (v13 phaseIncompressible
    # MomentumTransportModels.C): RAS kEpsilon / kOmegaSST, LES Smagorinsky / kEqn.
    PHASE_RAS_MODELS = ('kEpsilon', 'kOmegaSST')
    PHASE_LES_MODELS = ('Smagorinsky', 'kEqn')

    @classmethod
    def getPhaseTurbulence(cls, mid: str) -> str:
        """The phase's own RAS/LES model key, '' for a laminar phase."""
        db = _db_or_none()
        if db is None:
            return ''
        xp = cls._base(mid) + '/turbulenceModel'
        if db.exists(xp):
            val = (db.getValue(xp) or '').strip()
            if val in cls.PHASE_RAS_MODELS + cls.PHASE_LES_MODELS:
                return val
        return ''

    @classmethod
    def setPhaseTurbulence(cls, db, mid: str, key: str):
        key = (key or '').strip()
        if key and key not in cls.PHASE_RAS_MODELS + cls.PHASE_LES_MODELS:
            raise ValueError(f"Unsupported per-phase turbulence model '{key}'")
        xp = cls._base(mid) + '/turbulenceModel'
        if not key:
            if db.exists(xp):
                db.removeElement(xp)
            return
        cls._ensureBlock(db, mid)
        cls._setOptionalLeaf(db, cls._base(mid), 'turbulenceModel', key)

    @classmethod
    def effectivePhaseTurbulence(cls, mid: str) -> str:
        """The phase model the writers act on: only a Newtonian (Stokes) phase
        carries one, because RAS/LES replace the laminar stress model."""
        return cls.getPhaseTurbulence(mid) if cls.isNewtonian(mid) else ''

    @classmethod
    def getViscosityModel(cls, mid: str) -> str:
        db = _db_or_none()
        if db is None:
            return 'Newtonian'
        xp = cls._base(mid) + '/generalisedNewtonian/viscosityModel'
        return db.getValue(xp) if db.exists(xp) else 'Newtonian'

    @classmethod
    def _ensureBlock(cls, db, mid: str):
        if not db.exists(cls._base(mid)):
            db.addElementFromString(
                MaterialDB.getXPath(mid),
                '<stressModel xmlns="https://foamflow.org">'
                '<model>Stokes</model></stressModel>')

    # ---- region-level per-phase transport ----

    @classmethod
    def isPerPhaseMomentumTransport(cls, rname: str) -> bool:
        """True when a VoF region should use twoPhaseTransport: either the
        explicit flag is set, or any phase material uses a non-Stokes model."""
        db = _db_or_none()
        if db is None:
            return False
        if db.exists(perPhaseFlagXPath(rname)) and db.getBool(perPhaseFlagXPath(rname)):
            return True
        for mid in cls.phaseMaterials(rname):
            if not cls.isNewtonian(mid) or cls.getPhaseTurbulence(mid):
                return True
            # FA-RL1-18 / RV-MAT-6: a generalised-Newtonian transport law switches only the
            # modules that build one transport model per phase (TWO_PHASE_TRANSPORT_MODULES).
            if cls.hasNonNewtonianTransport(mid) and cls.twoPhaseTransportModule(rname):
                return True
            if cls.perPhaseTransportLaw(mid) is not None:
                return True
        return False

    # RV-MAT-6: the modules that build one momentum-transport model per phase under
    # simulationType twoPhaseTransport (incompressibleInterPhaseTransportModel.C:61-97,
    # compressibleInterPhaseTransportModel.C); both phase tables register generalisedNewtonian
    # (phaseIncompressibleMomentumTransportModels.C:46, phaseCompressibleMomentumTransportModels.C:46).
    TWO_PHASE_TRANSPORT_MODULES = ('incompressibleVoF', 'compressibleVoF')

    @classmethod
    def twoPhaseTransportModule(cls, rname=None) -> bool:
        try:
            from foamflow.openfoam.solver import findSolver
            return getattr(findSolver(rname), 'solver_module', '') in cls.TWO_PHASE_TRANSPORT_MODULES
        except Exception:
            return False

    @classmethod
    def perPhaseTransportLaw(cls, mid: str):
        """The phase's generalised-Newtonian viscosity law (a TransportSpecification) when it is
        written as momentumTransport.<phase> laminar generalisedNewtonian, else None."""
        from foamflow.base.material.material import (NON_NEWTONIAN_VISCOSITY_SPECIFICATIONS,
                                                     TransportSpecification)
        db = _db_or_none()
        if db is None or not cls.isNewtonian(mid) or cls.getPhaseTurbulence(mid):
            return None
        xp = MaterialDB.getXPath(mid) + '/transport/specification'
        try:
            spec = TransportSpecification(db.getValue(xp)) if db.exists(xp) else None
        except ValueError:
            return None
        if spec not in NON_NEWTONIAN_VISCOSITY_SPECIFICATIONS or not cls.twoPhaseTransportModule():
            return None
        return spec

    @staticmethod
    def phaseMaterials(rname: str) -> list:
        """Primary + secondary phase material ids for a region."""
        primary = RegionDB.getMaterial(rname)
        return [primary] + list(RegionDB.getSecondaryMaterials(rname))
