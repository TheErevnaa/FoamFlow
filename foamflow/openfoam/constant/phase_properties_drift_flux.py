# -*- coding: utf-8 -*-
"""Generate constant/phaseProperties for v13 incompressibleDriftFlux solver."""

from foamflow.coredb.coredb import CoreDB
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.region_db import RegionDB
from foamflow.openfoam.file_system import FileSystem
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile


class PhasePropertiesDriftFlux(DictionaryFile):
    """Writer for constant/phaseProperties in drift-flux cases."""

    def __init__(self, rname: str):
        super().__init__(
            FileSystem.caseRoot(),
            self.constantLocation(rname),
            'phaseProperties'
        )
        self._rname = rname
        self._db = CoreDB()

    def build(self):
        if self._data is not None:
            return self

        primary_mid = RegionDB.getMaterial(self._rname)
        secondaries = RegionDB.getSecondaryMaterials(self._rname)
        if len(secondaries) == 0:
            return self

        all_mids = list(secondaries) + [primary_mid]
        phase_names = [MaterialDB.getOpenfoamName(mid) for mid in all_mids]

        self._data = {
            'phases': phase_names,
        }

        base = RegionDB.getXPath(self._rname) + '/phaseInteractions/interactionModels/driftFlux'
        
        # 1. Relative Velocity Model
        model = self._value(base + '/relativeVelocityModel', 'simple')
        self._data['relativeVelocityModel'] = model
        
        from foamflow.openfoam.v13.services.runtime_registry import OpenFoamRuntimeModelRegistry
        reg = OpenFoamRuntimeModelRegistry.instance()
        
        rv_models = reg.get_models("relative_velocity")
        rv_info = rv_models.get(model, {})
        rv_coeffs = {}
        for name, info in rv_info.get("coefficients", {}).items():
            if name == "V0" and self._db.exists(f"{base}/V0/x"):
                db_val = (
                    f"({self._value(base + '/V0/x', '0')} "
                    f"{self._value(base + '/V0/y', '0')} "
                    f"{self._value(base + '/V0/z', '0')})"
                )
            else:
                xpath_coeff = f"{base}/relativeVelocityCoeffs/{name}"
                if self._db.exists(xpath_coeff):
                    db_val = self._db.getValue(xpath_coeff)
                else:
                    xpath_legacy = f"{base}/{name}"
                    if self._db.exists(xpath_legacy):
                        db_val = self._db.getValue(xpath_legacy)
                    else:
                        db_val = info.get("default", "") if isinstance(info, dict) else info
            rv_coeffs[name] = self._number(db_val)

        rv_coeffs.update(self._explicit_coeffs(base + '/relativeVelocityCoeffs'))

        if model == 'simple' and 'Vc' not in rv_coeffs:
            rv_coeffs['Vc'] = 2.241e-4
            
        if rv_coeffs:
            coeff_key = '"(simple|general)Coeffs"' if model in ('simple', 'general') else f"{model}Coeffs"
            self._data[coeff_key] = rv_coeffs

        # 2. Packing Dispersion Model
        packing = self._value(base + '/packingDispersionModel', 'none')
        if packing != 'none':
            self._data['packingDispersionModel'] = packing
        if packing != 'none':
            pk_models = reg.get_models("packing_dispersion")
            pk_info = pk_models.get(packing, {})
            pk_coeffs = {}
            for name, info in pk_info.get("coefficients", {}).items():
                xpath_pk = f"{base}/packingDispersionCoeffs/{name}"
                if self._db.exists(xpath_pk):
                    db_val = self._db.getValue(xpath_pk)
                else:
                    db_val = info.get("default", "") if isinstance(info, dict) else info
                pk_coeffs[name] = self._number(db_val)
            if pk_coeffs:
                self._data[f"{packing}Coeffs"] = pk_coeffs

        # 3. Mixture Viscosity Model
        visc_model = self._value(base + '/mixtureViscosityModel', 'slurry')
        if visc_model == 'constant':
            visc_model = 'slurry'
        if visc_model != 'slurry':
            self._data['mixtureViscosityModel'] = visc_model
            self._data[f"{visc_model}Coeffs"] = {}

        return self

    def _value(self, xpath: str, default: str) -> str:
        return self._db.getValue(xpath) if self._db.exists(xpath) else default

    def _number(self, value: str):
        try:
            return float(value)
        except (TypeError, ValueError):
            return value

    def _explicit_coeffs(self, xpath: str) -> dict:
        if not self._db.exists(xpath):
            return {}
        coeffs = {}
        try:
            parent = self._db.getElement(xpath)
        except LookupError:
            return coeffs
        for child in parent:
            name = child.tag.rsplit('}', 1)[-1]
            if len(child):
                continue
            coeffs[name] = self._number(child.text or '')
        return coeffs
