# -*- coding: utf-8 -*-
"""Keeping the 3D view interactive on large surface sets (GH S10c).

Modules (each ported from FoamMesh's rendering package and adapted):
    interaction_lod  reduced stand-ins built on the VTK worker, swapped in
                     while the camera moves when full frames are slow
    preview_clip     mapper clipping-plane preview of a moving clip plane,
                     then a clean hand-over to the exact cut
    pick_alone       picks that draw only the picked renderer, at full detail

Pure VTK; no Qt.  In use: interaction_lod (results_canvas) and preview_clip
(clip_widgets).  pick_alone is ported but not wired anywhere yet (A5-08).
"""
