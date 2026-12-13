# -*- coding: utf-8 -*-
from foamflow.openfoam.boundary_conditions.combustion_fields import _additionalFieldSeed
from foamflow.openfoam.boundary_conditions.t import T

class Tu(T):
    """Unburnt temperature Tu (K)."""

    def __init__(self, region, time, processorNo):
        # Call T.__init__ (not the grandparent) so Tu inherits T's full field
        # setup — including _internalFieldValue — while overriding the field name.
        super().__init__(region, time, processorNo, 'Tu')
        self._initialValue = region.initialTemperature
        # R2-fix2 I (GG-217): a domain-wide Tu from the Additional Fields table
        # (engine2Valve2D) sets the internal field; T's own seed is not Tu's.
        _seed = _additionalFieldSeed(region, 'Tu')
        if _seed is not None:
            self._internalFieldValue = _seed
