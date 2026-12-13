# -*- coding: utf-8 -*-
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile
from foamflow.coredb.coredb import CoreDB, storedYamlText
from foamflow.coredb.region_db import RegionDB
from foamflow.openfoam.file_system import FileSystem
import foamflow.coredb.libdb as xml


# MOD-020: drag models derived from dispersedDragModel (the only ones that read
# swarmCorrection), v13 .../dragModels/*/ constructors; segregated and
# AttouFerschneider derive from dragModel directly.
_SWARM_DRAG_MODELS = {
    'Beetstra', 'Ergun', 'Gibilaro', 'GidaspowErgunWenYu',
    'GidaspowSchillerNaumann', 'IshiiZuber', 'Lain', 'SchillerNaumann',
    'SyamlalOBrien', 'Tenneti', 'TomiyamaAnalytic', 'TomiyamaCorrelated',
    'TomiyamaKataokaZunSakaguchi', 'WenYu', 'aerosolDrag', 'timeScaleFiltered'}
_SWARM_DRAG_WRAPPERS = {'TomiyamaAnalytic', 'timeScaleFiltered'}


# AUD-113: interfacial-model coefficients v13 reads with lookup (no default):
# Frank.C:55-57, Antal.C, Tomiyama wall lubrication, constantLiftCoefficient.C,
# constantVirtualMassCoefficient.C, Burns.C/Gosman.C, LopezDeBertodano.C,
# constantCoefficient turbulent dispersion. Everything else blank stays "not written".
REQUIRED_COEFFICIENTS = {
    ('wallLubrication', 'Frank'): ('Cwd', 'Cwc', 'p'),
    ('wallLubrication', 'Antal'): ('Cw1', 'Cw2'),
    ('wallLubrication', 'Tomiyama'): ('Cwd',),
    ('lift', 'constantCoefficient'): ('Cl',),
    ('virtualMass', 'constantCoefficient'): ('Cvm',),
    ('turbulentDispersion', 'Burns'): ('sigma',),
    ('turbulentDispersion', 'Gosman'): ('sigma',),
    ('turbulentDispersion', 'LopezDeBertodano'): ('Ctd',),
    ('turbulentDispersion', 'constantCoefficient'): ('Ctd',),
}


class MomentumTransfer(DictionaryFile):
    """Writer for constant/momentumTransfer in multiphase Euler-Euler cases."""

    def __init__(self, rname: str):
        super().__init__(
            FileSystem.caseRoot(),
            self.constantLocation(rname),
            'momentumTransfer'
        )
        self._rname = rname
        self._db = CoreDB()

    def build(self):
        if self._data is not None:
            return self

        primary = RegionDB.getMaterial(self._rname)
        secondaries = RegionDB.getSecondaryMaterials(self._rname)
        if len(secondaries) == 0:
            return self

        primary_name = self._material_phase_name(primary)
        phase_names = [primary_name]
        for mat_id in secondaries:
            phase_names.append(self._material_phase_name(mat_id))

        pairs = self._get_interaction_pairs(phase_names)
        self._pair_options = self._load_pair_options()
        # Authored pairs beyond the derived dispersed-in-primary set (an N-phase
        # all-pairs matrix such as mixerVessel2D: water_dispersedIn_oil,
        # oil_dispersedIn_mercury, ...). Appended in authored order so a case
        # that only authors derived pairs is unchanged.
        derived = set(pairs)
        for continuous, dispersed in self._pair_options:
            if ((dispersed, continuous) not in derived
                    and continuous in phase_names and dispersed in phase_names and not __import__('foamflow.openfoam.constant.euler_pairs', fromlist=['x']).has_no_diameter(self, dispersed, primary_name)):  # LWB-093
                pairs.append((dispersed, continuous))
        self._phase_names, self._discarded = list(phase_names), []  # FF-0065
        self._data = {
            'drag': self._build_interfacial_models("drag", "dragModel", "SchillerNaumann", pairs),
            'virtualMass': self._build_interfacial_models("virtualMass", "virtualMassModel", "none", pairs),
            'lift': self._build_interfacial_models("lift", "liftModel", "none", pairs),
            'wallLubrication': self._build_interfacial_models("wallLubrication", "wallLubricationModel", "none", pairs),
            'turbulentDispersion': self._build_interfacial_models("turbulentDispersion", "turbulentDispersionModel", "none", pairs),
        }

        self._add_segregated_drag(self._data['drag'], phase_names)
        self._refuseDiscardedModels()  # FF-0065: see _dispersedFiler
        # Clean up empty subdictionaries
        from foamflow.openfoam.backend import get_backend, OpenFoamBackend
        is_v13 = get_backend() == OpenFoamBackend.OPENFOAM_V13
        if not is_v13:
            for key in list(self._data.keys()):
                if not self._data[key]:
                    del self._data[key]

        self._apply_raw_override()

        return self

    def _add_segregated_drag(self, drag, phase_names):
        # Drag-blending 'segregated' (bubbleColumn / mixerVessel2D family): the drag
        # block carries a `blending segregated` selector plus a
        # `<dispersed>_segregatedWith_<continuous>` entry ({type segregated; m; n;}).
        # Authored structurally via the eulerEuler `dragBlending` element + per-pair
        # segregatedM/segregatedN options; emitted only when selected so
        # non-segregated cases are unaffected. Defaults (m 0.5, n 8) match the
        # bubbleColumn tutorial exactly.
        base = RegionDB.getXPath(self._rname) + '/phaseInteractions/interactionModels/eulerEuler'
        mode = self._db.getValue(base + '/dragBlending') if self._db.exists(base + '/dragBlending') else 'none'
        if mode != 'segregated' or not (drag or any(c == 'drag' for c, _a, _b in (self.__dict__.get('_discarded') or []))):  # LWB-095
            return
        # The `blending segregated` selector references a SEPARATE 'segregated'
        # blending PROFILE (aeratedStirredTankMRF: blending has default{linear} +
        # segregated{linear}). When the blending METHOD is itself 'segregated'
        # (damBreak4phase: blending { default { type segregated; } }) there is NO
        # such profile — the segregatedWith drag pairs inherit the default blending,
        # and emitting `blending segregated` makes OpenFOAM fail with
        # "keyword segregated is undefined in blending". Omit it in that case.
        _blend = self._db.getValue(base + '/blending/model') if self._db.exists(base + '/blending/model') else ''
        if _blend != 'segregated':
            # FA-A18-1: name the section blending_scope writes (segregatedName).
            _segName = (self._db.getValue(base + '/blending/segregatedName')
                        if self._db.exists(base + '/blending/segregatedName') else '') or 'segregated'
            drag['blending'] = str(_segName).strip() or 'segregated'
        else:
            # Fully-segregated (free-surface multi-fluid, damBreak4phase): NO phase
            # is dispersed, so the `<a>_dispersedIn_<b>` drag entries must be dropped
            # — a dispersed drag (SchillerNaumann) requests a diameter from a
            # diameterless phase and aborts. Only the segregatedWith pairs apply.
            for _k in [k for k in list(drag) if '_dispersedIn_' in k]:
                del drag[_k]
        # Region-level m/n fallback (uniform matrices, e.g. damBreak4phase m 0.1)
        # when the per-pair options don't carry their own segregatedM/segregatedN.
        reg_m = self._db.getValue(base + '/segregatedM') if self._db.exists(base + '/segregatedM') else None
        reg_n = self._db.getValue(base + '/segregatedN') if self._db.exists(base + '/segregatedN') else None

        def _entry(a, b):
            self._blendingScope().refuseSegregated('drag', a, b, drag.get('blending', 'segregated'))
            opts = self._pair_options.get((a, b), {}) or self._pair_options.get((b, a), {})
            return {
                'type': 'segregated',
                'm': self._number(opts.get('segregatedM') or reg_m or '0.5'),
                'n': self._number(opts.get('segregatedN') or reg_n or '8'),
            }
        # A mutually-segregating system (isothermal free-surface multi-fluid such as
        # damBreak4phase) segregates EVERY phase pair, named in phase order
        # (air_segregatedWith_water). A dispersed-in-continuous system (bubbleColumn)
        # segregates each dispersed phase with the single continuous phase only.
        isothermal = (self._db.exists(base + '/isothermal')
                      and self._db.getValue(base + '/isothermal') == 'true')
        # A stationary (fixed-bed) phase — e.g. the packed solid in the bed
        # tutorial — does not segregate with the flowing phases; its interaction is
        # the AttouFerschneider displacement drag instead. Exclude it so the
        # segregated block covers only the mobile fluid phases (air/water).
        mobile = [p for p in phase_names if not self._is_stationary(p)]
        if isothermal and len(mobile) >= 3:
            for i in range(len(mobile)):
                for j in range(i + 1, len(mobile)):
                    drag[f'{mobile[i]}_segregatedWith_{mobile[j]}'] = _entry(
                        mobile[i], mobile[j])
        else:
            # Fixed/trickle-bed tutorials keep the packed solid stationary and use
            # the gas/liquid convention for the mobile segregated key:
            # air_segregatedWith_water.
            if any(self._is_stationary(p) for p in phase_names) and len(mobile) == 2:
                drag[f'{mobile[0]}_segregatedWith_{mobile[1]}'] = _entry(
                    mobile[0], mobile[1])
                return
            continuous = mobile[0]
            for dispersed in mobile[1:]:
                drag[f'{dispersed}_segregatedWith_{continuous}'] = _entry(continuous, dispersed)

    def _apply_raw_override(self):
        # Expert escape hatch mirroring eulerEuler/rawPhaseProperties: a YAML
        # mapping merged over the generated dictionary, for interfacial models
        # the flat pair-option registry cannot express (nested wallDamped lift,
        # Antal wall lubrication with per-model sub-dicts — Grossetete,
        # wallBoiling family).
        xpath = RegionDB.getXPath(self._rname) + '/phaseInteractions/interactionModels/eulerEuler/rawMomentumTransfer'
        raw = storedYamlText(xpath, self._db.getValue(xpath)) if self._db.exists(xpath) else ''
        if not raw or not raw.strip():
            return
        import yaml
        data = yaml.safe_load(raw) or {}
        if isinstance(data, dict):
            for k, v in data.items():
                if v is None:
                    self._data.pop(k, None)
                else:
                    self._data[k] = v

    def _get_interaction_pairs(self, phase_names: list[str]) -> list[tuple[str, str]]:
        if len(phase_names) < 2:
            return []
        continuous = phase_names[0]
        return [(p, continuous) for p in phase_names[1:]]

    def _build_interfacial_models(self, concept: str, model_key: str, default_model: str, pairs: list[tuple[str, str]]) -> dict:
        result = {}
        from foamflow.openfoam.v13.services.runtime_registry import OpenFoamRuntimeModelRegistry
        reg = OpenFoamRuntimeModelRegistry.instance()
        reg_models = reg.get_models(concept)

        for dispersed, continuous in pairs:
            _file = self._dispersedFiler(result, concept)  # FF-0065
            pair_opts = self._pair_options.get((continuous, dispersed), {})

            # Structured nested model tree (NestedModelForm): a YAML-serialized
            # {_model, coeffs, submodels} dict for models the flat pair options
            # cannot express (wallDamped lift -> Tomiyama + aspectRatio +
            # wallDamping). Takes precedence over the flat build for this pair.
            tree_key = f'{concept}Tree'
            # The dialog concept uses snake_case while the OpenFOAM dictionary
            # section uses camelCase. Accept the authored key for virtual mass.
            if concept == 'virtualMass':
                tree_key = 'virtual_massTree'
            tree_yaml = (pair_opts.get(tree_key) or '').strip()
            if tree_yaml:
                import yaml
                node = yaml.safe_load(tree_yaml)
                if isinstance(node, dict) and node.get('_model') not in (None, 'none'):
                    _tree = self._nested_to_of(node)
                    if node.get('_model') in _SWARM_DRAG_WRAPPERS:
                        self._add_swarm_correction(concept, _tree, pair_opts, node.get('_model'))  # FA-A19-5 / S12-D3: the outer tree; _add_swarm_correction puts it under dragModel (timeScaleFilteredDrag.C:51)
                    _file(dispersed, continuous, _tree)
                    continue

            model = pair_opts.get(model_key) or default_model
            # A pair whose FORWARD model is none but whose reverse is authored
            # (bubble virtual mass acting only on the continuous phase:
            # water_dispersedIn_air none + air_dispersedIn_water
            # constantCoefficient) falls through to write the tutorial's
            # explicit `type none` entry; otherwise the concept skips the pair.
            if model == 'none' and not (pair_opts.get(f'{concept}ReverseModel') or '').strip():
                continue

            # FA-RW1-3: a stored name is written as the v13 type name (TomiyamaLift.H:80 TypeName
            # "Tomiyama", IshiiZuber.H:67): the spellings old projects hold are mapped
            model = _STORED_MODEL_NAMES.get(model, model)

            model_info = reg_models.get(model, {})
            model_dict = {'type': model}
            coeffs = {}
            for name, info in model_info.get('coefficients', {}).items():
                db_val = self._pair_coeff(pair_opts, concept, name)
                if db_val is None:
                    db_val = info.get("default", "") if isinstance(info, dict) else info
                if str(db_val).strip() == '' and name in REQUIRED_COEFFICIENTS.get((concept, model), ()):
                    # AUD-113: v13 reads this one with no default, so dropping the
                    # blank (MOD-021) would abort the solver "keyword is undefined".
                    raise ValueError(
                        "%s model %s for %s in %s: the coefficient '%s' is required "
                        "(v13 has no default); enter a value in the phase-pair dialog."
                        % (concept, model, dispersed, continuous, name))
                if str(db_val).strip() == '':
                    # MOD-021: a blank optional coefficient (aerosolDrag A1/A2/A3,
                    # aerosolDrag.C:56-58) keeps the v13 default: not written.
                    continue
                coeffs[name] = self._number(db_val)

            self._add_swarm_correction(concept, coeffs, pair_opts, model)
            if coeffs:
                from foamflow.openfoam.backend import get_backend, OpenFoamBackend
                if get_backend() == OpenFoamBackend.OPENFOAM_V13:
                    model_dict.update(coeffs)
                else:
                    model_dict[f"{model}Coeffs"] = coeffs

            _file(dispersed, continuous, model_dict)

            # A dispersed phase that also disperses in OTHER (non-continuous) phases
            # with the same drag model (boilingBed: solid_dispersedIn_liquid AND
            # solid_dispersedIn_gas, both GidaspowErgunWenYu). Authored as a pair
            # option `dragAlsoDispersedIn` (space-separated phase names).
            if concept == 'drag':
                for other in (pair_opts.get('dragAlsoDispersedIn') or '').split():
                    if other and other != continuous:
                        _file(dispersed, other, dict(model_dict))

            # AttouFerschneider is a 3-phase porous (fixed-bed / trickle-bed) drag:
            # the gas / liquid / solid phases interact through a single shared block
            # named `<gas>_<liquid>_displacedBy_<solid>`, referenced (by an identical
            # dictionary) from `<solid>_dispersedIn_<gas>` and
            # `<solid>_dispersedIn_<liquid>` (bed tutorial). The gas/liquid/solid
            # phase names come from the model's own coefficients, so a single pair
            # option (dragModel=AttouFerschneider on the solid pair) authors the
            # whole 3-phase structure and retires the rawMomentumTransfer hook.
            if concept == 'drag' and model == 'AttouFerschneider':
                gas = model_dict.get('gas')
                liquid = model_dict.get('liquid')
                sol = model_dict.get('solid')
                if gas and liquid and sol:
                    result[f'{gas}_{liquid}_displacedBy_{sol}'] = dict(model_dict)
                    _file(sol, gas, dict(model_dict))
                    _file(sol, liquid, dict(model_dict))
                continue

            # Reverse-direction interfacial model on the SAME pair (both-way drag /
            # virtualMass: gas_dispersedIn_liquid AND liquid_dispersedIn_gas).
            # Authored as a pair option `<concept>ReverseModel` so the continuous/
            # dispersed roles are NOT swapped into a second pair (which would corrupt
            # the phase-role structure). Applies to drag + virtualMass.
            if concept in ('drag', 'virtualMass'):
                rev_model = (pair_opts.get(f'{concept}ReverseModel') or '').strip()
                if rev_model:
                    # An authored reverse of 'none' still writes the explicit
                    # `type none` entry (mixerVessel2D virtualMass
                    # water_dispersedIn_air); an unauthored reverse writes nothing.
                    rev_dict = {'type': rev_model}
                    rev_info = reg_models.get(rev_model, {})
                    rev_coeffs = {}
                    for name, info in rev_info.get('coefficients', {}).items():
                        v = pair_opts.get(f'{concept}Reverse_{name}')
                        if v is None:
                            v = info.get('default', '') if isinstance(info, dict) else info
                        rev_coeffs[name] = self._number(v)
                    if rev_coeffs:
                        from foamflow.openfoam.backend import get_backend, OpenFoamBackend
                        if get_backend() == OpenFoamBackend.OPENFOAM_V13:
                            rev_dict.update(rev_coeffs)
                        else:
                            rev_dict[f'{rev_model}Coeffs'] = rev_coeffs
                    _file(continuous, dispersed, rev_dict)
        return result

    def _nested_to_of(self, node):
        """Convert a NestedModelForm value dict ({_model, coeff:..., role:{...}})
        into an OpenFOAM sub-dictionary (type + coefficients + nested sub-dicts /
        model stacks). Recursive; numeric-looking coefficients become floats."""
        out = {}
        model = node.get('_model')
        if model is not None:
            out['type'] = model
        for k, v in node.items():
            if k == '_model':
                continue
            if isinstance(v, dict):
                out[k] = self._nested_to_of(v)
            elif isinstance(v, list):
                out[k] = [self._nested_to_of(e) if isinstance(e, dict) else e for e in v]
            elif isinstance(v, str) and not v.strip():
                continue  # blank optional coefficient: keep the v13 default
            else:
                out[k] = self._number(v)
        return out

    def _pair_coeff(self, pair_opts: dict, concept: str, name: str):
        db_val = pair_opts.get(f"{concept}_{name}")
        if db_val is not None:
            return db_val

        # EulerPairDialog concept names are user-facing/Pythonic while the writer
        # concepts mirror OpenFOAM block names. Accept both persisted spellings.
        alias = {
            "virtualMass": "virtual_mass",
            "wallLubrication": "wall_lubrication",
            "turbulentDispersion": "turbulent_dispersion",
        }.get(concept)
        if alias:
            db_val = pair_opts.get(f"{alias}_{name}")
            if db_val is not None:
                return db_val

        # Legacy fallback checks
        if concept == "drag" and name == "residualRe":
            return pair_opts.get("dragResidualRe")
        if concept == "virtualMass" and name == "Cvm":
            return pair_opts.get("virtualMassCoefficient")
        if concept == "lift" and name == "Cl":
            return pair_opts.get("liftCoefficient")
        return None

    def _material_phase_name(self, material_id) -> str:
        from foamflow.coredb.material_db import MaterialDB
        return MaterialDB.getOpenfoamName(material_id)

    def _is_stationary(self, phase_name: str) -> bool:
        """A phase flagged stationary (fixed-bed packed solid) on its interaction
        pair. Drives pureStationaryPhaseModel in phaseProperties and exclusion from
        segregated drag here."""
        for (_cont, disp), opts in self._pair_options.items():
            if disp == phase_name and (opts.get('stationaryPhase') or '').strip().lower() == 'true':
                return True
        # GG-310 follow-up: a solid-material phase is stationary at write time.
        from foamflow.openfoam.constant.phase_properties_euler import solid_phase_names
        return phase_name in solid_phase_names(self._db, self._rname)

    def _load_pair_options(self) -> dict[tuple[str, str], dict]:
        pairs = {}
        base = RegionDB.getXPath(self._rname) + '/phaseInteractions/interactionModels/eulerEuler/pairs'
        if not self._db.exists(base):
            return pairs
        for pair in self._db.getElements(base + '/pair'):
            continuous_mid = xml.getText(pair, 'continuous')
            dispersed_mid = xml.getText(pair, 'dispersed')
            continuous = self._material_phase_name(continuous_mid)
            dispersed = self._material_phase_name(dispersed_mid)
            pairs[(continuous, dispersed)] = {
                child.tag.split('}', 1)[-1]: child.text or ''
                for child in pair
            }
        return pairs

    def _add_swarm_correction(self, concept: str, coeffs: dict, pair_opts: dict,
                              model: str) -> None:
        """MOD-020: drag swarmCorrection sub-dictionary.

        dispersedDragModel.C:41-45 reads `swarmCorrection { type ...; }` when
        present and uses noSwarm otherwise; swarmCorrection::New looks up
        `type` (swarmCorrectionNew.C:34). TomiyamaSwarm reads `l` (mandatory)
        and `residualAlpha` (default: the dispersed phase's own)
        (TomiyamaSwarm.C:48-58). Only dispersedDragModel descendants take it;
        a blank pair option writes nothing, so existing output is unchanged.
        """
        if concept != 'drag' or model not in _SWARM_DRAG_MODELS:
            return
        kind = (pair_opts.get('dragSwarmCorrection') or '').strip()
        # GAP-V05-29: the v13 TypeName is 'Tomiyama' (TomiyamaSwarm.H:76);
        # the old stored value 'TomiyamaSwarm' is written as 'Tomiyama'.
        if kind == 'TomiyamaSwarm':
            kind = 'Tomiyama'
        if kind not in ('noSwarm', 'Tomiyama'):
            return
        # FA-RC2-1: the stored names map to the v13 TypeNames `none`
        # (noSwarm.H:60) and `Tomiyama` (TomiyamaSwarm.H:76).
        block = {'type': {'noSwarm': 'none'}.get(kind, kind)}
        if kind == 'Tomiyama':
            block['l'] = self._number((pair_opts.get('dragSwarmL') or '').strip() or '1')
            ra = (pair_opts.get('dragSwarmResidualAlpha') or '').strip()
            if ra:
                block['residualAlpha'] = self._number(ra)
        if model == 'timeScaleFiltered':
            # FA-A19-5: timeScaleFilteredDrag.C:51 builds the dispersed-drag
            # base from dict.subDict("dragModel"), so the swarm correction is
            # read only there (dispersedDragModel.C:41-45).
            inner = coeffs.get('dragModel')
            if isinstance(inner, dict):
                inner['swarmCorrection'] = block
            return
        coeffs['swarmCorrection'] = block

    def _number(self, value: str):
        try:
            return float(value)
        except (TypeError, ValueError):
            return value

    def _blendingScope(self):
        """FF-0065. What the blending permits, for every concept in this file.

        The constraint used to live in one branch of `_add_segregated_drag`,
        which only ran when the SEPARATE drag-blending selector was also
        `segregated`; lift, virtual mass, turbulent dispersion and wall
        lubrication had no equivalent, and neither did `heat_transfer.py`.
        This is the one place all of them ask.
        """
        scope = self.__dict__.get('_scope')
        if scope is None:
            from foamflow.openfoam.constant.blending_scope import BlendingScope
            from foamflow.openfoam.constant.granular_phase import (
                GranularPhaseConfig)
            names = self.__dict__.get('_phase_names') or []
            scope = BlendingScope.forRegion(
                self._db, self._rname, names, names[0] if names else '',
                GranularPhaseConfig.hasGranularPhase(self._rname),
                self._is_stationary)
            self._scope = scope
        return scope

    def _refuseDiscardedModels(self):
        """FF-0065. A model the user chose that v13 would silently not apply.

        `_dispersedFiler` drops a `<a>_dispersedIn_<b>` key the blending
        forbids rather than writing it for v13 to discard with a warning
        nobody reads. Dropping it is right only where something else carries
        the same physics -- damBreak4phase, where the segregated drag pairs
        do, and where this file has always dropped them. Where nothing does,
        the user's input is lost either way and losing it silently is the
        defect. So the drop is recorded, and the uncovered remainder refuses
        here, once the segregated pairs are in and can be counted.
        """
        drag = self._data.get('drag') or {}
        covered = {k for k in drag if '_segregatedWith_' in k}
        for concept, a, b in self.__dict__.get('_discarded') or []:
            if concept == 'drag' and (f'{a}_segregatedWith_{b}' in covered
                                      or f'{b}_segregatedWith_{a}' in covered):
                continue
            self._blendingScope().refuseDispersed(concept, a, b)

    def _dispersedFiler(self, result, concept):
        """FF-0065. Return the filer for `<a>_dispersedIn_<b>` keys.

        v13 reads the KEY and not the entry: a `<b>` the blending will not
        let be continuous means the model is parsed, warned about once, and
        never applied. That includes the reverse direction on a pair, which
        a `continuous` blending (one named continuous phase) never permits.
        Recorded rather than refused on the spot -- `_refuseDiscardedModels`
        decides at the end of `build`, when it can see whether a segregated
        drag pair carries the same physics.
        """
        if self.__dict__.get('_discarded') is None:
            self._discarded = []
        scope = self._blendingScope()

        def _file(a, b, entry):
            if not scope.canBeContinuous(b):
                self._discarded.append((concept, a, b))
                return
            result[f'{a}_dispersedIn_{b}'] = entry
        return _file


# FA-RW1-3: spellings that old or hand-edited projects may hold -> the v13 TypeName
_STORED_MODEL_NAMES = {'TomiyamaLift': 'Tomiyama', 'Ishii-Zuber': 'IshiiZuber'}


# Owner 2026-11-18: the swarm correction is stored as the v13 TypeName `none`;
# the written block is the one the old stored `noSwarm` gave (type none;).
_add_swarm_correction_before_none = MomentumTransfer._add_swarm_correction


def _add_swarm_correction(self, concept, coeffs, pair_opts, model):
    if (pair_opts.get('dragSwarmCorrection') or '').strip() == 'none':
        pair_opts = {**pair_opts, 'dragSwarmCorrection': 'noSwarm'}
    return _add_swarm_correction_before_none(self, concept, coeffs, pair_opts, model)


_add_swarm_correction.__wrapped__ = _add_swarm_correction_before_none
MomentumTransfer._add_swarm_correction = _add_swarm_correction


# Owner 2026-11-18: a nested reverse-direction model (drag TomiyamaAnalytic /
# timeScaleFiltered, virtual mass Lamb) is written from its tree, the pair option
# `<concept>ReverseModelTree`, as the forward tree is: Lamb.C:57 reads
# subDict("aspectRatio"), TomiyamaAnalytic.C its aspectRatio, timeScaleFilteredDrag.C
# minRelaxTime and dragModel {}. Only an entry the flat build wrote (the blending
# allows the reverse key) is replaced.
_build_interfacial_models_before_reverse_tree = MomentumTransfer._build_interfacial_models


def _build_interfacial_models(self, concept, model_key, default_model, pairs):
    result = _build_interfacial_models_before_reverse_tree(self, concept, model_key, default_model, pairs)
    if concept not in ('drag', 'virtualMass'):
        return result
    import yaml
    for dispersed, continuous in pairs:
        pair_opts = self._pair_options.get((continuous, dispersed), {})
        key = f'{continuous}_dispersedIn_{dispersed}'
        rev_model = (pair_opts.get(f'{concept}ReverseModel') or '').strip()
        raw = (pair_opts.get(f'{concept}ReverseModelTree') or '').strip()
        if key not in result or not rev_model or not raw:
            continue
        node = yaml.safe_load(raw)
        if isinstance(node, dict) and node.get('_model') == rev_model:
            result[key] = self._nested_to_of(node)
    return result


_build_interfacial_models.__wrapped__ = _build_interfacial_models_before_reverse_tree
MomentumTransfer._build_interfacial_models = _build_interfacial_models
