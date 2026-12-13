# -*- coding: utf-8 -*-
"""Per-region linear solvers of a multi-region case (GW.7 lane n1).

OpenFOAM 13 reads ``solvers`` from each region's own system/<region>/fvSolution
(tutorials/multiRegion/CHT/reverseBurner solves the solid's ``e`` with PCG/DIC
1e-6 and the gas's ``h`` with PBiCGStab/DILU). FoamFlow kept one case-wide set
(/numericalConditions/linearSolvers). A region may now store its own groups:

* ``/regions/region/numerics/linearSolvers/<group>`` (linearSolverConfigType, the
  fields of the case group), for every group but the next one;
* ``/regions/region/structural/numerics/linearSolverD``, the one address of a
  structural region's D solver (FF-0769; the Stress Analysis rows and the Linear
  Solvers dialog edit the same element).

A region group that is absent follows the case group, so a project that stores none
writes what it wrote before: the store is then read through no view at all.

* :class:`RegionSolverView` answers the case group's xpaths from the region's element;
  every reader of fv_solution.py goes through ``writer._db``, so one view covers them.
* :func:`solver_region` names the region a defaults probe or a matrix-kind question is
  asked for (None: the case).
* :func:`region_groups` lists the groups the region's v13 module solves.
"""
from __future__ import annotations

import contextlib
import contextvars

CASE_XPATH = '/numericalConditions/linearSolvers'

#: every group in the Linear Solvers dialog's order (linear_solver_rules.GROUP_NAMES)
GROUPS = ('p', 'pcorr', 'p_rgh', 'momentum', 'turbulence', 'energy', 'rho', 'alpha', 'cloudAlpha',
          'cellDisplacement', 'radiation', 'shock', 'age', 'Phi', 'scalar', 'alphaDiffusion', 'D')

_REGION = contextvars.ContextVar('linear_solver_region', default=None)


@contextlib.contextmanager
def solver_region(rname):
    """Ask the defaults probe and the matrix kinds for region ``rname`` (None: the case)."""
    token = _REGION.set(rname)
    try:
        yield
    finally:
        _REGION.reset(token)


def current_region():
    return _REGION.get()


def asked_regions(db) -> list:
    """The regions a case-wide question looks at: the one asked for, else every region."""
    rname = _REGION.get()
    return list(db.getRegions()) if rname is None else [rname]


# ------------------------------------------------------------------ where a region stores a group
def _structural(rname, db) -> bool:
    from foamflow.coredb.structural_db import StructuralDB
    return bool(StructuralDB.isStructuralRegion(rname, db))


def parent_xpath(rname) -> str:
    from foamflow.coredb.region_db import RegionDB
    return RegionDB.getXPath(rname) + '/numerics/linearSolvers'


def group_xpath(rname, group, db) -> str:
    """The element a region stores ``group`` in (D of a structural region: linearSolverD)."""
    if group == 'D' and _structural(rname, db):
        from foamflow.coredb.structural_db import StructuralDB
        return StructuralDB.regionLinearSolverDXPath(rname)
    return f'{parent_xpath(rname)}/{group}'


def owns(db, rname, group) -> bool:
    """The region states ``group`` itself. A group element without a solver is no setting."""
    try:
        return bool(str(db.getValue(group_xpath(rname, group, db) + '/solver') or '').strip())
    except (LookupError, ValueError, TypeError, AttributeError):
        return False


def own_groups(db, rname) -> list:
    return [g for g in GROUPS if owns(db, rname, g)]


def regions_with_own(db) -> list:
    """[(region, its own groups)] of a multi-region case, in region order."""
    regions = list(db.getRegions() or [])
    if len(regions) < 2:
        return []
    return [(r, groups) for r in regions if (groups := own_groups(db, r))]


class RegionSolverView:
    """``db`` with each case group's xpaths answered from region ``rname``'s element when the region
    states the group, else from the case. ``follow`` / ``force``: groups shown as the case's / as the
    region's whatever is stored. The thermal-stress energy of a structural region never reads the case
    group: the writer gives it its own entry (_addThermalStressEnergySolver)."""

    def __init__(self, db, rname, follow=(), force=()):
        self._region_solver_db = db
        self.region_solver_rname = rname
        self._region_solver_map = {}
        structural = _structural(rname, db)
        for g in GROUPS:
            if g in force or (g not in follow and owns(db, rname, g)):
                self._region_solver_map[g] = group_xpath(rname, g, db)
            elif g == 'energy' and structural:
                self._region_solver_map[g] = f'{parent_xpath(rname)}/energy' if g not in follow else \
                    f'{parent_xpath(rname)}/energyFollowsTheWriter'

    def _map(self, xpath):
        if isinstance(xpath, str) and xpath.startswith(CASE_XPATH + '/'):
            group, sep, rest = xpath[len(CASE_XPATH) + 1:].partition('/')
            target = self._region_solver_map.get(group)
            if target is not None:
                return target + sep + rest
        return xpath

    def getValue(self, xpath, *args, **kwargs):
        return self._region_solver_db.getValue(self._map(xpath), *args, **kwargs)

    def exists(self, xpath, *args, **kwargs):
        return self._region_solver_db.exists(self._map(xpath), *args, **kwargs)

    def getAttribute(self, xpath, *args, **kwargs):
        return self._region_solver_db.getAttribute(self._map(xpath), *args, **kwargs)

    def getElement(self, xpath, *args, **kwargs):
        return self._region_solver_db.getElement(self._map(xpath), *args, **kwargs)

    def getElements(self, xpath, *args, **kwargs):
        return self._region_solver_db.getElements(self._map(xpath), *args, **kwargs)

    def __getattr__(self, name):
        # object.__getattribute__: no recursion while a copy has no _region_solver_db yet
        return getattr(object.__getattribute__(self, '_region_solver_db'), name)


# ------------------------------------------------------------------ the writer (fv_solution.py, tail)
def use_region_solvers(writer):
    """Before a region's fvSolution is built: its own groups win over the case's. Nothing stored, a
    single-region case, the global multi-region file or a probe asked for the case: ``writer`` is left
    alone."""
    rname = getattr(writer, '_rname', None)
    db = getattr(writer, '_db', None)
    if not rname or db is None or isinstance(db, RegionSolverView):
        return
    from .fv_solution import LinearSolverDefaultsProbe
    probing = isinstance(writer, LinearSolverDefaultsProbe)
    if probing and _REGION.get() != rname:
        return
    try:
        if len(db.getRegions() or []) > 1 and (probing or own_groups(db, rname)):
            writer._db = RegionSolverView(db, rname)
    except (LookupError, AttributeError, TypeError):
        return          # a writer double without a region store


def structural_energy(writer):
    """A structural region with thermal stress: the ``e`` entry _addThermalStressEnergySolver wrote is the
    default the region's own energy group is laid over (read the way every other group is)."""
    from .fv_solution import LinearSolverDefaultsProbe, _final_corrector
    solvers = (getattr(writer, '_data', None) or {}).get('solvers') or {}
    rname = getattr(writer, '_rname', None)
    if 'e' not in solvers or not rname:
        return
    probing = isinstance(writer, LinearSolverDefaultsProbe) and _REGION.get() == rname
    if not probing and not (isinstance(writer._db, RegionSolverView) and owns(writer._db, rname, 'energy')):
        return
    e = writer._read_solver_config('energy', dict(solvers['e']))
    solvers['e'] = e
    solvers['eFinal'] = _final_corrector(e, writer._finalOverrides('energy'))


# ------------------------------------------------------------------ the groups a region solves
#: v13 modules (applications/modules) and the solves they make beyond the region's physics below
_BUOYANT_FLUIDS = ('fluid', 'multicomponentFluid', 'XiFluid', 'isothermalFluid')
_RHO_SOLVED = _BUOYANT_FLUIDS                   # isothermalFluid/correctDensity.C rhoEqn.solve()
_HE_SOLVED = ('fluid', 'multicomponentFluid', 'XiFluid', 'multiphaseEuler')     # EEqn on thermo.he()
_T_SOLVED = ('compressibleVoF', 'compressibleMultiphaseVoF')                    # TEqn (scalar group)
_PHASE_SOLVED = ('incompressibleVoF', 'compressibleVoF', 'incompressibleMultiphaseVoF',
                 'compressibleMultiphaseVoF', 'multiphaseEuler', 'incompressibleDriftFlux')
_DENSE = ('incompressibleDenseParticleFluid', 'compressibleDenseParticleFluid')


def _quiet(fn, default=False):
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001 - an unreadable model leaves the group out; logged
        import logging
        logging.getLogger(__name__).debug('region linear-solver offer: a probe failed (%s)', exc, exc_info=True)
        return default


def _moving(rname) -> bool:
    from .fv_solution import _dynamic_mesh_dict_from_model
    return _dynamic_mesh_dict_from_model(rname)


def _matrix_radiation(db, rname) -> bool:
    """P1 (G) and fvDOM (Ii) solve a matrix; viewFactor does not (viewFactor.C:557)."""
    from foamflow.coredb.coredb_reader import CoreDBReader
    from foamflow.coredb.models_db import ModelsDB, RadiationModel
    from foamflow.openfoam.v13.solved_equations import radiation_active
    return (ModelsDB.getRadiationModel() in (RadiationModel.P1, RadiationModel.FVDOM)
            and radiation_active(CoreDBReader(), rname))         # it asks the region's material phase


def _turbulent(db) -> bool:
    from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
    return TurbulenceModelsDB.getModel(db) not in (TurbulenceModel.INVISCID, TurbulenceModel.LAMINAR)


def _correct_phi(db) -> bool:
    return str(db.getValue('/numericalConditions/solutionControls/correctPhi') or '') == 'yes'


def _age(rname, db) -> bool:
    from foamflow.base.monitor.monitor import MonitorManager
    if _quiet(lambda: db.getBool('/numericalConditions/advanced/collateralFields/age')):
        return True
    return any(m.functionObjectKey == 'age' and (m.region or '') == rname
               for m in MonitorManager.getFunctionObjectMonitors())


def _potential(rname, db) -> bool:
    from foamflow.coredb.region_db import RegionDB
    from foamflow.coredb.write_switches import isOn as _switchOn
    if _quiet(lambda: _switchOn(db, 'potentialFlow')):
        return True
    return str(db.getValue(RegionDB.getXPath(rname) + '/initialization/potentialFlow/enabled')) == 'true'


def region_groups(rname, db) -> list:
    """The groups OpenFOAM 13 solves in region ``rname``, in the dialog's order: the equations of the
    module the region runs (region_solver_rule.region_solver_module) plus the models on in it. Empty for a
    film region: its fvSolution takes the Film model's own solver rows."""
    from foamflow.coredb.region_solver_rule import ROLE_FILM, ROLE_SOLID, region_role, region_solver_module
    role = region_role(rname, db)
    if role == ROLE_FILM:
        return []
    module = region_solver_module(rname, db)
    on = set()
    if module == 'solidDisplacement':
        from foamflow.coredb.structural_db import StructuralDB
        on.add('D')
        if _quiet(lambda: StructuralDB.isThermalStressEnabled(rname, db)):
            on.add('energy')
        return [g for g in GROUPS if g in on]
    if _quiet(lambda: _moving(rname)):
        on |= {'cellDisplacement', 'pcorr'}
    if _quiet(lambda: _matrix_radiation(db, rname)):
        on.add('radiation')
    if role == ROLE_SOLID:
        on.add('energy')
        on -= {'pcorr', 'radiation'}            # no flux to correct; its radiation model is opaqueSolid (no solve)
        return [g for g in GROUPS if g in on]
    from foamflow.openfoam.solver import usePrgh
    on.add('momentum')
    if module == 'shockFluid':
        on |= {'shock', 'energy'}
    else:
        on.add('p_rgh' if _quiet(lambda: usePrgh(rname), True) else 'p')
    if _quiet(lambda: _correct_phi(db)):
        on.add('pcorr')
    if module == 'multiphaseEuler' or _quiet(lambda: _turbulent(db)):
        on.add('turbulence')
    if module in _HE_SOLVED:
        on.add('energy')
    if module in _RHO_SOLVED:
        on.add('rho')
    if module in _PHASE_SOLVED:
        on.add('alpha')
    if module == 'incompressibleDriftFlux':
        on.add('alphaDiffusion')
    if module in _DENSE:
        on.add('cloudAlpha')
    if (module in _T_SOLVED or module == 'multicomponentFluid'
            or _quiet(lambda: bool(db.getUserDefinedScalarsInRegion(rname)))):
        on.add('scalar')
    if _quiet(lambda: _age(rname, db)):
        on.add('age')
    if _quiet(lambda: _potential(rname, db)):
        on.add('Phi')
    return [g for g in GROUPS if g in on]


def region_note(rname, db) -> str:
    """Why a region lists no group ('' when it lists some)."""
    from foamflow.coredb.region_solver_rule import ROLE_FILM, region_role
    if region_role(rname, db) == ROLE_FILM:
        return (f'Region "{rname}" is the film region: its system/{rname}/fvSolution takes the solver rows of the '
                'Film model (Setup > Models > Surface Film Settings, Numerics). Set them there.')
    return ''


__all__ = ['CASE_XPATH', 'GROUPS', 'RegionSolverView', 'solver_region', 'current_region', 'asked_regions',
           'parent_xpath', 'group_xpath', 'owns', 'own_groups', 'regions_with_own', 'use_region_solvers',
           'structural_energy', 'region_groups', 'region_note']
