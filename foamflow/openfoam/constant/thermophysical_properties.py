#!/usr/bin/env python
# -*- coding: utf-8 -*-

import re; from foamflow.openfoam.generation_report import writer_fault

from foamflow.base.base import Function1Scalar
from foamflow.base.model.DPM_model import DPMModelManager
from foamflow.base.model.model import DPMParticleType
from foamflow.openfoam.dictionary_helper import DictionaryHelper
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.base.material.material import UNIVERSAL_GAS_CONSTANT, MaterialType, DensitySpecification, Phase, SpecificHeatSpecification, TransportSpecification
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB, FilmModel
# FF-0406 (owner decision 2026-11-20): energy-term writer removed; kept as a comment so later lines do not move.
from foamflow.coredb.reference_values_db import ReferenceValuesDB
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
from foamflow.openfoam.file_system import FileSystem


EQUATION_OF_STATES = {
    DensitySpecification.CONSTANT                   : 'rhoConst',
    DensitySpecification.PERFECT_GAS                : 'perfectGas',
    DensitySpecification.POLYNOMIAL                 : 'icoPolynomial',
    DensitySpecification.R_POLYNOMIAL               : 'rPolynomial',
    DensitySpecification.INCOMPRESSIBLE_PERFECT_GAS : 'incompressiblePerfectGas',
    DensitySpecification.REAL_GAS_PENG_ROBINSON     : 'PengRobinsonGas',
    DensitySpecification.BOUSSINESQ                 : 'Boussinesq',
    DensitySpecification.PERFECT_FLUID              : 'perfectFluid',
    DensitySpecification.TABLE                      : 'rhoTabulated',   # v70, whole forTabulated set only
}


THERMO = {
    SpecificHeatSpecification.CONSTANT    : 'hConst',
    SpecificHeatSpecification.POLYNOMIAL  : 'hPolynomial',
    SpecificHeatSpecification.JANAF       : 'janaf',
    SpecificHeatSpecification.TABLE       : 'hTabulated',   # v70, whole forTabulated set only
}


TRANSPORT_FLUID = {
    TransportSpecification.CONSTANT         : 'const',
    TransportSpecification.SUTHERLAND       : 'sutherland',
    TransportSpecification.POLYNOMIAL       : 'polynomial',
    TransportSpecification.CROSS_POWER_LAW  : 'cross',
    TransportSpecification.HERSCHEL_BULKLEY : 'herschelBulkley',
    TransportSpecification.BIRD_CARREAU     : 'carreau',
    TransportSpecification.POWER_LAW        : 'nonNewtonianPowerLaw',
    TransportSpecification.TABLE            : 'tabulated',
}


TRANSPORT_SOLID = {
    TransportSpecification.CONSTANT         : 'constIsoSolid',
    TransportSpecification.POLYNOMIAL       : 'polynomialSolid',
    TransportSpecification.TABLE            : 'tabulatedSolid',
}


# OpenFOAM ships native liquidProperties classes (NSRDS-fitted rho, pv, hl, Cp,
# h(T), mu, kappa, sigma). When a droplet liquid's specie name matches one of
# these, the SLGThermo liquids{} block should select it by bare keyword
# (e.g. "H2O;") exactly as the multicomponentFluid tutorials do — the built-in
# carries the h(T) enthalpy Function1 the reacting-parcel thermo requires
# ("Required function h ... is not defined"), which a generic "type liquid { … }"
# dict of scalar constants cannot reproduce. Names from
# OpenFOAM-13/src/thermophysicalModels/thermophysicalProperties/liquidProperties.
BUILTIN_LIQUID_CLASSES = frozenset({
    'Ar', 'C10H22', 'C12H26', 'C13H28', 'C14H30', 'C16H34', 'C2H5OH', 'C2H6',
    'C2H6O', 'C3H6O', 'C3H8', 'C4H10O', 'C6H14', 'C6H6', 'C7H16', 'C7H8',
    'C8H10', 'C8H18', 'C9H20', 'CH3OH', 'CH4N2O', 'H2O', 'IC8H18', 'IDEA',
    'MB', 'N2', 'NH3', 'aC10H7CH3', 'bC10H7CH3', 'iC3H8O', 'nC3H8O',  # MOD-019
})


def _getEnthalpyValue(mid: str):
    db = CoreDBReader()
    xpath = MaterialDB.getXPath(mid)

    h0 = float(db.getValue(xpath + '/standardStateEnthalpy'))
    T0 = float(db.getValue(xpath + '/referenceTemperature'))
    spec = SpecificHeatSpecification(db.getValue(xpath + '/specificHeat/specification'))

    if spec == SpecificHeatSpecification.CONSTANT:
        Cp = float(db.getValue(xpath + '/specificHeat/constant'))

        return ('polynomial', [
            [h0 - Cp * T0, 0],
            [Cp, 1]
        ])

    elif spec == SpecificHeatSpecification.POLYNOMIAL:
        # Integration of polynomial: ∫(a_n * T^n) dT = a_n/(n+1) * T^(n+1)
        # H(T) = h0 + ∫(T0 to T) Cp(T) dT
        #      = h0 + [a0*T + a1*T^2/2 + a2*T^3/3 + ... + a7*T^8/8]
        #          - [a0*T0 + a1*T0^2/2 + a2*T0^3/3 + ... + a7*T0^8/8]

        coeffs = [float(a) for a in db.getValue(xpath + '/specificHeat/polynomial').split()]
        b = [(a / (i + 1), i + 1) for i, a in enumerate(coeffs) if a != 0]
        b0 = h0 - sum(n * (T0 ** e) for n, e in b)

        return ('polynomial', [[b0, 0]] + [[n, e] for n, e in b])

    else:
        return ('constant', '0')


def _constructFluid(rname: str, mid: str = None, energy: str = None):
    db = CoreDBReader()
    if mid is None:
        mid = RegionDB.getMaterial(rname)
    materialType = MaterialDB.getType(mid)
    path = MaterialDB.getXPath(mid)

    # OpenFOAM native liquidProperties package (opt-in via thermoType/properties ==
    # 'liquid'): a primary-region liquid whose specie has a built-in liquidProperties
    # class (H2O, C7H16, ...) is authored as the compact `properties liquid; mixture
    # { <specie>; }` form, letting OpenFOAM use its NSRDS rho/mu/Cp/h(T) correlations
    # instead of our hand-rolled constant coefficients (squareBendLiq etc.). Gated on
    # the explicit opt-in + a built-in class, so ordinary liquid materials that use
    # explicit rhoConst/eConst coefficients are unaffected.
    if (writesLiquidThermo(mid, db)  # FF-0073: the dialog asks this too
            and db.exists(path + '/thermoType/properties')
            and db.getValue(path + '/thermoType/properties') == 'liquid'):
        # OpenFOAM's liquidProperties classes are keyed by chemical formula (H2O, …).
        specie = db.getValue(path + '/chemicalFormula') if db.exists(path + '/chemicalFormula') else ''
        if specie in BUILTIN_LIQUID_CLASSES or _writesGenericLiquidThermo(mid, db):  # ML-6.6
            thermo_type = (db.getValue(path + '/thermoType/type')
                           if db.exists(path + '/thermoType/type') else None) or 'heRhoThermo'
            energy = energy or (db.getValue(path + '/thermoType/energy')
                                if db.exists(path + '/thermoType/energy') else None) or 'sensibleInternalEnergy'
            return {
                'thermoType': {
                    'type': thermo_type,
                    'mixture': 'pureMixture',
                    'properties': 'liquid',
                    'energy': energy,
                },
                'mixture': genericLiquidMixture(db, path, mid) or {specie: liquidOverrides(db, path) or None},  # MA-008, ML-6.6
            }

    tModel = TurbulenceModelsDB.getModel()
    transportSpec = TransportSpecification(db.getValue(path + '/transport/specification'))
    specificHeatSpec = SpecificHeatSpecification(db.getValue(path + '/specificHeat/specification'))
    # T8-S2 D6: the density law (equation of state) comes from one rule,
    # region_density_specification() at the end of this file, which the
    # energy-off physicalProperties branch (physical_properties.py) reads too,
    # so the equation of state no longer flips with the Energy switch.
    # The rule (moved there unchanged): the material's density specification;
    # under a compressible flow type a constant-density GAS is coerced to
    # perfectGas when the absolute pressure is physically meaningful
    # (> 1000 Pa). Liquids keep rhoConst -- coercing a liquid to perfectGas
    # makes its density pressure-dependent and gives rho~0 at low absolute
    # pressure (FPE in the Courant number). The same rho~0 FPE hits a GAS at
    # (near-)zero absolute operating pressure -- p=0 Euler tutorials
    # (mixerVessel2DMRF) run every phase rhoConst -- hence the pressure gate;
    # Euler writes keep the stored spec (LWB-112).
    # v13: the solver reads the EoS only from physicalProperties
    # thermoType.equationOfState (basicThermo.C:310).
    densitySpec = region_density_specification(db, mid)
    #
    #
    #
    #
    #
    #
    #
    #
    #

    thermo_type = db.getValue(path + '/thermoType/type') if db.exists(path + '/thermoType/type') else None
    thermo_energy = db.getValue(path + '/thermoType/energy') if db.exists(path + '/thermoType/energy') else None

    thermo = {
        'type': thermo_type or 'heRhoThermo',
        'mixture': 'pureMixture',
        'transport': ('const' if tModel == TurbulenceModel.INVISCID
                                 or transportSpec == TransportSpecification.CONSTANT
                                 or MaterialDB.isNonNewtonianSpecification(transportSpec)
                       else TRANSPORT_FLUID[transportSpec]),
        'thermo': THERMO[specificHeatSpec],
        'equationOfState': EQUATION_OF_STATES[densitySpec],
        'specie': 'specie',
        'energy': thermo_energy or 'sensibleEnthalpy'
    }

    if thermo_type is None:
        if _mrmp.region_compressible(rname):  # MRMP / FF-0841: a multiphase region's own module
            if not _mrmp.is_multiphase_region(rname):
                try:
                    from foamflow.openfoam.v13.adapters.base import gravity_enabled
                    is_buoyant = gravity_enabled()
                except Exception:
                    is_buoyant = True
                # hePsiThermo (psi-based) is only valid with a gas equation of
                # state. Rho-based equations of state (rhoConst liquids,
                # Boussinesq, polynomial, ...) and buoyant cases require
                # heRhoThermo.
                #
                # FF-0089. `incompressiblePerfectGas` stood in this list and is
                # instantiated in NEITHER table -- not hePsiThermo<pureMixture>
                # and not heRhoThermo<pureMixture>. Naming it here sent the one
                # equation of state that cannot be constructed at all down the
                # narrower of the two branches, so the case that resulted named
                # a psi type v13 has no entry for. Boussinesq is the other
                # pureMixture equation of state v13 does instantiate under
                # hePsiThermo; it is not added, because a Boussinesq case is
                # buoyant by construction and `is_buoyant` sends it to
                # heRhoThermo before this line is reached.
                psi_compatible = EQUATION_OF_STATES[densitySpec] in (
                    'perfectGas',)
                if is_buoyant or not psi_compatible:
                    thermo['type'] = 'heRhoThermo'
                else:
                    thermo['type'] = 'hePsiThermo'

    # Caller-forced energy variable (e.g. compressibleVoF phases are
    # internal-energy based). Setting it HERE — before the thermo-model
    # reconciliation and the Cp/Cv-keyed thermodynamics build below — keeps
    # the whole dictionary consistent (eConst + a properly converted Cv),
    # instead of a downstream rename of thermoType only.
    if energy:
        thermo['energy'] = energy
    elif thermo_energy is None:
        if db.getValue(GeneralDB.GENERAL_XPATH + '/solverAlgorithm') == 'density_based':
            thermo['energy'] = 'sensibleInternalEnergy'

    # Keep the specific-heat thermo model paired with the energy variable.
    # Internal-energy formulations (eConst/ePolynomial) read Cv; enthalpy
    # formulations (hConst/hPolynomial) read Cp. _mixtureThermodynamics emits
    # Cv vs Cp from the same energy type, so any mismatch here makes OpenFOAM
    # look up a coefficient (Cp/Cv) that was never written ("keyword Cp is
    # undefined in ...thermodynamics"). Reconcile unconditionally — not only
    # when the energy was defaulted for a density_based solver — so a
    # pressure-based case carrying energy=sensibleInternalEnergy still pairs
    # hConst -> eConst. janaf is energy-agnostic and is left unchanged.
    if _energy_is_internal(thermo['energy']):  # GAP-V02-11: absoluteInternalEnergy too
        thermo['thermo'] = {
            'hConst': 'eConst',
            'hPolynomial': 'ePolynomial',
        }.get(thermo['thermo'], thermo['thermo'])
    else:
        thermo['thermo'] = {
            'eConst': 'hConst',
            'ePolynomial': 'hPolynomial',
        }.get(thermo['thermo'], thermo['thermo'])

    if materialType == MaterialType.MIXTURE:
        # multicomponent transport-averaging model — per-case (e.g. counterFlowFlame
        # uses coefficientWilkeMulticomponentMixture, smallPoolFire/reverseBurner use
        # the plain multicomponentMixture). Backward-compatible default when unset.
        mixture_model = 'multicomponentMixture'
        if db.exists(path + '/mixture/transportModel'):
            mixture_model = db.getValue(path + '/mixture/transportModel') or 'multicomponentMixture'
        thermo['mixture'] = mixture_model

        data = {
            'thermoType': thermo,
            'species': [],
            'defaultSpecie': _defaultSpecieInSpecies(mid, db.getValue(path + '/mixture/primarySpecie'))  # v13 keyword; MaterialDB.getOpenfoamName when that name is listed (LWB-056)
        }

        for specie, name in MaterialDB.getSpecies(mid).items():
            spath = MaterialDB.getXPath(specie)

            data['species'].append(name)
            data[name] = {
                'thermodynamics': _mixtureThermodynamics(specificHeatSpec, db, spath, thermo['energy'], densitySpec),
                'transport': _mixtureTransport(tModel, transportSpec, db, spath),
                'specie': _mixtureSpecie(db, spath), **elementsEntry(db, spath)  # GG-173/GG-329
            }
            if eos := _mixtureEquationOfState(densitySpec, db, spath):
                data[name]['equationOfState'] = eos
            # FA-RD-18: no per-specie Dm; v13 reads Dm only in the Fickian
            # transport coeffs (Fickian.C:177).

        # Single-step combustion models (infinitelyFastChemistry, diffusion, FSD)
        # read a top-level ``fuel`` specie from the thermo dictionary; without it
        # the solver aborts with "keyword fuel is undefined in physicalProperties"
        # once the combustion model is constructed.
        if fuel := _combustionFuelSpecie(data['species']):
            data['fuel'] = fuel

        return data
    elif materialType == MaterialType.NONMIXTURE:
        mix = {
            'thermodynamics': _mixtureThermodynamics(specificHeatSpec, db, path, thermo['energy'], densitySpec),
            'transport': _mixtureTransport(tModel, transportSpec, db, path),
            'specie': _mixtureSpecie(db, path)
        }
        if eos := _mixtureEquationOfState(densitySpec, db, path):
            mix['equationOfState'] = eos

        return {
            'thermoType': thermo,
            'mixture': {key: value for key, value in mix.items() if value}
        }
    else:
        raise AssertionError


def _combustionFuelSpecie(species_names: list):
    """Fuel specie for single-step combustion models, or None.

    infinitelyFastChemistry / diffusion / FSD are singleStepCombustion models
    that read a top-level ``fuel`` keyword from physicalProperties to identify
    the fuel specie. Finite-rate (ODE) chemistry models (laminar, PaSR, EDC)
    integrate every reaction explicitly and need no single ``fuel``; premixed
    XiFluid uses a different thermo path entirely. The fuel is taken as the first
    reactant of the configured single reaction that is one of the mixture's
    species (e.g. "CH4 + 2O2 + 7.5N2 = ..." -> CH4).
    """
    from foamflow.coredb.combustion_model_db import CombustionModelDB, CombustionModel
    from foamflow.openfoam.v13 import combustion_registry as cr
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB

    model = CombustionModelDB.getCombustionModel()
    if model in (CombustionModel.OFF, CombustionModel.PREMIXED):
        return None
    effective = cr.effective_combustion_model(model.value)
    if cr.CombustionRegistry.instance().uses_chemistry(effective):
        return None
    # FA-RD-8: FSD reads this fuel (singleStepCombustion.C:140) and its
    # FSDCoeffs fuel (reactionRateFlameArea.C:49); the FSD page's fuel names
    model = CombustionModel.FSD if effective == CombustionModel.FSD.value else model  # both, so when it is a mixture specie it wins over the reaction's; FF-0891: an FSD child of zoneCombustion too
    if model == CombustionModel.FSD:
        try:
            fsd_fuel = (CoreDBReader().getValue('/models/combustionModels/fsd/fuel') or '').strip()
        except Exception:
            fsd_fuel = ''
        if fsd_fuel in species_names:
            return fsd_fuel

    mech = SpeciesCombustionModelDB.getReactionMechanismParams()
    equation = mech.get('singleReactionEquation', '') or ''
    if '=' not in (equation := _single_step_equation(mech)):  # RX2-001
        return None
    reactants = equation.split('=', 1)[0]
    for term in reactants.split('+'):
        specie = re.sub(r'^[\s\d.]+', '', term.strip()).split('^', 1)[0].strip()  # coeff, ^order: specieCoeffs.C:51-65
        if specie in species_names:
            return specie
    return None


def _mixtureEquationOfState(spec, db, path):
    if spec == DensitySpecification.TABLE:  # v70 rhoTabulated: `rho` as a UniformTable (rhoTabulated.C:43)
        return _tableBlock(db, path, 'equationOfState')
    data = None

    if spec == DensitySpecification.CONSTANT:
        rho = db.getValue(path + '/density/constant')
        data = {
            'rho': rho
        }
    elif spec == DensitySpecification.PERFECT_GAS:
        data = None
    elif spec == DensitySpecification.POLYNOMIAL:
        rhoCoeffs: list[float] = [0] * 8  # To make sure that rhoCoeffs has length of 8
        for i, n in enumerate(db.getValue(path + '/density/polynomial').split()):
            rhoCoeffs[i] = float(n)
        data = {
            'rhoCoeffs<8>': rhoCoeffs
        }
    elif spec == DensitySpecification.R_POLYNOMIAL:
        data = {
            'C': _r_polynomial_c(db, path)
        }
    elif spec == DensitySpecification.INCOMPRESSIBLE_PERFECT_GAS:
        referencePressure = float(db.getValue(ReferenceValuesDB.REFERENCE_VALUES_XPATH + '/pressure'))
        operatingPressure = float(db.getValue(GeneralDB.OPERATING_CONDITIONS_XPATH + '/pressure'))
        data = {
            'pRef': referencePressure + operatingPressure
        }
    elif spec == DensitySpecification.REAL_GAS_PENG_ROBINSON:
        data = {
            'Tc': db.getValue(path + '/criticalTemperature'),
            'Vc': _rg2_6_vc_per_kmol(db, path),  # FA-RG2-6: m3/kg stored, m3/kmol read
            'Pc': db.getValue(path + '/criticalPressure'),
            'omega': db.getValue(path + '/acentricFactor'),
        }
    elif spec == DensitySpecification.BOUSSINESQ:
        data = {
            'rho0': db.getValue(path + '/density/boussinesq/rho0'),
            'T0': db.getValue(path + '/density/boussinesq/T0'),
            'beta': db.getValue(path + '/density/boussinesq/beta')
        }
    elif spec == DensitySpecification.PERFECT_FLUID:
        rho0 = float(db.getValue(path + '/density/perfectFluid/rho0'))
        data = {
            'rho0': rho0,
            'R': 1 / (rho0
                      * float(db.getValue(path + '/density/perfectFluid/T'))
                      * float(db.getValue(path + '/density/perfectFluid/beta')))
        }

    return data


def _mixtureThermodynamics(specificHeatSpec, db, path, energy_type='sensibleEnthalpy', densitySpec=None):
    if specificHeatSpec == SpecificHeatSpecification.TABLE:  # v70 hTabulatedThermo: hf, sf, hs/Cp/Cv tables (hTabulatedThermo.C:39-70)
        return _tableBlock(db, path, 'thermodynamics')
    data = None
    hf = db.getValue(path + '/standardStateEnthalpy') if db.exists(path + '/standardStateEnthalpy') else '0'
    is_internal = _energy_is_internal(energy_type)  # GAP-V02-11

    if specificHeatSpec == SpecificHeatSpecification.CONSTANT:
        cp = db.getValue(path + '/specificHeat/constant')
        if is_internal:
            # eConst reads Cv, but the material DB stores Cp. With a perfect-gas
            # law the two differ by the specific gas constant (Cv = Cp - R/M);
            # writing the Cp value under the Cv key misscales e<->T by ~40% for
            # air and drives the energy solve to negative temperatures
            # (depthCharge2D/3D, compressibleVoF angledDuct). The equation of
            # state written decides, not the phase: v13 has Cp = Cv for constant
            # density, Boussinesq, ... (GW.7 PF-8, _cpMinusCv at the module tail).
            cv = cp
            try:
                if shift := _cpMinusCv(densitySpec, db, path):
                    cv = '%.15g' % (float(cp) - shift)
            except (LookupError, TypeError, ValueError, ZeroDivisionError):
                pass
            data = {
                'Cv': cv,
                'Hf': hf
            }
        else:
            data = {
                'Cp': cp,
                'Hf': hf
            }
    elif specificHeatSpec == SpecificHeatSpecification.POLYNOMIAL:
        cpCoeffs: list[float] = [0] * 8  # To make sure that cpCoeffs has length of 8
        for i, n in enumerate(db.getValue(path + '/specificHeat/polynomial').split()):
            cpCoeffs[i] = float(n)
        if is_internal:
            data = {
                'Hf': hf,
                'Sf': standardEntropy(db, path),  # MA-009
                'CvCoeffs<8>': _rl7_11_cv_coeffs(db, path, cpCoeffs, densitySpec)  # FA-RL7-11
            }
        else:
            data = {
                'Hf': hf,
                'Sf': standardEntropy(db, path),  # MA-009
                'CpCoeffs<8>': cpCoeffs
            }
    elif specificHeatSpec == SpecificHeatSpecification.JANAF:
        data = {
            'Tlow': db.getValue(path + '/specificHeat/janaf/lowTemperature'),
            'Thigh': db.getValue(path + '/specificHeat/janaf/highTemperature'),
            'Tcommon': db.getValue(path + '/specificHeat/janaf/commonTemperature'),
            'highCpCoeffs': db.getValue(path + '/specificHeat/janaf/highCoefficients').split(),
            'lowCpCoeffs': db.getValue(path + '/specificHeat/janaf/lowCoefficients').split()
        }

    return _withReferenceState(data, specificHeatSpec, db, path, is_internal)  # LWB-118


def _mixtureTransport(tModel, transportSpec, db, path):
    if transportSpec == TransportSpecification.TABLE:  # v70 tabulatedTransport: mu, kappa tables (tabulatedTransport.C:43-49); inviscid too, no `const` beside hTabulated
        return dict(_tableBlock(db, path, 'transport'))
    if tModel == TurbulenceModel.INVISCID:
        mu = 0.0
        pr = 0.7

        return {
            'mu': str(mu),
            'Pr': str(pr)
        }

    if transportSpec == TransportSpecification.CONSTANT:
        mu = float(db.getValue(path + '/transport/viscosity'))
        try:
            kk = float(db.getValue(path + '/transport/thermalConductivity'))
        except (ValueError, TypeError):
            kk = 0.0
        if mu == 0.0 or kk == 0.0:
            pr = 0.7
        else:
            cp = float(db.getValue(path + '/specificHeat/constant'))
            pr = cp * mu / kk

        return {
            'mu': str(mu),
            'Pr': str(explicitPrandtl(db, path) or pr)  # GG-177: a typed Pr wins
        }

    elif transportSpec == TransportSpecification.POLYNOMIAL:
        muCoeffs: list[float] = [0] * 8  # To make sure that muCoeffs has length of 8
        for i, n in enumerate(db.getValue(path + '/transport/polynomial/viscosity').split()):
            muCoeffs[i] = float(n)

        kkCoeffs: list[float] = [0] * 8  # To make sure that kkCoeffs has length of 8
        for i, n in enumerate(db.getValue(path + '/transport/polynomial/thermalConductivity').split()):
            kkCoeffs[i] = float(n)

        return {
            'muCoeffs<8>': muCoeffs,
            'kappaCoeffs<8>': kkCoeffs
        }

    elif transportSpec == TransportSpecification.SUTHERLAND:
        as_ = db.getValue(path + '/transport/sutherland/coefficient')
        ts  = db.getValue(path + '/transport/sutherland/temperature')
        # FA-RG2-5: OpenFOAM 13 sutherlandTransport reads only As and Ts
        # (src/thermophysicalModels/specie/transport/sutherland/
        # sutherlandTransport.C:44-53); kappa comes from the modified Eucken
        # relation, so sutherlandTransport never reads a Pr here.
        # FF-0989: smoluchowskiJumpT (shockFluid) is the one v13 reader of this Pr
        # (lookup, no default: smoluchowskiJumpTFvPatchScalarField.C:157-166). A typed
        # Pr is written; none is invented; a smoluchowskiJump wall without one refuses.
        pr = _sutherlandPr(db, path)

        return {
            'As': as_,
            'Ts': ts,
            **({'Pr': pr} if pr is not None else {}),  # FF-0989
        }

    rho = float(db.getValue(path + '/density/constant'))

    if transportSpec == TransportSpecification.CROSS_POWER_LAW:
        return {
            'mu': rho * float(db.getValue(path + '/transport/cross/zeroShearViscosity')),
            'Pr': _nonNewtonianPr(db, path, rho * float(db.getValue(path + '/transport/cross/zeroShearViscosity')))  # FA-A03-1
        }

    if transportSpec == TransportSpecification.HERSCHEL_BULKLEY:
        return {
            'mu': rho * float(db.getValue(path + '/transport/herschelBulkley/zeroShearViscosity')),
            'Pr': _nonNewtonianPr(db, path, rho * float(db.getValue(path + '/transport/herschelBulkley/zeroShearViscosity')))  # FA-A03-1
        }

    if transportSpec == TransportSpecification.BIRD_CARREAU:
        return {
            'mu': rho * float(db.getValue(path + '/transport/carreau/zeroShearViscosity')),
            'Pr': _nonNewtonianPr(db, path, rho * float(db.getValue(path + '/transport/carreau/zeroShearViscosity')))  # FA-A03-1
        }

    if transportSpec == TransportSpecification.POWER_LAW:
        return {
            'mu': rho * float(db.getValue(path + '/transport/nonNewtonianPowerLaw/consistencyIndex')),
            'Pr': _nonNewtonianPr(db, path, rho * float(db.getValue(path + '/transport/nonNewtonianPowerLaw/consistencyIndex')))  # FA-A03-1
        }


def _mixtureSpecie(db, path):
    mw = db.getValue(path + '/molecularWeight') if db.exists(path + '/molecularWeight') else '28.96'
    return {
        'molWeight': mw,
    }


def _constructSolid(rname: str, mid: str = None):
    """Build the heSolidThermo dictionary for a solid material.

    Default: the region's assigned material (CHT solid regions). Pass ``mid``
    to build for a specific solid material instead — e.g. the virtual solid
    phase of a solidThermalEquilibrium fvModel (physicalProperties.<phase>).
    """
    db = CoreDBReader()
    if mid is None:
        mid = db.getValue(f'/regions/region[name="{rname}"]/material')
    path = f'/materials/material[@mid="{mid}"]'

    transportSpec = TransportSpecification(db.getValue(path + '/transport/specification'))
    specificHeatSpec = SpecificHeatSpecification(db.getValue(path + '/specificHeat/specification'))
    densitySpec = DensitySpecification(db.getValue(path + '/density/specification'))
    if (constSolid := constSolidThermoDict(db, path, densitySpec, specificHeatSpec, transportSpec)) is not None:  # MOD-014/015, MA-007
        return constSolid

    thermo_solid_map = {
        SpecificHeatSpecification.CONSTANT: 'eConst',
        SpecificHeatSpecification.POLYNOMIAL: 'ePolynomial',
    }
    thermo = {
        'type': 'heSolidThermo',
        'mixture': 'pureMixture',
        'transport': TRANSPORT_SOLID[transportSpec],
        'thermo': solidThermoName(db, path, specificHeatSpec),  # 6.4: janaf refused, table -> eIcoTabulated
        'equationOfState': EQUATION_OF_STATES[densitySpec],
        'specie': 'specie',
        'energy': 'sensibleInternalEnergy'
    }

    # PF-14: the molecular weight the Material window holds (specie.C:42 requires the keyword); 100 only while it is blank.
    mix = {'specie': {
        'molWeight': (db.getValue(path + '/molecularWeight') if db.exists(path + '/molecularWeight') else '') or 100}}

    hf = db.getValue(path + '/standardStateEnthalpy') if db.exists(path + '/standardStateEnthalpy') else '0'

    if specificHeatSpec == SpecificHeatSpecification.CONSTANT:
        cp = db.getValue(path + '/specificHeat/constant')
        # OpenFOAM v13 ``eConst`` solid thermo reads lowercase ``hf`` and
        # ``Cv`` only; ``Cp``/``Sf`` are not part of the eConst block and a
        # duplicated specific heat corrupts the energy reference (negative T0).
        mix['thermodynamics'] = {
            'hf': hf,
            'Cv': cp,
        }

    elif specificHeatSpec == SpecificHeatSpecification.POLYNOMIAL:
        cpCoeffs: list[float] = [0] * 8  # To make sure that cpCoeffs has length of 8
        for i, n in enumerate(db.getValue(path + '/specificHeat/polynomial').split()):
            cpCoeffs[i] = float(n)

        # ``ePolynomial`` reads lowercase ``hf``/``sf`` and a single
        # ``CvCoeffs<8>`` polynomial.
        mix['thermodynamics'] = {
            'hf': hf,
            'sf': standardEntropy(db, path),  # MA-009
            'CvCoeffs<8>': cpCoeffs
        }

    if transportSpec == TransportSpecification.CONSTANT:
        kk = db.getValue(path + '/transport/thermalConductivity')
        mix['transport'] = {
            'kappa': kk,
        }

    elif transportSpec == TransportSpecification.POLYNOMIAL:
        # FF-0090. An assignment of the bare name 'polynomial' into the
        # thermoType stood here and undid TRANSPORT_SOLID[transportSpec] two
        # lines above it. That bare name is the FLUID spelling; v13's solid
        # transports are all suffixed -- constIsoSolid, constAnisoSolid,
        # exponentialSolid, polynomialSolid, tabulatedSolid -- so the composed
        # heSolidThermo name could not be constructed and every CHT solid with
        # a polynomial thermal conductivity stopped the run at thermo
        # construction. Nothing in this branch reads the thermoType; only the
        # coefficients below belong here. Do not put the assignment back.
        kkCoeffs: list[float] = [0] * 8  # To make sure that kkCoeffs has length of 8
        for i, n in enumerate(db.getValue(path + '/transport/polynomial/thermalConductivity').split()):
            kkCoeffs[i] = float(n)

        mix['transport'] = {
            'kappaCoeffs<8>': kkCoeffs
        }

    if densitySpec == DensitySpecification.CONSTANT:
        rho = db.getValue(path + '/density/constant')
        mix['equationOfState'] = {
            'rho': rho
        }

    elif densitySpec == DensitySpecification.POLYNOMIAL:
        rhoCoeffs: list[float] = [0] * 8  # To make sure that rhoCoeffs has length of 8
        for i, n in enumerate(db.getValue(path + '/density/polynomial').split()):
            rhoCoeffs[i] = float(n)

        mix['equationOfState'] = {
            'rhoCoeffs<8>': rhoCoeffs
        }
    applySolidTables(db, path, specificHeatSpec, transportSpec, mix); applySolidVariants(db, path, thermo, mix)  # 6.3/6.4 tables; MOD-016
    return {
        'thermoType': thermo,
        'mixture': mix
    }


def _constructSLGThermo(rname: str, mid: str = None) -> dict:  # FF-0875: mid = the carrier (VoFClouds: carrierPhase)
    db = CoreDBReader()
    dictHelper = DictionaryHelper()

    data = {
        'liquids': {},
        'solids': {},
    }

    # Region property

    mid = mid or RegionDB.getMaterial(rname)
    if MaterialDB.getType(mid) != MaterialType.MIXTURE:  # Requirement for SLG Thermo
        return {}

    diffusivity = db.getValue(MaterialDB.getXPath(mid) + '/mixture/massDiffusivity')

    # Build species table to find a specie corresponding to liquids in the droplet
    species: dict[str, str] = {}  # {<chemicalFormula>: <specieName>}
    for specie, name in MaterialDB.getSpecies(mid).items():
        chemicalFormula = str(db.getValue(MaterialDB.getXPath(specie) + '/chemicalFormula'))
        species[chemicalFormula] = name

    for mid in DPMModelManager.dropletCompositionMaterials():
        phase = MaterialDB.getPhase(mid)
        xpath = MaterialDB.getXPath(mid)

        if phase == Phase.LIQUID:
            chemicalFormula = db.getValue(xpath + '/chemicalFormula')
            if chemicalFormula not in species:  # It should be in the fluid mixture
                continue

            name = species[chemicalFormula]  # use the name of corresponding specie in the fluid

            # Prefer OpenFOAM's native liquidProperties class when one exists for
            # this specie (bare "H2O;" keyword). The built-in provides the h(T)
            # Function1 the reacting-parcel thermo requires; our hand-rolled
            # generic block cannot, so it aborts with "Required function h ...".
            if name in BUILTIN_LIQUID_CLASSES and not hasGenericLiquid(db, xpath):  # ML-6.6: stored
                data['liquids'][name] = None  # liquidProperties Function1s win over the keyword
                continue

            rho = db.getValue(xpath + '/density/constant')       # support only constant spec for now
            cp  = db.getValue(xpath + '/specificHeat/constant')  # support only constant spec for now
            mu  = db.getValue(xpath + '/transport/viscosity')    # support only constant spec for now
            kappa = db.getValue(xpath + '/transport/thermalConductivity')  # support only constant spec for now

            molecularWeight          = db.getValue(xpath + '/molecularWeight')
            criticalTemperature      = db.getValue(xpath + '/criticalTemperature')
            criticalPressure         = db.getValue(xpath + '/criticalPressure')
            criticalSpecificVolume   = db.getValue(xpath + '/criticalSpecificVolume')
            tripleTemperature        = db.getValue(xpath + '/tripleTemperature')
            triplePressure           = db.getValue(xpath + '/triplePressure')
            normalBoilingTemperature = db.getValue(xpath + '/normalBoilingTemperature')
            acentricFactor           = db.getValue(xpath + '/acentricFactor')
            saturationPressure      = Function1Scalar.fromElement(db.getElement(xpath + '/saturationPressure'))
            enthalpyOfVaporization  = Function1Scalar.fromElement(db.getElement(xpath + '/enthalpyOfVaporization'))
            dropletSurfaceTension   = Function1Scalar.fromElement(db.getElement(xpath + '/dropletSurfaceTension'))

            Zc = float(criticalPressure) * float(criticalSpecificVolume) / (UNIVERSAL_GAS_CONSTANT * float(criticalTemperature))

            data['liquids'][name] = slgLiquidBlock(db, xpath, {  # ML-6.6 (liquid_properties.py)
                'type': 'liquid',
                'W': molecularWeight,
                'Tc': criticalTemperature,
                'Pc': criticalPressure,
                'Vc': criticalSpecificVolume,
                'Zc': Zc,
                'Tt': tripleTemperature,
                'Pt': triplePressure,
                'Tb': normalBoilingTemperature,
                'dipm':  0,   # Not used for now
                'omega': acentricFactor,
                'delta': 0,  # Not used for now
                'rho': ('constant', rho),
                'pv': _materialPv(db, xpath, saturationPressure, tripleTemperature, criticalTemperature),
                'hl': dictHelper.function1ScalarValue(enthalpyOfVaporization),
                'Cp': ('constant', cp),
                'h': _getEnthalpyValue(mid),
                'Cpg': ('constant', 0),  # Not used in the Sover
                'B': ('constant', 0),   # Not used in the Sover
                'mu': ('constant', mu),
                'mug': ('constant', 0),  # Not used in the Sover
                'kappa': ('constant', kappa),
                'kappag': ('constant', 0),  # Not used in the Sover
                'sigma': dictHelper.function1ScalarValue(dropletSurfaceTension),
                'D': ('constant', diffusivity),
            })

        elif phase == Phase.SOLID:  # SOLID supports only constant spec
            if builtin := builtinSolidClass(db, xpath):  # GAP-V02-17..19: bare keyword
                data['solids'][builtin] = None
                continue
            name = db.getValue(xpath + '/name')

            rho   = db.getValue(xpath + '/density/constant')
            cp    = db.getValue(xpath + '/specificHeat/constant')
            kappa = db.getValue(xpath + '/transport/thermalConductivity')
            molecularWeight = db.getValue(xpath + '/molecularWeight')
            emissivity      = db.getValue(xpath + '/emissivity')

            data['solids'][name] = {
                'defaultCoeffs': 'no',
                'rho': rho,
                'Cp': cp,
                # Sensible enthalpy Function1 — the reactingMultiphaseCloud's
                # solid parcelThermo requires it ("Required function h in ... is
                # not defined"), same as the liquid components. Derived from Cp
                # and the standard-state enthalpy.
                # FA-RL7-10: no h; solidProperties.C:58-62 reads rho Cp kappa hf emissivity only
                'kappa': kappa,
                # FA-A20-7: solidProperties.C:61 reads hf/Hf; the material's
                # standard-state enthalpy, as the CHT solid writer uses it.
                'Hf': (db.getValue(xpath + '/standardStateEnthalpy')
                       if db.exists(xpath + '/standardStateEnthalpy') else 0),
                'emissivity': emissivity,  # Seems not used
                # FA-RL7-10: no W (solidProperties.C:58-62); FA-A20-6: no nu / E
            }

    return data


class ThermophysicalProperties(DictionaryFile):
    def __init__(self, rname: str):
        super().__init__(FileSystem.caseRoot(), self.constantLocation(rname), 'thermophysicalProperties')

        self._rname = rname

    def build(self):
        if self._data is not None:
            return self

        db = CoreDBReader()

        mid = db.getValue(f'/regions/region[name="{self._rname}"]/material')
        phase = db.getValue(f'/materials/material[@mid="{mid}"]/phase')

        from foamflow.coredb.combustion_model_db import CombustionModelDB, CombustionModel
        if phase != 'solid' and CombustionModelDB.isCombustionModelOn() and CombustionModelDB.getCombustionModel() == CombustionModel.PREMIXED:
            self._constructXiFluidThermo()
        elif phase == 'solid':
            self._data = _constructSolid(self._rname)
        else:
            self._data = _constructFluid(self._rname)
            if DPMModelManager.isModelOn():
                if DPMModelManager.particleType() == DPMParticleType.DROPLET:
                    self._data.update(_constructSLGThermo(self._rname))

        # FF-0406 (owner decision 2026-11-20): energy-term writer removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term writer removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term writer removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term writer removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term writer removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term writer removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term writer removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term writer removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term writer removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term writer removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term writer removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term writer removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term writer removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term writer removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term writer removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term writer removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term writer removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term writer removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term writer removed; kept as a comment so later lines do not move.
        if ModelsDB.getFilmModel() != FilmModel.OFF and ModelsDB.getFilmParams().get('filmRegionName') == self._rname:
            mat = ModelsDB.getFilmMaterial()
            self._data['deltaWet'] = mat.get('deltaWet', 1e-8)
            self._data['sigma'] = mat.get('surfaceTension', 0.07)

        return self

    def _constructXiFluidThermo(self):
        self._data = _constructXiFluidThermo(self._rname)


PREMIXED_XI_THERMO_TYPE = 'heheuPsiThermo'

# The slots of v13's psiuMulticomponentThermo codeTemplate (FF-0136):
#   etc/codeTemplates/dynamicCode/psiuMulticomponentThermo:26-64
# NOT the sixteen names compiled into the shipped library (registry snapshot,
# count 16), which are a subset: heheuPsiThermo is a codedBase, so v13 compiles
# any combination of these slots on demand with `wmake -s libso`.
# e.g. heheuPsiThermo<homogeneousMixture<polynomial<hPolynomial<PengRobinsonGas
#      <specie>>,absoluteEnthalpy>>>
# These are EMITTED keywords, not GUI keys; the two are not always spelled the
# same and it is the emitted one v13 looks up.
PREMIXED_XI_TEMPLATE_MIXTURES = ('homogeneousMixture', 'inhomogeneousMixture',
                                 'leanInhomogeneousMixture', 'inhomogeneousEGRMixture')
PREMIXED_XI_TEMPLATE_TRANSPORTS = ('const', 'polynomial', 'sutherland')
PREMIXED_XI_TEMPLATE_THERMOS = ('eConst', 'ePolynomial', 'ePower', 'eTabulated',
                                'hConst', 'hPolynomial', 'hPower', 'hTabulated', 'janaf')
PREMIXED_XI_TEMPLATE_EQUATIONS_OF_STATE = ('PengRobinsonGas', 'perfectGas')
PREMIXED_XI_TEMPLATE_ENERGIES = ('absoluteEnthalpy', 'absoluteInternalEnergy')


def _refusePremixedThermoOutsideTable(mid, densitySpec, specificHeatSpec, transportSpec):
    """Refuse a premixed-Xi material whose specifications heheuPsiThermo cannot
    express (FF-0088).

    The ordinary fluid path composes its type name out of the heRhoThermo
    vocabulary, which is far larger; the premixed path joins the same selectors
    into a name v13 builds from the psiuMulticomponentThermo codeTemplate,
    whose slots admit two equations of state.  A combination outside it gives a
    complete case and stops v13 at thermo construction, before the first time
    step, with nothing said earlier.

    The answer is a refusal naming the selection, NOT a substitution.  Quietly
    swapping in a specification the table does hold would replace a fatal error
    with a case that runs the wrong physics, which nothing downstream can
    detect.
    """
    from foamflow.base.material.database import materialsBase

    materialType = MaterialDB.getType(mid)
    reasons = materialsBase.describeUnsupportedSpecifications(
        PREMIXED_XI_THERMO_TYPE, materialType, densitySpec, specificHeatSpec, transportSpec)
    if not reasons:
        return

    raise ValueError(
        f"Premixed combustion (XiFluid) cannot be run with material "
        f"'{MaterialDB.getName(mid)}' as specified. "
        + ' '.join(reasons)
        + " Change the material's specifications in the Materials dialog. "
          "FoamFlow will not substitute a compatible specification for you: the "
          "case would then generate and run, but it would solve different "
          "physics from the one you asked for.")


#: The premixed mixture labels whose thermophysical construction reads
#: `stoichiometricAirFuelMassRatio` from `constant/physicalProperties`.
#: Keyed by the EMITTED label, not by the GUI's own key, for the same reason
#: `_refuseUnregisteredPremixedThermoType` speaks v13's vocabulary: the GUI key
#: and the emitted word are two maps apart and only one of them reaches v13.
PREMIXED_XI_MIXTURES_NEEDING_AFR = (
    'inhomogeneousMixture',
    'leanInhomogeneousMixture',
    'inhomogeneousEGRMixture',
)


def _refuseOmittedStoichiometricAFR(label: str, afr):
    """Refuse a premixed case whose mixture needs an AFR that was never set
    (FF-0039).

    The field's stored default is `0` -- in the XSD (`default="0"`), in
    `foamflow.cfg.xml`, and in the v44 migration seed -- and the writer's own
    `if afr:` then OMITS the keyword.  So the default value is precisely the
    one that produces a well-formed dictionary v13 refuses to read, and nothing
    between the two says anything.

    The Species/Combustion dialog already refuses this on save, and that guard
    is the right place for the message a person should see.  It is not the only
    way a case reaches the writer: a project saved before that guard existed,
    or any authoring path that does not run the dialog's accept, still arrives
    here with `afr == 0`.  Measured on the Phase-5 obligation corpus, that is
    12 of 12 non-homogeneous premixed cases -- all four `inhomogeneous`, all
    four `leanInhomogeneous`, all four `inhomogeneousEGR` -- against 4 of 4
    `homogeneous` passing, which is the discriminator this refusal encodes.

    Emitting a zero instead would be worse and is deliberately not done: v13
    would then start and burn nothing, replacing a stop with a run whose
    physics is wrong and which nothing downstream detects.
    """
    if label not in PREMIXED_XI_MIXTURES_NEEDING_AFR:
        return
    try:
        value = float(afr or 0)
    except (TypeError, ValueError):
        value = 0.0
    if value > 0:
        return
    raise ValueError(
        f"The {label} premixed mixture needs a positive Stoichiometric AFR. "
        f"v13 reads stoichiometricAirFuelMassRatio from "
        f"constant/physicalProperties for every mixture that is not "
        f"homogeneousMixture, and the case stops at thermophysical "
        f"construction without it. Set the Stoichiometric AFR on "
        f"Setup > Models > Species/Combustion, or choose the homogeneous "
        f"mixture type.")


def _refuseUnregisteredPremixedThermoType(thermo: dict):
    """Totality guard on the EMITTED keywords.

    The material-table check above speaks the GUI's vocabulary.  This one speaks
    v13's, and so catches the recurring failure of this codebase: a selector map
    that emits a C++ class name where the runtime-selection table registers a
    different TypeName.  It is deliberately a second, independent statement of
    the same constraint.
    """
    bad = []
    if thermo['mixture'] not in PREMIXED_XI_TEMPLATE_MIXTURES:
        bad.append(f"mixture '{thermo['mixture']}'")
    if thermo['transport'] not in PREMIXED_XI_TEMPLATE_TRANSPORTS:
        bad.append(f"transport '{thermo['transport']}'")
    if thermo['thermo'] not in PREMIXED_XI_TEMPLATE_THERMOS:
        bad.append(f"thermo '{thermo['thermo']}'")
    if thermo['equationOfState'] not in PREMIXED_XI_TEMPLATE_EQUATIONS_OF_STATE:
        bad.append(f"equationOfState '{thermo['equationOfState']}'")
    if thermo['energy'] not in PREMIXED_XI_TEMPLATE_ENERGIES:
        bad.append(f"energy '{thermo['energy']}'")

    if bad:
        raise ValueError(
            "The premixed thermoType FoamFlow composed is outside what OpenFOAM "
            "v13's psiuMulticomponentThermo codeTemplate can build: "
            + ', '.join(bad)
            + ". The case is not written, because v13 would abort at thermo "
              "construction and any substitution here would change the physics "
              "silently.")


def _selectorWord(spec) -> str:
    return str(getattr(spec, 'value', spec))


#: The thermoType keywords a premixed role's block is parsed under.
PREMIXED_XI_ROLE_SELECTORS = ('transport', 'thermo', 'equationOfState')


def _refuseDivergentPremixedRoles(
        thermo: dict, roles, roleMids: dict, emittedSelectors):
    """Refuse premixed roles whose materials are specified for different
    thermoTypes (FF-0122).

    v13's premixed mixtures hold every role as the SAME template type:
    homogeneousMixture<ThermoType> constructs `reactants_` and `products_`, and
    the three inhomogeneous mixtures construct `fuel_`, `oxidant_` and
    `products_`, each as ThermoType(name, dict.subDict(role)).  There is one
    thermoType and it is composed from the first role.  A later role whose
    material asks for different keywords is therefore parsed under a type it
    was not written for: a missing keyword stops v13 at thermo construction,
    and an equationOfState sub-dictionary perfectGas never reads is dropped
    without a word, so the case runs with a different equation of state.

    The answer is a refusal naming both roles and the keyword, NOT a different
    choice of role: any single role's specification is the wrong one for the
    others.
    """
    roles = tuple(roles)
    if not roles:
        return
    namingRole = roles[0]
    namingMid = roleMids.get(namingRole)
    bad = []
    for roleName in roles[1:]:
        mid = roleMids.get(roleName)
        emitted = emittedSelectors(mid)
        for keyword in PREMIXED_XI_ROLE_SELECTORS:
            if emitted[keyword] != thermo[keyword]:
                name = MaterialDB.getName(mid)
                namingName = MaterialDB.getName(namingMid)
                bad.append(
                    f"role '{roleName}' (material '{name}') is specified "
                    f"for {keyword} '{emitted[keyword]}', but the "
                    f"thermoType was composed from role '{namingRole}' "
                    f"(material '{namingName}') as "
                    f"{keyword} '{thermo[keyword]}'")
    if not bad:
        return

    raise ValueError(
        "Premixed combustion (XiFluid) writes ONE thermoType, and OpenFOAM "
        "v13 reads every mixture role under it, but the roles' materials are "
        "specified differently: "
        + '; '.join(bad)
        + ". Give every role on Setup > Models > Species/Combustion a "
          "material with the same transport, specific heat and density "
          "specifications. FoamFlow will not pick one role's specification "
          "for the others: the case would then either stop at thermo "
          "construction or run with a different equation of state from the "
          "one you set.")


def _constructXiFluidThermo(rname: str) -> dict:
    """heheuPsiThermo for XiFluid — premixed combustion (category-based mixtures).

    The premixed-Xi ``mixtureType`` selects the v13 heheuPsiThermo mixture label
    and the set of *roles* (mixture blocks) to emit:
      homogeneous       -> reactants, products
      inhomogeneous(*)  -> fuel, oxidant, burntProducts
    Each role binds to a material via ``mixtureRoles`` (SpeciesCombustionModelDB);
    an unbound role falls back to the region material so existing/homogeneous
    single-material cases are unchanged. There is NO tutorial/case-name branching.
    Roles whose materials would need different thermoType keywords are refused
    (FF-0122): v13 parses every block under the one thermoType.
    """
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB

    db = CoreDBReader()
    tModel = TurbulenceModelsDB.getModel()

    mixtureType = SpeciesCombustionModelDB.getMixtureType()
    label = SpeciesCombustionModelDB.MIXTURE_LABELS.get(mixtureType, 'homogeneousMixture')
    requiredRoles = SpeciesCombustionModelDB.REQUIRED_ROLES.get(
        mixtureType, ('reactants', 'products'))
    roleMids = SpeciesCombustionModelDB.getMixtureRoles()   # {roleName: mid}
    regionMid = RegionDB.getMaterial(rname)

    def _roleMid(roleName):
        return roleMids.get(roleName) or regionMid

    def _specs(mid):
        path = MaterialDB.getXPath(mid)
        transportSpec = TransportSpecification(db.getValue(path + '/transport/specification'))
        specificHeatSpec = SpecificHeatSpecification(db.getValue(path + '/specificHeat/specification'))
        densitySpec = DensitySpecification(db.getValue(path + '/density/specification'))
        # XiFluid thermo is psi-based -> a gas needs a compressible EOS. Coerce
        # CONSTANT->perfectGas for gases exactly as _constructFluid does (the plain
        # XiFluid path used to skip this, forcing plans to set density spec by hand).
        if (GeneralDB.isCompressible() and densitySpec == DensitySpecification.CONSTANT
                and MaterialDB.getPhase(mid) == Phase.GAS):
            densitySpec = DensitySpecification.PERFECT_GAS
        return path, transportSpec, specificHeatSpec, densitySpec

    def _block(mid):
        path, transportSpec, specificHeatSpec, densitySpec = _specs(mid)
        block = {
            'thermodynamics': _mixtureThermodynamics(specificHeatSpec, db, path, xiEnergy, densitySpec),  # GAP-V02-16
            'transport': _mixtureTransport(tModel, transportSpec, db, path),
            'specie': _mixtureSpecie(db, path),
        }
        if eos := _mixtureEquationOfState(densitySpec, db, path):
            block['equationOfState'] = eos
        return {k: v for k, v in (block | _xiSpeciesDerived(rname, mid, tModel, specificHeatSpec, transportSpec, db, xiEnergy, densitySpec)).items() if v}  # SP-009

    # An inviscid run and the generalised-Newtonian laws are both emitted as the
    # const transport, so the specification that reaches the type name is not
    # always the one the dialog holds. Validate what is EMITTED, not the GUI key.
    def _effectiveTransport(transportSpec):
        return (
            TransportSpecification.CONSTANT
            if (tModel == TurbulenceModel.INVISCID
                or MaterialDB.isNonNewtonianSpecification(transportSpec))
            else transportSpec)

    def _emittedSelectors(mid):
        # The three thermoType keywords this material's block is written for,
        # through the same coercions and maps the thermoType below uses.
        _p, transportSpec, specificHeatSpec, densitySpec = _specs(mid)
        transportSpec = _effectiveTransport(transportSpec)
        return {
            'transport': TRANSPORT_FLUID.get(
                transportSpec, _selectorWord(transportSpec)),
            'thermo': THERMO.get(
                specificHeatSpec, _selectorWord(specificHeatSpec)),
            'equationOfState': EQUATION_OF_STATES.get(
                densitySpec, _selectorWord(densitySpec)),
        }

    # Top-level thermoType selectors derive from the first required role's
    # material; every other role must agree with it (FF-0122, refused below).
    namingMid = _roleMid(requiredRoles[0])
    xiEnergy = _xiEnergy(db, namingMid)  # GAP-V02-16
    _p, transportSpec, specificHeatSpec, densitySpec = _specs(namingMid)
    effectiveTransportSpec = _effectiveTransport(transportSpec)

    # FF-0088: heheuPsiThermo opens psiuMulticomponentThermo, not the heRhoThermo
    # table the Materials dialog gates against. Refuse here, by name, rather than
    # writing a case that stops v13 at thermo construction -- and rather than
    # coercing the specification into one the table holds, which would run.
    _refusePremixedThermoOutsideTable(
        namingMid, densitySpec, specificHeatSpec, effectiveTransportSpec)

    thermo = {
        'type': 'heheuPsiThermo',
        'mixture': label,
        'transport': TRANSPORT_FLUID[effectiveTransportSpec],
        'thermo': _xiThermoWord(THERMO[specificHeatSpec], xiEnergy),  # GAP-V02-16
        'equationOfState': EQUATION_OF_STATES[densitySpec],
        'specie': 'specie',
        'energy': xiEnergy,
    }
    _refuseUnregisteredPremixedThermoType(thermo)
    # FF-0122: v13 parses every role's block under this ONE thermoType.
    _refuseDivergentPremixedRoles(
        thermo, requiredRoles,
        {roleName: _roleMid(roleName) for roleName in requiredRoles},
        _emittedSelectors)

    data = {'thermoType': thermo}
    afr = SpeciesCombustionModelDB.getStoichiometricAFR()
    # FF-0039: `if afr:` makes the field's own default the value that omits the
    # keyword, so refuse before the omission rather than after v13 reads it.
    _refuseOmittedStoichiometricAFR(label, afr)
    if afr:
        data['stoichiometricAirFuelMassRatio'] = afr
    for roleName in requiredRoles:
        data[roleName] = _block(_roleMid(roleName))
    return data



def writesLiquidThermo(mid: str, db=None) -> bool:
    """True when `_constructFluid` writes this material as a v13 liquidThermo.

    That is the `properties liquid; mixture { <formula>; }` form: an explicit
    opt-in (thermoType/properties == 'liquid') on a non-mixture whose chemical
    formula names a built-in liquidProperties class. FF-0073: the
    liquidProperties surface-tension model reads sigma through
    lookupObject<liquidThermo> on its phase, so the multiphase dialog asks
    this same question before letting that model stand. Defined last so the
    lines above keep their numbers.
    """
    db = db if db is not None else CoreDBReader()
    if MaterialDB.getType(mid) != MaterialType.NONMIXTURE:
        return False
    path = MaterialDB.getXPath(mid)
    if not (db.exists(path + '/thermoType/properties')
            and db.getValue(path + '/thermoType/properties') == 'liquid'):
        return False
    # OpenFOAM's liquidProperties classes are keyed by chemical formula (H2O).
    specie = (db.getValue(path + '/chemicalFormula')
              if db.exists(path + '/chemicalFormula') else '')
    return specie in BUILTIN_LIQUID_CLASSES or _writesGenericLiquidThermo(mid, db)  # ML-6.6 generic liquid


def premixedSelectorThermoType(phase: Phase):
    """The thermo table a Materials-dialog selection is looked up in, when it
    is NOT the one `validateThermos` defaults to (FF-0128).

    `ThermophysicalProperties.build` writes every non-solid material of a
    premixed case under `PREMIXED_XI_THERMO_TYPE`, and its predicate is
    `CombustionModelDB.isPremixed()`; this asks the same one rather than a
    second.  None means "the default table", heRhoThermo or heSolidThermo.
    """
    from foamflow.coredb.combustion_model_db import CombustionModelDB

    if phase != Phase.SOLID and CombustionModelDB.isPremixed():
        return PREMIXED_XI_THERMO_TYPE

    return None


def premixedEmittedSpecifications(phase: Phase, density, transport):
    """The density and transport specifications `_constructXiFluidThermo`
    actually validates for a selection, after its two coercions: CONSTANT
    density on a gas in a compressible case is written as perfectGas, and an
    inviscid run or a generalised-Newtonian law is written as const transport.

    A dialog that judged the raw selection would refuse the stock material
    the writer accepts (FF-0128).
    """
    if (GeneralDB.isCompressible() and density == DensitySpecification.CONSTANT
            and phase == Phase.GAS):
        density = DensitySpecification.PERFECT_GAS
    if (TurbulenceModelsDB.getModel() == TurbulenceModel.INVISCID
            or MaterialDB.isNonNewtonianSpecification(transport)):
        transport = TransportSpecification.CONSTANT

    return density, transport


# v13 rPolynomial: 1/rho = C0 + C1*T + C2*T^2 - C3*p - C4*p*T. An all-zero C
# makes rho infinite and the thermo constructor stops on SIGFPE (Phase-7
# re-drive 2026-10-17, MixtureDialog densitySpec rPolynomial on
# simplifiedSiwek). triage17 D first wrote the v13 water coefficients in its
# place; that put a liquid's density into whatever material held the zeros,
# gas species included. Generation now refuses, naming the material, as the
# premixed refusal above does: FoamFlow does not substitute physics. The
# material and mixture dialogs refuse an all-zero C at save. The water C stays
# here as a named reference value only (the harness's authored input).
_R_POLYNOMIAL_DEFAULT_C = [0.001278, -2.1055e-06, 3.9689e-09, 4.3772e-13, -2.0225e-16]


def _r_polynomial_c(db, path):
    coeffs = [float(n) for n in db.getValue(path + '/density/rPolynomial/C').split()]
    if not any(coeffs):
        try:
            name = db.getValue(path + '/name')
        except Exception:                                      # noqa: BLE001
            name = path
        raise ValueError(
            f"Material '{name}' uses rPolynomial density but its coefficients C "
            f"are all zero, which makes the density infinite. Enter the five "
            f"rPolynomial coefficients C in the material's dialog. FoamFlow will "
            f"not substitute coefficients for you.")
    return coeffs


# W3-P1 (2026-10-24). Two corrections for the equations of state restored by
# user decision (incompressiblePerfectGas, polynomial), applied to what
# `_constructFluid` returns so no register-cited line changes (FF-H712):
# - a polynomial (icoPolynomial) MIXTURE under the default model is written
#   under valueMulticomponentMixture: v13 refuses coefficient mixing for
#   icoPolynomial at compile time (noCoefficientMixing, icoPolynomialI.H:196);
# - a stored hePsiThermo over either EoS is written as heRhoThermo: both have
#   psi = 0 in v13 (incompressible = true), so hePsiThermo gives rho = psi*p = 0.
# Callers import `_constructFluid` at call time, so rebinding it here covers
# them all. See material.effectiveMixtureModel / effectiveThermoType.
_constructFluidBeforeRestoredEos = _constructFluid


def _constructFluid(rname: str, mid: str = None, energy: str = None):  # noqa: F811
    from foamflow.base.material.material import (
        effectiveMixtureModel, effectiveThermoType)
    from foamflow.openfoam.constant.tabulated_thermo import tabulatedFluidDict
    tabulatedMixture = _tabulatedMixtureSpecs(mid or RegionDB.getMaterial(rname))  # v70: refuses a partial Table set before any table is read
    if (tabulatedData := tabulatedFluidDict(mid or RegionDB.getMaterial(rname))) is not None:
        tabulatedData.update(dpdtEntry(CoreDBReader(), MaterialDB.getXPath(mid or RegionDB.getMaterial(rname))))  # MA-002
        return tabulatedData  # GG-849 rhoTabulated/hTabulated/tabulated (tabulated_thermo.py)
    data = _constructSolid(rname, mid) if _isEulerSolidPhase(mid) else _constructFluidBeforeRestoredEos(rname, mid, _phaseEnergy(energy, _solverCmd(), mid) if energy and mid else energy)  # LWB-112, GG-310
    thermo = data.get('thermoType') if isinstance(data, dict) else None
    if not isinstance(thermo, dict):
        return data
    if not _isEulerSolidPhase(mid):
        data = applyFluidVariants(data, CoreDBReader(), MaterialDB.getXPath(mid or RegionDB.getMaterial(rname))); data.update(dpdtEntry(CoreDBReader(), MaterialDB.getXPath(mid or RegionDB.getMaterial(rname)))); thermo = data['thermoType']  # MA-002, MOD-017/018, MA-010; AUD-016 dpdt after the variants (icoTabulated returns a new dict)
    if tabulatedMixture:
        return _tabulatedMixtureThermo(data, mid or RegionDB.getMaterial(rname))  # v70
    eos = thermo.get('equationOfState')
    density = {'incompressiblePerfectGas': DensitySpecification.INCOMPRESSIBLE_PERFECT_GAS,
               'icoPolynomial': DensitySpecification.POLYNOMIAL}.get(eos)
    if density is None:
        return data
    thermo['type'] = effectiveThermoType(thermo.get('type'), density)
    if thermo.get('mixture') not in (None, 'pureMixture'):
        thermo['mixture'] = effectiveMixtureModel(thermo['mixture'], density)
    refuseReactingIcoPolynomial(data, CoreDBReader(), mid or RegionDB.getMaterial(rname))  # MA-003
    return data


def _defaultSpecieInSpecies(mid, primary_sid):
    """defaultSpecie spelled the way the ``species`` list spells it.

    The list (and every 0/<specie> field) is keyed by MaterialDB.getSpecies()
    names, while defaultSpecie took the primary's openfoamName override; with
    species airG/waterG and openfoamName air, v13 aborted "defaultSpecie air
    not in species" (LWB-056, WB-238, t176). The openfoamName wins only when it
    IS one of the listed names.
    """
    species = MaterialDB.getSpecies(mid)
    name = MaterialDB.getOpenfoamName(primary_sid) if primary_sid else ''
    if name in species.values():
        return name
    return species.get(primary_sid, name)


def _isEulerWrite() -> bool:
    """True while writing a multiphaseEuler case (LWB-112)."""
    try:
        from foamflow.openfoam.solver import findSolver
        cmd = findSolver(_mrmp.writing_region())  # MRMP: the region being written (None: the case command)
        return bool(cmd) and cmd.solver_module == 'multiphaseEuler'
    except Exception as exc:
        writer_fault('thermophysical_properties._isEulerWrite', exc); return False


def _phaseEnergy(forced, cmd, mid):
    """LWB-112 (t170 Grossetete, t188 steamInjection): the energy form of a
    multiphaseEuler phase is the material's Energy Form selection.

    v13 multiphaseEuler instantiates both energy forms for every phase thermo
    (rhoThermo selection tables, he = h or e); its tutorials mix them
    (steamInjection: steam sensibleEnthalpy hConst, water sensibleInternalEnergy
    eConst). The writer forced sensibleInternalEnergy on every Euler phase.
    compressibleVoF/compressibleMultiphaseVoF keep the forced internal energy.
    A material with no stored selection keeps the old default.
    """
    if not (cmd and cmd.solver_module == 'multiphaseEuler'):
        return forced
    db = CoreDBReader()
    xp = MaterialDB.getXPath(mid) + '/thermoType/energy'
    stored = (db.getValue(xp) or '').strip() if db.exists(xp) else ''
    return stored or forced


#: v13 Tstd (specie/thermo/thermo/thermo.H default for Tref).
_TSTD = 298.15


def _withReferenceState(data, specificHeatSpec, db, path, is_internal):
    """LWB-118 (t188 steamInjection): Tref plus hsRef (hConst) / esRef (eConst).

    v13 hConstThermo.C:46-51 / eConstThermo.C:46-51 read
    `Tref` (default Tstd) and `hsRef` / `esRef` (default 0) from
    `thermodynamics`; steamInjection sets Tref 372.76, steam hsRef 2675500,
    water esRef 417500, which carry the latent heat into the phase-change
    energy balance. Written only when they differ from v13's own defaults --
    the same rule v13 uses when it writes the dictionary back (:66-72) -- so a
    material left at the seeded 298.15 K writes exactly what it did before.
    The material's Reference Temperature row stores `referenceTemperature`;
    the reference energy is read from `<material>/hsRef` or `<material>/esRef`
    (handover: the Materials dialog has no widget for those yet).
    """
    if data is None or specificHeatSpec != SpecificHeatSpecification.CONSTANT:
        return data
    xp = path + '/referenceTemperature'
    raw = (db.getValue(xp) or '').strip() if db.exists(xp) else ''
    try:
        if raw and float(raw) != _TSTD:
            data['Tref'] = raw
    except ValueError:
        pass
    key = 'esRef' if is_internal else 'hsRef'
    xp = f'{path}/{key}'
    raw = (db.getValue(xp) or '').strip() if db.exists(xp) else ''
    try:
        if raw and float(raw) != 0.0:
            data[key] = raw
    except ValueError:
        pass
    return data


def _solverCmd():
    try:
        from foamflow.openfoam.solver import findSolver
        return findSolver(_mrmp.writing_region())  # MRMP: the region being written (None: the case command)
    except Exception as exc:
        writer_fault('thermophysical_properties._solverCmd', exc); return None


def _isEulerSolidPhase(mid) -> bool:
    """GG-310 (t173 multiphaseEuler/bed): a multiphaseEuler phase whose
    material is a SOLID is written by the solid writer. v13 tutorial
    multiphaseEuler/bed constant/physicalProperties.solid is heSolidThermo /
    constIsoSolid / eConst / rhoConst; the phase thermo is a basicThermo
    selection, so heSolidThermo is accepted for a (stationary) phase."""
    if not mid or not _isEulerWrite():
        return False
    try:
        return MaterialDB.getPhase(str(mid)) == Phase.SOLID
    except (LookupError, ValueError, TypeError):
        return False

# GG-177 / GG-173: shared optional-leaf helpers (bottom import keeps every cited line in place).
from foamflow.openfoam.constant.specie_extras import elementsEntry, explicitPrandtl, mixtureElements  # noqa: E402,F401
from foamflow.openfoam.constant.material_extras import builtinSolidClass  # noqa: E402  GAP-V02-17..19
from foamflow.openfoam.constant.material_extras import applyFluidVariants, applySolidVariants, constSolidThermoDict, dpdtEntry, liquidOverrides, refuseReactingIcoPolynomial, standardEntropy  # noqa: E402,F401
from foamflow.openfoam.constant.material_extras import applySolidTables, solidThermoName  # noqa: E402,F401  ml-wsolid 6.3/6.4


# --------------------------------------------------------------------------- #
# Table specifications (material library integration, 06_INTEGRATION_PLAN.md
# section 6 items 1, 2, 7; schema v70): helpers for the TABLE entries of
# EQUATION_OF_STATES / THERMO, the TABLE branches of _mixtureEquationOfState,
# _mixtureThermodynamics and _mixtureTransport, and the all-Table mixture
# branch of `_constructFluid`. v13 builds a table only as the whole
# forTabulated set (forTabulated.H:47-65): rhoTabulated + hTabulatedThermo +
# tabulatedTransport, under pureMixture (rhoFluidThermos.C:42) or
# valueMulticomponentMixture (rhoFluidMulticomponentThermos.C:85-91), always
# heRhoThermo. The tables come from <material>/tabulated
# (foamflow.base.material.tabulated); a pure fluid is written by
# tabulated_thermo.tabulatedFluidDict, a mixture one specie at a time.
#
# Energy: eTabulatedThermo reads an `es` table (eTabulatedThermo.C:52-57) the
# material does not store, so a tabulated material is written under
# sensibleEnthalpy, as the switch-driven path always has been.
# --------------------------------------------------------------------------- #
TABULATED_THERMO = 'hTabulated'
TABULATED_EOS = 'rhoTabulated'
TABULATED_TRANSPORT = 'tabulated'


def _tableBlock(db, path, block):
    from foamflow.openfoam.constant.tabulated_thermo import specieBlocks
    name = db.getValue(path + '/name') if db.exists(path + '/name') else path
    return specieBlocks(db, path, name)[block]


def _tabulatedMixtureSpecs(mid):
    """For a MIXTURE material: True when its specifications are all Table,
    False when none is; a partial set raises ValueError naming the mix."""
    from foamflow.base.material import tabulated
    if not mid or MaterialDB.getType(mid) != MaterialType.MIXTURE:
        return False
    specs = tabulated.tableSpecs(CoreDBReader(), MaterialDB.getXPath(mid))
    if (problem := tabulated.specProblem(specs)) is not None:
        raise ValueError(f'{MaterialDB.getName(mid)}: {problem}')
    return all(specs.values())


def _tabulatedMixtureThermo(data: dict, material: str) -> dict:
    """An all-Table mixture: every specie inside the case's range, and the
    one thermoType v13 instantiates for it."""
    from foamflow.base.material.material import effectiveMixtureModel
    from foamflow.openfoam.constant.tabulated_thermo import loadForWriting, windowProblem
    db = CoreDBReader()
    for specie in MaterialDB.getSpecies(material):
        problem = windowProblem(db, specie, loadForWriting(db, MaterialDB.getXPath(specie), MaterialDB.getName(specie)))
        if problem is not None:
            raise ValueError(problem)
    stored = db.getValue(MaterialDB.getXPath(material) + '/mixture/transportModel') \
        if db.exists(MaterialDB.getXPath(material) + '/mixture/transportModel') else None
    data['thermoType'].update({
        'type': 'heRhoThermo',
        'mixture': effectiveMixtureModel(stored, DensitySpecification.TABLE),
        'transport': TABULATED_TRANSPORT,
        'thermo': TABULATED_THERMO,
        'equationOfState': TABULATED_EOS,
        'energy': 'sensibleEnthalpy',
    })
    return data

# ML-6.6 (06_INTEGRATION_PLAN.md section 6 item 6): the generic v13 `type liquid`.
# A material with the liquidThermo opt-in (thermoType/properties == 'liquid') and a
# stored <liquidProperties> element is written by the liquid branch of the first
# _constructFluid as `properties liquid; mixture { <name> { type liquid; ... } }`,
# any chemical formula, the stored Function1s winning over a built-in class of the
# same name; writesLiquidThermo and the cloud's _constructSLGThermo ask the same.
from foamflow.openfoam.constant.liquid_properties import (  # noqa: E402,F401
    PRIMARY_REQUIRED, constantFallbacks, genericLiquidDict, hasGenericLiquid, slgLiquidBlock)


def _writesGenericLiquidThermo(mid: str, db=None) -> bool:
    """True when the material is written as a generic v13 liquid (opt-in + stored element)."""
    db = db if db is not None else CoreDBReader()
    path = MaterialDB.getXPath(mid)
    if not (db.exists(path + '/thermoType/properties')
            and db.getValue(path + '/thermoType/properties') == 'liquid'):
        return False
    if not hasGenericLiquid(db, path):
        return False
    return MaterialDB.getType(mid) == MaterialType.NONMIXTURE


def genericLiquidName(db, path: str) -> str:
    """The specie name the generic liquid is written under: its chemical formula, else its name.

    v13 takes the block's keyword as the name only (thermophysicalPropertiesSelector.C:52-56);
    the class comes from `type liquid` (liquidPropertiesNew.C:66-68).
    """
    formula = (db.getValue(path + '/chemicalFormula') or '').strip() if db.exists(path + '/chemicalFormula') else ''
    return formula or db.getValue(path + '/name')


def genericLiquidMixture(db, path: str, mid: str = None):
    """`{<name>: {type liquid; ...}}` for a material with stored liquidProperties, else None.

    The functions a liquidThermo evaluates (PRIMARY_REQUIRED, liquid/liquidI.H) fall
    back to the material's constants, and h to the enthalpy derived from its
    specific heat; a function with neither is refused before the run.
    """
    if not hasGenericLiquid(db, path):
        return None
    fallbacks = constantFallbacks(db, path)
    if mid:
        try:
            fallbacks['h'] = _getEnthalpyValue(mid)
        except (LookupError, TypeError, ValueError):
            pass
    return {genericLiquidName(db, path): genericLiquidDict(db, path, fallbacks=fallbacks,
                                                           required=PRIMARY_REQUIRED)}


def _materialPv(db, xpath, saturationPressure, Tt, Tc):
    """ml-wsat (06_INTEGRATION_PLAN 6.5): the liquid pv of a material whose
    saturationPressure is a v13 Antoine / AntoineExtended model, written as the
    Function1 sub-dict v13 liquid.C:43-58 reads (saturation_models.liquid_pv_function1);
    constant and table keep the existing form."""
    from foamflow.base.saturation_function1 import ANTOINE_TYPES, SaturationPressureFunction1
    from foamflow.base.saturation_models import liquid_pv_function1
    if saturationPressure.type in ANTOINE_TYPES:
        model = SaturationPressureFunction1.fromElement(db.getElement(xpath + '/saturationPressure'))
        return liquid_pv_function1(model.type.value, model.coefficients, Tt, Tc)
    return DictionaryHelper().function1ScalarValue(saturationPressure)


def _positiveNumber(text) -> bool:
    """ml-forms: True when ``text`` reads as a finite number above zero."""
    try:
        v = float(str(text).strip())
    except (TypeError, ValueError):
        return False
    return v > 0.0 and v == v and v != float('inf')


def _sutherlandPr(db, path, stored=None):
    """FF-0989: the Sutherland Pr to write, or None. No default is invented (v13 has none): a typed Pr above 0
    is written; with none, a smoluchowskiJump wall in the region being written (smoluchowskiJumpT, its one v13
    reader, looks Pr up with no default) refuses the write with the reason and what makes it accepted."""
    from foamflow.openfoam.constant import sutherland_pr as S
    pr = S.storedPr(db, path) if stored is None else (str(stored).strip() if S.positive(stored) else None)
    if pr is not None:
        return pr
    region = _mrmp.writing_region()
    walls = S.smoluchowskiWalls(db, None if region is None else [region])
    if walls:
        raise ValueError(S.refusal(db.getValue(path + '/name'), walls))
    return None


def _nonNewtonianPr(db, path, mu):
    """FA-A03-1: Pr = Cp*mu0/kappa from the stored kappa of a non-Newtonian
    liquid (v13 constTransport reads Pr and derives kappa = Cp*mu*rPr,
    src/thermophysicalModels/specie/transport/const/constTransportI.H:92,
    constTransport.C:44-56). 0.7 only when kappa, Cp or mu is not a positive
    number (the rule of the constant branch)."""
    try:
        kk = float(db.getValue(path + '/transport/thermalConductivity'))
        cp = float(db.getValue(path + '/specificHeat/constant'))
    except (ValueError, TypeError, LookupError):
        return 0.7
    if kk <= 0.0 or cp <= 0.0 or mu <= 0.0:
        return 0.7
    return cp * mu / kk


# FA-RG2-2: Casson and strainRateFunction keep `transport const` in the thermoType (the
# generalisedNewtonian law lives in momentumTransport), and OpenFOAM 13 constTransport reads
# mu and Pr from the mixture's transport sub-dictionary (constTransport.C:39-41).  The base
# builder had no branch for these two, so the sub-dictionary was dropped.  mu is the zero-shear
# value (rho * nu0, the same nu0 CoreDBReader.getViscosity gives PhysicalProperties) and Pr
# keeps the stored kappa (kappa = Cp*mu/Pr).
_mixtureTransport_before_late_non_newtonian = _mixtureTransport


def _lateNonNewtonianNu0(transportSpec, db, path):
    if transportSpec == TransportSpecification.CASSON:
        # zero-shear limit: v13 clips the diverging law at nuMax
        return float(db.getValue(path + '/transport/casson/maximumViscosity'))
    from foamflow.base.constants import Function1Type
    fn = Function1Scalar.fromElement(db.getElement(path + '/transport/strainRateFunction/function'))
    if fn.type == Function1Type.TABLE and fn.table:
        return float(fn.table[0].v)   # v13 clamps below the first row
    return float(fn.constant.text)


def _mixtureTransport(tModel, transportSpec, db, path):
    if tModel != TurbulenceModel.INVISCID and transportSpec in (
            TransportSpecification.CASSON, TransportSpecification.STRAIN_RATE_FUNCTION):
        mu = float(db.getValue(path + '/density/constant')) * _lateNonNewtonianNu0(transportSpec, db, path)
        return {'mu': mu, 'Pr': _nonNewtonianPr(db, path, mu)}
    return _mixtureTransport_before_late_non_newtonian(tModel, transportSpec, db, path)


# --------------------------------------------------------------------------- #
# FA-RG-6. includeViscousDissipation / includeKineticEnergy / includePressureWork are read
# by no OpenFOAM 13 class; the dp/dt term is basicThermo.C:279 `dpdt`, offered on the
# material (material_extras.dpdtEntry).  The keys are no longer written.
# --------------------------------------------------------------------------- #
_NON_V13_ENERGY_TERM_KEYS = ('includeViscousDissipation', 'includeKineticEnergy', 'includePressureWork')
_build_before_energy_terms = ThermophysicalProperties.build


def _buildWithoutEnergyTermKeys(self):
    result = _build_before_energy_terms(self)
    if isinstance(self._data, dict):
        for key in _NON_V13_ENERGY_TERM_KEYS:
            self._data.pop(key, None)
    return result


_buildWithoutEnergyTermKeys.__wrapped__ = _build_before_energy_terms
ThermophysicalProperties.build = _buildWithoutEnergyTermKeys


# FA-RL7-11: ePolynomial takes Cv = CvCoeffs(T) + EoS Cv and Cp = Cv + CpMCv
# (src/thermophysicalModels/specie/thermo/ePolynomial/ePolynomialThermoI.H:85), and a
# perfect gas has CpMCv = R/M. The material stores a Cp polynomial, so a0 drops by the CpMCv of the
# equation of state written (GW.7 PF-8, _cpMinusCv at the module tail), as the constant branch does.
def _rl7_11_cv_coeffs(db, path, cpCoeffs, densitySpec=None):
    coeffs = list(cpCoeffs)
    try:
        if shift := _cpMinusCv(densitySpec, db, path):
            coeffs[0] = float(coeffs[0]) - shift
    except (LookupError, TypeError, ValueError, ZeroDivisionError):
        pass
    return coeffs


# FA-RG2-6: PengRobinsonGas forms Zc = Pc*Vc/(RR*Tc) with RR in J/(kmol K)
# (src/thermophysicalModels/specie/equationOfState/PengRobinsonGas/PengRobinsonGas.C:40-45),
# so Vc is per kmol; the material stores the critical specific volume in m3/kg.
def _rg2_6_vc_per_kmol(db, path):
    return float(db.getValue(path + '/criticalSpecificVolume')) * float(db.getValue(path + '/molecularWeight'))


# GAP-V02-11 / GAP-V02-16: the absolute energies (etc/codeTemplates/dynamicCode/fluidThermo:28-34,
# psiuMulticomponentThermo:26). Internal-energy forms pair with e* thermo models and read Cv.
def _energy_is_internal(energy) -> bool:
    from foamflow.openfoam.v13.absolute_energy import is_internal
    return is_internal(energy)


def _xiEnergy(db, mid) -> str:
    """The premixed (heheuPsiThermo) energy: the material's stored energy when it is one of the
    template's two (psiuMulticomponentThermo:26), else absoluteEnthalpy."""
    try:
        path = MaterialDB.getXPath(mid)
        stored = db.getValue(path + '/thermoType/energy') if db.exists(path + '/thermoType/energy') else ''
    except (LookupError, ValueError, TypeError):
        stored = ''
    return stored if stored in PREMIXED_XI_TEMPLATE_ENERGIES else 'absoluteEnthalpy'


def _xiThermoWord(word, energy) -> str:
    if not _energy_is_internal(energy):
        return word
    return {'hConst': 'eConst', 'hPolynomial': 'ePolynomial'}.get(word, word)


def region_density_specification(db, mid) -> DensitySpecification:
    """T8-S2 D6: the one density-law rule (see the note in _constructFluid).

    Read by _constructFluid (energy on) and by the energy-off
    physicalProperties branch, so the written equationOfState is the same
    whichever way the Energy switch stands. v13 basicThermo.C:310 reads the
    equation of state only from physicalProperties thermoType."""
    path = MaterialDB.getXPath(mid)
    densitySpec = DensitySpecification(db.getValue(path + '/density/specification'))
    if _mrmp.region_compressible(_mrmp.writing_region()) and densitySpec == DensitySpecification.CONSTANT:  # MRMP
        if MaterialDB.getPhase(mid) == Phase.GAS and not _phaseKeepsStoredDensity():  # LWB-112, PF-27
            _p_abs = 101325.0
            try:
                _p_op = float(db.getValue('/general/operatingConditions/pressure') or 0)
                _p_init = 0.0
                for _pv in db.getList('/regions/region/initialization/initialValues/pressure') or []:
                    try:
                        _p_init = max(_p_init, float(_pv))
                    except (TypeError, ValueError):
                        pass
                _p_abs = _p_op + _p_init
            except (LookupError, ValueError, TypeError):
                pass
            if _p_abs > 1000.0:
                densitySpec = DensitySpecification.PERFECT_GAS
    return densitySpec


# SP-009: a premixed (heheuPsiThermo) reactants/products block bound to a
# MIXTURE material was written from the mixture's own thermodynamics, which the
# Mixture dialog never lets anyone fill (it sets only the specification; the
# values live on the species), so it came out Cp 0 / Hf 0 and v13 stopped with
# sigFpe in the Newton T iteration (thermoI.H:240 divides by Cp). The block is
# now the species mixed by the region's initial mass fractions, by v13's own
# mixing rules: specie W = sumY/sum(Y/W) (specieI.H:105-114); hConst/eConst
# Cp|Cv, Hf, hsRef|esRef linear in Y (hConstThermoI.H:159-191); hPolynomial
# Hf, Sf, CpCoeffs linear in Y (mass-based, hPolynomialThermo.C:40-58); JANAF
# coefficients linear in Y on the R-scaled (per-mass) form, Tlow max, Thigh min,
# Tcommon equal (janafThermo.C:76-77, janafThermoI.H:274-321). A table
# specification is left to the mixture's own block. Defined last so no cited
# line above moves (FF-H712).
def _xiSpeciesDerived(rname, mid, tModel, specificHeatSpec, transportSpec, db, energy, densitySpec=None) -> dict:
    """SP-009: the species-derived thermodynamics, specie and transport of a
    premixedXi reactants/products block (empty for a non-mixture material)."""
    derived = _xiSpeciesDerivedThermo(rname, mid, specificHeatSpec, db, energy, densitySpec)
    derived.update(_xiSpeciesDerivedTransport(rname, mid, tModel, transportSpec, db))
    return derived


def _xiSpeciesDerivedThermo(rname, mid, specificHeatSpec, db, energy, densitySpec=None) -> dict:
    if specificHeatSpec == SpecificHeatSpecification.TABLE:
        return {}
    Y = _xiSpeciesMassFractions(rname, mid)
    if not Y:
        return {}

    W = {}
    for sid in Y:
        W[sid] = float(_mixtureSpecie(db, MaterialDB.getXPath(sid))['molWeight'])
    Wmix = 1.0 / sum(y / W[sid] for sid, y in Y.items())
    return _xiMixThermo(Y, W, Wmix, specificHeatSpec, db, energy, mid, densitySpec)


def _xiSpeciesMassFractions(rname, mid) -> dict:
    """{specie mid: mass fraction} of a mixture from the region's initial
    composition, normalised; {} for a non-mixture or a mixture without species."""
    if not mid or MaterialDB.getType(mid) != MaterialType.MIXTURE:
        return {}
    species = list(MaterialDB.getSpecies(mid))
    if not species:
        return {}
    from foamflow.coredb.initialization_db import InitializationDB
    initXpath = InitializationDB.getXPath(rname) + '/initialValues/species'
    fractions = dict(MaterialDB.getMaterialComposition(initXpath, mid) or [])
    weights = {sid: max(0.0, float(fractions.get(sid, 0.0))) for sid in species}
    total = sum(weights.values())
    if total <= 0:
        # No usable initial composition (the zero-sum refusal, SP-012, covers
        # an all-zero one): the primary specie is the carrier, as Ydefault is.
        primary = MaterialDB.getPrimarySpecie(mid) or species[0]
        weights = {sid: (1.0 if sid == primary else 0.0) for sid in species}
        total = 1.0
    return {sid: w / total for sid, w in weights.items() if w > 0}


def _xiMixThermo(Y, W, Wmix, specificHeatSpec, db, energy, mid, densitySpec=None) -> dict:
    per = {sid: _mixtureThermodynamics(specificHeatSpec, db, MaterialDB.getXPath(sid), energy, densitySpec) for sid in Y}
    if any(not d for d in per.values()):
        return {}
    first = per[next(iter(Y))]
    thermo = {}
    if specificHeatSpec == SpecificHeatSpecification.JANAF:
        tcommon = {float(d['Tcommon']) for d in per.values()}
        if len(tcommon) > 1:
            names = ', '.join(MaterialDB.getName(sid) for sid in Y)
            raise ValueError(
                f"Premixed combustion: the species of mixture "
                f"'{MaterialDB.getName(mid)}' ({names}) have different JANAF "
                f"common temperatures, and OpenFOAM v13 cannot mix JANAF "
                f"species whose Tcommon differs (janafThermoI.H:291-303). Give "
                f"them one common temperature on Setup > Materials.")
        thermo['Tlow'] = '%.10g' % max(float(d['Tlow']) for d in per.values())
        thermo['Thigh'] = '%.10g' % min(float(d['Thigh']) for d in per.values())
        thermo['Tcommon'] = '%.10g' % tcommon.pop()
        for key in ('highCpCoeffs', 'lowCpCoeffs'):
            n = max(len(d[key]) for d in per.values())
            mixed = [0.0] * n
            for sid, y in Y.items():
                for i, a in enumerate(per[sid][key]):
                    mixed[i] += y * float(a) / W[sid]
            thermo[key] = ['%.10g' % (Wmix * a) for a in mixed]
    else:
        for key, value in first.items():
            if key == 'Tref':
                thermo[key] = value  # v13 keeps the first Tref (hConstThermoI.H:170-182)
            elif isinstance(value, (list, tuple)):
                n = max(len(per[sid][key]) for sid in Y)
                mixed = [0.0] * n
                for sid, y in Y.items():
                    for i, a in enumerate(per[sid][key]):
                        mixed[i] += y * float(a)
                thermo[key] = mixed
            else:
                thermo[key] = '%.10g' % sum(y * float(per[sid].get(key, 0) or 0) for sid, y in Y.items())
    return {'thermodynamics': thermo, 'specie': {'molWeight': '%.10g' % Wmix}}


# SP-009 (transport half): the same block's transport came from the mixture
# material's own transport, which the Mixture dialog cannot edit either (the
# default const mu 1.0 Pa s made the regenerated D_single_premixed diverge at
# step 14; with the species' viscosity it runs). Mixed by v13's rules: const mu
# linear in Y and Pr through rPr (1/rPr = sum Y/rPr_i, i.e. Pr linear),
# constTransportI.H:104-131; sutherland As, Ts linear, sutherlandTransportI.H:
# 147-148; polynomial coefficients linear. Other specifications keep the
# mixture's own block.
_XI_MIXABLE_TRANSPORT = (TransportSpecification.CONSTANT, TransportSpecification.SUTHERLAND,
                         TransportSpecification.POLYNOMIAL)


def _xiSpeciesDerivedTransport(rname, mid, tModel, transportSpec, db) -> dict:
    if transportSpec not in _XI_MIXABLE_TRANSPORT:
        return {}
    Y = _xiSpeciesMassFractions(rname, mid)
    if not Y:
        return {}
    per = {sid: _mixtureTransport(tModel, transportSpec, db, MaterialDB.getXPath(sid)) for sid in Y}
    if any(not d for d in per.values()):
        return {}
    mixed = {}
    for key, value in per[next(iter(Y))].items():
        if isinstance(value, (list, tuple)):
            n = max(len(per[sid][key]) for sid in Y)
            acc = [0.0] * n
            for sid, y in Y.items():
                for i, a in enumerate(per[sid][key]):
                    acc[i] += y * float(a)
            mixed[key] = acc
        else:
            mixed[key] = '%.10g' % sum(y * float(per[sid][key]) for sid, y in Y.items())
    return {'transport': mixed}


# ---- T8-S5 P4 (2026-11-23): a thermo cloud on a carrier that is not a species mixture ------------------
# OpenFOAM 13 builds the parcel composition from the CARRIER physicalProperties `liquids` and `solids`
# (parcelThermo.C:30-63) and CompositionModel.C:66-72 asks for both component lists, so a legacy
# thermodynamicParcel (singlePhaseMixture) on a pure carrier stopped with "solids requested, but object is
# not allocated": _constructSLGThermo writes the tables only for a mixture carrier. The v13 tutorial
# multiRegion/film/cylinderVoF (a pure air carrier with a thermoCloud) writes `solids {}` and
# `liquids { H2O; }` (constant/VoF/physicalProperties.air:50-58). Appended so no cited line moves.

def pureCarrierLiquidName(mid: str):
    """The liquids keyword of a cloud liquid on a pure carrier: the OpenFOAM liquidProperties class (bare
    keyword) when the material's chemical formula is one and no liquid properties are stored, else the
    material's OpenFOAM name when it stores liquid properties (written in full), else None (no v13 liquid
    can be written for it)."""
    db = CoreDBReader()
    xpath = MaterialDB.getXPath(mid)
    try:
        formula = str(MaterialDB.getChemicalFormula(mid) or '')
    except (LookupError, ValueError, TypeError):
        formula = ''
    if hasGenericLiquid(db, xpath):
        return MaterialDB.getOpenfoamName(mid)
    if formula in BUILTIN_LIQUID_CLASSES:
        return formula
    return None


def pureCarrierCloudSLG(rname: str, mid: str = None) -> dict:
    """{'liquids', 'solids'} for the clouds of a region whose carrier material (``mid``, default the region's) is
    not a mixture, named as cloud_properties writes the composition (CloudProperties._resolveSpecieName); {} for a mixture."""
    if MaterialDB.getType(mid or RegionDB.getMaterial(rname)) == MaterialType.MIXTURE:
        return {}
    db = CoreDBReader()
    data = {'liquids': {}, 'solids': {}}
    for mid in DPMModelManager.dropletCompositionMaterials():
        phase = MaterialDB.getPhase(mid)
        xpath = MaterialDB.getXPath(mid)
        if phase == Phase.LIQUID:
            name = pureCarrierLiquidName(mid)
            if name is None:
                continue          # refused at save (cloud_rule_errors, legacy_liquid_message)
            data['liquids'][name] = genericLiquidDict(db, xpath) if hasGenericLiquid(db, xpath) else None
        elif phase == Phase.SOLID:
            builtin = builtinSolidClass(db, xpath)
            if builtin:
                data['solids'][builtin] = None
            else:
                data['solids'][MaterialDB.getOpenfoamName(mid)] = {
                    'defaultCoeffs': 'no',
                    'rho': db.getValue(xpath + '/density/constant'),
                    'Cp': db.getValue(xpath + '/specificHeat/constant'),
                    'kappa': db.getValue(xpath + '/transport/thermalConductivity'),
                    'Hf': (db.getValue(xpath + '/standardStateEnthalpy')
                           if db.exists(xpath + '/standardStateEnthalpy') else 0),
                    'emissivity': db.getValue(xpath + '/emissivity'),
                }
    return data


def _single_step_equation(mech: dict) -> str:
    """RX2-001: the one reaction a single-step model reads. In reactionList mode
    that is the single enabled row (the save refuses any other count), so the
    fuel follows the reaction written to combustionProperties."""
    if mech.get('mode') == 'reactionList':
        from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
        rows = [r for r in (SpeciesCombustionModelDB.getReactionList() or []) if r.get('enabled') is not False]
        return str(rows[0].get('equation') or '') if len(rows) == 1 else ''
    return mech.get('singleReactionEquation', '') or ''


# FF-0793 (appended so no cited line moves, FF-H712): the thermo gate judges the density the
# writer EMITS, not the one stored. region_density_specification writes a constant-density gas
# of a compressible, non-Euler case with an absolute pressure above 1000 Pa as perfectGas, so
# its admission is asked about perfectGas (as FF-0128 asks the premixed table about
# premixedEmittedSpecifications). Everything else is judged as selected.
def emittedDensitySpecification(phase, density, db=None):
    """The density specification region_density_specification would write for this selection."""
    try:
        density = DensitySpecification(getattr(density, 'value', density))
        phase = Phase(getattr(phase, 'value', phase))
    except ValueError:
        return density
    if not (density == DensitySpecification.CONSTANT and phase == Phase.GAS):
        return density
    try:
        if not _mrmp.region_compressible(_mrmp.writing_region()) or _phaseKeepsStoredDensity():  # MRMP, PF-27
            return density
        from foamflow.coredb import coredb
        db = db or coredb.CoreDB()
        p_abs = 101325.0
        try:
            p_op = float(db.getValue('/general/operatingConditions/pressure') or 0)
            p_init = 0.0
            for pv in db.getList('/regions/region/initialization/initialValues/pressure') or []:
                try:
                    p_init = max(p_init, float(pv))
                except (TypeError, ValueError):
                    pass
            p_abs = p_op + p_init
        except (LookupError, ValueError, TypeError):
            pass
    except Exception:  # noqa: BLE001 - no case open: judged as selected
        return density
    return DensitySpecification.PERFECT_GAS if p_abs > 1000.0 else density


# ---- MRMP / FF-0841: the region being written ----------------------------------------------------------
# The helpers above that take no region (_isEulerWrite, _solverCmd, region_density_specification) read the
# module of the region _constructFluid is building (v13/region_module.writing_region): in a multi-region case
# that is the region's module (findSolver(rname)), not foamMultiRun. Appended so no cited line moves.
from foamflow.openfoam.v13 import region_module as _mrmp  # noqa: E402

_constructFluidOutsideRegion = _constructFluid


def _constructFluid(rname: str, mid: str = None, energy: str = None):  # noqa: F811
    with _mrmp.building_region(rname):
        return _constructFluidOutsideRegion(rname, mid, energy)


_constructFluid.__wrapped__ = _constructFluidOutsideRegion


# ---- MRMP (lane B hand-back): _isEulerWrite per region outside a _constructFluid build ------------------------
# A caller that names only a material (region_density_specification(db, mid) from physical_properties / rho,
# _isEulerSolidPhase(mid)) ran with no region set and so asked the case command (foamMultiRun in a multi-region
# case). It now runs in the material's region when exactly one region holds the material; a material shared by
# several regions keeps the case answer (the caller must set building_region itself).
def _only_region_of_mid(mid):
    if not mid or _mrmp.writing_region() is not None:
        return None
    try:
        from foamflow.coredb import coredb
        regions = list(coredb.CoreDB().getRegions())
    except Exception:  # noqa: BLE001 - no case open
        return None
    if len(regions) < 2:
        return None
    holders = [r for r in regions
               if str(mid) in [str(m) for m in [RegionDB.getMaterial(r)] + list(RegionDB.getSecondaryMaterials(r))]]
    return holders[0] if len(holders) == 1 else None


def _in_region_of_mid(fn):
    def wrapper(*args, **kwargs):
        mid = kwargs.get('mid', args[-1] if args else None)
        rname = _only_region_of_mid(mid)
        if rname is None:
            return fn(*args, **kwargs)
        with _mrmp.building_region(rname):
            return fn(*args, **kwargs)
    wrapper.__wrapped__ = fn
    wrapper.__name__ = fn.__name__
    return wrapper


region_density_specification = _in_region_of_mid(region_density_specification)  # (db, mid)
_isEulerSolidPhase = _in_region_of_mid(_isEulerSolidPhase)                      # (mid)


# ---- GW.7 PF-8 (2026-12-11): Cp - Cv is the equation of state's, not the phase's -----------------------
# OpenFOAM 13, src/thermophysicalModels/specie/equationOfState/*/*I.H, CpMCv(p, T): R for perfectGas
# (perfectGasI.H:123) and incompressiblePerfectGas (:168); 0 for rhoConst, Boussinesq, linear, icoPolynomial,
# rPolynomial, rhoTabulated, icoTabulated and adiabaticPerfectFluid, so there Cv = Cp whatever the phase is.
# Two depend on p and T and a single Cv cannot hold them: perfectFluid (perfectFluidI.H:141) is a liquid law and
# keeps Cv = Cp; PengRobinsonGas (PengRobinsonGasI.H:304-329) takes R, its value at low pressure.
GAS_CONSTANT_EQUATIONS_OF_STATE = ('perfectGas', 'incompressiblePerfectGas', 'PengRobinsonGas')


def _cpMinusCv(densitySpec, db, path) -> float:
    """v13's CpMCv [J/kg/K] for the equation of state written with ``densitySpec`` (the material's own when
    None); an equation-of-state variant of the material (material_extras.applyFluidVariants) replaces it."""
    if densitySpec is None:
        densitySpec = DensitySpecification(db.getValue(path + '/density/specification'))
    if EQUATION_OF_STATES.get(densitySpec) not in GAS_CONSTANT_EQUATIONS_OF_STATE or _eosVariant(db, path):
        return 0.0
    return 8314.46261815324 / float(db.getValue(path + '/molecularWeight'))


def _eosVariant(db, path) -> str:
    """linear, adiabaticPerfectFluid or icoTabulated (each with CpMCv 0) when the material names one."""
    return (db.getValue(path + '/eosVariant') or '').strip() if db.exists(path + '/eosVariant') else ''


# ---- GW.7 PF-27 (2026-12-11): a phase of a compressible VoF region keeps its stored density law ---------------
# v13 compressibleVoF/climbingRod, CHT/VoFcoolingCylinder2D, film/cylinderVoF and film/VoFToFilm run the gas
# phase on rhoConst (physicalProperties.air), whose psi is 0 (rhoConstI.H). So only a single-phase gas is
# written as perfectGas. Read by region_density_specification and by the admission check
# (emittedDensitySpecification), so what is judged is what is written.
COMPRESSIBLE_VOF_MODULES = ('compressibleVoF', 'compressibleMultiphaseVoF')


def _phaseKeepsStoredDensity() -> bool:
    """True while writing a multiphaseEuler (LWB-112) or a compressible VoF region."""
    if _isEulerWrite():
        return True
    from foamflow.openfoam.solver import SolverNotFound, findSolver
    try:
        return getattr(findSolver(_mrmp.writing_region()), 'solver_module', '') in COMPRESSIBLE_VOF_MODULES
    except SolverNotFound:
        return False
    except Exception as exc:  # noqa: BLE001 - reported; the single-phase rule then holds
        writer_fault('thermophysical_properties._phaseKeepsStoredDensity', exc)
        return False
