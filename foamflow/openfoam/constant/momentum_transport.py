# -*- coding: utf-8 -*-
from __future__ import annotations

import re
from typing import Optional

from PyFoam.Basics.FoamFileGenerator import FoamFileGenerator

from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile
from foamflow.base.material.material import TransportSpecification
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.numerical_db import NumericalDB
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB
from foamflow.openfoam.file_system import FileSystem
from foamflow.openfoam.v13.turbulence_registry import TurbulenceRegistry


def insert_raw_in_block(content: str, block_name: str, raw_text: str) -> str:
    pattern = re.compile(rf'\b{block_name}\b\s*\{{')
    match = pattern.search(content)
    if not match:
        return content
    
    start_idx = match.end()
    brace_count = 1
    end_idx = -1
    for i in range(start_idx, len(content)):
        if content[i] == '{':
            brace_count += 1
        elif content[i] == '}':
            brace_count -= 1
            if brace_count == 0:
                end_idx = i
                break
                
    if end_idx == -1:
        return content
        
    prefix = content[:end_idx]
    suffix = content[end_idx:]
    
    raw_formatted = "\n"
    for line in raw_text.strip().splitlines():
        raw_formatted += f"        {line}\n"
    
    return prefix + raw_formatted + suffix


class MomentumTransport(DictionaryFile):
    def __init__(self, rname: str, name: str = 'momentumTransport'):
        super().__init__(FileSystem.caseRoot(), self.constantLocation(rname), name)
        self._rname = rname
        self._db = CoreDBReader()

    def build(self) -> MomentumTransport:
        if self._data is not None:
            return self

        simulation_type = TurbulenceModelsDB.getSimulationType()
        model_key = TurbulenceModelsDB.getModelKey()
        turbulence = TurbulenceModelsDB.getTurbulence()
        print_coeffs = TurbulenceModelsDB.getPrintCoeffs()

        if simulation_type == 'laminar':
            self._data = {
                'simulationType': 'laminar'
            }
            self._constructLaminarProperties()
        elif simulation_type == 'RAS':
            self._data = {
                'simulationType': 'RAS',
                'RAS': {
                    'model': model_key,
                    'turbulence': 'on' if turbulence else 'off',
                    'printCoeffs': 'on' if print_coeffs else 'off',
                }
            }
            max_visc = self._getMaxViscosityRatio()
            if max_visc is not None:
                # v13 spells this `nutMaxCoeff` -- `viscosityRatioMax` appears
                # NOWHERE in its source, so the entry we used to write was read
                # by nothing and the GUI's Maximum Viscosity Ratio control had
                # no effect whatsoever. OpenFOAM then applied its own 1e5
                # default, which clips an atmospheric boundary layer hard:
                # turbineSiting needs nut ~15 m2/s against nu ~1.5e-5, a ratio
                # near 1e6, and its tutorial sets nutMaxCoeff 1e8.
                self._data['RAS']['nutMaxCoeff'] = max_visc

            # Coeffs block
            model_entry = TurbulenceRegistry.instance().get_model(model_key)
            if model_entry and model_entry.coeff_path:
                coeffs = {}
                for name, info in model_entry.coefficients.items():
                    val = TurbulenceModelsDB.getCoeffValue(model_key, name)
                    if val is None:
                        val = str(info['default'])
                    coeffs[name] = val

                # Special ABL Inlet case for kEpsilon
                if model_key == 'kEpsilon':
                    has_abl = False
                    boundaries = self._db.getBoundaryConditions(self._rname)
                    for _, _, type_ in boundaries:
                        if type_ == 'ablInlet':
                            has_abl = True
                            break
                    if has_abl:
                        coeffs['Cmu'] = '0.09'
                        coeffs['C1'] = '1.44'
                        coeffs['C2'] = '1.92'
                        coeffs['sigmaEps'] = '1.11'

                coeffs['Prt'] = TurbulenceModelsDB.getEnergyPrandtlNumber()
                coeffs['Sct'] = TurbulenceModelsDB.getTurbulentSchmidtNumber()

                self._data['RAS'][model_entry.coeff_path] = coeffs
        elif simulation_type in ('LES', 'DES'):
            delta_model = TurbulenceModelsDB.getDeltaModel()
            self._data = {
                'simulationType': 'LES',
                'LES': {
                    'model': model_key,
                    'turbulence': 'on' if turbulence else 'off',
                    'printCoeffs': 'on' if print_coeffs else 'off',
                    'delta': delta_model,
                }
            }
            max_visc = self._getMaxViscosityRatio()
            if max_visc is not None:
                self._data['LES']['nutMaxCoeff'] = max_visc

            # Coeffs block
            model_entry = TurbulenceRegistry.instance().get_model(model_key)
            if model_entry and model_entry.coeff_path:
                coeffs = {}
                for name, info in model_entry.coefficients.items():
                    val = TurbulenceModelsDB.getCoeffValue(model_key, name)
                    if val is None:
                        val = str(info['default'])
                    coeffs[name] = val
                coeffs['Sct'] = TurbulenceModelsDB.getTurbulentSchmidtNumber()
                self._data['LES'][model_entry.coeff_path] = coeffs

            # Delta coeffs block
            self._constructDeltaCoeffs(delta_model)

        return self

    def _constructLaminarProperties(self):
        xpath = MaterialDB.getXPath(RegionDB.getMaterial(self._rname))
        if not self._db.exists(xpath + '/transport/specification'):
            return
        transportSpec = TransportSpecification(self._db.getValue(xpath + '/transport/specification'))
        # OpenFOAM v13 registers the British spelling and only the British
        # spelling: `generalisedNewtonian` in laminar{compressible,
        # incompressible,filmCompressible}MomentumTransportModel. The American
        # spelling is in no runtime-selection table, so every non-Newtonian
        # material aborted at model construction.
        #
        # The coefficient sets below are exactly what each model's read() takes
        # from `optionalSubDict(typeName + "Coeffs")`, and nothing else. Two
        # rules the sources impose that are easy to get wrong:
        #
        #   * `nu0` is never a dictionary keyword anywhere in the
        #     generalisedNewtonian tree. v13 passes it into nu(nu0, strainRate)
        #     from the viscosity object, i.e. from physicalProperties/nu, which
        #     PhysicalProperties writes as the zero-shear viscosity.
        #   * CrossPowerLaw and BirdCarreau read `tauStar` XOR the natural-time
        #     coefficient -- `if (coeffs.found("tauStar")) ... else m_.read()`.
        #     Emitting both means the natural time is silently discarded, so
        #     tauStar is left out rather than written as a placeholder zero.
        if transportSpec == TransportSpecification.CROSS_POWER_LAW:
            self._data['laminar'] = {
                'model': 'generalisedNewtonian',
                'viscosityModel': 'CrossPowerLaw',
                'CrossPowerLawCoeffs': {
                    'nuInf': self._db.getValue(xpath + '/transport/cross/infiniteShearViscosity'),
                    'm': self._db.getValue(xpath + '/transport/cross/naturalTime'),
                    'n': self._db.getValue(xpath + '/transport/cross/powerLawIndex'),
                }
            }
        elif transportSpec == TransportSpecification.HERSCHEL_BULKLEY:
            self._data['laminar'] = {
                'model': 'generalisedNewtonian',
                'viscosityModel': 'HerschelBulkley',
                'HerschelBulkleyCoeffs': {
                    'tau0': self._db.getValue(xpath + '/transport/herschelBulkley/yieldStressThreshold'),
                    'k': self._db.getValue(xpath + '/transport/herschelBulkley/consistencyIndex'),
                    'n': self._db.getValue(xpath + '/transport/herschelBulkley/powerLawIndex')
                }
            }
        elif transportSpec == TransportSpecification.BIRD_CARREAU:
            self._data['laminar'] = {
                'model': 'generalisedNewtonian',
                'viscosityModel': 'BirdCarreau',
                'BirdCarreauCoeffs': {
                    'nuInf': self._db.getValue(xpath + '/transport/carreau/infiniteShearViscosity'),
                    'k': self._db.getValue(xpath + '/transport/carreau/relaxationTime'),
                    'n': self._db.getValue(xpath + '/transport/carreau/powerLawIndex'),
                    'a': self._db.getValue(xpath + '/transport/carreau/linearityDeviation')
                }
            }
        elif transportSpec == TransportSpecification.POWER_LAW:
            self._data['laminar'] = {
                'model': 'generalisedNewtonian',
                'viscosityModel': 'powerLaw',
                'powerLawCoeffs': {
                    'nuMax': self._db.getValue(xpath + '/transport/nonNewtonianPowerLaw/maximumViscosity'),
                    'nuMin': self._db.getValue(xpath + '/transport/nonNewtonianPowerLaw/minimumViscosity'),
                    'k': self._db.getValue(xpath + '/transport/nonNewtonianPowerLaw/consistencyIndex'),
                    'n': self._db.getValue(xpath + '/transport/nonNewtonianPowerLaw/powerLawIndex')
                }
            }
        elif transportSpec == TransportSpecification.CASSON:
            self._data['laminar'] = {
                'model': 'generalisedNewtonian',
                'viscosityModel': 'Casson',
                'CassonCoeffs': {
                    'm': self._db.getValue(xpath + '/transport/casson/m'),
                    'tau0': self._db.getValue(xpath + '/transport/casson/tau0'),
                    'nuMin': self._db.getValue(xpath + '/transport/casson/minimumViscosity'),
                    'nuMax': self._db.getValue(xpath + '/transport/casson/maximumViscosity'),
                }
            }
        elif transportSpec == TransportSpecification.STRAIN_RATE_FUNCTION:
            # v13 builds this one with
            #   Function1<scalar>::New("function", dimless/dimTime,
            #                          dimKinematicViscosity, coeffs)
            # so the coefficient is a Function1 keyed `function`, mapping strain
            # rate to kinematic viscosity -- an arbitrary measured rheology
            # curve, which is the whole reason the model exists.
            from foamflow.base.base import Function1Scalar
            from foamflow.openfoam.dictionary_helper import DictionaryHelper
            fn = Function1Scalar.fromElement(
                self._db.getElement(xpath + '/transport/strainRateFunction/function'))
            self._data['laminar'] = {
                'model': 'generalisedNewtonian',
                'viscosityModel': 'strainRateFunction',
                'strainRateFunctionCoeffs': {
                    'function': DictionaryHelper().function1ScalarValue(fn),
                }
            }

    def _constructDeltaCoeffs(self, delta_model: str):
        if delta_model == 'IDDESDelta':
            self._data['LES']['IDDESDeltaCoeffs'] = {
                'hmax': 'maxDeltaxyzCubeRoot',
                'maxDeltaxyzCubeRootCoeffs': {}
            }
        elif delta_model == 'vanDriest':
            self._data['LES']['vanDriestCoeffs'] = {
                'delta': 'cubeRootVol',
                'cubeRootVolCoeffs': {
                    'deltaCoeff': 2.0,
                },
                'kappa': 0.41,
                'Aplus': 26,
                'Cdelta': 0.158,
                'calcInterval': 1
            }
        elif delta_model == 'cubeRootVol':
            self._data['LES']['cubeRootVolCoeffs'] = {
                'deltaCoeff': 1
            }
        elif delta_model == 'smooth':
            self._data['LES']['smoothCoeffs'] = {
                'delta': 'cubeRootVol',
                'cubeRootVolCoeffs': {
                    'deltaCoeff': 1,
                },
                'maxDeltaRatio': 1.1
            }
        elif delta_model == 'Prandtl':
            # PrandtlDelta wraps a geometric delta: its constructor calls
            # LESdelta::New on dict.subDict("PrandtlCoeffs"), a plain subDict
            # rather than an optional one, so the block and the inner `delta`
            # are both mandatory -- omitting them is a FatalIOError, not a
            # defaulted value. Cdelta and kappa ARE optional
            # (PrandtlDelta.C:57-66); written explicitly so the case records
            # what it ran with.
            self._data['LES']['PrandtlCoeffs'] = {
                'delta': 'cubeRootVol',
                'cubeRootVolCoeffs': {
                    'deltaCoeff': 1,
                },
                'Cdelta': 0.158,
            }
            self._data['LES']['kappa'] = 0.41

    def _getMaxViscosityRatio(self) -> Optional[str]:
        xpath = NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/advanced/limits/maximumViscosityRatio'
        if self._db.exists(xpath):
            return self._db.getValue(xpath)
        return None

    def write(self):
        raw_momentum = TurbulenceModelsDB.getRawMomentumTransport()
        if raw_momentum:
            forbidden = ['simulationType', 'model', 'turbulence']
            for word in forbidden:
                if re.search(rf'\b{word}\b', raw_momentum):
                    raise ValueError(f"Raw expert override cannot contain the forbidden keyword '{word}'")
        super().write()

    def _write(self, processorNo=None):
        path = self.fullPath(processorNo)
        if self._data:
            path.parent.mkdir(parents=True, exist_ok=True)
            content = str(FoamFileGenerator(self._data, header=self._header))

            # Apply expert overrides via text insertion
            raw_momentum = TurbulenceModelsDB.getRawMomentumTransport()
            raw_coeffs = TurbulenceModelsDB.getRawModelCoeffs()

            if raw_coeffs:
                model_key = TurbulenceModelsDB.getModelKey()
                model_entry = TurbulenceRegistry.instance().get_model(model_key)
                coeff_path = model_entry.coeff_path if (model_entry and model_entry.coeff_path) else f'{model_key}Coeffs'
                content = insert_raw_in_block(content, coeff_path, raw_coeffs)

            if raw_momentum:
                sim_type = TurbulenceModelsDB.getSimulationType()
                if sim_type in ('RAS', 'LES'):
                    content = insert_raw_in_block(content, sim_type, raw_momentum)

            with open(path, 'w', encoding='utf-8') as f:
                f.write(content)
        else:
            path.unlink(missing_ok=True)
