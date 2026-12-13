#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Generate constant/radiationProperties for v13 radiation models.

Supports P1, fvDOM, viewFactor, opaqueSolid, and none radiation models.
The format is compatible with OpenFOAM Foundation v13.
"""

import os; from foamflow.openfoam.generation_report import writer_fault
import re
import tempfile

from foamflow.coredb.coredb import requireResolved
from foamflow.coredb.coredb_reader import CoreDBReader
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

# FF-0108. `off` used to map to `noRadiation`, which is the C++ class
# name and not a registered type: `noRadiation.H:59` declares
# `TypeName("none")`, and the compiled radiationModel table holds
# exactly P1, fvDOM, none, opaqueSolid, viewFactor.
# `radiationModelNew.C` reads constant/radiationProperties MUST_READ
# and FatalIOErrors on an unknown type, so the old value was fatal on
# any path that opened the file. Nothing opens it today -- the only
# v13 construction site is the radiation fvModel, and fv_models_
# constant.py:199 gates that on the same isRadiationModelOn() that
# suppresses this branch -- which is why nothing has ever crashed on
# it, and why a static check was the only instrument that could find
# it.
RADIATION_MODELS = {
    'off': 'none',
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

_FORMULA_MARKUP = re.compile('<[^>]+>')


def plainChemicalFormula(formula) -> str:
    """`H<sub>2</sub>O` -> `H2O`.

    FF-0067. `resources/materials.csv` stores water's formula with the
    subscript markup the Materials page renders, and water is the only one of
    its 21 rows that carries any -- in both its liquid and its vapour row. A
    formula lookup that did not strip it would have rescued CH4, O2, N2 and
    CO2 and left H2O behind: half of what a hydrocarbon flame radiates
    through, and half of what this entry's runtime proof measured.
    """
    return _FORMULA_MARKUP.sub('', formula or '').strip()


def greyMeanAbsorptionKey(name, formula) -> str:
    """The GREY_MEAN_COMBUSTION_ABSORPTION key this specie is carried by, or ''.

    FF-0067. ONE function, because the writer below and the guard in
    `CaseGenerator._validate` that refuses a generate it cannot carry have to
    agree by construction. A guard that says the block will be empty while the
    writer fills it, or the reverse, is the next defect.

    The NAME is tried first, so a mixture already called `CO2`/`H2O` -- which
    is what FF-0042 tells the user to do one model over, and what five of the
    six grey-mean review packs in the corpus have -- keeps matching even when
    its chemicalFormula leaf is blank.
    """
    if name in GREY_MEAN_COMBUSTION_ABSORPTION:
        return name
    plain = plainChemicalFormula(formula)
    return plain if plain in GREY_MEAN_COMBUSTION_ABSORPTION else ''


class RadiationProperties(DictionaryFile):
    """Generate constant/radiationProperties.

    Supports P1, fvDOM, viewFactor, opaqueSolid, and none models with
    configurable absorption/emission, scattering, and soot submodels.
    """

    def __init__(self, rname: str):
        super().__init__(FileSystem.caseRoot(),
                         self.constantLocation(rname), 'radiationProperties')
        self._rname = rname
        # FF-0114, as in combustion_properties_xi.
        self._db = CoreDBReader()

    def _region_is_solid(self) -> bool:
        """True when the region's assigned material is a solid phase."""
        try:
            from foamflow.coredb.region_db import RegionDB
            from foamflow.coredb.material_db import MaterialDB
            from foamflow.base.material.material import Phase
            mid = RegionDB.getMaterial(self._rname)
            return mid is not None and MaterialDB.getPhase(mid) == Phase.SOLID
        except Exception as exc:
            writer_fault('radiation_properties._region_is_solid', exc); return False

    def _mixture_species_names(self):
        """OpenFOAM specie names of the region's assigned mixture ([] if none)."""
        try:
            from foamflow.coredb.region_db import RegionDB
            from foamflow.coredb.material_db import MaterialDB
            mid = RegionDB.getMaterial(self._rname)
            if mid is None:
                return []
            return list(MaterialDB.getSpecies(mid).values())
        except Exception as exc:
            writer_fault('radiation_properties._mixture_species_names', exc); return []

    def _mixture_species_formulae(self):
        """{<specie name>: <chemicalFormula>} for the region's mixture.

        FF-0067. Separate from `_mixture_species_names` on purpose: a formula
        leaf that cannot be read must cost that specie its absorption data and
        nothing else. Folding the two together would have let one unreadable
        leaf empty the species list itself, which is a bigger loss than the
        one this is here to stop.
        """
        formulae = {}
        try:
            from foamflow.coredb.region_db import RegionDB
            from foamflow.coredb.material_db import MaterialDB
            mid = RegionDB.getMaterial(self._rname)
            if mid is None:
                return formulae
            species = MaterialDB.getSpecies(mid)
        except Exception as exc:
            writer_fault('radiation_properties._mixture_species_formulae', exc); return formulae
        for sid, name in species.items():
            try:
                formulae[name] = MaterialDB.getChemicalFormula(sid)
            except Exception as exc:
                writer_fault('radiation_properties._mixture_species_formulae', exc); continue
        return formulae

    def _greyMeanSpeciesCoeffs(self) -> dict:
        """Built-in absorption sub-dicts for the region's mixture, keyed by
        the name v13 will see in the case.

        FF-0067. Both grey-mean branches used to test the specie NAME against
        GREY_MEAN_COMBUSTION_ABSORPTION, whose five keys are chemical
        FORMULAE. A GUI-authored mixture names its species after its materials
        and `resources/materials.csv` names those in English -- `oxygen`,
        `waterVapor`, `methane` -- so the intersection was empty, the block
        went out with no sub-dictionaries at all, and v13 accepted it:
        `greyMean.C:76-87` counts sub-dicts and never checks that it found
        any, so `aCont` accumulates over an empty table and absorption is
        identically zero. The run completes, exits 0 and says nothing.

        The LOOKUP is resolved through the chemical formula. The KEY is not:
        v13 matches these keys against the mixture, and the species list in
        `thermophysicalProperties` is written from the same
        `getSpecies().values()` (`thermophysical_properties.py:245-273`). A
        sub-dict named `H2O` beside a thermo that only knows `waterVapor`
        would be a different defect standing where this one was.

        Driven by `_mixture_species_names`, so the seam the existing radiation
        tests patch still decides which species are present.
        """
        formulae = self._mixture_species_formulae()
        coeffs = {}
        for name in self._mixture_species_names():
            key = greyMeanAbsorptionKey(name, formulae.get(name, ''))
            if key:
                coeffs[name] = GREY_MEAN_COMBUSTION_ABSORPTION[key]
        return coeffs

    @staticmethod
    def _activeCloudNames(rname=None) -> list:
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
                # FF-0889: only legacy (parcel) clouds; a v13 Lagrangian cloud is no
                # parcelCloud, so lookupObject<parcelCloud> (cloudAbsorptionEmission.C:88)
                # aborts on its name. With `rname`, only the clouds this region carries
                # (the generator's file rule, case_generator.py legacy_clouds_in_region).
                from foamflow.openfoam.lagrangian.cloud_placement import is_v13_cloud, legacy_clouds_in_region
                clouds = [c for c in props.clouds if c.name and not is_v13_cloud(c)]
                if rname is not None:
                    clouds = legacy_clouds_in_region(clouds, rname, CoreDBReader().getRegions())
                # CaseGenerator intentionally preserves Foundation-v13's
                # legacy filename for a single pre-v13 cloud:
                # constant/cloudProperties. OpenFOAM derives the registered
                # object name from that filename, so the runtime cloud is
                # `cloud`, regardless of the GUI label (e.g. reactingCloud1).
                # Multi-cloud and v13-Lagrangian writers use named files and
                # retain their configured names.
                if len(clouds) == 1:
                    return ['cloud']
                return [c.name for c in clouds]
        except (ImportError, LookupError, AttributeError, ValueError, TypeError):
            pass  # no DPM model configured -> empty cloudNames
        return []

    def _cloudNamesOrRefuse(self, what: str, kind: str) -> list:
        """FF-0889: the cloud names of this region, refused when there are none.

        v13 loops over cloudNames (cloudAbsorptionEmission.C:60,85-90,
        cloudScatter.C:60,88), so an empty list runs and the cloud contributes
        nothing, silently."""
        names = self._activeCloudNames(self._rname)
        if not names:
            raise ValueError(
                f"{what} needs an active Lagrangian (DPM) cloud carried by region "
                f"'{self._rname or 'region0'}'; with none, its cloud list would be empty and the "
                f"cloud would contribute nothing. OpenFOAM v13 Lagrangian (v13Lagrangian) clouds "
                f"are not supported by the radiation cloud models (they are not parcel clouds, "
                f"cloudAbsorptionEmission.C:88). Add a DPM cloud carried by this region, or choose "
                f"another {kind} model.")
        return names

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

    def _mergeRawDict(self, parsed: dict):
        """FA-A34-3: an expert raw dictionary is merged like the form path
        (_mergeConstantCoeffs): a `<type>Coeffs` block that is already present
        is united with the raw one, not replaced, because absorptionEmission
        and scatter `constant` read the same constantCoeffs
        (absorptionEmissionModelNew.C:58, scatterModelNew.C:58;
        constantAbsorptionEmission.C:59 looks up absorptivity)."""
        for key, value in (parsed or {}).items():
            old = self._data.get(key)
            if isinstance(old, dict) and isinstance(value, dict) and str(key).endswith('Coeffs'):
                merged = dict(old)
                merged.update(value)
                self._data[key] = merged
            else:
                self._data[key] = value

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
            self._data = {  # FA-RA-15: no `radiation on/off` key; OpenFOAM 13 reads none
                'radiationModel': 'opaqueSolid',
                'absorptionEmissionModel': 'constant',
                'constantCoeffs': {'absorptivity': 0, 'emissivity': 0.1, 'E': 0},
                'scatterModel': 'none',
                'sootModel': 'none',
            }
            return self

        # FF-0108. The default is unreachable -- RadiationModel has
        # exactly the five members this map keys -- but it named an
        # unconstructible type, so a sixth member arriving later
        # would have emitted one silently.
        model_name = RADIATION_MODELS.get(model_key, 'none')

        self._data = {  # FA-RA-15: radiationModel alone selects (radiationModelNew.C:49 reads only radiationModel; no `radiation` key is read)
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
            from foamflow.services.radiation_validation_service import fvdom_ray_divisions_for as _rays, mesh_solution_dimensions as _nD  # FA-A78-17, NEW-L9-2 (fvDOM.C:73-171)
            _rays(params.get('nPhi', 2), params.get('nTheta', 2), _nD(self._rname) or 3)  # both are written: v13 reads both in every case (fvDOM.C:290-291)
            self._data['fvDOMCoeffs'] = {
                'nPhi': params.get('nPhi', 2),
                'nTheta': params.get('nTheta', 2),
                'maxIter': params.get('maxIter', 50),
                'tolerance': params.get('tolerance', 0),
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
        _refuseCombustionSubmodel(abs_model, self._rname)  # FA-RA-14, RX2-011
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
            # FF-0067. Matched by specie name OR chemical formula, and keyed
            # by the name, in the one place both grey-mean branches share.
            gm_coeffs.update(self._greyMeanSpeciesCoeffs())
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
                requireResolved(self._db.getValue(gmc_xpath + '/EhrrCoeff'),
                                gmc_xpath + '/EhrrCoeff')
                if self._db.exists(gmc_xpath + '/EhrrCoeff') else 0.5)
            # Built-in per-species absorption blocks for whichever species of
            # the region's mixture have data (CO2/H2O/CH4/O2/N2), matched by
            # name or by chemical formula. FF-0067: this was two identical
            # loops, and one of them could have been corrected without the
            # other, which is the shape that put the defect here.
            gmc_coeffs.update(self._greyMeanSpeciesCoeffs())
            raw_coeffs = (self._db.getValue(gmc_xpath + '/rawCoeffs') or '').strip()
            if raw_coeffs:
                gmc_coeffs.update(_parse_raw_foam_dict(raw_coeffs))
            self._data['greyMeanCombustionCoeffs'] = gmc_coeffs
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
                    # AJ RD (P1-05). v13 reads cloudNames as a list and loops
                    # over it (cloudAbsorptionEmission.C:60,85), so an empty
                    # list is accepted and the cloud half absorbs nothing.
                    names = self._cloudNamesOrRefuse(
                        'Binary absorption/emission has a cloud sub-model', 'absorption/emission')
                    return {'absorptionEmissionModel': 'cloud',
                            'cloudCoeffs': {'cloudNames': names}}
                # AJ RD (P1-05). The constant half takes the coefficients the
                # Radiation dialog shows and saves (absorptionEmission/
                # constant/*). It used to read binary/*, which nothing writes,
                # so the displayed values never reached the case and the
                # writer emitted 0.5, 0.5 and 0 instead.
                return {'absorptionEmissionModel': 'constant',
                        'constantCoeffs': {
                            'absorptivity': float(abs_params.get('absorptivity', 0.5)),
                            'emissivity': float(abs_params.get('emissivity', 0.5)),
                            'E': float(abs_params.get('E', 0.0)),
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
            self._data['cloudCoeffs'] = {'cloudNames': self._cloudNamesOrRefuse(
                'Cloud absorption/emission', 'absorption/emission')}  # FF-0889: cloudAbsorptionEmission.C:60,85-90 absorbs nothing from an empty list
        elif abs_model == 'expertRaw':
            raw_dict = self._db.getValue(ModelsDB.RADIATION_MODELS_XPATH + '/absorptionEmission/expertRaw') or ''
            if raw_dict.strip():
                self._mergeRawDict(_parse_raw_foam_dict(raw_dict))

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
            names = self._cloudNamesOrRefuse('The cloud scatter model', 'scatter')  # FA-RA-7: cloudScatter.C:60,88 scatter only from the named clouds
            self._data['cloudCoeffs'] = {'cloudNames': names}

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
                self._mergeRawDict(_parse_raw_foam_dict(scatter_raw))

        # 5. Soot Submodel Block — v13 type name `mixtureFraction` + coeff block
        # `mixtureFractionCoeffs { nuSoot; Wsoot }` (smallPoolFire2D uses
        # nuSoot 0.055 / Wsoot 12); the v8 `mixtureFractionSoot*` names are invalid.
        soot_model = ModelsDB.getSootModel()
        _refuseCombustionSubmodel(soot_model, self._rname)  # FA-RA-14, RX2-011
        soot_foam_name = SOOT_MODELS.get(soot_model, 'none')

        self._data['sootModel'] = soot_foam_name
        if soot_model == 'mixtureFraction':
            soot_xpath = ModelsDB.RADIATION_MODELS_XPATH + '/soot/mixtureFraction'
            self._data['mixtureFractionCoeffs'] = {
                # FF-0114. These two are emitted with NO conversion, so
                # before the receiver fix a parameterised project wrote
                # `nuSoot $NUS;` into mixtureFractionCoeffs and the
                # dictionary still looked well-formed. That is worse
                # than the crash, so the refusal is explicit here.
                'nuSoot': requireResolved(
                    self._db.getValue(soot_xpath + '/nuSoot'),
                    soot_xpath + '/nuSoot')
                if self._db.exists(soot_xpath + '/nuSoot') else '0.055',
                'Wsoot': requireResolved(
                    self._db.getValue(soot_xpath + '/Wsoot'),
                    soot_xpath + '/Wsoot')
                if self._db.exists(soot_xpath + '/Wsoot') else '12',
            }

        # 6. Solar Load (FOAMFlow solar-load approximation layer)
        if ModelsDB.getSolarLoadEnabled():
            from foamflow.services.solar_load_service import SolarLoadService
            solar_params = ModelsDB.getSolarLoadParams()
            # AJ RD (P1-06, P1-07). Refuse, before anything is written, a solar
            # set-up that cannot be evaluated: an invalid date, time or place,
            # a sun below the horizon, a shadow method that is not
            # implemented, a model that cannot carry the flux.
            errors = SolarLoadService.solar_setup_errors(solar_params, model_key)
            if errors:
                raise ValueError('Solar load cannot be written: ' + ' '.join(errors))
            sun_val = solar_params.get('sunVector', '(0 0 -1)')
            if solar_params.get('sunMode') == 'dateTimeLocation':
                # Local clock time at the UTC offset, longitude east positive;
                # see SolarLoadService.calculate_sun_position.
                s_vec = SolarLoadService.resolve_sun_vector(solar_params)
                sun_val = f"({s_vec[0]} {s_vec[1]} {s_vec[2]})"
            self._data['solarLoad'] = {
                'sunDirection': sun_val,
                'DNI': solar_params.get('DNI', 800.0),
                'DHI': solar_params.get('DHI', 100.0),
                'albedo': solar_params.get('albedo', 0.2),
            }

        return self


    def _write(self, processorNo=None):
        """FF-0889 part 3 (owner decision 2026-12-02): the solarLoad block stays as a
        labelled FoamFlow record. No OpenFOAM v13 code reads it; the solar load is
        applied through the T and qr boundary conditions (solar_heat.py, radiation_qr.py)."""
        if not (self._data and 'solarLoad' in self._data):
            return super()._write(processorNo)
        from PyFoam.Basics.FoamFileGenerator import FoamFileGenerator
        text = re.sub(r'^(solarLoad\b)', lambda m: '// ' + SOLAR_LOAD_RECORD_NOTE + '\n' + m.group(1),
                      str(FoamFileGenerator(self._data, header=self._header)), count=1, flags=re.M)
        path = self.fullPath(processorNo)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)


SOLAR_LOAD_RECORD_NOTE = ('FoamFlow solar settings: applied through the T/qr boundary conditions, '
                          'not read by OpenFOAM v13.')


def _refuseCombustionSubmodel(choice, region=None):
    """FA-RA-14: a combustion radiation sub-model the case cannot build."""
    from foamflow.services.radiation_validation_service import combustion_radiation_problem
    problem = combustion_radiation_problem(choice, region)
    if problem:
        raise ValueError(problem)
