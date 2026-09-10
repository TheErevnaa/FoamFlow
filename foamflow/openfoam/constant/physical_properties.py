# -*- coding: utf-8 -*-
import logging

from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.material_db import MaterialDB
from foamflow.base.material.material import TransportSpecification
from foamflow.openfoam.file_system import FileSystem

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
            density = self._db.getDensity([(mid, 1)], 0, 0)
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

                try:
                    t_type = self._db.getValue(f'{xpath}/thermoType/type') if self._db.exists(f'{xpath}/thermoType/type') else 'heRhoThermo'
                except (LookupError, ValueError, TypeError):
                    t_type = 'heRhoThermo'

                try:
                    t_energy = self._db.getValue(f'{xpath}/thermoType/energy') if self._db.exists(f'{xpath}/thermoType/energy') else 'sensibleInternalEnergy'
                except (LookupError, ValueError, TypeError):
                    t_energy = 'sensibleInternalEnergy'

                self._data = {
                    'thermoType': {
                        'type': t_type,
                        'mixture': 'pureMixture',
                        'transport': 'const',
                        'thermo': 'eConst',
                        'equationOfState': 'rhoConst',
                        'specie': 'specie',
                        'energy': t_energy,
                    },
                    'mixture': {
                        'specie': {
                            'molWeight': mw,
                        },
                        'equationOfState': {
                            'rho': density,
                        },
                        'thermodynamics': {
                            'Cv': cp,
                            'hf': hf,
                        },
                        'transport': {
                            'mu': viscosity,
                            # G-10 fix: Pr from material properties (Cp*mu/k),
                            # falling back to 0.7 (air-like) — never hardcode 1.
                            'Pr': self._computePrandtl(mid, viscosity, cp),
                        }
                    },
                    'viscosityModel': 'constant',
                    'nu': f'[0 2 -1 0 0 0 0] {nu}'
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

            if params.get('enabled') or workflow in ('nonReactingMulticomponent', 'reactingMulticomponent', 'premixedXi'):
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
                    DPMParticleType.DROPLET, DPMParticleType.COMBUSTING):
                from foamflow.openfoam.constant.thermophysical_properties import _constructSLGThermo
                slg = _constructSLGThermo(self._rname)
                if slg:
                    self._data.update(slg)

        try:
            from foamflow.openfoam.solver import findSolver
            cmd = findSolver()
            if cmd and cmd.solver_module == 'incompressibleDenseParticleFluid':
                from foamflow.base.model.DPM_model import DPMModelManager
                props = DPMModelManager.properties()
                continuous_phase = "air"
                if props.enabled and props.clouds:
                    continuous_phase = props.clouds[0].carrier_phase
                self._data['continuousPhaseName'] = continuous_phase
                
                mid = RegionDB.getMaterial(self._rname)
                density = self._db.getDensity([(mid, 1)], 0, 0)
                self._data[f'rho.{continuous_phase}'] = density
                self._data['rho'] = density
        except (LookupError, ValueError, TypeError, AttributeError) as e:
            # Don't silently ship a physicalProperties with no rho — the solver
            # would fail or run with wrong density. Surface it in the log.
            logger.warning("DPM continuous-phase density not set for region '%s': %s",
                           self._rname, e)

        return self

    def _computePrandtl(self, mid, mu, cp) -> float:
        """Pr = Cp*mu/k from material properties; 0.7 (air-like) fallback."""
        try:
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
