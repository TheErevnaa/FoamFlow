# -*- coding: utf-8 -*-
from foamflow.openfoam.boundary_conditions.t import T

class Tu(T):
    """Unburnt temperature Tu (K)."""

    def __init__(self, region, time, processorNo):
        # Call T.__init__ (not the grandparent) so Tu inherits T's full field
        # setup — including _internalFieldValue — while overriding the field name.
        super().__init__(region, time, processorNo, 'Tu')
        self._initialValue = region.initialTemperature
