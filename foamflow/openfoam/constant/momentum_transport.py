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
            self._constructLaminarProperties(); __import__('foamflow.openfoam.v13.single_phase_stress', fromlist=['x']).apply_stress_model(self._data, self._rname)  # LWB-088
        elif simulation_type == 'RAS':
            self._data = {
                'simulationType': 'RAS',
                'RAS': {
                    'model': model_key,
                    'turbulence': 'on' if turbulence else 'off',
                    # FA-RG-3: printCoeffs is read by no OpenFOAM 13 source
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
            kMin = TurbulenceModelsDB.getOptionalSetting('kMin')  # MOD-009
            if kMin is not None:
                self._data['RAS']['kMin'] = kMin

            # Coeffs block
            model_entry = _buildable_model_entry(model_key, self._rname)  # LWB-048; MRMP: the region's model
            if model_entry and model_entry.coeff_path:
                coeffs = {}
                for name, info in model_entry.coefficients.items():
                    val = TurbulenceModelsDB.getCoeffValue(model_key, name)
                    if val is None or (info.get('optional') and not str(val).strip()):
                        if info.get('optional'):
                            # MA-015..MA-024: v13 defaults, written only when the user set one
                            continue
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
                        # FA-A19-7: the atmospheric set (turbineSiting
                        # constant/momentumTransport:28-31) fills only the
                        # coefficients the user left at default; kEpsilon.C:113-118
                        # uses whatever is written, so a typed value is kept.
                        for name, abl in (('Cmu', '0.09'), ('C1', '1.44'),
                                          ('C2', '1.92'), ('sigmaEps', '1.11')):
                            typed = TurbulenceModelsDB.getCoeffValue(model_key, name)
                            default = model_entry.coefficients.get(name, {}).get('default')
                            try:
                                at_default = (typed is None or not str(typed).strip()
                                              or float(typed) == float(default))
                            except (TypeError, ValueError):
                                at_default = False
                            if at_default:
                                coeffs[name] = abl

                # FA-RG-13: Prt/Sct are read by thermophysicalTransport
                # (eddyDiffusivity.C:65, FickianEddyDiffusivity.C:52), not here.

                self._data['RAS'][model_entry.coeff_path] = coeffs
            self._constructTurbulentViscosity('RAS', model_entry)  # FF-0834
        elif simulation_type in ('LES', 'DES'):
            delta_model = TurbulenceModelsDB.getDeltaModel()
            self._data = {
                'simulationType': 'LES',
                'LES': {
                    'model': model_key,
                    'turbulence': 'on' if turbulence else 'off',
                    # FA-RG-3: printCoeffs is read by no OpenFOAM 13 source
                    'delta': delta_model,
                }
            }
            max_visc = self._getMaxViscosityRatio()
            if max_visc is not None:
                self._data['LES']['nutMaxCoeff'] = max_visc
            kMin = TurbulenceModelsDB.getOptionalSetting('kMin')  # MOD-009
            if kMin is not None:
                self._data['LES']['kMin'] = kMin

            # Coeffs block
            model_entry = _buildable_model_entry(model_key, self._rname)  # LWB-048; MRMP: the region's model
            if model_entry and model_entry.coeff_path:
                coeffs = {}
                for name, info in model_entry.coefficients.items():
                    val = TurbulenceModelsDB.getCoeffValue(model_key, name)
                    if val is None or (info.get('optional') and not str(val).strip()):
                        if info.get('optional'):
                            # MA-015..MA-024: v13 defaults, written only when the user set one
                            continue
                        val = str(info['default'])
                    coeffs[name] = val
                _filterWidthCoeff(model_key, coeffs)  # GAP-V02-8/9
                self._data['LES'][model_entry.coeff_path] = coeffs  # FA-RG-13: no Sct reader here
            self._constructTurbulentViscosity('LES', model_entry)  # FF-0834

            # Delta coeffs block
            self._constructDeltaCoeffs(delta_model)

        return self

    def _constructTurbulentViscosity(self, block_name: str, model_entry):
        """FF-0834: a non-Newtonian law under RAS / LES. v13 builds the laminar viscosity of a
        RAS or LES model from coeffDict()'s ``viscosityModel`` (RASModel.C:58-75, LESModel.C:58-75),
        where coeffDict() is ``optionalSubDict(type() + "Coeffs")`` (RASModel.C:154-157,
        LESModel.C:164-167): the entry goes into <model>Coeffs when that is written, else into
        the block itself. A VoF mixture takes its phase laws elsewhere (phase_momentum_transport)."""
        from foamflow.coredb.region_db import RegionDB as _RegionDB
        if _RegionDB.isMultiphaseRegion(self._rname):  # MRMP: the region's model
            return
        holder = MomentumTransport.__new__(MomentumTransport)
        holder._db, holder._data, holder._rname = self._db, {}, self._rname
        try:
            holder._constructLaminarProperties()
        except LookupError:  # a region with no material yet: nothing to carry
            return
        law = holder._data.get('laminar')
        if not law:
            return
        block = self._data[block_name]
        coeff_path = getattr(model_entry, 'coeff_path', None)
        target = block[coeff_path] if coeff_path and isinstance(block.get(coeff_path), dict) else block
        target.update({k: v for k, v in law.items() if k != 'model'})

    def _constructLaminarProperties(self, xpath=None):
        xpath = xpath or MaterialDB.getXPath(getattr(self, '_lawMid', None) or RegionDB.getMaterial(self._rname))  # FA-RL1-18: or a VoF phase's; RV-MAT-6: per-phase reuse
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
            # FA-RG-13: v13 IDDESDelta builds hmax as a maxDeltaxyz itself
            # (IDDESDelta.H:59, IDDESDelta.C:136); no 'hmax' selector is read.
            self._data['LES']['IDDESDeltaCoeffs'] = {}
        elif delta_model == 'vanDriest':
            self._data['LES']['vanDriestCoeffs'] = {
                'delta': 'cubeRootVol',
                'cubeRootVolCoeffs': {
                    'deltaCoeff': 2.0,
                },
                'Aplus': 26,
                'Cdelta': 0.158,
                'calcInterval': 1
            }
            # MA-019: v13 lookupOrDefault 500 / 0.1 (vanDriestDelta.C:153-165);
            # written only when the user set a value
            for _name in ('yPlusCutOff', 'minWallFaceFraction'):
                _val = TurbulenceModelsDB.getOptionalSetting(_name)
                if _val is not None:
                    self._data['LES']['vanDriestCoeffs'][_name] = _val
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
        # T9-O2: the refusal text is rawOverrideRefusal (end of this file), which
        # models.turbulence.save judges at save (writer_save_rules
        # U-O2-MOMENTUM-TRANSPORT); generation keeps the raise as the backstop.
        refusal = self.rawOverrideRefusal()
        if refusal:
            raise ValueError(refusal)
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

def generalised_newtonian_laminar(db, xpath: str):
    """FA-RL1-18: the ``laminar { model generalisedNewtonian; ... }`` block of a
    material's non-Newtonian transport specification, or None. The transport
    specification is the one stored law: the single-phase writer and a VoF
    phase's momentumTransport.<phase> (phase_momentum_transport) both use it."""
    holder = MomentumTransport.__new__(MomentumTransport)
    holder._db, holder._data, holder._rname = db, {}, None
    holder._constructLaminarProperties(xpath)
    return holder._data.get('laminar')


def _buildable_model_entry(model_key, rname=None):
    """Registry entry for *model_key*, refused when the active VoF/driftFlux
    solver cannot construct it (LWB-048, t142_propeller).

    LaheyKEpsilon/mixtureKEpsilon are registered by multiphaseEuler alone
    (multiphaseEuler/momentumTransportModels/momentumTransportModels.C:31,40);
    written for incompressibleVoF, foamRun aborts "Unknown RASModel type"
    (RASModel.C:121). Refuse at generation instead of writing a dead case.
    """
    from foamflow.openfoam.v13 import turbulence_families as tf
    model_entry = TurbulenceRegistry.instance().get_model(model_key)
    if model_entry is None:
        return None
    if (tf.is_dense_particle_fluid()
            and 'phaseIncompressible' not in model_entry.solver_families):
        # FA-A26-4: phaseIncompressibleMomentumTransportModels.C:66-80.
        raise ValueError(
            f"Turbulence model '{model_key}' is not available for the "
            f"incompressibleDenseParticleFluid solver in OpenFOAM v13. Choose "
            f"kEpsilon, kOmegaSST (RAS), Smagorinsky or kEqn (LES) in Models > Turbulence.")
    mp = tf.active_multiphase_model(rname)  # MRMP / FF-0841: the region's multiphase model
    if mp in (None, 'off', 'eulerEuler'):
        return _dense_particle_gate(model_entry, model_key)  # FA-A26-4
    if not tf.builds(model_entry, mp):
        raise ValueError(
            f"Turbulence model '{model_key}' is not available for the "
            f"'{mp}' multiphase solver in OpenFOAM v13 (it exists only for "
            f"multiphaseEuler). Choose a single-phase model such as kEpsilon "
            f"or kOmegaSST in Models > Turbulence.")
    return model_entry


def _filterWidthCoeff(model_key, coeffs):
    """GAP-V02-8, GAP-V02-9: `widthCoeff` belongs to the laplace and anisotropic LES filters only
    (laplaceFilter.C:67, anisotropicFilter.C:122 look it up, no default); simpleFilter reads nothing."""
    if 'widthCoeff' not in (coeffs or {}) and 'filter' not in (coeffs or {}):
        return
    if coeffs.get('filter') in ('laplace', 'anisotropic'):
        try:
            if float(coeffs.get('widthCoeff', '')) <= 0:
                raise ValueError
        except ValueError:
            raise ValueError(f"{model_key}: the '{coeffs['filter']}' LES filter needs a positive width "
                             f"coefficient (widthCoeff).")
    else:
        coeffs.pop('widthCoeff', None)


def _same_number(a, b) -> bool:
    """FA-A19-7: a coefficient still at its default (kEpsilon.C:113-118 reads the written value)."""
    try:
        return a is None or float(a) == float(b)
    except (TypeError, ValueError):
        return str(a).strip() == str(b).strip()


def _dense_particle_gate(model_entry, model_key):
    """FA-A26-4: incompressibleDenseParticleFluid builds phaseIncompressible::
    momentumTransportModel (incompressibleDenseParticleFluid.H:61, :139); its table
    (phaseIncompressibleMomentumTransportModels.C:66-80) lacks every other model,
    and foamRun stops with Unknown RASModel type (RASModel.C:122)."""
    try:
        from foamflow.openfoam.solver import findSolver
        cmd = findSolver()
    except Exception:
        return model_entry
    if getattr(cmd, 'solver_module', None) != 'incompressibleDenseParticleFluid':
        return model_entry
    if 'phaseIncompressible' in (model_entry.solver_families or []):
        return model_entry
    raise ValueError(
        f"Turbulence model '{model_key}' is not built by incompressibleDenseParticleFluid "
        f"in OpenFOAM 13 (phaseIncompressibleMomentumTransportModels.C:66-80). Choose "
        f"laminar, kEpsilon, kOmegaSST, Smagorinsky or kEqn in Models > Turbulence.")


# FF-0443 (D-TURB-5): the stored LES delta coefficients (turbulence_delta_db.py) overlay the dict built
# above; with nothing stored the written dictionary is unchanged.
_constructDeltaCoeffs_before_stored = MomentumTransport._constructDeltaCoeffs


def _constructDeltaCoeffs_with_stored(self, delta_model: str):
    result = _constructDeltaCoeffs_before_stored(self, delta_model)
    from foamflow.coredb import turbulence_delta_db
    if delta_model in turbulence_delta_db.SPECS:
        turbulence_delta_db.apply_to_les_dict(self._data['LES'], delta_model,
                                              turbulence_delta_db.get().get(delta_model))
    return result


_constructDeltaCoeffs_with_stored.__wrapped__ = _constructDeltaCoeffs_before_stored
MomentumTransport._constructDeltaCoeffs = _constructDeltaCoeffs_with_stored


def _rawOverrideRefusal() -> str:
    """T9-O2: the refusal of the stored raw expert override, or ''. The override may not repeat a keyword
    this writer owns (simulationType / model / turbulence); MomentumTransport.write raises it at generate
    and models.turbulence.save judges the same text at save."""
    raw_momentum = TurbulenceModelsDB.getRawMomentumTransport()
    if raw_momentum:
        for word in ('simulationType', 'model', 'turbulence'):
            if re.search(rf'\b{word}\b', raw_momentum):
                return f"Raw expert override cannot contain the forbidden keyword '{word}'"
    return ''


MomentumTransport.rawOverrideRefusal = staticmethod(_rawOverrideRefusal)
