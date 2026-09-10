# -*- coding: utf-8 -*-

class MultiphaseDictionaryOwnership:
    OWNERSHIP_MAP = {
        "drag": "constant/momentumTransfer",
        "lift": "constant/momentumTransfer",
        "virtualMass": "constant/momentumTransfer",
        "wallLubrication": "constant/momentumTransfer",
        "turbulentDispersion": "constant/momentumTransfer",
        "heatTransfer": "constant/heatTransfer",
        "massTransfer": "constant/phaseProperties",
        "diameter": "constant/phaseProperties",
        "blending": "constant/momentumTransfer"
    }

    @classmethod
    def get_target(cls, concept: str) -> str:
        return cls.OWNERSHIP_MAP.get(concept, "constant/phaseProperties")
