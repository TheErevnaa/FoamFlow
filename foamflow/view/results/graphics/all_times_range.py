#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""S-MOVE shim (Wave 4 GFX): the all-times colour range moved to
``foamflow.base.render.all_times_range`` so the results API
(``results().graphics.value_range(mode='all_times')``) uses the same code
without importing a view module.  One implementation, one cache."""
from foamflow.base.render.all_times_range import *  # noqa: F401,F403  # shim
from foamflow.base.render.all_times_range import (  # noqa: F401
    _CACHE, _caseSource, allTimesRange, cacheKey, clearCache, meshRange, wantsAllTimes)
