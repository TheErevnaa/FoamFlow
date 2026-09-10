#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Generate constant/combustionProperties for OpenFOAM Foundation v13."""

import logging

import yaml

from foamflow.coredb.combustion_model_db import CombustionModelDB
from foamflow.coredb.coredb import CoreDB
from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
from foamflow.openfoam.file_system import FileSystem
from foamflow.openfoam.v13.combustion_registry import (
    CombustionRegistry, combustion_key, effective_combustion_model)
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

logger = logging.getLogger(__name__)


COMBUSTION_MODELS = {
    'none': 'none',
    'off': 'none',
    'laminar': 'laminar',
    'pasr': 'PaSR',
    'edc': 'EDC',
    'diffusion': 'diffusion',
    'infinitelyFastChemistry': 'infinitelyFastChemistry',
    'fsd': 'FSD',
    'zoneCombustion': 'zoneCombustion',
}


class CombustionProperties(DictionaryFile):
    """Generate non-premixed constant/combustionProperties.

    Premixed b-Xi combustion is intentionally handled by CombustionPropertiesXi.
    """

    def __init__(self, rname: str):
        super().__init__(FileSystem.caseRoot(),
                         self.constantLocation(rname),
                         'combustionProperties')
        self._rname = rname
        self._db = CoreDB()
        self._include_reaction = False
        self._reaction_target = 'reaction'
        self._zone_companion = None
        #: FF-0047. The reaction include belongs to the dictionary that the
        #: model which READS it was constructed from. Under zoneCombustion
        #: that is the companion file, not this one.
        self._include_in_companion = False

    def build(self):
        if self._data is not None:
            return self

        model_key = CombustionModelDB.getCombustionModel().value
        if model_key == 'premixed':
            model_key = 'none'

        self._data = {}
        self.set_model(model_key)
        # NOTE: chemistry settings (chemistryType, chemistry, initialChemicalTimeStep,
        # odeCoeffs, #include "reactions") belong in constant/chemistryProperties in
        # OpenFOAM v13 — NOT here. Real v13 combustionProperties carries only the
        # combustion model and its coefficients (e.g. ``combustionModel PaSR;
        # PaSRCoeffs { Cmix ...; }``). Emitting a chemistry block here makes
        # non-chemistry models (infinitelyFastChemistry, diffusion, FSD) build a
        # chemistry model that then aborts looking for a ``reaction`` keyword.
        self._merge_raw_advanced_dict()
        self._resolveReactionInclude(model_key)
        return self

    def _resolveReactionInclude(self, model_key: str):
        """Single-step combustion models (infinitelyFastChemistry, diffusion,
        FSD) read the stoichiometric ``reaction`` sub-dictionary from
        combustionProperties itself — the reference smallPoolFire case does this
        with ``#include "reaction"`` at the dict's top level. Finite-rate (ODE)
        models instead carry their reactions through chemistryProperties, so the
        include there belongs to ChemistryProperties, not here. Emit the include
        only for non-chemistry reacting models that have a reaction mechanism
        configured; ReactionMechanism writes the referenced file."""
        if model_key in ('none', 'off'):
            return
        # FF-0047. `zoneCombustion` is a WRAPPER: v13 constructs the model that
        # actually runs from a separate dictionary, so "does this model
        # integrate finite-rate chemistry" has to be put to the CHILD. Asked of
        # the wrapper it answered the same way for all five children -- right
        # for the two single-step ones by accident, wrong for the three
        # chemistry ones.
        effective = effective_combustion_model(model_key, self._db)
        if CombustionRegistry.instance().uses_chemistry(effective):
            return
        try:
            mech = SpeciesCombustionModelDB.getReactionMechanismParams()
        except Exception as e:  # pragma: no cover - defensive
            logger.debug("Reaction mechanism lookup failed: %s", e)
            return
        if mech.get('mode', 'none') in ('singleReaction', 'reactionList'):
            self._include_reaction = True
            self._include_in_companion = effective != model_key
            self._reaction_target = mech.get('targetFile', 'reaction') or 'reaction'

    def write(self):
        super().write()
        companion_path = None
        if self._zone_companion is not None:
            companion = DictionaryFile(
                FileSystem.caseRoot(), self.constantLocation(self._rname),
                'zoneCombustionProperties')
            companion._data = self._zone_companion
            companion.write()
            companion_path = companion.fullPath()
        if self._include_reaction and self._data:
            # FF-0047, second half. The include used to go unconditionally to
            # this file. Under zoneCombustion the child is constructed from the
            # companion and looks the reaction up THERE, so the case carried
            # three individually plausible files wired to the wrong one of the
            # two dictionaries.
            target_path = self.fullPath()
            if self._include_in_companion and companion_path is not None:
                target_path = companion_path
            with open(target_path, 'a') as f:
                f.write(f'\n#include "{self._reaction_target}"\n')

    def set_model(self, model_key: str):
        """Set the combustion model type."""
        if self._data is None:
            self._data = {}
        entry = CombustionRegistry.instance().get(model_key)
        model_name = entry.openfoam_type if entry else COMBUSTION_MODELS.get(model_key)
        self._data['combustionModel'] = model_name or 'none'

        if model_key == 'pasr':
            self._data['PaSRCoeffs'] = {
                'Cmix': self._float('/models/combustionModels/pasr/Cmix', 0.01),
            }
        elif model_key == 'edc':
            self._data['EDCCoeffs'] = {
                'version': self._value(
                    '/models/combustionModels/edc/version', 'v2016'),
                'C1': self._float('/models/combustionModels/edc/C1', 0.05774),
                'C2': self._float('/models/combustionModels/edc/C2', 0.5),
            }
        elif model_key == 'infinitelyFastChemistry':
            # semiImplicit is optional in the schema (default false) and is
            # absent from the default template, so a bare getValue raises
            # LookupError and aborts the whole combustionProperties build.
            try:
                semi = self._db.getValue(
                    '/models/combustionModels/infinitelyFastChemistry/semiImplicit')
            except LookupError:
                semi = None
            self._data['infinitelyFastChemistryCoeffs'] = {
                'semiImplicit': 'yes' if str(semi).lower() in ('true', 'yes', '1') else 'no',
                'C': self._float('/models/combustionModels/infinitelyFastChemistry/C', 1.0),
            }
        elif model_key == 'diffusion':
            self._data['diffusionCoeffs'] = {
                'semiImplicit': 'no',
                'C': self._float('/models/combustionModels/diffusion/C', 1.0),
                'oxidant': self._value(
                    '/models/combustionModels/diffusion/oxidant', 'O2'),
            }
        elif model_key == 'fsd':
            fuel = self._value('/models/combustionModels/fsd/fuel', 'CH4')
            self._data['FSDCoeffs'] = {
                # FF-0043. FSD derives from singleStepCombustion (FSD.H:79-81)
                # and the base constructor reads this with a bare lookup and no
                # default (singleStepCombustion.C:155), so v13 stopped with
                # "keyword semiImplicit is undefined in dictionary
                # .../FSDCoeffs" on every FSD case the GUI can produce. The two
                # sibling branches below and above emit it; this one did not.
                'semiImplicit': self._semi_implicit('fsd'),
                'Cv': self._float('/models/combustionModels/fsd/Cv', 0.5),
                'ftVarMin': self._float(
                    '/models/combustionModels/fsd/ftVarMin', 1e-8),
                'reactionRateFlameArea': 'relaxation',
                'relaxationCoeffs': {
                    'C': self._float(
                        '/models/combustionModels/fsd/relaxation/C', 1.0),
                    'alpha': self._float(
                        '/models/combustionModels/fsd/relaxation/alpha', 1.0),
                    fuel: {
                        'omega0': self._float(
                            '/models/combustionModels/fsd/omega0', 1.0),
                        'eta': self._float(
                            '/models/combustionModels/fsd/eta', -1.0),
                        'sigmaExt': self._float(
                            '/models/combustionModels/fsd/sigmaExt', 1e6),
                        'omegaMin': self._float(
                            '/models/combustionModels/fsd/omegaMin', 1e-4),
                    },
                },
                'fuel': fuel,
            }
        elif model_key == 'zoneCombustion':
            zone = self._value(
                '/models/combustionModels/zoneCombustion/cellZone', '')
            child = self._value(
                '/models/combustionModels/zoneCombustion/model', 'PaSR')
            self._data['zoneCombustionCoeffs'] = {
                'zones': [zone] if zone else [],
            }
            self._zone_companion = self._child_model_data(child)
        return self

    def _semi_implicit(self, model_key: str) -> str:
        """`semiImplicit` in the form v13's `readBool` accepts, for a model
        whose base class reads it.

        FF-0043. The default is taken from the model registry rather than
        written here as a literal, because the same amendment that widened this
        defect found the registry omitting the keyword too: the writer and the
        data agreed with each other and both were wrong. Resolving the default
        out of the registry is what makes the companion edit to
        `openfoam_v13_combustion_models.yaml` load-bearing instead of
        decorative -- a second copy of a default is a second thing to be wrong.

        The database is still consulted first, and its absence is not an error:
        `/models/combustionModels/fsd/semiImplicit` is not declared in
        `foamflow.cfg.xsd` today, so `getValue` raises and the declared default
        is what is emitted. That is deliberate rather than overlooked -- the
        keyword is a numerical-treatment switch the GUI does not offer, and
        reading it here means a schema leaf added later is honoured without a
        second edit to this method.

        Scope: this is used by the FSD branch only. `diffusion` writes the
        literal 'no' and `infinitelyFastChemistry` reads its own xpath; both
        emit exactly what this would emit, so routing them through here would
        change no output, and neither is named by the entry this fix closes.
        """
        try:
            value = self._db.getValue(
                '/models/combustionModels/%s/semiImplicit' % model_key)
        except Exception:
            value = None
        if value is None or value == '':
            entry = CombustionRegistry.instance().get(model_key)
            declared = (entry.coefficients or {}).get('semiImplicit') if entry else None
            value = (declared or {}).get('default', False)
        return 'yes' if str(value).lower() in ('true', 'yes', '1') else 'no'

    def _child_model_data(self, child: str) -> dict:
        """Return the separate dictionary consumed by zoneCombustion's child."""
        # FF-0047. The stored child is in the EMITTED spelling (`currentText()`
        # from the dialog) while everything downstream keys off registry keys.
        # A literal map here was a second copy of a translation the registry
        # already carries, and `effective_combustion_model` -- which decides
        # the chemistry question two methods up -- resolves it through
        # `combustion_key`. One resolver, so the two cannot disagree.
        key = combustion_key(child) or child
        saved = self._data
        self._data = {}
        try:
            self.set_model(key)
            return dict(self._data)
        finally:
            self._data = saved

    def set_chemistry(self, mechanism_file: str = 'mechanism',
                      solver: str = 'ode',
                      method: str = 'standard',
                      initial_dt: float = 1e-7):
        """Configure chemistry settings."""
        self._data['chemistryType'] = {
            'solver': solver,
            'method': method,
        }
        self._data['chemistry'] = 'on'
        self._data['initialChemicalTimeStep'] = initial_dt
        return self

    def _merge_raw_advanced_dict(self):
        raw = self._db.getValue('/models/combustionModels/rawAdvancedDict') or ''
        if not raw.strip():
            return
        try:
            data = yaml.safe_load(raw) or {}
        except yaml.YAMLError:
            return
        if isinstance(data, dict):
            self._data.update(data)

    def _float(self, xpath: str, default: float) -> float:
        try:
            value = self._db.getValue(xpath)
            if value == '':
                return default
            return float(value)
        except Exception:
            return default

    def _value(self, xpath: str, default):
        try:
            value = self._db.getValue(xpath)
            return default if value in ('', None) else value
        except Exception:
            return default
