# -*- coding: utf-8 -*-
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
from foamflow.openfoam.file_system import FileSystem

class ThermophysicalTransport(DictionaryFile):
    def __init__(self, rname: str):
        super().__init__(FileSystem.caseRoot(), self.constantLocation(rname), 'thermophysicalTransport')
        self._rname = rname
        self._db = CoreDBReader()

    def _region_is_multicomponent(self) -> bool:
        """True when the region's assigned material is a multicomponent mixture.

        Used as a safety net: a mixture region must never fall back to a
        single-component transport model (Fourier/eddyDiffusivity) even when the
        species-transport workflow/enabled flags are unset."""
        try:
            from foamflow.coredb.region_db import RegionDB
            from foamflow.coredb.material_db import MaterialDB
            from foamflow.base.material.material import MaterialType
            mid = RegionDB.getMaterial(self._rname)
            return mid is not None and MaterialDB.getType(mid) == MaterialType.MIXTURE
        except Exception:
            return False

    def build(self):
        if self._data is not None:
            return self

        from foamflow.coredb.models_db import ModelsDB
        if ModelsDB.isFilmModelOn() and ModelsDB.getFilmParams().get('filmRegionName') == self._rname:
            sim_type = "laminar"
        else:
            t_model = TurbulenceModelsDB.getModel()
            if t_model in (TurbulenceModel.INVISCID, TurbulenceModel.LAMINAR):
                sim_type = "laminar"
            elif t_model in (TurbulenceModel.DES, TurbulenceModel.LES):
                sim_type = "LES"
            else:
                sim_type = "RAS"

        laminar_block = {}
        
        # Resolve species transport configuration
        params = SpeciesCombustionModelDB.getSpeciesTransportParams(db=self._db)
        workflow = SpeciesCombustionModelDB.getWorkflowType(db=self._db)
        transport_mode = params.get('thermophysicalTransportMode', 'openfoamDefault')
        
        if transport_mode == 'explicit':
            # Use the explicit model from CoreDB
            explicit_model = params.get('thermophysicalTransportModel', 'unityLewisEddyDiffusivity')
            prt = params.get('Prt', 0.85)
            sct = params.get('Sct', 0.7)
            
            laminar_block['model'] = explicit_model
            
            # Add Prt/Sct for turbulent models
            if sim_type in ('RAS', 'LES'):
                laminar_block['Prt'] = prt
                laminar_block['Sct'] = sct
            
            # Add diffusion coefficients based on model type
            diff_model = params.get('diffusionModel', 'FickianFourier')
            mix_coeff = params.get('mixtureDiffusionCoefficients', True)
            soret = params.get('thermalDiffusion', False)
            
            if explicit_model in ('FickianFourier', 'FickianEddyDiffusivity'):
                laminar_block['mixtureDiffusionCoefficients'] = 'yes' if mix_coeff else 'no'
                if mix_coeff:
                    dm = SpeciesCombustionModelDB.getSpeciesDiffusivities(db=self._db, region=self._rname)
                    if not dm:
                        from foamflow.coredb.material_db import MaterialDB
                        from foamflow.coredb.region_db import RegionDB
                        from foamflow.base.material.material import MaterialType
                        mid = params.get('mixtureMaterial')
                        if not mid:
                            mid = RegionDB.getMaterial(self._rname)
                        if mid and MaterialDB.getType(mid) == MaterialType.MIXTURE:
                            species_dict = MaterialDB.getSpecies(mid)
                            if species_dict:
                                dm = {name: 1e-5 for name in species_dict.values()}
                    laminar_block['Dm'] = dm
                else:
                    laminar_block['D'] = SpeciesCombustionModelDB.getBinaryPairDiffusivities(db=self._db, region=self._rname)
                if soret:
                    laminar_block['DT'] = SpeciesCombustionModelDB.getThermalDiffusivities(db=self._db, region=self._rname)
                    
            elif explicit_model in ('MaxwellStefanFourier', 'nonUnityLewisEddyDiffusivity'):
                laminar_block['D'] = SpeciesCombustionModelDB.getBinaryPairDiffusivities(db=self._db, region=self._rname)
                if soret:
                    laminar_block['DT'] = SpeciesCombustionModelDB.getThermalDiffusivities(db=self._db, region=self._rname)

        elif params.get('enabled') or workflow in ('nonReactingMulticomponent', 'reactingMulticomponent', 'premixedXi'):
            # Legacy/fallback: auto-select model based on diffusion model (for backward compatibility)
            diff_model = params.get('diffusionModel', 'FickianFourier')
            mix_coeff = params.get('mixtureDiffusionCoefficients', True)
            soret = params.get('thermalDiffusion', False)

            if diff_model == 'FickianFourier':
                if sim_type in ('RAS', 'LES'):
                    laminar_block['model'] = 'FickianEddyDiffusivity'
                    laminar_block['Prt'] = TurbulenceModelsDB.getEnergyPrandtlNumber()
                    laminar_block['Sct'] = TurbulenceModelsDB.getTurbulentSchmidtNumber()
                else:
                    laminar_block['model'] = 'FickianFourier'
                laminar_block['mixtureDiffusionCoefficients'] = 'yes' if mix_coeff else 'no'
                
                if mix_coeff:
                    dm = SpeciesCombustionModelDB.getSpeciesDiffusivities(db=self._db, region=self._rname)
                    if not dm:
                        from foamflow.coredb.material_db import MaterialDB
                        from foamflow.coredb.region_db import RegionDB
                        from foamflow.base.material.material import MaterialType
                        mid = params.get('mixtureMaterial')
                        if not mid:
                            mid = RegionDB.getMaterial(self._rname)
                        if mid and MaterialDB.getType(mid) == MaterialType.MIXTURE:
                            species_dict = MaterialDB.getSpecies(mid)
                            if species_dict:
                                dm = {name: 1e-5 for name in species_dict.values()}
                    laminar_block['Dm'] = dm
                else:
                    laminar_block['D'] = SpeciesCombustionModelDB.getBinaryPairDiffusivities(db=self._db, region=self._rname)
                    
                if soret:
                    laminar_block['DT'] = SpeciesCombustionModelDB.getThermalDiffusivities(db=self._db, region=self._rname)
 
            elif diff_model == 'MaxwellStefanFourier':
                if sim_type in ('RAS', 'LES'):
                    laminar_block['model'] = 'nonUnityLewisEddyDiffusivity'
                    laminar_block['Prt'] = TurbulenceModelsDB.getEnergyPrandtlNumber()
                    laminar_block['Sct'] = TurbulenceModelsDB.getTurbulentSchmidtNumber()
                else:
                    laminar_block['model'] = 'MaxwellStefanFourier'
                laminar_block['D'] = SpeciesCombustionModelDB.getBinaryPairDiffusivities(db=self._db, region=self._rname)
                if soret:
                    laminar_block['DT'] = SpeciesCombustionModelDB.getThermalDiffusivities(db=self._db, region=self._rname)
        elif self._region_is_multicomponent():
            # A region carrying a multicomponent mixture material must never get a
            # single-component transport model even when the species-transport
            # workflow/enabled flags are unset — the solver aborts with
            # "eddyDiffusivity supports single component systems only". Emit a
            # multicomponent-valid model by construction.
            if sim_type == "laminar":
                laminar_block['model'] = 'unityLewisFourier'
            else:
                laminar_block['model'] = 'unityLewisEddyDiffusivity'
                laminar_block['Prt'] = TurbulenceModelsDB.getEnergyPrandtlNumber()
                laminar_block['Sct'] = TurbulenceModelsDB.getTurbulentSchmidtNumber()
        else:
            if sim_type == "laminar":
                laminar_block['model'] = 'Fourier'
            else:
                laminar_block['model'] = 'eddyDiffusivity'
                laminar_block['Prt'] = 0.85

        self._data = {
            'simulationType': sim_type,
            sim_type: laminar_block
        }

        return self
