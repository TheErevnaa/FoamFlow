# -*- coding: utf-8 -*-
"""FOAMFlow rendering pipeline foundation (Results overhaul, Phase R1).

Pure-VTK package: NO Qt imports allowed anywhere in foamflow.base.render.
The Qt layer (foamflow/view/results/*) adapts these classes to widgets.

Model (simplified ParaView):
    source (vtkAlgorithm / vtkDataObject) -> [filters] -> mapper -> actor(s)

Modules:
    pipeline_item  DisplayItemBase and the filter-chain plumbing
    sources        Seed generation, sets-VTK reader, streamline tracer,
                   Lagrangian (particle) reader
    filters        Clip / Threshold / IsoVolume / Tube / Glyph / BandedContour
    scene          SceneManager: renderer-level state (color bars, triad,
                   background, transform repeats)
    animation      TimeClock (pure logic; the Qt layer provides the timer)
    exporters      screenshot / video / CSV / VTP writers
"""

from foamflow.base.render.pipeline_item import DisplayItemBase, FilterChain
from foamflow.base.render.animation import TimeClock
