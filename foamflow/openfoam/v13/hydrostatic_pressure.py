#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""One place that answers "does this case carry prghTotalHydrostaticPressure,
and therefore need ph_rgh?".

FF-0097. The answer used to be computed in four places from two different
questions, and the two questions disagree.

`p.py:387` emits the boundary condition when an outlet's `prghForm` is
`totalHydrostatic` and the field being written is `p_rgh`. The three places
that supply what that boundary condition needs all asked instead whether
`/models/pressureMode` is `ph_rgh`:

  the `ph_rgh` linear-solver entry      `system/fv_solution.py`
  `hydrostaticInitialisation` and      `system/fv_solution.py`, passed through
  `nHydrostaticCorrectors`             by `writers/fv_solution_writers.py`
  the `0/ph_rgh` field itself          `v13/case_spec.py` -> the field manifest
                                       entry gated on
                                       `spec.buoyant_pressure_mode == "ph_rgh"`

Select `p_rgh` on a case whose outlets are total-hydrostatic and the first of
those conditions is true while the other three are false. The generated case
carries `prghTotalHydrostaticPressure` on its outlet patches and has `ph_rgh`
nowhere -- not in `0/`, not in `fvSolution/solvers`, not in `PIMPLE` -- and v13
stops at the first pressure corrector:

    --> FOAM FATAL ERROR:
        request for volScalarField ph_rgh from objectRegistry region0 failed
      #4  Foam::prghTotalHydrostaticPressureFvPatchScalarField::updateCoeffs()
      #7  Foam::solvers::isothermalFluid::correctBuoyantPressure()

The requirement is created by the boundary condition, so it is answered here,
where the boundary condition is what gets asked about.

The repair is the coupling one rather than the refusing one, deliberately: the
alternative -- have `p.py` decline `prghTotalHydrostaticPressure` unless the
mode is `ph_rgh` -- substitutes a different boundary condition for the one the
user picked, and a case that quietly solves different physics is worse than one
that stops.

SCOPE, stated rather than assumed. `prghTotalHydrostaticPressure` is only ever
written onto a `p_rgh` field (`p.py:381` gates the whole block on
`self._field == 'p_rgh'`), and `ph_rgh` exists only for the four modules the
v13 field manifest lists for it: `dpm_inert`, `dpm_droplet`, `dpm_combusting`,
`reacting_multicomponent_combustion`. In those modules `p_rgh` is written
exactly when the resolved pressure mode is `p_rgh` or `ph_rgh`, so those two
modes are the complete set in which the boundary condition can actually reach a
generated case. That is why `hydrostaticPressureRequired` does not fire on a
case whose mode is plain `p`: there is no `p_rgh` file for the BC to land in,
so there is nothing to support. A VoF or Euler case reaches `p_rgh` through its
physics family instead of through the mode, and `ph_rgh` is not a field those
modules have at all -- a total-hydrostatic outlet there is an unsupported
combination rather than a missing field, and forcing `hydrostaticInitialisation
yes` onto it would be this same defect pointing the other way.
"""


def totalHydrostaticOutletExists(db=None, rname=None) -> bool:
    """True when some outlet in the case selects the total-hydrostatic form.

    `db` is taken from the caller so the condition is read from the same
    object the case is being written from. The three gates this replaces each
    constructed a FRESH `CoreDB()` inside a bare except, which meant the
    condition was read from a different object than the one being written and
    any error reading it degraded silently to "not hydrostatic" -- the same
    fatal with no message at all.
    """
    from foamflow.coredb import coredb
    from foamflow.coredb.boundary_db import BoundaryDB

    if db is None:
        db = coredb.CoreDB()
    regions = [rname] if rname else db.getRegions()
    for r in regions:
        for bcid, _name, _ptype in db.getBoundaryConditions(r):
            xpath = BoundaryDB.getXPath(str(bcid)) + '/pressureOutlet/prghForm'
            if db.exists(xpath) and db.getValue(xpath) == 'totalHydrostatic':
                return True
    return False


def hydrostaticPressureRequired(db=None, rname=None) -> bool:
    """True when the generated case must carry `ph_rgh` and its controls.

    Either the user asked for the hydrostatic split outright, or they asked for
    `p_rgh` and then put a boundary condition on it that reads `ph_rgh`. Both
    are the same requirement; only the second one used to go unanswered.
    """
    from foamflow.coredb import coredb

    if db is None:
        db = coredb.CoreDB()
    try:
        mode = db.getValue('/models/pressureMode')
    except (LookupError, ValueError, TypeError, AttributeError):
        return False
    if mode == 'ph_rgh':
        return True
    return mode == 'p_rgh' and totalHydrostaticOutletExists(db, rname)
