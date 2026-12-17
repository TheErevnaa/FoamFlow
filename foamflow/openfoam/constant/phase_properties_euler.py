# -*- coding: utf-8 -*-
"""Generate constant/phaseProperties for v13 multiphaseEuler solver."""

import logging

from foamflow.coredb.coredb import CoreDB, storedYamlText
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.surface_tension_db import SurfaceTensionDB
import foamflow.coredb.libdb as xml
from foamflow.openfoam.file_system import FileSystem
from foamflow.openfoam.constant.granular_phase import GranularPhaseConfig
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile
import yaml

logger = logging.getLogger(__name__)

#: FF-0072. `surfaceTensionCoefficientModel::New` is a DIFFERENT selection
#: table from `surfaceTensionModel::New`, and it registers exactly one type:
#: constantSurfaceTensionCoefficient.C:34-40 holds the only
#: addToRunTimeSelectionTable on it in the whole multiphaseEuler module. The
#: VoF table registers three, the GUI stores ONE model per pair, and this
#: writer used to forward whatever was stored -- so a model chosen while the
#: VoF table was on screen reached a dictionary whose table cannot construct
#: it, and v13 aborts at construction.
EULER_SURFACE_TENSION_TYPES = frozenset({'constant'})


def toEulerSurfaceTension(model, sigma):
    """Map a stored surface-tension model onto the multiphaseEuler table.

    `model` is what `SurfaceTensionDB.buildOpenFoamModel` returned and `sigma`
    the pair's scalar value from the surface-tension table. A type the Euler
    table registers passes through as the SAME object, so a caller can tell a
    mapping from a pass-through and report only the former. Anything else
    becomes `constant`, which is the only thing that table can construct.

    Module level and not a method so that a gate can drive it without a
    CoreDB, a FileSystem or a case root: FF-0072's tripwire could not see the
    correction while it lived behind PhasePropertiesEuler.build().
    """
    if not isinstance(model, dict):
        return {'type': 'constant', 'sigma': model}
    if model.get('type') in EULER_SURFACE_TENSION_TYPES:
        return model
    return {'type': 'constant', 'sigma': sigma}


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
        self._pbe_enabled = RegionDB.isPopulationBalanceOn(self._rname, self._db)  # MRMP: the region's own flag

        self._data = {
            'phases': phase_names,
        }

        reference_phase = self._value(
            _euler_base + '/referencePhase',
            ''
        ).strip()
        if reference_phase:
            self._data['referencePhase'] = reference_phase

        # A granular (gas-solid) system designates the continuous fluid as the
        # reference phase, matching the multiphaseEuler fluidisedBed tutorial --
        # unless the user chose "not written" (an empty element; GG-122, t171
        # LBend and fluidisedBedLaminar carry none, phaseSystem.C:211).
        if (self._has_granular and 'referencePhase' not in self._data
                and not self._db.exists(_euler_base + '/referencePhase')):
            self._data['referencePhase'] = primary_name

        if self._pbe_enabled:
            pbe_name = (self._db.getValue(self._pbe_xpath + '/name') if self._db.exists(self._pbe_xpath + '/name') else '').strip() or 'bubbles'
            self._data['populationBalances'] = [pbe_name]

        # AUD-111: the phases that will carry size groups, in phaseProperties
        # order -- v13 concatenates their groups into ONE ordered list.
        self._vg_names = [n for n in phase_names if n != primary_name and (
            self._pbe_enabled
            or self._option(self._phase_pair_options(name_to_mid[n]),
                            'diameterModel', 'constant') == 'velocityGroup')]

        # Per-phase sub-dictionaries
        for name in phase_names:
            mid = name_to_mid[name]
            self._data[name] = self._build_phase_dict(
                name, mid=mid, is_primary=(name == primary_name))
        self._check_size_group_order(phase_names)

        # Add PBE settings dictionary at the top level
        if self._pbe_enabled:
            pbe_name = (self._db.getValue(self._pbe_xpath + '/name') if self._db.exists(self._pbe_xpath + '/name') else '').strip() or 'bubbles'
            continuous_phase = self._db.getValue(self._pbe_xpath + '/continuousPhase') if self._db.exists(self._pbe_xpath + '/continuousPhase') else ''
            if not continuous_phase:
                continuous_phase = primary_name  # fallback to primary phase name

            # Structured coalescence / breakup model stacks (NestedModelForm
            # stacks serialized as YAML lists) -> populationBalanceCoeffs block,
            # e.g. coalescenceModels ( LehrMilliesMewes {} ). Emitted only when
            # authored, so the simple single-model PBE cases are unaffected.
            stacks = {}
            for of_key, db_key in (('coalescenceModels', 'coalescenceModelsTree'),
                                   ('binaryBreakupModels', 'binaryBreakupModelsTree'),
                                   ('breakupModels', 'breakupModelsTree')):
                raw = self._pbe_stack_raw(db_key).strip()
                if not raw:
                    continue
                import yaml
                lst = yaml.safe_load(raw)
                if isinstance(lst, list):
                    stacks[of_key] = self._pbe_stack_to_of(
                        lst, kind={'coalescenceModels': 'coalescence',
                                   'binaryBreakupModels': 'binaryBreakup',
                                   'breakupModels': 'breakup'}[of_key])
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
        for name1, name2 in _tension_pairs_ff0877(self, phase_names):  # FF-0877: skip only the granular/stationary pairs
            mid_pair = pair_mids.get((name1, name2), pair_mids.get((name2, name1)))
            if mid_pair:
                stored = SurfaceTensionDB.buildOpenFoamModel(
                    self._rname, mid_pair[0], mid_pair[1], self._db, force_model=True)
                # FF-0072. `force_model=True` skips the has-model guard, so
                # whatever the VoF table stored used to be emitted verbatim
                # into a block whose table registers `constant` alone. Map it,
                # and say so, because the selection being written is not the
                # one the user made and nothing else reports that.
                t = toEulerSurfaceTension(
                    stored,
                    SurfaceTensionDB.getConstant(
                        self._rname, mid_pair[0], mid_pair[1], self._db))
                if t is not stored:
                    logger.warning(
                        'FF-0072: the surface-tension model %r stored for the '
                        'pair (%s, %s) is not registered by multiphaseEuler; '
                        'that table registers %s alone, so `constant` with '
                        'sigma %s is written instead.',
                        stored.get('type') if isinstance(stored, dict) else stored,
                        name1, name2,
                        ', '.join(sorted(EULER_SURFACE_TENSION_TYPES)),
                        t['sigma'])
            else:
                t = {'type': 'constant', 'sigma': 0}  # FF-0877: v13's default for an unstored pair (was 0.07)
            pair_key = f"{name1}_{name2}"
            st_dict[pair_key] = t
        
        if st_dict:
            self._data['surfaceTension'] = st_dict
        elif self._has_granular:
            # Match the tutorial's empty surfaceTension {} for gas-solid systems.
            self._data['surfaceTension'] = {}

        _add_interface_compression(self, phase_names); self._apply_raw_phase_properties()  # interfaceCompression (t181, t186)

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
            # FF-0170: the user's choice is replaced, so say so.
            if pair.get('diameterModel') not in (None, '', 'constant'):  # R11.19: 'constant' is region_db's pair seed, not a choice
                self._noticePopulationBalanceGoverns(name, pair['diameterModel'])
        # The continuous fluid in a granular system carries no diameter model.
        if is_primary and self._has_granular:
            diameter_model = 'none'

        residual_alpha = _primary_residual_alpha(self) if is_primary and _primary_residual_alpha(self) else self._option(pair, 'residualAlpha', '1e-6')
        if is_primary and self._has_granular and not _primary_residual_alpha(self):  # WB-100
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
        # GG-310 follow-up: a SOLID-material phase (heSolidThermo) can only be
        # pureStationaryPhaseModel (see is_solid_material).
        _isothermal_phase = phase_type == 'pureIsothermalPhaseModel'   # GAP-V05-46/47
        if not is_primary and (self._option(pair, 'stationaryPhase', '').strip().lower() == 'true'
                               or is_solid_material(mid)):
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
        # GAP-V05-46/47: an isothermal phase keeps its isothermal variant when it
        # is stationary or multicomponent: v13 registers
        # pureStationaryIsothermalPhaseModel (SolidIsothermalPhaseModel,
        # phaseModels.C:134-160) and multicomponentIsothermalPhaseModel
        # (IsothermalThermophysicalTransportPhaseModel, phaseModels.C:198-226).
        # reactingPhaseModel below has no isothermal variant in v13.
        if _isothermal_phase:
            phase_type = {'pureStationaryPhaseModel': 'pureStationaryIsothermalPhaseModel',
                          'multicomponentPhaseModel': 'multicomponentIsothermalPhaseModel',
                          }.get(phase_type, phase_type)
        # A phase that additionally reacts (chemistry/combustion authored on it) is a
        # reactingPhaseModel (bubbleColumnEvaporatingReacting gas). Takes precedence
        # over multicomponentPhaseModel.
        if self._phase_reacts(name):
            if phase_type == 'multicomponentPhaseModel':
                phase_type = 'reactingPhaseModel'
            else:  # FA-A40-3: v13 phaseModels.C:228-247 reacting needs multicomponent
                from foamflow.openfoam.generation_report import GenerationReport
                GenerationReport.current().warn(
                    f'Phase {name}: per-phase combustion/chemistry needs a '
                    'multicomponent (species mixture) phase; it is ignored.')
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
            pbe_name = (self._db.getValue(self._pbe_xpath + '/name') if self._db.exists(self._pbe_xpath + '/name') else '').strip() or 'bubbles'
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
                    size_list = self._default_size_groups(name)
            shape_model = self._option(
                pair, 'velocityGroupShapeModel',
                # FF-0061. A phase routed here by the PBE override has no
                # per-pair shape model; the one the user authored is on the
                # balance page. Fall back to it rather than to the literal.
                self._value(self._pbe_xpath + '/shapeModel', 'spherical'))
            if shape_model == 'fractal':
                # AUD-011: fractal.C:90-91 reads Df and alphaC from every size
                # group with no default. They are authored once on the balance
                # page (a per-group sizeGroupsYaml entry wins) and written into
                # each group; a missing value is refused, never written blank.
                fractal = {key: self._value(self._pbe_xpath + '/' + leaf, '').strip()
                           for key, leaf in (('Df', 'fractalDf'), ('alphaC', 'fractalAlphaC'))}
                for group in size_list:
                    for key, text in fractal.items():
                        if key in group:
                            continue
                        if not text:
                            raise ValueError(
                                'phaseProperties.%s: the fractal shape model reads %s '
                                'for every size group and v13 has no default. Enter it '
                                'on the Population Balance tab of the Multiphase dialog.'
                                % (name, key))
                        group[key] = self._number(text)
            phase['velocityGroupCoeffs'] = {
                'populationBalance': pbe_name,
                'shapeModel': shape_model,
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
        elif diameter_model == 'fixedInterfacialArea':
            # MOD-023: fixedInterfacialAreaDiameter.C:104 reads a uniform
            # AvbyAlpha (default -1: look up the AvbyAlpha.<phase> field).
            # AUD-012: the default sends v13 to MUST_READ 0/AvbyAlpha.<phase>
            # (fixedInterfacialAreaDiameter.C:100-125), a field no writer here
            # produces, so the case aborts "cannot find file". AvbyAlpha is
            # therefore required: refused, never written blank.
            avb = self._option(pair, 'avbyAlpha', '').strip()
            if not avb:
                raise ValueError(
                    'phaseProperties.%s: the fixedInterfacialArea diameter model '
                    'needs AvbyAlpha (1/m, interfacial area per unit phase volume). '
                    'Enter it on the Diameter tab of the phase-pair dialog; without it '
                    'v13 looks for a 0/AvbyAlpha.%s field that is not written.'
                    % (name, name))
            phase['fixedInterfacialAreaCoeffs'] = {'AvbyAlpha': self._number(avb)}
        elif diameter_model == 'linearTsub':
            # MOD-023: linearTsubDiameter.C:51-64. liquidPhase is mandatory;
            # d1 0.00015, Tsub1 13.5, d2 0.0015, Tsub2 0 are lookupOrDefault
            # (blank = not written). saturationTemperature is mandatory
            # (saturationTemperatureModelNew.C:41-52: a bare number is a
            # constantTemperature).
            coeffs = {'liquidPhase': self._option(
                pair, 'linearTsubLiquidPhase', self.__dict__.get('_primary_name', ''))}
            for key, option in (('d1', 'linearTsubD1'), ('Tsub1', 'linearTsubTsub1'),
                                ('d2', 'linearTsubD2'), ('Tsub2', 'linearTsubTsub2')):
                text = self._option(pair, option, '').strip()
                if text:
                    coeffs[key] = self._number(text)
            coeffs['saturationTemperature'] = linearTsubSaturation(self, name, pair)
            phase['linearTsubCoeffs'] = coeffs
        # diameter_model == 'spherical' (MOD-023) reads nothing: the diameter is
        # derived from the phase's own interfacial area (sphericalDiameter.C).
        # diameter_model == 'none' carries no coeffs (continuous phases,
        # e.g. Grossetete liquid): the bare `diameterModel none;` is enough.

        # Maximum packing fraction for a dispersed granular (solid) phase.
        if granular is not None:
            phase['alphaMax'] = granular.alphaMax
            residual_alpha = self._option(pair, 'residualAlpha', '1e-6')
        elif not is_primary and self._option(pair, 'alphaMax', '').strip():
            # GG-790 (t182, t187 particles 0.62): phaseModel.C:124 reads
            # alphaMax from every phase (default 1.0); phasePressure uses it.
            phase['alphaMax'] = self._number(self._option(pair, 'alphaMax', '').strip())

        phase['residualAlpha'] = self._number(residual_alpha)
        return phase

    def _build_blending(self, phase_names: list[str]) -> dict:
        """Build the blending sub-dictionary.

        FF-0065. The body of this method moved to
        `blending_scope.effective_blending` so that the sections this writer
        emits and the sections the interfacial-model writers reason about are
        the same object built by the same code. A second derivation of what
        blending the case will have is the drift that let the drag writer
        know the constraint while four other concepts did not.

        Signature, attributes read and output are unchanged.
        """
        from foamflow.openfoam.constant.blending_scope import (
            effective_blending)
        return effective_blending(
            self._db, self._rname, phase_names, self._primary_name,
            self._has_granular, self._is_stationary)

    def _pbe_stack_to_of(self, stack, kind=None):
        """Convert a serialized model stack ([{_model, coeff:...}, ...]) into the
        OpenFOAM model-list form: a flat [name, {coeffs}, name, {coeffs}, ...]
        list (the same idiom the IATE sources use).

        AUD-019: with ``kind`` given, a model whose required coefficient is blank
        is refused rather than written without it (v13 has no default for it)."""
        out = []
        for entry in stack:
            if not isinstance(entry, dict):
                continue
            if kind:
                from foamflow.openfoam.constant import pbe_models
                absent = pbe_models.missing_required(kind, entry.get('_model'), entry)
                dsd = entry.get('daughterSizeDistributionModel')
                if dsd:
                    absent += pbe_models.missing_required('daughter', dsd, entry)
                if absent:
                    raise ValueError(
                        'phaseProperties population balance: the %s model %s needs '
                        '%s (v13 has no default for it). Enter it on the Population '
                        'Balance tab of the Multiphase dialog.'
                        % (kind, entry.get('_model'), ', '.join(absent)))
            out.append(entry.get('_model'))
            out.append({k: self._number(v) for k, v in entry.items()
                        if k != '_model' and not (isinstance(v, str) and not v.strip())})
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
        # GG-310 follow-up: a solid-material dispersed phase is stationary too.
        return phase_name in solid_phase_names(self._db, self._rname)

    def _phase_pair_options(self, mid: str) -> dict:
        name = self._material_phase_name(mid)
        for (_, dispersed), options in __import__('foamflow.openfoam.constant.euler_pairs', fromlist=['x']).primary_first_items(self._pair_options, self.__dict__.get('_primary_name')):  # LWB-093
            if dispersed == name:
                return options
        return {}

    def _check_size_group_order(self, phase_names):
        """AUD-111: populationBalanceModel.H:318-332 aborts "Size groups must be
        specified in order of their representative size" unless the groups of
        all velocity groups, concatenated in phase order, increase strictly,
        and populationBalanceModel.C:736 needs at least three of them."""
        flat = []
        for n in phase_names:
            vg = self._data[n].get('velocityGroupCoeffs')
            if not vg:
                continue
            if not vg['sizeGroups']:
                raise ValueError(
                    'phaseProperties.%s: no size groups were assigned to this phase; '
                    'raise the number of groups on the Population Balance tab (at '
                    'least one per phase, three in total) or list diameters on the phase.' % n)
            for g in vg['sizeGroups']:
                flat.append((n, g.get('dSph') if isinstance(g, dict) else g))
        if not flat:
            return
        if len(flat) < 3:
            raise ValueError(
                'phaseProperties: the population balance has %d size group(s); v13 '
                'needs at least three (populationBalanceModel.C:736). Raise the '
                'number of groups on the Population Balance tab or list more '
                'diameters on the phase.' % len(flat))
        for pn, d in flat:  # FA-A78-10: sizeGroup.C:98-99 cubes dSph for the group volume
            if isinstance(d, float) and not (0.0 < d < float('inf')):
                raise ValueError(
                    'phaseProperties.%s: size group diameter dSph %g must be a finite positive '
                    'number; set positive Minimum / Maximum Diameters on the Population '
                    'Balance tab.' % (pn, d))
        for (pa, a), (pb, b) in zip(flat, flat[1:]):
            if not (isinstance(a, float) and isinstance(b, float)):
                raise ValueError(
                    'phaseProperties: size group diameters must be numbers (got %r, %r).'
                    % (a, b))
            if a >= b:
                raise ValueError(
                    'phaseProperties: size groups must increase strictly across the '
                    'population balance, in phase order (populationBalanceModel.H:318-332): '
                    'dSph %g (%s) is followed by %g (%s). Give each phase its own '
                    'increasing, non-overlapping range.' % (a, pa, b, pb))

    def _default_size_groups(self, name=None) -> list:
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
        than to relocate. FF-0125 removed the `manual` option, which had no
        field; an explicit list is the phase's `sizeGroups`. A legacy project
        still carrying `manual` is spaced uniformly, as the dialog reloads it.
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
            groups = [{'dSph': min_d}]
        elif n == 1:
            groups = [{'dSph': min_d}]
        elif sizing == 'exponential' and min_d > 0 and max_d > 0:
            # Geometric progression from min to max: equal RATIOS rather than
            # equal differences, which is what an exponential group spacing
            # means for a diameter and what keeps the small-end groups resolved.
            ratio = (max_d / min_d) ** (1.0 / (n - 1))
            groups = [{'dSph': min_d * ratio ** i} for i in range(n)]
        else:
            step = (max_d - min_d) / (n - 1)
            groups = [{'dSph': min_d + step * i} for i in range(n)]
        # AUD-111: with two or more velocity-group phases every one used to get
        # this same list, so sizes repeated at the phase boundary and v13
        # aborted. Split the ONE [min, max] list into contiguous runs, one per
        # phase, in phaseProperties order (earlier phases take the remainder).
        vg = getattr(self, '_vg_names', None) or []
        if name in vg and len(vg) > 1:
            k, total = len(vg), len(groups)
            base, extra = divmod(total, k)
            idx = vg.index(name)
            start = idx * base + min(idx, extra)
            groups = groups[start:start + base + (1 if idx < extra else 0)]
        return groups

    def _value(self, xpath: str, default: str) -> str:
        return self._db.getValue(xpath) if self._db.exists(xpath) else default

    def _noticePopulationBalanceGoverns(self, phase: str, requested: str):
        """FF-0170: say that the population balance overrides the phase's
        diameter model. A queued notice, not a dialog, for the reason
        FF-0112's `_noticeKineticTheoryGoverns` gives: case generation also
        runs headless, where a modal box would wait forever."""
        try:
            from foamflow.openfoam.boundary_conditions.boundary_condition import (
                raiseFieldNotice)
        except Exception:
            return
        text = ('phaseProperties.%s: the population balance is enabled, so '
                'this dispersed phase is written with diameterModel '
                'velocityGroup. The selected diameter model %s is kept but not '
                'applied -- disable the population balance to use it.'
                % (phase, requested))
        try:
            raiseFieldNotice(text)
        except Exception:
            logger.warning('population-balance notice not delivered: %s', text,
                           exc_info=True)

    def _option(self, options: dict, key: str, default: str) -> str:
        return options.get(key) or default

    def _number(self, value: str):
        try:
            return float(value)
        except (TypeError, ValueError):
            return value

    def _apply_raw_phase_properties(self):
        xpath = RegionDB.getXPath(self._rname) + '/phaseInteractions/interactionModels/eulerEuler/rawPhaseProperties'
        raw = storedYamlText(xpath, self._db.getValue(xpath)) if self._db.exists(xpath) else ''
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

    # FF-0125. The balance page's two model combos are stored twice: as the
    # scalar `coalescenceModel` / `breakupModel` and as the one-entry stack
    # the dialog derives from it. Only the stack is read, so a project saved
    # before the stack leaves existed emitted `coalescenceModels ()`. The
    # stack stays authoritative whenever its leaf exists (the dialog writes an
    # EMPTY leaf for 'none'); only an absent leaf is seeded from the scalar,
    # with the dialog's own mapping -- breakup -> binaryBreakupModels.
    _PBE_SCALAR_FOR_STACK = {
        'coalescenceModelsTree': 'coalescenceModel',
        'binaryBreakupModelsTree': 'breakupModel',
    }

    def _pbe_stack_raw(self, db_key: str) -> str:
        xpath = self._pbe_xpath + '/' + db_key
        if self._db.exists(xpath):
            return self._db.getValue(xpath) or ''
        scalar = self._PBE_SCALAR_FOR_STACK.get(db_key)
        if not scalar:
            return ''
        model = self._value(self._pbe_xpath + '/' + scalar, 'none').strip()
        if not model or model == 'none':
            return ''
        return yaml.safe_dump([{'_model': model}])

    def _chosen(self, base: str) -> bool:
        """FF-0086: was the stored blending model CHOSEN, or is it the seed?

        Every new region is seeded with `<model>linear</model>`, so the
        stored string cannot tell a default from a choice. The Multiphase
        dialog records `modelChosen` when the user sets the model; only an
        unchosen `linear` takes the kinetic-theory default `continuous`.
        """
        return self._value(base + '/modelChosen', '').strip() == 'true'


HEAT_TRANSFER_LIMITED = 'heatTransferLimitedPhaseChange'


def impurePhases(phases, rname=None, db=None):
    """The phases of a phase-change pair that v13 does not solve as pure.

    `phases` is the pair as written to fvModels ("(gas liquid)"). A phase is
    non-pure on exactly the terms PhasePropertiesEuler.build types it
    multicomponentPhaseModel or reactingPhaseModel: its material is a
    mixture, its authored per-phase thermo is a multicomponentMixture, or it
    carries chemistry/combustion. `rname=None` asks every region.
    """
    import re
    from foamflow.coredb.material_db import MaterialDB
    names = re.findall(r'[A-Za-z_][\w.:]*', str(phases or ''))
    if not names:
        return []
    db = db or CoreDB()
    try:
        regions = [rname] if rname is not None else list(db.getRegions())
    except (LookupError, ValueError, TypeError, AttributeError):
        regions = ['']
    found = []
    for region in regions:
        try:
            mids = [RegionDB.getMaterial(region)] + list(RegionDB.getSecondaryMaterials(region))
        except (LookupError, ValueError, TypeError, AttributeError):
            continue
        by_name = {}
        for mid in mids:
            try:
                by_name[MaterialDB.getOpenfoamName(mid)] = mid
            except (LookupError, ValueError, TypeError, AttributeError):
                continue
        probe = PhasePropertiesEuler.__new__(PhasePropertiesEuler)
        probe._rname, probe._db = region, db
        for name in names:
            if name in found or name not in by_name:
                continue
            if (probe._is_mixture(by_name[name]) or probe._thermo_is_multicomponent(name)
                    or probe._phase_reacts(name)):
                found.append(name)
    return found


def heatTransferLimitedPuritySentence(phases, impure):
    return (f'Phase change "heatTransferLimitedPhaseChange" is set for the phases '
            f'{phases}, but {", ".join(impure)} is a mixture or a reacting phase. OpenFOAM '
            f'v13\'s heat-transfer limited model supports pure phases only -- it '
            f'transfers no species -- so the solver stops at start-up. Choose '
            f'"Mass-diffusion limited" in Setup > Models > Multiphase > Heat & Mass '
            f'Transfer, or make both phases single-species materials.')


def impurePhaseChangeError(db=None):
    """The refusal for a heatTransferLimitedPhaseChange on a non-pure pair, or ''.

    OpenFOAM v13 heatTransferLimitedPhaseChange.H:38 "only supports pure
    phases": its constructor (.C:158) hands phaseChange an empty species
    wordList(), and phaseChange::setSpecies (phaseChange.C:181-195) stops with
    "... for two phases gas and liquid but phase gas has multiple species"
    when either phase is multicomponent (run_case on test_175_
    bubbleColumnEvaporating with mechanism=heatTransferLimitedPhaseChange,
    2026-10-23: L4/L5 FAIL rc=1 with exactly that fatal). Both routes the
    writer emits the model from are checked: the Phase Change editor (any
    mechanism but massDiffusionLimitedPhaseChange, as the writer branches)
    and the wall-boiling stack's `kind: heatTransferLimitedPhaseChange` rows.
    A loaded project that already holds such a pair is refused here by
    name, never silently dropped.
    """
    from foamflow.openfoam.feature_availability import should_emit_feature
    db = db or CoreDB()
    try:
        settings = ModelsDB.getConstantFvModels(db)
    except (LookupError, ValueError, TypeError, AttributeError):
        return ''
    pairs = []
    pc = settings.get('phaseChange') or {}
    if (pc.get('mechanism') == HEAT_TRANSFER_LIMITED  # FF-0790: only HTL; the coefficient mechanisms below
            and should_emit_feature(db, 'phase_change', pc.get('enabled'), 'phaseChange')):
        pairs.append(pc.get('phases', ''))
    wb_raw = (settings.get('wallBoilingModels') or '').strip()
    if wb_raw and should_emit_feature(db, 'wall_boiling', True, 'wallBoilingModels'):
        try:
            entries = yaml.safe_load(wb_raw) or []
        except yaml.YAMLError:
            entries = []
        for entry in entries if isinstance(entries, list) else []:
            if isinstance(entry, dict) and entry.get('kind') == HEAT_TRANSFER_LIMITED:
                pairs.append(entry.get('phases', '(liquid gas)'))
    for phases in pairs:
        impure = impurePhases(phases, db=db)
        if impure:
            return heatTransferLimitedPuritySentence(phases, impure)
    return ''


def _euler_xpath(writer) -> str:
    return (RegionDB.getXPath(writer._rname)
            + '/phaseInteractions/interactionModels/eulerEuler')


def _primary_residual_alpha(writer) -> str:
    """The primary (continuous) phase's residualAlpha, authored on
    `eulerEuler/primaryResidualAlpha`; '' when unset (t181 damBreak4phase and
    t186 mixerVessel2DMRF set water 1e-3; the writer hardcoded 1e-6 because the
    primary phase has no pair to carry it). Handover: no widget writes it yet.
    """
    xp = _euler_xpath(writer) + '/primaryResidualAlpha'
    if not writer._db.exists(xp):
        return ''
    return (writer._db.getValue(xp) or '').strip()


def eulerPhaseOrder(rname, db=None) -> list:
    """GG-266 (Euler part): the region's phase material ids in the order the
    phaseProperties `phases` list is written -- eulerEuler/phaseOrder (OpenFOAM
    names, possibly partial) first, then the rest primary first. The rule
    PhasePropertiesEuler.build applies; the Multiphase dialog's order list and
    the material selector's written order (phase_order.py, r2fix2-N) read it
    so the GUI shows what the writer writes."""
    from foamflow.coredb.material_db import MaterialDB
    db = db or CoreDB()
    primary = RegionDB.getMaterial(rname)
    mids = [m for m in [primary] + list(RegionDB.getSecondaryMaterials(rname)) if m]
    by_name = {MaterialDB.getOpenfoamName(m): m for m in mids}
    xp = (RegionDB.getXPath(rname)
          + '/phaseInteractions/interactionModels/eulerEuler/phaseOrder')
    raw = (db.getValue(xp) or '').strip() if db.exists(xp) else ''
    ordered = [by_name[n] for n in raw.replace(',', ' ').split() if n in by_name]
    ordered = list(dict.fromkeys(ordered))
    return ordered + [m for m in mids if m not in ordered]


def solid_phase_names(db, rname) -> set:
    """GG-310 follow-up: OpenFOAM names of the region's non-primary phases
    whose material is a SOLID -- stationary at write time whether or not the
    Multiphase dialog has saved the pair flag (see is_solid_material). Read
    through `db`, so a writer handed its own db needs no global CoreDB."""
    from foamflow.coredb.material_db import MaterialDB
    try:
        xp = RegionDB.getXPath(rname) + '/secondaryMaterials'
        mids = (db.getValue(xp) or '').split() if db.exists(xp) else []
    except (LookupError, AttributeError, TypeError):
        return set()
    out = set()
    for mid in mids:
        if is_solid_material(mid):
            try:
                out.add(MaterialDB.getOpenfoamName(mid))
            except (LookupError, ValueError, TypeError):
                pass
    return out


def is_solid_material(mid) -> bool:
    """GG-310 follow-up (handover from G): the phase's material is a SOLID.

    G writes such a phase's physicalProperties as heSolidThermo (v13
    multiphaseEuler/bed physicalProperties.solid). v13 builds a solidThermo
    phase only through pureStationaryPhaseModel = SolidThermalPhaseModel<
    StationaryPhaseModel<SolidThermoPhaseModel<phaseModel, solidThermo>>>
    (multiphaseEuler/phaseSystem/phaseModels/phaseModels.C:85-104), so it is a
    stationary phase whether or not the pair flag was saved."""
    if not mid:
        return False
    try:
        from foamflow.base.material.material import Phase
        from foamflow.coredb.material_db import MaterialDB
        return MaterialDB.getPhase(str(mid)) == Phase.SOLID
    except (LookupError, ValueError, TypeError):
        return False


def _add_interface_compression(writer, phase_names) -> None:
    """`interfaceCompression { <a>_<b> <cAlpha>; }` (t181 damBreak4phase, t186
    mixerVessel2DMRF: 1 on every pair).

    v13 phaseSystem.C:243-251 builds cAlphas_ from the optional
    `interfaceCompression` sub-dictionary through generateInterfacialValues,
    keyed by unordered phase interface; absent means no compression on any
    interface. Authored on `eulerEuler/interfaceCompression` as text: a bare
    number applies to every phase pair, or `<a>_<b> <value>` entries name
    pairs. Empty or absent writes nothing, as before. Handover: no widget
    writes it yet.
    """
    xp = _euler_xpath(writer) + '/interfaceCompression'
    raw = (writer._db.getValue(xp) or '').strip() if writer._db.exists(xp) else ''
    if not raw:
        return
    from itertools import combinations
    toks = raw.replace(';', ' ').split()
    out = {}
    if len(toks) == 1:
        for a, b in combinations(phase_names, 2):
            out[f'{a}_{b}'] = writer._number(toks[0])
    else:
        from itertools import permutations
        valid = {f'{a}_{b}' for a, b in permutations(phase_names, 2)}
        for key, val in zip(toks[0::2], toks[1::2]):
            if key in valid:
                out[key] = writer._number(val)
    if out:
        writer._data['interfaceCompression'] = out


#: Pair options of the linearTsub saturation temperature model (ml-wsat).
LINEAR_TSUB_SATURATION_OPTIONS = {
    'type': 'linearTsubSaturationType',
    'value': 'linearTsubSaturationTemperature',
    'A': 'linearTsubSaturationA',
    'B': 'linearTsubSaturationB',
    'C': 'linearTsubSaturationC',
    'coefficients': 'linearTsubSaturationCoefficients',
}


def linearTsubSaturation(writer, name, pair):
    """linearTsubCoeffs.saturationTemperature (linearTsubDiameter.C:66-72 ->
    saturationTemperatureModel::New). constant (the default) is written as the
    bare number v13 reads as constantTemperature; Antoine / polynomial as the
    checked sub-dict (foamflow/base/saturation_models.py)."""
    from foamflow.base.saturation_models import SaturationModelError, saturation_temperature_dict
    opt = LINEAR_TSUB_SATURATION_OPTIONS
    model = writer._option(pair, opt['type'], 'constant').strip() or 'constant'
    if model == 'constant':
        return writer._number(writer._option(pair, opt['value'], '373.15').strip())
    try:
        return saturation_temperature_dict(model, coeffs={
            k: writer._option(pair, opt[k], '') for k in ('A', 'B', 'C', 'coefficients')})
    except SaturationModelError as e:
        raise ValueError('phaseProperties.%s: the linearTsub saturation temperature: %s '
                         '(Diameter tab of the phase-pair dialog).' % (name, e)) from None


def phaseIsMulticomponent(db, rname, mid) -> bool:
    """FA-A40-3: whether a phase is written as a multicomponent phase (its
    material is a mixture or its authored thermo is a multicomponentMixture),
    the only kind v13 can make a reactingPhaseModel of (phaseModels.C:231-247,
    rhoFluidMulticomponentThermo)."""
    from types import SimpleNamespace
    from foamflow.coredb.material_db import MaterialDB
    probe = SimpleNamespace(_rname=rname, _db=db)
    return (PhasePropertiesEuler._is_mixture(probe, mid)
            or PhasePropertiesEuler._thermo_is_multicomponent(
                probe, MaterialDB.getOpenfoamName(mid)))


# T9-P2 (owner, 2026-11-24): the phase the Species & Combustion combustion model runs in reacts too
# (reactingPhaseModel, phaseModels.C:228-253; ReactingPhaseModel.C:44), as a phase with a Per-Phase Sources
# entry does. Wrapped here so no cited line above moves.
_phase_reacts_before_t9_p2 = PhasePropertiesEuler._phase_reacts


def _phase_reacts_t9_p2(self, phase_name: str) -> bool:
    if _phase_reacts_before_t9_p2(self, phase_name):
        return True
    from foamflow.openfoam.constant.phase_combustion_properties import model_reacting_phase
    return bool(phase_name) and model_reacting_phase(self._rname, self._db) == phase_name


PhasePropertiesEuler._phase_reacts = _phase_reacts_t9_p2


# T9-P2b (owner, 2026-11-24): a Phase type chosen per phase in Models > Multiphase (euler_phase_type.py) is
# the phase's type in phaseProperties; without a choice the automatic rule above stands, so cases without a
# choice do not change. Whether a phase reacts (reactingPhaseModel, phaseModels.C:229-247) and whether it is
# pure for phase change follow the choice too. Wrapped so no cited line above moves.
from foamflow.openfoam.constant import euler_phase_type as _ept  # noqa: E402

_build_phase_dict_before_t9_p2b = PhasePropertiesEuler._build_phase_dict


def _build_phase_dict_t9_p2b(self, name, mid, is_primary):
    phase = _build_phase_dict_before_t9_p2b(self, name, mid, is_primary)
    chosen = _ept.chosen_type_by_mid(self._rname, mid, self._db)
    if chosen and isinstance(phase, dict):
        phase['type'] = chosen
    return phase


PhasePropertiesEuler._build_phase_dict = _build_phase_dict_t9_p2b
_phase_reacts_before_t9_p2b = PhasePropertiesEuler._phase_reacts


def _phase_reacts_t9_p2b(self, phase_name: str) -> bool:
    chosen = _ept.chosen_phase_type(self._rname, phase_name, self._db)
    if chosen:
        return chosen in _ept.REACTING
    return _phase_reacts_before_t9_p2b(self, phase_name)


PhasePropertiesEuler._phase_reacts = _phase_reacts_t9_p2b
_impurePhases_before_t9_p2b = impurePhases


def impurePhases(phases, rname=None, db=None):  # noqa: F811
    """As above, with a chosen Phase type deciding for its phase: a pure* type is pure (purePhaseModel builds
    rhoFluidThermo, phaseModels.C:51-69), a multicomponent or reacting type is not."""
    import re
    found = _impurePhases_before_t9_p2b(phases, rname, db)
    db = db or CoreDB()
    try:
        regions = [rname] if rname is not None else list(db.getRegions())
    except (LookupError, ValueError, TypeError, AttributeError):
        regions = ['']
    out = []
    for name in re.findall(r'[A-Za-z_][\w.:]*', str(phases or '')):
        if name in out:
            continue
        chosen = next((c for c in (_ept.chosen_phase_type(r, name, db) for r in regions) if c), '')
        if (chosen in _ept.MULTICOMPONENT) if chosen else (name in found):
            out.append(name)
    return out


# T9-P2b: the phase-type wraps keep the wrapped method reachable, so
# inspect.getsource (which follows __wrapped__) still reads the original body.
_build_phase_dict_t9_p2b.__wrapped__ = _build_phase_dict_before_t9_p2b
_phase_reacts_t9_p2b.__wrapped__ = _phase_reacts_before_t9_p2b


# ------------------------------------------------------------ FF-0790
# Appended so no cited line moves (FF-H712). The purity rule above is heatTransferLimited
# only. The two coefficient mechanisms the writer emits (fv_models_constant, GAP-V04-4/5):
# * coefficientMassTransfer (src/fvModels/general/massTransfer/coefficientMassTransfer.C,
#   massTransfer.C) has no species handling: any pair is valid.
# * coefficientPhaseChange (src/fvModels/general/phaseChange/coefficientPhaseChange.C:110)
#   reads the optional `specie` / `species` (phaseChange.C:95-118) and phaseChange::setSpecies
#   (phaseChange.C:179-217) stops when a phase is multicomponent and no species is given,
#   when species are given for two pure phases, and when more than one specie is given while
#   one phase is pure.
COEFFICIENT_PHASE_CHANGE = 'coefficientPhaseChange'


def coefficientSpecies(text) -> list:
    """The species of the coefficientPhaseChange Species field ('H2O', '(H2O CO2)')."""
    return str(text or '').replace('(', ' ').replace(')', ' ').split()


def coefficientPhaseChangeSpeciesProblem(phases, species, impure) -> str:
    """'' when v13 phaseChange::setSpecies accepts `species` for the pair, else why not."""
    names = coefficientSpecies(phases)
    if impure and not species:
        return (f'Phase change "coefficientPhaseChange" is set for the phases {phases}, but '
                f'{", ".join(impure)} has multiple species, and no Species is given. OpenFOAM v13 '
                f'(phaseChange::setSpecies) stops at start-up with "Mixture transfer specified ... but '
                f'phase {impure[0]} has multiple species". Enter the transferred specie(s) in Species '
                f'(for example H2O) in Setup > Models > Multiphase > Heat & Mass Transfer, or choose '
                f'"Coefficient mass transfer", which transfers the whole phase.')
    if species and not impure:
        return (f'Phase change "coefficientPhaseChange" names the Species {" ".join(species)}, but both '
                f'phases {phases} are pure. OpenFOAM v13 (phaseChange::setSpecies) stops at start-up with '
                f'"Specie transfer specified ... for two pure phases". Clear Species, or make the phase '
                f'that holds the specie a mixture.')
    if len(species) > 1 and len(set(impure)) < 2:
        pure = [n for n in names if n not in impure]
        return (f'Phase change "coefficientPhaseChange" names {len(species)} species '
                f'({" ".join(species)}), but phase {", ".join(pure)} is pure. OpenFOAM v13 '
                f'(phaseChange::setSpecies) stops at start-up with "Multi-specie transfer specified ... '
                f'is pure". Name one specie, or make both phases mixtures.')
    return ''


def coefficientPhaseChangeError(db=None) -> str:
    """The refusal for a coefficientPhaseChange whose Species v13 cannot set, or ''."""
    from foamflow.openfoam.feature_availability import should_emit_feature
    db = db or CoreDB()
    try:
        settings = ModelsDB.getConstantFvModels(db)
    except (LookupError, ValueError, TypeError, AttributeError):
        return ''
    pc = settings.get('phaseChange') or {}
    if (pc.get('mechanism') != COEFFICIENT_PHASE_CHANGE
            or not should_emit_feature(db, 'phase_change', pc.get('enabled'), 'phaseChange')):
        return ''
    phases = pc.get('phases', '')
    return coefficientPhaseChangeSpeciesProblem(phases, coefficientSpecies(pc.get('species', '')),
                                                impurePhases(phases, db=db))


_impurePhaseChangeError_before_ff0790 = impurePhaseChangeError


def impurePhaseChangeError(db=None):  # noqa: F811
    """heatTransferLimited purity (above), then the coefficientPhaseChange species rule."""
    return _impurePhaseChangeError_before_ff0790(db) or coefficientPhaseChangeError(db)


# ---- FF-0877: surfaceTension skips only the pairs with a granular or stationary phase ---------------------------
# v13 phaseSystem::sigma (phaseSystem.C:507-522) gives an unlisted pair sigma 0; the bed tutorial lists air_water
# alone beside its stationary solid. Emptying the table whenever any granular phase exists lost a gas-liquid sigma.
def _tension_pairs_ff0877(writer, phase_names):
    from itertools import combinations
    granular = {writer._material_phase_name(mid) for mid in writer._granular_by_mid}
    return [(a, b) for a, b in combinations(phase_names, 2)
            if not ({a, b} & granular) and not writer._is_stationary(a) and not writer._is_stationary(b)]


# ---- NEW-L9-1 (AB1.C2-FIX L11): is the phase WRITTEN as a multicomponent phase? --------------------------------
# One answer for the phaseProperties writer and the thermophysical-transport writer and dialogs: the type this module
# writes for the phase is multicomponentPhaseModel, multicomponentIsothermalPhaseModel or reactingPhaseModel
# (rhoFluidMulticomponentThermo, phaseModels.C:163-247). In the writer's order: a rawPhaseProperties phase dict with a
# type replaces the whole phase (_apply_raw_phase_properties), else the chosen Phase type (_build_phase_dict_t9_p2b),
# else the automatic rule (a mixture material or a multicomponentMixture per-phase thermo; a reacting tag on a pure
# phase is ignored with a warning and the phase stays pure). Appended so no cited line moves (FF-H712).
def writtenPhaseIsMulticomponent(db, rname, phase_name) -> bool:
    from foamflow.coredb.material_db import MaterialDB
    if not phase_name or rname is None:
        return False
    db = db or CoreDB()
    try:
        xpath = RegionDB.getXPath(rname) + '/phaseInteractions/interactionModels/eulerEuler/rawPhaseProperties'
        raw = storedYamlText(xpath, db.getValue(xpath)) if db.exists(xpath) else ''
        data = yaml.safe_load(raw) if raw and raw.strip() else None
        body = data.get(phase_name) if isinstance(data, dict) else None
        if isinstance(body, dict) and str(body.get('type', '')).strip() in _ept.PHASE_TYPES:
            return str(body['type']).strip() in _ept.MULTICOMPONENT
    except (LookupError, ValueError, TypeError, AttributeError, yaml.YAMLError):
        pass
    chosen = _ept.chosen_phase_type(rname, phase_name, db)
    if chosen:
        return chosen in _ept.MULTICOMPONENT
    # The region's phases come from the one phase list (vof_phases, primary first); the material by its name.
    from foamflow.openfoam.v13.vof_clouds import vof_phases
    try:
        in_region = phase_name in [n for n, _p in vof_phases(rname)]
        materials = [str(m[0]) for m in MaterialDB.getMaterials()] if in_region else []
    except (LookupError, ValueError, TypeError, AttributeError):
        materials = []
    for mid in materials:
        try:
            if MaterialDB.getOpenfoamName(mid) == phase_name:
                return bool(phaseIsMulticomponent(db, rname, mid))
        except (LookupError, ValueError, TypeError, AttributeError):
            continue
    from types import SimpleNamespace
    return bool(PhasePropertiesEuler._thermo_is_multicomponent(SimpleNamespace(_rname=rname, _db=db), phase_name))
