# -*- coding: utf-8 -*-
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile
from foamflow.coredb.coredb import CoreDB, storedYamlText
from foamflow.coredb.region_db import RegionDB
from foamflow.openfoam.file_system import FileSystem
import foamflow.coredb.libdb as xml


class HeatTransfer(DictionaryFile):
    """Writer for constant/heatTransfer in multiphase Euler-Euler cases."""

    def __init__(self, rname: str):
        super().__init__(
            FileSystem.caseRoot(),
            self.constantLocation(rname),
            'heatTransfer'
        )
        self._rname = rname
        self._db = CoreDB()

    def build(self):
        if self._data is not None:
            return self

        primary = RegionDB.getMaterial(self._rname)
        secondaries = RegionDB.getSecondaryMaterials(self._rname)
        if len(secondaries) == 0 or _phases_are_isothermal(self._rname):  # LWB-096
            return self

        primary_name = self._material_phase_name(primary)
        phase_names = [primary_name]
        for mat_id in secondaries:
            phase_names.append(self._material_phase_name(mat_id))

        pairs = self._get_interaction_pairs(phase_names)
        self._pair_options = self._load_pair_options()
        self._phase_names = list(phase_names)  # FF-0065: see _blendingScope
        # Blended '_inThe_' heat transfer (bubbleColumnEvaporating, steamInjection,
        # wallBoiling, bed): when enabled, replace the flat per-pair form with the
        # per-frame block. Otherwise use the simple per-pair form below.
        blended = self._build_blended_heat(phase_names)
        inline = self._inline_blending(phase_names)
        if inline is not None:
            # GG-657/GG-732-734, GG-813 (t026, t178, t179): `blending { type
            # linear; minFully/PartlyContinuousAlpha.<phase> ...; }` inline,
            # then the flat per-pair entries (v13
            # generateBlendedInterfacialModels.H:51-55: an inline dict is
            # used as is). Every phase may be continuous, so no scope refusal.
            self._inline = True
            blended = None
            pairs = self._with_authored_pairs(pairs, primary_name, True)
            self._data = {'blending': inline, **self._build_pair_heat(pairs)}
        else:
            self._data = blended or self._build_pair_heat(
                self._with_authored_pairs(pairs, primary_name, False))  # never {}
        self._apply_raw_override()
        return self

    def _build_pair_heat(self, pairs):
        self._data = {}
        from foamflow.openfoam.v13.services.runtime_registry import OpenFoamRuntimeModelRegistry
        reg = OpenFoamRuntimeModelRegistry.instance()
        reg_models = reg.get_models("heat_transfer")

        for dispersed, continuous in pairs:
            key = f'{dispersed}_dispersedIn_{continuous}'
            pair_opts = (self._pair_options.get((continuous, dispersed))
                         or self._pair_options.get((dispersed, continuous), {}))  # both-ways reverse
            model = pair_opts.get("heatTransferModel") or "none"
            if model == 'none':
                continue
            # FF-0065: v13 would parse this key and never apply it.
            if not self.__dict__.get('_inline'):
                self._blendingScope().refuseDispersed(
                    'heatTransfer', dispersed, continuous)
            model_info = reg_models.get(model, {})
            model_dict = {'type': model}
            coeffs = {}
            for name, info in model_info.get('coefficients', {}).items():
                db_val = pair_opts.get(f"heatTransfer_{name}")
                if db_val is None:
                    # Legacy fallback check
                    if name == "residualAlpha":
                        db_val = pair_opts.get("heatTransferResidualAlpha")
                if db_val is None:
                    db_val = info.get("default", "") if isinstance(info, dict) else info
                if name != 'residualAlpha' or str(db_val).strip(): coeffs[name] = self._number(db_val)  # LWB-027: blank = v13 default

            if coeffs:
                from foamflow.openfoam.backend import get_backend, OpenFoamBackend
                if get_backend() == OpenFoamBackend.OPENFOAM_V13:
                    model_dict.update(coeffs)
                else:
                    model_dict[f"{model}Coeffs"] = coeffs

            if model == 'timeScaleFiltered':
                model_dict = self._wrapTimeScaleFiltered(model_dict)

            if (self.__dict__.get('_inline')
                    and str(pair_opts.get('heatPerSide', '')).lower() == 'true'):
                # GG-729 (t173 bed): per-side entries under the inline
                # blending -- the dispersed phase's own frame equilibrates
                # (`spherical`, or the authored own-frame model), the other
                # frame carries the correlation. v13 heatTransfer keys
                # `<d>_dispersedIn_<c>_inThe_<phase>`.
                own_model = pair_opts.get('heatOwnFrameModel') or 'spherical'
                own = {'type': own_model}
                if own_model == 'nonSpherical' and pair_opts.get('heatOwnFrameFactor'):
                    own['factor'] = self._number(pair_opts.get('heatOwnFrameFactor'))
                if 'residualAlpha' in model_dict:
                    own['residualAlpha'] = model_dict['residualAlpha']
                self._data[f'{key}_inThe_{dispersed}'] = own
                self._data[f'{key}_inThe_{continuous}'] = model_dict
                continue

            self._data[key] = model_dict
        return self._data

    @staticmethod
    def _wrapTimeScaleFiltered(model_dict: dict) -> dict:
        # timeScaleFiltered is a *wrapper*: its constructor reads
        # dict.subDict("heatTransferModel") for the inner correlation plus its
        # own minRelaxTime (timeScaleFilteredHeatTransfer.C:56-76), so the flat
        # `type + coefficients` shape every other model uses is a FatalIOError
        # here. constantNu is the inner model both v13 references use
        # (titaniaSynthesis, titaniaSynthesisSurface), and Nu comes through the
        # same per-pair coefficient path as any other.
        inner = {'type': 'constantNu'}
        if 'Nu' in model_dict:
            inner['Nu'] = model_dict.pop('Nu')
        # RV-X2-4: the heatTransferModel base, which reads residualAlpha
        # (heatTransferModel.C:64-76), is built from the same sub-dict
        # (timeScaleFilteredHeatTransfer.C:56-60); the wrapper keeps only
        # minRelaxTime (C:75).
        if 'residualAlpha' in model_dict:
            inner['residualAlpha'] = model_dict.pop('residualAlpha')
        model_dict['heatTransferModel'] = inner
        return model_dict

    def _build_blended_heat(self, phase_names):
        # '_inThe_' continuous-frame heat transfer: a `blending` selector plus, for
        # each ordered dispersedIn direction, one entry per phase *frame*. The
        # dispersed phase's own frame uses `spherical` (equilibrates instantly); the
        # other frame carries the real correlation (RanzMarshall/Gunn). Matches the
        # bubbleColumnEvaporating/steamInjection/wallBoiling tutorials. Returns None
        # (use the simple per-pair form) unless a heat blending mode is selected.
        import yaml
        base = RegionDB.getXPath(self._rname) + '/phaseInteractions/interactionModels/eulerEuler'
        blending = self._db.getValue(base + '/heatBlending') if self._db.exists(base + '/heatBlending') else 'none'
        if blending == 'none' or not blending.strip():
            return None
        continuous = phase_names[0]
        result = {'blending': blending}
        # 'frames' (default): per-phase-frame `_inThe_` blocks (spherical + correlation)
        # for interfacial phase-change heat (steamInjection/wallBoiling). 'false':
        # a plain both-way diffusive pair form (`<a>_dispersedIn_<b>`) — no frames —
        # for a non-condensing injected phase (injection).
        frames = str(self._db.getValue(base + '/heatTransferFrames')
                     if self._db.exists(base + '/heatTransferFrames') else 'true').lower() != 'false'
        # Some frame cases carry a bare `type` per frame with NO residualAlpha
        # (boilingBed 3-phase); others (bubbleColumnEvaporating) include it. Region
        # flag: heatFramesResidualAlpha=false suppresses it.
        no_resid = (self._db.exists(base + '/heatFramesResidualAlpha')
                    and (self._db.getValue(base + '/heatFramesResidualAlpha') or '').strip().lower() == 'false')
        for dispersed in phase_names[1:]:
            pair_opts = self._pair_options.get((continuous, dispersed), {})
            # A nested heat model (timeScaleFiltered wrapping constantNu —
            # titaniaSynthesis aerosol heat): a flat `<disp>_dispersedIn_<cont>`
            # entry, not the per-frame form. Authored as a heatTree YAML tree.
            tree_yaml = (pair_opts.get('heatTree') or '').strip()
            if tree_yaml:
                node = yaml.safe_load(tree_yaml)
                if isinstance(node, dict) and node.get('_model') not in (None, 'none'):
                    result[f'{dispersed}_dispersedIn_{continuous}'] = self._nested_to_of(node)
                    continue
            # heatCorrelationModel is the euler_pair-authored correlation; it takes
            # precedence over the Transfer-tab heatTransferModel, which the multiphase
            # dialog rewrites with a stale default and would otherwise clobber it
            # (boilingBed solid Gunn). Falls back to heatTransferModel then RanzMarshall.
            correlation = (pair_opts.get('heatCorrelationModel')
                           or pair_opts.get('heatTransferModel') or 'RanzMarshall')
            if correlation == 'none':
                correlation = 'RanzMarshall'
            residual = _residual_or_none(pair_opts.get('heatTransfer_residualAlpha'),
                                         pair_opts.get('heatTransferResidualAlpha'), self._number)  # LWB-027
            # The dispersed phase's own frame equilibrates instantly — `spherical` for
            # a fluid, `nonSpherical` (with a shape factor) for a granular solid
            # (boilingBed). Authored per pair.
            own_model = pair_opts.get('heatOwnFrameModel') or 'spherical'
            own_factor = pair_opts.get('heatOwnFrameFactor')
            if not frames:
                # Diffusive both-way pair form (injection): same correlation each way.
                for a, b in ((dispersed, continuous), (continuous, dispersed)):
                    e = _correlation_entry(self, correlation, pair_opts)  # FA-A19-1
                    if not no_resid and residual is not None:
                        e['residualAlpha'] = residual
                    result[f'{a}_dispersedIn_{b}'] = self._withCoefficients(e, pair_opts)
                continue
            # The continuous frame carries the real correlation (RanzMarshall/Gunn).
            # `heatAndDiffusiveMassTransfer` is symmetric: both phases may become the
            # continuous frame, so it needs both ordered dispersed-in directions.
            both = (blending == 'heatAndDiffusiveMassTransfer'
                    or str(pair_opts.get('heatTransferBothWays', '')).lower() == 'true')
            directions = ([(dispersed, continuous), (continuous, dispersed)] if both
                          else [(dispersed, continuous)])
            # A granular solid also exchanges heat when dispersed in OTHER continuous
            # phases (boilingBed solid in both gas and liquid), same correlation.
            for other in (pair_opts.get('heatAlsoDispersedIn') or '').split():
                if other and other != continuous:
                    directions.append((dispersed, other))
            for disp, cont in directions:
                for frame in (disp, cont):
                    if frame == disp:
                        entry = {'type': own_model}
                        if own_model == 'nonSpherical' and own_factor is not None:
                            entry['factor'] = self._number(own_factor)
                    else:
                        entry = _correlation_entry(self, correlation, pair_opts)  # FA-A19-1
                    if not no_resid and residual is not None:
                        entry['residualAlpha'] = residual
                    if frame != disp:
                        entry = self._withCoefficients(entry, pair_opts)
                    result[f'{disp}_dispersedIn_{cont}_inThe_{frame}'] = entry
        return result

    def _withCoefficients(self, entry, pair_opts):
        # FA-A19-1: the blended form carries the same mandatory coefficients as
        # the flat pair form (constantNuHeatTransfer.C:60 Nu,
        # nonSphericalHeatTransfer.C:56 factor, Prandtl.C:59 Pr,
        # timeScaleFilteredHeatTransfer.C:58-75 heatTransferModel sub-dict and
        # minRelaxTime, all read with no default). Same source as
        # _build_pair_heat: the pair key heatTransfer_<name>, else the registry.
        from foamflow.openfoam.v13.services.runtime_registry import OpenFoamRuntimeModelRegistry
        model = entry.get('type')
        info = OpenFoamRuntimeModelRegistry.instance().get_models('heat_transfer').get(model, {})
        for name, spec in info.get('coefficients', {}).items():
            if name == 'residualAlpha':
                continue
            value = pair_opts.get(f'heatTransfer_{name}')
            if value is None or not str(value).strip():
                value = spec.get('default', '') if isinstance(spec, dict) else spec
            entry[name] = self._number(value)
        if model == 'timeScaleFiltered':
            entry = self._wrapTimeScaleFiltered(entry)
        return entry

    def _nested_to_of(self, node):
        """Convert a NestedModelForm value dict ({_model, coeff:..., sub:{...}}) into
        an OpenFOAM sub-dictionary (type + coefficients + nested sub-dicts)."""
        out = {}
        model = node.get('_model')
        if model is not None:
            out['type'] = model
        for k, v in node.items():
            if k == '_model':
                continue
            if isinstance(v, dict):
                out[k] = self._nested_to_of(v)
            else:
                out[k] = self._number(v)
        return out

    def _apply_raw_override(self):
        # Expert escape hatch mirroring eulerEuler/rawPhaseProperties: a YAML
        # mapping merged over the generated dictionary (per-pair blending
        # blocks, spherical/wall-boiling heat-transfer shapes the flat
        # registry cannot express).
        xpath = RegionDB.getXPath(self._rname) + '/phaseInteractions/interactionModels/eulerEuler/rawHeatTransfer'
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

    def _inline_blending(self, phase_names):
        """The inline linear heat blending dict, or None (heatBlending != linear)."""
        base = RegionDB.getXPath(self._rname) + '/phaseInteractions/interactionModels/eulerEuler'
        mode = (self._db.getValue(base + '/heatBlending')
                if self._db.exists(base + '/heatBlending') else '') or ''
        if mode.strip() != 'linear':
            return None

        def val(tag, default):
            xp = base + '/' + tag
            v = (self._db.getValue(xp) or '').strip() if self._db.exists(xp) else ''
            return self._number(v or default)
        full = val('heatBlendingMinFullyContinuousAlpha', '1')
        part = val('heatBlendingMinPartlyContinuousAlpha', '0')
        # GG-729 (t173 bed: minFully/PartlyContinuousAlpha.solid none): a
        # stationary phase never becomes a continuous frame; linear.C
        # canBeContinuous is minFullyContinuousAlpha.valid, and `none` is the
        # invalid spelling -- the rule effective_blending applies.
        from foamflow.openfoam.constant.blending_scope import stationary_predicate
        from foamflow.openfoam.constant.phase_properties_euler import solid_phase_names
        stationary = stationary_predicate(self.__dict__.get('_pair_options'),
                                          solid_phase_names(self._db, self._rname))
        out = {'type': 'linear'}
        for p in phase_names:
            out[f'minPartlyContinuousAlpha.{p}'] = 'none' if stationary(p) else part
            out[f'minFullyContinuousAlpha.{p}'] = 'none' if stationary(p) else full
        return out

    def _with_authored_pairs(self, pairs, primary_name, nonprimary):
        """Derived pairs plus (GG-659, GG-813) the reverse of a pair flagged
        heatTransferBothWays and every authored pair whose continuous phase
        is not the primary (inline-blending mode only: the other modes keep
        their output), as momentum_transfer.py already does."""
        from foamflow.openfoam.constant.euler_pairs import has_no_diameter
        out = list(pairs)
        names = set(self.__dict__.get('_phase_names') or [])
        for (cont, disp), opts in (self.__dict__.get('_pair_options') or {}).items():
            extra = []
            if cont == primary_name and str(opts.get('heatTransferBothWays', '')).lower() == 'true':
                extra.append((cont, disp))
            if nonprimary and cont != primary_name:
                extra.append((disp, cont))
            for d, c in extra:
                if ((d, c) not in out and d in names and c in names
                        and not has_no_diameter(self, d, primary_name)):
                    out.append((d, c))
        return out

    def _get_interaction_pairs(self, phase_names: list[str]) -> list[tuple[str, str]]:
        if len(phase_names) < 2:
            return []
        continuous = phase_names[0]
        return [(p, continuous) for p in phase_names[1:]]

    def _material_phase_name(self, material_id) -> str:
        from foamflow.coredb.material_db import MaterialDB
        return MaterialDB.getOpenfoamName(material_id)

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

    def _number(self, value: str):
        try:
            return float(value)
        except (TypeError, ValueError):
            return value

    def _blendingScope(self):
        """FF-0065. What the blending permits.

        The same question `momentum_transfer` asks. This file asked nothing
        at all: it wrote `<dispersed>_dispersedIn_<continuous>` with no
        reference to blending anywhere in it, and v13 discarded the model
        whenever the blending would not let `<continuous>` be continuous.
        Unlike drag there is no segregated form to fall back on, so
        `_build_pair_heat` refuses rather than drops.

        `HeatTransfer` has no `_is_stationary` of its own, so the predicate
        is built from the pair options -- the same rule, from the same data.
        `_build_pair_heat` was extracted from `build` as a pure move so that
        a gate can drive it.
        """
        scope = self.__dict__.get('_scope')
        if scope is None:
            from foamflow.openfoam.constant.blending_scope import (
                BlendingScope, stationary_predicate)
            from foamflow.openfoam.constant.phase_properties_euler import solid_phase_names
            from foamflow.openfoam.constant.granular_phase import (
                GranularPhaseConfig)
            names = self.__dict__.get('_phase_names') or []
            scope = BlendingScope.forRegion(
                self._db, self._rname, names, names[0] if names else '',
                GranularPhaseConfig.hasGranularPhase(self._rname),
                stationary_predicate(self.__dict__.get('_pair_options'),
                                     solid_phase_names(self._db, self._rname)))
            self._scope = scope
        return scope


def _phases_are_isothermal(rname) -> bool:
    """Isothermal phases need no constant/heatTransfer (LWB-096, WB-258, t181).

    The pair combos default to RanzMarshall and are hidden once
    'Isothermal phases' is ticked, so the file was still written; RanzMarshall
    then asks for a dispersed diameter and v13 died on step 1 ("Requested
    diameter of phase air from diameter model none"). damBreak4phase ships no
    heatTransfer at all.
    """
    try:
        db = CoreDB()
        xp = (RegionDB.getXPath(rname)
              + '/phaseInteractions/interactionModels/eulerEuler/isothermal')
        return db.exists(xp) and (db.getValue(xp) or '').strip().lower() == 'true'
    except Exception:
        return False


def _residual_or_none(primary, legacy, number):
    """residualAlpha the user entered, or None to leave v13's own default.

    v13 heatTransferModel.C:64-77 defaults residualAlpha to
    sqrt(phase1.residualAlpha*phase2.residualAlpha); the writer used to force
    1e-4 whenever the field was blank (LWB-027, WB-148, t174_boilingBed).
    """
    for value in (primary, legacy):
        if value is not None and str(value).strip():
            return number(value)
    return None


def _correlation_entry(ht, model, pair_opts) -> dict:
    """FA-A19-1: the blended (`_inThe_`) entry carries the model's coefficients
    as the per-pair form does: constantNuHeatTransfer.C:60 Nu,
    nonSphericalHeatTransfer.C:56 factor, Prandtl.C:59 Pr and
    timeScaleFilteredHeatTransfer.C:58,75 heatTransferModel + minRelaxTime are
    mandatory. residualAlpha stays with the caller."""
    from foamflow.openfoam.v13.services.runtime_registry import OpenFoamRuntimeModelRegistry
    info = OpenFoamRuntimeModelRegistry.instance().get_models("heat_transfer").get(model, {})
    entry = {'type': model}
    for name, cinfo in info.get('coefficients', {}).items():
        if name == 'residualAlpha':
            continue
        val = pair_opts.get(f"heatTransfer_{name}")
        if val is None:
            val = cinfo.get("default", "") if isinstance(cinfo, dict) else cinfo
        if str(val).strip():
            entry[name] = ht._number(val)
    if model == 'timeScaleFiltered':
        entry = HeatTransfer._wrapTimeScaleFiltered(entry)
    return entry


# ---- GW.7 PF-43 (FF-0971): "also dispersed in" under the inline linear blending ---------------------------------------
# v13 bed constant/heatTransfer writes solid_dispersedIn_air AND solid_dispersedIn_water under the inline blending. The
# pair's heatAlsoDispersedIn was read only by the named-blending writer (_build_blended_heat), so the inline form dropped
# the second entry although the dialog stored it. The extra direction takes the source pair's correlation and
# coefficients; an authored pair of its own wins.
_with_authored_pairs_before_pf43 = HeatTransfer._with_authored_pairs
_HEAT_PAIR_FLAGS = ('heatPerSide', 'heatTransferBothWays', 'heatAlsoDispersedIn')


def _with_authored_pairs_also(self, pairs, primary_name, nonprimary):
    out = _with_authored_pairs_before_pf43(self, pairs, primary_name, nonprimary)
    if not nonprimary:
        return out
    options = self.__dict__.get('_pair_options') or {}
    names = set(self.__dict__.get('_phase_names') or [])
    for (cont, disp), opts in list(options.items()):
        for other in (opts.get('heatAlsoDispersedIn') or '').split():
            if other == cont or other not in names or (disp, other) in out:
                continue
            out.append((disp, other))
            if (other, disp) not in options and (disp, other) not in options:
                options[(other, disp)] = {k: v for k, v in opts.items() if k not in _HEAT_PAIR_FLAGS}
    return out


_with_authored_pairs_also.__wrapped__ = _with_authored_pairs_before_pf43
HeatTransfer._with_authored_pairs = _with_authored_pairs_also
