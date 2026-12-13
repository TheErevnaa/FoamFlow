#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Generate constant/combustionProperties for OpenFOAM Foundation v13."""

import logging; from foamflow.openfoam.generation_report import writer_fault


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
            writer_fault('combustion_properties._resolveReactionInclude', e); logger.debug("Reaction mechanism lookup failed: %s", e)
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
            _cmix = self._float('/models/combustionModels/pasr/Cmix', None)  # DF-05: no v13 default (PaSR.C:52)
            self._data['PaSRCoeffs'] = {} if _cmix is None else {'Cmix': _cmix}  # blank = absent; Save refuses it
            # (DF-05, 2026-12-07)
            # FA-A02-5: PaSR derives from laminar and reads its entries from the same
            # coeffs dictionary (PaSR.C:51; laminar.C:60-70).
            _b = self._value('/models/combustionModels/laminar/integrateReactionRate', None)
            if _b is not None:
                self._data['PaSRCoeffs']['integrateReactionRate'] = str(_b).lower() in ('true', '1', 'yes')
            _t = self._float('/models/combustionModels/laminar/maxIntegrationTime', None)
            if _t is not None:
                self._data['PaSRCoeffs']['maxIntegrationTime'] = _t
            _oc = self._value('/models/combustionModels/laminar/outerCorrect', None)
            if _oc is not None:
                self._data['PaSRCoeffs']['outerCorrect'] = str(_oc).lower() in ('true', '1', 'yes')
        elif model_key == 'edc':
            self._data['EDCCoeffs'] = {
                'version': self._value(
                    '/models/combustionModels/edc/version', 'v2005'),  # DF-04: EDC.C:34-36
                'C1': self._float('/models/combustionModels/edc/C1', 0.05774),
                'C2': self._float('/models/combustionModels/edc/C2', 0.5),
            }
            # MOD-027 (EDC.C:72-75): written only when the user set a leaf.
            for _k in ('Cgamma', 'Ctau', 'exp1', 'exp2'):
                _v = self._float('/models/combustionModels/edc/' + _k, None)
                if _v is not None:
                    self._data['EDCCoeffs'][_k] = _v
            _oc = self._value('/models/combustionModels/edc/outerCorrect', None)
            if _oc is not None:
                self._data['EDCCoeffs']['outerCorrect'] = str(_oc).lower() in ('true', '1', 'yes')
        elif model_key == 'laminar':
            # MOD-027 (laminar.C:60-70): no dictionary unless something is set.
            _lam = {}
            _b = self._value('/models/combustionModels/laminar/integrateReactionRate', None)
            if _b is not None:
                _lam['integrateReactionRate'] = str(_b).lower() in ('true', '1', 'yes')
            _t = self._float('/models/combustionModels/laminar/maxIntegrationTime', None)
            if _t is not None:
                _lam['maxIntegrationTime'] = _t
            _oc = self._value('/models/combustionModels/laminar/outerCorrect', None)
            if _oc is not None:
                _lam['outerCorrect'] = str(_oc).lower() in ('true', '1', 'yes')
            if _lam:
                self._data['laminarCoeffs'] = _lam
        elif model_key == 'infinitelyFastChemistry':
            # semiImplicit is optional in the schema (default false) and is
            # absent from the default template. FF-0042 routed this branch
            # through `_semi_implicit`, which reads the leaf and, when it is
            # absent, emits the registry's declared default -- so the inline
            # try/except that used to stand here (a second copy of that logic)
            # is gone, and C is read the way its two single-step siblings read
            # theirs. (Comment lines stand where the removed code stood, so no
            # line below moves.)
            self._data['infinitelyFastChemistryCoeffs'] = {
                'semiImplicit': self._semi_implicit('infinitelyFastChemistry'),
                'C': self._coeff_float('infinitelyFastChemistry', 'C'),
            }
        elif model_key == 'diffusion':
            self._data['diffusionCoeffs'] = {
                'semiImplicit': self._semi_implicit('diffusion'),  # FF-0042: was the literal 'no'
                'C': self._coeff_float('diffusion', 'C'),
                'oxidant': self._coeff_value('diffusion', 'oxidant'),
                # FF-0042. `diffusion` derives from singleStepCombustion like its two siblings, so it reads semiImplicit the way they do; the leaf now exists in the schema and on the page.
            }
        elif model_key == 'fsd':
            # FF-0119. Every leaf read below has a field in the species &
            # combustion dialog; the fallbacks serve projects without `fsd`.
            fuel = self._coeff_value('fsd', 'fuel')
            self._data['FSDCoeffs'] = {
                # FF-0043. FSD derives from singleStepCombustion (FSD.H:79-81)
                # and the base constructor reads this with a bare lookup and no
                # default (singleStepCombustion.C:155), so v13 stopped with
                # "keyword semiImplicit is undefined in dictionary
                # .../FSDCoeffs" on every FSD case the GUI can produce. The two
                # sibling branches below and above emit it; this one did not.
                'semiImplicit': self._semi_implicit('fsd'),
                'Cv': self._coeff_float('fsd', 'Cv'),
                'ftVarMin': self._coeff_float('fsd', 'ftVarMin'),
                # FF-0042. v13 registers exactly one reactionRateFlameArea, so this stays a constant -- but it is the registry's constant now, not a word typed into a writer.
                'reactionRateFlameArea': self._declared('fsd', 'reactionRateFlameArea', 'relaxation'),
                'relaxationCoeffs': {
                    'C': self._coeff_float('fsd', 'relaxation/C'),
                    'alpha': self._coeff_float('fsd', 'relaxation/alpha'),
                    # FF-0042: each coefficient is read through `_coeff_float`, whose leaf
                    # path is also its registry key -- one spelling for schema and writer.
                    fuel: {
                        'omega0': self._coeff_float('fsd', 'omega0'),
                        'eta': self._coeff_float('fsd', 'eta'),
                        'sigmaExt': self._coeff_float('fsd', 'sigmaExt'),
                        'omegaMin': self._coeff_float('fsd', 'omegaMin'),
                        # FF-0042: the defaults these four used to carry as literals
                        # (1.0, -1.0, 1e6, 1e-4) are the ones the registry declares; the
                        # declaration is now the only copy. (Four lines as the removed
                        # continuation lines were, so no line below moves.)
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
                'zones': [_checked_zone(self._db, self._rname, zone)] if zone else [],  # RX2-004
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

        The database is consulted first, and FF-0042 is what makes that read
        able to succeed: `/models/combustionModels/{diffusion,fsd,
        infinitelyFastChemistry}/semiImplicit` are declared in
        `foamflow.cfg.xsd`, migrated into existing projects
        (`migrate._version_56`) and offered as a checkbox (the `fsd` one by
        FF-0119's group). When FF-0043 wrote this method the leaf did not
        exist, so the declared default was the only value it could ever
        return; what it returns now is the user's answer. Its absence is
        still not an error: the `fsd` and `diffusion` elements are optional,
        so a project that never saved one makes `getValue` raise and the
        declared default is what is emitted.

        Scope: FF-0042 routed all three single-step branches through here.
        `diffusion` used to write the literal 'no' and
        `infinitelyFastChemistry` carried its own inline copy of this logic;
        both emitted what this emits for a DEFAULT case, so what changed is
        where the value comes from, not the bytes an untouched case produces.
        """
        value = self._coeff_value(model_key, 'semiImplicit')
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
        from foamflow.openfoam.v13.combustion_registry import zone_child_refusal
        why = zone_child_refusal(child)  # FF-0891: a nested wrapper recursed without end (RecursionError)
        if why:
            raise ValueError(why)
        saved = self._data
        self._data = {}
        try:
            self.set_model(key)
            return dict(self._data)
        finally:
            self._data = saved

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

    # -- b25-salvage: FF-0042 helpers re-landed from e9044cce, appended at the
    # end of the class so that no line the register cites moves.

    def _declared(self, model_key: str, name: str, fallback):
        """The default a registry entry declares for one of its coefficients.

        FF-0042. Every coefficient the single-step branches emit used to carry
        its default as a literal argument to `_float`, beside a `getValue` on an
        xpath `foamflow.cfg.xsd` did not declare -- so the read could not
        succeed and the literal was the only value that ever reached a case.
        Both halves are corrected together: the xpaths exist now, and the
        fallback is read from the same declaration that supplies the schema
        default and the dialog's placeholder. FF-0043 is the entry about what a
        second copy of a default costs.

        `fallback` is used only when the registry cannot answer at all -- an
        unregistered model, an undeclared coefficient, or a registry that will
        not load. It is never better than the declaration and never worse than
        the literal it replaces.
        """
        try:
            entry = CombustionRegistry.instance().get(model_key)
        except Exception:                                   # pragma: no cover
            entry = None
        declared = (entry.coefficients or {}).get(name) if entry else None
        if not isinstance(declared, dict) or 'default' not in declared:
            return fallback
        return declared['default']

    def _coeff_float(self, model_key: str, name: str) -> float:
        """A numeric coefficient: the document's value, else the declared default.

        `name` is the leaf's path under `/models/combustionModels/<model_key>`
        AND its key in the registry entry -- one spelling, so the schema, the
        registry and this writer cannot drift apart without a visible edit.
        """
        return self._float(
            '/models/combustionModels/%s/%s' % (model_key, name),
            float(self._declared(model_key, name, 0.0)))

    def _coeff_value(self, model_key: str, name: str):
        """A word coefficient: the document's value, else the declared default."""
        return self._value(
            '/models/combustionModels/%s/%s' % (model_key, name),
            self._declared(model_key, name, ''))


def _checked_zone(db, rname, zone):
    """RX2-004, the Generate half of the save refusal: zoneCombustion.C:53-55 stops
    with "Cannot find cellZone" for a zone the region's mesh lacks, so a stored
    name the mesh no longer has is refused here with the zones it has."""
    zones = [name for _czid, name in db.getCellZones(rname) if name != 'All']
    if zone not in zones:
        raise ValueError(
            f'Zone combustion names the cell zone "{zone}", which the mesh of region "{rname}" does not have; '
            f'OpenFOAM 13 stops with "Cannot find cellZone" (zoneCombustion.C:53-55). Choose one of: '
            f'{", ".join(zones) or "(no cell zones)"} under Models > Species & Combustion > Zone.')
    return zone


# --------------------------------------------------------------------------- DF-05 Generate half (GW.6 gap)
# OpenFOAM 13 PaSR reads Cmix with no default (src/combustionModels/PaSR/PaSR.C:52, lookup<scalar>("Cmix")), so a
# PaSRCoeffs without it aborts the solver at start. Save already refuses a blank Cmix (commands/models/
# species_combustion.py _pasr_cmix_refusal); a document that reaches Generate with it blank is refused here with the
# same reason, instead of writing an empty PaSRCoeffs (the zoneCombustion child goes through set_model too).
_set_model_before_df05_generate = CombustionProperties.set_model


def _set_model_df05_generate(self, model_key: str):
    _set_model_before_df05_generate(self, model_key)
    if model_key == 'pasr' and 'Cmix' not in (self._data or {}).get('PaSRCoeffs', {}):
        raise ValueError('PaSR Cmix is empty: OpenFOAM 13 reads Cmix with no default (PaSR.C:52), so the solver '
                         'would stop with "keyword Cmix is undefined". Enter a mixing constant under Models > '
                         'Species & Combustion > PaSR Cmix, e.g. 1.0 (the v13 PaSR tutorials use 1.0).')


_set_model_df05_generate.__wrapped__ = _set_model_before_df05_generate
CombustionProperties.set_model = _set_model_df05_generate
