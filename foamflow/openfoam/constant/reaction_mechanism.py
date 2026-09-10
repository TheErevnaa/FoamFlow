# -*- coding: utf-8 -*-
"""Writer for constant/reaction and constant/reactions dictionaries.

Generates OpenFOAM reaction mechanism files for reacting flow cases.
"""
import logging
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile
from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
from foamflow.openfoam.file_system import FileSystem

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
        """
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
            logger.debug("Combustion model lookup failed: %s", e)
            return False

    def _singleReactionAsChemistryRow(self, equation: str) -> dict:
        """The typed equation in the shape `reactionList` already produces.

        A chemistry model needs an Arrhenius rate, and the single-reaction mode
        has no rate fields of its own (the schema declares only
        `singleReactionEquation`). An inline row authored for the same equation
        is used when there is one; otherwise the rate is emitted at the schema's
        own declared defaults and the omission is logged, because the
        alternative -- writing no A/beta/Ta at all -- is the fatal this defect
        exists to remove.
        """
        row = self._authoredRowFor(equation)
        if row is None:
            logger.warning(
                "singleReaction is being emitted for a chemistry model, which "
                "needs an Arrhenius rate; no inline reaction row carries the "
                "equation %r, so A/beta/Ta are written as zero and the "
                "mechanism will not react.", equation)
        row = row or {}
        return {
            'type': row.get('type') or 'irreversibleArrhenius',
            'reaction': f'"{equation}"',
            'A': row.get('A', 0.0),
            'beta': row.get('beta', 0.0),
            'Ta': row.get('Ta', 0.0),
        }

    def _authoredRowFor(self, equation: str):
        """The enabled inline reaction row whose equation is the typed one."""
        try:
            rows = SpeciesCombustionModelDB.getReactionList()
        except Exception as e:  # pragma: no cover - defensive
            logger.debug("Reaction list lookup failed: %s", e)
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
        except Exception:
            self._data = {}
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
            except Exception:
                rows = []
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
            self._data = {'reactions': block}
        else:
            self._data = {}

        return self
