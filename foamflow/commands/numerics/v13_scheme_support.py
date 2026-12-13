# -*- coding: utf-8 -*-
"""T9-W2: the OpenFOAM v13 support table (foamflow/openfoam/v13_support.py, kind ``scheme``)
read by the numerics operations.

One decider per surface:

* Numerical Conditions page: ``conditions_rules.time_items`` / ``scheme_items`` (the choices
  ``numerics.page.get`` returns and ``numerics.page.save`` accepts) drop the values the table
  refuses in the case's solver module (:func:`filter_items`); the page's combos show what those
  rules offer (numerical_conditions_page.py, T9-W2 tail).
* Advanced Scheme Overrides: the dialog's shortlists (scheme_overrides_dialog.py ``_schemesFor``)
  drop the texts :func:`override_refusal` refuses, and ``numerics.scheme_overrides.set`` refuses
  such a row with the table's reason.
* Save rule ``U-V13-SCHEME`` (registered here into commands/save_rules.py): the save that leaves
  the stored schemes on a refused (scheme, module) pair -- the ddt default v13 reads (time scheme
  or a ddt override row), a stored scheme combo value, a stored override row -- is refused;
  generation refuses the stored case with the same text (services/setup_api/rules.py tail).

Rows: ``ddt_scheme:<page value>``, ``div_scheme:<page value>``, ``grad_limiter:<value>``,
``flux_scheme:<value>``, ``scheme_override:<text>``. The module is the case's v13 solver module
(v13_support.active_module()); an unknown module or an option with no row is never refused.
"""
from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger(__name__)

KIND = 'scheme'
RULE_ID = 'U-V13-SCHEME'

# page control -> table category
CONTROL_CATEGORY = {
    'discretizationSchemeTime': 'ddt_scheme',
    'discretizationSchemeMomentum': 'div_scheme',
    'discretizationSchemeEnergy': 'div_scheme',
    'discretizationSchemeTurbulence': 'div_scheme',
    'discretizationSchemeVolumeFraction': 'div_scheme',
    'discretizationSchemeScalar': 'div_scheme',
    'discretizationSchemeSpecies': 'div_scheme',
    'pressureFlux': 'div_scheme',
    'gradientLimiter': 'grad_limiter',
    'fluxScheme': 'flux_scheme',
}
# page control -> store leaf under /numericalConditions/discretizationSchemes
CONTROL_LEAF = {
    'discretizationSchemeTime': 'time',
    'discretizationSchemeMomentum': 'momentum',
    'discretizationSchemeEnergy': 'energy',
    'discretizationSchemeTurbulence': 'turbulentKineticEnergy',
    'discretizationSchemeVolumeFraction': 'volumeFraction',
    'discretizationSchemeScalar': 'scalar',
    'discretizationSchemeSpecies': 'species',
    'pressureFlux': 'pressureFlux',
    'gradientLimiter': 'gradientLimiter',
    'fluxScheme': 'fluxScheme',
}
SCHEMES_XPATH = '/numericalConditions/discretizationSchemes'


def module() -> Optional[str]:
    from foamflow.openfoam import v13_support
    return v13_support.active_module()


def refusal(control: str, value, mod: Optional[str] = None) -> str:
    """The table's reason (with its v13 citation) why page control ``control`` may not take
    ``value`` in module ``mod`` (default: the case's); '' when accepted or unknown."""
    category = CONTROL_CATEGORY.get(control)
    if not category or value in (None, ''):
        return ''
    from foamflow.openfoam import v13_support
    value = getattr(value, 'value', value)
    return v13_support.refusal_reason(KIND, module() if mod is None else mod, f'{category}:{value}')


def filter_items(control: str, items, mod: Optional[str] = None) -> tuple:
    """``items`` without the values the table refuses for ``control`` (order kept)."""
    if control not in CONTROL_CATEGORY:
        return tuple(items)
    mod = module() if mod is None else mod
    return tuple(i for i in items if not refusal(control, i, mod))


def _override_ddt_word(scheme: str) -> str:
    words = (scheme or '').split()
    if words and words[0] == 'bounded':
        words = words[1:]
    return words[0] if words else ''


def override_refusal(family: str, scheme: str, mod: Optional[str] = None) -> str:
    """The table's reason why an Advanced Scheme Overrides row (``family``, ``scheme``) is refused in
    module ``mod``; '' when accepted or unknown. The row's text is looked up as
    ``scheme_override:<text>``; a ddt row also by its scheme word as ``ddt_scheme:<word>``."""
    from foamflow.openfoam import v13_support
    text = (scheme or '').strip()
    if not text:
        return ''
    mod = module() if mod is None else mod
    why = v13_support.refusal_reason(KIND, mod, f'scheme_override:{text}')
    if not why and family == 'ddt':
        word = _override_ddt_word(text)
        if word:
            why = v13_support.refusal_reason(KIND, mod, f'ddt_scheme:{word}')
    return why


# A ddt localEuler row in these modules is refused at save by the modules' own rules (U-STRUCTURAL-LTS,
# FF-0130; U-FILM-LTS, FF-0164) with their established text; numerics.scheme_overrides.set leaves the
# row to them instead of refusing it a second way (the shortlist still drops it).
OWN_DDT_RULE_MODULES = ('solidDisplacement', 'isothermalFilm')


def op_refusal(family: str, scheme: str, mod: Optional[str] = None) -> str:
    """:func:`override_refusal` as numerics.scheme_overrides.set applies it."""
    mod = module() if mod is None else mod
    if family == 'ddt' and mod in OWN_DDT_RULE_MODULES:
        return ''
    return override_refusal(family, scheme, mod)


def filter_override_schemes(family: str, schemes, mod: Optional[str] = None) -> list:
    mod = module() if mod is None else mod
    return [s for s in schemes if not override_refusal(family, s, mod)]


# ------------------------------------------------------------------ the stored case
def _value(db, leaf: str) -> str:
    xp = f'{SCHEMES_XPATH}/{leaf}'
    try:
        return str(db.getValue(xp) or '') if db.exists(xp) else ''
    except Exception:                                    # noqa: BLE001 - unreadable leaf: nothing to judge
        return ''


def _effective_ddt(db) -> str:
    try:
        from foamflow.openfoam.case_generator import _effectiveDdtDefault
        from foamflow.coredb.coredb_reader import CoreDBReader
        return _effectiveDdtDefault(CoreDBReader()) or ''
    except Exception:                                    # noqa: BLE001 - no case: nothing to judge
        logger.debug('effective ddt probe failed', exc_info=True)
        return ''


def _covered_by_generator_rule() -> bool:
    """The structural (FF-0130) and standalone-film (FF-0164) localEuler refusals already refuse the
    ddt default in their modules with their own text (save rules U-STRUCTURAL-LTS, U-FILM-LTS)."""
    try:
        from foamflow.openfoam import case_generator as cg
        return bool(cg.structuralTimeSchemeError() or cg.filmTimeSchemeError())
    except Exception:                                    # noqa: BLE001
        return False


# a ddt word as written (override row) -> the page value the table names; other words are their own
_DDT_PAGE_VALUE = {s: c for c, s in __import__('foamflow.coredb.numerical_db', fromlist=['NumericalDB']).NumericalDB.TIME_CHOICE_TO_DDT_SCHEME.items() if c == 'secondOrderImplicit'}  # REG_834b u: read from the one table


def stored_refusals(db=None) -> list:
    """One message per stored scheme the table refuses in the case's module."""
    if db is None:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
    mod = module()
    if not mod:
        return []
    out = []
    word = _override_ddt_word(_effective_ddt(db))
    ddt = _DDT_PAGE_VALUE.get(word, word)
    if ddt:
        why = refusal('discretizationSchemeTime', ddt, mod)
        if why and not _covered_by_generator_rule():
            out.append(f'Time scheme: the ddt default {ddt} (Numerical Conditions time scheme or a Scheme '
                       f'Overrides ddt row) is not accepted by the OpenFOAM 13 solver module {mod}: {why}')
    for control, leaf in CONTROL_LEAF.items():
        if control == 'discretizationSchemeTime':
            continue
        value = _value(db, leaf)
        why = refusal(control, value, mod) if value else ''
        if why:
            out.append(f'{control}: {value} is not accepted by the OpenFOAM 13 solver module {mod}: {why}')
    try:
        from foamflow.coredb.numerical_db import NumericalDB
        overrides = list(NumericalDB.iterSchemeOverrides(db))
    except Exception:                                    # noqa: BLE001 - no override block
        overrides = []
    for o in overrides:
        if o.get('family') == 'ddt' and o.get('key') == 'default':
            continue                                     # judged above as the effective ddt default
        why = override_refusal(o.get('family'), o.get('scheme'), mod)
        if why:
            out.append(f'Scheme override {o.get("family")} {o.get("key")}: {o.get("scheme")} is not accepted '
                       f'by the OpenFOAM 13 solver module {mod}: {why}')
    return out


def save_rule_messages(db=None) -> list:
    """The save rule's messages: the generation refusals' text (services/setup_api/rules.py
    ``_v13_scheme_refusals``), so the save and generation say the same."""
    from foamflow.services.setup_api import rules as setup_rules
    if db is None:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
    return [r['message'] for r in setup_rules._v13_scheme_refusals(db)]


# The saves that can leave a stored scheme on a refused pair: the scheme choices themselves, and
# the model settings that choose the case's solver module.
OWNER_OPS = ('numerics.page.save', 'numerics.scheme_overrides.set', 'general.settings.set',
             'models.energy.save', 'models.multiphase.save', 'models.dpm.save', 'models.film.save',
             'models.structural.save',
             'models.solver_algorithm.save')    # FF-0859: the Solver Algorithm dialog switches the module too


def _register() -> None:
    from foamflow.commands import save_rules
    if RULE_ID in {r.id for r in save_rules.rules()}:
        return
    save_rules.register(save_rules.SaveRule(
        RULE_ID, OWNER_OPS, save_rule_messages,
        source='foamflow/services/setup_api/rules.py:_v13_scheme_refusals', register_ids=('T9-W2',)))


_register()

__all__ = ['KIND', 'RULE_ID', 'CONTROL_CATEGORY', 'CONTROL_LEAF', 'OWNER_OPS', 'module', 'refusal', 'filter_items',
           'override_refusal', 'op_refusal', 'filter_override_schemes', 'stored_refusals', 'save_rule_messages']
