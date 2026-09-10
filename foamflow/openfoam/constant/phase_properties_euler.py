# -*- coding: utf-8 -*-
"""Generate constant/phaseProperties for v13 multiphaseEuler solver."""

from foamflow.coredb.coredb import CoreDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.surface_tension_db import SurfaceTensionDB
import foamflow.coredb.libdb as xml
from foamflow.openfoam.file_system import FileSystem
from foamflow.openfoam.constant.granular_phase import GranularPhaseConfig
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile
import yaml


class PhasePropertiesEuler(DictionaryFile):
    """Generate constant/phaseProperties for multiphaseEuler solver.

    This creates the multi-fluid Euler-Euler dictionary with:
    - Phase definitions (continuous + dispersed)
    - Diameter models
    - Blending coefficients
    """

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

        primary = RegionDB.getMaterial(self._rname)
        secondaries = RegionDB.getSecondaryMaterials(self._rname)
        RegionDB.ensurePhaseInteractionModels(self._db, self._rname, primary, secondaries)
        self._pair_options = self._load_pair_options()

        # Phase names
        primary_name = self._material_phase_name(primary)
        default_phase_names = [primary_name]
        name_to_mid = {primary_name: primary}
        for mat_id in secondaries:
            name = self._material_phase_name(mat_id)
            default_phase_names.append(name)
            name_to_mid[name] = mat_id

        _euler_base = RegionDB.getXPath(self._rname) + '/phaseInteractions/interactionModels/eulerEuler'
        raw_phase_order = self._value(_euler_base + '/phaseOrder', '').strip()
        if raw_phase_order:
            ordered = [p for p in raw_phase_order.replace(',', ' ').split()
                       if p in name_to_mid]
            phase_names = ordered + [p for p in default_phase_names if p not in ordered]
        else:
            phase_names = list(default_phase_names)

        # Kinetic-theory granular phases (gas-solid fluidised beds). Keyed by mid.
        self._primary_name = primary_name
        self._granular_by_mid = {
            cfg._mid: cfg for cfg in GranularPhaseConfig.granularPhases(self._rname)
        }
        self._has_granular = bool(self._granular_by_mid)

        self._pbe_xpath = RegionDB.getXPath(self._rname) + '/phaseInteractions/interactionModels/eulerEuler/populationBalance'
        self._pbe_enabled = self._db.getValue(ModelsDB.MULTIPHASE_MODELS_XPATH + '/populationBalanceEnabled') == 'true'

        self._data = {
            'type': 'basicMultiphaseSystem',
            'phases': phase_names,
        }

        reference_phase = self._value(
            _euler_base + '/referencePhase',
            ''
        ).strip()
        if reference_phase:
            self._data['referencePhase'] = reference_phase

        # A granular (gas-solid) system designates the continuous fluid as the
        # reference phase, matching the multiphaseEuler fluidisedBed tutorial.
        if self._has_granular and 'referencePhase' not in self._data:
            self._data['referencePhase'] = primary_name

        if self._pbe_enabled:
            pbe_name = self._db.getValue(self._pbe_xpath + '/name') if self._db.exists(self._pbe_xpath + '/name') else 'bubbles'
            self._data['populationBalances'] = [pbe_name]

        # Per-phase sub-dictionaries
        for name in phase_names:
            mid = name_to_mid[name]
            self._data[name] = self._build_phase_dict(
                name, mid=mid, is_primary=(name == primary_name))

        # velocityGroup PBE (bubblePipe, pipeBend, titaniaSynthesis): the size
        # groups live on the phases (each velocityGroupCoeffs.sizeGroups list),
        # possibly split across TWO velocity groups (air1 1-5mm + air2 6-12mm).
        # Such a system has NO flat `<pbe>` sphericalDiameters dict — that block is
        # only for the auto-generated single-phase populationBalance diameter model.
        uses_velocity_group = any(
            'velocityGroupCoeffs' in self._data[n] for n in phase_names)

        # Add PBE settings dictionary at the top level
        if self._pbe_enabled:
            pbe_name = self._db.getValue(self._pbe_xpath + '/name') if self._db.exists(self._pbe_xpath + '/name') else 'bubbles'
            continuous_phase = self._db.getValue(self._pbe_xpath + '/continuousPhase') if self._db.exists(self._pbe_xpath + '/continuousPhase') else ''
            if not continuous_phase:
                continuous_phase = primary_name  # fallback to primary phase name
            
            sizing_type = self._db.getValue(self._pbe_xpath + '/sizingType') if self._db.exists(self._pbe_xpath + '/sizingType') else 'uniform'
            min_d = self._number(self._db.getValue(self._pbe_xpath + '/minDiameter') if self._db.exists(self._pbe_xpath + '/minDiameter') else '1e-3')
            max_d = self._number(self._db.getValue(self._pbe_xpath + '/maxDiameter') if self._db.exists(self._pbe_xpath + '/maxDiameter') else '12e-3')
            n_groups = self._number(self._db.getValue(self._pbe_xpath + '/nGroups') if self._db.exists(self._pbe_xpath + '/nGroups') else '5')
            
            shape_model = self._db.getValue(self._pbe_xpath + '/shapeModel') if self._db.exists(self._pbe_xpath + '/shapeModel') else 'spherical'
            coalescence_model = self._db.getValue(self._pbe_xpath + '/coalescenceModel') if self._db.exists(self._pbe_xpath + '/coalescenceModel') else 'none'
            breakup_model = self._db.getValue(self._pbe_xpath + '/breakupModel') if self._db.exists(self._pbe_xpath + '/breakupModel') else 'none'
            
            if not uses_velocity_group:
                self._data[pbe_name] = {
                    'continuousPhase': continuous_phase,
                    'sphericalDiameters': {
                        'type': sizing_type,
                        'min': min_d,
                        'max': max_d,
                        'nGroups': n_groups
                    },
                    'shapeModel': shape_model,
                    'coalescenceModel': coalescence_model,
                    'breakupModel': breakup_model
                }

            # Structured coalescence / breakup model stacks (NestedModelForm
            # stacks serialized as YAML lists) -> populationBalanceCoeffs block,
            # e.g. coalescenceModels ( LehrMilliesMewes {} ). Emitted only when
            # authored, so the simple single-model PBE cases are unaffected.
            stacks = {}
            for of_key, db_key in (('coalescenceModels', 'coalescenceModelsTree'),
                                   ('binaryBreakupModels', 'binaryBreakupModelsTree'),
                                   ('breakupModels', 'breakupModelsTree')):
                raw = self._value(self._pbe_xpath + '/' + db_key, '').strip()
                if not raw:
                    continue
                import yaml
                lst = yaml.safe_load(raw)
                if isinstance(lst, list):
                    stacks[of_key] = self._pbe_stack_to_of(lst)
            # FF-0061. This block used to be written only `if stacks:`, so a
            # balance whose coalescence and breakup models were both left at the
            # default "none" got no coeffs at all and multiphaseEuler stopped at
            # "Setting up population balance: <name>" with `keyword
            # populationBalanceCoeffs is undefined`. v13 requires the dict for
            # every balance named in `populationBalances`; bubblePipe ships it
            # with `breakupModels ()` empty. The stacks were already defaulted to
            # empty here for the same reason one level down -- only the outer
            # guard was conditional. `continuousPhase` is required with it, and
            # since the phase now takes velocityGroup, the flat `<name>` dict
            # that used to carry that keyword is no longer written.
            if self._pbe_enabled:
                # OpenFOAM's populationBalance requires ALL three model stacks to
                # be present (even empty) once any is specified — a missing
                # breakupModels aborts with "keyword breakupModels is undefined"
                # (bubblePipe authors coalescence/binaryBreakup but no breakup).
                for _req in ('coalescenceModels', 'breakupModels', 'binaryBreakupModels'):
                    stacks.setdefault(_req, self._pbe_stack_to_of([]))
                self._data['populationBalanceCoeffs'] = {
                    pbe_name: {'continuousPhase': continuous_phase, **stacks}
                }

        # Blending models
        self._data['blending'] = self._build_blending(phase_names)

        # Surface tension
        pair_mids = {}
        for m1, m2, _t in self._db.getSurfaceTensions(self._rname):
            name1 = self._material_phase_name(m1)
            name2 = self._material_phase_name(m2)
            pair_mids[(name1, name2)] = (m1, m2)

        st_dict = {}
        from itertools import combinations
        # A gas-solid (granular) system carries no interfacial surface tension.
        pairs_for_tension = [] if self._has_granular else combinations(phase_names, 2)
        for name1, name2 in pairs_for_tension:
            mid_pair = pair_mids.get((name1, name2), pair_mids.get((name2, name1)))
            if mid_pair:
                t = SurfaceTensionDB.buildOpenFoamModel(
                    self._rname, mid_pair[0], mid_pair[1], self._db, force_model=True)
            else:
                t = {'type': 'constant', 'sigma': 0.07}
            pair_key = f"{name1}_{name2}"
            st_dict[pair_key] = t
        
        if st_dict:
            self._data['surfaceTension'] = st_dict
        elif self._has_granular:
            # Match the tutorial's empty surfaceTension {} for gas-solid systems.
            self._data['surfaceTension'] = {}

        self._apply_raw_phase_properties()

        return self

    def _build_phase_dict(self, name: str, mid: str, is_primary: bool) -> dict:
        """Build a per-phase sub-dictionary."""
        pair = self._phase_pair_options(mid)
        granular = self._granular_by_mid.get(str(mid)) if not is_primary else None

        diameter_model = self._option(pair, 'diameterModel', 'constant')
        # The primary (continuous) phase is never a dispersed phase, so it has no
        # interaction pair; its diameter model is authored on a dedicated
        # eulerEuler/primaryDiameterModel element (Grossetete liquid = none).
        _eulerBase = RegionDB.getXPath(self._rname) + '/phaseInteractions/interactionModels/eulerEuler'
        if is_primary and not self._has_granular and self._db.exists(_eulerBase + '/primaryDiameterModel'):
            diameter_model = self._db.getValue(_eulerBase + '/primaryDiameterModel') or 'constant'
        # FF-0061. This used to assign 'populationBalance', which is a C++
        # concept and not one of v13's eight registered diameterModel types --
        # multiphaseEuler exits 1 at construction with "Unknown diameterModel
        # type populationBalance". A phase joins a population balance by taking
        # `diameterModel velocityGroup` and naming the balance inside
        # `velocityGroupCoeffs`, which is what all six v13 tutorials do and what
        # the branch below already builds.
        if (getattr(self, '_pbe_enabled', False) and not is_primary
                and diameter_model != 'velocityGroup'):
            diameter_model = 'velocityGroup'
        # The continuous fluid in a granular system carries no diameter model.
        if is_primary and self._has_granular:
            diameter_model = 'none'

        residual_alpha = self._option(pair, 'residualAlpha', '1e-6')
        if is_primary and self._has_granular:
            # Reference (continuous) phase uses residualAlpha 0 in the tutorial.
            residual_alpha = '0'

        # Phase model type: a phase that does not solve an energy equation is
        # isothermal (pureIsothermalPhaseModel), matching the multiphaseEuler
        # isothermal tutorials (Grossetete, bubblePipe, pipeBend, mixerVessel2D,
        # damBreak4phase, ...). Thermal phases stay purePhaseModel. This derives
        # the type structurally from the energy model so those cases no longer
        # need the rawPhaseProperties hook to override it. Stationary (fixed-bed)
        # and multicomponent phases remain per-case raw overrides for now.
        # Phase model type: an explicit region-level `isothermal` flag (authored in
        # the Multiphase dialog) takes precedence — some multiphaseEuler cases solve
        # energy at the region level yet use pureIsothermalPhaseModel phases
        # (Grossetete), which the energy heuristic alone cannot express. Fall back to
        # the energy model when the flag is absent.
        if self._db.exists(_eulerBase + '/isothermal'):
            phase_type = ('pureIsothermalPhaseModel'
                          if self._db.getBool(_eulerBase + '/isothermal')
                          else 'purePhaseModel')
        else:
            phase_type = 'purePhaseModel' if ModelsDB.isEnergyModelOn() else 'pureIsothermalPhaseModel'
        # A stationary (fixed-bed) phase — the packed solid in a trickle-bed
        # (bed tutorial) — is solved as a motionless phase: pureStationaryPhaseModel.
        # Flagged per-phase on its interaction pair (stationaryPhase=true), which
        # also excludes it from segregated drag and continuous blending. Derives
        # the type structurally so the case no longer needs a rawPhaseProperties
        # override for it.
        if not is_primary and self._option(pair, 'stationaryPhase', '').strip().lower() == 'true':
            phase_type = 'pureStationaryPhaseModel'
        # A multicomponent (species-mixture) phase is solved with a per-species
        # composition: multicomponentPhaseModel (bubbleColumnEvaporating gas =
        # air+H2O). Derived structurally either from the material being a mixture,
        # or from the phase's authored thermo being a multicomponentMixture (a
        # dissolving continuous phase whose base material is pure, e.g. the liquid
        # in bubbleColumnEvaporatingDissolving). Retires the rawPhaseProperties
        # type override.
        if self._is_mixture(mid) or self._thermo_is_multicomponent(name):
            phase_type = 'multicomponentPhaseModel'
        # A phase that additionally reacts (chemistry/combustion authored on it) is a
        # reactingPhaseModel (bubbleColumnEvaporatingReacting gas). Takes precedence
        # over multicomponentPhaseModel.
        if self._phase_reacts(name):
            phase_type = 'reactingPhaseModel'
        phase = {
            'type': phase_type,
            'diameterModel': diameter_model,
        }

        if diameter_model == 'constant':
            # Primary (continuous) phase: d=0 is NEVER valid — the blended drag
            # divides by it in partly-continuous cells (dispersedDragModel::Ki
            # FPE, bubbleColumnLES). Tutorials use a small droplet scale
            # (bubbleColumnLES water: d 1e-4); overridable via
            # eulerEuler/rawPhaseProperties for exact per-case parity.
            if is_primary:
                d = self._number(self._db.getValue(_eulerBase + '/primaryDiameter')
                                 if self._db.exists(_eulerBase + '/primaryDiameter') else '1e-4')
            else:
                d = self._number(self._option(pair, 'diameter', '1e-3'))
            phase['constantCoeffs'] = {'d': d}
        elif diameter_model == 'isothermal':
            # Pressure-compensated bubble diameter (steamInjection,
            # bubbleColumnEvaporating): d = d0*(p0/p)^(1/3).
            if is_primary and self._db.exists(_eulerBase + '/primaryDiameter'):
                d0 = self._db.getValue(_eulerBase + '/primaryDiameter')
            else:
                d0 = self._option(pair, 'isothermalD0', '3e-3')
            phase['isothermalCoeffs'] = {
                'd0': self._number(d0),
                'p0': self._number(self._option(pair, 'isothermalP0', '1e5')),
            }
        elif diameter_model == 'IATE':
            # Interfacial Area Transport Equation (bubbleColumnIATE,
            # wallBoilingIATE). Coefficient defaults are the Foundation-13
            # tutorial values; each is overridable via a pair option of the
            # same name (iateDMax, iateCwe, ...).
            phase['IATECoeffs'] = {
                'dMax': self._number(self._option(pair, 'iateDMax', '1e-2')),
                'dMin': self._number(self._option(pair, 'iateDMin', '1e-4')),
                'residualAlpha': self._number(self._option(pair, 'iateResidualAlpha', residual_alpha)),
                'sources': [
                    'wakeEntrainmentCoalescence', {
                        'Cwe': self._number(self._option(pair, 'iateCwe', '0.002')),
                    },
                    'randomCoalescence', {
                        'Crc': self._number(self._option(pair, 'iateCrc', '0.04')),
                        'C': self._number(self._option(pair, 'iateC', '3')),
                        'alphaMax': self._number(self._option(pair, 'iateAlphaMax', '0.75')),
                    },
                    'turbulentBreakUp', {
                        'Cti': self._number(self._option(pair, 'iateCti', '0.085')),
                        'WeCr': self._number(self._option(pair, 'iateWeCr', '6')),
                    },
                ],
            }
        elif diameter_model == 'velocityGroup':
            # Population-balance velocity group with an explicit size-group list
            # (bubblePipe, pipeBend, titaniaSynthesis). sizeGroups is authored as
            # space/comma-separated dSph diameters on the phase.
            pbe_name = (self._db.getValue(self._pbe_xpath + '/name')
                        if self._db.exists(self._pbe_xpath + '/name') else 'bubbles')
            # sizeGroups: either a plain space/comma-separated dSph list, or a YAML
            # list of per-group dicts for a fractal shape model (titaniaSynthesis:
            # {dSph, Df, alphaC}).
            sizes_yaml = self._option(pair, 'sizeGroupsYaml', '').strip()
            if sizes_yaml:
                loaded = yaml.safe_load(sizes_yaml)
                size_list = [{k: self._number(v) for k, v in g.items()} for g in loaded]
            else:
                sizes_raw = self._option(pair, 'sizeGroups', '')
                size_list = [{'dSph': self._number(s)}
                             for s in sizes_raw.replace(',', ' ').split() if s.strip()]
                if not size_list:
                    # FF-0061. A phase routed here by the PBE override authored
                    # its sizing on the population balance, not on the phase --
                    # min/max/nGroups. An empty `sizeGroups ()` is not a
                    # fallback: v13 builds a balance with no groups, so read the
                    # authored sizing into the list instead of shipping nothing.
                    size_list = self._default_size_groups()
            phase['velocityGroupCoeffs'] = {
                'populationBalance': pbe_name,
                'shapeModel': self._option(
                    pair, 'velocityGroupShapeModel',
                    # FF-0061. A phase routed here by the PBE override has no
                    # per-pair shape model; the one the user authored is on the
                    # balance page. Fall back to it rather than to the literal.
                    self._value(self._pbe_xpath + '/shapeModel', 'spherical')),
                'sizeGroups': size_list,
            }
        elif diameter_model == 'residualDiameter':
            # Constant diameter with a residual floor for vanishing phase
            # fraction (boilingBed). Defaults match the tutorial (d 3e-3,
            # dResidual 1e-4); each is overridable via a pair option.
            phase['residualDiameterCoeffs'] = {
                'd': self._number(self._option(pair, 'diameter', '3e-3')),
                'dResidual': self._number(self._option(pair, 'dResidual', '1e-4')),
            }
        # diameter_model == 'none' carries no coeffs (continuous phases,
        # e.g. Grossetete liquid): the bare `diameterModel none;` is enough.

        # Maximum packing fraction for a dispersed granular (solid) phase.
        if granular is not None:
            phase['alphaMax'] = granular.alphaMax
            residual_alpha = self._option(pair, 'residualAlpha', '1e-6')

        phase['residualAlpha'] = self._number(residual_alpha)
        return phase

    def _build_blending(self, phase_names: list[str]) -> dict:
        """Build the blending sub-dictionary."""
        base = RegionDB.getXPath(self._rname) + '/phaseInteractions/interactionModels/eulerEuler/blending'
        full = self._number(self._value(base + '/minFullyContinuousAlpha', '0.7'))
        partial = self._number(self._value(base + '/minPartlyContinuousAlpha', '0.3'))
        model = self._value(base + '/model', 'linear')
        # A granular (gas-solid) system defaults to a single continuous phase.
        if model == 'linear' and self._has_granular:
            model = 'continuous'

        # The 'continuous' model names the single continuous (reference) phase
        # instead of per-phase alpha thresholds.
        if model == 'continuous':
            return {
                'default': {
                    'type': 'continuous',
                    'phase': self._primary_name,
                }
            }

        # The 'segregated' model is a threshold-free blending (mutually-segregating
        # free-surface multi-fluid, e.g. damBreak4phase: blending default { type
        # segregated; }).
        if model == 'segregated':
            return {'default': {'type': 'segregated'}}

        # A stationary (fixed-bed) phase never becomes continuous — its blending
        # thresholds are `none` (bed tutorial: minFullyContinuousAlpha.solid none).
        def _coeffs(full_v, partial_v):
            out = {}
            for name in phase_names:
                if self._is_stationary(name):
                    out[f'minFullyContinuousAlpha.{name}'] = 'none'
                    out[f'minPartlyContinuousAlpha.{name}'] = 'none'
                else:
                    # Optional per-phase thresholds (boilingBed gas 0.7/0.5,
                    # liquid 0.5/0.3) override the uniform values, authored as
                    # `blendingFull.<phase>` / `blendingPartial.<phase>`.
                    pf = self._value(base + f'/blendingFull.{name}', '').strip()
                    pp = self._value(base + f'/blendingPartial.{name}', '').strip()
                    out[f'minFullyContinuousAlpha.{name}'] = self._number(pf) if pf else full_v
                    out[f'minPartlyContinuousAlpha.{name}'] = self._number(pp) if pp else partial_v
            return out

        result = {
            'default': {
                'type': model,
                **_coeffs(full, partial),
            }
        }

        # Optional second blending section: a named group with its own thresholds.
        # Named 'segregated' by default (bubbleColumn, aeratedStirredTank), but a
        # heat/mass-transfer case uses the matching selector name, e.g.
        # 'heatAndDiffusiveMassTransfer' (bubbleColumnEvaporating, thresholds 0/1).
        # Emitted only when authored, so single-section cases are unaffected.
        seg_partial = self._value(base + '/segregatedMinPartlyContinuousAlpha', '').strip()
        if seg_partial:
            seg_name = self._value(base + '/segregatedName', 'segregated')
            seg_full = self._number(self._value(base + '/segregatedMinFullyContinuousAlpha', str(full)))
            seg_partial_n = self._number(seg_partial)
            result[seg_name] = {'type': model, **_coeffs(seg_full, seg_partial_n)}

        return result

    def _pbe_stack_to_of(self, stack):
        """Convert a serialized model stack ([{_model, coeff:...}, ...]) into the
        OpenFOAM model-list form: a flat [name, {coeffs}, name, {coeffs}, ...]
        list (the same idiom the IATE sources use)."""
        out = []
        for entry in stack:
            if not isinstance(entry, dict):
                continue
            out.append(entry.get('_model'))
            out.append({k: self._number(v) for k, v in entry.items() if k != '_model'})
        return out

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

    def _phase_reacts(self, phase_name: str) -> bool:
        """A phase with authored chemistry/combustion (reactingPhaseModel) — currently
        carried on the per-phase combustion/chemistry elements."""
        base = RegionDB.getXPath(self._rname) + '/phaseInteractions/interactionModels/eulerEuler'
        for tag in ('rawPhaseChemistryProperties', 'rawPhaseCombustionProperties',
                    'phaseCombustion', 'phaseChemistry'):
            if not self._db.exists(base + '/' + tag):
                continue
            try:
                for el in self._db.getElements(base + '/' + tag):
                    if el.get('phase') == phase_name:
                        return True
            except (LookupError, ValueError, TypeError):
                continue
        return False

    def _thermo_is_multicomponent(self, phase_name: str) -> bool:
        """A phase whose authored per-phase thermo (structuredPhasePhysicalProperties)
        declares a multicomponentMixture is a multicomponentPhaseModel — the base
        material may be pure yet the phase dissolves species (dissolving liquid)."""
        base = RegionDB.getXPath(self._rname) + '/phaseInteractions/interactionModels/eulerEuler'
        if not self._db.exists(base + '/structuredPhasePhysicalProperties'):
            return False
        try:
            for el in self._db.getElements(base + '/structuredPhasePhysicalProperties'):
                if el.get('phase') != phase_name or not (el.text or '').strip():
                    continue
                data = yaml.safe_load(el.text)
                if isinstance(data, dict):
                    mix = (data.get('thermoType') or {}).get('mixture')
                    if mix == 'multicomponentMixture':
                        return True
        except (LookupError, ValueError, TypeError):
            return False
        return False

    def _is_mixture(self, mid) -> bool:
        """A phase material that is a species mixture (multicomponentMixture) →
        multicomponentPhaseModel in phaseProperties."""
        from foamflow.coredb.material_db import MaterialDB, MaterialType
        try:
            return MaterialDB.getType(str(mid)) == MaterialType.MIXTURE
        except (LookupError, ValueError, TypeError):
            return False

    def _is_stationary(self, phase_name: str) -> bool:
        """A phase flagged stationary (fixed-bed packed solid) on its interaction
        pair: pureStationaryPhaseModel + `none` blending thresholds."""
        for (_cont, disp), opts in self._pair_options.items():
            if disp == phase_name and (opts.get('stationaryPhase') or '').strip().lower() == 'true':
                return True
        return False

    def _phase_pair_options(self, mid: str) -> dict:
        name = self._material_phase_name(mid)
        for (_, dispersed), options in self._pair_options.items():
            if dispersed == name:
                return options
        return {}

    def _default_size_groups(self) -> list:
        """Size groups from the population balance's own sizing controls.

        FF-0061. Used only when a phase reaches the velocityGroup branch
        without an authored `sizeGroups` list -- i.e. via the PBE override,
        where the user sized the BALANCE (min/max/nGroups/sizingType) rather
        than the phase. The spacing is in sphere-equivalent DIAMETER, which is
        the quantity min/max are named for (`minDiameter`, `maxDiameter`) and
        the quantity `dSph` carries.

        All four controls are read. Reading three and spacing uniformly
        regardless of the fourth would drop a selection the user made on a page
        that offers it, which is the failure this fix exists to remove rather
        than to relocate. `manual` has no list to read here -- the balance page
        offers the option but no field to enter one -- so it falls back to
        uniform, and that gap is filed separately.
        """
        min_d = self._number(self._value(self._pbe_xpath + '/minDiameter', '1e-3'))
        max_d = self._number(self._value(self._pbe_xpath + '/maxDiameter', '12e-3'))
        n = self._number(self._value(self._pbe_xpath + '/nGroups', '5'))
        sizing = self._value(self._pbe_xpath + '/sizingType', 'uniform')
        try:
            n = int(n)
        except (TypeError, ValueError):
            n = 5
        if not isinstance(min_d, float) or not isinstance(max_d, float) or n < 1:
            return [{'dSph': min_d}]
        if n == 1:
            return [{'dSph': min_d}]
        if sizing == 'exponential' and min_d > 0 and max_d > 0:
            # Geometric progression from min to max: equal RATIOS rather than
            # equal differences, which is what an exponential group spacing
            # means for a diameter and what keeps the small-end groups resolved.
            ratio = (max_d / min_d) ** (1.0 / (n - 1))
            return [{'dSph': min_d * ratio ** i} for i in range(n)]
        step = (max_d - min_d) / (n - 1)
        return [{'dSph': min_d + step * i} for i in range(n)]

    def _value(self, xpath: str, default: str) -> str:
        return self._db.getValue(xpath) if self._db.exists(xpath) else default

    def _option(self, options: dict, key: str, default: str) -> str:
        return options.get(key) or default

    def _number(self, value: str):
        try:
            return float(value)
        except (TypeError, ValueError):
            return value

    def _apply_raw_phase_properties(self):
        xpath = RegionDB.getXPath(self._rname) + '/phaseInteractions/interactionModels/eulerEuler/rawPhaseProperties'
        raw = self._db.getValue(xpath) if self._db.exists(xpath) else ''
        if not raw or not raw.strip():
            return
        data = yaml.safe_load(raw) or {}
        if not isinstance(data, dict):
            return
        # A null value DELETES the generated key (e.g. a legacy flat PBE dict
        # replaced by a populationBalanceCoeffs block).
        for k, v in data.items():
            if v is None:
                self._data.pop(k, None)
            else:
                self._data[k] = v
