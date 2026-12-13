# -*- coding: utf-8 -*-
from foamflow.openfoam.v13.multiphase_options import MultiphaseOptionsRegistry

class OpenFoamRuntimeModelRegistry:
    _instance = None

    def __init__(self):
        self._yaml_registry = MultiphaseOptionsRegistry.instance()
        self._discovered = {}

    @classmethod
    def instance(cls) -> 'OpenFoamRuntimeModelRegistry':
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def get_models(self, category: str) -> dict:
        # Get defaults from options YAML
        yaml_data = self._yaml_registry.data()
        
        # Mapping from category to YAML path keys
        yaml_key_map = {
            "relative_velocity": ("driftFlux", "relativeVelocityModels"),
            "relativeVelocity": ("driftFlux", "relativeVelocityModels"),
            "packing_dispersion": ("driftFlux", "packingDispersionModels"),
            "packingDispersion": ("driftFlux", "packingDispersionModels"),
            "drag": ("eulerEuler", "dragModels"),
            "lift": ("eulerEuler", "liftModels"),
            "virtual_mass": ("eulerEuler", "virtualMassModels"),
            "virtualMass": ("eulerEuler", "virtualMassModels"),
            "wall_lubrication": ("eulerEuler", "wallLubricationModels"),
            "wallLubrication": ("eulerEuler", "wallLubricationModels"),
            "turbulent_dispersion": ("eulerEuler", "turbulentDispersionModels"),
            "turbulentDispersion": ("eulerEuler", "turbulentDispersionModels"),
            "heat_transfer": ("eulerEuler", "heatTransferModels"),
            "heatTransfer": ("eulerEuler", "heatTransferModels"),
        }

        if category not in yaml_key_map:
            return {}

        sec, key = yaml_key_map[category]
        defaults = yaml_data.get(sec, {}).get(key, {})

        # If discovery has run and populated this category, merge with defaults
        discovered_models = self._discovered.get(category, {})
        merged = {}
        merged.update(defaults)
        
        for k, v in discovered_models.items():
            if k not in merged:
                merged[k] = {"label": v.get("label", k), "coefficients": v.get("coefficients", {})}
        
        return merged

    def discover_models(self):
        """Optionally runs background probe command on the local system/WSL to discover models."""
        # For OpenFOAM v13, probe drag/lift/virtual mass models using solver help info if available
        # Fall back silently to static YAML definitions if solver command fails.
        pass
