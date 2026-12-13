#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""S-MOVE shim (Wave 4 GFX): the frame/encode half of the Animations page
moved to ``foamflow.base.render.animations_render`` so the results API
(``results().media``: formats, validate_video, record_video, decode) uses the
same recorder, estimate and recording reader without importing a view module."""
from foamflow.base.render.animations_render import *  # noqa: F401,F403  # shim
from foamflow.base.render.animations_render import (  # noqa: F401
    CONTAINER_CODECS, FFMPEG_FORMATS, FORMATS, MAX_MAGNIFICATION, RESOLUTION_SHORT, RESOLUTIONS,
    NullRecorder, RecipeRecorder, _rotateZ, applyCameraState, cameraState, estimateMB,
    followBounds, formatForSuffix, nearestResolution, orbitAboutZ, readRecording,
    resolutionSize, suffixFor, unavailableReason)
