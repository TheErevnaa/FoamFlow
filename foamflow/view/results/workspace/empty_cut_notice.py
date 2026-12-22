#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The words on the 3D view while a cut is empty (R11.26, RG-149).

An empty cut draws nothing, so the view looked broken.  A line of text now stays on the view as long as a plane on
screen, or the surface being edited, cuts nothing; it goes as soon as the cut has cells again.
"""
from __future__ import annotations

from PySide6.QtCore import QCoreApplication


def noticeActor(text: str):
    """``text`` across the top of the view, in the theme's warning colour."""
    from vtkmodules.vtkRenderingCore import vtkTextActor
    from .plane_manipulator import _fontFile, theme_rgb
    actor = vtkTextActor()
    actor.SetInput(text)
    actor.SetPickable(0)
    actor.UseBoundsOff()
    actor.GetPositionCoordinate().SetCoordinateSystemToNormalizedViewport()
    actor.SetPosition(0.5, 0.86)
    look = actor.GetTextProperty()
    look.SetFontSize(16)
    font = _fontFile()
    if font is not None:
        look.SetFontFamily(4)       # VTK_FONT_FILE
        look.SetFontFile(font)
    look.SetJustificationToCentered()
    look.SetVerticalJustificationToTop()
    look.SetColor(*theme_rgb('status.warning.text', (0.85, 0.45, 0.05)))
    look.SetBackgroundColor(*theme_rgb('status.warning.bg', (0.15, 0.15, 0.15)))
    look.SetBackgroundOpacity(0.9)
    return actor


def textFor(records) -> str:
    """What the view says about ``plane_cut.emptyPlaneCuts`` records ('' for none)."""
    names = [f'"{record["name"]}"' for record in records]
    if not names:
        return ''
    if len(names) == 1:
        inside = 'inside its bounds' in str(records[0].get('reason', ''))
        text = (QCoreApplication.translate('EmptyCutNotice', 'Nothing to show on {0}: the plane does not cut the '
                                           'model inside its box.') if inside else
                QCoreApplication.translate('EmptyCutNotice', 'Nothing to show on {0}: the plane does not cut the '
                                           'model here.'))
        return text.format(names[0])
    return QCoreApplication.translate('EmptyCutNotice', 'Nothing to show on {0}: these planes do not cut the '
                                      'model here.').format(', '.join(names))


def sync(view, records) -> None:
    """Show, change or take away the words on ``view`` (a graphic's view)."""
    if getattr(view, '_view', None) is None:        # nothing to write on
        return
    text = textFor(records)
    old = getattr(view, '_emptyCutNotice', None)
    renderer = view._view.renderer()
    if old is not None:
        if text and old.GetInput() == text and renderer.HasViewProp(old):
            return
        renderer.RemoveViewProp(old)
        view._emptyCutNotice = None
    if text:
        view._emptyCutNotice = noticeActor(text)
        renderer.AddViewProp(view._emptyCutNotice)
    if text or old is not None:
        view._view.refresh()
