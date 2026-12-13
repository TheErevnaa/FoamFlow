# -*- coding: utf-8 -*-
"""Writer for constant/reaction and constant/reactions dictionaries.

Generates OpenFOAM reaction mechanism files for reacting flow cases.
"""
import logging; from foamflow.openfoam.generation_report import writer_fault
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile
from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
from foamflow.openfoam.file_system import FileSystem
from foamflow.openfoam.v13.reaction_rates import apply as _rate_apply  # GAP-V10-3

logger = logging.getLogger(__name__)


class ReactionMechanism(DictionaryFile):
    """Writer for constant/reaction or constant/reactions."""

    def __init__(self, region: str, target_name: str = 'reactions'):
        super().__init__(FileSystem.caseRoot(), self.constantLocation(region), target_name)
        self._region = region
        self._target_name = target_name

    #: The sub-dictionary name a single typed equation is given when it has to
    #: be emitted in the chemistry shape. `reactionList` names its rows from the
    #: GUI row id; the single-reaction mode has one row and no id column.
    SINGLE_REACTION_NAME = 'singleStepReaction'

    def _consumerUsesChemistry(self) -> bool:
        """True when the dictionary that #includes this file is
        chemistryProperties -- i.e. when the selected combustion model
        integrates finite-rate chemistry (FF-0044).

        The question is put to the EFFECTIVE model, so `zoneCombustion` -- a
        wrapper v13 constructs the running model from a separate dictionary --
        is answered for its child, the same way combustion_properties.py asks
        it (FF-0047).

        LWB-135: a per-phase file (reactions.<phase>, multiphaseEuler) is
        #included only by chemistryProperties.<phase>.
        """
        if str(getattr(self, '_target_name', '')).startswith('reactions.'):
            return True
        try:
            from foamflow.coredb.combustion_model_db import CombustionModelDB
            from foamflow.openfoam.v13.combustion_registry import (
                CombustionRegistry, effective_combustion_model)
            model_key = CombustionModelDB.getCombustionModel().value
            if model_key in ('none', 'off', 'premixed'):
                return False
            return CombustionRegistry.instance().uses_chemistry(
                effective_combustion_model(model_key))
        except Exception as e:  # pragma: no cover - defensive
            writer_fault('reaction_mechanism._consumerUsesChemistry', e); logger.debug("Combustion model lookup failed: %s", e)
            return False

    def _rateSpecies(self):
        """GAP-V10-3: the region mixture's species (thirdBodyEfficienciesI.H:61-68 needs
        one coefficient per specie), as the thermo writer lists them."""
        if not hasattr(self, '_rate_species_cache'):
            try:
                from foamflow.coredb.material_db import MaterialDB
                from foamflow.coredb.region_db import RegionDB
                self._rate_species_cache = list(MaterialDB.getSpecies(RegionDB.getMaterial(self._region)).values())
            except Exception:
                logger.debug('reaction species unavailable', exc_info=True)
                self._rate_species_cache = []
        return self._rate_species_cache

    def _singleReactionAsChemistryRow(self, equation: str) -> dict:
        """The typed equation in the shape `reactionList` already produces.

        A chemistry model needs an Arrhenius rate (v13
        ArrheniusReactionRateI.H reads A, beta and Ta with no default).

        FF-0129. The rate authored in the dialog's single-reaction fields
        (`reactionMechanism/singleReactionRate`) is used first; an enabled
        inline row for the same equation is the fallback for projects saved
        before those fields existed. With neither, generation is REFUSED: the
        zero rate this used to emit gave a case that ran and never reacted.
        """
        rate = self._authoredRate() or self._authoredRowFor(equation)
        if rate is None:
            raise ValueError(
                f'The single reaction "{equation}" has no Arrhenius rate. The '
                f'selected combustion model integrates chemistry and needs A, '
                f'beta and Ta: enter them under Species & Combustion > '
                f'Single-Reaction Arrhenius Rate.')
        if not float(rate.get('A', 0.0)) > 0:
            raise ValueError(
                f'The single reaction "{equation}" has Arrhenius A = '
                f'{rate.get("A")}; a chemistry model needs a positive A or '
                f'the reaction never proceeds.')
        return {
            'type': rate.get('type') or 'irreversibleArrhenius',
            'reaction': f'"{equation}"',
            'A': rate.get('A', 0.0),
            'beta': rate.get('beta', 0.0),
            'Ta': rate.get('Ta', 0.0),
        }

    def _authoredRate(self):
        """FF-0129. The rate typed in the single-reaction fields, or None."""
        from foamflow.coredb import coredb
        xp = (SpeciesCombustionModelDB.REACTION_MECHANISM_XPATH
              + '/singleReactionRate')
        db = coredb.CoreDB()
        if not db.exists(xp):
            return None
        try:
            return {key: float(db.getValue(f'{xp}/{key}'))
                    for key in ('A', 'beta', 'Ta')}
        except (LookupError, ValueError, TypeError) as e:
            logger.debug("singleReactionRate read failed: %s", e)
            return None

    def _authoredRowFor(self, equation: str):
        """The enabled inline reaction row whose equation is the typed one."""
        try:
            rows = SpeciesCombustionModelDB.getReactionList()
        except Exception as e:  # pragma: no cover - defensive
            writer_fault('reaction_mechanism._authoredRowFor', e); logger.debug("Reaction list lookup failed: %s", e)
            return None
        wanted = (equation or '').strip()
        for r in rows:
            if r.get('enabled') is False:
                continue
            if (r.get('equation') or '').strip() == wanted and wanted:
                return r
        return None

    def build(self):
        if self._data is not None:
            return self

        try:
            mech_params = SpeciesCombustionModelDB.getReactionMechanismParams()
        except Exception as exc:
            writer_fault('reaction_mechanism.build', exc); self._data = {}
            return self

        mode = mech_params.get('mode', 'none')

        if mode == 'singleReaction':
            equation = mech_params.get('singleReactionEquation', '')
            if self._consumerUsesChemistry():
                # FF-0044. This file is #included by BOTH constant dictionaries
                # and they read two different top-level keywords: a single-step
                # combustion model reads a singular `reaction` sub-dict out of
                # combustionProperties, a chemistry model reads a plural
                # `reactions` dict out of chemistryProperties. Written singular
                # for every mode, the file satisfied the first consumer and
                # stopped the second at "keyword reactions is undefined in
                # dictionary chemistryProperties" -- so choosing "single
                # reaction", the mode a user picks to type one equation in,
                # broke laminar, PaSR and EDC.
                #
                # The two dictionaries are never both written for one model
                # (the split is exactly CombustionRegistry.uses_chemistry), so
                # the key is chosen from the selected model rather than emitted
                # twice: an unread duplicate keyword in a generated file is a
                # thing nobody can explain later.
                self._data = {'reactions': {
                    self.SINGLE_REACTION_NAME:
                        self._singleReactionAsChemistryRow(equation)}}
            else:
                self._data = {
                    'reaction': {
                        'reaction': f'"{equation}"'
                    }
                }
        elif mode == 'reactionList':
            # Emit the inline Arrhenius reaction rows authored in the GUI as a
            # v13 `reactions { <name> { type; reaction "..."; A; beta; Ta; } }`
            # dictionary (chemistryProperties #includes this file). Finite-rate
            # (ODE) chemistry needs these — an empty block builds no reactions and
            # the flame never ignites.
            try:
                rows = SpeciesCombustionModelDB.getReactionList()
            except Exception as exc:
                writer_fault('reaction_mechanism.build', exc); rows = []
            block = {}
            for i, r in enumerate(rows, start=1):
                if r.get('enabled') is False:
                    continue
                name = r.get('id') or f'reaction{i}'
                block[name] = {
                    'type': r.get('type', 'irreversibleArrhenius'),
                    'reaction': f'"{r.get("equation", "")}"',
                    'A': r.get('A', 0.0),
                    'beta': r.get('beta', 0.0),
                    'Ta': r.get('Ta', 0.0),
                }
                # LWB-135 (t190 oxidationAtSurface): the surface phase of an
                # irreversiblePhaseSurfaceArrhenius rate, a required lookup
                # (phaseSurfaceArrheniusReactionRateI.H:42).
                if (r.get('phase') or '').strip():
                    block[name]['phase'] = r['phase'].strip()
                # FA-RD-16: a third-body rate needs `coeffs` or
                # `defaultEfficiency` (thirdBodyEfficienciesI.H:59-78); the row
                # carries no per-specie table, so every specie counts once.
                if 'ThirdBody' in str(block[name]['type']):
                    block[name]['defaultEfficiency'] = 1.0
                # GG-512..535 (t165 300/2500): the rate's temperature range,
                # v13 Reaction.C:134-135 lookupOrDefault (0 / great).
                for _k in ('Tlow', 'Thigh'):
                    if r.get(_k) is not None:
                        block[name][_k] = r[_k]
                _rate_apply(block[name], r, self._rateSpecies())  # GAP-V02-22/25/26/27, GAP-V10-3
            self._data = self._reactionListData(block)  # RX2-001
        else:
            self._data = {}

        return self

    def _reactionListData(self, block: dict) -> dict:
        """RX2-001. A chemistry model reads the plural `reactions` dictionary
        from chemistryProperties; a single-step combustion model (diffusion,
        infinitelyFastChemistry, FSD) reads ONE singular `reaction` sub-dict
        from combustionProperties (singleStepCombustion.C:133
        `subDict("reaction")`, a Foam::reaction that reads only its equation).
        Written plural for those, the case stopped at "keyword reaction is
        undefined". The save refuses a list that does not hold exactly one
        enabled row for a single-step model; this is the Generate half."""
        if self._consumerUsesChemistry() or not self._singleStepConsumer():
            return {'reactions': block}
        if len(block) != 1:
            raise ValueError(
                f'The selected single-step combustion model (diffusion, infinitely fast chemistry or FSD) '
                f'reads one reaction, and the inline reaction list has {len(block)} enabled rows. Disable '
                f'all rows but one, or choose the single-reaction mode, or a chemistry model (laminar, '
                f'PaSR, EDC) that reads the whole list.')
        row = next(iter(block.values()))
        return {'reaction': {'reaction': row['reaction']}}

    def _singleStepConsumer(self) -> bool:
        """RX2-001: the effective combustion model derives from singleStepCombustion."""
        try:
            from foamflow.coredb.combustion_model_db import CombustionModelDB
            from foamflow.openfoam.v13.combustion_registry import effective_combustion_model
            return effective_combustion_model(CombustionModelDB.getCombustionModel().value) in SINGLE_STEP_MODELS
        except Exception as e:  # pragma: no cover - defensive
            writer_fault('reaction_mechanism._singleStepConsumer', e)
            return False


#: RX2-001: the v13 combustion models that derive from singleStepCombustion
#: (diffusion.H, infinitelyFastChemistry.H, FSD.H) and read one `reaction`.
SINGLE_STEP_MODELS = ('diffusion', 'infinitelyFastChemistry', 'fsd')
