# -*- coding: utf-8 -*-
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.material_db import MaterialDB
from foamflow.base.material.material import TransportSpecification
from foamflow.openfoam.file_system import FileSystem
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.region_db import RegionDB

class PhasePhysicalProperties(DictionaryFile):
    """Writer for constant/physicalProperties.<phase> in OpenFOAM v13 multiphase cases."""

    def __init__(self, rname: str, phase_name: str, mid: str):
        super().__init__(
            FileSystem.caseRoot(),
            self.constantLocation(rname),
            f'physicalProperties.{phase_name}'
        )
        self._rname = rname
        self._phase_name = phase_name
        self._mid = mid
        self._db = CoreDBReader()

    def build(self):
        if self._data is not None:
            return self

        from foamflow.openfoam.solver import findSolver
        cmd = findSolver()
        is_euler = (cmd and cmd.solver_module == 'multiphaseEuler')

        if GeneralDB.isCompressible() or is_euler:
            from foamflow.openfoam.constant.thermophysical_properties import _constructFluid
            # Re-use the thermophysical dictionary construction using the phase's
            # material ID. These solver modules are internal-energy based — pass
            # the energy DOWN so the whole dictionary is built consistently
            # (eConst paired with a properly Cp→Cv-converted coefficient),
            # rather than renaming thermoType afterwards and leaving a Cp value
            # behind (the old post-rename gave air Cv=1006 ≈ Cp and drove the
            # depthCharge energy solve to negative temperatures).
            forced_energy = ('sensibleInternalEnergy'
                             if cmd and cmd.solver_module in ('compressibleVoF',
                                                              'compressibleMultiphaseVoF',
                                                              'multiphaseEuler')
                             else None)
            self._data = _constructFluid(self._rname, self._mid, energy=forced_energy)
        else:
            density = self._db.getDensity([(self._mid, 1)], 0, 0)
            viscosity = self._db.getViscosity([(self._mid, 1)], 0)
            nu = viscosity / density if density > 0 else viscosity

            xpath = MaterialDB.getXPath(self._mid)
            tSpec = TransportSpecification(self._db.getValue(xpath + '/transport/specification'))

            is_drift_flux = (cmd and cmd.solver_module == 'incompressibleDriftFlux')
            is_secondary = (self._mid in RegionDB.getSecondaryMaterials(self._rname))

            if is_drift_flux and is_secondary:
                from foamflow.coredb.coredb import CoreDB
                db = CoreDB()
                base = RegionDB.getXPath(self._rname) + '/phaseInteractions/interactionModels/driftFlux'
                visc_model = db.getValue(base + '/mixtureViscosityModel') if db.exists(base + '/mixtureViscosityModel') else 'slurry'
                if visc_model == 'constant':
                    visc_model = 'slurry'
                self._data = {
                    'rho': f'[1 -3 0 0 0 0 0] {density}',
                    'viscosityModel': visc_model,
                }
            elif tSpec == TransportSpecification.CONSTANT:
                self._data = {
                    'rho': f'[1 -3 0 0 0 0 0] {density}',
                    'viscosityModel': 'constant',
                    'nu': f'[0 2 -1 0 0 0 0] {nu}'
                }
            else:
                self._data = self._buildNonNewtonian(self._mid)
                self._data['rho'] = f'[1 -3 0 0 0 0 0] {density}'

        self._apply_structured_override()
        self._apply_raw_override()

        return self

    def _apply_structured_override(self):
        """Per-phase structured override for GUI-authored Euler cases.

        This mirrors the old rawPhasePhysicalProperties escape hatch, but keeps
        the data as a named, non-raw GUI facade value. Dictionaries are merged
        recursively; a null leaf deletes the generated key.
        """
        try:
            from foamflow.coredb.coredb import CoreDB
            import yaml
            db = CoreDB()
            base = (RegionDB.getXPath(self._rname)
                    + '/phaseInteractions/interactionModels/eulerEuler')
            if not db.exists(base + '/structuredPhasePhysicalProperties'):
                return
            for el in db.getElements(base + '/structuredPhasePhysicalProperties'):
                if el.get('phase') != self._phase_name or not (el.text or '').strip():
                    continue
                data = yaml.safe_load(el.text)
                if isinstance(data, dict) and self._data is not None:
                    self._deep_merge(self._data, data)
        except Exception:
            import logging
            logging.getLogger(__name__).debug(
                'structuredPhasePhysicalProperties override skipped for %s',
                self._phase_name, exc_info=True)

    def _deep_merge(self, target, override):
        for key, value in override.items():
            if value is None:
                target.pop(key, None)
            elif isinstance(value, dict) and isinstance(target.get(key), dict):
                self._deep_merge(target[key], value)
            else:
                target[key] = value

    def _apply_raw_override(self):
        """Per-phase expert override: YAML mapping merged (top-level update)
        over the generated physicalProperties.<phase>. Needed for thermo shapes
        the material schema cannot express (steamInjection: hConst Tref/hsRef,
        eConst Tref/esRef; evaporating columns: species lists on pureMixture).

        Stored as eulerEuler/rawPhasePhysicalProperties elements carrying a
        ``phase`` attribute naming the OpenFOAM phase.
        """
        try:
            from foamflow.coredb.coredb import CoreDB
            import yaml
            db = CoreDB()
            base = (RegionDB.getXPath(self._rname)
                    + '/phaseInteractions/interactionModels/eulerEuler')
            if not db.exists(base + '/rawPhasePhysicalProperties'):
                return
            for el in db.getElements(base + '/rawPhasePhysicalProperties'):
                if el.get('phase') == self._phase_name and (el.text or '').strip():
                    data = yaml.safe_load(el.text)
                    if isinstance(data, dict) and self._data is not None:
                        # A null value DELETES the generated key (e.g.
                        # `mixture: null` when the override supplies a
                        # regex-keyed "(mixture|H2O)" block instead).
                        for k, v in data.items():
                            if v is None:
                                self._data.pop(k, None)
                            else:
                                self._data[k] = v
        except Exception:
            import logging
            logging.getLogger(__name__).debug(
                'rawPhasePhysicalProperties override skipped for %s',
                self._phase_name, exc_info=True)

    def _buildNonNewtonian(self, mid) -> dict:
        xpath = MaterialDB.getXPath(mid)
        tSpec = TransportSpecification(self._db.getValue(xpath + '/transport/specification'))
        
        if tSpec == TransportSpecification.CROSS_POWER_LAW:
            return {
                'viscosityModel': 'CrossPowerLaw',
                'CrossPowerLawCoeffs': {
                    'nu0': f'[0 2 -1 0 0 0 0] {self._db.getValue(xpath + "/transport/cross/zeroShearViscosity")}',
                    'nuInf': f'[0 2 -1 0 0 0 0] {self._db.getValue(xpath + "/transport/cross/infiniteShearViscosity")}',
                    'm': f'[0 0 1 0 0 0 0] {self._db.getValue(xpath + "/transport/cross/naturalTime")}',
                    'n': f'[0 0 0 0 0 0 0] {self._db.getValue(xpath + "/transport/cross/powerLawIndex")}'
                }
            }
        elif tSpec == TransportSpecification.HERSCHEL_BULKLEY:
            return {
                'viscosityModel': 'HerschelBulkley',
                'HerschelBulkleyCoeffs': {
                    'nu0': f'[0 2 -1 0 0 0 0] {self._db.getValue(xpath + "/transport/herschelBulkley/zeroShearViscosity")}',
                    'tau0': f'[0 2 -2 0 0 0 0] {self._db.getValue(xpath + "/transport/herschelBulkley/yieldStressThreshold")}',
                    'k': f'[0 2 -1 0 0 0 0] {self._db.getValue(xpath + "/transport/herschelBulkley/consistencyIndex")}',
                    'n': f'[0 0 0 0 0 0 0] {self._db.getValue(xpath + "/transport/herschelBulkley/powerLawIndex")}'
                }
            }
        elif tSpec == TransportSpecification.BIRD_CARREAU:
            return {
                'viscosityModel': 'BirdCarreau',
                'BirdCarreauCoeffs': {
                    'nu0': f'[0 2 -1 0 0 0 0] {self._db.getValue(xpath + "/transport/carreau/zeroShearViscosity")}',
                    'nuInf': f'[0 2 -1 0 0 0 0] {self._db.getValue(xpath + "/transport/carreau/infiniteShearViscosity")}',
                    'k': f'[0 0 1 0 0 0 0] {self._db.getValue(xpath + "/transport/carreau/relaxationTime")}',
                    'n': f'[0 0 0 0 0 0 0] {self._db.getValue(xpath + "/transport/carreau/powerLawIndex")}',
                    'a': f'[0 0 0 0 0 0 0] {self._db.getValue(xpath + "/transport/carreau/linearityDeviation")}'
                }
            }
        elif tSpec == TransportSpecification.POWER_LAW:
            return {
                'viscosityModel': 'powerLaw',
                'powerLawCoeffs': {
                    'nuMax': f'[0 2 -1 0 0 0 0] {self._db.getValue(xpath + "/transport/nonNewtonianPowerLaw/maximumViscosity")}',
                    'nuMin': f'[0 2 -1 0 0 0 0] {self._db.getValue(xpath + "/transport/nonNewtonianPowerLaw/minimumViscosity")}',
                    'k': f'[0 2 -1 0 0 0 0] {self._db.getValue(xpath + "/transport/nonNewtonianPowerLaw/consistencyIndex")}',
                    'n': f'[0 0 0 0 0 0 0] {self._db.getValue(xpath + "/transport/nonNewtonianPowerLaw/powerLawIndex")}'
                }
            }
        return {'viscosityModel': 'constant', 'nu': '[0 2 -1 0 0 0 0] 0'}
