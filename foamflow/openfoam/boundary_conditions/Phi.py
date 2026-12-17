#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""`0/Phi` — the velocity potential potentialFoam solves for.

Phi is an INPUT, not an output. potentialFoam reads it, uses its boundary
conditions to solve the potential equation, and writes U and phi; it writes Phi
back only when called with `-writePhi`. Neither cavitatingBullet nor ballValve
passes that flag — both run `potentialFoam -pName p_rgh` — so the `0/Phi` those
tutorials ship is a boundary-condition template the initialisation needs, and a
case that omits it cannot be initialised the way the reference was.

The boundary conditions follow the pressure field, which is what the potential
equation is solved against: where pressure is prescribed the potential is fixed,
and everywhere else it takes a zero gradient.
"""
import logging
from pathlib import Path

from foamflow.coredb import coredb
from foamflow.coredb.coredb import _find_nsmap as _nsmap
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
from foamflow.coredb.region_db import RegionDB

from .boundary_condition import BoundaryCondition

logger = logging.getLogger(__name__)

# Patch types at which the PRESSURE is prescribed. The potential is fixed there
# for the same reason: it is the potential's Dirichlet boundary.
_FIXED_POTENTIAL_TYPES = (
    BoundaryType.PRESSURE_OUTLET,
    BoundaryType.OPEN_CHANNEL_INLET,
    BoundaryType.OPEN_CHANNEL_OUTLET,
    BoundaryType.FREE_STREAM,
    BoundaryType.SUBSONIC_OUTFLOW,
)


class Phi(BoundaryCondition):
    # Velocity potential: m^2/s.
    DIMENSIONS = '[0 2 -1 0 0 0 0]'

    def __init__(self, region, time, processorNo, field='Phi'):
        super().__init__(region, time, processorNo, field)
        self._region = region
        self.dimensions = self.DIMENSIONS

    def build0(self):
        """Write 0/Phi only for a case that asked for potential-flow init.

        OpenFOAM 13 opens Phi with READ_IF_PRESENT and, absent, infers the
        potential's boundary types from the selected pressure field. That
        inference is usually what the case wants, but it is not always: ballValve
        ships a 0/Phi whose inlet is zeroGradient even though its p_rgh inlet
        (prghTotalPressure) fixes a value and would therefore have been inferred
        as fixedValue. A file is the only way to say that.

        The remaining constraint is the filesystem — see customPhiAllowed.
        """
        self._data = None
        if not potentialFlowEnabled(self._region.rname):
            return self
        if not customPhiAllowed():
            # Inference from the pressure field is the intended path.
            return self

        self._data = {
            'dimensions': self.DIMENSIONS,
            'internalField': ('uniform', 0),
            'boundaryField': self._constructBoundaryField(),
        }
        return self

    def _patchTreatments(self):
        """Per-patch overrides of the inferred potential boundary, by name."""
        base = (RegionDB.getXPath(self._region.rname)
                + '/initialization/potentialFlow/patchTreatments')
        db = coredb.CoreDB()
        out = {}
        if not db.exists(base):
            return out
        for entry in db.getElements(base + '/patch'):
            name = entry.find('name', namespaces=_nsmap)
            treatment = entry.find('treatment', namespaces=_nsmap)
            if name is not None and treatment is not None and (treatment.text or ''):
                out[(name.text or '').strip()] = treatment.text.strip()
        return out

    def _constructBoundaryField(self):
        """Mirror potentialFoam's own inference, then apply any override.

        createFields.H builds PhiBCTypes as zeroGradient everywhere and
        fixedValue on each patch whose PRESSURE field fixesValue(). Reproducing
        that keeps a written 0/Phi identical to the file OpenFOAM would have
        constructed for itself, so the only thing the file can change is what
        the user explicitly asked to change.
        """
        overrides = self._patchTreatments()
        field = {}

        for bcid, name, type_ in self._region.boundaries:
            constraint = self._constructConstraintPatch(bcid, type_)
            if constraint is not None:
                field[name] = constraint
                continue

            treatment = overrides.get(name)
            if treatment is None:
                treatment = ('fixedValue'
                             if BoundaryType(type_) in _FIXED_POTENTIAL_TYPES
                             else 'zeroGradient')
            field[name] = (self._constructFixedValue(0)
                           if treatment == 'fixedValue'
                           else self._constructZeroGradient())

        return field

    def _constructConstraintPatch(self, bcid, type_):
        """Constraint patches take their geometric type, never a value."""
        return {
            BoundaryType.SYMMETRY.value:             self._constructSymmetry,
            BoundaryType.EMPTY.value:                self._constructEmpty,
            BoundaryType.CYCLIC.value:               self._constructCyclic,
            BoundaryType.NON_CONFORMAL_CYCLIC.value: self._constructNonConformalCyclic,
            BoundaryType.WEDGE.value:                self._constructWedge,
        }.get(type_, lambda: None)()


def caseFilesystemIsCaseSensitive() -> bool:
    """True when the case directory can hold both `Phi` and `phi`.

    Probed, not assumed from the platform: a case may live on a mounted
    case-sensitive volume even on Windows, and a WSL path certainly can.
    """
    import os
    import tempfile
    try:
        from foamflow.openfoam.file_system import FileSystem
        root = Path(FileSystem.caseRoot())
    except Exception:
        return False
    if not root.is_dir():
        return False
    probe = root / '.foamflow_case_probe_Phi'
    other = root / '.foamflow_case_probe_phi'
    try:
        probe.write_text('x', encoding='utf-8')
        sensitive = not other.exists()
        return sensitive
    except OSError:
        return False
    finally:
        for f in (probe, other):
            try:
                f.unlink()
            except OSError:
                pass


def volumetricPhiSurvivesInitialisation() -> bool:
    """True when potentialFoam's `0/phi` is KEPT after initialisation.

    The generator drops the volumetric phi for every solver family that wants a
    mass flux, and keeps it for the families listed in _VOLUMETRIC_PHI_MODULES.
    That distinction decides whether a `Phi`/`phi` collision can outlive the
    initialisation.
    """
    try:
        from foamflow.openfoam.case_generator import _VOLUMETRIC_PHI_MODULES
        from foamflow.openfoam.solver import findSolver
        module = getattr(findSolver(), 'solver_module', '') or ''
    except Exception:
        logger.debug('could not determine the solver module', exc_info=True)
        return True          # unknown: assume the collision can persist
    return module in _VOLUMETRIC_PHI_MODULES


def customPhiAllowed() -> bool:
    """Whether a hand-written 0/Phi can safely be produced for this case.

    On a case-sensitive filesystem the two files simply coexist.

    On a case-insensitive one they are the SAME directory entry, and the danger
    is not the write itself — potentialFoam reads Phi at construction and writes
    phi at the end, so the run is unaffected — but what is left behind. If phi
    survives, `0/Phi` is thereafter a file whose contents declare
    `class surfaceScalarField; object phi`, and the next run's READ_IF_PRESENT
    lookup of Phi aborts on the class mismatch. Where the generator already
    removes phi after initialisation (every family that wants a mass flux),
    nothing survives to collide and the template is safe to write.
    """
    if caseFilesystemIsCaseSensitive():
        return True
    return not volumetricPhiSurvivesInitialisation()


def potentialFlowEnabled(rname: str) -> bool:
    """True when this region asked for potential-flow initialisation."""
    try:
        return coredb.CoreDB().getValue(
            RegionDB.getXPath(rname)
            + '/initialization/potentialFlow/enabled') == 'true'
    except (LookupError, ValueError, TypeError, AttributeError):
        return False


def writesKinematicP() -> bool:
    """FA-RL1-7: True when the case's module reads the kinematic pressure
    potentialFoam -writep produces (potentialFoam.C:146-189)."""
    try:
        from foamflow.openfoam import solver as _solver
        return _solver.findSolver().solver_module == 'incompressibleFluid'
    except Exception:  # noqa: BLE001 - no solver resolvable: do not offer it
        logger.debug('solver module unresolved for -writep', exc_info=True)
        return False


def potentialFlowCommand(rname: str) -> list:
    """The `potentialFoam` invocation this region's settings describe, or [].

    Returned as an argument list so the caller can run it verbatim; the harness
    and the run pipeline must treat a FAILURE as fatal, because the case would
    otherwise start from a state nobody chose.
    """
    if not potentialFlowEnabled(rname):
        return []
    db = coredb.CoreDB()
    base = RegionDB.getXPath(rname) + '/initialization/potentialFlow'
    args = ['potentialFoam']
    try:
        # FA-A81-2: -pName is the case's pressure field (createFields.H:44-70);
        # a p_rgh case writes 0/p calculated, a p case has no 0/p_rgh.
        from foamflow.openfoam import solver as _solver
        pname = 'p_rgh' if _solver.usePrgh() else 'p'
        if pname != 'p':
            args += ['-pName', pname]
        if db.getValue(base + '/writePhi') == 'true':
            args += ['-writePhi']
        if db.getValue(base + '/initialiseUBCs') == 'true':
            args += ['-initialiseUBCs']
        # Off unless asked: Fluent's hybrid gives an initial pressure field and
        # potentialFoam can, but no tutorial in the corpus uses it, so defaulting
        # it on would make every generated case differ from its reference.
        # FA-RL1-7: -writep solves a density-free Poisson equation, so the p
        # it writes is kinematic (potentialFoam.C:146-189); only
        # incompressibleFluid reads a kinematic p.
        if db.getValue(base + '/writeP') == 'true' and writesKinematicP():
            args += ['-writep']
    except (LookupError, ValueError, TypeError):
        logger.debug('potentialFlow settings unreadable for %s', rname,
                     exc_info=True)
    return args


# GW.7 PF-44 (FF-0972): every constraint patch takes its constraint patchField in 0/Phi, as in the other field
# files (constraint_patch_fields.constraint_entry). The table above lacked nonConformalError, the porous-jump and
# fan cyclics and a non-region Interface, so those fell through to zeroGradient and v13 refused the file
# (fvPatchFieldNew.C, "inconsistent patch and patchField types"): ballValve's nonConformalError_on_pipeNonCouple
# stopped potentialFoam. Appended so no cited line moves (FF-H712).
def _constructConstraintPatch_PF44(self, bcid, type_):
    from foamflow.openfoam.boundary_conditions.constraint_patch_fields import constraint_entry
    return constraint_entry(self, bcid, type_)


Phi._constructConstraintPatch = _constructConstraintPatch_PF44


# ---- D-PHICASE (r1119-b): on a case-insensitive case folder 0/Phi lives only while potentialFoam runs -------------
# Appended, so no cited line moves. On such a folder `Phi` and `phi` are ONE directory entry. Every v13 solver module
# opens its flux `phi` READ_IF_PRESENT (e.g. compressibleVoF), so a velocity-potential template left in the start-time
# directory is read as the flux and the run stops: "Unknown patchField type zeroGradient ... for field phi"
# (diag_r1118 test_44_ballValve, after a Generate that skipped initialisation). customPhiAllowed only covered the
# potentialFoam -> phi direction. The template is therefore written right before potentialFoam reads it
# (createFields.H, READ_IF_PRESENT) and never left behind; on a case-sensitive folder nothing changes.
import re as _re

_POTENTIAL_TEMPLATE_HEADER = _re.compile(rb'\bclass\s+volScalarField\s*;')


def isPotentialTemplate(path) -> bool:
    """True for a `Phi`/`phi` entry whose FoamFile header is a volScalarField: the
    velocity potential. A flux (surfaceScalarField phi) is never matched."""
    path = Path(path)
    if path.name.lower() != 'phi' or not path.is_file():
        return False
    try:
        with open(path, 'rb') as fh:
            head = fh.read(4096)
    except OSError:
        return False
    return bool(_POTENTIAL_TEMPLATE_HEADER.search(head))


def potentialTemplatePaths(caseRoot, startTime) -> list:
    """The velocity-potential files in the start-time directory of the case and of
    each processor folder."""
    from foamflow.openfoam.hybrid_init_guard import _resolveTimeName
    root = Path(caseRoot)
    found = []
    for parent in [root, *sorted(root.glob('processor[0-9]*'))]:
        d = parent / _resolveTimeName(parent, str(startTime))
        if not d.is_dir():
            continue
        try:
            entries = list(d.iterdir())
        except OSError:
            continue
        found.extend(e for e in entries if isPotentialTemplate(e))
    return found


def removePotentialTemplates(caseRoot, startTime) -> list:
    """Remove the velocity-potential templates from the start-time directories.
    Returns the paths that could NOT be removed."""
    failed = []
    for path in potentialTemplatePaths(caseRoot, startTime):
        try:
            path.unlink()
            logger.info('Removed %s: on a case-insensitive case folder the solver would read it as phi.', path)
        except OSError:
            failed.append(str(path))
    return failed


# ---- F4 (r1119-g): Phi never merges into a flux phi on a case-insensitive folder ----------------------------------
# Appended, so no cited line moves. BoundaryCondition no longer merges a field into an entry that holds another field
# differing only in case (boundary_condition._existingEntryIsThisField). For Phi that entry is the flux `phi`:
#   - a VOLUMETRIC phi (dimensions [0 3 -1 ...], what potentialFoam writes, potentialFoam.C:137) is stale here: the
#     template is only written for modules that want a MASS flux (customPhiAllowed), and for those the generator
#     drops potentialFoam's volumetric phi after initialisation (case_generator _runPotentialFlow). It is removed the
#     same way and the template is written fresh (diag_r1119h test_44_ballValve);
#   - any other phi (a mass flux, e.g. mapped or restart data) is kept intact and the template is not written;
#     potentialFoam then infers the potential's boundaries from the pressure field (createFields.H, READ_IF_PRESENT).
_VOLUMETRIC_FLUX_DIMS = _re.compile(rb'dimensions\s*\[\s*0\s+3\s+-1(\s+0)*\s*\]')


def _isVolumetricFlux(path) -> bool:
    try:
        with open(path, 'rb') as fh:
            head = fh.read(4096)
    except OSError:
        return False
    return bool(_VOLUMETRIC_FLUX_DIMS.search(head))


def _resolveCaseAliasConflict_F4(self, path):
    if _isVolumetricFlux(path) and not volumetricPhiSurvivesInitialisation():
        try:
            Path(path).unlink()
        except OSError:
            logger.warning('Could not remove the stale volumetric phi %s; it is kept and 0/Phi is not written.',
                           path, exc_info=True)
            return 'preserve'
        logger.info('Removed the stale volumetric phi %s: the solver module expects a mass flux; 0/Phi is '
                    'written in its place.', path)
        return 'replace'
    logger.info('%s is a flux phi; it is kept and 0/Phi is not written (case-insensitive folder).', path)
    return 'preserve'


Phi._resolveCaseAliasConflict = _resolveCaseAliasConflict_F4
