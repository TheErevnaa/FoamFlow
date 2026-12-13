# -*- coding: utf-8 -*-
"""One set of numbers for the shell's panels (GH LS F-03 / F-05).

Margins: a floating panel stands FLOAT_MARGIN from the viewport's edges and
FLOAT_GAP from the next panel.

Radii (owner spec 2026-12-07, GW.6 chrome point 3): every panel and toolbar
over the 3D view has the one 6 px corner of ``theming.smooth_corners``
(RADIUS_PANEL == RADIUS_BAR == smooth_corners.RADIUS): the settings sheet and
its folded tab, the floating Output and the Output card, the Tools box (open
and collapsed), the top and right tool bars and the chips. No 5 / 7 / 8 /
12 px radii and no pills. RADIUS_CONTROL is for buttons and fields inside a
panel, RADIUS_DOCKED (square) for anything docked edge to edge.
"""

from foamflow.view.theming.smooth_corners import RADIUS as _SMOOTH_RADIUS

FLOAT_MARGIN = 10
FLOAT_GAP = 8

RADIUS_PANEL = _SMOOTH_RADIUS
RADIUS_BAR = _SMOOTH_RADIUS
RADIUS_CONTROL = 6
RADIUS_DOCKED = 0

#: Owner spec 2026-12-07 point 5: the Output card at the bottom of the view
#: keeps this gap on its left and its right (beside the sheet, its folded
#: tab, a docked sheet, or the edge of the view) and CONSOLE_BOTTOM_GAP under it
CONSOLE_SIDE_GAP = 6
CONSOLE_BOTTOM_GAP = 10

#: F-05: a panel title is the theme's UI font, this much larger and semibold
#: (the mockup's 14 px title over its 12.5 px UI text)
TITLE_SCALE = 1.12

#: F-03 drew the edge of a floating panel as an outer shadow-coloured ring and
#: a border line inside its rectangle. Owner spec 2026-12-07 point 4 removed
#: both: a panel's colour meets the viewport directly. Kept as 0 for callers
#: that inset by it.
RING_W = 0


def panelRadius(floating: bool) -> int:
    """A floating panel is rounded; a docked one is square."""
    return RADIUS_PANEL if floating else RADIUS_DOCKED
