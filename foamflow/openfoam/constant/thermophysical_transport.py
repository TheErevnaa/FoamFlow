# -*- coding: utf-8 -*-
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile; from foamflow.openfoam.generation_report import writer_fault
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB
from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB, MIXTURE_AVERAGED_TRANSPORT_MODELS, THERMOPHYSICAL_TRANSPORT_MODELS, thermophysicalSimulationType  # FF-0087
from foamflow.openfoam.file_system import FileSystem

class ThermophysicalTransport(DictionaryFile):
    def __init__(self, rname: str):
        super().__init__(FileSystem.caseRoot(), self.constantLocation(rname), 'thermophysicalTransport')
        self._rname = rname
        self._db = CoreDBReader()

    def _soretTable(self) -> dict:
        """FA-RD-15: v13 Fickian reads DT, when present, as one Function2 per
        specie (Fickian.C:262-278), so an empty or partial `DT {}` fatals. A
        specie with no entered value gets 0 (a plain number is a Constant
        Function2, Function2New.C:71): no Soret flux for it."""
        from foamflow.coredb.material_db import MaterialDB
        from foamflow.coredb.region_db import RegionDB
        from foamflow.base.material.material import MaterialType
        dt = dict(SpeciesCombustionModelDB.getThermalDiffusivities(db=self._db, region=self._rname))
        try:
            mid = RegionDB.getMaterial(self._rname)
            if mid and MaterialDB.getType(mid) == MaterialType.MIXTURE:
                for name in MaterialDB.getSpecies(mid).values():
                    dt.setdefault(name, 0.0)
        except (LookupError, ValueError, TypeError, AttributeError):
            pass
        return dt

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
        except Exception as exc:
            writer_fault('thermophysical_transport._region_is_multicomponent', exc); return False

    def build(self):
        if self._data is not None:
            return self

        from foamflow.coredb.models_db import ModelsDB
        if ModelsDB.isFilmModelOn() and ModelsDB.getFilmParams().get('filmRegionName') == self._rname:
            sim_type = "laminar"
        else:
            # FF-0087. The mapping lives beside the three tables it selects
            # between, so the page that offers a model and the file that emits it
            # agree about which table applies. The film check above stays here: it
            # is per-region, and the dialog is not. (Seven lines, as the if/elif
            # ladder it replaces was, so no line below moves.)
            sim_type = thermophysicalSimulationType(TurbulenceModelsDB.getModel())


        laminar_block = {}
        
        # Resolve species transport configuration
        params = SpeciesCombustionModelDB.getSpeciesTransportParams(db=self._db)
        workflow = SpeciesCombustionModelDB.getWorkflowType(db=self._db); (workflow == 'premixedXi' or self._region_is_multicomponent()) or (params := dict(params, enabled=False), workflow := 'off')  # RV-X6-7: a pure-specie region (e.g. a CHT region) has no Fickian/MaxwellStefan (fluidThermoThermophysicalTransportModels.C:43-68); it takes the single-component default
        transport_mode = params.get('thermophysicalTransportMode', 'openfoamDefault')
        
        if transport_mode == 'explicit':
            # Use the explicit model from CoreDB
            explicit_model = params.get('thermophysicalTransportModel', 'unityLewisEddyDiffusivity'); self._refuseOutOfRegime(explicit_model, sim_type)  # FF-0087
            prt = params.get('Prt', 1)  # v13 unityLewisEddyDiffusivity.C:87-93
            sct = params.get('Sct', 0.7)
            
            laminar_block['model'] = explicit_model
            
            # Add Prt/Sct for turbulent models
            if sim_type in ('RAS', 'LES'):
                laminar_block['Prt'] = prt
                if explicit_model not in ('unityLewisEddyDiffusivity', 'eddyDiffusivity'):  # FA-RL6-7 / FF-0888: both read only Prt (unityLewisEddyDiffusivity.C:87-93, eddyDiffusivity.C:65)
                    laminar_block['Sct'] = sct
            
            # Add diffusion coefficients based on model type
            # FF-0140: removed a dead diffusionModel read; keyed off the model.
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
                                dm = self._dmFromMixture(mid, species_dict)  # DF-21: the Mass Diffusivity entered, no invented 1e-5
                    laminar_block['Dm'] = self._dmOrRefuse(dm)  # audit 25
                else:
                    laminar_block['D'] = self._pairsOrRefuse(SpeciesCombustionModelDB.getBinaryPairDiffusivities(db=self._db, region=self._rname))  # FF-0888
                if soret:
                    laminar_block['DT'] = self._soretTable()  # FA-RD-15
                    
            elif explicit_model == 'MaxwellStefanFourier':
                laminar_block['D'] = self._pairsOrRefuse(SpeciesCombustionModelDB.getBinaryPairDiffusivities(db=self._db, region=self._rname))  # FF-0888
                if soret:
                    laminar_block['DT'] = self._soretTable()  # FA-RD-15

        elif params.get('enabled') or workflow in ('nonReactingMulticomponent', 'reactingMulticomponent', 'premixedXi'):
            # Legacy/fallback: auto-select model based on diffusion model (for backward compatibility)
            diff_model = params.get('diffusionModel', 'FickianFourier')
            mix_coeff = params.get('mixtureDiffusionCoefficients', True)
            soret = params.get('thermalDiffusion', False)

            if diff_model == 'FickianFourier':
                if sim_type in ('RAS', 'LES'):
                    laminar_block['model'] = 'FickianEddyDiffusivity' if sim_type == 'RAS' else 'nonUnityLewisEddyDiffusivity'  # FF-0087: LES registers no Fickian member (fluidMulticomponentThermophysicalTransportModels.C:69); nonUnityLewisEddyDiffusivity reads Prt and Sct only
                    laminar_block['Prt'] = TurbulenceModelsDB.getEnergyPrandtlNumber()
                    laminar_block['Sct'] = TurbulenceModelsDB.getTurbulentSchmidtNumber()
                else:
                    laminar_block['model'] = 'FickianFourier'
                if (fickian := laminar_block['model'] in MIXTURE_AVERAGED_TRANSPORT_MODELS): laminar_block['mixtureDiffusionCoefficients'] = 'yes' if mix_coeff else 'no'  # FF-0087: mixtureDiffusionCoefficients/Dm/D are Fickian keywords (Fickian.C:170-197); under LES nothing reads them
                
                if fickian and mix_coeff:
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
                                dm = self._dmFromMixture(mid, species_dict)  # DF-21: the Mass Diffusivity entered, no invented 1e-5
                    laminar_block['Dm'] = self._dmOrRefuse(dm)  # audit 25
                elif fickian:
                    laminar_block['D'] = self._pairsOrRefuse(SpeciesCombustionModelDB.getBinaryPairDiffusivities(db=self._db, region=self._rname))  # RX1-011
                    
                if soret:
                    laminar_block['DT'] = self._soretTable()  # FA-RD-15
 
            elif diff_model == 'MaxwellStefanFourier':
                if sim_type in ('RAS', 'LES'):
                    laminar_block['model'] = 'nonUnityLewisEddyDiffusivity'
                    laminar_block['Prt'] = TurbulenceModelsDB.getEnergyPrandtlNumber()
                    laminar_block['Sct'] = TurbulenceModelsDB.getTurbulentSchmidtNumber()
                else:
                    laminar_block['model'] = 'MaxwellStefanFourier'
                    laminar_block['D'] = self._pairsOrRefuse(SpeciesCombustionModelDB.getBinaryPairDiffusivities(db=self._db, region=self._rname))  # RX1-011
                if soret and 'D' in laminar_block:
                    laminar_block['DT'] = self._soretTable()  # FA-RD-15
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
                laminar_block['Prt'] = TurbulenceModelsDB.getEnergyPrandtlNumber()  # FA-RL6-7: no Sct (unityLewisEddyDiffusivity.C:87-93)
        else:
            if sim_type == "laminar":
                laminar_block['model'] = 'Fourier' if __import__('foamflow.openfoam.validation.species_transport_rules', fromlist=['x']).laminar_writes_fourier(self._rname, self._db) else 'unityLewisFourier'  # FF-1119d: Fourier only when chosen; else the v13 default (laminarThermophysicalTransportModel.C:105-116), whose file the adapters do not write
            else:
                laminar_block['model'] = 'eddyDiffusivity'
                laminar_block['Prt'] = TurbulenceModelsDB.getEnergyPrandtlNumber()  # FA-A09-1 (eddyDiffusivity.C:65)

        self._data = {
            sim_type: laminar_block
        }

        return self

    # -- b25-salvage: FF-0087 re-landed from e9044cce, appended so that no
    # line the register cites moves.
    def _refuseOutOfRegime(self, explicit_model, sim_type):
        """FF-0087. v13 resolves `model` in the table registered for THIS
        regime and in no other, and writing this file is what removes the
        wrapper's absent-file fallback, so a name from another table is a
        dead run rather than a degraded one. The dialog offers only the models
        the current regime registers, so arriving here with a mismatch means
        the turbulence model was changed after the choice was stored. Refuse
        it: substituting a model the user did not choose, without saying so,
        is the other way to generate physics nobody asked for."""
        registered = THERMOPHYSICAL_TRANSPORT_MODELS[sim_type]
        if explicit_model not in registered:
            raise ValueError(
                f"Thermophysical transport model '{explicit_model}' is not "
                f"registered for simulationType '{sim_type}' "
                f"(region '{self._rname}'). OpenFOAM v13 registers "
                f"{', '.join(registered)} there. Open Models > Species / "
                f"Combustion and choose a model for the current turbulence "
                f"setting, or set Transport File Mode back to "
                f"'Use OpenFOAM Default'."
            )

    # -- RX1-011 (T8-S9), appended so that no line the register cites moves.
    def _pairsOrRefuse(self, pairs):
        """The binary-pair table of the non-explicit branch, refused when it
        lacks a pair. v13 Fickian (mixtureDiffusionCoefficients no) and
        MaxwellStefan read D for every pair, self pairs too (Fickian.C:204-239,
        fatal "Binary mass diffusion coefficient for pair ... not provided" at
        :238); an empty or partial `D { }` was written here while the explicit
        path refused it (validation/species_combustion_validator.py). One rule:
        validation/species_transport_rules.missing_binary_pairs."""
        from foamflow.coredb.material_db import MaterialDB
        from foamflow.coredb.region_db import RegionDB
        from foamflow.openfoam.validation.species_transport_rules import missing_binary_pairs
        try:
            names = list(MaterialDB.getSpecies(RegionDB.getMaterial(self._rname)).values())
        except (LookupError, ValueError, TypeError, AttributeError):
            return pairs
        missing = missing_binary_pairs(names, pairs)
        if missing:
            raise ValueError(
                f"Region '{self._rname}': the binary mass diffusion coefficients are missing for "
                f"{', '.join(missing)}. OpenFOAM v13 reads one for every species pair, self pairs too "
                f"(Fickian.C:204-239), and stops the run without it. Enter them in Models > Species / "
                f"Combustion, or use mixture-averaged coefficients (mixtureDiffusionCoefficients yes).")
        return pairs

    # -- GW.6 lane A, DF-21 (owner yes 2026-12-07), appended so that no line the register cites moves.
    def _dmFromMixture(self, mid, species_dict):
        """The Fickian ``Dm`` sub-dictionary when Models > Species / Combustion holds no per-specie table.

        v13 Fickian (mixtureDiffusionCoefficients yes) reads ``Dm`` as a sub-dictionary with one Function2 per
        specie (src/ThermophysicalTransportModels/fluid/laminar/Fickian/Fickian.C:172-193, the only "Dm" read in
        src) and stops without it. The per-specie ``transport { Dm }`` FoamFlow wrote into speciesThermo is read by
        nothing in v13. So the value the person enters as the mixture's Mass Diffusivity (Materials > mixture) is
        the one fed to Fickian, for every specie; this replaces an invented 1e-5 m2/s. Empty is refused with what
        to enter: the field has no v13 default.
        """
        from foamflow.coredb.material_db import MaterialDB
        try:
            value = (self._db.getValue(MaterialDB.getXPath(mid) + '/mixture/massDiffusivity') or '').strip()
        except (LookupError, TypeError, ValueError):
            value = ''
        if not value:
            name = ''
            try:
                name = self._db.getValue(MaterialDB.getXPath(mid) + '/name')
            except (LookupError, TypeError, ValueError):
                pass
            raise ValueError(
                f"Region '{self._rname}': Fickian diffusion with mixture-averaged coefficients reads a mass "
                f"diffusivity Dm for every specie (OpenFOAM v13 Fickian.C:172-193) and has no default. Enter the "
                f"Mass Diffusivity (m2/s) of the mixture '{name or mid}' in Materials, or enter per-specie values in "
                f"Models > Species / Combustion.")
        return {name: value for name in species_dict.values()}

    # -- owner 2026-12-08, v13 audit item 25: appended so that no line the register cites moves.
    def _dmOrRefuse(self, dm):
        """The per-specie Fickian ``Dm`` table, refused when a specie's value is empty.

        v13 Fickian (mixtureDiffusionCoefficients yes) reads one Function2 per specie from ``Dm`` with no default
        (src/ThermophysicalTransportModels/fluid/laminar/Fickian/Fickian.C:176-193). A table row without a value
        used to be written as an invented 1e-5 m2/s; now it is refused with what to enter.
        """
        if not isinstance(dm, dict):
            return dm
        missing = [name for name, value in dm.items() if value is None or str(value).strip() == '']
        if missing:
            raise ValueError(
                f"Region '{self._rname}': the mass diffusivity Dm is empty for {', '.join(missing)}. OpenFOAM v13 "
                f"Fickian reads Dm for every specie (Fickian.C:176-193) and has no default. Enter it in Models > "
                f"Species / Combustion (Diffusivity column), or clear the per-specie table to use the mixture's Mass "
                f"Diffusivity.")
        return dm
