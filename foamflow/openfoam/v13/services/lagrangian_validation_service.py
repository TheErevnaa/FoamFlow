# -*- coding: utf-8 -*-
from foamflow.base.model.DPM_model import DPMModelManager
from foamflow.coredb.models_db import ModelsDB
from foamflow.openfoam.v13.lagrangian_registry import LagrangianRegistry

class ValidationError(Exception):
    pass

class LagrangianValidationService:
    @staticmethod
    def validate_config() -> list[str]:
        errors = []
        props = DPMModelManager.properties()
        if not props.enabled:
            return errors

        reg = LagrangianRegistry()
        energy_on = ModelsDB.isEnergyModelOn()
        species_on = hasattr(ModelsDB, 'isSpeciesModelOn') and ModelsDB.isSpeciesModelOn()

        # 1. Cloud-level validations
        for cloud in props.clouds:
            c_type = cloud.cloud_type
            supported_models = reg.get_supported_models(c_type)

            # Energy and species dependency: one rule (energy_species_messages, end of
            # this file), also run by models.dpm.save so the refusal comes at save
            # with its reason and fix (T8-S5 P-RF1), not only here at generation.
            errors.extend(energy_species_messages(cloud, supported_models, energy_on, species_on))
            # (c_type above stays for the supported-model lookup)
            # (the GUI dialog's OK runs models.dpm.save, so the GUI and the API
            # refuse the same clouds)

            # Carrier Region check. A single-region case stores its default
            # region with an EMPTY name (''), while DEFAULT_REGION_NAME is
            # 'region0' and an empty <carrierRegion/> element parses to None —
            # so normalize all three to the canonical default before comparing,
            # otherwise every single-region DPM/cloud case fails validation.
            from foamflow.coredb.coredb_reader import CoreDBReader
            from foamflow.coredb.region_db import DEFAULT_REGION_NAME
            carrier = cloud.carrier_region or DEFAULT_REGION_NAME
            regions = [r or DEFAULT_REGION_NAME for r in CoreDBReader().getRegions()]
            if carrier not in regions:
                errors.append(f"Cloud '{cloud.name}' references carrier region '{cloud.carrier_region}' which does not exist.")

            # Raw override targets check
            for block in cloud.raw_blocks:
                if reg.is_forbidden_target(block.target_file):
                    errors.append(f"Cloud '{cloud.name}' contains a forbidden raw override targeting legacy file '{block.target_file}'.")

        # 2. Solver-level compatibility validations
        resolved_solver = ModelsDB.getResolvedSolverModule() if hasattr(ModelsDB, 'getResolvedSolverModule') else None
        if not resolved_solver:
            # Fallback check on solver executable/name
            from foamflow.openfoam.solver import findSolver
            try:
                solver = findSolver()
                resolved_solver = getattr(solver, 'solver_module', None)
            except Exception:
                pass

        # incompressibleFluid / isothermalFluid take a legacy cloud either way:
        # the clouds fvModel "adds any number of Lagrangian clouds to any
        # single-phase solver", an incompressible carrier's density read from
        # constant/physicalProperties (v13 src/lagrangian/parcel/fvModels/
        # clouds/clouds.H), and the incompressibleFluid tutorial
        # mixerVesselHorizontal2DParticles carries a collidingCloud. The old
        # one-way-only and kinematic-only rules refused both (GG-798, GG-362,
        # GG-363, GG-368, GG-369); a thermal cloud is still refused above when
        # energy is off. resolved_solver stays for the rules below.

        # 3. v13 Lagrangian cross-file invariants. Each is a FatalError at run
        # time that no single-file writer can catch on its own.
        for cloud in props.clouds:
            if getattr(cloud, 'framework', '') != 'v13Lagrangian':
                continue
            models = {n: s for n, s in (cloud.lagrangian_models or {}).items()
                      if isinstance(s, dict)}
            if not models:
                errors.append(f"Cloud '{cloud.name}' has no Lagrangian models, so it "
                              f"would construct but never inject a parcel.")
            types = [s.get('type') for s in models.values()]

            # A field's `sources` key indexes the model list by name
            # (CloudStateField.C:85), so an unknown key aborts the run.
            for fdata in (cloud.fields or []):
                for entry in (getattr(fdata, 'source_entries', None) or []):
                    model = entry.get('model')
                    if model and model not in models:
                        errors.append(
                            f"Cloud '{cloud.name}' field '{fdata.name}' takes its "
                            f"source from '{model}', which is not one of its "
                            f"Lagrangian models ({', '.join(sorted(models)) or 'none'}).")

            # FA-RP2-7: every injected parcel takes each of its fields from
            # that field's `sources` entry for the injection model
            # (LagrangianMesh.C:632 `sources()[injection.name()]`,
            # LagrangianFieldSource.C:333), so a missing row aborts the run.
            from foamflow.openfoam.lagrangian.v13_writers import required_fields_for
            _inj_types = {m.get('keyword') for m in reg.get_v13_models('injection')}
            _by_field = {f.name: {str(e.get('model', '')).strip()
                                  for e in (getattr(f, 'source_entries', None) or [])}
                         for f in (cloud.fields or [])}
            for _mname, _spec in models.items():
                if _spec.get('type') not in _inj_types:
                    continue
                for _fname in required_fields_for(cloud.cloud_type):
                    if _mname not in _by_field.get(_fname, set()):
                        errors.append(
                            f"Cloud '{cloud.name}' field '{_fname}' has no source "
                            f"for injection model '{_mname}'.")
            # A `mass` source reads clouds::massive::m (massLagrangianScalar
            # FieldSource.C:60-67), which a kinematic cloud does not have.
            if reg.v13_needs_rho_by_rhoc(cloud.cloud_type):
                for fdata in (cloud.fields or []):
                    for entry in (getattr(fdata, 'source_entries', None) or []):
                        if entry.get('type') == 'mass':
                            errors.append(
                                f"Cloud '{cloud.name}' field '{fdata.name}' uses the mass "
                                f"source, but a {cloud.cloud_type} has no parcel mass.")

            # turbulentDispersion::postConstruct() aborts on zero or more than
            # one drag model in the same dictionary.
            if 'turbulentDispersion' in types:
                drags = [t for t in types if t and 'Drag' in t]
                if len(drags) != 1:
                    errors.append(
                        f"Cloud '{cloud.name}' uses turbulentDispersion, which "
                        f"requires exactly one drag model; it has {len(drags)}.")

            # The `gravity` model reads constant/g (gravity.C:57). No check is
            # needed: CaseGenerator appends G() unconditionally, so the file is
            # always present.

            # A kinematic cloud has no parcel mass and cannot start without the
            # density ratio; a massive cloud must not carry one.
            needs = reg.v13_needs_rho_by_rhoc(cloud.cloud_type)
            has = 'rhoByRhoc' in (cloud.physical_properties or {})
            if needs and not has:
                errors.append(f"Cloud '{cloud.name}' is a {cloud.cloud_type} and "
                              f"requires a density ratio (rhoByRhoc).")
            elif resolved_solver == "fluid":
                # Supports thermodynamic clouds
                pass

        return errors


# ---- T8-S5 (2026-11-23): cloud rules shared by models.dpm.save and generation ----------------------
# Appended so no cited line above moves. Each rule returns (cloud index, field path, code, message); the
# message states the reason and what makes the cloud accepted. models.dpm.save runs them on the model it
# is about to keep (the command rolls back on a refusal), generation runs them on the stored model
# (validate_config below), so the GUI dialog (whose OK calls models.dpm.save) and the API refuse alike.

V13_FRAMEWORK = 'v13Lagrangian'
INCOMPRESSIBLE_CARRIER = 'incompressibleFluid'


def energy_species_messages(cloud, supported_models, energy_on, species_on) -> list:
    """P-RF1: the cloud energy / species dependency (validate_config's rule, also run at save)."""
    out = []
    c_type = cloud.cloud_type
    if ("heatTransfer" in supported_models or c_type in ("thermodynamicParcel", "reactingParcel", "reactingMulticomponentParcel")) and not energy_on:
        out.append(f"Cloud '{cloud.name}' utilizes heat transfer/thermodynamic options but Energy modeling is disabled. "
                   f"Switch Energy on (Setup > Models > Energy) or choose a cloud type without heat transfer.")
    if ("phaseChange" in supported_models or c_type in ("reactingParcel", "reactingMulticomponentParcel")) and not species_on:
        out.append(f"Cloud '{cloud.name}' utilizes phase change/reaction options but Species modeling is disabled. "
                   f"Switch Species on (Setup > Models > Species & Combustion) or choose a cloud type without "
                   f"phase change.")
    return out


def carrier_message(cloud, solver_module) -> str:
    """P1/P2: '' when the carrier solver module can carry this v13 Lagrangian cloud, else the refusal.

    OpenFOAM 13 src/Lagrangian/cloud/clouds:
    * particleCloud / parcelCloud (massive: particle.H:58, parcel.H:71 derive from coupledToFluid) read the
      carrier density from a `rho` field or a basicThermo (coupledToFluid.C:43-60, "Could not determine the
      carrier density"). incompressibleFluid has neither; tutorial fluid/stackPlume.
    * kinematicParticleCloud / kinematicParcelCloud (kinematicParticle.H:60, kinematicParcel.H:69 derive from
      coupledToIncompressibleFluid) bind the carrier viscosity once (coupledToIncompressibleFluid.C:99-101,
      a CarrierField over tnucVf_) and replace tnucVf_ every step when nu() is a temporary (updateNuc,
      .C:78-85). A thermo carrier's nu() is computed (fluidThermo.C:102-105, mu()/rho()), so the bound
      field is freed and calcNuc crashes (sigSegv/sigFpe). Only incompressibleFluid's constant viscosity
      returns a stored field (constantViscosityModel.H:85-88); tutorial incompressibleFluid/TJunction.
    """
    if getattr(cloud, 'framework', '') != V13_FRAMEWORK or not solver_module:
        return ''
    from foamflow.openfoam.v13.lagrangian_registry import LagrangianRegistry
    reg = LagrangianRegistry()
    if cloud.cloud_type not in reg.get_v13_cloud_types():
        return ''
    if reg.v13_needs_rho_by_rhoc(cloud.cloud_type):
        if solver_module != INCOMPRESSIBLE_CARRIER:
            return (f"Cloud '{cloud.name}' is a {cloud.cloud_type}, which OpenFOAM 13 couples only to an "
                    f"incompressibleFluid carrier (it keeps the carrier's constant viscosity field); on this "
                    f"case's {solver_module} carrier the viscosity is recomputed every step and the solver "
                    f"crashes. Choose particleCloud or parcelCloud, or make the flow incompressible with "
                    f"energy off.")
        return ''
    if solver_module == INCOMPRESSIBLE_CARRIER:
        return (f"Cloud '{cloud.name}' is a {cloud.cloud_type} (massive), which reads the carrier density; an "
                f"incompressibleFluid carrier has no density field, so OpenFOAM 13 stops with 'Could not "
                f"determine the carrier density'. Choose kinematicParticleCloud or kinematicParcelCloud, or "
                f"switch Energy on or make the flow compressible.")
    return ''


def _blank(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def missing_required_coefficients(cloud) -> list:
    """P3: (model name, model type, coefficient) of every coefficient the options yaml marks `required: true`
    that the cloud's v13 Lagrangian model leaves blank or absent. A `show_if` coefficient is required only
    when its keyword set is the chosen one (the selector is not stored: the chosen option is the one whose
    keywords are present, else the selector's default), as the dialog's coefficient form shows it."""
    if getattr(cloud, 'framework', '') != V13_FRAMEWORK:
        return []
    from foamflow.openfoam.v13.lagrangian_registry import LagrangianRegistry
    reg = LagrangianRegistry()
    out = []
    for name, spec in (cloud.lagrangian_models or {}).items():
        if not isinstance(spec, dict) or not spec.get('type'):
            continue
        coeffs = reg.get_v13_model(spec['type']).get('coefficients') or {}
        chosen = {}
        for sel, info in coeffs.items():
            if not (isinstance(info, dict) and info.get('selector')):
                continue
            pick = spec.get(sel)
            if _blank(pick):
                pick = info.get('default')
                for option in info.get('values') or ():
                    if any(not _blank(spec.get(k)) for k, o in coeffs.items()
                           if isinstance(o, dict) and option in ((o.get('show_if') or {}).get(sel) or ())):
                        pick = option
                        break
            chosen[sel] = str(pick)
        for key, info in coeffs.items():
            if not (isinstance(info, dict) and info.get('required')):
                continue
            cond = info.get('show_if') or {}
            if any(chosen.get(sel) not in [str(v) for v in values] for sel, values in cond.items()):
                continue
            if _blank(spec.get(key)):
                out.append((name, spec['type'], key))
    return out


def legacy_liquid_message(cloud) -> str:
    """P4: a legacy thermo cloud on a carrier that is not a species mixture names its liquids in the
    carrier physicalProperties `liquids` (parcelThermo.C:37-42), either as an OpenFOAM liquidProperties
    class (bare keyword, tutorial cylinderVoF `liquids { H2O; }`) or as a full liquid block. A liquid that
    is neither cannot be written, so it is refused here instead of failing in the solver."""
    if getattr(cloud, 'framework', '') == V13_FRAMEWORK or cloud.cloud_type not in (
            'thermodynamicParcel', 'reactingParcel', 'reactingMulticomponentParcel', 'sprayParcel'):
        return ''
    try:
        from foamflow.base.material.material import MaterialType, Phase
        from foamflow.coredb.material_db import MaterialDB
        from foamflow.coredb.region_db import RegionDB
        from foamflow.openfoam.constant.thermophysical_properties import pureCarrierLiquidName
        rname = '' if cloud.carrier_region in (None, '', 'region0') else cloud.carrier_region
        if MaterialDB.getType(__import__('foamflow.openfoam.v13.vof_clouds', fromlist=['x']).cloud_carrier_mid(rname)) == MaterialType.MIXTURE:  # FF-0875: VoFClouds carrier
            return ''
        mids = [cloud.material_ref] if cloud.material_ref else []
        mids += [m.mid for m in (getattr(cloud, 'composition', None) or []) if m.mid]
        bad = [MaterialDB.getName(mid) for mid in dict.fromkeys(mids)
               if MaterialDB.getPhase(mid) == Phase.LIQUID and pureCarrierLiquidName(mid) is None]
    except Exception:
        return ''
    if not bad:
        return ''
    return (f"Cloud '{cloud.name}': liquid {', '.join(bad)} has no OpenFOAM 13 liquid properties (its "
            f"chemical formula is not an OpenFOAM liquid and no liquid property functions are stored), so "
            f"the carrier's liquids table cannot name it. Choose a liquid whose formula OpenFOAM knows "
            f"(for example H2O) or enter its liquid properties in Materials.")


def cloud_rule_errors(props, solver_module=None, energy_on=None, species_on=None,
                      with_energy_species=True) -> list:
    """(cloud index, field path, code, message) of every T8-S5 rule the particle model breaks."""
    from foamflow.openfoam.v13.lagrangian_registry import LagrangianRegistry
    if not getattr(props, 'enabled', False):
        return []
    reg = LagrangianRegistry()
    if energy_on is None:
        energy_on = ModelsDB.isEnergyModelOn()
    if species_on is None:
        species_on = ModelsDB.isSpeciesModelOn()
    out = []
    for i, cloud in enumerate(props.clouds or []):
        if with_energy_species:
            for m in energy_species_messages(cloud, reg.get_supported_models(cloud.cloud_type),
                                             energy_on, species_on):
                out.append((i, f'properties.clouds[{i}].cloud_type', 'cross_field', m))
        m = carrier_message(cloud, solver_module)
        if m:
            out.append((i, f'properties.clouds[{i}].cloud_type', 'cross_field', m))
        m = legacy_liquid_message(cloud)
        if m:
            out.append((i, f'properties.clouds[{i}].composition', 'cross_field', m))
        for mname, mtype, key in missing_required_coefficients(cloud):
            out.append((i, f'properties.clouds[{i}].lagrangian_models.{mname}.{key}', 'empty',
                        f"Cloud '{cloud.name}': the {mtype} model '{mname}' needs '{key}', which OpenFOAM 13 "
                        f"reads with no default. Enter a value for '{key}'."))
    return out


def carrier_solver_module():
    """The single-region carrier's solver module, or None (multi-region, or no solver resolves)."""
    try:
        from foamflow.coredb.region_db import RegionDB
        if RegionDB.isMultiRegion():
            return None
        from foamflow.openfoam.solver import findSolver
        return getattr(findSolver(), 'solver_module', None)
    except Exception:
        return None


_validate_config_before_t8_s5 = LagrangianValidationService.validate_config


def _validate_config_t8_s5() -> list:
    errors = list(_validate_config_before_t8_s5())
    props = DPMModelManager.properties()
    if props.enabled:
        errors += [m for _i, _p, _c, m in cloud_rule_errors(props, carrier_solver_module(),
                                                            with_energy_species=False)]
    return errors


LagrangianValidationService.validate_config = staticmethod(_validate_config_t8_s5)


# T9 R1: system/Lagrangian/<cloud>/LagrangianSchemes `tracking` is read with no default
# (OpenFOAM 13 src/Lagrangian/cloud/cloud/cloud.C:538, lookup<word>("tracking")) and must be one
# of cloudTrackingNames {linear, parabolic} (cloud.C:504-505). No fallback is invented.
TRACKING_SCHEMES = ('linear', 'parabolic')


def tracking_message(cloud) -> str:
    """'' when the cloud's tracking scheme is one OpenFOAM 13 accepts, else the refusal text."""
    schemes = getattr(cloud, 'lagrangian_schemes', None) or {}
    solution = getattr(cloud, 'lagrangian_solution', None) or {}
    value = schemes.get('tracking') or solution.get('tracking') or ''
    if value in TRACKING_SCHEMES:
        return ''
    what = f"tracking scheme {value!r}" if value else 'no tracking scheme'
    return (f"Cloud '{getattr(cloud, 'name', '')}' has {what}. OpenFOAM 13 reads the cloud's tracking "
            f"scheme with no default and accepts only linear or parabolic. Choose linear or parabolic.")


_cloud_rule_errors_before_t9_r1 = cloud_rule_errors


def cloud_rule_errors(props, solver_module=None, energy_on=None, species_on=None,  # noqa: F811
                      with_energy_species=True) -> list:
    """The T8-S5 rules plus the T9 R1 tracking-scheme rule."""
    out = _cloud_rule_errors_before_t9_r1(props, solver_module, energy_on, species_on,
                                          with_energy_species)
    if not getattr(props, 'enabled', False):
        return out
    for i, cloud in enumerate(props.clouds or []):
        if getattr(cloud, 'framework', '') != 'v13Lagrangian':
            continue                # only a v13 Lagrangian cloud writes LagrangianSchemes
        m = tracking_message(cloud)
        if m:
            schemes = getattr(cloud, 'lagrangian_schemes', None) or {}
            out.append((i, f'properties.clouds[{i}].lagrangian_schemes.tracking',
                        'not_a_choice' if schemes.get('tracking') else 'empty', m))
    return out


# T9-W3: system/Lagrangian/<cloud>/LagrangianSchemes `ddtSchemes` has no built-in default: a
# missing entry with no `default` is a lookup error (OpenFOAM 13
# src/Lagrangian/Lagrangian/Lagrangian/LagrangianSchemes/LagrangianSchemes.C:221-229; the default
# starts empty, :249), and the run-time table holds Euler and CrankNicolson only
# (Euler_LagrangianDdtScheme.H:62, CrankNicolson_LagrangianDdtScheme.H:71). No Euler is invented.
DDT_SCHEMES = ('Euler', 'CrankNicolson')


def ddt_message(cloud) -> str:
    """'' when the cloud's ddt scheme is one OpenFOAM 13 builds for a Lagrangian cloud, else the
    refusal text."""
    schemes = getattr(cloud, 'lagrangian_schemes', None) or {}
    solution = getattr(cloud, 'lagrangian_solution', None) or {}
    value = schemes.get('ddt') or solution.get('ddt') or ''
    if value in DDT_SCHEMES:
        return ''
    what = f"ddt scheme {value!r}" if value else 'no ddt scheme'
    return (f"Cloud '{getattr(cloud, 'name', '')}' has {what}. OpenFOAM 13 reads a Lagrangian cloud's "
            f"ddt scheme with no default and builds only Euler or CrankNicolson "
            f"(LagrangianSchemes.C:221-229). Choose Euler or CrankNicolson.")


_cloud_rule_errors_before_t9_w3 = cloud_rule_errors


def cloud_rule_errors(props, solver_module=None, energy_on=None, species_on=None,  # noqa: F811
                      with_energy_species=True) -> list:
    """The T9 R1 rules plus the T9-W3 Lagrangian ddt-scheme rule."""
    out = _cloud_rule_errors_before_t9_w3(props, solver_module, energy_on, species_on,
                                          with_energy_species)
    if not getattr(props, 'enabled', False):
        return out
    for i, cloud in enumerate(props.clouds or []):
        if getattr(cloud, 'framework', '') != 'v13Lagrangian':
            continue                # only a v13 Lagrangian cloud writes LagrangianSchemes
        m = ddt_message(cloud)
        if m:
            schemes = getattr(cloud, 'lagrangian_schemes', None) or {}
            out.append((i, f'properties.clouds[{i}].lagrangian_schemes.ddt',
                        'not_a_choice' if schemes.get('ddt') else 'empty', m))
    return out


# T9-W3: the carrier verdict of a v13 Lagrangian cloud (P1/P2 above) is read from the v13 support
# table (kind cloud_type, rows v13_cloud:<type> per solver module; commands/models/v13_cloud_support),
# the decider models.dpm.offered also shows. The text above is kept where it names the crash; a pair
# only the table refuses says the table's reason (with its v13 citation).
_carrier_message_text_t8_s5 = carrier_message


def carrier_message(cloud, solver_module) -> str:  # noqa: F811
    """'' when the v13 support table accepts this v13 Lagrangian cloud type on the carrier module."""
    if getattr(cloud, 'framework', '') != V13_FRAMEWORK or not solver_module:
        return ''
    from foamflow.commands.models.v13_cloud_support import refusal
    why = refusal(cloud.cloud_type, V13_FRAMEWORK, solver_module)
    if not why:
        return ''
    return (_carrier_message_text_t8_s5(cloud, solver_module)
            or f"Cloud '{cloud.name}' is a {cloud.cloud_type}: {why}.")
