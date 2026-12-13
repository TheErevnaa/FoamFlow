# -*- coding: utf-8 -*-
"""The zero-dimensional reactor's two preconditions, in one place (FF-0049).

`zeroDimensionalFixedPressure` is a first-class feature -- an fvModel facade, a
DB reader, a paired fvConstraints writer and a capability entry -- and v13
accepts it only on a mesh with no geometric directions
(`zeroDimensionalFixedPressureConstraint.C:155-161`):

    if (mesh.nGeometricD() != 0)
        FatalIOErrorInFunction(dict)
            << "Zero-dimensional fvConstraint applied to a "
            << mesh.nGeometricD() << "-dimensional mesh"

That mesh is not built by `blockMesh`. v13 builds it with a dedicated stock
utility, `zeroDimensionalMesh`, which its own reactor tutorial calls in place of
`blockMesh` (`tutorials/multicomponentFluid/nc7h16/Allrun`). Before this module
the string did not occur anywhere in `foamflow/**` or `resources/**`, so every
mesh the product could offer had at least one geometric direction and enabling
the reactor always ended at the fatal above.

`meshUtilityCommand` is the product's answer to "which mesher does this case
need", and `reactorEnabled` is the predicate both blockers are decided from, so
the mesh side and the `limitPressure` side cannot drift apart the way the
writer's skip list and its own comment did.
"""

import logging; from foamflow.openfoam.generation_report import writer_fault

logger = logging.getLogger(__name__)


#: v13's stock zero-dimensional mesher, called by the nc7h16 reactor tutorial
#: in place of blockMesh.
ZERO_DIMENSIONAL_MESHER = 'zeroDimensionalMesh'

#: What every other case is meshed with when the mesh is generated rather than
#: imported.
DEFAULT_MESHER = 'blockMesh'


def reactorEnabled(db=None) -> bool:
    """True when this case has the zero-dimensional reactor switched on.

    Reads the same leaf the constant/fvModels and system/fvConstraints writers
    read, through the same capability predicate, so the answer here is the
    answer those files were written from. Unlike `should_emit_feature` this does
    not report an inactive-feature skip: it is a question, not a write, and the
    writers already report the skip once.
    """
    try:
        from foamflow.coredb.models_db import ModelsDB
        from foamflow.openfoam.feature_availability import FeatureAvailability
        settings = ModelsDB.getConstantFvModels(db)
        zero_d = settings.get('zeroDimensionalFixedPressure', {}) or {}
        if not zero_d.get('enabled', False):
            return False
        return bool(FeatureAvailability.from_db(db).predicate('zero_d_reactor'))
    except Exception as e:  # pragma: no cover - defensive
        writer_fault('zero_dimensional_reactor.reactorEnabled', e); logger.debug("zero-dimensional reactor lookup failed: %s", e)
        return False


def meshUtility(db=None) -> str:
    """The mesher this case needs: `zeroDimensionalMesh` for the reactor."""
    return ZERO_DIMENSIONAL_MESHER if reactorEnabled(db) else DEFAULT_MESHER


def meshUtilityCommand(db=None, args=()) -> list:
    """`meshUtility` as a command, for the callers that run one."""
    return [meshUtility(db), *args]
