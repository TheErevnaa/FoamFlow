# -*- coding: utf-8 -*-
from PySide6.QtCore import QCoreApplication
from foamflow.coredb.coredb import CoreDB
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.models_db import ModelsDB, MultiphaseModel
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB

class MultiphaseValidationService:
    @classmethod
    def validate(cls, rname: str = '') -> str:
        """Validate case settings for OpenFOAM v13 multiphase physics.
        
        Returns a newline-separated string of errors, or empty string if valid.
        """
        db = CoreDB()
        errors = []

        # Find active region if not specified
        if not rname:
            regions = db.getRegions()
            if not regions:
                return ""
            rname = regions[0]

        # 1. Gather solver/model properties
        model = RegionDB.getMultiphaseModel(rname, db)  # MRMP: the region's own model and solver family
        family = RegionDB.getSolverFamily(rname, db)
        
        try:
            primary = RegionDB.getMaterial(rname)
            secondaries = RegionDB.getSecondaryMaterials(rname)
        except Exception:
            return ""

        num_phases = len(secondaries) + 1
        is_transient = GeneralDB.isTimeTransient()

        if model == MultiphaseModel.OFF:
            return ""

        # 2. VoF Phase Bounds Rule
        if family in ('incompressibleVoF', 'compressibleVoF') and num_phases != 2:
            errors.append(QCoreApplication.translate(
                'MultiphaseValidator',
                f"Solver family '{family}' is designed for exactly 2 phases, but {num_phases} are configured."
            ))

        # 3. Multiphase VoF Bounds Rule
        if family in ('incompressibleMultiphaseVoF', 'compressibleMultiphaseVoF') and num_phases < 3:
            errors.append(QCoreApplication.translate(
                'MultiphaseValidator',
                f"Solver family '{family}' requires 3 or more phases, but only {num_phases} are configured."
            ))

        # 4. Transient Stepping Rule
        sim_type = TurbulenceModelsDB.getSimulationType()
        if (family == 'compressibleVoF' or sim_type in ('LES', 'DES')) and not is_transient:
            errors.append(QCoreApplication.translate(
                'MultiphaseValidator',
                "LES/DES turbulence models and compressible VOF solver require transient calculation time stepping."
            ))

        # 5. Energy-off rule: OpenFOAM 13's own (FF-0881; solved_equations.energy_off_refusal)
        is_energy = ModelsDB.isEnergyModelOn()
        _refusal = None if is_energy else _energy_off_refusal(rname)  # compressibleMultiphaseVoF needs energy ON
        if _refusal:
            errors.append(QCoreApplication.translate(
                'MultiphaseValidator', f"{family}: {_refusal[1]}"
            ))

        # 6. Inlet Closure Rule
        boundaries = db.getBoundaryConditions(rname)
        inlet_types = [
            BoundaryType.VELOCITY_INLET.value,
            BoundaryType.FLOW_RATE_INLET.value,
            BoundaryType.PRESSURE_INLET.value,
            BoundaryType.INTAKE_FAN.value
        ]
        
        for bcid, bcname, bctype in boundaries:
            if bctype in inlet_types:
                xpath = BoundaryDB.getXPath(bcid)
                sum_secondaries = 0.0
                for mid in secondaries:
                    frac_path = f"{xpath}/volumeFractions/volumeFraction[material='{mid}']/fraction"
                    if db.exists(frac_path):
                        try:
                            sum_secondaries += float(db.getValue(frac_path) or 0.0)
                        except ValueError:
                            pass
                
                sum_all = sum_secondaries
                primary_path = f"{xpath}/volumeFractions/volumeFraction[material='{primary}']/fraction"
                if db.exists(primary_path):
                    try:
                        sum_all += float(db.getValue(primary_path) or 0.0)
                    except ValueError:
                        pass
                    if abs(sum_all - 1.0) > 1e-5:
                        errors.append(QCoreApplication.translate(
                            'MultiphaseValidator',
                            f"Sum of volume fractions at inlet '{bcname}' is {sum_all}, but it must be exactly 1.0."
                        ))
                else:
                    if sum_secondaries > 1.0 + 1e-5:
                        errors.append(QCoreApplication.translate(
                            'MultiphaseValidator',
                            f"Sum of secondary phase fractions at inlet '{bcname}' is {sum_secondaries}, which exceeds 1.0."
                        ))

        return "\n".join(errors)


# FF-0881: the energy-off rule is solved_equations.energy_off_refusal, the one rule the energy, general and
# multiphase saves and Generate read (v13 compressibleMultiphaseVoF/thermophysicalPredictor.C:35-62 solves the
# energy equation on every step); asked with the region's own module.
def _energy_off_refusal(rname):
    from foamflow.openfoam.solver import findSolver
    from foamflow.openfoam.v13.solved_equations import energy_off_refusal
    return energy_off_refusal(findSolver(rname))
