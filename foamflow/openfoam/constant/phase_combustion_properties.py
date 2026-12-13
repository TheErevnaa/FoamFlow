# -*- coding: utf-8 -*-
"""Structured per-phase combustion + chemistry writers for multiphaseEuler reacting
phases (bubbleColumnEvaporatingReacting, titaniaSynthesis). Emit
constant/combustionProperties.<phase> and constant/chemistryProperties.<phase> from
structured eulerEuler/phaseCombustion + eulerEuler/phaseChemistry elements, retiring
the rawPhaseCombustionProperties / rawPhaseChemistryProperties YAML hooks."""
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile
from foamflow.coredb.coredb import CoreDB
from foamflow.coredb.region_db import RegionDB
from foamflow.openfoam.file_system import FileSystem
import foamflow.coredb.libdb as xml


class _PhaseCombustionBase(DictionaryFile):
    _ELEMENT = ''
    _OBJECT = ''

    def __init__(self, rname: str, phase_name: str):
        super().__init__(FileSystem.caseRoot(), self.constantLocation(rname),
                         f'{self._OBJECT}.{phase_name}')
        self._rname = rname
        self._phase_name = phase_name
        self._db = CoreDB()

    def _element(self):
        base = (RegionDB.getXPath(self._rname)
                + '/phaseInteractions/interactionModels/eulerEuler')
        if not self._db.exists(base + '/' + self._ELEMENT):
            return None
        from foamflow.openfoam.feature_availability import should_emit_feature
        if not should_emit_feature(
                self._db, 'per_phase_sources', True,
                model_name='perPhaseSources'):
            return None
        for el in self._db.getElements(base + '/' + self._ELEMENT):
            if el.get('phase') == self._phase_name:
                return el
        return None

    @staticmethod
    def _num(value):
        try:
            return float(value)
        except (TypeError, ValueError):
            return value

    @staticmethod
    def _text(el, tag):
        """Null-safe read of a child element's text. ``libdb.getText`` calls
        ``.text`` on the found element and raises AttributeError when the child
        is absent; every caller here expects ``None`` so a ``or <default>``
        fallback applies (a structured phaseChemistry/phaseCombustion element
        may legitimately omit optional children such as odeSolver)."""
        child = xml.getElement(el, tag)
        return child.text if child is not None else None


class PhaseCombustionProperties(_PhaseCombustionBase):
    """constant/combustionProperties.<phase>: the combustion model + its coeffs."""
    _ELEMENT = "phaseCombustion"
    _OBJECT = "combustionProperties"

    def build(self):
        if self._data is not None:
            return self
        el = self._element()
        if el is None:
            return self
        model = self._text(el, 'model') or 'PaSR'
        # FA-RP3-11: only OpenFOAM 13 combustion models, each with the
        # coefficients it reads (src/combustionModels; see _combustionDict
        # at the end of this module). An unknown model is refused with a
        # generation error and no file is written.
        self._data = _combustionDict(self, el, model)
        return self


class PhaseChemistryProperties(_PhaseCombustionBase):
    """constant/chemistryProperties.<phase>: chemistry solver + ODE coeffs +
    ``#include "reactions.<phase>"``."""
    _ELEMENT = "phaseChemistry"
    _OBJECT = "chemistryProperties"

    def build(self):
        if self._data is not None:
            return self
        el = self._element()
        if el is None:
            return self
        self._include = (self._text(el, 'reactionsInclude') or '').strip()
        self._data = {
            'chemistryType': {'solver': self._text(el, 'solver') or 'EulerImplicit'},
            'chemistry': self._text(el, 'chemistry') or 'on',
            'initialChemicalTimeStep': self._num(self._text(el, 'initialChemicalTimeStep') or '1e-07'),
        }
        solver = self._data['chemistryType']['solver']
        if solver == 'EulerImplicit':
            self._data['EulerImplicitCoeffs'] = {
                'cTauChem': self._num(self._text(el, 'cTauChem') or __import__('foamflow.openfoam.constant.chemistry_properties', fromlist=['x']).storedCTauChem())}
        self._data['odeCoeffs'] = {
            # FF-0083. Was 'Rosenbrock43', which v13's ODESolver table does
            # not register -- the Rosenbrock family is 12/23/34 -- so a phase
            # whose chemistry solver is `ode` died in ODESolverNew.C with the
            # valid list. The block is dead under the EulerImplicit default at
            # :92, which is why every generated case survived it, but `ode` is
            # GUI-reachable through fvmodel_editor and the validator accepts it.
            # Rosenbrock34 is what the other chemistry writer already defaults
            # to (chemistry_properties.py), so the two now agree.
            'solver': self._text(el, 'odeSolver') or 'Rosenbrock34',
            'absTol': self._num(self._text(el, 'absTol') or '1e-8'),
            'relTol': self._num(self._text(el, 'relTol') or '0.01'),
        }
        return self

    def write(self):
        super().write()
        if getattr(self, '_include', '') and self._data:
            with open(self.fullPath(), 'a') as f:
                f.write(f'\n#include "{self._include}"\n')


# FA-RP3-11: the OpenFOAM 13 combustion models (src/combustionModels/*,
# addToRunTimeSelectionTable) and the coefficients each reads.
COMBUSTION_MODELS = ('none', 'laminar', 'PaSR', 'EDC', 'infinitelyFastChemistry', 'diffusion',
                     'zoneCombustion')  # RV-MESH-2: zoneCombustion.C:36
_EDC_OPTIONAL = ('C1', 'C2', 'Cgamma', 'Ctau', 'exp1', 'exp2')
# RV-MESH-2: FSD is an OpenFOAM 13 model but cannot run in a multiphaseEuler phase: it looks up
# the compressible LES model under the bare name "momentumTransport" (FSD.C:179-182), while a
# phase's model is a phaseCompressible model renamed "momentumTransport.<phase>"
# (momentumTransportModel.C:112).
_NOT_FOR_A_PHASE = {'FSD': 'FSD needs the single-phase compressible LES model (FSD.C:179-182), which a '
                           'multiphaseEuler phase does not have'}


def _combustionDict(writer, el, model):
    if model in _NOT_FOR_A_PHASE:
        from foamflow.openfoam.generation_report import GenerationReport
        GenerationReport.current().error(
            f'Phase {writer._phase_name}: combustion model "{model}" cannot be used for a phase: '
            f'{_NOT_FOR_A_PHASE[model]}; combustionProperties.{writer._phase_name} was not written.')
        return None
    if model not in COMBUSTION_MODELS:
        from foamflow.openfoam.generation_report import GenerationReport
        GenerationReport.current().error(
            f'Phase {writer._phase_name}: combustion model "{model}" is not an OpenFOAM 13 '
            f'combustion model ({", ".join(COMBUSTION_MODELS)}); combustionProperties.'
            f'{writer._phase_name} was not written.')
        return None
    data = {'combustionModel': model}
    text = writer._text
    if model == 'PaSR':                                   # PaSR.C:52
        # DF-05 (2026-12-07): no invented 1.0; the save refuses a blank Cmix for PaSR
        data['PaSRCoeffs'] = {'Cmix': writer._num(text(el, 'Cmix'))} if text(el, 'Cmix') else {}
    elif model == 'EDC':                                  # EDC.C:63-75, all optional
        coeffs = {'version': text(el, 'version') or 'v2005'}
        coeffs.update({k: writer._num(text(el, k)) for k in _EDC_OPTIONAL if text(el, k)})
        data['EDCCoeffs'] = coeffs
    elif model in ('infinitelyFastChemistry', 'diffusion'):
        # singleStepCombustion.C:155 semiImplicit (required); infinitelyFastChemistry.C:64,
        # diffusion.C:60 C (required); diffusion.C:61 oxidant (default O2).
        coeffs = {'semiImplicit': text(el, 'semiImplicit') or 'no',
                  'C': writer._num(text(el, 'C') or '5.0')}
        if model == 'diffusion' and text(el, 'oxidant'):
            coeffs['oxidant'] = text(el, 'oxidant')
        data[f'{model}Coeffs'] = coeffs
    elif model == 'zoneCombustion':
        # zoneCombustion.C:139 zones (cellZone names); the child model and its coefficients go
        # to zoneCombustionProperties.<phase> (zoneCombustion.C:132-137), written by write().
        import re
        zones = [z for z in re.split(r'[\s,]+', text(el, 'zones') or '') if z]
        child = text(el, 'childModel') or 'PaSR'
        if not zones or child == 'zoneCombustion':
            from foamflow.openfoam.generation_report import GenerationReport
            GenerationReport.current().error(
                f'Phase {writer._phase_name}: zoneCombustion needs at least one cellZone in "zones" and a '
                f'child model other than zoneCombustion in "childModel"; combustionProperties.'
                f'{writer._phase_name} was not written.')
            return None
        companion = _combustionDict(writer, el, child)
        if companion is None:
            return None
        writer._zone_companion = companion
        data['zoneCombustionCoeffs'] = {'zones': zones}
    return data


def _writeWithZoneCompanion(self):
    """RV-MESH-2: zoneCombustion builds its child from zoneCombustionProperties.<phase>
    (zoneCombustion.C:130-137; combustionModelNew.C:42 thermo.phasePropertyName). Attached at the
    module tail so no line above moves (register citations of this file)."""
    DictionaryFile.write(self)
    companion = getattr(self, '_zone_companion', None)
    if self._data and companion:
        child = DictionaryFile(FileSystem.caseRoot(), self.constantLocation(self._rname),
                               f'zoneCombustionProperties.{self._phase_name}')
        child._data = companion
        child.write()


PhaseCombustionProperties.write = _writeWithZoneCompanion


# ---- T9-P2 (owner, 2026-11-24): the Species & Combustion model on a multiphaseEuler case ----------------
# OpenFOAM 13 runs a combustion model in multiphaseEuler per reacting phase: the phase type
# reactingPhaseModel (phaseModels.C:228-253, MulticomponentPhaseModel<...ReactingPhaseModel<...>>) builds
# combustionModel::New(thermo, momentumTransport) (ReactingPhaseModel.C:44), which reads
# combustionProperties.<phase> (combustionModel.C:52 thermo.phasePropertyName) and, for a chemistry model,
# chemistryProperties.<phase>. The tutorials multiphaseEuler/bubbleColumnEvaporatingReacting (gas) and
# titaniaSynthesis (vapour) write exactly these two files plus reactions.<phase>, #included by the
# chemistry file. The reacting phase is the phase whose material is the dialog's mixture (the only kind v13
# can make a reactingPhaseModel of is a multicomponent phase). A per-phase entry of the Multiphase dialog's
# Per-Phase Sources group (phaseCombustion / phaseChemistry, or their raw hooks) for that phase wins.
# Appended so no cited line above moves.
MODEL_REACTING_WORKFLOWS = ('reactingMulticomponent', 'zoneCombustion')
_NO_MODEL = ('', 'off', 'none', 'premixed')
_COMBUSTION_TAGS = ('phaseCombustion', 'rawPhaseCombustionProperties')
_CHEMISTRY_TAGS = ('phaseChemistry', 'rawPhaseChemistryProperties')


def _euler_base(rname):
    return RegionDB.getXPath(rname) + '/phaseInteractions/interactionModels/eulerEuler'


def model_combustion_key(db=None) -> str:
    """The Species & Combustion combustion model key when its workflow reacts, else ''."""
    from foamflow.coredb.combustion_model_db import CombustionModelDB
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
    try:
        if SpeciesCombustionModelDB.getWorkflowType(db) not in MODEL_REACTING_WORKFLOWS:
            return ''
        key = CombustionModelDB.getCombustionModel().value
    except Exception:                                    # noqa: BLE001 - no models subtree: no model
        return ''
    return '' if key in _NO_MODEL else key


def model_mixture(db=None) -> str:
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
    return SpeciesCombustionModelDB.getMixtureMaterial(db)


def phase_of_material(rname, mid) -> str:
    """The phase name (material OpenFOAM name) of material ``mid`` in Euler region ``rname``; '' if none."""
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.openfoam.v13.vof_clouds import vof_phases      # the region's phases, primary first
    if not mid:
        return ''
    try:
        name = MaterialDB.getOpenfoamName(mid)
        return name if name in [n for n, _p in vof_phases(rname)] else ''
    except Exception:                                    # noqa: BLE001
        return ''


def model_reacting_phase(rname, db=None) -> str:
    """The phase the Species & Combustion combustion model runs in on multiphaseEuler region ``rname``: the
    phase whose material is the mixture; '' when no reacting model is set, no phase holds the mixture, or a
    Phase type other than reactingPhaseModel is chosen for that phase (euler_phase_type.py, T9-P2b)."""
    from foamflow.openfoam.constant.euler_phase_type import REACTING, chosen_phase_type
    if not model_combustion_key(db):
        return ''
    phase = phase_of_material(rname, model_mixture(db))
    chosen = chosen_phase_type(rname, phase, db) if phase else ''
    return '' if chosen and chosen not in REACTING else phase


def _phase_has(rname, tags, phase, db=None) -> bool:
    db = db or CoreDB()
    base = _euler_base(rname)
    for tag in tags:
        try:
            if db.exists(base + '/' + tag) and any(
                    el.get('phase') == phase for el in db.getElements(base + '/' + tag)):
                return True
        except Exception:                                # noqa: BLE001 - unreadable: not authored
            continue
    return False


def _inline_reactions() -> bool:
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
    try:
        return SpeciesCombustionModelDB.getReactionMechanismParams().get('mode', 'none') in (
            'singleReaction', 'reactionList')
    except Exception:                                    # noqa: BLE001
        return False


from foamflow.openfoam.constant.combustion_properties import CombustionProperties as _RegionCombustion  # noqa: E402
from foamflow.openfoam.constant.chemistry_properties import ChemistryProperties as _RegionChemistry  # noqa: E402


class ModelPhaseCombustionProperties(_RegionCombustion):
    """constant/combustionProperties.<phase> from the Species & Combustion model (same model and coefficients
    as the single-phase constant/combustionProperties). A zoneCombustion child goes to
    zoneCombustionProperties.<phase>; a single-step model's reaction include is reactions.<phase>."""

    def __init__(self, rname: str, phase_name: str):
        super().__init__(rname)
        self._phase_name = phase_name
        self._header['object'] = f'combustionProperties.{phase_name}'

    def _resolveReactionInclude(self, model_key: str):
        super()._resolveReactionInclude(model_key)
        if self._include_reaction and _inline_reactions():
            self._reaction_target = f'reactions.{self._phase_name}'

    def write(self):
        DictionaryFile.write(self)
        companion_path = None
        if self._zone_companion is not None and self._data:
            companion = DictionaryFile(FileSystem.caseRoot(), self.constantLocation(self._rname),
                                       f'zoneCombustionProperties.{self._phase_name}')
            companion._data = self._zone_companion
            companion.write()
            companion_path = companion.fullPath()
        if self._include_reaction and self._data:
            target_path = companion_path if (self._include_in_companion and companion_path) else self.fullPath()
            with open(target_path, 'a') as f:
                f.write(f'\n#include "{self._reaction_target}"\n')


class ModelPhaseChemistryProperties(_RegionChemistry):
    """constant/chemistryProperties.<phase> from the Species & Combustion chemistry settings; an inline
    reaction table is #included as reactions.<phase> (titaniaSynthesis chemistryProperties.vapour)."""

    def __init__(self, rname: str, phase_name: str):
        super().__init__(rname)
        self._phase_name = phase_name
        self._header['object'] = f'chemistryProperties.{phase_name}'

    def build(self):
        if self._data is not None:
            return self
        super().build()
        if self._include_reactions and _inline_reactions():
            self._reactions_target = f'reactions.{self._phase_name}'
        return self


def model_phase_writers(rname) -> list:
    """The writers of the reacting phase's files from the Species & Combustion model (multiphaseEuler):
    combustionProperties.<phase>, chemistryProperties.<phase> for a chemistry model, reactions.<phase> for an
    inline reaction table. [] when no reacting model is set; a generation error when no phase holds the
    mixture (the model would otherwise be dropped)."""
    key = model_combustion_key()
    if not key:
        return []
    phase = model_reacting_phase(rname)
    if not phase:
        from foamflow.openfoam.generation_report import GenerationReport
        held = phase_of_material(rname, model_mixture())
        if held:   # T9-P2b: the mixture's phase has a chosen Phase type that does not react
            from foamflow.openfoam.constant.euler_phase_type import chosen_phase_type
            GenerationReport.current().error(
                f'Region {rname}: the combustion model of Species & Combustion runs in the phase whose material '
                f'is the mixture, {held}, and its Phase type is {chosen_phase_type(rname, held)}, which builds no '
                f'combustion model (only reactingPhaseModel does, ReactingPhaseModel.C:44). Choose '
                f'reactingPhaseModel or the automatic type for {held} in Models > Multiphase.')
            return []
        GenerationReport.current().error(
            f'Region {rname}: the combustion model of Species & Combustion runs in a multiphaseEuler phase '
            f'(ReactingPhaseModel.C:44), the phase whose material is the mixture, and no phase of this region '
            f'has the mixture material {model_mixture() or "(none)"}. Choose the mixture of a phase in Species & '
            f'Combustion, or make the mixture a phase in Models > Multiphase.')
        return []
    from foamflow.openfoam.v13.combustion_registry import case_needs_chemistry_properties
    out = []
    if not _phase_has(rname, _COMBUSTION_TAGS, phase):
        out.append(ModelPhaseCombustionProperties(rname, phase))
    chem = None
    if case_needs_chemistry_properties(key) and not _phase_has(rname, _CHEMISTRY_TAGS, phase):
        chem = ModelPhaseChemistryProperties(rname, phase)
        out.append(chem)
    # the reactions file is read by the chemistry file (chemistry model) or by the combustion file (single-step)
    if _inline_reactions() and (chem is not None or (out and not case_needs_chemistry_properties(key))):
        from foamflow.openfoam.constant.reaction_mechanism import ReactionMechanism
        out.append(ReactionMechanism(rname, f'reactions.{phase}'))
    return out


def model_phase_files(rname) -> list:
    """The constant/ file names model_phase_writers writes (required_constant_files)."""
    key = model_combustion_key()
    phase = model_reacting_phase(rname) if key else ''
    if not phase:
        return []
    from foamflow.openfoam.v13.combustion_registry import case_needs_chemistry_properties
    files = []
    if not _phase_has(rname, _COMBUSTION_TAGS, phase):
        files.append(f'combustionProperties.{phase}')
    if case_needs_chemistry_properties(key) and not _phase_has(rname, _CHEMISTRY_TAGS, phase):
        files.append(f'chemistryProperties.{phase}')
    return files


# T9-P2b (owner, 2026-11-24): several phases may react. A phase whose chosen Phase type is reactingPhaseModel
# builds its combustion model from combustionProperties.<phase> (ReactingPhaseModel.C:44, combustionModel.C:52):
# the Species & Combustion model writes it for the mixture's phase (model_phase_writers), a Per-Phase Sources
# combustion entry for any other phase (PhaseCombustionProperties). A reacting phase with neither gets no file:
# AB1.C2-FIX L1 (C040) - OpenFOAM 13 combustionModel::New then selects noCombustion (combustionModelNew.C:50-61),
# so generation no longer stops on it and models.multiphase.save no longer refuses it.
def unfed_reacting_phases(rname, db=None) -> list:
    """Phases of ``rname`` with the chosen type reactingPhaseModel and no combustion model to write."""
    from foamflow.openfoam.constant.euler_phase_type import REACTING, chosen_phase_type
    from foamflow.openfoam.v13.vof_clouds import vof_phases
    db = db or CoreDB()
    try:
        names = [n for n, _p in vof_phases(rname)]
    except Exception:                                    # noqa: BLE001 - no region phases: none
        return []
    model_phase = model_reacting_phase(rname, db)
    return [n for n in names if chosen_phase_type(rname, n, db) in REACTING
            and n != model_phase and not _phase_has(rname, _COMBUSTION_TAGS, n, db)]



# --------------------------------------------------------------------------- DF-05 Generate half (GW.6 gap)
# A phase's PaSR Cmix has no v13 default (src/combustionModels/PaSR/PaSR.C:52); the phase editor refuses it blank at
# Save (commands/models/fvmodel_editors.py _refuse_blank_pasr_cmix). A blank one that reaches Generate is reported
# like the other phase refusals here and the file is not written, instead of an empty PaSRCoeffs.
_combustionDict_before_df05_generate = _combustionDict


def _combustionDict(writer, el, model):  # noqa: F811 -- DF-05 end-of-file override
    if model == 'PaSR' and not writer._text(el, 'Cmix'):
        from foamflow.openfoam.generation_report import GenerationReport
        GenerationReport.current().error(
            f'Phase {writer._phase_name}: PaSR Cmix is empty; OpenFOAM 13 reads it with no default (PaSR.C:52). '
            f'Enter a mixing constant for the phase, e.g. 1.0 (the v13 PaSR tutorials use 1.0); '
            f'combustionProperties.{writer._phase_name} was not written.')
        return None
    return _combustionDict_before_df05_generate(writer, el, model)


_combustionDict.__wrapped__ = _combustionDict_before_df05_generate


# GW.7 pf (2026-12-12, a568 x7 euler_reacting_phase): laminar, PaSR (a laminar, PaSR.H:57) and EDC construct the phase's
# chemistry model (src/combustionModels/laminar/laminar.C:73, EDC/EDC.C:94 basicChemistryModel::New), which reads
# chemistryProperties.<phase> as MUST_READ (basicChemistryModel.C:58-61) and needs its chemistryType dictionary
# (basicChemistryModelNew.C:50-64; no default). A phaseCombustion entry with one of these models and no chemistry
# for that phase (no phaseChemistry / rawPhaseChemistryProperties entry, and not the Species & Combustion model's
# phase, which model_phase_writers feeds) wrote a case v13 stops at `cannot find file chemistryProperties.<phase>`.
# Generate now refuses it with the reason and the entry that makes it run; the file is not written.
CHEMISTRY_COMBUSTION_MODELS = ('laminar', 'EDC', 'PaSR')
_build_without_chemistry_check = PhaseCombustionProperties.build


def _modelFeedsChemistry(rname, phase) -> bool:
    from foamflow.openfoam.v13.combustion_registry import case_needs_chemistry_properties
    key = model_combustion_key()
    return bool(key) and phase == model_reacting_phase(rname) and case_needs_chemistry_properties(key)


def _buildRefusingPhaseWithoutChemistry(self):
    if self._data is not None:
        return self
    _build_without_chemistry_check(self)
    if not self._data:
        return self
    model = self._data.get('combustionModel')
    child = (getattr(self, '_zone_companion', None) or {}).get('combustionModel') if model == 'zoneCombustion' else None
    needing = model if model in CHEMISTRY_COMBUSTION_MODELS else child if child in CHEMISTRY_COMBUSTION_MODELS else None
    if needing is None or _phase_has(self._rname, _CHEMISTRY_TAGS, self._phase_name) \
            or _modelFeedsChemistry(self._rname, self._phase_name):
        return self
    from foamflow.openfoam.generation_report import GenerationReport
    GenerationReport.current().error(
        f'Phase {self._phase_name}: combustion model "{needing}" builds the phase\'s chemistry model, which reads '
        f'constant/chemistryProperties.{self._phase_name} (OpenFOAM 13 laminar.C:73, EDC.C:94, basicChemistryModel.C:58-61), '
        f'and no chemistry is set for this phase. Add a Phase Chemistry entry for {self._phase_name} in Models > '
        f'Multiphase > Per-Phase Sources, or choose a combustion model that needs none; '
        f'combustionProperties.{self._phase_name} was not written.')
    self._data = None
    return self


PhaseCombustionProperties.build = _buildRefusingPhaseWithoutChemistry
