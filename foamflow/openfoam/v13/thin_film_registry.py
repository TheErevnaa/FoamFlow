# -*- coding: utf-8 -*-
import yaml
from resources import resource

class ThinFilmRegistry:
    _instance = None

    @classmethod
    def instance(cls):
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def __init__(self):
        path = resource.file('configurations/openfoam_v13_thin_film_options.yaml')
        with open(path, 'r', encoding='utf-8') as f:
            self._data = yaml.safe_load(f)

    def get_module(self, name: str) -> dict:
        return self._data['modules'].get(name, {})

    def get_patch_types(self) -> dict:
        return self._data.get('patchTypes', {})

    def get_ejection_models(self) -> list:
        return self._data.get('ejectionModels', [])
