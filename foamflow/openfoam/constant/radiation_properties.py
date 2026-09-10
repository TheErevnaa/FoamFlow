#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Generate constant/radiationProperties for v13 radiation models.

Supports P1, fvDOM, viewFactor, opaqueSolid, and none radiation models.
The format is compatible with OpenFOAM Foundation v13.
"""

import os
import tempfile

from foamflow.coredb.coredb import CoreDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.openfoam.file_system import FileSystem
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile


def _parse_raw_foam_dict(raw_text: str) -> dict:
    """Parse a raw OpenFOAM dictionary fragment into a Python dict."""
    from PyFoam.RunDictionary.ParsedParameterFile import ParsedParameterFile
    fd, tmp = tempfile.mkstemp(suffix='.foam', prefix='foamflow_raw_')
    try:
        with os.fdopen(fd, 'w') as f:
            f.write('FoamFile { version 2.0; format ascii; '
                    'class dictionary; object raw; }\n')
            content = raw_text.strip()
            if content.startswith('{') and content.endswith('}'):
                content = content[1:-1]
            f.write(content + '\n')
        try:
            parsed = ParsedParameterFile(tmp)
        except Exception as exc:
            raise ValueError(f"Invalid raw OpenFOAM dictionary: {exc}") from exc
        return dict(parsed.content)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _lookUpTableFileNameCoeff(db, xpath: str) -> dict:
    """The `lookUpTableFileName` entry, or nothing at all when it is unset.

    v13 guards this keyword with `dict.found` (greyMean.C:90) and then reads it
    as a **word**, so an empty quoted string is a fatal IO error before the
    first time step, and omitting the keyword is v13's own optionality
    contract. Surrounding quotes are stripped first: projects migrated before
    this was corrected carry the literal two-character value `""` in the DB
    leaf (finding FF-0048).
    """
    raw = (db.getValue(xpath + '/lookUpTableFileName') or '').strip().strip('"')
    return {'lookUpTableFileName': f'"{raw}"'} if raw else {}

RADIATION_MODELS = {
    'off': 'noRadiation',
    'p1': 'P1',
    'fvdom': 'fvDOM',
    'viewfactor': 'viewFactor',
    'opaqueSolid': 'opaqueSolid',
}

# OpenFOAM 13 absorptionEmissionModel type names — the v8-style
# "<name>AbsorptionEmission" suffix was dropped (solver valid types are
# binary/constant/greyMean/greyMeanCombustion/none/wideBand). The paired coeff
# blocks are likewise "<name>Coeffs" (e.g. greyMeanCombustionCoeffs).
ABSORPTION_EMISSION_MODELS = {
    'none': 'none',
    'constant': 'constant',
    'greyMean': 'greyMean',
    'greyMeanCombustion': 'greyMeanCombustion',
    'wideBand': 'wideBand',
    'wideBandCombustion': 'wideBandCombustion',
    'binary': 'binary',
    # Registered by liblagrangianParcel.so, and linkedByDefault ONLY in
    # incompressibleDenseParticleFluid -- so unlike its siblings it needs an
    # active Lagrangian cloud. The dialog gates the item on DPM being enabled.
    'cloud': 'cloud',
}

SCATTER_MODELS = {
    # OpenFOAM 13 scatterModel TypeNames are (cloud constant none) — the C++
    # classes are noScatter/constantScatter/cloudScatter but the *registered*
    # names carry no suffix (constantScatter.H:73 `TypeName("constant")`), and
    # scatterModelNew.C aborts with "Unknown scatterModel type" on anything else.
    'none': 'none',
    'constant': 'constant',
    'cloud': 'cloud',
}

SOOT_MODELS = {
    # v13 dropped the v8 suffixes: soot valid types are (mixtureFraction none).
    'none': 'none',
    'mixtureFraction': 'mixtureFraction',
}

# Built-in greyMeanCombustion per-species absorption coefficients (physical
# constants from the OF13 smallPoolFire tutorials), keyed by OpenFOAM specie
# name. Emitted for whichever of these species the region's mixture contains —
# mirrors the BUILTIN_LIQUID_CLASSES approach (no per-material schema needed).
GREY_MEAN_COMBUSTION_ABSORPTION = {
    'CO2': {'Tcommon': 200, 'invTemp': 'true', 'Tlow': 200, 'Thigh': 2500,
            'loTcoeffs': [0, 0, 0, 0, 0, 0],
            'hiTcoeffs': [18.741, -121.31e3, 273.5e6, -194.05e9, 56.31e12, -5.8169e15]},
    'H2O': {'Tcommon': 200, 'invTemp': 'true', 'Tlow': 200, 'Thigh': 2500,
            'loTcoeffs': [0, 0, 0, 0, 0, 0],
            'hiTcoeffs': [-0.23093, -1.1239e3, 9.4153e6, -2.99885e9, 0.51382e12, -1.868e10]},
    'CH4': {'Tcommon': 200, 'invTemp': 'false', 'Tlow': 200, 'Thigh': 2500,
            'loTcoeffs': [0, 0, 0, 0, 0, 0],
            'hiTcoeffs': [6.6334, -0.0035686, 1.6682e-8, 2.5611e-10, -2.6558e-14, 0]},
    'O2': {'Tcommon': 200, 'invTemp': 'true', 'Tlow': 200, 'Thigh': 2500,
           'loTcoeffs': [0, 0, 0, 0, 0, 0],
           'hiTcoeffs': [0.1, 0, 0, 0, 0, 0]},
    'N2': {'Tcommon': 200, 'invTemp': 'true', 'Tlow': 200, 'Thigh': 2500,
           'loTcoeffs': [0, 0, 0, 0, 0, 0],
           'hiTcoeffs': [0.1, 0, 0, 0, 0, 0]},
}


class RadiationProperties(DictionaryFile):
    """Generate constant/radiationProperties.

    Supports P1, fvDOM, viewFactor, opaqueSolid, and none models with
    configurable absorption/emission, scattering, and soot submodels.
    """

    def __init__(self, rname: str):
        super().__init__(FileSystem.caseRoot(),
                         self.constantLocation(rname), 'radiationProperties')
        self._rname = rname
        self._db = CoreDB()

    def _region_is_solid(self) -> bool:
        """True when the region's assigned material is a solid phase."""
        try:
            from foamflow.coredb.region_db import RegionDB
            from foamflow.coredb.material_db import MaterialDB
            from foamflow.base.material.material import Phase
            mid = RegionDB.getMaterial(self._rname)
            return mid is not None and MaterialDB.getPhase(mid) == Phase.SOLID
        except Exception:
            return False

    def _mixture_species_names(self):
        """OpenFOAM specie names of the region's assigned mixture ([] if none)."""
        try:
            from foamflow.coredb.region_db import RegionDB
            from foamflow.coredb.material_db import MaterialDB
            mid = RegionDB.getMaterial(self._rname)
            if mid is None:
                return []
            return list(MaterialDB.getSpecies(mid).values())
        except Exception:
            return []

    @staticmethod
    def _activeCloudNames() -> list:
        """Names of the active DPM clouds, for the cloud* radiation sub-models.

        Three places need this -- cloud scatter, cloud absorptionEmission, and
        the cloud half of `binary` -- and all three abort with "keyword
        cloudNames is undefined" without it. Derived rather than typed so they
        cannot disagree with the DPM setup.
        """
        try:
            from foamflow.base.model.DPM_model import DPMModelManager
            props = DPMModelManager.properties()
            if props.enabled:
                clouds = [c for c in props.clouds if c.name]
                # CaseGenerator intentionally preserves Foundation-v13's
                # legacy filename for a single pre-v13 cloud:
                # constant/cloudProperties. OpenFOAM derives the registered
                # object name from that filename, so the runtime cloud is
                # `cloud`, regardless of the GUI label (e.g. reactingCloud1).
                # Multi-cloud and v13-Lagrangian writers use named files and
                # retain their configured names.
                if (len(clouds) == 1
                        and getattr(clouds[0], 'framework', '') != 'v13Lagrangian'):
                    return ['cloud']
                return [c.name for c in clouds]
        except (ImportError, LookupError, AttributeError, ValueError, TypeError):
            pass  # no DPM model configured -> empty cloudNames
        return []

    def _mergeConstantCoeffs(self, values: dict):
        """Merge into constantCoeffs instead of replacing it.

        absorptionEmissionModel and scatterModel both register a type called
        `constant`, and both resolve their coefficients with
        optionalSubDict(modelType + "Coeffs") -- absorptionEmissionModelNew.C:58
        and scatterModelNew.C:58. So the two models READ THE SAME
        constantCoeffs block. Assigning it twice made the scatter keys replace
        the absorption keys, and v13 then aborted on the missing absorptivity.
        Extra keys in an OpenFOAM dictionary are harmless, so the union is the
        correct emission (finding RAD-C-07).
        """
        block = self._data.setdefault('constantCoeffs', {})
        block.update(values)
        return block

    def _buildWideBandCoeffs(self, xpath: str, model: str) -> dict:
        """Build the wideBand band structure.

        v13 counts bands by iterating the SUB-DICTIONARIES of the coeffs block
        and reads `bandLimits` inside each (wideBand.C:75-105). There is no
        `bands` keyword and no `species` keyword; emitting them produced
        nBands_ == 0, so the model was selected but inert -- a silent
        wrong-physics pass (finding RAD-C-10).

        Unlike greyMean there is no built-in band data to fall back on: no v13
        tutorial uses wideBand, so any table this code invented would be
        fabricated physics. The raw band dictionary is therefore mandatory and
        its absence fails loudly rather than emitting an inert model.
        """
        raw = (self._db.getValue(xpath + '/rawCoeffs') or '').strip()
        if not raw:
            raise ValueError(
                f'{model} needs a band dictionary. OpenFOAM v13 builds its '
                f'bands from the sub-dictionaries of {model}Coeffs, each '
                f'carrying bandLimits and one sub-dictionary per specie'
                + (' plus EhrrCoeff' if model.endswith('Combustion') else '')
                + '. Enter it in the Radiation dialog under "Raw Coefficients '
                  '(wideBand)"; there is no default because no OpenFOAM v13 '
                  'tutorial ships wideBand data to derive one from.')
        coeffs = _parse_raw_foam_dict(raw)
        bands = {k: v for k, v in coeffs.items() if isinstance(v, dict)}
        if not bands:
            raise ValueError(
                f'{model} band dictionary defines no bands. v13 counts bands '
                f'by iterating sub-dictionaries, so a flat list of keys yields '
                f'zero bands and the model does nothing.')
        for name, band in bands.items():
            if 'bandLimits' not in band:
                raise ValueError(
                    f'{model} band {name!r} has no bandLimits; '
                    f'wideBand.C:81 reads it without a default.')
            if model.endswith('Combustion') and 'EhrrCoeff' not in band:
                raise ValueError(
                    f'{model} band {name!r} has no EhrrCoeff; '
                    f'wideBandCombustion.C:67 reads it per band.')
        return coeffs

    def build(self):
        if self._data is not None:
            return self

        model_key = ModelsDB.getRadiationModel().value

        # multiRegion CHT: a solid region uses the `opaqueSolid` model (boundary-
        # only participation) regardless of the global fluid model, with its own
        # constant absorption defaults (reverseBurner solid: 0 / 0.1 / 0). The
        # global fvDOM/P1 + gas absorption apply only to fluid regions.
        if model_key != 'off' and self._region_is_solid():
            self._data = {
                'radiation': 'on',
                'radiationModel': 'opaqueSolid',
                'absorptionEmissionModel': 'constant',
                'constantCoeffs': {'absorptivity': 0, 'emissivity': 0.1, 'E': 0},
                'scatterModel': 'none',
                'sootModel': 'none',
            }
            return self

        model_name = RADIATION_MODELS.get(model_key, 'noRadiation')

        self._data = {
            'radiation': 'on' if model_key != 'off' else 'off',
            'radiationModel': model_name,
        }

        if model_key == 'off':
            return self

        # Global radiation solver frequency (GUI: Radiation dialog "Solver Frequency")
        try:
            solver_freq = int(self._db.getValue(ModelsDB.RADIATION_MODELS_XPATH + '/solverFreq') or 1)
        except (LookupError, ValueError, TypeError):
            solver_freq = 1
        self._data['solverFreq'] = max(1, solver_freq)

        # 1. fvDOM solver parameters. nPhi and nTheta are MANDATORY in v13
        # (fvDOM.C:290-291 coeffs_.lookup<label>); tolerance and maxIter have
        # defaults but are written explicitly so the case is self-describing.
        # There is deliberately no writeExplicitIntensityFields here: that
        # keyword belongs to OpenFOAM.com, and Foundation v13 has no such read
        # anywhere in its tree (finding RAD-C-03).
        if model_key == 'fvdom':
            params = ModelsDB.getFvDOMParams()
            self._data['fvDOMCoeffs'] = {
                'nPhi': params.get('nPhi', 2),
                'nTheta': params.get('nTheta', 2),
                'maxIter': params.get('maxIter', 10),
                'tolerance': params.get('tolerance', 0.001),
            }

        # 1b. viewFactor coefficients. Both keys are read WITHOUT a default by
        # viewFactor::initialise(), which both constructors call
        # (viewFactor.C:198, :223, :289, :347), so omitting the block aborts the
        # run with "keyword smoothing is undefined" (finding RAD-C-05).
        if model_key == 'viewfactor':
            self._data['viewFactorCoeffs'] = {
                'smoothing': ModelsDB.getViewFactorSmoothing(),
                'constantEmissivity': ModelsDB.getViewFactorConstantEmissivity(),
            }

        # 2. Opaque Solid has no submodels or coeffs
        if model_key == 'opaqueSolid':
            return self

        # 3. Absorption / Emission Submodel Block
        abs_params = ModelsDB.getAbsorptionParams()
        abs_model = abs_params.get('model', 'none')
        abs_foam_name = ABSORPTION_EMISSION_MODELS.get(abs_model, 'noAbsorptionEmission')
        
        self._data['absorptionEmissionModel'] = abs_foam_name

        if abs_model == 'constant':
            self._mergeConstantCoeffs({
                'absorptivity': abs_params.get('absorptivity', 0.5),
                'emissivity': abs_params.get('emissivity', 0.5),
                'E': abs_params.get('E', 0.0),
            })
        elif abs_model == 'greyMean':
            # greyMean discovers its species by iterating the SUB-DICTIONARIES
            # of greyMeanCoeffs (greyMean.C:76-87 skips anything that is not a
            # dict). A `species (CO2 H2O)` word list is therefore invisible to
            # v13, the model constructs with zero species, absorption is
            # identically zero, and the run completes with wrong physics and no
            # error. Emit one absorption-coefficient sub-dict per specie
            # instead (finding RAD-C-08).
            grey_mean_xpath = ModelsDB.RADIATION_MODELS_XPATH + '/absorptionEmission/greyMean'
            gm_coeffs = _lookUpTableFileNameCoeff(self._db, grey_mean_xpath)
            for name in self._mixture_species_names():
                if name in GREY_MEAN_COMBUSTION_ABSORPTION:
                    gm_coeffs[name] = GREY_MEAN_COMBUSTION_ABSORPTION[name]
            raw_coeffs = (self._db.getValue(grey_mean_xpath + '/rawCoeffs') or '').strip()
            if raw_coeffs:
                gm_coeffs.update(_parse_raw_foam_dict(raw_coeffs))
            self._data['greyMeanCoeffs'] = gm_coeffs
        elif abs_model == 'wideBand':
            self._data['wideBandCoeffs'] = self._buildWideBandCoeffs(
                ModelsDB.RADIATION_MODELS_XPATH + '/absorptionEmission/wideBand',
                'wideBand')
        elif abs_model == 'greyMeanCombustion':
            gmc_xpath = ModelsDB.RADIATION_MODELS_XPATH + '/absorptionEmission/greyMean'
            gmc_coeffs = _lookUpTableFileNameCoeff(self._db, gmc_xpath)
            gmc_coeffs['EhrrCoeff'] = float(
                self._db.getValue(gmc_xpath + '/EhrrCoeff')
                if self._db.exists(gmc_xpath + '/EhrrCoeff') else 0.5)
            # Built-in per-species absorption blocks for whichever tutorial species
            # the region's mixture contains (CO2/H2O/CH4/O2/N2).
            for name in self._mixture_species_names():
                if name in GREY_MEAN_COMBUSTION_ABSORPTION:
                    gmc_coeffs[name] = GREY_MEAN_COMBUSTION_ABSORPTION[name]
            raw_coeffs = (self._db.getValue(gmc_xpath + '/rawCoeffs') or '').strip()
            if raw_coeffs:
                gmc_coeffs.update(_parse_raw_foam_dict(raw_coeffs))
            self._data['greyMeanCombustionCoeffs'] = gmc_coeffs
            # Both smallPoolFire tutorials also carry a top-level constantCoeffs.
            self._mergeConstantCoeffs(
                {'absorptivity': 0.01, 'emissivity': 0.01, 'E': 0})
        elif abs_model == 'wideBandCombustion':
            self._data['wideBandCombustionCoeffs'] = self._buildWideBandCoeffs(
                ModelsDB.RADIATION_MODELS_XPATH + '/absorptionEmission/wideBand',
                'wideBandCombustion')
        elif abs_model == 'binary':
            # v13 binary: two nested absorptionEmission sub-models (gas constant
            # + Lagrangian cloud in simplifiedSiwek). Cloud names are derived
            # from the active DPM clouds, same as the cloud scatter model.
            bin_xpath = ModelsDB.RADIATION_MODELS_XPATH + '/absorptionEmission/binary'

            def _bin_value(leaf, default):
                try:
                    return self._db.getValue(f'{bin_xpath}/{leaf}') or default
                except (LookupError, ValueError, TypeError):
                    return default

            def _bin_sub(model):
                if model == 'cloud':
                    return {'absorptionEmissionModel': 'cloud',
                            'cloudCoeffs': {
                                'cloudNames': self._activeCloudNames()}}
                return {'absorptionEmissionModel': 'constant',
                        'constantCoeffs': {
                            'absorptivity': float(_bin_value('absorptivity', '0.5')),
                            'emissivity': float(_bin_value('emissivity', '0.5')),
                            'E': float(_bin_value('E', '0')),
                        }}

            self._data['binaryCoeffs'] = {
                'model1': _bin_sub(_bin_value('model1', 'constant')),
                'model2': _bin_sub(_bin_value('model2', 'cloud')),
            }
        elif abs_model == 'cloud':
            # cloudAbsorptionEmission needs the participating cloud names, the
            # same way cloud SCATTER does ("keyword cloudNames is undefined"
            # otherwise). Derived from the active DPM clouds rather than typed,
            # so the two cannot disagree.
            self._data['cloudCoeffs'] = {'cloudNames': self._activeCloudNames()}
        elif abs_model == 'expertRaw':
            raw_dict = self._db.getValue(ModelsDB.RADIATION_MODELS_XPATH + '/absorptionEmission/expertRaw') or ''
            if raw_dict.strip():
                self._data.update(_parse_raw_foam_dict(raw_dict))

        # 4. Scattering Submodel Block
        scatter_params = ModelsDB.getScatterModel()
        sc_model = scatter_params.get('model', 'none')
        sc_foam_name = SCATTER_MODELS.get(sc_model, 'none')

        self._data['scatterModel'] = sc_foam_name
        if sc_model == 'constant':
            # scatterModelNew.C reads `<typeName>Coeffs`, so the block is named
            # after the registered type ('constant'), not the C++ class. Both
            # sigma and C are mandatory lookups in constantScatter.C:52-53 —
            # omitting C is a FatalIOError, so it is always written. C is the
            # linear-anisotropy factor of sigmaEff = sigma*(3 - C); 0 is
            # isotropic scattering.
            self._mergeConstantCoeffs({
                'sigma': scatter_params.get('sigma', 0.0),
                'C': scatter_params.get('C', 0.0),
            })
        elif sc_model == 'cloud':
            # OF13 cloud scatter requires the participating cloud names
            # ("keyword cloudNames is undefined" otherwise). Derive them from
            # the active DPM clouds (e.g. coalCloud/limestoneCloud in
            # simplifiedSiwek).
            self._data['cloudCoeffs'] = {'cloudNames': self._activeCloudNames()}

        elif sc_model == 'expertRaw':
            # Applied only when it is the selected model, matching the
            # absorptionEmission branch above. It used to be applied whenever
            # the field was non-empty, so a raw dictionary silently overrode a
            # scatter model the user had explicitly chosen -- with no way to see
            # which had won short of reading the generated case.
            scatter_raw = ''
            try:
                scatter_raw = (self._db.getValue(
                    ModelsDB.RADIATION_MODELS_XPATH + '/scatter/expertRaw') or '').strip()
            except LookupError:
                pass
            if scatter_raw:
                self._data.update(_parse_raw_foam_dict(scatter_raw))

        # 5. Soot Submodel Block — v13 type name `mixtureFraction` + coeff block
        # `mixtureFractionCoeffs { nuSoot; Wsoot }` (smallPoolFire2D uses
        # nuSoot 0.055 / Wsoot 12); the v8 `mixtureFractionSoot*` names are invalid.
        soot_model = ModelsDB.getSootModel()
        soot_foam_name = SOOT_MODELS.get(soot_model, 'none')

        self._data['sootModel'] = soot_foam_name
        if soot_model == 'mixtureFraction':
            soot_xpath = ModelsDB.RADIATION_MODELS_XPATH + '/soot/mixtureFraction'
            self._data['mixtureFractionCoeffs'] = {
                'nuSoot': self._db.getValue(soot_xpath + '/nuSoot') if self._db.exists(soot_xpath + '/nuSoot') else '0.055',
                'Wsoot': self._db.getValue(soot_xpath + '/Wsoot') if self._db.exists(soot_xpath + '/Wsoot') else '12',
            }

        # 6. Solar Load (FOAMFlow solar-load approximation layer)
        if ModelsDB.getSolarLoadEnabled():
            solar_params = ModelsDB.getSolarLoadParams()
            sun_val = solar_params.get('sunVector', '(0 0 -1)')
            if solar_params.get('sunMode') == 'dateTimeLocation':
                from foamflow.services.solar_load_service import SolarLoadService
                s_vec, _, _ = SolarLoadService.calculate_sun_position(
                    solar_params.get('latitude', 0.0),
                    solar_params.get('longitude', 0.0),
                    solar_params.get('timezone', 0.0),
                    solar_params.get('date', '2026-06-01'),
                    solar_params.get('time', '12:00:00')
                )
                sun_val = f"({s_vec[0]} {s_vec[1]} {s_vec[2]})"
            self._data['solarLoad'] = {
                'sunDirection': sun_val,
                'DNI': solar_params.get('DNI', 800.0),
                'DHI': solar_params.get('DHI', 100.0),
                'albedo': solar_params.get('albedo', 0.2),
            }

        return self
