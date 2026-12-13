# -*- coding: utf-8 -*-
import logging

from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.material_db import MaterialDB
from foamflow.base.material.material import TransportSpecification
from foamflow.openfoam.file_system import FileSystem; from foamflow.openfoam.constant.case_density import case_density

logger = logging.getLogger(__name__)


class PhysicalProperties(DictionaryFile):
    def __init__(self, rname: str, energy_on: bool = False):
        super().__init__(FileSystem.caseRoot(), self.constantLocation(rname), 'physicalProperties')
        self._rname = rname
        self._db = CoreDBReader()
        self._energy_on = energy_on

    def build(self):
        if self._data is not None:
            return self

        if not self._energy_on:
            from foamflow.coredb.general_db import GeneralDB
            mid = RegionDB.getMaterial(self._rname)
            density = case_density(self._db, self._rname, mid)  # WB-070: not T = 0 K
            viscosity = self._db.getViscosity([(mid, 1)], 0)
            nu = viscosity / density if density > 0 else viscosity

            if GeneralDB.isCompressible():
                xpath = MaterialDB.getXPath(mid)
                try:
                    mw = float(self._db.getValue(f'{xpath}/molecularWeight'))
                except (LookupError, ValueError, TypeError):
                    mw = 18.0

                try:
                    cp = float(self._db.getValue(f'{xpath}/specificHeat/constant'))
                except (LookupError, ValueError, TypeError):
                    cp = 4184.0

                try:
                    hf = float(self._db.getValue(f'{xpath}/standardStateEnthalpy'))
                except (LookupError, ValueError, TypeError):
                    hf = 0.0

                # FA-RL7-9: eConst/rhoConst is instantiated only as heRhoThermo with
                # sensibleInternalEnergy (forLiquids.H:54-57); the stored hePsiThermo /
                # sensibleEnthalpy of the material is not copied into this block.
                t_type = 'heRhoThermo'
                t_energy = 'sensibleInternalEnergy'

                self._data = {
                    'thermoType': {
                        'type': t_type,
                        'mixture': 'pureMixture',
                        'transport': 'const',
                        'thermo': 'eConst',
                        'equationOfState': _energyOffEosWord(self._db, mid),  # T8-S2 D6: the same density law as energy on
                        'specie': 'specie',
                        'energy': t_energy,
                    },
                    'mixture': {
                        'specie': {
                            'molWeight': mw,
                        },
                        'equationOfState': _energyOffEosCoeffs(self._db, mid, {
                            'rho': density,
                        }),
                        'thermodynamics': {
                            'Cv': cp,   # rhoConst: CpMCv = 0, so Cp = Cv (v13 EtoHthermo.H:7, rhoConstI.H:128-131)
                            'hf': hf,
                        },
                        'transport': {
                            'mu': viscosity,
                            # G-10 fix: Pr from material properties (Cp*mu/k),
                            # falling back to 0.7 (air-like) — never hardcode 1.
                            'Pr': self._computePrandtl(mid, viscosity, cp),
                        }
                    },
                }
            else:
                tSpec = TransportSpecification(
                    self._db.getValue(f'{MaterialDB.getXPath(mid)}/transport/specification'))

                if tSpec == TransportSpecification.CONSTANT:
                    self._data = {
                        'viscosityModel': 'constant',
                        'nu': f'[0 2 -1 0 0 0 0] {nu}',
                        # G-09 fix: emit rho for incompressible cases — OF13
                        # tutorials declare it (e.g. TJunction rho 1.2) and
                        # rho-aware BCs/function objects read it.
                        'rho': f'[1 -3 0 0 0 0 0] {density}',
                    }
                else:
                    self._data = self._buildNonNewtonian(nu, density)
        else:
            from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
            params = SpeciesCombustionModelDB.getSpeciesTransportParams()
            workflow = SpeciesCombustionModelDB.getWorkflowType()

            if (params.get('enabled') or workflow in ('nonReactingMulticomponent', 'reactingMulticomponent', 'premixedXi')) and not _ownThermoMaterial(self._rname):  # T8-S1 D1, SP-001, SP-002
                mid = params.get('mixtureMaterial')
                if not mid:
                    mid = RegionDB.getMaterial(self._rname)
            else:
                mid = RegionDB.getMaterial(self._rname)

            if workflow == 'premixedXi':
                from foamflow.openfoam.constant.thermophysical_properties import _constructXiFluidThermo
                self._data = _constructXiFluidThermo(self._rname)
            else:
                from foamflow.openfoam.constant.thermophysical_properties import _constructFluid
                self._data = _constructFluid(self._rname, mid=mid)

            if self._data.get('thermoType', {}).get('mixture') == 'multiComponentMixture':
                self._data['thermoType']['mixture'] = 'multicomponentMixture'

            # DROPLET / reacting Lagrangian clouds (reactingParcel /
            # reactingMultiphaseCloud) read their SLG (solid-liquid-gas) thermo
            # tables — liquids{}/solids{} — from physicalProperties in v13.
            # Without them parcelThermo aborts "… requested, but object is not
            # allocated". The v8-era ThermophysicalProperties writer (which owned
            # this block) is a forbidden file for v13 multicomponentFluid, so the
            # SLG thermo must be emitted here into physicalProperties.
            from foamflow.base.model.DPM_model import DPMModelManager, DPMParticleType
            # DROPLET (reactingParcel) AND COMBUSTING (reactingMulticomponentParcel,
            # e.g. simplifiedSiwek coal) clouds both construct a parcelThermo that
            # requires the SLG tables — "solids requested, but object is not
            # allocated" without them. particleType() maps only the FIRST cloud,
            # so a coal-first multi-cloud case must not be excluded.
            if DPMModelManager.isModelOn() and DPMModelManager.particleType() in (
                    DPMParticleType.DROPLET, DPMParticleType.COMBUSTING) or _any_cloud_needs_slg_ff0876():
                from foamflow.openfoam.constant.thermophysical_properties import _constructSLGThermo
                slg = _constructSLGThermo(self._rname) or __import__('foamflow.openfoam.constant.thermophysical_properties', fromlist=['x']).pureCarrierCloudSLG(self._rname)  # T8-S5 P4: pure carrier
                if slg:
                    self._data.update(slg)

        try:
            from foamflow.openfoam.solver import findSolver
            cmd = findSolver(self._rname)  # MRMP: the region's module
            if cmd and cmd.solver_module == 'incompressibleDenseParticleFluid':
                from foamflow.base.model.DPM_model import DPMModelManager
                props = DPMModelManager.properties()
                continuous_phase = "air"
                if props.enabled and props.clouds:
                    continuous_phase = props.clouds[0].carrier_phase
                self._data['continuousPhaseName'] = continuous_phase
                
                mid = RegionDB.getMaterial(self._rname)
                density = case_density(self._db, self._rname, mid)  # WB-070: not T = 0 K
                self._data[f'rho.{continuous_phase}'] = density
                self._data.pop('rho', None)  # FA-RL7-10: DPF reads only rho.<phase> (incompressibleDenseParticleFluid.C:143-160)
        except (LookupError, ValueError, TypeError, AttributeError) as e:
            # Don't silently ship a physicalProperties with no rho — the solver
            # would fail or run with wrong density. Surface it in the log.
            logger.warning("DPM continuous-phase density not set for region '%s': %s",
                           self._rname, e)

        return self

    def _computePrandtl(self, mid, mu, cp) -> float:
        """Pr = Cp*mu/k from material properties; 0.7 (air-like) fallback."""
        try:
            if (explicit := explicitPrandtl(self._db, MaterialDB.getXPath(mid))) is not None:
                return explicit  # GG-177

            kk = float(self._db.getValue(
                f'{MaterialDB.getXPath(mid)}/transport/thermalConductivity'))
            if mu > 0.0 and kk > 0.0:
                return cp * mu / kk
        except (LookupError, ValueError, TypeError):
            pass
        return 0.7

    def _buildNonNewtonian(self, nu, density) -> dict:
        """A non-Newtonian material still writes a *constant* viscosityModel here.

        `physicalProperties/viscosityModel` is its own runtime-selection table,
        provided by libphysicalProperties.so, and it registers exactly two
        entries: `constant` and `Newtonian`. CrossPowerLaw, HerschelBulkley,
        BirdCarreau and powerLaw live in a different table entirely --
        `generalisedNewtonianViscosityModel`, from libmomentumTransportModels.so
        -- reachable only through

            momentumTransport { laminar { model generalisedNewtonian; ... } }

        which MomentumTransport writes. Naming the strain-rate model here made
        v13 abort with "Unknown viscosityModel type CrossPowerLaw", and the
        block omitted the mandatory `nu` on top of that. v13's own
        incompressibleFluid/offsetCylinder tutorial -- the only one that uses a
        generalised-Newtonian law -- writes plain `viscosityModel constant; nu
        0.01;` here and keeps the model in momentumTransport.

        What this dictionary owes the strain-rate models is nu0, the zero-shear
        viscosity: v13 passes it into nu(nu0, strainRate) from the viscosity
        object rather than reading it from any dictionary. getViscosity()
        already returns rho * zeroShearViscosity for these materials, so `nu`
        carries exactly the right value with no special-casing.
        """
        return {
            'viscosityModel': 'constant',
            'nu': f'[0 2 -1 0 0 0 0] {nu}',
            'rho': f'[1 -3 0 0 0 0 0] {density}',
        }

from foamflow.openfoam.constant.specie_extras import explicitPrandtl  # noqa: E402  (GG-177)


# T8-S1 (D1, SP-001, SP-002). Each region's thermo is read from its own
# constant/<r>/physicalProperties (basicThermo.C:310): there is no case-wide
# mixture in v13. A region whose OWN material is a mixture writes that mixture;
# every region of a multi-region case writes its own material (a plain fluid
# next to a mixture region writes pureMixture and runs `fluid`, the module the
# shared rule coredb/region_solver_rule.py names). Only a single region whose
# material is not a mixture keeps the speciesTransport/mixtureMaterial leaf.
def _ownThermoMaterial(rname) -> bool:
    from foamflow.coredb.region_solver_rule import region_mixture_material
    return region_mixture_material(rname) is not None or RegionDB.isMultiRegion()


# T8-S2 D6: the energy-off (isothermalFluid) thermo takes its equation of state
# from the same rule as the energy-on thermo
# (thermophysical_properties.region_density_specification), so turning Energy
# off no longer turns a perfectGas material into rhoConst. v13 instantiates
# heRhoThermo / const / eConst / perfectGas / sensibleInternalEnergy
# (specie/include/forGases.H:52-57); isothermalFluid reads rho from the thermo
# with T held at its initial value. Any other density law keeps rhoConst
# (forLiquids.H:54-57), as before.
def _energyOffIsPerfectGas(db, mid) -> bool:
    try:
        from foamflow.base.material.material import DensitySpecification
        from foamflow.openfoam.constant.thermophysical_properties import region_density_specification
        return region_density_specification(db, mid) == DensitySpecification.PERFECT_GAS
    except (LookupError, ValueError, TypeError):
        return False


def _energyOffEosWord(db, mid) -> str:
    return 'perfectGas' if _energyOffIsPerfectGas(db, mid) else 'rhoConst'


def _energyOffEosCoeffs(db, mid, rho_const_coeffs: dict) -> dict:
    return {} if _energyOffIsPerfectGas(db, mid) else rho_const_coeffs


# ---- FF-0876: the carrier SLG tables follow every cloud, not clouds[0] --------------------------------------
# A thermo/reacting/spray parcel cloud builds a parcelThermo that needs liquids/solids (CompositionModel.C:66-72,
# parcelThermo.C:80-102); DPMModelProperties.particleType classifies the first cloud only (DPM_model.py:1140-1154).
_SLG_CLOUD_TYPES_FF0876 = ('reactingMulticomponentParcel', 'reactingParcel', 'thermodynamicParcel', 'sprayParcel')


def _any_cloud_needs_slg_ff0876() -> bool:
    from foamflow.base.model.DPM_model import DPMModelManager
    try:
        props = DPMModelManager.properties()
    except Exception:
        return False
    return bool(props.enabled) and any(
        getattr(c, 'cloud_type', None) in _SLG_CLOUD_TYPES_FF0876 for c in (props.clouds or []))
