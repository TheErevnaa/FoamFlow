# -*- coding: utf-8 -*-
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.material_db import MaterialDB
from foamflow.base.material.material import TransportSpecification
from foamflow.openfoam.file_system import FileSystem
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.region_db import RegionDB

def case_density(db, rname, mid) -> float:
    """A phase's density at the case's initial temperature and pressure.

    WB-070/094/109, GG-283..295 (handover from G): the writers evaluated it at
    T = 0 K and p = 0 (getDensity(..., 0, 0)); a perfectGas phase then divided
    by zero and Generate aborted. getDensity adds the operating pressure to the
    gauge pressure it is given. A missing or non-positive temperature falls
    back to 300 K.
    """
    base = RegionDB.getXPath(rname) + '/initialization/initialValues'

    def read(tag, default):
        try:
            return float(db.getValue(base + '/' + tag))
        except (LookupError, ValueError, TypeError):
            return default
    t = read('temperature', 300.0)
    if t <= 0:
        t = 300.0
    return db.getDensity([(mid, 1)], t, read('pressure', 0.0))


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

        from foamflow.openfoam.solver import findSolver; GeneralDB = __import__('foamflow.openfoam.v13.region_module', fromlist=['x']).RegionGeneral(self._rname)  # MRMP: compressible = the region's module
        cmd = findSolver(self._rname)  # MRMP / FF-0841: the region's module (multi-region), else the case command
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
            if forced_energy and self._db.exists(MaterialDB.getXPath(self._mid) + '/thermoType/energy') and self._db.getValue(MaterialDB.getXPath(self._mid) + '/thermoType/energy') == 'absoluteInternalEnergy':
                forced_energy = 'absoluteInternalEnergy'  # GAP-V02-11: another internal-energy form
            self._data = withCarrierCloudTables(self._rname, self._phase_name, self._mid, _constructFluid(self._rname, self._mid, energy=forced_energy))  # FF-0875
        else:
            density = case_density(self._db, self._rname, self._mid)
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
                # GG-163: the model's coefficients, read by v13 from
                # optionalSubDict(type() + "Coeffs") (mixtureViscosityModel.H:120-122).
                coeffs = {}
                cxp = base + '/mixtureViscosityCoeffs'
                if db.exists(cxp):
                    for child in db.getElement(cxp):
                        text = (child.text or '').strip()
                        if text:
                            try:
                                coeffs[child.tag.rsplit('}', 1)[-1]] = float(text)
                            except ValueError:
                                coeffs[child.tag.rsplit('}', 1)[-1]] = text
                if coeffs and visc_model != 'slurry':
                    self._data[f'{visc_model}Coeffs'] = coeffs
                if 'BinghamPlasticCoeffs' in self._data:
                    # D-BINGHAM (r1119-b): BinghamPlastic derives from plastic;
                    # the plastic base constructor reads coeffDict() while type()
                    # is still "plastic" (plastic.C:60-72), so the coefficients
                    # must answer both plasticCoeffs and BinghamPlasticCoeffs, as
                    # in all three v13 tutorials (dahl, mixerVessel2DMRF, tank3D).
                    self._data['"(plastic|BinghamPlastic)Coeffs"'] = self._data.pop('BinghamPlasticCoeffs')
            elif tSpec == TransportSpecification.CONSTANT or MaterialDB.isNonNewtonianSpecification(tSpec):
                # FA-RL1-18: v13 physicalProperties.<phase> selects only `constant`
                # (src/physicalProperties/viscosityModels/constant); a non-Newtonian
                # law goes to momentumTransport.<phase>, nu here is its nu0.
                self._data = {
                    'rho': f'[1 -3 0 0 0 0 0] {density}',
                    'viscosityModel': 'constant',
                    'nu': f'[0 2 -1 0 0 0 0] {nu}'
                }
            else:  # FA-RG5-2: viscosityModel::New registers `constant` only (viscosityModelNew.C:52-61)
                self._data = {'rho': f'[1 -3 0 0 0 0 0] {density}', 'viscosityModel': 'constant',
                              'nu': f'[0 2 -1 0 0 0 0] {nu}'}  # nu: the law's zero-shear value

        self._data.update(pressureWorkLimit(self._db, self._mid) if is_euler else {}); self._apply_structured_override()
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


# ---- FF-0875 (MRMP lane Z2): the VoFClouds carrier phase carries the parcel liquids and solids -------------
# OpenFOAM 13 VoFClouds builds the clouds from physicalProperties.<carrierPhase> (VoFClouds.C:63-88); a thermo
# cloud's CompositionModel asks the parcel thermo for liquids() and solids() (CompositionModel.C:52-70), which
# parcelThermo reads from that dictionary and aborts on when absent (parcelThermo.C:30-63, 80-102). Tutorial
# multiRegion/film/cylinderVoF/constant/VoF/physicalProperties.air ends with `solids {};` and `liquids { H2O; };`.
# The tables are the single-phase writer's (thermophysical_properties._constructSLGThermo / pureCarrierCloudSLG),
# built for the carrier phase's material.

def withCarrierCloudTables(rname: str, phase_name: str, mid: str, data: dict) -> dict:
    """``data`` plus the parcel liquids/solids tables when ``phase_name`` is the region's VoFClouds carrier phase
    and a cloud builds a parcel thermo; ``data`` unchanged otherwise."""
    from foamflow.openfoam.v13.vof_clouds import carrier
    from foamflow.openfoam.constant.physical_properties import _any_cloud_needs_slg_ff0876
    found = carrier(rname)
    if not isinstance(data, dict) or not found or found[0] != phase_name or not _any_cloud_needs_slg_ff0876():
        return data
    from foamflow.openfoam.constant.thermophysical_properties import _constructSLGThermo, pureCarrierCloudSLG
    tables = _constructSLGThermo(rname, mid) or pureCarrierCloudSLG(rname, mid)
    if tables:
        data.update(tables)
    return data


def pressureWorkLimit(db, mid) -> dict:
    """PF-9: the optional pressureWorkAlphaLimit of a multiphaseEuler phase (ThermalPhaseModel.C:44-46, default 0.0);
    {} while the Material window's field is blank or the energy model is off."""
    from foamflow.coredb.models_db import ModelsDB
    xpath = MaterialDB.getXPath(mid) + '/thermoType/pressureWorkAlphaLimit'
    value = (db.getValue(xpath) or '').strip() if db.exists(xpath) else ''
    return {'pressureWorkAlphaLimit': value} if value and ModelsDB.isEnergyModelOn() else {}
