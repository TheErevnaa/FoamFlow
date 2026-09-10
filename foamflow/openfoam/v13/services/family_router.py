# -*- coding: utf-8 -*-

class MultiphaseFamilyRouter:
    @staticmethod
    def resolve(model: str, phase_count: int, compressible: bool) -> str:
        if model == "volumeOfFluid":
            if compressible:
                return "compressibleVoF" if phase_count == 2 else "compressibleMultiphaseVoF"
            else:
                return "incompressibleVoF" if phase_count == 2 else "incompressibleMultiphaseVoF"
        elif model == "driftFlux":
            return "incompressibleDriftFlux"
        elif model == "eulerEuler":
            return "multiphaseEuler"
        elif model == "compressibleVoF":
            # For backward compatibility with legacy project settings
            return "compressibleVoF" if phase_count == 2 else "compressibleMultiphaseVoF"
        return "off"
