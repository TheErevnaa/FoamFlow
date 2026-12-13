# -*- coding: utf-8 -*-

class MultiphaseFamilyRouter:
    @staticmethod
    def resolve(model: str, phase_count: int, compressible: bool) -> str:
        if model == "volumeOfFluid":
            if compressible:
                return "compressibleMultiphaseVoF" if phase_count > 2 else "compressibleVoF"
            else:
                return "incompressibleMultiphaseVoF" if phase_count > 2 else "incompressibleVoF"
        elif model == "driftFlux":
            return "incompressibleDriftFlux"
        elif model == "eulerEuler":
            return "multiphaseEuler"
        elif model == "compressibleVoF":
            # For backward compatibility with legacy project settings
            return "compressibleMultiphaseVoF" if phase_count > 2 else "compressibleVoF"
        return "off"
