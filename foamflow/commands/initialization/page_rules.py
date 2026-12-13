# -*- coding: utf-8 -*-
"""Rules of the Initialization page's own save (stream S4, work package S4-4).

The page (``solution/initialization/initialization_page.py``) and its region
tabs (``solution/initialization/initialization_widget.py``) collect plain
values from their boxes and call these functions; the operations of
``page_ops.py`` call the same functions with the values a caller gives.

* what the page offers: Hybrid (not for a multi-region case, nor for a solver
  module that writes no plain U), Write Phi (a case folder that can hold Phi
  and phi), Also write pressure (a module that reads kinematic p), Initialize
  (no solver running, a family implemented far enough, a valid case spec);
* the checks of a save, in the page's order and with its texts;
* the writes of a save as ordered steps (``commands/inputs/_steps.py`` plus
  ``call``, a store helper of ``InitializationDB``), applied to the page's
  batch writer or inside a command;
* the initial values of a region (the store patch the region service applies
  before the batch writer's items, in one transaction).

No widget here: texts are English, as the page shows them untranslated.
"""
from __future__ import annotations

import re
from pathlib import Path

from ..inputs import _steps

PF_XPATH = '/initialization/potentialFlow'
ABL_XPATH = '/initialization/atmBoundaryLayer'
DEFAULT_NON_ORTHO = 5
NON_ORTHO_RANGE = (0, 100)

NO_PLAIN_U_MODULES = {'multiphaseEuler', 'incompressibleDenseParticleFluid', 'solid', 'solidDisplacement'}

HYBRID_MULTI_REGION = ('Hybrid initialization is not available for multi-region cases: potentialFoam cannot '
                       'be aimed at a single region.')
QUESTION_INITIALIZE = 'All saved data will be deleted. OK?'
QUESTION_NOT_APPLIED = ('Initialization configuration has changed but "Initialization" button was not clicked. '
                        'Proceed?')

#: the direct turbulence seeds: leaf -> (box label, the field it seeds); in the page's row order
SEEDS = {
    'turbulentKineticEnergy': ('k [m²/s²]', 'k'),
    'turbulentDissipationRate': ('epsilon [m²/s³]', 'epsilon'),
    'specificDissipationRate': ('omega [1/s]', 'omega'),
    'modifiedTurbulentViscosity': ('nuTilda [m²/s]', 'nuTilda'),
    'turbulentViscosityValue': ('nut [m²/s]', 'nut'),
}

#: the initial-value boxes: key -> (store leaf, label of the checks, limits)
VALUES = {
    'x_velocity': ('velocity/x', 'X-Velocity', {}),
    'y_velocity': ('velocity/y', 'Y-Velocity', {}),
    'z_velocity': ('velocity/z', 'Z-Velocity', {}),
    'pressure': ('pressure', 'Pressure', {}),
    'temperature': ('temperature', 'Temperature', {}),
    'scale_of_velocity': ('scaleOfVelocity', 'Scale of Velocity', {}),
    'turbulent_intensity': ('turbulentIntensity', 'Turbulent Intensity', {'low': 0, 'high': 100}),
    'turbulent_viscosity_ratio': ('turbulentViscosity', 'Turbulent Viscosity Ratio', {}),
    'intermittency': ('intermittency', 'Intermittency', {'low': 0, 'high': 1}),
    'momentum_thickness_re': ('momentumThicknessRe', 'Transition onset momentum-thickness Re', {'low': 0}),
    'reynolds_stress': ('reynoldsStress', 'Reynolds stress', {'low': 0}),
}
#: the boxes checked only while enabled (the velocity, pressure and velocity scale always are)
CHECKED_WHEN_ENABLED = ('temperature', 'turbulent_intensity', 'turbulent_viscosity_ratio', 'intermittency',
                        'momentum_thickness_re', 'reynolds_stress')

WORD = r'''[^\s"'/$;{}]+'''      # OpenFOAM 13 word::valid


# --------------------------------------------------------------------------- reads
def _db(db=None):
    if db is not None:
        return db
    from foamflow.coredb import coredb
    return coredb.CoreDB()


def regions(db=None) -> list:
    """The regions the potential-flow and ABL blocks are written for ('' for
    a single-region case)."""
    names = _db(db).getRegions()
    return names if names else ['']


def tabs(db=None) -> list:
    """``[(region, tab title)]``: one tab per region; a single unnamed region
    is titled with the default region name."""
    from foamflow.coredb.region_db import DEFAULT_REGION_NAME
    names = _db(db).getRegions()
    if len(names) == 1 and not names[0]:
        return [('', DEFAULT_REGION_NAME)]
    return [(r, r) for r in names]


def region_label(rname: str) -> str:
    from foamflow.coredb.region_db import DEFAULT_REGION_NAME
    return DEFAULT_REGION_NAME if rname == '' else rname


def hybrid_unsupported_module() -> bool:
    """FA-A81-1: the case's solver module writes no plain U for potentialFoam."""
    try:
        from foamflow.openfoam.solver import findSolver
        return (getattr(findSolver(), 'solver_module', '') or '') in NO_PLAIN_U_MODULES
    except Exception:
        return False


def hybrid_availability(db=None) -> dict:
    """``{'multi', 'unsupported', 'shown', 'enabled', 'note'}``: potentialFoam
    has no -region option (multi-region: shown, disabled, with the note) and
    reads the plain U of one fluid (unsupported module: hidden)."""
    multi = len([r for r in _db(db).getRegions() if r]) > 1
    unsupported = not multi and hybrid_unsupported_module()
    return {'multi': multi, 'unsupported': unsupported, 'shown': not unsupported,
            'enabled': not (multi or unsupported), 'note': HYBRID_MULTI_REGION if multi else ''}


def write_phi_offered() -> bool:
    """FA-A81-5: -writePhi needs Phi and phi side by side; a case folder that
    cannot hold both is not offered it (unknown folder: offered)."""
    from foamflow.openfoam.file_system import FileSystem
    from foamflow.openfoam.boundary_conditions import Phi
    try:
        known = Path(FileSystem.caseRoot()).is_dir()
    except Exception:
        known = False
    return (not known) or Phi.caseFilesystemIsCaseSensitive()


def write_p_offered() -> bool:
    """FA-RL1-7: the module reads the kinematic p potentialFoam -writep writes."""
    from foamflow.openfoam.boundary_conditions import Phi
    return Phi.writesKinematicP()


def potential_flow_read(db, rname) -> dict:
    """The stored potential-flow choices of one region as the page loads them;
    ``stored`` is False when the region has no block (Standard, 5)."""
    from foamflow.coredb.region_db import RegionDB
    base = RegionDB.getXPath(rname) + PF_XPATH
    try:
        hybrid = db.getValue(base + '/enabled') == 'true'
        return {'stored': True, 'hybrid': hybrid,
                'non_orthogonal_correctors': int(float(db.getValue(base + '/nNonOrthogonalCorrectors') or 5)),
                'write_phi': db.getValue(base + '/writePhi') == 'true',
                'initialise_ubcs': db.getValue(base + '/initialiseUBCs') == 'true',
                'write_p': db.getValue(base + '/writeP') == 'true'}
    except LookupError:
        # A project saved before this block existed has no element, and
        # Standard is what it was doing.
        return {'stored': False, 'hybrid': False, 'non_orthogonal_correctors': DEFAULT_NON_ORTHO}


def atm_boundary_layer_read(rname) -> dict:
    from foamflow.openfoam.system.set_atm_boundary_layer import atmBoundaryLayerSettings
    s = atmBoundaryLayerSettings(rname)
    return {'enabled': s is not None, 'outlet_patches': ' '.join(s['outletPatches']) if s else ''}


def facade():
    """The window's workflow facade (``commands/run/rules.facade``)."""
    from ..run import rules as run_rules
    return run_rules.facade()


def initialize_available(workflow=None) -> bool:
    """The Initialize button: off while the solver runs, for a family not
    implemented far enough, for a case spec its adapter refuses, and when the
    check itself fails. ``workflow``: the facade (default: the window's)."""
    import logging
    if (workflow or facade()).is_solver_active():
        return False
    try:
        from foamflow.openfoam.solver import findSolver
        from foamflow.openfoam.capability_registry import CapabilityRegistry, ImplementationLevel
        from foamflow.openfoam.v13.case_spec import CaseSpec
        from foamflow.openfoam.v13.adapters import get_adapter

        solver_cmd = findSolver()
        family_info = CapabilityRegistry.instance().get_family(solver_cmd.physics_family)
        if family_info and isinstance(family_info.status, ImplementationLevel):
            disallowed = (ImplementationLevel.L0_MISSING,
                          ImplementationLevel.L1_CATALOG_NEEDED,
                          ImplementationLevel.L2_RESOLVER_CATALOG_PARTIAL,
                          ImplementationLevel.L3_GUI_REACHABLE_PARTIAL,
                          ImplementationLevel.B_BOGUS_OR_WRONG)
            if family_info.status in disallowed:
                return False

            spec = CaseSpec.from_db()
            adapter = get_adapter(spec.physics_family)
            if adapter:
                errors = adapter.validate(spec)
                if errors:
                    return False
        return True
    except Exception:
        logging.getLogger('foamflow.view.solution.initialization.initialization_page').exception(
            'Failed to determine solver capability for initialization')
        return False


def solver_active(workflow=None) -> bool:
    return bool((workflow or facade()).is_solver_active())


def out_of_date() -> tuple:
    """D9 FA-A80-11: ``(stale, notice text)`` -- settings feeding the initial
    fields changed after the last Initialize."""
    import logging
    from foamflow.openfoam.file_system import FileSystem
    from foamflow.services import initialization_freshness
    try:
        stale = initialization_freshness.is_out_of_date(FileSystem.caseRoot())
    except Exception:
        logging.getLogger('foamflow.view.solution.initialization.initialization_page').debug(
            'initialisation freshness check failed', exc_info=True)
        stale = False
    return stale, initialization_freshness.notice() if stale else ''


def config_count(db=None) -> int:
    return _db(db).configCount


def box_states(db=None) -> dict:
    """{value key: enabled} of a region tab's boxes, as ``load`` sets them."""
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.turbulence_model_db import RANSModel, TurbulenceModel, TurbulenceModelsDB
    model = TurbulenceModelsDB.getModel()
    transition = model == TurbulenceModel.TRANSITION_SST
    return {'x_velocity': True, 'y_velocity': True, 'z_velocity': True, 'pressure': True,
            'temperature': ModelsDB.isEnergyModelOn(), 'scale_of_velocity': True,
            'turbulent_intensity': not (model == TurbulenceModel.SPALART_ALLMARAS
                                        or TurbulenceModelsDB.getDESRansModel() == RANSModel.SPALART_ALLMARAS
                                        or TurbulenceModelsDB.isLESSpalartAllmarasModel()),
            'turbulent_viscosity_ratio': True, 'intermittency': transition, 'momentum_thickness_re': transition,
            # R is only a field for the Reynolds-stress closures, which the coarse
            # enum buckets under k-epsilon -- gate on the precise registry key.
            'reynolds_stress': TurbulenceModelsDB.getModelKey() in ('LRR', 'SSG')}


def turbulence_group_enabled() -> bool:
    from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
    return TurbulenceModelsDB.getModel() not in (TurbulenceModel.INVISCID, TurbulenceModel.LAMINAR)


def seeds_shown() -> dict:
    """FA-RG2-8: {seed leaf: shown} -- a seed row is shown only when the active
    model solves that field (registry requiredFields); no model: all shown."""
    from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB
    try:
        from foamflow.openfoam.v13.turbulence_registry import TurbulenceRegistry
        model = TurbulenceRegistry.instance().get_model(TurbulenceModelsDB.getModelKey())
    except Exception:
        model = None
    return {leaf: model is None or field in model.required_fields for leaf, (_l, field) in SEEDS.items()}


def vector_fields_shown(section=None, rname=None) -> bool:
    """FA-RG2-10: the additional vector fields are read only by the
    multiphaseEuler writer; elsewhere (and per section) the table is hidden."""
    from foamflow.openfoam.v13 import euler_bc_policy
    return section is None and euler_bc_policy.is_multiphase_euler(rname=rname)


def initial_values_read(db, rname) -> dict:
    """The texts of a region tab's boxes and seeds as ``load`` fills them."""
    from foamflow.coredb.region_db import RegionDB
    iv = RegionDB.getXPath(rname) + '/initialization/initialValues'
    out = {}
    for key, (leaf, _label, _lim) in VALUES.items():
        if key == 'reynolds_stress':
            continue
        out[key] = db.getValue(iv + '/' + leaf)
    out['reynolds_stress'] = (db.getValue(iv + '/reynoldsStress') or '0') if db.exists(iv + '/reynoldsStress') \
        else None
    out['seeds'] = {leaf: (db.getValue(iv + '/' + leaf) or '' if db.exists(iv + '/' + leaf) else '')
                    for leaf in SEEDS}
    return out


def imported_fields_xpath(rname) -> str:
    from foamflow.coredb.region_db import RegionDB
    return RegionDB.getXPath(rname) + '/initialization/importedFields'


def map_fields_xpath(rname) -> str:
    from foamflow.coredb.region_db import RegionDB
    return RegionDB.getXPath(rname) + '/initialization/mapFields'


def imported_fields_read(db, rname) -> dict:
    xpath = imported_fields_xpath(rname)
    try:
        return {'source_directory': db.getValue(xpath + '/sourceDirectory') or '',
                'fields': db.getValue(xpath + '/fields') or ''}
    except LookupError:
        # A project written before the node existed and not yet migrated.
        return {'source_directory': '', 'fields': ''}


def map_fields_read(db, rname) -> dict:
    xpath = map_fields_xpath(rname)
    out = {'enabled': False, 'source_case': '', 'source_time': 'latestTime', 'consistent': True,
           'map_lagrangian': False}
    try:
        exists = db.exists(xpath)
        out['enabled'] = exists and db.getValue(xpath + '/enabled') == 'true'
        out['source_case'] = (db.getValue(xpath + '/sourceCase') if exists else '') or ''
        out['source_time'] = (db.getValue(xpath + '/sourceTime') if exists else '') or 'latestTime'
        out['consistent'] = not exists or db.getValue(xpath + '/consistent') == 'true'
        out['map_lagrangian'] = exists and db.getValue(xpath + '/mapLagrangian') == 'true'
    except LookupError:
        out['enabled'] = False
    return out


def additional_fields_read(rname, section=None) -> dict:
    from foamflow.coredb.initialization_db import InitializationDB
    scalars = InitializationDB.getScalarFields(rname, section)
    vectors = {} if section is not None else InitializationDB.getVectorFields(rname)
    return {'scalar_fields': dict(scalars), 'vector_fields': {k: list(v) for k, v in vectors.items()}}


def name_nameless_sections(db, rname) -> bool:
    """GG-155: a section stored with no name (or 'None') gets a default name,
    in a transaction of its own. True when one was renamed."""
    from foamflow.coredb.initialization_db import InitializationDB
    names = db.getList(f'/regions/region[name="{rname}"]/initialization/advanced/sections/section/name')
    if not any(not (n or '').strip() or n == 'None' for n in names):
        return False
    with db:
        InitializationDB.nameNamelessSections(db, rname)
    return True


def section_names(db, rname) -> list:
    return db.getList(f'/regions/region[name="{rname}"]/initialization/advanced/sections/section/name')



def section_xpath(rname, name) -> str:
    return f'/regions/region[name="{rname}"]/initialization/advanced/sections/section[name="{name}"]'


def section_type(db, rname, name) -> str:
    return db.getValue(section_xpath(rname, name) + '/type')


#: the boundary types "Compute from" offers
COMPUTE_FROM_TYPES = ('velocityInlet', 'freeStream')


def compute_from_choices(db, rname) -> list:
    """``[(bcid, name)]`` of the region's boundaries "Compute from" offers."""
    return [(bcid, name) for bcid, name, bctype in db.getBoundaryConditions(rname)
            if bctype in COMPUTE_FROM_TYPES]


def safe_float(value, default=None):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def safe_ratio(numerator: float, denominator: float):
    if abs(denominator) <= 1e-300:
        return None
    return numerator / denominator


def _log():
    import logging
    return logging.getLogger('foamflow.view.solution.initialization.initialization_widget')


def optional_value(db, xpath: str):
    try:
        if hasattr(db, 'exists') and not db.exists(xpath):
            return None
        return db.getValue(xpath)
    except Exception:
        _log().debug("Optional initialization source value missing: %s", xpath, exc_info=True)
        return None


def boundary_kinematic_viscosity(db, rname, xpath: str, pressure_text, temperature_text):
    """nu of the boundary's material at the pressure and temperature of the
    boxes (None when either is not a number or the material cannot say)."""
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB
    p = safe_float(pressure_text)
    t = safe_float(temperature_text)
    if p is None or t is None:
        return None
    try:
        material = MaterialDB.getMaterialComposition(xpath + '/species', RegionDB.getMaterial(rname))
        rho = db.getDensity(material, t, p)
        mu = db.getViscosity(material, t)
    except Exception:
        _log().debug("Could not compute boundary material properties for %s", xpath, exc_info=True)
        return None
    return mu / rho if rho > 0 else mu


def turbulence_from_k_epsilon(db, xpath: str, v: float, nu: float):
    from math import sqrt
    from foamflow.base.boundary.turbulence import KEpsilonSpecification
    try:
        spec = KEpsilonSpecification(db.getValue(xpath + '/turbulence/k-epsilon/specification'))
        if spec == KEpsilonSpecification.INTENSITY_AND_VISCOSITY_RATIO:
            i = db.getValue(xpath + '/turbulence/k-epsilon/turbulentIntensity')
            b = db.getValue(xpath + '/turbulence/k-epsilon/turbulentViscosityRatio')
            return i, b
        elif spec == KEpsilonSpecification.K_AND_EPSILON:
            k = float(db.getValue(xpath + '/turbulence/k-epsilon/turbulentKineticEnergy'))
            e = float(db.getValue(xpath + '/turbulence/k-epsilon/turbulentDissipationRate'))
            i = safe_ratio(100.0 * sqrt(k / 1.5), v)  # FA-A80-4: percent (coredb_reader divides by 100)
            nut = safe_ratio(0.09 * k * k, e)
            b = safe_ratio(nut, nu) if nut is not None else None
            return str(i) if i is not None else None, str(b) if b is not None else None
    except Exception:
        _log().debug("Could not compute k-epsilon initialization from %s", xpath, exc_info=True)
    return None, None


def turbulence_from_k_omega(db, xpath: str, v: float, nu: float):
    from math import sqrt
    from foamflow.base.boundary.turbulence import KOmegaSpecification
    try:
        spec = KOmegaSpecification(db.getValue(xpath + '/turbulence/k-omega/specification'))
        if spec == KOmegaSpecification.INTENSITY_AND_VISCOSITY_RATIO:
            i = db.getValue(xpath + '/turbulence/k-omega/turbulentIntensity')
            b = db.getValue(xpath + '/turbulence/k-omega/turbulentViscosityRatio')
            return i, b
        elif spec == KOmegaSpecification.K_AND_OMEGA:
            k = float(db.getValue(xpath + '/turbulence/k-omega/turbulentKineticEnergy'))
            w = float(db.getValue(xpath + '/turbulence/k-omega/specificDissipationRate'))
            i = safe_ratio(100.0 * sqrt(k / 1.5), v)  # FA-A80-4: percent (coredb_reader divides by 100)
            nut = safe_ratio(k, w)
            b = safe_ratio(nut, nu) if nut is not None else None
            return str(i) if i is not None else None, str(b) if b is not None else None
    except Exception:
        _log().debug("Could not compute k-omega initialization from %s", xpath, exc_info=True)
    return None, None


def turbulence_from_spalart_allmaras(db, xpath: str, v: float, nu: float):
    from foamflow.coredb.boundary_db import SpalartAllmarasSpecification
    try:
        spec = SpalartAllmarasSpecification(db.getValue(xpath + '/turbulence/spalartAllmaras/specification'))
        if spec == SpalartAllmarasSpecification.TURBULENT_VISCOSITY_RATIO:
            return db.getValue(xpath + '/turbulence/spalartAllmaras/turbulentViscosityRatio')
        elif spec == SpalartAllmarasSpecification.MODIFIED_TURBULENT_VISCOSITY:
            nuTilda = float(db.getValue(xpath + '/turbulence/spalartAllmaras/modifiedTurbulentViscosity'))
            b = safe_ratio(nuTilda, nu)
            return str(b) if b is not None else None
    except Exception:
        _log().debug("Could not compute Spalart-Allmaras initialization from %s", xpath, exc_info=True)
    return None


def compute_from_boundary(db, rname, bcid: int, texts: dict, put) -> dict:
    """"Compute from" a boundary: the boxes it fills, in the tab's order.

    ``db`` is a parsed reader (``CoreDBReader``); ``texts`` holds the box texts
    now ({value key: text}) and follows every ``put(key, text)``, as the boxes
    do (the turbulence values read the pressure and temperature just set).
    Returns ``{'load': {volume_fractions | scalars | species: xpath},
    'refused': ''}``: the boundary blocks the tab's shared inputs reload from.
    """
    from math import sqrt


    from foamflow.base.boundary.temperature import TemperatureProfile
    from foamflow.base.boundary.velocity_inlet import VelocitySpecification, VelocityProfile

    from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.region_db import RegionDB
    from foamflow.coredb.turbulence_model_db import RANSModel, TurbulenceModel, TurbulenceModelsDB

    def set_(key, text):
        texts[key] = text
        put(key, text)

    def set_if(key, value):
        if value is not None:
            set_(key, str(value))

    bctype = BoundaryDB.getBoundaryType(bcid)
    xpath = BoundaryDB.getXPath(bcid)
    load = {}
    v = safe_float(texts.get('scale_of_velocity'), 1.0)

    # Velocity
    if bctype == BoundaryType.VELOCITY_INLET:
        spec = VelocitySpecification(db.getValue(xpath + '/velocityInlet/velocity/specification'))
        if spec == VelocitySpecification.COMPONENT:
            profile = VelocityProfile(db.getValue(xpath + '/velocityInlet/velocity/component/profile'))
            if profile == VelocityProfile.CONSTANT:
                ux = db.getValue(xpath + '/velocityInlet/velocity/component/constant/x')
                uy = db.getValue(xpath + '/velocityInlet/velocity/component/constant/y')
                uz = db.getValue(xpath + '/velocityInlet/velocity/component/constant/z')
                set_('x_velocity', ux)
                set_('y_velocity', uy)
                set_('z_velocity', uz)
                v = sqrt(float(ux) ** 2 + float(uy) ** 2 + float(uz) ** 2)
                set_('scale_of_velocity', str(v))
    elif bctype == BoundaryType.FREE_STREAM:
        dx, dy, dz = db.getFlowDirection(xpath + '/freeStream/flowDirection')
        dMag = sqrt(dx ** 2 + dy ** 2 + dz ** 2)
        speed = str(db.getValue(xpath + '/freeStream/speed') or '').strip()  # T8-M2P C-I: blank, no default
        if dMag <= 0 or not speed:
            _log().warning("Cannot compute initialization from freeStream boundary %s: zero direction or no speed", bcid)
            return {'load': load, 'refused': 'zero flow direction' if dMag <= 0 else 'free-stream speed not entered'}
        am = float(speed) / dMag
        set_('x_velocity', str(am * dx))
        set_('y_velocity', str(am * dy))
        set_('z_velocity', str(am * dz))
        set_('scale_of_velocity', speed)
    # farFieldRiemann branch removed (T9 R1): no v13 farfieldRiemann



























    # pressure
    if bctype == BoundaryType.FREE_STREAM:
        set_('pressure', db.getValue(xpath + '/freeStream/pressure'))



    # temperature
    if bctype in [BoundaryType.VELOCITY_INLET, BoundaryType.FREE_STREAM]:
        if ModelsDB.isEnergyModelOn():
            tProfile = TemperatureProfile(db.getValue(xpath + '/temperature/profile'))
            if tProfile == TemperatureProfile.CONSTANT:
                set_('temperature', db.getValue(xpath + '/temperature/constant'))



    # turbulence intensity, turbulence viscosity
    nu = boundary_kinematic_viscosity(db, rname, xpath, texts.get('pressure'), texts.get('temperature'))
    if nu is not None and (turbulenceModel := TurbulenceModelsDB.getRASModel()):
        if turbulenceModel == TurbulenceModel.K_EPSILON:
            i, b = turbulence_from_k_epsilon(db, xpath, v, nu)
            set_if('turbulent_intensity', i)
            set_if('turbulent_viscosity_ratio', b)
        elif turbulenceModel == TurbulenceModel.K_OMEGA or turbulenceModel == TurbulenceModel.TRANSITION_SST:
            i, b = turbulence_from_k_omega(db, xpath, v, nu)
            set_if('turbulent_intensity', i)
            set_if('turbulent_viscosity_ratio', b)
            if turbulenceModel == TurbulenceModel.TRANSITION_SST:
                set_if('intermittency', optional_value(db, xpath + '/turbulence/transitionSST/intermittency'))
                set_if('momentum_thickness_re',
                       optional_value(db, xpath + '/turbulence/transitionSST/momentumThicknessRe'))
        elif turbulenceModel == TurbulenceModel.SPALART_ALLMARAS:
            set_if('turbulent_viscosity_ratio', turbulence_from_spalart_allmaras(db, xpath, v, nu))
        elif turbulenceModel == TurbulenceModel.DES:
            ransModel = TurbulenceModelsDB.getDESRansModel()
            if ransModel == RANSModel.SPALART_ALLMARAS:
                set_if('turbulent_viscosity_ratio', turbulence_from_spalart_allmaras(db, xpath, v, nu))
            elif ransModel == RANSModel.K_OMEGA_SST:
                i, b = turbulence_from_k_omega(db, xpath, v, nu)
                set_if('turbulent_intensity', i)
                set_if('turbulent_viscosity_ratio', b)

    if bctype == BoundaryType.VELOCITY_INLET:
        load['volume_fractions'] = xpath + '/volumeFractions'
    if bctype in [BoundaryType.VELOCITY_INLET, BoundaryType.FREE_STREAM]:
        load['scalars'] = xpath + '/userDefinedScalars'
        load['species'] = xpath + '/species'
    return {'load': load, 'refused': ''}

# --------------------------------------------------------------------------- checks
def _pfloat(text, label, **limits):
    from foamflow_core.pfloat import PFloat
    return PFloat(text, label, **limits)


def check_additional_fields(scalar_fields: dict, vector_fields: dict) -> str:
    """'' or the refusal text: a field name OpenFOAM accepts, number values."""
    try:
        for name in (*scalar_fields, *vector_fields):   # FA-A80-9
            if not re.fullmatch(WORD, name):
                raise ValueError('Field name "%s" may not contain spaces, quotes, /, $, ;, { or }.' % name)
        for name, value in scalar_fields.items():
            _pfloat(value, 'Additional scalar field ' + name)
        for name, vec in vector_fields.items():
            for label, value in zip(('X', 'Y', 'Z'), vec):
                _pfloat(value, 'Additional vector field ' + name + ' ' + label)
    except ValueError as e:
        return str(e)
    return ''


def _case_path(text: str) -> Path:
    from foamflow.openfoam.file_system import FileSystem
    source = Path(text).expanduser()
    if not source.is_absolute():   # FA-A80-10
        source = Path(FileSystem.caseRoot()) / source
    return source


def check_imported_fields(source_directory: str, fields: str) -> str:
    """'' or the refusal text; the folder is probed before the save, not at
    generation time (a relative folder is relative to the case)."""
    from foamflow.openfoam import imported_fields
    directory = source_directory.strip()
    names = fields.split()
    if names and not directory:
        return 'Imported fields need a source directory.'
    if not (directory and names):
        return ''
    source = _case_path(directory)
    if not source.is_dir():
        return 'Import source directory "{}" does not exist.'.format(directory)
    missing = [n for n in names if not imported_fields.source_field_exists(source, n)]  # GG-304: <name>.gz too
    if missing:
        return 'Import source directory has no field(s): {}.'.format(', '.join(missing))
    return ''


def check_map_fields(enabled: bool, source_case: str, source_time: str) -> str:
    if not enabled:
        return ''
    if not source_case.strip():
        return 'Initialize From Previous Case needs a source case.'
    if not (_case_path(source_case.strip()) / 'system').is_dir():
        return 'Source case "{}" is not an OpenFOAM case folder.'.format(source_case.strip())
    time = source_time.strip()
    if time and time != 'latestTime':
        try:
            float(time)
        except ValueError:
            return 'Source time must be a time or latestTime.'
    return ''


def check_initial_values(rname: str, texts: dict, enabled: dict) -> str:
    """'' or the refusal text of the region's boxes: the velocity, pressure and
    velocity scale always, the others while enabled; in the page's order."""
    label = region_label(rname)
    try:
        for key, (_leaf, name, limits) in VALUES.items():
            if key in CHECKED_WHEN_ENABLED and not enabled.get(key, True):
                continue
            text = texts[key]
            if key == 'reynolds_stress':
                text = text or '0'
            _pfloat(text, f'{name} of region [{label}]', **limits)
    except ValueError as e:
        return str(e)
    return ''


def initial_values_patch(rname: str, texts: dict):
    """The region's initial values as the store patch the region service
    applies (every box, enabled or not; ValueError with the page's text for a
    box that is not a number)."""
    from foamflow.base.region.region_data import RegionInitialization, RegionInitialValues
    from foamflow.base.region.region_patch import RegionInitializationPatch
    from foamflow.base.xml_helper import Vector
    label = region_label(rname)

    def f(key, name=None):
        _leaf, default, limits = VALUES[key]
        text = texts[key]
        if key == 'reynolds_stress':
            text = text or '0'
        return _pfloat(text, f'{name or default} of region [{label}]', **limits)

    return RegionInitializationPatch(
        rname=rname,
        patch=RegionInitialization(
            initialValues=RegionInitialValues(
                velocity=Vector(x=f('x_velocity'), y=f('y_velocity'), z=f('z_velocity')),
                pressure=str(f('pressure')),
                temperature=str(f('temperature')),
                scaleOfVelocity=str(f('scale_of_velocity')),
                turbulentIntensity=str(f('turbulent_intensity')),
                turbulentViscosity=str(f('turbulent_viscosity_ratio', 'Turbulent Viscosity')),
                intermittency=str(f('intermittency')),
                momentumThicknessRe=str(f('momentum_thickness_re')),
                reynoldsStress=str(f('reynolds_stress')))))


# --------------------------------------------------------------------------- write steps
def call(fn: str, args: list, label=None) -> dict:
    """A step that runs ``InitializationDB.<fn>(*args, db=db)``."""
    return {'op': 'call', 'fn': fn, 'args': list(args), 'label': label}


def apply_to_writer(writer, steps) -> None:
    """Queue ``steps`` on the page's batch writer, in order."""
    from foamflow.coredb.initialization_db import InitializationDB
    for s in steps:
        if s['op'] == 'call':
            writer.callFunction(getattr(InitializationDB, s['fn']), tuple(s['args']), s['label'])
        elif s['op'] == 'add_call':
            writer.callFunction('addElementFromString', (s['xpath'], s['xml']), s['label'])
        else:
            _steps.apply_to_writer(writer, [s])


def add_call(xpath: str, xml: str, label=None) -> dict:
    """A child element given as XML text, queued as the writer's
    ``callFunction('addElementFromString', ...)`` (same store effect as
    ``add``)."""
    return {'op': 'add_call', 'xpath': xpath, 'xml': xml, 'label': label}


def _flag(on) -> str:
    return 'true' if on else 'false'


def potential_flow_at_defaults(pf: dict, patch_steps: list) -> bool:
    """True when the controls hold what an absent potentialFlow block means
    (Standard, schema defaults, every patch automatic): nothing to store."""
    return not (pf['hybrid'] or pf['non_orthogonal_correctors'] != DEFAULT_NON_ORTHO or pf['write_phi']
                or pf['initialise_ubcs'] or pf['write_p'] or patch_steps)


PATCH_LABELS = {'group': 'Potential Boundary by Patch', 'patch': 'Potential Boundary on {}'}


def patch_steps(db, rname, choices: dict, labels=None) -> list:
    """The potential boundary per patch (``commands/inputs/potential_patches``)."""
    from ..inputs import potential_patches
    stored = potential_patches.stored_state(db, rname, list(choices))
    return potential_patches.plan(rname, choices, stored, labels or PATCH_LABELS)


def potential_flow_steps(db, pf: dict, patches: list) -> list:
    """A5-04: the block is written for a region that has one, or for every
    region when the controls differ from what an absent block means; a missing
    block is created with its values (an empty ``<enabled/>`` fails the
    boolean facet). The patch rows come LAST: they hang off the block."""
    from foamflow.coredb.region_db import RegionDB
    steps = []
    defaults = potential_flow_at_defaults(pf, patches)
    for rname in regions(db):
        base = RegionDB.getXPath(rname) + PF_XPATH
        if not (db.exists(base) or not defaults):
            continue
        if not db.exists(base):
            parent = RegionDB.getXPath(rname) + '/initialization'
            if db.exists(parent):
                steps.append(_steps.add(parent, (
                    '<potentialFlow xmlns="https://foamflow.org">'
                    '<enabled>%s</enabled>'
                    '<nNonOrthogonalCorrectors>%s</nNonOrthogonalCorrectors>'
                    '<writePhi>%s</writePhi>'
                    '<initialiseUBCs>%s</initialiseUBCs>'
                    '<writeP>%s</writeP>'
                    '</potentialFlow>' % (
                        _flag(pf['hybrid']), str(pf['non_orthogonal_correctors']), _flag(pf['write_phi']),
                        _flag(pf['initialise_ubcs']), _flag(pf['write_p']))),
                    'Potential flow initialization'))
            continue
        steps.append(_steps.setValue(base + '/enabled', _flag(pf['hybrid']), 'Potential flow initialization'))
        steps.append(_steps.setValue(base + '/nNonOrthogonalCorrectors', str(pf['non_orthogonal_correctors']),
                                     'Non-orthogonal correctors'))
        steps.append(_steps.setValue(base + '/writePhi', _flag(pf['write_phi']), 'Write Phi'))
        steps.append(_steps.setValue(base + '/initialiseUBCs', _flag(pf['initialise_ubcs']),
                                     'Initialize U boundary conditions'))
        steps.append(_steps.setValue(base + '/writeP', _flag(pf['write_p']), 'Write P'))
    return steps + list(patches)


def atm_boundary_layer_steps(db, enabled: bool, outlet_patches: str) -> list:
    """GG-648: per region; an absent block already means off."""
    from foamflow.coredb.region_db import RegionDB
    on = _flag(enabled)
    patches = ' '.join(outlet_patches.split())
    steps = []
    for rname in regions(db):
        base = RegionDB.getXPath(rname) + ABL_XPATH
        if not db.exists(base):
            if on == 'false':
                continue
            steps.append(_steps.add(RegionDB.getXPath(rname) + '/initialization', (
                '<atmBoundaryLayer xmlns="https://foamflow.org">'
                '<enabled>true</enabled><outletPatches>%s</outletPatches>'
                '</atmBoundaryLayer>' % patches), 'Atmospheric Boundary Layer'))
            continue
        steps.append(_steps.setValue(base + '/enabled', on, 'Atmospheric Boundary Layer'))
        steps.append(_steps.setValue(base + '/outletPatches', patches, 'Outlet patches'))
    return steps


def additional_fields_steps(rname, section, scalar_fields: dict, vector_fields: dict, had_scalars: bool,
                            had_vectors: bool) -> list:
    """The wildcard scalar (and, region level only, vector) initial fields;
    rebuilt when there are rows or there were stored ones."""
    steps = []
    vectors = {} if section is not None else vector_fields
    if scalar_fields or had_scalars:
        steps.append(call('setScalarFields', [rname, section, scalar_fields], 'Additional scalar fields'))
    if section is None and (vectors or had_vectors):
        steps.append(call('setVectorFields', [rname, vectors], 'Additional vector fields'))
    return steps


def imported_fields_steps(db, rname, source_directory: str, fields: str) -> list:
    """Nothing configured and no node: nothing. A missing node is created by a
    writer item (FA-A56-2), at its schema position (before mapFields)."""
    directory = source_directory.strip()
    names = fields.split()
    xpath = imported_fields_xpath(rname)
    if not (directory or names) and not db.exists(xpath):
        return []
    steps = []
    if not db.exists(xpath):
        from foamflow.coredb.region_db import RegionDB
        steps.append(add_call(RegionDB.getXPath(rname) + '/initialization',
                              '<importedFields xmlns="https://foamflow.org"><sourceDirectory/>'
                              '<fields/></importedFields>', 'Imported fields'))
    steps.append(_steps.setValue(xpath + '/sourceDirectory', directory, 'Import source directory'))
    steps.append(_steps.setValue(xpath + '/fields', ' '.join(names), 'Imported fields'))
    return steps


def map_fields_written(db, rname, enabled: bool) -> bool:
    """Off and never configured: the document is left alone."""
    return bool(enabled) or db.exists(map_fields_xpath(rname))


def map_fields_steps(db, rname, values: dict) -> list:
    """GG-373: the mapFields block (created with the XSD defaults by a writer
    item when missing, then every leaf set)."""
    xpath = map_fields_xpath(rname)
    if not map_fields_written(db, rname, values['enabled']):
        return []
    steps = []
    if not db.exists(xpath):
        from foamflow.coredb.region_db import RegionDB
        steps.append(add_call(RegionDB.getXPath(rname) + '/initialization',
                              '<mapFields xmlns="https://foamflow.org"><enabled>false</enabled>'
                              '<sourceCase/><consistent>true</consistent><sourceTime>latestTime</sourceTime>'
                              '<mapLagrangian>false</mapLagrangian></mapFields>',
                              'Initialize from previous case'))
    steps.append(_steps.setValue(xpath + '/enabled', _flag(values['enabled']), 'Initialize from previous case'))
    steps.append(_steps.setValue(xpath + '/sourceCase', values['source_case'].strip(), 'Source case'))
    steps.append(_steps.setValue(xpath + '/consistent', _flag(values['consistent']), 'Consistent mapping'))
    steps.append(_steps.setValue(xpath + '/sourceTime', values['source_time'].strip() or 'latestTime',
                                 'Source time'))
    steps.append(_steps.setValue(xpath + '/mapLagrangian', _flag(values['map_lagrangian']),
                                 'Map Lagrangian particles'))
    return steps


def seed_steps(db, rname, seeds: dict) -> list:
    """Direct turbulence seeds, written only when filled in (blank: derive);
    a cleared box empties a stored seed (FA-A80-7); a missing leaf is created
    by a writer item at its xs:sequence position (FA-A56-2)."""
    iv_rel = f'regions/region[name="{rname}"]/initialization/initialValues'
    steps = []
    for leaf, text in seeds.items():
        label = SEEDS[leaf][0] if leaf in SEEDS else leaf
        text = text.strip()
        path = iv_rel + '/' + leaf
        if not text:
            if db.exists(path) and (db.getValue(path) or '').strip():
                steps.append(_steps.setValue(path, '', label))
            continue
        if not db.exists(path):
            steps.append(add_call(iv_rel, f'<{leaf} xmlns="https://foamflow.org">0</{leaf}>', label))
        steps.append(_steps.setValue(path, text, label))
    return steps


def apply_in_command(db, steps) -> None:
    """Run ``steps`` inside a command's transaction (``call`` included)."""
    from foamflow.coredb.initialization_db import InitializationDB
    plain = []
    for s in steps:
        if s['op'] == 'call':
            _steps.apply_in_command(db, plain)
            plain = []
            getattr(InitializationDB, s['fn'])(*s['args'], db=db)
        elif s['op'] == 'add_call':
            plain.append(_steps.add(s['xpath'], s['xml'], s['label']))
        else:
            plain.append(s)
    _steps.apply_in_command(db, plain)



def delete_section_steps(rname, name) -> list:
    """Delete of the section list: the section element goes."""
    return [_steps.remove(section_xpath(rname, name))]


def insert_initial_value_leaf(db, iv_path: str, leaf: str, order) -> bool:
    """Create a missing optional initialValues leaf at its schema position
    (``order``: the xs:sequence of initialValues); the caller holds the
    transaction."""
    try:
        from lxml import etree
        parent = db.getElement(iv_path)
        if parent is None:
            return False
        ns = 'https://foamflow.org'
        element = etree.Element(f'{{{ns}}}{leaf}')
        element.text = '0'
        following = order[order.index(leaf) + 1:]
        for index, child in enumerate(parent):
            if isinstance(child.tag, str) and etree.QName(child).localname in following:  # FA-A07-11: skip comments
                parent.insert(index, element)
                return True
        parent.append(element)
        return True
    except Exception:
        _log().debug('insert of initialValues/%s failed', leaf, exc_info=True)
        return False


def apply_patches(db, patches) -> None:
    """The region initial values, in the caller's transaction (what
    ``RegionService.updateInitialization`` does before the writer items)."""
    for p in patches:
        p.applyToDB(db)

# --------------------------------------------------------------------------- the save
def new_writer():
    from foamflow.coredb.coredb_writer import CoreDBWriter
    return CoreDBWriter()


def commit(patches: list, writer) -> None:
    """The region initial values, then the batch writer's items, in one store
    transaction (``RegionService.updateInitialization``); a store refusal of an
    item raises ValueError with the writer's message, and nothing is kept."""
    from foamflow.services.region.region_service import RegionService
    RegionService.updateInitialization(patches, writer)


async def initialize_case(workflow=None) -> None:
    """Initialize: the workflow writes the case and runs the initialisation
    utilities (the solver's own exceptions pass through)."""
    await (workflow or facade()).initialize_case()


def initialize_finish_text(exc) -> str:
    """The progress dialog's closing text for how Initialize ended."""
    from foamflow.openfoam.solver import SolverNotFound
    from foamflow_core.exception import CanceledException
    if exc is None:
        return 'Initialization Completed'
    if isinstance(exc, PermissionError):
        return 'Permission error'
    if isinstance(exc, SolverNotFound):
        return 'Case generating fail. - ' + str(exc)
    if isinstance(exc, CanceledException):
        return 'Calculation cancelled'
    if isinstance(exc, RuntimeError):
        return str(exc)
    return 'Initialization failed - ' + str(exc)


def section_names_shown(db, rname) -> list:
    """The names the section list shows (GG-155): a section stored with no name (or 'None')
    under the default name ``initialization.page.save`` gives it. Nothing is written."""
    from foamflow.coredb.initialization_db import InitializationDB
    names = list(section_names(db, rname))
    for i, name in enumerate(names):
        if not (name or '').strip() or name == 'None':
            names[i] = InitializationDB.uniqueSectionName(db, rname, taken=names)
    return names


# FF-0368 (2026-11-19): the additional vector fields per section.  The table was shown on the
# section dialog's create page and its rows dropped on OK, because a section had no vector
# storage.  A section now stores its own vectorFields (InitializationDB.setSectionVectorFields)
# and setFieldsDict writes them in the section's zone, so the table is offered wherever the
# region table is (multiphaseEuler, FA-RG2-10), for the region and for a section alike.
# Re-bound here so the register-cited lines above stay where they are (FF-H712); the former
# functions are reachable through __wrapped__.
def _vector_fields_shown(section=None, rname=None) -> bool:
    """FA-RG2-10: the additional vector fields are offered with multiphaseEuler (per-phase
    U.<phase>), for the region's initial values and for each section."""
    from foamflow.openfoam.v13 import euler_bc_policy
    return euler_bc_policy.is_multiphase_euler(rname=rname)


def _additional_fields_read(rname, section=None) -> dict:
    from foamflow.coredb.initialization_db import InitializationDB
    scalars = InitializationDB.getScalarFields(rname, section)
    vectors = InitializationDB.getVectorFields(rname, section)
    return {'scalar_fields': dict(scalars), 'vector_fields': {k: list(v) for k, v in vectors.items()}}


def _additional_fields_steps(rname, section, scalar_fields: dict, vector_fields: dict, had_scalars: bool,
                             had_vectors: bool) -> list:
    """The wildcard scalar and vector initial fields of the region (``section`` None) or of one
    section; each table is rebuilt when it has rows or had stored ones."""
    steps = []
    if scalar_fields or had_scalars:
        steps.append(call('setScalarFields', [rname, section, scalar_fields], 'Additional scalar fields'))
    if vector_fields or had_vectors:
        if section is None:
            steps.append(call('setVectorFields', [rname, vector_fields], 'Additional vector fields'))
        else:
            steps.append(call('setSectionVectorFields', [rname, section, vector_fields],
                              'Additional vector fields'))
    return steps


_vector_fields_shown.__wrapped__ = vector_fields_shown
_additional_fields_read.__wrapped__ = additional_fields_read
_additional_fields_steps.__wrapped__ = additional_fields_steps
vector_fields_shown = _vector_fields_shown
additional_fields_read = _additional_fields_read
additional_fields_steps = _additional_fields_steps


# --------------------------------------------------------------------------- FF-0364
# An additional field with no name is refused, not dropped: OpenFOAM 13 sets an
# initial field by its name (setFields / the field file), so a value with no
# name cannot be given to it. One rule for the window and the API.

def nameless_field_message(kind: str, row=None) -> str:
    """The refusal text for an additional ``kind`` ('scalar' or 'vector')
    field with no name; ``row`` is the 1-based table row, when there is one."""
    where = ' in row %d' % row if row is not None else ''
    return ('The additional %s field%s has no name. OpenFOAM 13 sets an initial '
            'field by its name, so a value without one cannot be written. Enter the '
            'field name (for example T or alpha.water), or remove the row.' % (kind, where))


def _check_additional_fields_named(scalar_fields: dict, vector_fields: dict) -> str:
    """FF-0364: an empty name is refused with its own reason before the
    word::valid check (which would describe it as a bad character)."""
    for kind, fields in (('scalar', scalar_fields or {}), ('vector', vector_fields or {})):
        if any(not str(name).strip() for name in fields):
            return nameless_field_message(kind)
    return _check_additional_fields_named.__wrapped__(scalar_fields, vector_fields)


_check_additional_fields_named.__wrapped__ = check_additional_fields
check_additional_fields = _check_additional_fields_named
