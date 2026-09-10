# -*- coding: utf-8 -*-
"""Authoritative solver-family feature availability.

The GUI and the OpenFOAM writers both consume this module.  Keeping the
decisions outside Qt prevents an editor from disagreeing with generation when
the user changes solver family after configuring an fvModel.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import logging
from typing import Callable, Mapping

from foamflow.coredb import coredb
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.models_db import ModelsDB, MultiphaseModel
from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB


log = logging.getLogger(__name__)


class ApplicabilityState(Enum):
    """Rendering/persistence state for a solver-family-gated group."""

    ACTIVE = "active"
    INACTIVE_CONFIGURED = "inactive_configured"
    HIDDEN_DEFAULT = "hidden_default"


@dataclass(frozen=True)
class FeatureRule:
    predicate: str
    requirement: str


FEATURE_RULES: Mapping[str, FeatureRule] = {
    "buoyancy_force": FeatureRule("supports_plain_p_buoyancy", "plain-p buoyancy"),
    "vof_turbulence_damping": FeatureRule("supports_waves", "a VoF solver family"),
    "phase_limit_stabilisation": FeatureRule(
        "supports_phase_limit_stabilisation", "a multiphase solver family"),
    "phase_turbulence_stabilisation": FeatureRule(
        "supports_euler_stabilisation", "multiphaseEuler"),
    "phase_change": FeatureRule("supports_euler_phase_change", "multiphaseEuler"),
    "wall_boiling": FeatureRule("supports_wall_boiling", "multiphaseEuler"),
    "per_phase_sources": FeatureRule("supports_per_phase_sources", "multiphaseEuler"),
    # fvModel fieldSource entries (massSource, porosityForce, ...) attach a
    # "sources" trailer to a 0/ field. v13 allows this for ANY solver family
    # (multicomponentFluid/filter uses it), so it must not inherit the Euler
    # restriction that per_phase_sources carries.
    "field_sources": FeatureRule("supports_field_sources", "any solver family"),
    "isotropic_damping": FeatureRule("supports_waves", "a VoF solver family"),
    "wave_forcing": FeatureRule("supports_waves", "a VoF solver family"),
    "ou_force": FeatureRule("supports_ou_force", "Transient LES, DES or DNS (laminar)"),
    "xi_ignition": FeatureRule("supports_xi_ignition", "the Premixed Xi workflow"),
    "zero_d_reactor": FeatureRule("supports_zero_d_reactor", "finite-rate reacting chemistry"),
    "inter_region_heat_transfer": FeatureRule(
        "supports_inter_region_models", "a multi-region case"),
    "inter_region_porosity_force": FeatureRule(
        "supports_inter_region_models", "a multi-region case"),
    "rotor_disk": FeatureRule("supports_rotor_disk", "at least one cell zone"),
}


_SETTINGS_KEY = {
    "vof_turbulence_damping": "vofTurbulenceDamping",
    "phase_limit_stabilisation": "phaseLimitStabilisation",
    "phase_turbulence_stabilisation": "phaseTurbulenceStabilisation",
    "phase_change": "phaseChange",
    "isotropic_damping": "isotropicDamping",
    "wave_forcing": "waveForcing",
    "ou_force": "ouForce",
    "xi_ignition": "xiIgnition",
    "zero_d_reactor": "zeroDimensionalFixedPressure",
    "inter_region_heat_transfer": "interRegionHeatTransfer",
    "inter_region_porosity_force": "interRegionPorosityForce",
    "rotor_disk": "rotorDisk",
}


# Defaults mirror the shipped CoreDB template.  They live in this non-UI
# module so applicability does not depend on whether an editor happens to be
# constructed.  A disabled group with edited values is still configured: the
# values remain visible and preserved when its solver family is inactive.
_SETTINGS_DEFAULTS = {
    "vof_turbulence_damping": {"delta": "1e-4"},
    "phase_limit_stabilisation": {
        "field": "sigma.liquid", "rate": "rLambda.liquid",
        "residualAlpha": "5e-3",
    },
    "phase_turbulence_stabilisation": {"alphaInversion": "0.1"},
    "phase_change": {
        "mechanism": "heatTransferLimitedPhaseChange", "phases": "",
        "energySemiImplicit": "yes", "pressureImplicit": "no",
        "saturationType": "constant", "saturationValue": "372.76",
        "interfaceComposition": "",
        "diffusiveBlending": "heatAndDiffusiveMassTransfer",
        "diffusiveCorrelation": "Frossling", "diffusiveLe": "1.0",
    },
    "isotropic_damping": {
        "origin": [0, 0, 0], "direction": [-1, 0, 0],
        "scaleStart": "0", "scaleDuration": "600", "lambdaValue": "0.5",
        "value": [2, 0, 0],
    },
    "wave_forcing": {
        "liquidPhase": "water", "origins": "", "directions": "",
        "scaleStart": "0", "scaleDuration": "0.5", "lambdaCoeff": "5",
    },
    "ou_force": {
        "sigma": "0.090295", "alpha": "0.81532",
        "kUpper": "10", "kLower": "7",
    },
    "xi_ignition": {
        "type": "bXiIgnited", "cellZone": "ignition", "start": "-15",
        "duration": "20", "strength": "2", "period": "720",
        "combustionDuration": "245", "xiCorrType": "spherical",
        "xiCorrCellZone": "all", "xiCorrThickness": "0.001",
        "xiCorrCylinderFraction": "0.25",
    },
    "zero_d_reactor": {"pressure": "101325"},
    "inter_region_heat_transfer": {
        "nbrRegion": "", "master": "false",
        "interpolationMethod": "intersection", "semiImplicit": "false",
    },
    "inter_region_porosity_force": {
        "nbrRegion": "", "interpolationMethod": "intersection",
        "d": [0, 0, 0], "f": [0, 0, 0], "origin": [0, 0, 0],
        "e1": [0, 1, 0], "e2": [0, 0, 1],
    },
    "rotor_disk": {
        "cellZone": "rotatingZone", "nBlades": "3", "tipEffect": "0.96",
        "inletFlowType": "local", "inletVelocity": [0, 1, 0],
        "origin": [0, 0, 0], "axis": [0, 1, 0],
        "refDirection": [0, 0, 1], "omega": "1000 [rpm]",
        "trimModel": "fixedTrim", "rhoRef": "1000", "rhoInf": "1",
        "blade": "", "profiles": "",
    },
}


def _equivalent(value, default) -> bool:
    if isinstance(default, (list, tuple)):
        return (isinstance(value, (list, tuple)) and len(value) == len(default)
                and all(_equivalent(v, d) for v, d in zip(value, default)))
    if isinstance(default, dict):
        return all(_equivalent(value.get(key), expected)
                   for key, expected in default.items())
    if isinstance(default, bool):
        return (str(value).lower() in ("true", "1", "yes", "on")) is default
    try:
        return float(value) == float(default)
    except (TypeError, ValueError):
        return str(value or "") == str(default or "")


class FeatureAvailability:
    """Resolve feature predicates against a stable DB/spec snapshot.

    ``CaseSpec.from_db`` can legitimately fail while a user is halfway through
    setup.  Construction therefore never raises: predicates fall back to the
    coarse CoreDB signals already available to the GUI.
    """

    def __init__(self, db=None, spec=None):
        self.db = db or coredb.CoreDB()
        self._spec = spec
        self._spec_loaded = spec is not None

    @classmethod
    def from_db(cls, db=None) -> "FeatureAvailability":
        return cls(db=db)

    @property
    def spec(self):
        if not self._spec_loaded:
            self._spec_loaded = True
            try:
                from foamflow.openfoam.v13.case_spec import CaseSpec
                self._spec = CaseSpec.from_db()
            except Exception:
                log.debug("feature availability: solver unresolved during setup", exc_info=True)
                self._spec = None
        return self._spec

    def solver_family(self) -> str:
        spec = self.spec
        if spec is not None:
            if getattr(spec, "multiphase_model", "off") != "off":
                return "multiphase"
            if getattr(spec, "combustion_model", "off") not in ("none", "off"):
                return "combustion"
            return "compressible" if getattr(spec, "compressible", False) else "incompressible"
        try:
            model = ModelsDB.getMultiphaseModel(self.db)
            if model != MultiphaseModel.OFF:
                return "multiphase"
        except Exception:
            log.debug("multiphase family unavailable during coarse resolution",
                      exc_info=True)
        try:
            workflow = SpeciesCombustionModelDB.getWorkflowType(self.db)
            if workflow in ("reactingMulticomponent", "premixedXi", "zoneCombustion"):
                return "combustion"
        except Exception:
            log.debug("combustion family unavailable during coarse resolution",
                      exc_info=True)
        try:
            return "compressible" if GeneralDB.isCompressible() else "incompressible"
        except Exception:
            return "incompressible"

    def _multiphase_model(self) -> str:
        spec = self.spec
        if spec is not None:
            return getattr(spec, "multiphase_model", "off")
        try:
            return ModelsDB.getMultiphaseModel(self.db).value
        except Exception:
            return "off"

    def supports_waves(self) -> bool:
        return self._multiphase_model() in (
            MultiphaseModel.VOLUME_OF_FLUID.value,
            MultiphaseModel.COMPRESSIBLE_VOF.value,
        )

    def supports_euler_phase_change(self) -> bool:
        return self._multiphase_model() == MultiphaseModel.EULER_EULER.value

    def supports_euler_stabilisation(self) -> bool:
        return self.supports_euler_phase_change()

    def supports_phase_limit_stabilisation(self) -> bool:
        return self._multiphase_model() != MultiphaseModel.OFF.value

    def supports_wall_boiling(self) -> bool:
        return self.supports_euler_phase_change()

    def supports_per_phase_sources(self) -> bool:
        return self.supports_euler_phase_change()

    def supports_field_sources(self) -> bool:
        # Family-agnostic: any solver that reads fvModels can carry field
        # sources. Whether any exist is a separate, content-based question.
        return True

    def supports_plain_p_buoyancy(self) -> bool:
        spec = self.spec
        pressure_mode = getattr(spec, "buoyant_pressure_mode", None) if spec else None
        if pressure_mode is None:
            try:
                pressure_mode = self.db.getValue("/models/pressureMode") or "p"
            except Exception:
                pressure_mode = "p"
        try:
            from foamflow.openfoam.v13.adapters.base import gravity_enabled
            gravity_capable = gravity_enabled()
        except Exception:
            gravity_capable = True
        return pressure_mode == "p" and gravity_capable

    def supports_ou_force(self) -> bool:
        try:
            transient = GeneralDB.isTimeTransient()
            simulation_type = TurbulenceModelsDB.getSimulationType(self.db)
            model_key = TurbulenceModelsDB.getModelKey(self.db)
        except Exception:
            return False
        if not transient:
            return False
        if simulation_type in ("LES", "DES"):
            return True
        # DNS: the canonical OUForce tutorial (boxTurb16) runs `simulationType
        # laminar` — with no turbulence model, the Ornstein-Uhlenbeck source IS
        # what sustains the turbulence, so this is the primary use, not an edge
        # case. The real requirement is a time-resolved (transient) run.
        if simulation_type == "laminar":
            return True
        return "DES" in str(model_key)

    def supports_xi_ignition(self) -> bool:
        try:
            return SpeciesCombustionModelDB.getWorkflowType(self.db) == "premixedXi"
        except Exception:
            return getattr(self.spec, "combustion_model", "off") in ("premixed", "premixedXi")

    def supports_zero_d_reactor(self) -> bool:
        try:
            workflow = SpeciesCombustionModelDB.getWorkflowType(self.db)
            if workflow in ("reactingMulticomponent", "zoneCombustion"):
                return True
        except Exception:
            log.debug("reacting workflow unavailable during 0-D resolution",
                      exc_info=True)
        return getattr(self.spec, "combustion_model", "off") not in (
            "off", "none", "premixed")

    def supports_inter_region_models(self) -> bool:
        try:
            return len(self.db.getRegions()) > 1
        except Exception:
            return getattr(self.spec, "case_type", "single_region") == "multi_region"

    def supports_rotor_disk(self) -> bool:
        try:
            return any(self.db.getCellZones(rname) for rname in self.db.getRegions())
        except Exception:
            return False

    def predicate(self, feature: str) -> bool:
        try:
            rule = FEATURE_RULES[feature]
        except KeyError as exc:
            raise KeyError(f"Unknown solver-family feature: {feature}") from exc
        predicate: Callable[[], bool] = getattr(self, rule.predicate)
        return bool(predicate())

    def requirement(self, feature: str) -> str:
        return FEATURE_RULES[feature].requirement

    def configured(self, feature: str) -> bool:
        """Return whether non-default state must remain visible when inactive."""
        if feature == "buoyancy_force":
            try:
                return self.db.getValue("/models/buoyancyForce") == "true"
            except Exception:
                return False
        if feature == "wall_boiling":
            try:
                return bool(self.db.getValue("/models/fvModels/wallBoilingModels").strip())
            except Exception:
                return False
        if feature == "per_phase_sources":
            try:
                from foamflow.coredb.region_db import RegionDB
                for region in self.db.getRegions():
                    base = (RegionDB.getXPath(region)
                            + "/phaseInteractions/interactionModels/eulerEuler")
                    for suffix in ("phaseCombustion", "phaseChemistry",
                                   "rawFieldSources"):
                        try:
                            if self.db.getElements(f"{base}/{suffix}"):
                                return True
                        except Exception:
                            continue
            except Exception:
                log.debug("per-phase source inventory unavailable", exc_info=True)
            return False
        key = _SETTINGS_KEY.get(feature)
        if key:
            try:
                values = ModelsDB.getConstantFvModels(self.db).get(key, {})
                if values.get("enabled"):
                    return True
                defaults = _SETTINGS_DEFAULTS.get(feature, {})
                return bool(defaults and not _equivalent(values, defaults))
            except Exception:
                return False
        return False

    def state(self, feature: str, configured: bool | None = None) -> ApplicabilityState:
        if self.predicate(feature):
            return ApplicabilityState.ACTIVE
        if self.configured(feature) if configured is None else configured:
            return ApplicabilityState.INACTIVE_CONFIGURED
        return ApplicabilityState.HIDDEN_DEFAULT


def solver_family(db=None) -> str:
    """Convenience API retained for small callers and legacy tests."""
    return FeatureAvailability.from_db(db).solver_family()


def should_emit_feature(db, feature: str, configured: bool,
                        model_name: str | None = None) -> bool:
    """Apply the authoritative writer guard and report an inactive skip.

    Writers outside ``constant/fvModels`` (notably per-phase combustion and
    field-source writers) use this function too, so no serialization path can
    drift away from the GUI's predicate decision.
    """
    if not configured:
        return False
    availability = FeatureAvailability.from_db(db)
    if availability.predicate(feature):
        return True
    from foamflow.openfoam.generation_report import report_skipped_inactive
    report_skipped_inactive(
        model_name or feature, availability.requirement(feature))
    return False
