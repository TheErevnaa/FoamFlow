# -*- coding: utf-8 -*-
"""T9-W2: save rule ``U-SHOCK-SCHEME`` (registered into commands/save_rules.py).

A shockFluid scheme leaf the case writer has no form for -- a momentum scheme the shockFluid box
does not offer (limitedLinear, secondOrderUpwindGradU: T9 R1 dropped them, conditions_rules
SHOCK_MOMENTUM_DROPPED) or an energy / turbulence value outside the writer's maps -- was refused
only at generation (openfoam/system/fv_schemes.py ``_refuseShockMomentum``), or, for energy and
turbulence, silently written as vanLeer. The save that leaves such a value on a density-based case
is refused here with the generator's text (fv_schemes ``shockSchemeRefusals``): the Numerical
Conditions save that stores it, and the General save that switches a case holding it to shockFluid.
"""
from __future__ import annotations

RULE_ID = 'U-SHOCK-SCHEME'
OWNER_OPS = ('numerics.page.save', 'general.settings.set',
             'models.solver_algorithm.save')    # FF-0859: the Solver Algorithm dialog switches to shockFluid too


def messages(db=None) -> list:
    from foamflow.openfoam.system.fv_schemes import shockSchemeRefusals
    if db is None:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
    return shockSchemeRefusals(db)


def _register() -> None:
    from foamflow.commands import save_rules
    if RULE_ID in {r.id for r in save_rules.rules()}:
        return
    save_rules.register(save_rules.SaveRule(
        RULE_ID, OWNER_OPS, messages,
        source='foamflow/openfoam/system/fv_schemes.py:shockSchemeRefusals _refuseShockMomentum _refuseShockLeaf',
        register_ids=('T9-W2',)))


_register()

__all__ = ['RULE_ID', 'OWNER_OPS', 'messages']
