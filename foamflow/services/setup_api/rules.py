# -*- coding: utf-8 -*-
"""View-only setup business rules, as pure functions (API_CONTRACTS §12.1, owner SETUP).

Each rule used to live only inside a dialog or page.  It is copied here
(S-COPY) so that ``setup_options().fields.validate`` and any non-GUI writer can
ask the same question.  The view copies stay where they are until the
integrator re-points them; tests/w4/test_setup_rules_parity.py pins
``view verdict == rule verdict`` over every input partition.

* R5  positive absolute temperature (temperature_widget.TemperatureWidget.validate,
      the spatial-distribution check in its ``updateDB`` override; free_stream_dialog
      offers the temperature profiles in :data:`FREE_STREAM_TEMPERATURE_PROFILES`).
* P1  zero polynomial (material_dialog._rPolynomialCIsZero and the two
      ``_accept`` overrides; mixture_dialog's per-specie copies).
* DynamicMesh ``enabled`` (dynamic_mesh_page: the save and the motion-type change).
* Boundary-type offer (boundary_type_picker.BoundaryTypePicker.__init__), including
  the free-stream rule the BC package consumes (PACKAGE_INTERFACES §4).

Nothing here imports Qt widgets or a view module; CoreDB is read only by the
``*_now`` helpers, never written.
"""
from __future__ import annotations

import logging
from typing import Iterable, Optional

# --------------------------------------------------------------------------- R5
R5_CODE = 'non_positive_temperature'
R5_EMPTY_CODE = 'temperature_distribution_required'

# free_stream_dialog.py (R5): the temperature profiles a free-stream boundary offers.
FREE_STREAM_TEMPERATURE_PROFILES = ('constant', 'temporalDistribution', 'spatialDistribution')


def _float(value) -> float:
    return float(str(value).strip())


def positive_absolute_temperature(kind: str, data) -> Optional[dict]:
    """R5.  ``None`` when every temperature in ``data`` is a positive absolute
    temperature, else a refusal ``{'code', 'message'}``.

    ``kind``:
      * ``'piecewiseLinear'`` -- rows ``(t, T)``; every ``T`` must be > 0 and the
        table must not be empty (temperature_widget: ``not rows or any(T <= 0)``);
      * ``'polynomial'``      -- coefficient text; the first coefficient (the
        temperature at t = 0) must be > 0; an empty text is refused;
      * ``'spatial'``         -- rows ``(x, y, z, T)``; every ``T`` must be > 0 and
        the table must not be empty.
    A value that does not parse as a number is refused with code ``'not_a_number'``
    (the widget reports the ValueError text and refuses too).
    """
    try:
        if kind == 'piecewiseLinear':
            rows = list(data or ())
            if not rows or any(_float(row[1]) <= 0 for row in rows):
                return {'code': R5_CODE, 'message': 'Every temperature in the piecewise linear '
                        'distribution must be a positive absolute temperature (K).'}
            return None
        if kind == 'polynomial':
            text = '' if data is None else str(data)
            if not text:
                return {'code': R5_EMPTY_CODE, 'message': 'Edit Temperature Polynomial Distribution.'}
            coefficients = text.split()
            if not coefficients or _float(coefficients[0]) <= 0:
                return {'code': R5_CODE, 'message': 'The polynomial temperature at t = 0 (its first '
                        'coefficient) must be a positive absolute temperature (K).'}
            return None
        if kind == 'spatial':
            rows = list(data or ())
            if not rows or any(_float(row[3]) <= 0 for row in rows):
                return {'code': R5_CODE, 'message': 'Every temperature in the spatial distribution '
                        'must be a positive absolute temperature (K).'}
            return None
    except (LookupError, ValueError, TypeError, AttributeError) as exc:
        return {'code': 'not_a_number', 'message': str(exc)}
    raise ValueError(f'unknown temperature kind {kind!r}')


# --------------------------------------------------------------------------- P1
P1_CODE = 'zero_polynomial'


def zero_polynomial(text) -> bool:
    """P1.  True when every coefficient in ``text`` is zero (or the text holds no
    number at all).  A malformed text is NOT a zero polynomial: the store
    refuses it with its own message (material_dialog._rPolynomialCIsZero)."""
    try:
        coeffs = [float(n) for n in str(text or '').split()]
    except ValueError:
        return False
    return not any(coeffs)


# --------------------------------------------------------------------------- DynamicMesh
def dynamic_mesh_enabled(motion) -> bool:
    """The ``enabled`` flag dynamic_mesh_page stores for ``motion`` (a
    ``DynamicMesh`` or ``RegionMotion``): a mover is configured, the mover is
    the multi-valve engine, or the region carries writer output (mesh
    sequence, topology changer, generated zones, distributor, raw dictionary)
    that a disabled region would lose at generation."""
    from foamflow.base.dynamic_mesh.dynamic_mesh import (MotionType, MoverType, regionCarriesWriterOutput,
                                                         resolveMotionSolverFlavor, resolveMoverType)
    return bool(resolveMotionSolverFlavor(motion) != MotionType.NONE
                or resolveMoverType(motion) in (MoverType.MULTI_VALVE_ENGINE, MoverType.INK_JET,
                                                MoverType.INTERPOLATOR)
                or regionCarriesWriterOutput(motion))


# --------------------------------------------------------------------------- boundary types
# The picker's buttons, in its order (boundary_type_picker.py ``self._types`` plus
# the two buttons added in code).  Values are BoundaryType values.
PICKER_TYPES = (
    'velocityInlet', 'flowRateInlet', 'pressureInlet', 'intakeFan', 'ablInlet', 'openChannelInlet',
    'freeStream', 'flowRateOutlet', 'pressureOutlet', 'exhaustFan', 'openChannelOutlet', 'outflow',
    'wall', 'thermoCoupledWall', 'symmetry', 'interface', 'empty', 'cyclic',
    'nonConformalCyclic', 'wedge', 'porousJump', 'fan', 'velocityOutlet', 'supersonicInflow',
    'supersonicFreestream', 'plenum', 'wave',
)


def free_stream_offered(*, compressible: bool, multiphase: bool, density_based: bool) -> bool:
    """The picker shows Free Stream on every case (AB1.C2-FIX2 F1, 2026-12-06: VoF, drift-flux, multiphase
    VoF and Euler run in v13, c2fix2/F1/summary_*.txt; C024: density-based, v13 freestreamPressure...H:39)."""
    del compressible, multiphase, density_based  # kept in the signature: setup.rules.free_stream_offered takes them
    # Euler: the writer names the phase velocity (U U.<phase>, p.py _freestreamPressureOfPhase); no per-region limit
    return True


def offered_boundary_types(*, compressible: bool, energy: bool, multiphase: bool, multi_region: bool,
                           density_based: bool) -> tuple:
    """BoundaryType values the picker offers for a case in this state, in picker order."""
    hidden = set()
    if compressible or multiphase:
        hidden.update(('ablInlet',) if multiphase else ())  # GG-646: v13 fluid/stackPlume
    if not free_stream_offered(compressible=compressible, multiphase=multiphase,
                               density_based=density_based):
        hidden.add('freeStream')
    if not multiphase or multi_region:  # the writer names the liquid phase (u.py _openChannelLiquid); per module: T9-W3 table
        hidden.update(('openChannelInlet', 'openChannelOutlet'))
    if not compressible:
        hidden.update(('supersonicInflow', 'supersonicFreestream'))
    else:
        hidden.add('wave')  # GG-316: waveVelocity / waveAlpha need the free-surface alpha + p_rgh pair
    # FA-RF2-7 plenum (plenumPressure needs a mass flux phi): per solver module in the v13 support table,
    # read by the T9-W3 override at the end of this module
    return tuple(t for t in PICKER_TYPES if t not in hidden)


def case_state() -> dict:
    """The model flags the boundary-type rules read, from the live CoreDB."""
    from foamflow.coredb import coredb
    from foamflow.coredb.general_db import GeneralDB
    from foamflow.coredb.models_db import ModelsDB
    return {
        'compressible': bool(GeneralDB.isCompressible()),
        'energy': bool(ModelsDB.isEnergyModelOn()),
        'multiphase': bool(ModelsDB.anyMultiphaseRegion()),
        'multi_region': len(coredb.CoreDB().getRegions()) > 1,
        'density_based': bool(GeneralDB.isDensityBased()),
    }


def free_stream_offered_now() -> bool:
    s = case_state()
    return free_stream_offered(compressible=s['compressible'], multiphase=s['multiphase'],
                               density_based=s['density_based'])


def free_stream_refusal() -> str:
    """Why Free Stream is not offered now ('' when it is)."""
    s = case_state()
    if free_stream_offered(compressible=s['compressible'], multiphase=s['multiphase'],
                           density_based=s['density_based']):
        return ''
    # AB1.C2-FIX2 F1 (2026-12-06): no case state hides Free Stream any more (multiphase runs in v13, test runs
    # c2fix2/F1/summary_*.txt), so there is no refusal text left; the API keeps the call.
    return ''


def offered_boundary_types_now() -> tuple:
    offered = offered_boundary_types(**case_state())
    if not wave_offered_now():  # FA-A05-2: the picker's rule, on the live case
        offered = tuple(t for t in offered if t != 'wave')
    return offered


def wave_offered_now() -> bool:
    """FA-A05-2: Wave only on an incompressible VoF or single-phase case with Wave Conditions authored.

    waveVelocity / waveAlpha read the wave models from constant/waveProperties
    (OpenFOAM 13 src/waves/derivedFvPatchFields/waveVelocity, waveSuperposition),
    which only Models > Multiphase > Wave Conditions writes; the waves tutorials are
    incompressibleVoF/wave and, single phase, incompressibleFluid/waveSubSurface (waveVelocity, no alpha).
    """
    try:
        from foamflow.coredb import coredb
        from foamflow.coredb.general_db import GeneralDB
        from foamflow.coredb.models_db import MultiphaseModel; kinds = (MultiphaseModel.VOLUME_OF_FLUID, MultiphaseModel.OFF)
        if GeneralDB.isCompressible():
            return False
        from foamflow.coredb.region_db import RegionDB  # MRMP: any such region with its own Wave Conditions
        db = coredb.CoreDB()
        return any(db.exists(x) and db.getAttribute(x, 'disabled') != 'true' for x in (RegionDB.waveConditionsXPath(r) for r in db.getRegions() if RegionDB.getMultiphaseModel(r, db) in kinds))
    except Exception:
        logging.getLogger(__name__).debug('wave availability probe failed; Wave not offered', exc_info=True)
        return False


def first_refusal(refusals: Iterable[Optional[dict]]) -> Optional[dict]:
    for r in refusals:
        if r:
            return r
    return None


__all__ = ['FREE_STREAM_TEMPERATURE_PROFILES', 'P1_CODE', 'PICKER_TYPES', 'R5_CODE', 'case_state',
           'dynamic_mesh_enabled', 'first_refusal', 'free_stream_offered', 'free_stream_offered_now',
           'free_stream_refusal', 'offered_boundary_types', 'offered_boundary_types_now',
           'positive_absolute_temperature', 'zero_polynomial']


# --------------------------------------------------------------------------- case generation
# Phase B (P-SET-1, P-SET-2).  API_CONTRACTS §12.1: the rules above are shared
# with case generation.  ``generation_refusals`` asks every one of them of the
# STORED case, the way the writers will read it, and CaseGenerator refuses
# with :class:`SetupRuleRefusal` before a single file is written
# (case_generator.py, end-of-file override of ``_gatherFiles``).

class SetupRuleRefusal(RuntimeError):
    """A setup rule refuses the stored case.  ``refusals`` holds one
    ``{'rule', 'code', 'subject', 'message'}`` per offence; ``str()`` is the
    user-visible text (one line per offence).  A RuntimeError, so every caller
    that already shows a generation failure shows this one too."""

    def __init__(self, refusals):
        self.refusals = tuple(refusals)
        super().__init__('\n'.join(r['message'] for r in self.refusals))


RULE_R5_ID = 'rule.positiveAbsoluteTemperature'
RULE_P1_ID = 'rule.zeroPolynomial'
RULE_DYNAMIC_MESH_ID = 'rule.dynamicMeshEnabled'
RULE_FREE_STREAM_ID = 'boundary.freeStream.offered'
# T writer (openfoam/boundary_conditions/t.py _constructBoundaryField): these
# types never read the stored temperature profile.
R5_PROFILE_IGNORED_TYPES = ('wall', 'thermoCoupledWall')
DENSITY_COEFFICIENT_LEAVES = (
    ('rPolynomial', '/density/rPolynomial/C', 'rPolynomial density coefficients C', 'infinite'),
    ('polynomial', '/density/polynomial', 'polynomial density coefficients', 'zero'),
)


def _refusal(rule, code, subject, message) -> dict:
    return {'rule': rule, 'code': code, 'subject': subject, 'message': f'{subject}: {message}'}


def _temperature_refusals(db) -> list:
    from foamflow.base.base import SpatialScalarList, TemporalScalarList
    from foamflow.coredb.boundary_db import BoundaryDB
    from foamflow.coredb.models_db import ModelsDB
    if not ModelsDB.isEnergyModelOn():
        return []
    out = []
    for rname in db.getRegions():
        try:
            if ModelsDB.isFilmRegion(rname, ModelsDB.getFilmParams()):
                continue            # the film region's T comes from its film BCs
        except Exception:           # noqa: BLE001 -- no film model in this case
            logging.getLogger(__name__).debug('film-region probe failed for %s', rname, exc_info=True)
        for bcid, bcname, bctype in db.getBoundaryConditions(rname):
            if bctype in R5_PROFILE_IGNORED_TYPES:
                continue
            t = BoundaryDB.getXPath(bcid) + '/temperature'
            if not db.exists(t + '/profile'):
                continue
            profile = db.getValue(t + '/profile')
            refusal = None
            if profile == 'spatialDistribution':
                p = t + '/spatialDistribution'
                rows = SpatialScalarList.fromElement(db.getElement(p)).data() if db.exists(p) else []
                refusal = positive_absolute_temperature('spatial', rows)
            elif profile == 'temporalDistribution':
                spec = db.getValue(t + '/temporalDistribution/specification')
                if spec == 'piecewiseLinear':
                    p = t + '/temporalDistribution/piecewiseLinear'
                    rows = TemporalScalarList.fromElement(db.getElement(p)).data() if db.exists(p) else []
                    refusal = positive_absolute_temperature('piecewiseLinear', rows)
                elif spec == 'polynomial':
                    p = t + '/temporalDistribution/polynomial'
                    refusal = positive_absolute_temperature('polynomial', db.getValue(p) if db.exists(p) else '')
            if refusal:
                out.append(_refusal(RULE_R5_ID, refusal['code'], f'Boundary "{bcname}"', refusal['message']))
    return out


def _region_materials(db) -> list:
    mids = []
    for rname in db.getRegions():
        xp = f'/regions/region[name="{rname}"]'
        for mid in [db.getValue(xp + '/material')] + db.getValue(xp + '/secondaryMaterials').split():
            if mid and mid not in mids:
                mids.append(mid)
    return mids


def _density_refusals(db) -> list:
    from foamflow.base.material.material import MaterialType
    from foamflow.coredb.material_db import MaterialDB
    out = []
    for mid in _region_materials(db):
        path = MaterialDB.getXPath(mid)
        if not db.exists(path + '/density/specification'):
            continue
        spec = db.getValue(path + '/density/specification')
        for name, leaf, what, result in DENSITY_COEFFICIENT_LEAVES:
            if spec != name:
                continue
            carriers = (list(MaterialDB.getSpecies(mid)) if MaterialDB.getType(mid) == MaterialType.MIXTURE
                        else [mid])
            for cmid in carriers:
                cpath = MaterialDB.getXPath(cmid) + leaf
                if zero_polynomial(db.getValue(cpath) if db.exists(cpath) else ''):
                    out.append(_refusal(RULE_P1_ID, P1_CODE, f'Material "{MaterialDB.getName(cmid)}"',
                                        f'every one of its {what} is zero, which makes the density '
                                        f'{result}. Enter them in the material dialog.'))
    return out


def _dynamic_mesh_refusals(db) -> list:
    from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
    regions = set(db.getRegions())
    out = []
    for motion in DynamicMeshService().getDynamicMesh().regionMotions:
        # A disabled region whose motion carries writer output is hidden by
        # DynamicMesh.motionForRegion, so its settings would be dropped silently.
        # An enabled region with nothing to write generates exactly what a
        # disabled one does (isMoving needs a mover), so only this side refuses.
        if motion.region in regions and not motion.enabled and dynamic_mesh_enabled(motion):
            out.append(_refusal(RULE_DYNAMIC_MESH_ID, 'enabled_mismatch',
                                f'Dynamic mesh region "{motion.region}"',
                                'its motion settings are stored but the region is disabled, so case '
                                'generation would drop them. Open the Dynamic Mesh page and save it.'))
    return out


def _free_stream_refusals(db) -> list:
    reason = free_stream_refusal()
    if not reason:
        return []
    return [_refusal(RULE_FREE_STREAM_ID, 'not_offered', f'Boundary "{bcname}"',
                     reason + ' Change its type in the Boundary Conditions page.')
            for rname in db.getRegions()
            for _bcid, bcname, bctype in db.getBoundaryConditions(rname) if bctype == 'freeStream']


def generation_refusals(db=None) -> list:
    """Every setup-rule refusal of the stored case, in a stable order
    (free stream, R5, P1, dynamic mesh); empty when generation may proceed."""
    if db is None:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
    return (_free_stream_refusals(db) + _temperature_refusals(db) + _density_refusals(db)
            + _dynamic_mesh_refusals(db))


def refuse_free_stream_type(new_type) -> None:
    """boundary.type.set rule: refuse Free Stream when the case
    does not offer it (the picker hides it; this is the non-GUI path)."""
    if getattr(new_type, 'value', new_type) != 'freeStream':
        return
    reason = free_stream_refusal()
    if reason:
        raise SetupRuleRefusal([_refusal(RULE_FREE_STREAM_ID, 'not_offered', 'Free Stream', reason)])


__all__ = __all__ + ['SetupRuleRefusal', 'generation_refusals', 'refuse_free_stream_type']


# RV-GEN-1 (GAP-V01-80): GAMG processor agglomeration at generation. The
# agglomerator is read from the GAMG solver or GAMG preconditioner dictionary
# (GAMGAgglomeration.C:251-256); procFaces requires nAgglomeratingCells
# (procFacesGAMGProcAgglomeration.C:226), so a stored procFaces without it
# would stop a parallel run. eager (mergeLevels, lookupOrDefault) and
# masterCoarsest read no required key.
RULE_GAMG_PROC_AGGLOMERATION_ID = 'numerics.gamgProcessorAgglomeration'


def _gamg_proc_agglomeration_groups(db):
    """(group, xpath) of every linear-solver group whose GAMG solver or GAMG
    preconditioner carries a processorAgglomerator (the writer's condition)."""
    from foamflow.coredb.numerical_db import NumericalDB
    root = f'{NumericalDB.NUMERICAL_CONDITIONS_XPATH}/linearSolvers'
    try:
        element = db.getElement(root)
    except LookupError:
        return []

    def leaf(xpath, name):
        try:
            return (db.getValue(f'{xpath}/{name}') or '').strip()
        except LookupError:
            return ''

    out = []
    for child in element:
        if not isinstance(child.tag, str):
            continue
        group = _local_name(child.tag)
        xpath = f'{root}/{group}'
        solver = leaf(xpath, 'solver')
        gamg = solver == 'GAMG' or (solver in ('PCG', 'PBiCG', 'PBiCGStab')
                                    and leaf(xpath, 'preconditioner') == 'GAMG')
        if gamg and leaf(xpath, 'processorAgglomerator'):
            out.append((group, xpath, leaf))
    return out


def _local_name(tag: str) -> str:
    return tag.rsplit('}', 1)[-1]


def _gamg_proc_agglomeration_refusals(db) -> list:
    out = []
    for group, xpath, leaf in _gamg_proc_agglomeration_groups(db):
        if leaf(xpath, 'processorAgglomerator') == 'procFaces' and not leaf(xpath, 'nAgglomeratingCells'):
            out.append(_refusal(RULE_GAMG_PROC_AGGLOMERATION_ID, 'procfaces_cells_missing',
                                f'Linear solver "{group}"',
                                'processorAgglomerator procFaces needs nAgglomeratingCells. '
                                'Enter it in the Linear Solvers dialog.'))
    return out


_generation_refusals_before_gamg = generation_refusals


def generation_refusals(db=None) -> list:
    if db is None:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
    return _generation_refusals_before_gamg(db) + _gamg_proc_agglomeration_refusals(db)


# RV-GEN-2 (GAP-V01-78): a manual processorAgglomeration is checked against the
# case's numberOfSubdomains at generation (it can change after the dialog
# closes): manualGAMGProcAgglomeration.C:119,133 index procAgglomMap(nProcs)
# with every processor id. A table that does not parse is refused, not dropped.
_gamg_proc_agglomeration_refusals_before_manual = _gamg_proc_agglomeration_refusals


def _gamg_proc_agglomeration_refusals(db) -> list:
    from foamflow.openfoam.system.fv_solution import (
        parse_processor_agglomeration, processor_agglomeration_range_error,
        processor_agglomeration_rows, subdomain_count)
    out = _gamg_proc_agglomeration_refusals_before_manual(db)
    for group, xpath, leaf in _gamg_proc_agglomeration_groups(db):
        if leaf(xpath, 'processorAgglomerator') != 'manual':
            continue
        try:
            table = parse_processor_agglomeration(
                processor_agglomeration_rows(leaf(xpath, 'processorAgglomeration')))
            error = '' if table else 'processorAgglomerator manual needs a processorAgglomeration table.'
            error = error or processor_agglomeration_range_error(table, subdomain_count())
        except ValueError as e:
            error = str(e)
        if error:
            out.append(_refusal(RULE_GAMG_PROC_AGGLOMERATION_ID, 'manual_table',
                                f'Linear solver "{group}"',
                                error + ' Correct it in the Linear Solvers dialog.'))
    return out


# RV-GEN-3 (GAP-V01-3): a stored film residualControl text that does not parse
# is refused at generation, not dropped (singleRegionConvergenceControl.C:41-60
# reads one value per field). Only where a film is solved: the row is offered
# and the entry written only there.
RULE_FILM_RESIDUAL_CONTROL_ID = 'numerics.filmResidualControl'


def _film_residual_control_refusals(db) -> list:
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.openfoam.system.writers.fv_solution_writers import (
        _solution_control_text, film_residual_control_error)
    try:
        if not ModelsDB.isFilmModelOn():
            return []
    except Exception:  # noqa: BLE001 -- no film model in this case
        return []
    error = film_residual_control_error(_solution_control_text(db, 'filmResidualControl'))
    if not error:
        return []
    return [_refusal(RULE_FILM_RESIDUAL_CONTROL_ID, 'malformed', 'Film Residual Control',
                     error + ' Correct it on the Numerical Conditions page.')]


_generation_refusals_before_film_residual = generation_refusals


def generation_refusals(db=None) -> list:
    if db is None:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
    return _generation_refusals_before_film_residual(db) + _film_residual_control_refusals(db)


# RV-BC-3: a stored Function1 of a host that reads non-standard units (base/function1.py
# NON_STANDARD_UNIT_HOSTS) must not hold a type that refuses unit conversion, at any depth
# (Function1UnitConversions.C:99-112, UniformTable1.C:44, NonUniformTable1.C:45). End-of-file
# override of generation_refusals so no cited line moves.
RULE_FUNCTION1_UNITS_ID = 'boundary.function1.unitConversion'


def _function1_unit_refusals(db) -> list:
    from foamflow.base.function1 import NON_STANDARD_UNIT_HOSTS, loadFunction1, unitConversionRefusal
    from foamflow.coredb.boundary_db import BoundaryDB
    out = []
    for rname in db.getRegions():
        for bcid, bcname, _bctype in db.getBoundaryConditions(rname):
            xp = BoundaryDB.getXPath(bcid)
            for path, label in NON_STANDARD_UNIT_HOSTS.items():
                f = loadFunction1(db, f'{xp}/{path}')
                why = unitConversionRefusal(f, label, False) if f is not None else None
                if why:
                    out.append(_refusal(RULE_FUNCTION1_UNITS_ID, 'no_unit_conversion',
                                        f'Boundary "{bcname}"', why))
    return out


_generation_refusals_before_function1_units = generation_refusals


def generation_refusals(db=None) -> list:  # noqa: F811 -- RV-BC-3 end-of-file override
    """Every setup-rule refusal of the stored case, then the Function1 unit refusals."""
    if db is None:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
    return _generation_refusals_before_function1_units(db) + _function1_unit_refusals(db)



# SH-033 (owner decision 9): a one-way thermal baffle pair is refused at
# generation, before any file is written. polymesh/boundary.py
# (_thermalBafflePartner, _generateThermalBaffleWall) writes a thermalBaffle1D
# wall as a mappedWall naming the coupled boundary it stores; when that partner
# is not a thermalBaffle1D wall naming this one back, only one side of the pair
# is written and the solver reads a map with no matching baffle. Membrane pairs
# are found in both directions by the writer and are not checked here. Whether
# the two patches coincide is not checked (left to the defect wave).
RULE_THERMAL_BAFFLE_PAIR_ID = 'boundary.thermalBaffle.pair'


def _one_way_baffle_refusals(db) -> list:
    from foamflow.coredb.boundary_db import BoundaryDB

    def baffle_partner(bcid):
        xp = BoundaryDB.getXPath(bcid)
        if not (db.exists(xp + '/wall/heatTransfer/type')
                and db.getValue(xp + '/wall/heatTransfer/type') == 'thermalBaffle1D'
                and db.exists(xp + '/coupledBoundary')):
            return None
        return int(db.getValue(xp + '/coupledBoundary') or 0) or None

    def label(bcid):
        region = BoundaryDB.getBoundaryRegion(bcid)
        name = BoundaryDB.getBoundaryName(bcid)
        return f'"{name}" (region {region})' if region else f'"{name}"'

    out = []
    for rname in db.getRegions():
        for bcid, _bcname, _bctype in db.getBoundaryConditions(rname):
            pair = baffle_partner(bcid)
            if pair is None:
                continue
            if not db.exists(BoundaryDB.getXPath(pair)):
                out.append(_refusal(
                    RULE_THERMAL_BAFFLE_PAIR_ID, 'one_way_pair', f'Thermal baffle {label(bcid)}',
                    f'{label(bcid)} is a thermal baffle (1D) paired with boundary {pair}, which does not '
                    'exist. Choose an existing wall as its partner, or turn the thermal baffle off.'))
                continue
            back = baffle_partner(pair)
            if back == int(bcid):
                continue
            out.append(_refusal(
                RULE_THERMAL_BAFFLE_PAIR_ID, 'one_way_pair', f'Thermal baffle {label(bcid)} / {label(pair)}',
                f'{label(bcid)} is a thermal baffle (1D) paired with {label(pair)}, but {label(pair)} is not '
                f'set as a thermal baffle paired with {label(bcid)}. Set the thermal baffle on both patches of '
                'the pair, or on neither.'))
    return out


_generation_refusals_before_baffle_pair = generation_refusals


def generation_refusals(db=None) -> list:  # noqa: F811 -- SH-033 end-of-file override
    """Every refusal above, then the one-way thermal baffle pairs."""
    if db is None:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
    return _generation_refusals_before_baffle_pair(db) + _one_way_baffle_refusals(db)


# LS-2 (owner answer 2026-11-19): a stored linear solver / preconditioner pair
# OpenFOAM 13 does not run for the group's matrix in this case is refused at
# generation, before any file is written; it is never converted (the writer
# emits it as stored). The pair rule is the Linear Solvers dialog's
# (commands/numerics/linear_solver_rules.stored_pair_refusals). End-of-file
# override so no cited line moves (FF-H712).
RULE_LINEAR_SOLVER_PAIR_ID = 'numerics.linearSolverPair'


def _linear_solver_pair_refusals(db) -> list:
    from foamflow.commands.numerics.linear_solver_rules import stored_pair_refusals
    return [_refusal(RULE_LINEAR_SOLVER_PAIR_ID, 'pair_not_run', f'Linear solver "{group}"',
                     text + ' Change it in Numerical Conditions > Linear Solvers.')
            for group, _key, text in stored_pair_refusals(db)]


_generation_refusals_before_linear_solver_pair = generation_refusals


def generation_refusals(db=None) -> list:  # noqa: F811 -- LS-2 end-of-file override
    """Every refusal above, then the stored linear solver pairs v13 does not run."""
    if db is None:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
    return _generation_refusals_before_linear_solver_pair(db) + _linear_solver_pair_refusals(db)


# T8-S2 (D5, D8, SP-006, SP-007, P-1): physics combinations OpenFOAM 13 does not
# run, refused at generation before any file is written. The Models pages already
# refuse the switches (commands/models/energy.py denials; commands/models_radiation/
# radiation.refusal; the multiphase save, T8-S2); this is the same verdict for a
# stored project, a DB/API state or an old project that reaches the writers.
# Each message states the reason and what makes the case accepted.
# End-of-file override so no cited line moves (FF-H712).
RULE_ENERGY_OFF_SPECIES_ID = 'models.energyOffWithSpecies'
RULE_ENERGY_OFF_MULTI_REGION_ID = 'models.energyOffMultiRegion'
RULE_RADIATION_MULTIPHASE_ID = 'models.radiationWithMultiphase'
RULE_OPAQUE_SOLID_FLUID_ID = 'models.opaqueSolidOnFluidRegion'

ENERGY_OFF_SPECIES_MESSAGE = (
    'species transport runs the multicomponentFluid module, which always solves the energy '
    'equation (OpenFOAM 13 multicomponentFluid/thermophysicalPredictor.C:83-84, fluid.C:56); '
    'v13 has no isothermal multicomponent module. Turn Energy on in Setup > Models, or turn '
    'species transport off.')
ENERGY_OFF_MULTI_REGION_MESSAGE = (
    'every fluid region of a multi-region case runs the fluid or multicomponentFluid module, '
    'which always solves the energy equation (OpenFOAM 13 fluid.C:56), and the regions are '
    'coupled through T. Turn Energy on in Setup > Models.')
RADIATION_MULTIPHASE_MESSAGE = (
    'OpenFOAM 13 builds the radiation fvModel from the region\'s single thermo registered as '
    '"physicalProperties" (radiation.C:64); the multiphase modules register one thermo per '
    'phase or none, so radiation cannot run and the case would run without it. Turn radiation '
    'off, or turn the multiphase model off.')
OPAQUE_SOLID_FLUID_MESSAGE = (
    'opaqueSolid is the radiation model of an opaque solid region: it adds no radiative source '
    '(OpenFOAM 13 opaqueSolid.C: Rp = 0, Ru = 0), so a fluid region would run without '
    'radiation. Choose P1, fvDOM or View Factor for a case with a fluid region (solid regions '
    'of a multi-region case are given opaqueSolid automatically); opaqueSolid is accepted '
    'when every region is a solid region.')


def _fluid_regions(db) -> list:
    from foamflow.coredb.coredb_reader import CoreDBReader
    out = []
    for rname in db.getRegions():
        try:
            if CoreDBReader().getRegionProperties(rname).isFluid():
                out.append(rname)
        except Exception:  # noqa: BLE001 - an unreadable region is judged by the writers
            continue
    return out


def physics_combination_refusals(db=None) -> list:
    """The T8-S2 physics-combination refusals of the stored case (empty: none)."""
    from foamflow.coredb.models_db import ModelsDB, RadiationModel
    from foamflow.coredb.region_db import RegionDB
    if db is None:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
    out = []
    try:
        energy_on = ModelsDB.isEnergyModelOn(db)
    except (LookupError, ValueError, TypeError):
        energy_on = True
    if not energy_on:
        try:
            species_on = ModelsDB.isSpeciesModelOn(db)
        except (LookupError, ValueError, TypeError):
            species_on = False
        if species_on:
            out.append(_refusal(RULE_ENERGY_OFF_SPECIES_ID, 'energy_off_with_species', 'Energy off',
                                ENERGY_OFF_SPECIES_MESSAGE))
        elif RegionDB.isMultiRegion():
            out.append(_refusal(RULE_ENERGY_OFF_MULTI_REGION_ID, 'energy_off_multi_region', 'Energy off',
                                ENERGY_OFF_MULTI_REGION_MESSAGE))
    try:
        radiation = ModelsDB.getRadiationModel(db)
    except (LookupError, ValueError, TypeError):
        radiation = RadiationModel.OFF
    if radiation != RadiationModel.OFF:
        try:
            multiphase = ModelsDB.anyMultiphaseRegion(db)
        except (LookupError, ValueError, TypeError):
            multiphase = False
        if multiphase:
            out.append(_refusal(RULE_RADIATION_MULTIPHASE_ID, 'radiation_with_multiphase',
                                'Radiation with a multiphase model', RADIATION_MULTIPHASE_MESSAGE))
        if radiation == RadiationModel.OPAQUE_SOLID and _fluid_regions(db):
            out.append(_refusal(RULE_OPAQUE_SOLID_FLUID_ID, 'opaque_solid_on_fluid', 'Radiation opaqueSolid',
                                OPAQUE_SOLID_FLUID_MESSAGE))
    return out


_generation_refusals_before_physics_combinations = generation_refusals


def generation_refusals(db=None) -> list:  # noqa: F811 -- T8-S2 end-of-file override
    """Every refusal above, then the physics combinations OpenFOAM 13 does not run."""
    if db is None:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
    return _generation_refusals_before_physics_combinations(db) + physics_combination_refusals(db)


# T8-S2 (sweep area 4, cluster A4-1): energy off on compressibleVoF, the same verdict
# models.energy.save gives (commands/models/energy.py denials 'compressible_vof').
# End-of-file override so no cited line moves (FF-H712).
RULE_ENERGY_OFF_COMPRESSIBLE_VOF_ID = 'models.energyOffCompressibleVoF'
_physics_combination_refusals_before_compressible_vof = physics_combination_refusals


def physics_combination_refusals(db=None) -> list:  # noqa: F811 -- T8-S2 end-of-file override
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.openfoam.v13 import solved_equations
    if db is None:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
    out = _physics_combination_refusals_before_compressible_vof(db)
    try:
        energy_on = ModelsDB.isEnergyModelOn(db)
    except (LookupError, ValueError, TypeError):
        energy_on = True
    refused = None if energy_on else solved_equations.energy_off_refusal()
    if refused:  # compressibleVoF and compressibleMultiphaseVoF (owner decision 2026-11-23)
        out.append(_refusal(RULE_ENERGY_OFF_COMPRESSIBLE_VOF_ID, 'energy_off_compressible_vof', 'Energy off',
                            refused[1]))
    return out


# T8-S6 (combination sweep area 4, A4-2, A4-3, A4-5): three boundary types are
# offered only where OpenFOAM 13 can write every field they set. One rule for
# the type picker, boundary.type.offered / boundary.type.set and case
# generation (end-of-file override so no cited line moves, FF-H712).
#  - ablInlet: v13 src/atmosphericModels/derivedFvPatchFields has
#    atmBoundaryLayerInletVelocity, -K and -Epsilon only, so the inlet cannot
#    supply nuTilda (Spalart-Allmaras) or omega (k-omega SST, transition SST).
#  - supersonicInflow: the condition states velocity, static pressure and
#    temperature only; a multiphase case also needs the phase fractions at
#    the inlet, which it has no input for, and no v13 multiphase tutorial uses
#    a supersonic inflow (tutorials/compressibleVoF, multiphaseEuler).
#  - thermoCoupledWall: coupledTemperatureFvPatchScalarField.H "to be used for
#    heat-transfer with another region in a CHT case"; a single-region case has
#    no other region to couple to (generation refused it late, A4-5).
ABL_TURBULENCE_REFUSAL = (
    'ablInlet is not offered with the {model} turbulence model: OpenFOAM 13 has atmospheric '
    'boundary-layer inlets for velocity, k and epsilon only (atmBoundaryLayerInletVelocity, -K, '
    '-Epsilon), so it cannot write the {field} inlet. Accepted with a k-epsilon, laminar or LES model.')
SUPERSONIC_INFLOW_MULTIPHASE_REFUSAL = (
    'supersonicInflow is not offered in a multiphase case: it states velocity, static pressure and '
    'temperature only, and a multiphase inlet also needs the phase fractions it carries (no OpenFOAM 13 '
    'multiphase case uses a supersonic inflow). Accepted when multiphase is off; use a velocity or '
    'pressure inlet, which state the phase fractions.')
THERMO_COUPLED_SINGLE_REGION_REFUSAL = (
    'thermoCoupledWall is not offered in a single-region case: OpenFOAM 13 coupledTemperature is for heat '
    'transfer with another region in a CHT case (coupledTemperatureFvPatchScalarField.H) and needs a '
    'partner patch in that region. Accepted when the case has more than one region.')
RULE_BOUNDARY_TYPE_OFFERED_ID = 'boundary.type.offered'


def abl_turbulence_block(rans_model) -> Optional[tuple]:
    """(model text, field) when the RAS model needs a turbulence field no v13 ABL inlet writes."""
    return {'spalartAllmaras': ('Spalart-Allmaras', 'nuTilda'),     # TurbulenceModel values
            'k-omega': ('k-omega SST', 'omega'),
            'transitionSST': ('transition SST', 'omega')}.get(getattr(rans_model, 'value', rans_model))


def _rans_model_now():
    try:
        from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB
        model = TurbulenceModelsDB.getRASModel()
        return model.value if model is not None else None
    except Exception:                                    # noqa: BLE001 - no case: no turbulence rule
        logging.getLogger(__name__).debug('turbulence model probe failed', exc_info=True)
        return None


def boundary_type_refusal_for(new_type, *, multiphase: bool, multi_region: bool, rans_model=None) -> str:
    """Why ``new_type`` is not offered in a case with these flags ('' when this rule offers it)."""
    if new_type == 'ablInlet':
        block = abl_turbulence_block(rans_model)
        if block:
            return ABL_TURBULENCE_REFUSAL.format(model=block[0], field=block[1])
    if new_type == 'supersonicInflow' and multiphase:
        return SUPERSONIC_INFLOW_MULTIPHASE_REFUSAL
    if new_type == 'thermoCoupledWall' and not multi_region:
        return THERMO_COUPLED_SINGLE_REGION_REFUSAL
    return ''


def boundary_type_refusal(new_type) -> str:
    """``boundary_type_refusal_for`` on the live case."""
    s = case_state()
    return boundary_type_refusal_for(new_type, multiphase=s['multiphase'], multi_region=s['multi_region'],
                                     rans_model=s.get('rans_model'))


_case_state_before_t8_s6 = case_state


def case_state() -> dict:  # noqa: F811 -- T8-S6 end-of-file override
    out = dict(_case_state_before_t8_s6())
    out['rans_model'] = _rans_model_now()
    return out


_offered_boundary_types_before_t8_s6 = offered_boundary_types


def offered_boundary_types(*, compressible: bool, energy: bool, multiphase: bool, multi_region: bool,
                           density_based: bool, rans_model=None) -> tuple:  # noqa: F811 -- T8-S6 override
    """BoundaryType values the picker offers, the T8-S6 rules applied (``rans_model`` None: no
    turbulence rule, the pure-flag form)."""
    offered = _offered_boundary_types_before_t8_s6(compressible=compressible, energy=energy, multiphase=multiphase,
                                                    multi_region=multi_region, density_based=density_based)
    return tuple(t for t in offered if not boundary_type_refusal_for(
        t, multiphase=multiphase, multi_region=multi_region, rans_model=rans_model))


def _boundary_type_refusals(db) -> list:
    """A stored boundary whose type the rule above does not offer (the model changed after the type
    was chosen, or a project written before the rule)."""
    s = case_state()
    out = []
    for rname in db.getRegions():
        for _bcid, bcname, bctype in db.getBoundaryConditions(rname):
            why = boundary_type_refusal_for(bctype, multiphase=s['multiphase'], multi_region=s['multi_region'],
                                            rans_model=s.get('rans_model'))
            if why:
                out.append(_refusal(RULE_BOUNDARY_TYPE_OFFERED_ID, 'not_applicable', f'Boundary "{bcname}"',
                                    why + ' Change the boundary type or the model.'))
    return out


_generation_refusals_before_boundary_type = generation_refusals


def generation_refusals(db=None) -> list:  # noqa: F811 -- T8-S6 end-of-file override
    """Every refusal above, then the stored boundary types the offer rule refuses."""
    if db is None:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
    return _generation_refusals_before_boundary_type(db) + _boundary_type_refusals(db)


__all__ = __all__ + ['boundary_type_refusal', 'boundary_type_refusal_for', 'abl_turbulence_block']


# ------------------------------------------------- T8-S6 RX1-013 (module tail)
RULE_PRESSURE_REFERENCE_ID = 'boundary.pressure_reference'
FLUX_FIXING_TYPES = ('velocityInlet', 'flowRateInlet', 'velocityOutlet', 'flowRateOutlet', 'ablInlet')
CLOSED_TYPES = ('wall', 'thermoCoupledWall', 'porousJump', 'fan', 'symmetry', 'interface', 'empty', 'cyclic',
                'nonConformalCyclic', 'nonConformalError', 'wedge')
NO_PRESSURE_REFERENCE_REFUSAL = (
    'every open boundary fixes its velocity or flow rate ({types}) and none fixes the pressure, so nothing '
    'absorbs a flow imbalance: OpenFOAM 13 then stops with "Continuity error cannot be removed by adjusting '
    'the outflow" unless the fixed inflow and outflow agree to 1e-8 '
    '(src/finiteVolume/cfdTools/general/adjustPhi/adjustPhi.C:109; called by incompressibleFluid always and by '
    'the compressible modules when steady). Accepted with one boundary that fixes the pressure (pressure inlet '
    'or outlet, intake or exhaust fan, free stream, open channel) or an outflow boundary.')
FLOW_RATE_OUTLET_BLANK_REFUSAL = (
    'the {what} of the flow-rate outlet is blank; OpenFOAM 13 flowRateOutletVelocity has no default for it. '
    'Accepted with a number entered in the dialog of the outlet (boundary.fields.set).')


def _pressure_reference_refusals(db) -> list:
    from types import SimpleNamespace
    from foamflow.openfoam.system.fv_constraints import FvConstraints
    if _mp_model(db) != 'off':
        return []
    steady = db.getValue('/general/timeTransient') == 'false'
    if db.getValue('/general/flowType') == 'compressible' and not steady:
        return []                          # transient compressible modules do not call adjustPhi
    out = []
    for rname in db.getRegions():
        types = {bctype for _bcid, _name, bctype in db.getBoundaryConditions(rname)}
        open_types = types.difference(CLOSED_TYPES)
        if not open_types or not open_types.issubset(FLUX_FIXING_TYPES):
            continue
        if FvConstraints._hasPressureReferenceBoundary(SimpleNamespace(_rname=rname)):
            continue
        subject = f'Region "{rname}"' if rname else 'Boundaries'
        out.append(_refusal(RULE_PRESSURE_REFERENCE_ID, 'not_applicable', subject,
                            NO_PRESSURE_REFERENCE_REFUSAL.format(types=', '.join(sorted(open_types)))))
    return out


def _flow_rate_outlet_refusals(db) -> list:
    from foamflow.coredb.boundary_db import BoundaryDB
    out = []
    for rname in db.getRegions():
        for bcid, bcname, bctype in db.getBoundaryConditions(rname):
            if bctype != 'flowRateOutlet':
                continue
            flow = BoundaryDB.getXPath(bcid) + '/flowRateOutlet/flowRate'
            spec = db.getValue(flow + '/specification') or 'massFlowRate'
            if not str(db.getValue(f'{flow}/{spec}') or '').strip():
                what = 'mass flow rate' if spec == 'massFlowRate' else 'volume flow rate'
                out.append(_refusal(RULE_PRESSURE_REFERENCE_ID, 'missing', f'Boundary "{bcname}"',
                                    FLOW_RATE_OUTLET_BLANK_REFUSAL.format(what=what)))
    return out


_generation_refusals_before_pressure_reference = generation_refusals


def generation_refusals(db=None) -> list:  # noqa: F811 -- T8-S6 RX1-013 end-of-file override
    """Every refusal above, then a blank flow-rate outlet and a domain with no pressure reference."""
    if db is None:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
    return (_generation_refusals_before_pressure_reference(db) + _flow_rate_outlet_refusals(db)
            + _pressure_reference_refusals(db))


__all__ = __all__ + ['NO_PRESSURE_REFERENCE_REFUSAL', 'FLOW_RATE_OUTLET_BLANK_REFUSAL']


# RX1-013, second half: an outflow boundary (zeroGradient / inletOutlet velocity) is v13's adjustable
# outflow (adjustPhi.C:56-88), but a steady run starting from zero velocity has nothing on it to adjust
# at the first iteration (rx1_species_bc-0004, 0027, 0042: "Adjustable mass outflow : 6.5e-42").
OUTFLOW_FROM_REST_REFUSAL = (
    'no boundary fixes the pressure and the only outflow is an outflow boundary ({names}), which starts '
    'with zero velocity: at the first steady iteration OpenFOAM 13 has no outflow to adjust and stops with '
    '"Continuity error cannot be removed by adjusting the outflow" (adjustPhi.C:56-109). Accepted with a '
    'boundary that fixes the pressure, a non-zero initial velocity, or Hybrid (potentialFoam) initialisation.')


def _outflow_treatment(db, bcid) -> str:
    from foamflow.coredb.boundary_db import BoundaryDB
    try:
        return db.getValue(BoundaryDB.getXPath(bcid) + '/outflow/velocityTreatment') or 'zeroGradient'
    except LookupError:                    # optional leaf: absent is the zeroGradient default
        return 'zeroGradient'


def _outflow_from_rest_refusals(db) -> list:
    from types import SimpleNamespace
    from foamflow.coredb.region_db import RegionDB
    from foamflow.openfoam.system.fv_constraints import FvConstraints
    if _mp_model(db) != 'off':
        return []
    if db.getValue('/general/timeTransient') != 'false':
        return []
    out = []
    for rname in db.getRegions():
        rows = db.getBoundaryConditions(rname)
        open_rows = [(b, n, t) for b, n, t in rows if t not in CLOSED_TYPES]
        outflows = [(b, n) for b, n, t in open_rows if t == 'outflow' and _outflow_treatment(db, b) != 'matchedFlowRate']
        others = {t for _b, _n, t in open_rows if t != 'outflow'}
        if not outflows or not others.issubset(FLUX_FIXING_TYPES):
            continue
        if FvConstraints._hasPressureReferenceBoundary(SimpleNamespace(_rname=rname)):
            continue
        base = RegionDB.getXPath(rname) + '/initialization'
        try:
            u = [float(db.getValue(f'{base}/initialValues/velocity/{a}') or 0) for a in 'xyz']
        except (LookupError, ValueError, TypeError):
            continue                       # a $parameter or an absent block: not judged here
        try:
            hybrid = db.getValue(base + '/potentialFlow/enabled') == 'true'
        except LookupError:
            hybrid = False
        if any(u) or hybrid:
            continue
        subject = f'Region "{rname}"' if rname else 'Boundaries'
        out.append(_refusal(RULE_PRESSURE_REFERENCE_ID, 'not_applicable', subject,
                            OUTFLOW_FROM_REST_REFUSAL.format(names=', '.join(n for _b, n in outflows))))
    return out


_generation_refusals_before_outflow_from_rest = generation_refusals


def generation_refusals(db=None) -> list:  # noqa: F811 -- T8-S6 RX1-013 end-of-file override
    if db is None:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
    return _generation_refusals_before_outflow_from_rest(db) + _outflow_from_rest_refusals(db)


__all__ = __all__ + ['OUTFLOW_FROM_REST_REFUSAL']


# ---------------------------------------- T8-S6 follow-up (module tail): pressure reference judged on v13
# What OpenFOAM 13 requires (ref_OpenFOAM-13):
#  - applications/modules/incompressibleFluid/correctPressure.C:58-62 calls adjustPhi(phi, U, p) whenever
#    p.needReference(), i.e. no p boundary fixes a value; a pressure reference (pRefCell / pRefPoint and
#    pRefValue, read by pressureReference) only sets the matrix level at :99-100 (setReference) and does
#    NOT remove that call.
#  - applications/modules/isothermalFluid/correctPressure.C:172-175 calls adjustPhi only for steady schemes.
#  - src/finiteVolume/cfdTools/general/adjustPhi/adjustPhi.C:56-88 sums inflow (massIn), outflow through
#    boundaries that fix the velocity (fixedMassOut; inletOutlet excluded) and outflow through every other
#    boundary (adjustableMassOut); :96-109 scales the adjustable outflow, and with none it is fatal only
#    when |fixedMassOut - massIn| / totalFlux > 1e-8. Rates that balance exactly are accepted.
# So the rule refuses only a proven imbalance (or a compressible mix that cannot balance), names the
# numbers, and says that the Numerical Conditions pressure reference does not satisfy the check.
PRESSURE_REFERENCE_NOTE = (
    ' The pressure reference of Numerical Conditions (reference cell or point and value) only sets the '
    'pressure level (incompressibleFluid/correctPressure.C:99-100) and does not remove this check.')
PRESSURE_REFERENCE_WAY_OUT = (
    ' Accepted when the fixed rates balance exactly, or with one boundary that fixes the pressure (pressure '
    'inlet or outlet, intake or exhaust fan, free stream, open channel) or an outflow boundary.')
NO_PRESSURE_REFERENCE_REFUSAL = (  # noqa: F811 -- T8-S6 follow-up: the judged form
    'every open boundary fixes its velocity or flow rate ({types}) and none fixes the pressure, and the fixed '
    'rates do not balance: inflow {inflow:.6g} {unit}, outflow {outflow:.6g} {unit}. OpenFOAM 13 then stops '
    'with "Continuity error cannot be removed by adjusting the outflow" (adjustPhi.C:96-109, called by '
    'incompressibleFluid/correctPressure.C:58-62 whenever no boundary fixes p, and by the compressible '
    'modules when steady, isothermalFluid/correctPressure.C:172-175).'
    + PRESSURE_REFERENCE_NOTE + PRESSURE_REFERENCE_WAY_OUT)
COMPRESSIBLE_UNBALANCED_REFUSAL = (
    'every open boundary fixes its velocity or flow rate ({types}) and none fixes the pressure; in a steady '
    'compressible case OpenFOAM 13 balances the mass flux, and {names} fix a velocity or volume rate whose '
    'mass flux follows the solved density, so the fixed inflow and outflow cannot agree to 1e-8 and the run '
    'stops with "Continuity error cannot be removed by adjusting the outflow" (adjustPhi.C:96-109, '
    'isothermalFluid/correctPressure.C:172-175).' + PRESSURE_REFERENCE_NOTE
    + ' Accepted with every open boundary given as a mass flow rate and the rates balancing exactly, or with '
      'one boundary that fixes the pressure (pressure inlet or outlet, intake or exhaust fan, free stream, '
      'open channel) or an outflow boundary.')
FLOW_RATE_INLET_BLANK_REFUSAL = (
    'the {what} of the flow-rate inlet is blank; OpenFOAM 13 flowRateInletVelocity has no default for it. '
    'Accepted with a number entered in the dialog of the inlet (boundary.fields.set).')
# T9-P: {reason} is the v13 support table's (kind model, species:species:on, with its v13 citation)
SPECIES_ON_INCOMPRESSIBLE_VOF_REFUSAL = (
    'species are on and the solver is {module}, which has no species: {reason} Accepted with the species '
    'workflow off, or with the settings that select {module} changed (with multiphase off a single-phase '
    'species case runs multicomponentFluid).')
RULE_SPECIES_MODULE_ID = 'models.species.module'


class _NotJudged(Exception):
    """A fixed flux this rule cannot evaluate (a profile, a ramp, a $parameter, no mesh)."""


def _num(db, xpath) -> float:
    try:
        return float(db.getValue(xpath))
    except (LookupError, ValueError, TypeError) as ex:
        raise _NotJudged(xpath) from ex


def _text_or(db, xpath, default=''):
    try:
        return db.getValue(xpath) or default
    except LookupError:
        return default


def _area_vectors(rname, bcname):
    from foamflow.base.selection.derived_op import caseRoot
    from foamflow.openfoam.polymesh import patch_geometry
    root = caseRoot()
    if root is None:
        raise _NotJudged('no case')
    try:
        return patch_geometry.patchAreaVectors(root, rname, bcname)
    except (patch_geometry.PatchGeometryError, OSError, ValueError) as ex:
        raise _NotJudged(str(ex)) from ex


def _fixed_flux(db, rname, bcid, bcname, bctype):
    """(signed outward flux, kind) of a boundary that fixes it; kind 'mass' or 'volume'."""
    from foamflow.coredb.boundary_db import BoundaryDB
    x = BoundaryDB.getXPath(bcid)
    if bctype in ('flowRateInlet', 'flowRateOutlet'):
        flow = f'{x}/{bctype}/flowRate'
        if str(_text_or(db, flow + '/rampDuration')).strip():
            raise _NotJudged('ramp')
        spec = _text_or(db, flow + '/specification', 'massFlowRate')
        sign = -1.0 if bctype == 'flowRateInlet' else 1.0
        if spec == 'meanVelocity':
            import numpy as np
            area = float(np.linalg.norm(_area_vectors(rname, bcname), axis=1).sum())
            return sign * _num(db, flow + '/meanVelocity') * area, 'volume'
        return sign * _num(db, f'{flow}/{spec}'), 'mass' if spec == 'massFlowRate' else 'volume'
    if bctype == 'velocityOutlet':
        u = [_num(db, f'{x}/velocityOutlet/velocity/{a}') for a in 'xyz']
        return float((_area_vectors(rname, bcname) @ u).sum()), 'volume'
    if bctype == 'velocityInlet':
        v = x + '/velocityInlet/velocity'
        if _text_or(db, v + '/specification') == 'magnitudeNormal':
            if _text_or(db, v + '/magnitudeNormal/profile') != 'constant':
                raise _NotJudged('profile')
            import numpy as np
            area = float(np.linalg.norm(_area_vectors(rname, bcname), axis=1).sum())
            return -_num(db, v + '/magnitudeNormal/constant') * area, 'volume'
        if _text_or(db, v + '/coordinateSystem') != 'cartesian' or _text_or(db, v + '/component/profile') != 'constant':
            raise _NotJudged('profile')
        u = [_num(db, f'{v}/component/constant/{a}') for a in 'xyz']
        return float((_area_vectors(rname, bcname) @ u).sum()), 'volume'
    raise _NotJudged(bctype)                   # ablInlet: a log-law profile


def _pressure_reference_refusals(db) -> list:  # noqa: F811 -- T8-S6 follow-up: judged on adjustPhi.C
    from types import SimpleNamespace
    from foamflow.coredb.boundary_db import BoundaryDB
    from foamflow.openfoam.system.fv_constraints import FvConstraints
    if _mp_model(db) != 'off':
        return []
    steady = db.getValue('/general/timeTransient') == 'false'
    compressible = db.getValue('/general/flowType') == 'compressible'
    if compressible and not steady:
        return []                          # transient compressible modules do not call adjustPhi
    out = []
    for rname in db.getRegions():
        rows = db.getBoundaryConditions(rname)
        open_rows = [(b, n, t) for b, n, t in rows if t not in CLOSED_TYPES]
        open_types = {t for _b, _n, t in open_rows}
        if not open_types or not open_types.issubset(FLUX_FIXING_TYPES):
            continue
        if FvConstraints._hasPressureReferenceBoundary(SimpleNamespace(_rname=rname)):
            continue
        subject = f'Region "{rname}"' if rname else 'Boundaries'
        types = ', '.join(sorted(open_types))
        if compressible:
            volumetric = [n for b, n, t in open_rows
                          if t in ('velocityInlet', 'velocityOutlet')
                          or (t in ('flowRateInlet', 'flowRateOutlet')
                              and _text_or(db, f'{BoundaryDB.getXPath(b)}/{t}/flowRate/specification', 'massFlowRate') != 'massFlowRate')]
            if volumetric:
                out.append(_refusal(RULE_PRESSURE_REFERENCE_ID, 'not_applicable', subject,
                                    COMPRESSIBLE_UNBALANCED_REFUSAL.format(types=types, names=', '.join(volumetric))))
                continue
        try:
            fluxes = [_fixed_flux(db, rname, b, n, t) for b, n, t in open_rows]
        except _NotJudged:
            continue                       # not provable here: v13 decides at run time
        kinds = {k for _f, k in fluxes}
        if len(kinds) != 1 or (not compressible and kinds == {'mass'}):
            continue                       # mass against volume (density per boundary): not judged
        inflow = -sum(f for f, _k in fluxes if f < 0)
        outflow = sum(f for f, _k in fluxes if f > 0)
        total = inflow + outflow
        if total <= 0 or abs(outflow - inflow) / total <= 1e-8:
            continue                       # adjustPhi.C:96-109 accepts an exact balance
        unit = 'kg/s' if kinds == {'mass'} else 'm3/s'
        out.append(_refusal(RULE_PRESSURE_REFERENCE_ID, 'not_applicable', subject,
                            NO_PRESSURE_REFERENCE_REFUSAL.format(types=types, inflow=inflow, outflow=outflow,
                                                                 unit=unit)))
    return out


def _flow_rate_inlet_refusals(db) -> list:
    from foamflow.coredb.boundary_db import BoundaryDB
    out = []
    for rname in db.getRegions():
        for bcid, bcname, bctype in db.getBoundaryConditions(rname):
            if bctype != 'flowRateInlet':
                continue
            flow = BoundaryDB.getXPath(bcid) + '/flowRateInlet/flowRate'
            spec = _text_or(db, flow + '/specification', 'massFlowRate')
            if spec not in ('massFlowRate', 'volumeFlowRate'):
                continue
            if not str(_text_or(db, f'{flow}/{spec}')).strip():
                what = 'mass flow rate' if spec == 'massFlowRate' else 'volume flow rate'
                out.append(_refusal(RULE_PRESSURE_REFERENCE_ID, 'missing', f'Boundary "{bcname}"',
                                    FLOW_RATE_INLET_BLANK_REFUSAL.format(what=what)))
    return out


def _species_module_refusals(db) -> list:
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.commands.models.species_combustion import _module_now
    from foamflow.commands.models.v13_species_support import species_reason
    try:
        on = ModelsDB.isSpeciesModelOn(db)
    except LookupError:
        return []
    module = _module_now() if on else ''
    why = species_reason(module)
    if not why:
        return []
    return [_refusal(RULE_SPECIES_MODULE_ID, 'not_applicable', 'Species & Combustion',
                     SPECIES_ON_INCOMPRESSIBLE_VOF_REFUSAL.format(module=module, reason=why))]


_generation_refusals_before_t8_s6_follow_up = generation_refusals


def generation_refusals(db=None) -> list:  # noqa: F811 -- T8-S6 follow-up end-of-file override
    """Every refusal above, then a blank flow-rate inlet and species on an incompressible VoF module."""
    if db is None:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
    return (_generation_refusals_before_t8_s6_follow_up(db) + _flow_rate_inlet_refusals(db)
            + _species_module_refusals(db))


__all__ = __all__ + ['FLOW_RATE_INLET_BLANK_REFUSAL', 'COMPRESSIBLE_UNBALANCED_REFUSAL',
                     'SPECIES_ON_INCOMPRESSIBLE_VOF_REFUSAL']


# S11 (T8 combination sweep, area4 case 0010): supersonicFreestream on a fluid
# whose written equation of state has psi = 0. OpenFOAM 13 takes the gas
# constant of the free stream as R = 1/(psi*T) on the patch
# (supersonicFreestreamFvPatchVectorField.C:136-138) and divides by it, so a
# zero psi stops the first momentum predictor in sigFpe. v13 psi = 0:
# rhoConst (rhoConstI.H:116), incompressiblePerfectGas
# (incompressiblePerfectGasI.H:152), Boussinesq (BoussinesqI.H:143),
# icoPolynomial (icoPolynomialI.H:151), icoTabulated (icoTabulatedI.H:151).
# The equation of state is the one the physicalProperties writer emits for the
# region (with energy off a compressible fluid is written rhoConst,
# physical_properties.py:61). Refused at boundary.type.set and at generation.
# End-of-file addition so no cited line moves (FF-H712).
RULE_SUPERSONIC_FREESTREAM_ID = 'boundary.supersonicFreestream.psi'
PSI_ZERO_EQUATIONS_OF_STATE = {
    'rhoConst': 'rhoConstI.H:116',
    'incompressiblePerfectGas': 'incompressiblePerfectGasI.H:152',
    'Boussinesq': 'BoussinesqI.H:143',
    'icoPolynomial': 'icoPolynomialI.H:151',
    'icoTabulated': 'icoTabulatedI.H:151',
}
_SSF_PSI_CITE = ('src/finiteVolume/fields/fvPatchFields/derived/supersonicFreestream/'
                 'supersonicFreestreamFvPatchVectorField.C:136-138')


def written_equation_of_state(rname: str):
    """The equationOfState the physicalProperties writer emits for the fluid
    region (the v13 adapters' PhysicalProperties, energy on or off), or None
    when it cannot be told (multiphase, incompressible, the writer fails)."""
    from foamflow.coredb.general_db import GeneralDB
    from foamflow.coredb.models_db import ModelsDB
    if not GeneralDB.isCompressible() or ModelsDB.anyMultiphaseRegion():
        return None
    try:
        from foamflow.openfoam.constant.physical_properties import PhysicalProperties
        data = PhysicalProperties(rname, energy_on=bool(ModelsDB.isEnergyModelOn())).build()._data
        return (data or {}).get('thermoType', {}).get('equationOfState')
    except Exception:            # noqa: BLE001 -- the writer refuses on its own at generation
        logging.getLogger(__name__).debug('equation-of-state probe failed for %r', rname, exc_info=True)
        return None


def supersonic_freestream_psi_refusal(rname: str) -> str:
    """Why Supersonic Freestream cannot run on region *rname* now ('' when it can)."""
    from foamflow.coredb.models_db import ModelsDB
    eos = written_equation_of_state(rname)
    if eos not in PSI_ZERO_EQUATIONS_OF_STATE:
        return ''
    why = (f'Supersonic Freestream needs a compressible equation of state: OpenFOAM 13 takes the free-stream '
           f'gas constant as 1/(psi*T) ({_SSF_PSI_CITE}), and the fluid is written with {eos}, whose psi is 0 '
           f'({PSI_ZERO_EQUATIONS_OF_STATE[eos]}), so the solver stops on a division by zero.')
    if not ModelsDB.isEnergyModelOn():
        return why + (' With the energy model off only a Perfect Gas density keeps its law (T8-S2 D6), any other is '
                      'written rhoConst; give the material a Perfect Gas density, or turn the energy model on and give '
                      'it a gas density (Perfect Gas, Perfect Fluid or Peng-Robinson), to use this type.')
    return why + (' Give the material a gas density (Perfect Gas, Perfect Fluid or Peng-Robinson) to use '
                  'this type.')


def _supersonic_freestream_refusals(db) -> list:
    out = []
    for rname in db.getRegions():
        bcs = [bcname for _bcid, bcname, bctype in db.getBoundaryConditions(rname)
               if bctype == 'supersonicFreestream']
        if not bcs:
            continue
        reason = supersonic_freestream_psi_refusal(rname)
        if reason:
            out.extend(_refusal(RULE_SUPERSONIC_FREESTREAM_ID, 'psi_zero', f'Boundary "{bcname}"',
                                reason + ' Or change its type in the Boundary Conditions page.')
                       for bcname in bcs)
    return out


# refuse_supersonic_freestream_type was removed here (owner yes 2026-12-08, v13 audit item 31): it had no caller.
# The rule itself stays: OpenFOAM 13 supersonicFreestream takes the gas constant as 1/(psi*T)
# (supersonicFreestreamFvPatchVectorField.C:133-138), so a psi = 0 fluid cannot run it. It is applied at the type
# change (commands/boundary/type_ops.py, supersonic_freestream_psi_refusal) and at Generate
# (_supersonic_freestream_refusals in generation_refusals below). These comment lines keep the cited lines in place.
#
#
#


_generation_refusals_before_supersonic_freestream = generation_refusals


def generation_refusals(db=None) -> list:  # noqa: F811 -- S11 end-of-file override
    """Every refusal above, then Supersonic Freestream boundaries on a psi = 0 fluid."""
    if db is None:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
    return _generation_refusals_before_supersonic_freestream(db) + _supersonic_freestream_refusals(db)


__all__ = __all__ + ['PSI_ZERO_EQUATIONS_OF_STATE',
                     'supersonic_freestream_psi_refusal', 'written_equation_of_state']


# S11 (T8 combination sweep, area5 case 0029): the refiner topoChanger on a 2D
# mesh. OpenFOAM 13's refiner splits each selected cell into eight (hexRef8;
# an 800-cell one-cell-thick mesh refined whole becomes 6400 cells) and then
# writes the interpolated face velocity into every boundary master face
# (refiner_fvMeshTopoChanger.C:632-653), including the faces of an empty patch,
# whose patch field has size 0: the solver stops in sigSegv at the first
# refinement (any solver with a face velocity Uf; the same case with the empty
# patches made symmetry runs). Refused at generation, before any file is
# written (the mesh may be loaded after the topology is saved).
# End-of-file addition so no cited line moves (FF-H712).
RULE_REFINER_2D_ID = 'dynamicMesh.refiner.emptyPatches'
_REFINER_UFS_CITE = 'src/fvMeshTopoChangers/refiner/refiner_fvMeshTopoChanger.C:632-653'


def empty_patches(db, rname: str) -> list:
    """Names of the region's boundaries that are empty (a 2D mesh's front and back)."""
    from foamflow.coredb.boundary_db import BoundaryDB
    out = []
    for bcid, bcname, bctype in db.getBoundaryConditions(rname):
        geo = ''
        try:
            geo = db.getValue(BoundaryDB.getXPath(bcid) + '/geometricalType') or ''
        except LookupError:
            pass
        if bctype == 'empty' or geo == 'empty':
            out.append(bcname)
    return out


def refiner_empty_patch_refusal(rname: str, db=None) -> str:
    """Why the refiner cannot be used on region *rname* ('' when it can)."""
    try:
        if db is None:
            from foamflow.coredb import coredb
            if not coredb.loaded():
                return ''
            db = coredb.CoreDB()
        names = empty_patches(db, rname)
    except Exception:            # noqa: BLE001 -- no region / no boundaries: nothing to judge
        logging.getLogger(__name__).debug('empty-patch probe failed for %r', rname, exc_info=True)
        return ''
    if not names:
        return ''
    shown = ', '.join(names[:4]) + (' ...' if len(names) > 4 else '')
    where = f'region "{rname}"' if rname else 'the mesh'
    return (f'The refiner cannot run on a 2D mesh: {where} has empty patches ({shown}). OpenFOAM 13 splits '
            f'each selected cell into eight and then writes the face velocity into the empty patches, whose '
            f'patch fields hold no faces ({_REFINER_UFS_CITE}), so the solver stops with a segmentation fault '
            f'at the first refinement. Use a 3D mesh (no empty patches) to use the refiner.')


def _uses_refiner(motion) -> bool:
    from foamflow.base.dynamic_mesh.topo_changer import TopoChangerType
    topo = getattr(motion, 'topoChanger', None)
    if topo is not None and getattr(topo, 'changerType', None) == TopoChangerType.REFINER:
        return True
    adv = getattr(motion, 'advancedOptions', None)
    return bool(adv is not None and adv.topoChangerEnabled and adv.topoChangerType == 'refiner')


def _refiner_empty_patch_refusals(db) -> list:
    try:
        from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
        dm = DynamicMeshService().getDynamicMesh()
    except Exception:            # noqa: BLE001 -- no dynamic-mesh model stored
        logging.getLogger(__name__).debug('dynamic-mesh model unreadable', exc_info=True)
        return []
    out = []
    for rname in db.getRegions():
        if not _uses_refiner(dm.motionForRegion(rname)):
            continue
        reason = refiner_empty_patch_refusal(rname, db)
        if reason:
            out.append(_refusal(RULE_REFINER_2D_ID, 'empty_patches', 'Dynamic mesh refiner',
                                reason + ' Or choose another topology changer on the Dynamic Mesh page.'))
    return out


_generation_refusals_before_refiner_2d = generation_refusals


def generation_refusals(db=None) -> list:  # noqa: F811 -- S11 end-of-file override
    """Every refusal above, then a refiner on a region with empty patches."""
    if db is None:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
    return _generation_refusals_before_refiner_2d(db) + _refiner_empty_patch_refusals(db)


__all__ = __all__ + ['empty_patches', 'refiner_empty_patch_refusal']


# ------------------------------------------------- T9-W2 (v13 support table, kind boundary_type; module tail)
# A stored boundary whose (type, solver module) pair the OpenFOAM v13 support table refuses: the save
# rule U-V13-BOUNDARY-TYPE refuses the save that introduces it (commands/boundary/v13_type_support.py);
# generation refuses a stored one with the same text (backstop).
RULE_V13_BOUNDARY_TYPE_ID = 'boundary.type.v13_support'


def _v13_boundary_type_refusals(db) -> list:
    from foamflow.commands.boundary import v13_type_support
    return [_refusal(RULE_V13_BOUNDARY_TYPE_ID, 'not_applicable', 'Boundary type', m)
            for m in v13_type_support.stored_refusals(db)]


_generation_refusals_before_v13_boundary_type = generation_refusals


def generation_refusals(db=None) -> list:  # noqa: F811 -- T9-W2 end-of-file override
    """Every refusal above, then the stored boundary types the v13 support table refuses."""
    if db is None:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
    return _generation_refusals_before_v13_boundary_type(db) + _v13_boundary_type_refusals(db)


# ------------------------------------------------- T9-W2 (v13 support table, kind scheme; module tail)
# A stored scheme (the ddt default v13 reads, a scheme box value, a Scheme Overrides row) that the
# OpenFOAM v13 support table refuses in the case's solver module: the save rule U-V13-SCHEME refuses
# the save that introduces it (commands/numerics/v13_scheme_support.py); generation refuses it here.
RULE_V13_SCHEME_ID = 'numerics.scheme.v13_support'


def _v13_scheme_refusals(db) -> list:
    from foamflow.commands.numerics import v13_scheme_support
    return [_refusal(RULE_V13_SCHEME_ID, 'not_applicable', 'Numerical schemes', m)
            for m in v13_scheme_support.stored_refusals(db)]


_generation_refusals_before_v13_scheme = generation_refusals


def generation_refusals(db=None) -> list:  # noqa: F811 -- T9-W2 end-of-file override
    """Every refusal above, then the stored schemes the v13 support table refuses."""
    if db is None:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
    return _generation_refusals_before_v13_scheme(db) + _v13_scheme_refusals(db)


# ------------------------------- T8-M2P C-H (FF-0618 follow-on; module tail): adjustPhi in every time scheme
# What OpenFOAM 13 does (ref_OpenFOAM-13 tag 20260212, applications/modules):
#  - incompressibleFluid/correctPressure.C:57-62 calls adjustPhi(phiHbyA, U, p) whenever p.needReference();
#  - incompressibleVoF::pressureCorrector (incompressibleVoF.C:153-156) runs
#    twoPhaseSolver/pressureCorrector.C, which calls adjustPhi(phiHbyA, U, p_rgh) whenever
#    p_rgh.needReference() (:67-70); incompressibleMultiphaseVoF/pressureCorrector.C:64-67 does the same and
#    incompressibleDenseParticleFluid/correctPressure.C:68-72 on p;
#  - none of these asks for a steady scheme; compressibleVoF and compressibleMultiphaseVoF never call adjustPhi
#    (their pressureCorrector.C), isothermalFluid only when steady (correctPressure.C:172-175).
# adjustPhi.C:96-109 is fatal when the adjustable outflow is zero and the fixed fluxes do not balance. An
# outflow boundary of a run from rest carries zero flux at the first pressure correction in any time scheme
# (area4_bc_type_x_physics-0019: VoF, transient, flow-rate inlet, outflow, U = 0: "Continuity error cannot be
# removed by adjusting the outflow"). So for these modules both RX1-013 checks run in every time scheme and
# with multiphase on; the earlier rules stay as they were for every other module.
ADJUST_PHI_EVERY_CORRECTION = {
    'incompressibleFluid': ('p', 'incompressibleFluid/correctPressure.C:57-62'),
    'incompressibleDenseParticleFluid': ('p', 'incompressibleDenseParticleFluid/correctPressure.C:68-72'),
    'incompressibleVoF': ('p_rgh', 'twoPhaseSolver/pressureCorrector.C:67-70'),
    'incompressibleMultiphaseVoF': ('p_rgh', 'incompressibleMultiphaseVoF/pressureCorrector.C:64-67'),
}
_OUTFLOW_STEADY_WORDS = 'at the first steady iteration OpenFOAM 13 has no outflow to adjust'
assert _OUTFLOW_STEADY_WORDS in OUTFLOW_FROM_REST_REFUSAL


class _JudgedAs:
    """The store with some leaves read as given, so an earlier rule judges a case the way v13 runs it."""

    def __init__(self, db, leaves: dict):
        self._db, self._leaves = db, leaves

    def getValue(self, xpath):
        return self._leaves[xpath] if xpath in self._leaves else self._db.getValue(xpath)

    def __getattr__(self, name):
        return getattr(self._db, name)


def _adjust_phi_module() -> str:
    from foamflow.commands.models.species_combustion import _module_now
    module = _module_now()
    return module if module in ADJUST_PHI_EVERY_CORRECTION else ''


_pressure_reference_refusals_before_m2p = _pressure_reference_refusals
_outflow_from_rest_refusals_before_m2p = _outflow_from_rest_refusals


def _pressure_reference_refusals(db) -> list:  # noqa: F811 -- T8-M2P C-H: the incompressible VoF modules too
    module = _adjust_phi_module()
    if module not in ('incompressibleVoF', 'incompressibleMultiphaseVoF'):
        return _pressure_reference_refusals_before_m2p(db)
    field, cite = ADJUST_PHI_EVERY_CORRECTION[module]
    judged = _JudgedAs(db, {_MP_KEY: 'off', '/general/flowType': 'incompressible'})
    note = f' {module} makes the same call on {field} at every pressure correction, transient included ({cite}).'
    return [{**r, 'message': r['message'] + note} for r in _pressure_reference_refusals_before_m2p(judged)]


def _outflow_from_rest_refusals(db) -> list:  # noqa: F811 -- T8-M2P C-H: every time scheme where v13 adjusts
    module = _adjust_phi_module()
    steady = db.getValue('/general/timeTransient') == 'false'
    single = _mp_model(db) == 'off'
    if not module or (steady and single):
        return _outflow_from_rest_refusals_before_m2p(db)
    field, cite = ADJUST_PHI_EVERY_CORRECTION[module]
    judged = _JudgedAs(db, {'/general/timeTransient': 'false', _MP_KEY: 'off'})
    words = (f'at the first pressure correction OpenFOAM 13 {module} has no outflow to adjust '
             f'(it calls adjustPhi on {field} whenever no boundary fixes {field}, in every time scheme, {cite})')
    return [{**r, 'message': r['message'].replace(_OUTFLOW_STEADY_WORDS, words)}
            for r in _outflow_from_rest_refusals_before_m2p(judged)]


__all__ = __all__ + ['ADJUST_PHI_EVERY_CORRECTION']


# ------------------------------------ T8-M2P C-I (module tail): no invented free-stream speed or pressure
# A free-stream boundary was written `freestreamVelocity; freestreamValue uniform (1 0 0)` and
# `freestreamPressure; freestreamValue uniform 0` from template values nobody entered (area4-0055,
# rx1_species_bc-0020). v13 reads both with no default: freestreamVelocityFvPatchVectorField.C:40-41 and
# freestreamPressureFvPatchScalarField.C:47-48. A new free stream now holds blanks, the freeStream table of
# boundary.fields refuses a blank (free_stream.state_values), and Generate refuses a boundary whose type was
# set to freeStream but whose values were never entered.
RULE_FREE_STREAM_VALUE_ID = 'boundary.free_stream_value'
FREE_STREAM_BLANK_REFUSAL = (
    'the {what} of the free stream is blank; OpenFOAM 13 {bc} reads freestreamValue with no default ({cite}). '
    'Accepted with a number entered in the dialog of the boundary (boundary.fields.set, table freeStream).')
_FREE_STREAM_LEAVES = (
    ('speed', 'speed', 'freestreamVelocity', 'freestreamVelocityFvPatchVectorField.C:40-41'),
    ('pressure', 'pressure', 'freestreamPressure', 'freestreamPressureFvPatchScalarField.C:47-48'),
)


def _free_stream_blank_refusals(db) -> list:
    from foamflow.coredb.boundary_db import BoundaryDB
    out = []
    for rname in db.getRegions():
        for bcid, bcname, bctype in db.getBoundaryConditions(rname):
            if bctype != 'freeStream':
                continue
            fs = BoundaryDB.getXPath(bcid) + '/freeStream'
            for leaf, what, bc, cite in _FREE_STREAM_LEAVES:
                if not str(_text_or(db, f'{fs}/{leaf}')).strip():
                    out.append(_refusal(RULE_FREE_STREAM_VALUE_ID, 'missing', f'Boundary "{bcname}"',
                                        FREE_STREAM_BLANK_REFUSAL.format(what=what, bc=bc, cite=cite)))
    return out


_generation_refusals_before_free_stream_value = generation_refusals


def generation_refusals(db=None) -> list:  # noqa: F811 -- T8-M2P C-I end-of-file override
    """Every refusal above, then a free stream whose speed or pressure was never entered."""
    if db is None:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
    return _generation_refusals_before_free_stream_value(db) + _free_stream_blank_refusals(db)


__all__ = __all__ + ['FREE_STREAM_BLANK_REFUSAL']


# ------------------------ T8-M3 F-2 (module tail): steady compressible, free-stream inflow, nothing fixes p
# What OpenFOAM 13 does (ref_OpenFOAM-13 tag 20260212):
#  - a subsonic freestreamPressure sets valueFraction = 0.5 + 0.5*(U.n)/|U| (freestreamPressureFvPatchScalarField.C:
#    134-136): 0 on a face where the flow enters, so on a free-stream inflow p is zeroGradient;
#  - it is a mixed condition, and mixedFvPatchField::fixesValue() returns true (mixedFvPatchField.H:161-164),
#    so GeometricField::needReference() is false (GeometricField.C:1544-1563);
#  - adjustPhi does nothing when p needs no reference (adjustPhi.C:41), so isothermalFluid (fluid,
#    multicomponentFluid) gets adjustMass false at correctPressure.C:174 and skips the steady mass correction
#    of the pressure level at :238-241.
# A steady compressible region whose open boundaries are free-stream inflows plus boundaries that fix only the
# velocity or flow rate, or an outflow (zeroGradient p), therefore has no pressure level at all, and with a
# density that follows p (psi > 0) the run diverges (rx1_species_bc-0020: freeStream inlet, outflow outlet,
# steady: continuity error 1e43 at step 15). A transient run is not refused (psi*ddt(p) holds the level), nor an
# equation of state with psi = 0, nor a free stream that the flow leaves through (it fixes p there).
RULE_FREE_STREAM_P_LEVEL_ID = 'boundary.free_stream_pressure_level'
FREE_STREAM_NO_P_LEVEL_REFUSAL = (
    'steady compressible and no boundary fixes the pressure: on the free-stream inflow {names} freestreamPressure '
    'is zeroGradient (freestreamPressureFvPatchScalarField.C:136), {types} do not fix it, yet as a mixed condition '
    'it reports fixesValue (mixedFvPatchField.H:161-164), so OpenFOAM 13 skips adjustPhi and the mass correction '
    'of the pressure level (isothermalFluid/correctPressure.C:174, 238) and the run diverges. Accepted with a '
    'boundary that fixes the pressure (pressure outlet, exhaust fan, open channel), or as a transient run.')
_FLOATING_P_TYPES = FLUX_FIXING_TYPES + ('outflow',)


def _flow_direction(db, xpath):
    try:
        return db.getFlowDirection(xpath)
    except AttributeError:
        from foamflow.coredb.coredb_reader import CoreDBReader
        return CoreDBReader().getFlowDirection(xpath)


def _free_stream_is_subsonic_inflow(db, rname, bcid, bcname) -> bool:
    """True when every face of the free stream takes flow in and the subsonic switch is off; raises
    _NotJudged when it cannot be told (no mesh, a $parameter direction)."""
    from foamflow.coredb.boundary_db import BoundaryDB
    from foamflow.openfoam.boundary_conditions.gbcs_thermal import flag
    x = BoundaryDB.getXPath(bcid)
    if flag(db, x, 'freestreamSupersonic'):
        return False                        # supersonic: valueFraction 1 on inflow (:122), p fixed there
    try:
        d = [float(c) for c in _flow_direction(db, x + '/freeStream/flowDirection')]
    except (LookupError, ValueError, TypeError) as ex:
        raise _NotJudged('direction') from ex
    dots = _area_vectors(rname, bcname) @ d
    return bool(len(dots)) and bool((dots < 0).all())


def _free_stream_p_level_refusals(db) -> list:
    if _mp_model(db) != 'off':
        return []
    if db.getValue('/general/timeTransient') != 'false' or db.getValue('/general/flowType') != 'compressible':
        return []
    out = []
    for rname in db.getRegions():
        open_rows = [(b, n, t) for b, n, t in db.getBoundaryConditions(rname) if t not in CLOSED_TYPES]
        streams = [(b, n) for b, n, t in open_rows if t == 'freeStream']
        others = {t for _b, _n, t in open_rows if t != 'freeStream'}
        if not streams or not others.issubset(_FLOATING_P_TYPES):
            continue
        if written_equation_of_state(rname) in (None, *PSI_ZERO_EQUATIONS_OF_STATE):
            continue                        # unknown, or a density that does not follow p
        try:
            if not all(_free_stream_is_subsonic_inflow(db, rname, b, n) for b, n in streams):
                continue
        except _NotJudged:
            continue                        # not provable here
        subject = f'Region "{rname}"' if rname else 'Boundaries'
        out.append(_refusal(RULE_FREE_STREAM_P_LEVEL_ID, 'not_applicable', subject,
                            FREE_STREAM_NO_P_LEVEL_REFUSAL.format(
                                names=', '.join(n for _b, n in streams),
                                types=', '.join(sorted(others)) if others else 'the walls')))
    return out


_pressure_reference_refusals_before_free_stream_level = _pressure_reference_refusals


def _pressure_reference_refusals(db) -> list:  # noqa: F811 -- T8-M3 F-2: a free-stream inflow fixes no p level
    return _pressure_reference_refusals_before_free_stream_level(db) + _free_stream_p_level_refusals(db)


__all__ = __all__ + ['FREE_STREAM_NO_P_LEVEL_REFUSAL']


# ------------------- T8-M3 item 5 (module tail): the adjustPhi refusals fit the 600-character ledger cap
# The judged no-pressure-reference text was 860 characters and 1000 with the incompressibleVoF note, so the
# combo-sweep ledger (build_case.py caps a reason at 600) cut it before the remedy (area4-0001,
# rx1_species_bc-0025). Same facts, same citations, shorter words; the module that makes the call is named in
# the text instead of appended after it. The functions above read these names when they run.
_ADJUST_PHI_CALLERS = 'incompressibleFluid/correctPressure.C:58-62, steady isothermalFluid/correctPressure.C:172-175'
_PRESSURE_REFERENCE_SHORT_NOTE = ' A pressure reference does not remove this check.'
NO_PRESSURE_REFERENCE_REFUSAL = (  # noqa: F811 -- T8-M3 item 5: the short form
    'the open boundaries ({types}) fix the velocity or flow rate, none fixes the pressure, and the rates do '
    'not balance (in {inflow:.6g}, out {outflow:.6g} {unit}): OpenFOAM 13 stops with "Continuity error cannot be removed '
    'by adjusting the outflow" (adjustPhi.C:96-109 via ' + _ADJUST_PHI_CALLERS + ').'
    + _PRESSURE_REFERENCE_SHORT_NOTE
    + ' Accepted with balanced rates, a boundary that fixes the pressure, or an outflow boundary.')
COMPRESSIBLE_UNBALANCED_REFUSAL = (  # noqa: F811 -- T8-M3 item 5: the short form
    'of the open boundaries none fixes the pressure and {names} fix a velocity or volume rate: steady '
    'compressible, its mass flux follows the solved density, so in and out cannot agree to 1e-8 and OpenFOAM 13 stops with "Continuity error cannot be removed by adjusting the outflow" '
    '(adjustPhi.C:96-109, isothermalFluid/correctPressure.C:172-175).' + _PRESSURE_REFERENCE_SHORT_NOTE
    + ' Accepted with balanced mass flow rates only, a boundary that fixes the pressure, or an outflow boundary.')

_pressure_reference_refusals_before_cap = _pressure_reference_refusals


def _pressure_reference_refusals(db) -> list:  # noqa: F811 -- T8-M3 item 5: the VoF module named in the text
    module = _adjust_phi_module()
    if module not in ('incompressibleVoF', 'incompressibleMultiphaseVoF'):
        return _pressure_reference_refusals_before_cap(db)
    field, cite = ADJUST_PHI_EVERY_CORRECTION[module]
    judged = _JudgedAs(db, {_MP_KEY: 'off', '/general/flowType': 'incompressible'})
    named = cite if cite.startswith(module + '/') else f'{module} {cite}'
    callers = f'{named}, on {field} at every correction'
    return [{**r, 'message': r['message'].replace(_ADJUST_PHI_CALLERS, callers)}
            for r in _pressure_reference_refusals_before_m2p(judged)]


# ------------------------------------------------- T9-W3 (module tail): boundary types per solver module
# Plenum (plenumPressure: a mass flux phi when no rho is written, plenumPressureFvPatchScalarField.C:163-172)
# and the Open Channel types (variableHeightFlowRateInletVelocity / outletPhaseMeanVelocity look up the
# liquid phase fraction, C:93-94 / C:110-111) are judged per v13 solver module by the v13 support table
# (kind boundary_type, rows from tools/v13_support/spec.yaml bc_modules), not by the compressible /
# energy flags: the flags do not name the module (an energy case with an incompressible equation of
# state runs fluid, which builds a mass flux). ``module`` None (the pure-flag form) reads no table.
_offered_boundary_types_before_t9_w3 = offered_boundary_types


def offered_boundary_types(*, compressible: bool, energy: bool, multiphase: bool, multi_region: bool,
                           density_based: bool, rans_model=None, module=None) -> tuple:  # noqa: F811
    """BoundaryType values the picker offers, then without the ones the v13 support table refuses in
    ``module`` (None: not judged)."""
    offered = _offered_boundary_types_before_t9_w3(compressible=compressible, energy=energy, multiphase=multiphase,
                                                   multi_region=multi_region, density_based=density_based,
                                                   rans_model=rans_model)
    if not module:
        return offered
    from foamflow.commands.boundary import v13_type_support
    return tuple(t for t in offered if not v13_type_support.refusal(t, module=module))


def offered_boundary_types_now() -> tuple:  # noqa: F811 -- T9-W3 end-of-file override
    """The offer on the live case, judged in its v13 solver module."""
    from foamflow.openfoam import v13_support
    offered = offered_boundary_types(**case_state(), module=v13_support.active_module())
    if not wave_offered_now():  # FA-A05-2: the picker's rule, on the live case
        offered = tuple(t for t in offered if t != 'wave')
    return offered


# ------------------------- T8-M4 item 3 (module tail; C-H / FF-0618 follow-on): a flow-rate outlet from rest
# What OpenFOAM 13 does (ref_OpenFOAM-13 tag 20260212):
#  - incompressibleVoF, incompressibleMultiphaseVoF and incompressibleDriftFlux call fv::correctPhi on the
#    initial flux in their constructor, before the first time step, in every time scheme
#    (incompressibleVoF.C:105-118, incompressibleMultiphaseVoF.C:119-132, incompressibleDriftFlux.C:152-165);
#    correctUphiBCs there does nothing on a static mesh (correctUphiBCs.C:41, `if (mesh.changing())`);
#  - CorrectPhi calls adjustPhi(phi, U, pcorr) when no boundary fixes p_rgh (CorrectPhi.C:85-90);
#  - the initial flux is the flux of U as read (VoFSolver.C:119), and flowRateOutletVelocity read with a
#    `value` keeps that value until it is first updated (flowRateOutletVelocityFvPatchVectorField.C:120-131);
#    FoamFlow writes the initial velocity as that value (boundary_conditions/u.py
#    _constructFlowRateOutletVelocity), so from rest the outlet carries no flux;
#  - flowRateOutletVelocity fixes the value, so adjustPhi counts it as a fixed outflow, not an adjustable one
#    (adjustPhi.C:56-58), and with the inflow fixed and nothing adjustable it stops (adjustPhi.C:96-109).
# area4-0001 (incompressibleVoF, transient, velocityInlet 0.2 m/s balanced against flowRateOutlet 1e-4 m3/s,
# U = 0): "Specified mass inflow 0.0001, Specified mass outflow 0, Adjustable mass outflow 0" before the first
# time step. The balanced-rate check (C-H) cannot see this: the rates balance, the written outlet value does
# not. Refused when the module is one of the three, no boundary fixes the pressure, the open boundaries are a
# flow-rate outlet plus inflows/outflows that fix their velocity (no adjustable outflow boundary), and the
# initial velocity is zero (not Hybrid initialisation). A non-zero initial velocity is not judged here.
STARTUP_CORRECT_PHI_MODULES = {
    'incompressibleVoF': 'incompressibleVoF.C:105-118',
    'incompressibleMultiphaseVoF': 'incompressibleMultiphaseVoF.C:119-132',
    'incompressibleDriftFlux': 'incompressibleDriftFlux.C:152-165',
}
FLOW_RATE_OUTLET_FROM_REST_REFUSAL = (
    'no boundary fixes the pressure and the flow-rate outlet {names} starts at rest: {module} corrects the '
    'initial flux before the first step ({cite}, CorrectPhi.C:85-90) while the outlet still holds its written '
    'zero velocity, a fixed outflow (adjustPhi.C:56-58), so OpenFOAM 13 stops with "Continuity error cannot be '
    'removed by adjusting the outflow" (adjustPhi.C:96-109). Accepted with a boundary that fixes the pressure, '
    'or an outflow boundary in place of the flow-rate outlet with a non-zero initial velocity.')


def _flow_rate_outlet_from_rest_refusals(db) -> list:
    from types import SimpleNamespace
    from foamflow.coredb.region_db import RegionDB
    from foamflow.openfoam.system.fv_constraints import FvConstraints
    from foamflow.commands.models.species_combustion import _module_now
    module = _module_now()
    if module not in STARTUP_CORRECT_PHI_MODULES:
        return []
    out = []
    for rname in db.getRegions():
        open_rows = [(b, n, t) for b, n, t in db.getBoundaryConditions(rname) if t not in CLOSED_TYPES]
        outlets = [n for _b, n, t in open_rows if t == 'flowRateOutlet']
        types = {t for _b, _n, t in open_rows}
        if not outlets or not types.issubset(FLUX_FIXING_TYPES):
            continue
        if not types.intersection(('velocityInlet', 'flowRateInlet', 'ablInlet')):
            continue                       # no fixed inflow: nothing to balance
        if FvConstraints._hasPressureReferenceBoundary(SimpleNamespace(_rname=rname)):
            continue
        base = RegionDB.getXPath(rname) + '/initialization'
        try:
            u = [float(db.getValue(f'{base}/initialValues/velocity/{a}') or 0) for a in 'xyz']
        except (LookupError, ValueError, TypeError):
            continue                       # a $parameter or an absent block: not judged here
        try:
            hybrid = db.getValue(base + '/potentialFlow/enabled') == 'true'
        except LookupError:
            hybrid = False
        if any(u) or hybrid:
            continue
        subject = f'Region "{rname}"' if rname else 'Boundaries'
        out.append(_refusal(RULE_PRESSURE_REFERENCE_ID, 'not_applicable', subject,
                            FLOW_RATE_OUTLET_FROM_REST_REFUSAL.format(
                                names=', '.join(outlets), module=module,
                                cite=STARTUP_CORRECT_PHI_MODULES[module])))
    return out


_generation_refusals_before_flow_rate_outlet_from_rest = generation_refusals


def generation_refusals(db=None) -> list:  # noqa: F811 -- T8-M4 item 3 end-of-file override
    """Every refusal above, then an incompressible VoF case whose flow-rate outlet starts from rest."""
    if db is None:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
    return _generation_refusals_before_flow_rate_outlet_from_rest(db) + _flow_rate_outlet_from_rest_refusals(db)


__all__ = __all__ + ['FLOW_RATE_OUTLET_FROM_REST_REFUSAL', 'STARTUP_CORRECT_PHI_MODULES']


# ------------------------------------- FF-H1326 (Q2-B, module tail): a one-sided imbalance is proven whatever rho
# The judged no-pressure-reference rule (T8-S6 follow-up above) does not judge a mix of mass and volume rates,
# since the density at each boundary decides the balance. But when every fixed outflow is zero and a fixed
# inflow is not (or the reverse), no density can balance them: adjustPhi.C:96-109 sees massIn > 0 with
# fixedMassOut = 0 and nothing adjustable, and stops. area4_bc_type_x_physics_3way-0030 and -0319
# (incompressibleVoF, flow-rate inlet 1.2e-4 kg/s, velocity outlet (0 0 0), walls): "Continuity error cannot
# be removed by adjusting the outflow" at the first pressure correction.
ONE_SIDED_IMBALANCE_REFUSAL = (
    'the open boundaries ({types}) fix the velocity or flow rate, none fixes the pressure, and {side} carry '
    'no flow while {other} do ({names}): no density balances that, and OpenFOAM 13 stops with "Continuity '
    'error cannot be removed by adjusting the outflow" (adjustPhi.C:96-109 via ' + _ADJUST_PHI_CALLERS + ').'
    ' Accepted with a non-zero outflow (or inflow) that balances, a boundary that fixes the pressure, or an '
    'outflow boundary.')


def _one_sided_imbalance_refusals(db) -> list:
    from types import SimpleNamespace
    from foamflow.openfoam.system.fv_constraints import FvConstraints
    if _mp_model(db) != 'off':
        return []
    steady = db.getValue('/general/timeTransient') == 'false'
    compressible = db.getValue('/general/flowType') == 'compressible'
    if compressible and not steady:
        return []                          # transient compressible modules do not call adjustPhi
    out = []
    for rname in db.getRegions():
        open_rows = [(b, n, t) for b, n, t in db.getBoundaryConditions(rname) if t not in CLOSED_TYPES]
        open_types = {t for _b, _n, t in open_rows}
        if not open_types or not open_types.issubset(FLUX_FIXING_TYPES):
            continue
        if FvConstraints._hasPressureReferenceBoundary(SimpleNamespace(_rname=rname)):
            continue
        try:
            fluxes = [(n, _fixed_flux(db, rname, b, n, t)[0]) for b, n, t in open_rows]
        except _NotJudged:
            continue
        ins = [n for n, f in fluxes if f < 0]
        outs = [n for n, f in fluxes if f > 0]
        if bool(ins) == bool(outs):
            continue                       # both sides carry flow (judged above), or nothing flows
        zero = [n for n, f in fluxes if f == 0]
        if not zero:
            continue
        side, other, names = (('the outflows', 'the inflows', ', '.join(ins)) if ins
                              else ('the inflows', 'the outflows', ', '.join(outs)))
        subject = f'Region "{rname}"' if rname else 'Boundaries'
        out.append(_refusal(RULE_PRESSURE_REFERENCE_ID, 'not_applicable', subject,
                            ONE_SIDED_IMBALANCE_REFUSAL.format(types=', '.join(sorted(open_types)),
                                                               side=side + ' (' + ', '.join(zero) + ')',
                                                               other=other, names=names)))
    return out


_pressure_reference_refusals_before_m2p_one_sided = _pressure_reference_refusals_before_m2p


def _pressure_reference_refusals_before_m2p(db) -> list:  # noqa: F811 -- FF-H1326: a one-sided imbalance too
    base = _pressure_reference_refusals_before_m2p_one_sided(db)
    judged = {r['subject'] for r in base}
    return base + [r for r in _one_sided_imbalance_refusals(db) if r['subject'] not in judged]


def _one_sided_imbalance_judged_at_save(db) -> list:
    """FF-0862: the one-sided imbalance as Generate judges it (_pressure_reference_refusals): an incompressible
    VoF module calls adjustPhi on p_rgh at every correction, so its case is judged as the single-phase
    incompressible form, with the VoF caller named in the text. The save rule U-ONE-SIDED-IMBALANCE reads this."""
    module = _adjust_phi_module()
    if module not in ('incompressibleVoF', 'incompressibleMultiphaseVoF'):
        return _one_sided_imbalance_refusals(db)
    field, cite = ADJUST_PHI_EVERY_CORRECTION[module]
    judged = _JudgedAs(db, {_MP_KEY: 'off', '/general/flowType': 'incompressible'})
    named = cite if cite.startswith(module + '/') else f'{module} {cite}'
    callers = f'{named}, on {field} at every correction'
    return [{**r, 'message': r['message'].replace(_ADJUST_PHI_CALLERS, callers)}
            for r in _one_sided_imbalance_refusals(judged)]


__all__ = __all__ + ['ONE_SIDED_IMBALANCE_REFUSAL']


# FF-H1328 / FF-H1392 (owner, 2026-11-28): the Generate refusal of a subsonic free-stream inflow with no outflow
# (boundary.free_stream_no_outflow) is REMOVED. OpenFOAM 13 raises no error for it; the run only diverges, and the
# owner rule is that a v13-valid combination that only diverges is the user's to change (same as FF-H1370, FF-H1374).

# Q2-A (r1b combination sweep, area7_porous_mrf; FF-H1318, FF-H1319): two porous-zone combinations
# OpenFOAM 13 cannot run, refused at the save that completes them (commands/combination_save_rules.py)
# and at generation. End-of-file override so no cited line moves (FF-H712).
#  - powerLaw from rest: powerLawTemplates.C:40-47 adds rho*C0*pow(magSqr(U), (C1 - 1)/2) for every zone
#    cell; with C1 < 1 the exponent is negative, so a zone cell at rest divides by zero, which
#    sigFpe traps (etc/bashrc:116 exports FOAM_SIGFPE, sigFpe.C:159) in the first momentum predictor.
#  - solidification with energy off: solidificationTemplates.C:43-46 looks up the temperature field
#    (solidification.C:55, name T by default); with energy off no v13 module registers T, so the run stops
#    with "request for volScalarField T from objectRegistry region0 failed".
POWER_LAW_FROM_REST_REFUSAL = (
    'the powerLaw porosity exponent C1 is {c1}, below 1, and the zone starts at rest: OpenFOAM 13 adds '
    'rho*C0*|U|^(C1-1) in every zone cell (powerLawTemplates.C:40-47), so a cell with zero velocity raises zero '
    'to a negative power and the run stops with a floating-point exception. Accepted with C1 of 1 or more, or '
    'with a non-zero initial velocity (or potential-flow initialization) for the region.')
SOLIDIFICATION_ENERGY_OFF_REFUSAL = (
    'the solidification porosity model reads the temperature field "{t}" (solidificationTemplates.C:43-46), '
    'and with energy off OpenFOAM 13 solves no temperature, so the run stops with "request for volScalarField '
    '{t} failed". Accepted with energy on.')
RULE_POWER_LAW_FROM_REST_ID = 'cellZones.powerLawFromRest'
RULE_SOLIDIFICATION_ENERGY_OFF_ID = 'cellZones.solidificationEnergyOff'


def _porous_zones(db, model):
    """(rname, czname, porous xpath) of every cell zone whose condition is the porous ``model``."""
    from foamflow.coredb.cell_zone_db import CellZoneDB
    try:
        zones = [(rname, czid, czname) for rname in db.getRegions() for czid, czname in db.getCellZones(rname)]
    except (AttributeError, LookupError, ValueError, TypeError):
        return                         # not a case store: nothing to judge
    for rname, czid, czname in zones:
        xpath = CellZoneDB.getXPath(czid)
        try:
            if db.getValue(xpath + '/zoneType') != 'porous' or db.getValue(xpath + '/porous/model') != model:
                continue
        except (LookupError, ValueError, TypeError):
            continue
        yield rname, czname, xpath + '/porous'


def _region_starts_at_rest(db, rname) -> bool:
    """True when every cell of the region starts with zero velocity: the uniform initial velocity is zero,
    no potential-flow initialization, and no initialization section sets a velocity."""
    from foamflow.coredb.region_db import RegionDB
    base = RegionDB.getXPath(rname) + '/initialization'
    try:
        u = [float(db.getValue(f'{base}/initialValues/velocity/{a}') or 0) for a in 'xyz']
    except (LookupError, ValueError, TypeError):
        return False                   # a $parameter or an absent block: not judged here
    if any(u):
        return False
    try:
        if db.getValue(base + '/potentialFlow/enabled') == 'true':
            return False
    except LookupError:
        pass
    try:
        for name in db.getList(base + '/advanced/sections/section/name'):
            if db.getAttribute(f'{base}/advanced/sections/section[name="{name}"]/velocity', 'disabled') == 'false':
                return False
    except (LookupError, ValueError, TypeError, AttributeError):
        return False
    return True


def _power_law_from_rest_refusals(db) -> list:
    out = []
    for rname, czname, xpath in _porous_zones(db, 'powerLaw'):
        try:
            c1 = float(c1_text := db.getValue(xpath + '/powerLaw/C1'))   # UF-B: read once, inside the try
        except (LookupError, ValueError, TypeError):
            continue                   # not a number: the zone validator names it
        if c1 >= 1 or not _region_starts_at_rest(db, rname):
            continue
        out.append(_refusal(RULE_POWER_LAW_FROM_REST_ID, 'not_applicable', f'Cell zone "{czname}"',
                            POWER_LAW_FROM_REST_REFUSAL.format(c1=c1_text)))
    return out


def _solidification_energy_off_refusals(db) -> list:
    from foamflow.coredb.models_db import ModelsDB
    try:
        if ModelsDB.isEnergyModelOn(db):
            return []
    except (AttributeError, LookupError, ValueError, TypeError):
        return []
    out = []
    for _rname, czname, xpath in _porous_zones(db, 'solidification'):
        try:
            t = (db.getValue(xpath + '/solidification/T') or '').strip() or 'T'
        except (LookupError, ValueError, TypeError):
            t = 'T'
        out.append(_refusal(RULE_SOLIDIFICATION_ENERGY_OFF_ID, 'not_applicable', f'Cell zone "{czname}"',
                            SOLIDIFICATION_ENERGY_OFF_REFUSAL.format(t=t)))
    return out


_generation_refusals_before_porous_combinations = generation_refusals


def generation_refusals(db=None) -> list:  # noqa: F811 -- Q2-A end-of-file override
    """Every refusal above, then the two porous-zone combinations OpenFOAM 13 cannot run."""
    if db is None:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
    return (_generation_refusals_before_porous_combinations(db) + _power_law_from_rest_refusals(db)
            + _solidification_energy_off_refusals(db))


__all__ = __all__ + ['POWER_LAW_FROM_REST_REFUSAL', 'SOLIDIFICATION_ENERGY_OFF_REFUSAL']


# MRMP lane Z (FF-0841) lifted FF-H1335: every multiphase region module is written as a region of a
# multi-region case (region_solver_rule.WRITTEN_REGION_MODULES; tests/test_mrmp_z_full_case_layouts.py),
# so the multiphase multi-region refusal is gone. U-REGION-MODULE-COUPLING keeps v13's own limits.
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#


# OD-x2 (FF-H1361, owner answer Q2 2026-11-27): the explicit Free-surface outlet form (pressureOutlet/prghForm
# freeSurface) where OpenFOAM 13 cannot run it, refused at generation and at the save that introduces it
# (commands/combination_save_rules.py, U-FREE-SURFACE-OUTLET): a model, gravity or time-scheme change after the
# form was chosen. The reason is v13/bc_admissibility.freeSurfaceBlocker's (isothermalFluid, gravity, an Euler /
# CrankNicolson / backward ddt, a psi = 0 liquid; waveSurfacePressureFvPatchScalarField.C:38-49, :192-205).
RULE_FREE_SURFACE_OUTLET_ID = 'boundary.freeSurfaceOutlet'


def _free_surface_outlet_refusals(db) -> list:
    from foamflow.coredb.boundary_db import BoundaryDB
    from foamflow.openfoam.v13.bc_admissibility import freeSurfaceBlocker, isFreeSurfaceOutlet
    try:
        regions = db.getRegions()
    except (AttributeError, LookupError, ValueError, TypeError):
        return []                      # not a case store: nothing to judge
    out = []
    for rname in regions:
        for bcid, bcname, bctype in db.getBoundaryConditions(rname):
            if bctype != 'pressureOutlet' or not isFreeSurfaceOutlet(db, BoundaryDB.getXPath(bcid)):
                continue
            why = freeSurfaceBlocker(rname)
            if why:
                where = f'{rname}:{bcname}' if rname else bcname
                out.append(_refusal(RULE_FREE_SURFACE_OUTLET_ID, 'not_applicable', f'Boundary "{where}"', why))
    return out


_generation_refusals_before_free_surface_outlet = generation_refusals


# FF-0830 (owner decision 2026-12-02): the fan dialogs close on Cancel, so a fan boundary can be left without
# a curve. OpenFOAM 13 requires fanCurve on fanPressureJump (internal fan) and fanPressure (intake / exhaust
# fan); a constant jump is written as `fanCurve constant <dp>` and needs no curve object.
RULE_FAN_CURVE_ID = 'boundary.fanCurve'
FAN_CURVE_REFUSAL = (
    'the fan curve is not entered. OpenFOAM 13 requires fanCurve on {v13} (the pressure rise against the '
    'volumetric flow rate). Accepted after entering the curve with Edit Fan Curve (Setup > Boundary '
    'Conditions){alt}.')
_FAN_TYPES = {'fan': 'fanPressureJump', 'intakeFan': 'fanPressure', 'exhaustFan': 'fanPressure'}


def _fan_curve_refusals(db) -> list:
    from uuid import UUID
    from foamflow.coredb.boundary_db import BoundaryDB
    try:
        regions = db.getRegions()
    except (AttributeError, LookupError, ValueError, TypeError):
        return []                      # not a case store: nothing to judge
    out = []
    for rname in regions:
        for bcid, bcname, bctype in db.getBoundaryConditions(rname):
            if bctype not in _FAN_TYPES:
                continue
            xpath = BoundaryDB.getXPath(bcid)
            if bctype == 'fan':
                spec = xpath + '/fan/jumpSpecification'
                if db.exists(spec) and db.getValue(spec) == 'constantJump':
                    continue
            try:
                if UUID(db.getValue(xpath + '/fanCurveName')).int != 0:
                    continue
            except (LookupError, ValueError, TypeError):
                pass                   # no readable curve name: no curve
            where = f'{rname}:{bcname}' if rname else bcname
            alt = ', or with Jump Specification "Constant pressure jump"' if bctype == 'fan' else ''
            out.append(_refusal(RULE_FAN_CURVE_ID, 'missing', f'Boundary "{where}"',
                                FAN_CURVE_REFUSAL.format(v13=_FAN_TYPES[bctype], alt=alt)))
    return out


# Q9 (owner decision 2026-12-02): a stored velocity profile the case no longer offers (switched to
# multiphaseEuler, a patch no longer mapped, ...) is shown in the inlet dialog with a warning; OK saves Constant
# and Cancel keeps the stored value, which Generate refuses here rather than u.py silently writing fixedValue.
RULE_VELOCITY_PROFILE_ID = 'boundary.velocityProfile'


def _dropped_velocity_profile_refusals(db) -> list:
    from foamflow.commands.boundary import velocity_inlet as vi
    from foamflow.coredb.boundary_db import BoundaryDB
    try:
        regions = db.getRegions()
    except (AttributeError, LookupError, ValueError, TypeError):
        return []                      # not a case store: nothing to judge
    out = []
    for rname in regions:
        for bcid, bcname, bctype in db.getBoundaryConditions(rname):
            if bctype not in ('velocityInlet', 'mapped'):
                continue
            ctx = {'xpath': BoundaryDB.getXPath(bcid), 'type': bctype, 'bcid': bcid}
            try:
                stored = vi._read(db, ctx)
                case = vi.case_of(db, ctx)
            except Exception:          # noqa: BLE001 - no mesh / no velocity record: cannot judge here
                continue
            why = vi.profile_refusal(stored.get('profile'), stored.get('specification'),
                                     stored.get('coordinate_system'), case)
            if why:
                where = f'{rname}:{bcname}' if rname else bcname
                out.append(_refusal(RULE_VELOCITY_PROFILE_ID, 'not_offered', f'Boundary "{where}"',
                                    f'the stored velocity profile is not offered for this case. {why} '
                                    'Or open the boundary and press OK to save Constant.'))
    return out


def generation_refusals(db=None) -> list:  # noqa: F811 -- OD-x2 end-of-file override
    """Every refusal above, then a Free-surface outlet form OpenFOAM 13 cannot run here (FF-H1361), then a
    fan boundary in curve mode with no curve (FF-0830), then a stored velocity profile the case no longer
    offers (Q9)."""
    if db is None:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
    return (_generation_refusals_before_free_surface_outlet(db) + _free_surface_outlet_refusals(db)
            + _fan_curve_refusals(db) + _dropped_velocity_profile_refusals(db))


# ------------------- FF-H1385 (R3T-D, module tail): an ABL inlet's fixed flux is judged from its v13 profile
# The judged pressure-reference rules (T8-S6 follow-up, FF-H1326) left ablInlet unjudged ("a log-law
# profile"), so an ABL inlet against a closed velocity outlet (0 0 0) was not refused and OpenFOAM 13 stopped
# at the first pressure correction: "Continuity error cannot be removed by adjusting the outflow"
# (area4_bc_type_x_physics_3way-0172@s27: ablInlet, velocityOutlet (0 0 0), slip and no-slip walls,
# incompressibleFluid; adjustPhi.C:96-109). The profile is analytic, so its flux is computed as v13 does:
# atmBoundaryLayerInletVelocity is a fixedValue whose value is U(Cf) (atmBoundaryLayerInletVelocityFvPatch
# VectorField.C), U = flowDir (Ustar/kappa) ln(max(zDir.Cf - zGround + z0, z0)/z0) (+ flowDir Ulower when
# Ulower is given), Ustar = kappa Uref / ln((Zref + z0)/z0), flowDir and zDir normalised
# (atmBoundaryLayer.C:37-50, :200-215; kappa default 0.41, :30). The flow direction is the stored vector,
# or the patch's inward normal for "Surface-Normal" (as the writer, boundary_condition.py
# _ablSurfaceNormalFlowDir). Parameters that are not plain numbers ($parameters, expressions) stay unjudged.
_fixed_flux_before_abl = _fixed_flux


def _abl_inlet_flux(db, rname, bcname) -> float:
    import numpy as np
    from foamflow.base.selection.derived_op import caseRoot
    from foamflow.coredb.boundary_db import BoundaryDB
    from foamflow.openfoam.polymesh import patch_geometry
    x = BoundaryDB.ABL_INLET_CONDITIONS_XPATH
    root = caseRoot()
    if root is None:
        raise _NotJudged('no case')
    try:
        if _text_or(db, x + '/flowDirection/specMethod') == 'direct':
            flow_dir = np.array([_num(db, f'{x}/flowDirection/value/{a}') for a in 'xyz'])
        else:
            flow_dir = np.array(patch_geometry.inwardPatchNormal(root, rname, bcname))
        z_dir = np.array([_num(db, f'{x}/groundNormalDirection/{a}') for a in 'xyz'])
        sf = patch_geometry.patchAreaVectors(root, rname, bcname)
        cf = patch_geometry.patchFaceCentres(root, rname, bcname)
    except (patch_geometry.PatchGeometryError, OSError, ValueError) as ex:
        raise _NotJudged(str(ex)) from ex
    if np.linalg.norm(flow_dir) <= 0 or np.linalg.norm(z_dir) <= 0:
        raise _NotJudged('ABL direction of zero length')   # v13 aborts in init (atmBoundaryLayer.C:39-44)
    flow_dir, z_dir = flow_dir / np.linalg.norm(flow_dir), z_dir / np.linalg.norm(z_dir)
    u_ref, z_ref = _num(db, x + '/referenceFlowSpeed'), _num(db, x + '/referenceHeight')
    z0, z_ground = _num(db, x + '/surfaceRoughnessLength'), _num(db, x + '/minimumZCoordinate')
    kappa = _num(db, x + '/kappa') if db.exists(x + '/kappa') else 0.41
    u_lower = _num(db, x + '/Ulower') if db.exists(x + '/Ulower') else 0.0
    if z0 <= 0 or kappa <= 0:
        raise _NotJudged('ABL z0 or kappa not positive')
    u_star = kappa * u_ref / np.log((z_ref + z0) / z0)
    un = (u_star / kappa) * np.log(np.maximum(cf @ z_dir - z_ground + z0, z0) / z0) + u_lower
    return float((un * (sf @ flow_dir)).sum())


def _fixed_flux(db, rname, bcid, bcname, bctype):  # noqa: F811 -- FF-H1385: ablInlet judged from its profile
    if bctype == 'ablInlet':
        return _abl_inlet_flux(db, rname, bcname), 'volume'
    return _fixed_flux_before_abl(db, rname, bcid, bcname, bctype)


# MRMP / FF-H1475 (owner go 2026-12-02): the region-module combinations OpenFOAM 13 never runs -- a region whose
# module registers no thermal coupling object on a temperature-coupled boundary, and a film-to-VoF transfer to a
# region that does not run compressibleVoF -- refused at Generate (the backstop) with the text of the save rule
# U-REGION-MODULE-COUPLING (commands/combination_save_rules.py); one rule function,
# coredb/region_solver_rule.region_module_refusals, with the v13 citations. End-of-file override so no cited line
# moves (FF-H712).
RULE_REGION_MODULE_COUPLING_ID = 'models.regionModuleCoupling'


def _region_module_coupling_refusals(db) -> list:
    try:
        from foamflow.coredb.region_solver_rule import region_module_refusals
        texts = region_module_refusals(db)
    except (AttributeError, LookupError, ValueError, TypeError):
        return []                      # not a case store: nothing to judge
    return [_refusal(RULE_REGION_MODULE_COUPLING_ID, 'not_applicable', 'Region module', text) for text in texts]


_generation_refusals_before_region_module_coupling = generation_refusals


def generation_refusals(db=None) -> list:  # noqa: F811 -- MRMP end-of-file override
    """Every refusal above, then the region-module combinations (FF-H1475)."""
    if db is None:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
    return _generation_refusals_before_region_module_coupling(db) + _region_module_coupling_refusals(db)


generation_refusals.__wrapped__ = _generation_refusals_before_region_module_coupling


# ---- MRMP / FF-P034 (lane C, owner yes 2026-12-02): supersonicInflow is offered in a multiphase region -----
# Evidence: development test runs (OpenFOAM 13 runs of supersonicFreestream on
# compressibleVoF, compressibleMultiphaseVoF and multiphaseEuler: 50 steps each, all reached End, with the
# keywords T / p / psi written for the gas phase; lane B writes them). The blanket multiphase refusal goes.
# What stays refused, per region, with the reason and what makes it accepted:
# * a multiphase region whose module solves no compressibility (incompressibleVoF, incompressibleMultiphaseVoF,
#   incompressibleDriftFlux): it registers no psi field;
# * a multiphase region with no perfect-gas phase: supersonicFreestream takes R = 1/(psi*T) and checks the Mach
#   number with sqrt(gamma/psi) (supersonicFreestreamFvPatchVectorField.C:136-138, 165-235), valid for a
#   perfect gas only.
# Appended so no cited line moves.
SUPERSONIC_PERFECT_GAS_REASON = ('supersonicFreestream assumes a perfect gas (R = 1/(psi*T)); choose a '
                                 'perfect-gas phase')
SUPERSONIC_INCOMPRESSIBLE_FAMILIES = ('incompressibleVoF', 'incompressibleMultiphaseVoF',
                                      'incompressibleDriftFlux')
SUPERSONIC_INFLOW_TOOLTIP = ('Far-field supersonic free-stream boundary (OpenFOAM supersonicFreestream). OpenFOAM '
                             'sets the face velocity from the interior tangential velocity plus a Prandtl-Meyer '
                             'correction; it does not impose UInf. Start the interior velocity near UInf.')


def supersonic_perfect_gas_phases(rname, db=None) -> list:
    """The phases of region ``rname`` whose density is a perfect gas (material ids, phase order)."""
    from foamflow.base.material.material import DensitySpecification
    from foamflow.coredb import coredb
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB
    db = db if db is not None else coredb.CoreDB()
    try:
        mids = [RegionDB.getMaterial(rname)] + list(RegionDB.getSecondaryMaterials(rname))
    except Exception:                                    # noqa: BLE001 - a region without materials: no phase
        return []
    out = []
    for mid in (m for m in mids if m):
        xp = MaterialDB.getXPath(mid) + '/density/specification'
        try:
            if db.exists(xp) and db.getValue(xp) == DensitySpecification.PERFECT_GAS.value:
                out.append(mid)
        except Exception:                                # noqa: BLE001 - unreadable: not a perfect gas
            continue
    return out


def supersonic_inflow_multiphase_refusal(rname, db=None) -> str:
    """'' or why supersonicInflow cannot run on a boundary of multiphase region ``rname``."""
    from foamflow.coredb import coredb
    from foamflow.coredb.region_db import RegionDB
    db = db if db is not None else coredb.CoreDB()
    if not RegionDB.isMultiphaseRegion(rname, db):
        return ''
    family = RegionDB.getSolverFamily(rname, db)
    where = f'region "{rname}"' if rname else 'this case'
    if family in SUPERSONIC_INCOMPRESSIBLE_FAMILIES:
        return (f'{SUPERSONIC_PERFECT_GAS_REASON}: {where} runs {family}, which solves no compressibility and '
                f'registers no psi field. Accepted with a compressible multiphase module (compressibleVoF, '
                f'compressibleMultiphaseVoF or multiphaseEuler) and a perfect-gas phase.')
    if not supersonic_perfect_gas_phases(rname, db):
        return (f'{SUPERSONIC_PERFECT_GAS_REASON}: no phase of {where} has a Perfect Gas density. Accepted once '
                f'a phase is given a Perfect Gas density.')
    return ''


_boundary_type_refusal_for_before_ffp034 = boundary_type_refusal_for


def boundary_type_refusal_for(new_type, *, multiphase: bool, multi_region: bool, rans_model=None,  # noqa: F811
                              region=None) -> str:
    """As before, without the blanket multiphase refusal of supersonicInflow; with ``region`` that type is
    judged on the region (supersonic_inflow_multiphase_refusal)."""
    if getattr(new_type, 'value', new_type) == 'supersonicInflow':
        if region is None:
            return ''
        return supersonic_inflow_multiphase_refusal(region)
    return _boundary_type_refusal_for_before_ffp034(new_type, multiphase=multiphase, multi_region=multi_region,
                                                    rans_model=rans_model)


boundary_type_refusal_for.__wrapped__ = _boundary_type_refusal_for_before_ffp034
_boundary_type_refusal_before_ffp034 = boundary_type_refusal


def boundary_type_refusal(new_type, region=None) -> str:  # noqa: F811
    """``boundary_type_refusal_for`` on the live case (and on ``region``, for the per-region rules)."""
    s = case_state()
    return boundary_type_refusal_for(new_type, multiphase=s['multiphase'], multi_region=s['multi_region'],
                                     rans_model=s.get('rans_model'), region=region)


boundary_type_refusal.__wrapped__ = _boundary_type_refusal_before_ffp034


def _boundary_type_refusals(db) -> list:  # noqa: F811 -- FF-P034: judged per region
    s = case_state()
    out = []
    for rname in db.getRegions():
        for _bcid, bcname, bctype in db.getBoundaryConditions(rname):
            why = boundary_type_refusal_for(bctype, multiphase=s['multiphase'], multi_region=s['multi_region'],
                                            rans_model=s.get('rans_model'), region=rname)
            if why:
                out.append(_refusal(RULE_BOUNDARY_TYPE_OFFERED_ID, 'not_applicable', f'Boundary "{bcname}"',
                                    why + ' Change the boundary type or the model.'))
    return out


# ---- MRMP / FF-0841 (lane C): the multiphase model is a region's ------------------------------------------
# The model is stored per region (regions/region/multiphase/model); the case path /models/multiphaseModels/model
# is a transitional alias that lane Z deletes. The rules above that ask "does this case run a multiphase model"
# read _mp_model(db): the model of the first region that runs one ('off' when none does, so a multi-region case
# with a multiphase region is judged multiphase, not by whichever region the alias pointed at). _JudgedAs takes
# _MP_KEY to judge the case as if no region ran one. Appended so no cited line moves.
_MP_KEY = 'mrmp:anyRegionMultiphaseModel'


def _mp_model(db) -> str:
    """The multiphase model the case runs: that of the first multiphase region, 'off' when none."""
    while isinstance(db, _JudgedAs):
        if _MP_KEY in db._leaves:
            return db._leaves[_MP_KEY]
        db = db._db
    from foamflow.coredb.region_db import RegionDB
    regions = RegionDB.multiphaseRegions(db)
    if not regions:
        return 'off'
    model = RegionDB.getMultiphaseModel(regions[0], db)
    return getattr(model, 'value', model) or 'off'


# GW.7 lane gc (2026-12-10): a `solver functions;` run (General > solver wrapper `functions`) never solves the
# flow. OpenFOAM 13 builds the sub-solver only to provide its fields (applications/modules/functions/functions.C:81
# `solverPtr = solver::New(solverName, mesh);`) and every step of the wrapper is empty -- momentumPredictor
# (functions.C:128-129) and pressureCorrector (functions.C:136-137 `void Foam::solvers::functions::
# pressureCorrector() {}`) -- so adjustPhi (incompressibleFluid/correctPressure.C:57-62) and the pressure
# reference are never reached. The v13 tutorial incompressibleFluid/hopperParticles/hopperEmptying runs this way
# with every p boundary zeroGradient and U = 0 (test_89_hopperEmptying was refused). The same guard is in
# DPM_model.py and results_api/expressions.py.
def _runs_functions_wrapper(db) -> bool:
    try:
        return db.getValue('/general/solverWrapper') == 'functions'
    except Exception:  # noqa: BLE001 -- a store without the leaf runs no wrapper
        return False


_pressure_reference_refusals_before_functions_wrapper = _pressure_reference_refusals
_outflow_from_rest_refusals_before_functions_wrapper = _outflow_from_rest_refusals


def _pressure_reference_refusals(db) -> list:  # noqa: F811 -- GW.7 gc: no pressure is solved under `functions`
    if _runs_functions_wrapper(db):
        return []
    return _pressure_reference_refusals_before_functions_wrapper(db)


def _outflow_from_rest_refusals(db) -> list:  # noqa: F811 -- GW.7 gc: no pressure is solved under `functions`
    if _runs_functions_wrapper(db):
        return []
    return _outflow_from_rest_refusals_before_functions_wrapper(db)


# ------------------------------------------- GW.7 gc (module tail): a fan pair's neighbour half needs no curve
# fanPressureJump reads phi, rho, fanCurve and jumpTable only `if (cyclicPatch().owner())`
# (fanPressureJumpFvPatchScalarField.C:43-49 and :57-59; the jump is evaluated on the owner at :128); the
# neighbour half takes the type and nothing else. The writer follows it (p.py _constructFan: the neighbour half
# is `type fanPressureJump; patchType cyclic;`, ownership by patch order, _cyclicPatchIsOwner). The v13
# tutorial incompressibleFluid/TJunctionFan states the jump on fan0 only. A neighbour half of an internal fan
# pair is therefore not refused for a curve it never reads; the owner half still is.
_fan_curve_refusals_before_owner_only = _fan_curve_refusals


def _fan_neighbour_halves(db) -> set:
    """Names (`rname:bcname` or `bcname`) of the non-owner half of every coupled internal fan pair."""
    out = set()
    try:
        regions = db.getRegions()
    except (AttributeError, LookupError, ValueError, TypeError):
        return out
    from foamflow.coredb.boundary_db import BoundaryDB
    for rname in regions:
        rows = db.getBoundaryConditions(rname)
        order = [str(b) for b, _n, _t in rows]
        for bcid, bcname, bctype in rows:
            if bctype != 'fan':
                continue
            try:
                partner = str(db.getValue(BoundaryDB.getXPath(bcid) + '/coupledBoundary') or '')
            except (LookupError, ValueError, TypeError):
                continue
            if partner in ('', '0') or partner not in order:
                continue
            if order.index(str(bcid)) > order.index(partner):
                out.add(f'{rname}:{bcname}' if rname else bcname)
    return out


def _fan_curve_refusals(db) -> list:  # noqa: F811 -- GW.7 gc: the neighbour half of a fan pair reads no curve
    refusals = _fan_curve_refusals_before_owner_only(db)
    if not refusals:
        return refusals
    skip = {f'Boundary "{w}"' for w in _fan_neighbour_halves(db)}
    return [r for r in refusals if r.get('subject') not in skip]


# GW.7 n1 (2026-12-10): the linear solvers a region states itself (regions/region/numerics/linearSolvers and a
# structural region's linearSolverD) pass the same processor agglomeration checks; the refusal names the region.
_gamg_proc_agglomeration_groups_of_the_case = _gamg_proc_agglomeration_groups


def _gamg_proc_agglomeration_groups(db):  # noqa: F811 - end-of-file override so no cited line moves (FF-H712)
    from foamflow.openfoam.system.region_linear_solvers import group_xpath, regions_with_own
    out = list(_gamg_proc_agglomeration_groups_of_the_case(db))

    def leaf(xpath, name):
        try:
            return (db.getValue(f'{xpath}/{name}') or '').strip()
        except LookupError:
            return ''

    for rname, groups in regions_with_own(db):
        for group in groups:
            xpath = group_xpath(rname, group, db)
            solver = leaf(xpath, 'solver')
            gamg = solver == 'GAMG' or (solver in ('PCG', 'PBiCG', 'PBiCGStab')
                                        and leaf(xpath, 'preconditioner') == 'GAMG')
            if gamg and leaf(xpath, 'processorAgglomerator'):
                out.append((f'{group} of region {rname}', xpath, leaf))
    return out
