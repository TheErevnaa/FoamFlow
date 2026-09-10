# -*- coding: utf-8 -*-
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile
from foamflow.coredb.coredb import CoreDB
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
        if len(secondaries) == 0:
            return self

        primary_name = self._material_phase_name(primary)
        phase_names = [primary_name]
        for mat_id in secondaries:
            phase_names.append(self._material_phase_name(mat_id))

        pairs = self._get_interaction_pairs(phase_names)
        self._pair_options = self._load_pair_options()

        # Blended '_inThe_' heat transfer (bubbleColumnEvaporating, steamInjection,
        # wallBoiling, bed): when enabled, replace the flat per-pair form with the
        # per-frame block. Otherwise use the simple per-pair form below.
        blended = self._build_blended_heat(phase_names)
        if blended is not None:
            self._data = blended
            self._apply_raw_override()
            return self

        self._data = {}
        from foamflow.openfoam.v13.services.runtime_registry import OpenFoamRuntimeModelRegistry
        reg = OpenFoamRuntimeModelRegistry.instance()
        reg_models = reg.get_models("heat_transfer")

        for dispersed, continuous in pairs:
            key = f'{dispersed}_dispersedIn_{continuous}'
            pair_opts = self._pair_options.get((continuous, dispersed), {})
            model = pair_opts.get("heatTransferModel") or "none"
            if model == 'none':
                continue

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
                coeffs[name] = self._number(db_val)

            if coeffs:
                from foamflow.openfoam.backend import get_backend, OpenFoamBackend
                if get_backend() == OpenFoamBackend.OPENFOAM_V13:
                    model_dict.update(coeffs)
                else:
                    model_dict[f"{model}Coeffs"] = coeffs

            if model == 'timeScaleFiltered':
                model_dict = self._wrapTimeScaleFiltered(model_dict)

            self._data[key] = model_dict

        self._apply_raw_override()

        return self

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
            residual = self._number(pair_opts.get('heatTransfer_residualAlpha')
                                    or pair_opts.get('heatTransferResidualAlpha') or '1e-4')
            # The dispersed phase's own frame equilibrates instantly — `spherical` for
            # a fluid, `nonSpherical` (with a shape factor) for a granular solid
            # (boilingBed). Authored per pair.
            own_model = pair_opts.get('heatOwnFrameModel') or 'spherical'
            own_factor = pair_opts.get('heatOwnFrameFactor')
            if not frames:
                # Diffusive both-way pair form (injection): same correlation each way.
                for a, b in ((dispersed, continuous), (continuous, dispersed)):
                    e = {'type': correlation}
                    if not no_resid:
                        e['residualAlpha'] = residual
                    result[f'{a}_dispersedIn_{b}'] = e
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
                        entry = {'type': correlation}
                    if not no_resid:
                        entry['residualAlpha'] = residual
                    result[f'{disp}_dispersedIn_{cont}_inThe_{frame}'] = entry
        return result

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
        raw = self._db.getValue(xpath) if self._db.exists(xpath) else ''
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
