#!/usr/bin/env python
# -*- coding: utf-8 -*-

import re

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
from foamflow.coredb.numerical_db import NumericalDB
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
    DensitySpecification.PERFECT_FLUID              : 'perfectFluid'
}


THERMO = {
    SpecificHeatSpecification.CONSTANT    : 'hConst',
    SpecificHeatSpecification.POLYNOMIAL  : 'hPolynomial',
    SpecificHeatSpecification.JANAF       : 'janaf',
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
    'MB', 'N2', 'aC10H7CH3', 'bC10H7CH3', 'nC3H8O',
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
    if (materialType == MaterialType.NONMIXTURE
            and db.exists(path + '/thermoType/properties')
            and db.getValue(path + '/thermoType/properties') == 'liquid'):
        # OpenFOAM's liquidProperties classes are keyed by chemical formula (H2O, …).
        specie = db.getValue(path + '/chemicalFormula') if db.exists(path + '/chemicalFormula') else ''
        if specie in BUILTIN_LIQUID_CLASSES:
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
                'mixture': {specie: None},
            }

    tModel = TurbulenceModelsDB.getModel()
    transportSpec = TransportSpecification(db.getValue(path + '/transport/specification'))
    specificHeatSpec = SpecificHeatSpecification(db.getValue(path + '/specificHeat/specification'))
    densitySpec = DensitySpecification(db.getValue(path + '/density/specification'))
    if GeneralDB.isCompressible() and densitySpec == DensitySpecification.CONSTANT:
        # Only gases default to a compressible (perfectGas) equation of state.
        # Liquids keep rhoConst — coercing a liquid to perfectGas makes its
        # density pressure-dependent and gives rho≈0 at low absolute pressure,
        # which divides-by-zero in the Courant-number calculation (FPE crash).
        # The same rho≈0 FPE hits a GAS at (near-)zero absolute operating
        # pressure — p=0 Euler tutorials (mixerVessel2DMRF) deliberately run
        # every phase rhoConst — so the coercion is gated on a physically
        # meaningful absolute pressure.
        if MaterialDB.getPhase(mid) == Phase.GAS:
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
        if GeneralDB.isCompressible():
            if not ModelsDB.isMultiphaseModelOn():
                try:
                    from foamflow.openfoam.v13.adapters.base import gravity_enabled
                    is_buoyant = gravity_enabled()
                except Exception:
                    is_buoyant = True
                # hePsiThermo (psi-based) is only valid with a gas equation of
                # state. Rho-based equations of state (rhoConst liquids,
                # Boussinesq, polynomial, ...) and buoyant cases require
                # heRhoThermo.
                psi_compatible = EQUATION_OF_STATES[densitySpec] in (
                    'perfectGas', 'incompressiblePerfectGas')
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
    if thermo['energy'] in ('sensibleInternalEnergy', 'internalEnergy'):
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
            'inertSpecie': MaterialDB.getOpenfoamName(db.getValue(path + '/mixture/primarySpecie'))
        }

        for specie, name in MaterialDB.getSpecies(mid).items():
            spath = MaterialDB.getXPath(specie)

            data['species'].append(name)
            data[name] = {
                'thermodynamics': _mixtureThermodynamics(specificHeatSpec, db, spath, thermo['energy']),
                'transport': _mixtureTransport(tModel, transportSpec, db, spath),
                'specie': _mixtureSpecie(db, spath)
            }
            if eos := _mixtureEquationOfState(densitySpec, db, spath):
                data[name]['equationOfState'] = eos
            data[name]['transport']['Dm'] = db.getValue(path + '/mixture/massDiffusivity')

        # Single-step combustion models (infinitelyFastChemistry, diffusion, FSD)
        # read a top-level ``fuel`` specie from the thermo dictionary; without it
        # the solver aborts with "keyword fuel is undefined in physicalProperties"
        # once the combustion model is constructed.
        if fuel := _combustionFuelSpecie(data['species']):
            data['fuel'] = fuel

        return data
    elif materialType == MaterialType.NONMIXTURE:
        mix = {
            'thermodynamics': _mixtureThermodynamics(specificHeatSpec, db, path, thermo['energy']),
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
    from foamflow.openfoam.v13.combustion_registry import CombustionRegistry
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB

    model = CombustionModelDB.getCombustionModel()
    if model in (CombustionModel.OFF, CombustionModel.PREMIXED):
        return None
    if CombustionRegistry.instance().uses_chemistry(model.value):
        return None

    mech = SpeciesCombustionModelDB.getReactionMechanismParams()
    equation = mech.get('singleReactionEquation', '') or ''
    if '=' not in equation:
        return None
    reactants = equation.split('=', 1)[0]
    for term in reactants.split('+'):
        specie = re.sub(r'^[\s\d.]+', '', term.strip())  # strip leading coeff
        if specie in species_names:
            return specie
    return None


def _mixtureEquationOfState(spec, db, path):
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
            'C': [float(n) for n in db.getValue(path + '/density/rPolynomial/C').split()]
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
            'Vc': db.getValue(path + '/criticalSpecificVolume'),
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


def _mixtureThermodynamics(specificHeatSpec, db, path, energy_type='sensibleEnthalpy'):
    data = None
    hf = db.getValue(path + '/standardStateEnthalpy') if db.exists(path + '/standardStateEnthalpy') else '0'
    is_internal = energy_type in ('sensibleInternalEnergy', 'internalEnergy')

    if specificHeatSpec == SpecificHeatSpecification.CONSTANT:
        cp = db.getValue(path + '/specificHeat/constant')
        if is_internal:
            # eConst reads Cv, but the material DB stores Cp. For a GAS the
            # two differ by the specific gas constant (Cv = Cp - R/M); writing
            # the Cp value under the Cv key misscales e<->T by ~40% for air
            # and drives the energy solve to negative temperatures
            # (depthCharge2D/3D, compressibleVoF angledDuct). Liquids/solids
            # are effectively incompressible (Cv ~= Cp) and keep the raw value.
            cv = cp
            try:
                if db.getValue(path + '/phase') == 'gas':
                    mw = float(db.getValue(path + '/molecularWeight'))
                    cv = f'{float(cp) - 8314.46261815324 / mw:g}'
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
                'Sf': 0,
                'CvCoeffs<8>': cpCoeffs
            }
        else:
            data = {
                'Hf': hf,
                'Sf': 0,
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

    return data


def _mixtureTransport(tModel, transportSpec, db, path):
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
            'Pr': str(pr)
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
        # v13 requires Pr here too -- without it the run aborts immediately with
        # "keyword Pr is undefined in dictionary .../transport"
        # (biconic25-55Run35). Older projects predate the field, so fall back to
        # the same 0.7 the other non-derivable branches use.
        try:
            pr = db.getValue(path + '/transport/sutherland/prandtlNumber') or '0.7'
        except LookupError:
            pr = '0.7'

        return {
            'As': as_,
            'Ts': ts,
            'Pr': pr
        }

    rho = float(db.getValue(path + '/density/constant'))

    if transportSpec == TransportSpecification.CROSS_POWER_LAW:
        return {
            'mu': rho * float(db.getValue(path + '/transport/cross/zeroShearViscosity')),
            'Pr': 0.7
        }

    if transportSpec == TransportSpecification.HERSCHEL_BULKLEY:
        return {
            'mu': rho * float(db.getValue(path + '/transport/herschelBulkley/zeroShearViscosity')),
            'Pr': 0.7
        }

    if transportSpec == TransportSpecification.BIRD_CARREAU:
        return {
            'mu': rho * float(db.getValue(path + '/transport/carreau/zeroShearViscosity')),
            'Pr': 0.7
        }

    if transportSpec == TransportSpecification.POWER_LAW:
        return {
            'mu': rho * float(db.getValue(path + '/transport/nonNewtonianPowerLaw/consistencyIndex')),
            'Pr': 0.7
        }


def _mixtureSpecie(db, path):
    mw = db.getValue(path + '/molecularWeight') if db.exists(path + '/molecularWeight') else '28.96'
    return {
        'nMoles': 1,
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

    thermo_solid_map = {
        SpecificHeatSpecification.CONSTANT: 'eConst',
        SpecificHeatSpecification.POLYNOMIAL: 'ePolynomial',
    }
    thermo = {
        'type': 'heSolidThermo',
        'mixture': 'pureMixture',
        'transport': TRANSPORT_SOLID[transportSpec],
        'thermo': thermo_solid_map.get(specificHeatSpec, 'eConst'),
        'equationOfState': EQUATION_OF_STATES[densitySpec],
        'specie': 'specie',
        'energy': 'sensibleInternalEnergy'
    }

    mix = {}
    mix['specie'] = {  # This value is not used for solid. The values are fake.
        'nMoles': 1,
        'molWeight': 100
    }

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
            'sf': 0,
            'CvCoeffs<8>': cpCoeffs
        }

    if transportSpec == TransportSpecification.CONSTANT:
        kk = db.getValue(path + '/transport/thermalConductivity')
        mix['transport'] = {
            'kappa': kk,
        }

    elif transportSpec == TransportSpecification.POLYNOMIAL:
        thermo['transport'] = 'polynomial'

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

    return {
        'thermoType': thermo,
        'mixture': mix
    }


def _constructSLGThermo(rname: str) -> dict:
    db = CoreDBReader()
    dictHelper = DictionaryHelper()

    data = {
        'liquids': {},
        'solids': {},
    }

    # Region property

    mid = RegionDB.getMaterial(rname)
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
            if name in BUILTIN_LIQUID_CLASSES:
                data['liquids'][name] = None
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

            data['liquids'][name] = {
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
                'pv': dictHelper.function1ScalarValue(saturationPressure),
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
            }

        elif phase == Phase.SOLID:  # SOLID supports only constant spec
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
                'h': _getEnthalpyValue(mid),
                'kappa': kappa,
                'Hf': 0,  # Heat of formation, For chemical reaction. Not used for now
                'emissivity': emissivity,  # Seems not used
                'W': molecularWeight,
                'nu': 0.3,  # Poisson's ratio. Seems not used. for Soot
                'E': 7000000000,  # Young's modulus, Seems not used. 7GPa for Soot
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

        energyModelOn = ModelsDB.isEnergyModelOn()
        self._data.update({
            'includeViscousDissipation': (
                'true'
                if db.getBool(NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/advanced/equations/energy/includeViscousDissipationTerms')
                   and energyModelOn
                else 'false'),
            'includeKineticEnergy': (
                'true'
                if db.getBool(NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/advanced//equations/energy/includeKineticEnergyTerms')
                   and energyModelOn
                else 'false'),
            'includePressureWork': (
                'true'
                if db.getBool(NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/advanced//equations/energy/includePressureWorkTerms')
                   and energyModelOn
                else 'false')
        })

        if ModelsDB.getFilmModel() != FilmModel.OFF and ModelsDB.getFilmParams().get('filmRegionName') == self._rname:
            mat = ModelsDB.getFilmMaterial()
            self._data['deltaWet'] = mat.get('deltaWet', 1e-8)
            self._data['sigma'] = mat.get('surfaceTension', 0.07)

        return self

    def _constructXiFluidThermo(self):
        self._data = _constructXiFluidThermo(self._rname)


PREMIXED_XI_THERMO_TYPE = 'heheuPsiThermo'

# The keywords the psiuMulticomponentThermo template FIXES, and the two it
# leaves open.  Read off the sixteen registered type names of OpenFOAM-13 build
# 13-58ed5c2046ef, harvested from the compiled runtime-selection tables by
# foamToC:
#   tools/exhaustive_validation/contracts/openfoam_foundation_v13/
#   registry_snapshot.json -> tables.psiuMulticomponentThermo (count 16)
# e.g. heheuPsiThermo<homogeneousMixture<sutherland<janaf<perfectGas<specie>>,
#      absoluteEnthalpy>>>
# These are EMITTED keywords, not GUI keys; the two are not always spelled the
# same and it is the emitted one v13 looks up.
PREMIXED_XI_REGISTERED_MIXTURES = ('homogeneousMixture', 'inhomogeneousMixture',
                                   'leanInhomogeneousMixture', 'inhomogeneousEGRMixture')
PREMIXED_XI_REGISTERED_TRANSPORTS = ('const', 'sutherland')
PREMIXED_XI_REGISTERED_THERMOS = ('hConst', 'janaf')
PREMIXED_XI_REGISTERED_EQUATION_OF_STATE = 'perfectGas'
PREMIXED_XI_REGISTERED_ENERGY = 'absoluteEnthalpy'


def _refusePremixedThermoOutsideTable(mid, densitySpec, specificHeatSpec, transportSpec):
    """Refuse a premixed-Xi material whose specifications heheuPsiThermo cannot
    express (FF-0088).

    The ordinary fluid path composes its type name out of the heRhoThermo
    vocabulary, which is far larger; the premixed path joins the same selectors
    into a name looked up in psiuMulticomponentThermo, whose sixteen entries fix
    perfectGas and absoluteEnthalpy.  A combination outside it generates a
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
    if thermo['mixture'] not in PREMIXED_XI_REGISTERED_MIXTURES:
        bad.append(f"mixture '{thermo['mixture']}'")
    if thermo['transport'] not in PREMIXED_XI_REGISTERED_TRANSPORTS:
        bad.append(f"transport '{thermo['transport']}'")
    if thermo['thermo'] not in PREMIXED_XI_REGISTERED_THERMOS:
        bad.append(f"thermo '{thermo['thermo']}'")
    if thermo['equationOfState'] != PREMIXED_XI_REGISTERED_EQUATION_OF_STATE:
        bad.append(f"equationOfState '{thermo['equationOfState']}'")
    if thermo['energy'] != PREMIXED_XI_REGISTERED_ENERGY:
        bad.append(f"energy '{thermo['energy']}'")

    if bad:
        raise ValueError(
            f"The premixed thermoType FoamFlow composed is not one of the sixteen "
            f"types OpenFOAM v13 registers in psiuMulticomponentThermo: "
            + ', '.join(bad)
            + ". The case is not written, because v13 would abort at thermo "
              "construction and any substitution here would change the physics "
              "silently.")


def _constructXiFluidThermo(rname: str) -> dict:
    """heheuPsiThermo for XiFluid — premixed combustion (category-based mixtures).

    The premixed-Xi ``mixtureType`` selects the v13 heheuPsiThermo mixture label
    and the set of *roles* (mixture blocks) to emit:
      homogeneous       -> reactants, products
      inhomogeneous(*)  -> fuel, oxidant, burntProducts
    Each role binds to a material via ``mixtureRoles`` (SpeciesCombustionModelDB);
    an unbound role falls back to the region material so existing/homogeneous
    single-material cases are unchanged. There is NO tutorial/case-name branching.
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
            'thermodynamics': _mixtureThermodynamics(specificHeatSpec, db, path),
            'transport': _mixtureTransport(tModel, transportSpec, db, path),
            'specie': _mixtureSpecie(db, path),
        }
        if eos := _mixtureEquationOfState(densitySpec, db, path):
            block['equationOfState'] = eos
        if 'nMoles' not in block['specie']:
            block['specie']['nMoles'] = 1
        return {k: v for k, v in block.items() if v}

    # Top-level thermoType selectors derive from the first required role's material.
    namingMid = _roleMid(requiredRoles[0])
    _p, transportSpec, specificHeatSpec, densitySpec = _specs(namingMid)

    # An inviscid run and the generalised-Newtonian laws are both emitted as the
    # const transport, so the specification that reaches the type name is not
    # always the one the dialog holds. Validate what is EMITTED, not the GUI key.
    effectiveTransportSpec = (
        TransportSpecification.CONSTANT
        if (tModel == TurbulenceModel.INVISCID
            or MaterialDB.isNonNewtonianSpecification(transportSpec))
        else transportSpec)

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
        'thermo': THERMO[specificHeatSpec],
        'equationOfState': EQUATION_OF_STATES[densitySpec],
        'specie': 'specie',
        'energy': 'absoluteEnthalpy',
    }
    _refuseUnregisteredPremixedThermoType(thermo)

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

