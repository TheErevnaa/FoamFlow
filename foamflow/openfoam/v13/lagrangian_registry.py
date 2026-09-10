# -*- coding: utf-8 -*-
import yaml
from pathlib import Path

class LagrangianRegistry:
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance.load()
        return cls._instance

    def load(self):
        reg_path = Path(__file__).parents[3] / 'resources' / 'configurations' / 'openfoam_v13_lagrangian_options.yaml'
        with open(reg_path, 'r', encoding='utf-8') as f:
            self._data = yaml.safe_load(f)

    def get_cloud_types(self) -> dict:
        return self._data.get('cloud_types', {})

    def get_field_metadata(self, field_name: str) -> dict:
        return self._data.get('field_metadata', {}).get(field_name, {})

    def get_supported_models(self, cloud_type: str) -> list[str]:
        cloud = self.get_cloud_types().get(cloud_type, {})
        return cloud.get('supported_models', [])

    def get_model_options(self, family: str) -> list[dict]:
        return self._data.get('models', {}).get(family, [])

    # ─── OpenFOAM 13 Lagrangian framework ────────────────────────────────────
    # A separate vocabulary from the legacy accessors above: the v13 framework
    # writes {0,constant,system}/Lagrangian/<cloud>/ rather than
    # constant/<name>Properties, and shares none of its runtime-selection names.

    def get_v13_cloud_types(self) -> dict:
        return self._data.get('v13_cloud_types', {})

    def get_v13_field_metadata(self, field_name: str) -> dict:
        return self._data.get('v13_field_metadata', {}).get(field_name, {})

    def get_v13_required_fields(self, cloud_type: str) -> list[str]:
        return self.get_v13_cloud_types().get(cloud_type, {}).get(
            'required_fields', [])

    def v13_needs_rho_by_rhoc(self, cloud_type: str) -> bool:
        return bool(self.get_v13_cloud_types().get(cloud_type, {}).get(
            'needs_rho_by_rhoc', False))

    def get_v13_models(self, family: str = None) -> list[dict]:
        """Registered LagrangianModel types, optionally one family only."""
        families = self._data.get('v13_lagrangian_models', {})
        if family is not None:
            return families.get(family, [])
        return [m for group in families.values() for m in group]

    def get_v13_model(self, keyword: str) -> dict:
        return next((m for m in self.get_v13_models()
                     if m.get('keyword') == keyword), {})

    def get_v13_patch_interactions(self, field_name: str = None) -> list[dict]:
        """Patch-interaction types, optionally those legal for one field."""
        items = self._data.get('v13_patch_interactions', [])
        if field_name is None:
            return items
        return [i for i in items
                if '*' in i.get('fields', []) or field_name in i.get('fields', [])]

    def get_v13_field_sources(self) -> list[dict]:
        return self._data.get('v13_field_sources', [])

    def is_forbidden_target(self, filepath: str) -> bool:
        normalized = filepath.replace('\\', '/')
        for forbidden in self._data.get('forbidden_raw_targets', []):
            if forbidden in normalized:
                return True
        return False
