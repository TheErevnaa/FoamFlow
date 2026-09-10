# -*- coding: utf-8 -*-
"""CoreDB accessors for per-phase laminar stress models (viscoelastic /
generalised Newtonian), stored on the phase material at
``<material>/stressModel/...`` and the region-level per-phase transport flag at
``/models/multiphaseModels/perPhaseMomentumTransport``.

Kept separate from material_db so the viscoelastic feature is self-contained.
"""
from __future__ import annotations


from foamflow.coredb import coredb
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.region_db import RegionDB
from foamflow.openfoam.v13.stress_model_registry import StressModelRegistry

PER_PHASE_FLAG_XPATH = '/models/multiphaseModels/perPhaseMomentumTransport'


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
    def isViscoelastic(cls, mid: str) -> bool:
        return StressModelRegistry.instance().is_viscoelastic(cls.getModel(mid))

    @classmethod
    def needsStressField(cls, mid: str) -> bool:
        return StressModelRegistry.instance().needs_stress_field(cls.getModel(mid))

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
        if db.exists(PER_PHASE_FLAG_XPATH) and db.getBool(PER_PHASE_FLAG_XPATH):
            return True
        for mid in cls.phaseMaterials(rname):
            if not cls.isNewtonian(mid):
                return True
        return False

    @staticmethod
    def phaseMaterials(rname: str) -> list:
        """Primary + secondary phase material ids for a region."""
        primary = RegionDB.getMaterial(rname)
        return [primary] + list(RegionDB.getSecondaryMaterials(rname))
