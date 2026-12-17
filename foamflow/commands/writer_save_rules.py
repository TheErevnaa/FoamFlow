# -*- coding: utf-8 -*-
"""T9-O2 (step O, "refuse at save, not at generate"): writer-level setting refusals moved to save.

A writer under foamflow/openfoam that raises while it builds a dictionary refuses a stored setting at
generate. Here each such writer family gets a save rule whose check runs THE WRITER'S OWN build on the
store as it is after the save (no file is written), so the save refuses with the writer's text, and
generation keeps the same raise as the backstop: one function, one text.

The rules are carried by the owning operation itself (``save_rules.carries``), so the operation refuses
wherever it is called from; the executor hook refuses the same message on the session path. As in the
hook, only a message the save introduces refuses it (a loaded project is not blocked on an unrelated
save). The classification of every writer raise was made in the development notes (WRITER_RAISES)
(stream O2); the families migrated here are listed in ``MIGRATED_FAMILIES``.
"""
from __future__ import annotations

import logging

from .save_rules import SaveRule, _v13, register

logger = logging.getLogger(__name__)


def _regions() -> list:
    from foamflow.coredb.coredb_reader import CoreDBReader
    return list(CoreDBReader().getRegions())


def _build_refusals(build, raisers=None) -> list:
    """The ValueError texts ``build(rname)`` raises, one per region (a region the writer cannot build for
    another reason answers nothing: a probe that cannot read the case must not block a save).

    ``raisers``: when given, a set of (file basename, function name); only a ValueError raised directly in
    one of those functions answers. The other raises of the same build (the fan-curve table of the
    pressure writer, the solar-load service's "needs the mesh") belong to other settings or to the case,
    not to the family this rule judges, and must not refuse its owning operation."""
    out = []
    with _store_untouched():
        for rname in _regions():
            try:
                build(rname)
            except ValueError as e:
                if raisers is not None and _raised_in(e) not in raisers:
                    continue
                text = str(e).strip()
                if text and text not in out:
                    out.append(text)
            except Exception:                               # noqa: BLE001
                logger.debug('writer probe for region %r could not answer', rname, exc_info=True)
    return out


def _raised_in(exc) -> tuple:
    """(file basename, function name) of the frame that raised ``exc``."""
    import os
    tb = exc.__traceback__
    if tb is None:
        return ('', '')
    while tb.tb_next is not None:
        tb = tb.tb_next
    code = tb.tb_frame.f_code
    return (os.path.basename(code.co_filename), code.co_name)


def _source_raisers(source: str) -> set:
    """The raising functions a rule's ``source`` names ('path:Class.func func ...')."""
    import os
    path, _, names = source.partition(':')
    base = os.path.basename(path)
    return {(base, n.rsplit('.', 1)[-1]) for n in names.split()}


class _store_untouched:
    """A writer's build may fill defaults into the store while it reads it; a probe must leave the store as it
    found it (the save keeps only what the operation wrote), so the tree is put back after the probe."""
    def __enter__(self):
        import copy
        from foamflow.coredb import coredb
        self._db = coredb.CoreDB() if coredb.loaded() else None
        if self._db is not None:
            self._xml = self._db.getXmlString()
            self._tree = copy.deepcopy(self._db._xmlTree)
            self._count = self._db._configCount
        return self

    def __exit__(self, *exc):
        db = self._db
        if db is not None and db.getXmlString() != self._xml:
            from foamflow.coredb.coredb import _reload_coredb_reader
            db._xmlTree = self._tree
            db._configCount = self._count
            _reload_coredb_reader()
        return False


# ---------------------------------------------------------------- batch 1: material thermo extras
# The Material dialog's Additional Thermo Options rows (commands/materials/properties.py write_extras) are
# stored as typed; the thermophysicalProperties writer parses them (constant/material_extras.py) and raises
# on a row OpenFOAM 13 cannot read: a WLF / Andrade / logPolynomial transport without its coefficients
# (WLFTransport.C:36-42, AndradeTransport.C:36-41, logPolynomialTransport.C:37-44 read them with no default),
# an icoTabulated table that is not (T value) pairs (icoTabulated.C / Table read), adiabaticPerfectFluid
# outside forLiquids.H:44-60, a liquid override v13 does not read (liquidProperties.C:145-157), the solid
# zonal/const thermo leaves (constSolidThermo.C), the solid tables (forSolids.H:40-73).
def _thermo_build(rname):
    from foamflow.openfoam.constant.thermophysical_properties import ThermophysicalProperties
    ThermophysicalProperties(rname).build()


def _material_extras(db):
    return _build_refusals(_thermo_build) if _v13() else []


_MX = 'foamflow/openfoam/constant/material_extras.py'
MATERIAL_EXTRAS = register(SaveRule(
    'U-O2-MATERIAL-EXTRAS', ('materials.material.set',), _material_extras,
    source=f'{_MX}:applyFluidVariants applyFluidExtras applySolidVariants applySolidTables constSolidThermoDict '
           'liquidOverrides refuseReactingIcoPolynomial solidThermoName _named _pairs _property _table',
    register_ids=('T9-O2',)))


# ---------------------------------------------------------------- batch 2: legacy cloud properties
# The DPM dialog's cloud (models.dpm.save) is written to constant/<cloud>Properties by CloudProperties
# (constant/cloud_properties.py), which raises on a cloud OpenFOAM 13 cannot construct: a thermo-family
# cloud with no composition (ThermoCloud.C:45-52 / CompositionModelNew.C:38 hard lookup), a required
# sub-model coefficient left blank, an injection without its required entries, a collision / film model
# the cloud type does not register, a particle-collector geometry that does not parse (each raise cites its
# v13 source at the raise). The probe builds the files generation builds, with generation's selection
# (case_generator: legacy_clouds_in_region, one constant/cloudProperties for one cloud, one
# constant/<name>Properties per cloud for several).
def _cloud_build(rname):
    from foamflow.base.model.DPM_model import DPMModelManager
    from foamflow.openfoam.case_generator import CloudProperties
    from foamflow.openfoam.lagrangian.cloud_placement import legacy_clouds_in_region
    if not DPMModelManager.isModelOn():
        return
    clouds = legacy_clouds_in_region(DPMModelManager.properties().clouds or [], rname, _regions())
    if len(clouds) > 1:
        for c in clouds:
            CloudProperties(rname, cloud=c).build()
    elif clouds:
        CloudProperties(rname).build()


def _cloud_properties(db):
    return _build_refusals(_cloud_build) if _v13() else []


_CP = 'foamflow/openfoam/constant/cloud_properties.py'
CLOUD_PROPERTIES = register(SaveRule(
    'U-O2-CLOUD-PROPERTIES', ('models.dpm.save',), _cloud_properties,
    source=f'{_CP}:CloudProperties.build CloudProperties._applySubmodelWithCoeffs '
           'CloudProperties._constructFieldActivatedInjection CloudProperties._constructInjectionTiming '
           'CloudProperties._constructInjections CloudProperties._constructLookupTableInjection '
           'CloudProperties._constructSizeDistribution CloudProperties._constructTabulatedFamily '
           'CloudProperties._parseTriple CloudProperties._requireKeys CloudProperties._vectorOf '
           'CloudProperties._writeExtraParticleForces CloudProperties._writeFilmModel '
           'CloudProperties._writeParticleCollector CloudProperties._writeStochasticCollision '
           'CloudProperties._writeWallLocalModel _applyCloudSettingsRequiringV13Coefficients '
           '_writeWallLocalModelV13 sprayCoeffBlock',
    register_ids=('T9-O2',)))


# ---------------------------------------------------------------- batches 3-9: the v13 adapter's own writers
# Generation (case_generator._gatherFiles) takes the region's dictionary writers from the physics family's
# adapter (adapter.writer_objects) and its 0/ field writers from adapter.field_objects; MRFProperties is
# appended for every region. The probes below take the same objects, build only those of the family's
# classes, and answer the ValueError the build raises (the store is put back afterwards).
def _adapter_objects(rname, fields=False):
    from foamflow.openfoam.v13.adapters import get_adapter
    from foamflow.openfoam.v13.case_spec import CaseSpec
    spec = CaseSpec.from_db()
    adapter = get_adapter(spec.physics_family)
    if adapter is None:
        return []
    if fields:
        from foamflow.coredb.run_calculation_db import RunCalculationDB
        return list(adapter.field_objects(spec, rname, RunCalculationDB.getStartTime()) or [])
    return list(adapter.writer_objects(spec, rname) or [])


def _builder(classes, fields=False):
    """A ``build(rname)`` that builds the region's generated writers of ``classes`` (imported lazily)."""
    def build(rname):
        import importlib
        types = tuple(getattr(importlib.import_module(m), n) for m, n in classes)
        for obj in _adapter_objects(rname, fields):
            if isinstance(obj, types):
                obj.build()
    return build


def _without_solar_flux(build):
    """FF-0923: ``build`` with the T writer's solar flux left out (solar_heat.solar_flux_skipped), so a save
    does not run the diffuse view-factor ray trace. The verdict is the same: apply_solar_heat is the last step
    of T._constructBoundaryField, after every _requireQrField call of the region's patches, and nothing it raises
    is one of the QR_FIELD rule's raisers. The only other T-class writer of a region (Tu, xi_fluid) reads the
    same patch settings, so its qr raise comes first from T, never after T's solar step."""
    def build_without_solar_flux(rname):
        from foamflow.openfoam.boundary_conditions.solar_heat import solar_flux_skipped
        with solar_flux_skipped():
            build(rname)
    build_without_solar_flux.full_build = build
    return build_without_solar_flux


def _writer_rule(rule_id, owner_ops, build, source, also_raised_in=(), register_ids=('T9-O2',)):
    """Only the raises of the functions ``source`` cites (plus ``also_raised_in``) answer for this rule."""
    raisers = _source_raisers(source) | set(also_raised_in)

    def check(db):
        return _build_refusals(build, raisers) if _v13() else []
    check.__name__ = '_' + rule_id.lower().replace('-', '_')
    return register(SaveRule(rule_id, tuple(owner_ops), check, source=source, register_ids=tuple(register_ids)))


_K = 'foamflow.openfoam.constant.'

# batch 3: radiation raw text. The Radiation dialog's raw wideBand coefficients and raw dictionaries are
# stored as typed; RadiationProperties parses them and raises on text OpenFOAM 13 cannot read: a wideBand
# model with no band dictionary or no bands (wideBand.C:76-81 counts bands by iterating sub-dictionaries;
# lookup with no default), or a raw dictionary that does not parse (the text goes into the file verbatim).
_RP = 'foamflow/openfoam/constant/radiation_properties.py'
RADIATION_RAW = _writer_rule(
    'U-O2-RADIATION-RAW', ('models.radiation.save',),
    _builder(((_K + 'radiation_properties', 'RadiationProperties'),)),
    f'{_RP}:RadiationProperties._buildWideBandCoeffs _parse_raw_foam_dict')

# batch 4: turbulence. momentumTransport: an LES filter width coefficient that is not positive
# (laplaceFilter.C:58,67 divides by it) is refused in the build; the raw expert override is refused when
# it repeats a keyword the writer owns (simulationType / model / turbulence: the file would carry two).
_MT = 'foamflow/openfoam/constant/momentum_transport.py'


def _momentum_build(rname):
    from foamflow.openfoam.constant.momentum_transport import MomentumTransport
    for obj in _adapter_objects(rname):
        if isinstance(obj, MomentumTransport):
            obj.build()
            if (msg := obj.rawOverrideRefusal()):
                raise ValueError(msg)


MOMENTUM_TRANSPORT = _writer_rule(
    'U-O2-MOMENTUM-TRANSPORT', ('models.turbulence.save',), _momentum_build,
    f'{_MT}:MomentumTransport.write _filterWidthCoeff',
    also_raised_in=(('writer_save_rules.py', '_momentum_build'),))   # the raw-override refusal is raised here

# thermophysicalTransport: a model the region's simulationType does not register
# (ThermophysicalTransportModel tables per RAS / LES / laminar,
# src/ThermophysicalTransportModels/fluidThermo/fluidThermoThermophysicalTransportModels.C:43-68) is refused.
_TT = 'foamflow/openfoam/constant/thermophysical_transport.py'
THERMOPHYSICAL_TRANSPORT = _writer_rule(
    'U-O2-THERMOPHYSICAL-TRANSPORT', ('models.turbulence.save',),
    _builder(((_K + 'thermophysical_transport', 'ThermophysicalTransport'),)),
    f'{_TT}:ThermophysicalTransport._refuseOutOfRegime')

# batch 5: Euler multiphase. Per-phase thermophysicalTransport under LES outside the v13 LES table
# (phaseFluidMulticomponentThermophysicalTransportModels.C); the blending scope refusals
# (BlendedInterfacialModel.C:90-92: a model filed under a scope the blending does not permit is read,
# warned about once, and not used); the population balance size groups (populationBalanceModel.C:736 at
# least three; sizeGroup.C:98-99 positive dSph), a population-balance sub-model coefficient with no v13
# default, the fractal shape model's per-group entries.
_TP = 'foamflow/openfoam/constant/thermophysical_transport_phase.py'
PHASE_THERMO_TRANSPORT = _writer_rule(
    'U-O2-PHASE-THERMO-TRANSPORT', ('models.multiphase.save',),
    _builder(((_K + 'thermophysical_transport_phase', 'ThermophysicalTransportPhase'),)),
    f'{_TP}:ThermophysicalTransportPhase._structured_transport')

_BS = 'foamflow/openfoam/constant/blending_scope.py'
BLENDING_SCOPE = _writer_rule(
    'U-O2-BLENDING-SCOPE', ('models.multiphase.save', 'models.euler_pair.save'),
    _builder(((_K + 'momentum_transfer', 'MomentumTransfer'), (_K + 'heat_transfer', 'HeatTransfer'))),
    f'{_BS}:BlendingScope.refuseDispersed BlendingScope.refuseSegregated '
    '_refuseDispersed_ff0791 _refuseSegregated_ff0791',
    register_ids=('T9-O2', 'FF-0791'))
# FF-0791: the granular-default refusals (a Linear blending left as the untouched default becomes Continuous
# with a granular phase, so a model filed under a non-continuous key would be dropped by v13) answer here
# at save as well, with the writer's own text: the reason and the remedy (choose the Blending model
# explicitly on Setup > Models > Multiphase, or remove the model).

_PE = 'foamflow/openfoam/constant/phase_properties_euler.py'
PHASE_PROPERTIES_EULER = _writer_rule(
    'U-O2-PHASE-PROPERTIES-EULER', ('models.multiphase.save',),
    _builder(((_K + 'phase_properties_euler', 'PhasePropertiesEuler'),)),
    f'{_PE}:PhasePropertiesEuler._build_phase_dict PhasePropertiesEuler._check_size_group_order '
    'PhasePropertiesEuler._pbe_stack_to_of')

# batch 6: a phase's laminar stress model (Maxwell / Giesekus / PTT) with a relaxation time that is not
# positive: Maxwell.C:98 divides by lambda. The VoF adapter's PhaseMomentumTransport builds it (and the
# single-phase stress helper it extends).
_PM = 'foamflow/openfoam/constant/phase_momentum_transport.py'
_phase_momentum = _builder(((_K + 'phase_momentum_transport', 'PhaseMomentumTransport'),))
PHASE_STRESS = _writer_rule(
    'U-O2-PHASE-STRESS', ('materials.material.set',), _phase_momentum,
    f'{_PM}:_refuse_nonpositive_lambda')
_SS = 'foamflow/openfoam/v13/single_phase_stress.py'
SINGLE_PHASE_STRESS = _writer_rule(
    'U-O2-SINGLE-PHASE-STRESS', ('materials.material.set',),
    # single phase: MomentumTransport._constructLaminarProperties -> apply_stress_model -> _extend_flat
    _builder(((_K + 'momentum_transport', 'MomentumTransport'),
              (_K + 'phase_momentum_transport', 'PhaseMomentumTransport'))),
    f'{_SS}:_extend_flat')

# batch 7: film. Dripping ejection needs a parcelDistribution (dripping.C:60-66 looks it up, no default).
_FF = 'foamflow/openfoam/constant/fv_models_film.py'
FILM_FV_MODELS = _writer_rule(
    'U-O2-FILM-FV-MODELS', ('models.film.save',),
    _builder(((_K + 'fv_models_film', 'FvModelsFilm'),)),
    f'{_FF}:FvModelsFilm._ejection')


# batch 8: MRF. A Multiple Reference Frame cell zone with the density-based solver: shockFluid builds no
# MRF (the zone would have no effect: applications/modules/shockFluid names no MRF, while
# applications/modules/isothermalFluid/isothermalFluid.C does); generation appends MRFProperties per region.
def _mrf_build(rname):
    from foamflow.openfoam.constant.MRF_properties import MRFProperties
    MRFProperties(rname).build()


_MR = 'foamflow/openfoam/constant/MRF_properties.py'
MRF = _writer_rule(
    'U-O2-MRF', ('cell_zones.condition.set', 'general.settings.set',
                 'models.solver_algorithm.save'), _mrf_build,     # FF-0859: density_based switch
    f'{_MR}:MRFProperties.build')

# batch 9: boundary field writers. The pressure writer: a total-pressure table whose times and values do
# not pair up or whose times do not increase (Table.C:58-78); a kinematic pressure (p/rho) with a material
# density that is not a positive constant. The temperature writer: an external-temperature qr field the
# radiation model does not create (externalTemperature reads it from the registry).
_PB = 'foamflow/openfoam/boundary_conditions/p.py'
PRESSURE_FIELD = _writer_rule(
    'U-O2-PRESSURE-FIELD', ('boundary.fields.set', 'boundary.window.save', 'materials.material.set'),
    _builder((('foamflow.openfoam.boundary_conditions.p', 'P'),), fields=True),
    f'{_PB}:_refuseBadTable _kinematicDensity')
_GT = 'foamflow/openfoam/boundary_conditions/gbcs_thermal.py'
QR_FIELD = _writer_rule(
    'U-O2-QR-FIELD', ('boundary.window.save', 'models.radiation.save', 'boundary.wall.set'),   # FF-0858: wall.set
    _without_solar_flux(_builder((('foamflow.openfoam.boundary_conditions.t', 'T'),), fields=True)),  # FF-0923
    f'{_GT}:_requireQrField')

# The k writer: a turbulence intensity outside 0-100 % (turbulentIntensityKineticEnergyInletFvPatchScalarField.C:48-56,
# FatalError outside a fraction 0-1). The boundary dialogs check the range; a window's raw store steps reach the
# store without it, so boundary.window.save judges the writer's build.
_KB = 'foamflow/openfoam/boundary_conditions/k.py'
TURBULENT_INTENSITY = _writer_rule(
    'U-O2-TURBULENT-INTENSITY', ('boundary.window.save',),
    _builder((('foamflow.openfoam.boundary_conditions.k', 'K'),), fields=True),
    f'{_KB}:_intensityChecked')


MIGRATED_FAMILIES = {
    'U-O2-MATERIAL-EXTRAS': ('materials.material.set', _MX),
    'U-O2-CLOUD-PROPERTIES': ('models.dpm.save', _CP),
    'U-O2-RADIATION-RAW': ('models.radiation.save', _RP),
    'U-O2-MOMENTUM-TRANSPORT': ('models.turbulence.save', _MT),
    'U-O2-THERMOPHYSICAL-TRANSPORT': ('models.turbulence.save', _TT),
    'U-O2-PHASE-THERMO-TRANSPORT': ('models.multiphase.save', _TP),
    'U-O2-BLENDING-SCOPE': ('models.multiphase.save', _BS),
    'U-O2-PHASE-PROPERTIES-EULER': ('models.multiphase.save', _PE),
    'U-O2-PHASE-STRESS': ('materials.material.set', _PM),
    'U-O2-SINGLE-PHASE-STRESS': ('materials.material.set', _SS),
    'U-O2-FILM-FV-MODELS': ('models.film.save', _FF),
    'U-O2-MRF': ('cell_zones.condition.set', _MR),
    'U-O2-PRESSURE-FIELD': ('boundary.fields.set', _PB),
    'U-O2-QR-FIELD': ('boundary.window.save', _GT),
    'U-O2-TURBULENT-INTENSITY': ('boundary.window.save', _KB),
}

__all__ = ['MATERIAL_EXTRAS', 'CLOUD_PROPERTIES', 'RADIATION_RAW', 'MOMENTUM_TRANSPORT', 'THERMOPHYSICAL_TRANSPORT',
           'PHASE_THERMO_TRANSPORT', 'BLENDING_SCOPE', 'PHASE_PROPERTIES_EULER', 'PHASE_STRESS',
           'SINGLE_PHASE_STRESS', 'FILM_FV_MODELS', 'MRF', 'PRESSURE_FIELD', 'QR_FIELD',
           'TURBULENT_INTENSITY', 'MIGRATED_FAMILIES']


# ---- GW6W-FX6 (2026-12-09, guard C3): NEW-L9-3 raises in the module-level _structured_transport -------------------
# AB1.C2-FIX round 2 F2 replaced ThermophysicalTransportPhase._structured_transport at the tail of
# thermophysical_transport_phase.py with a module function of the same name that refuses Fourier / eddyDiffusivity on a
# multicomponent phase. This rule's probe already judges it at models.multiphase.save (raisers are (file, co_name),
# _source_raisers), so the operation refuses it before Generate; the source now names the function too, so the
# guard reads the coverage the probe has. Module tail: lines cited in the defect register stay where they are.
def _fx6_name_structured_transport():
    from dataclasses import replace
    from . import save_rules as _sr
    r = _sr._RULES[PHASE_THERMO_TRANSPORT.id]
    if '_structured_transport' not in r.source.split():
        _sr._RULES[r.id] = replace(r, source=r.source + ' _structured_transport')


_fx6_name_structured_transport()


# FF-1116v (R11.14 A2 boot): the probe's snapshot no longer deep-copies the whole store on every save of an
# owning operation (on the 3.8 M motorBike store a save froze the window ~0.4 s, most of it two serialisations
# and this copy). The bytes taken on entry are the snapshot: when the probe left the store unchanged (the
# common case) nothing is copied; when it changed it, the tree is rebuilt from those bytes (the same document
# the deep copy held: elements, text, tails, attributes, comments). Module tail: cited lines stay where they are.
class _store_untouched:      # noqa: F811
    """A writer's build may fill defaults into the store while it reads it; a probe must leave the store as it
    found it (the save keeps only what the operation wrote), so the tree is put back after the probe."""
    def __enter__(self):
        from foamflow.coredb import coredb
        self._db = coredb.CoreDB() if coredb.loaded() else None
        if self._db is not None:
            self._xml = self._db.getXmlString()
            self._count = self._db._configCount
        return self

    def __exit__(self, *exc):
        db = self._db
        if db is not None and db.getXmlString() != self._xml:
            from lxml import etree
            from foamflow.coredb.coredb import _reload_coredb_reader
            parser = etree.XMLParser(huge_tree=True)
            db._xmlTree = etree.fromstring(self._xml, parser).getroottree()
            db._configCount = self._count
            _reload_coredb_reader()
        return False
