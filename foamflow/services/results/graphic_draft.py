"""GH R4T T9: a graphic being created in the graphic editor.

The graphic is not in the project until the workspace adds it.  A Save that
stopped half way may still have stored it (the graphic dialog stores the
graphic as it adds its surfaces).  ``discardUnadded`` removes that copy so a
cancelled create leaves nothing behind.  It lives here, not in the view, so
results views keep reaching the store through the services (W3-B).
"""
from __future__ import annotations


def isAdded(graphic) -> bool:
    from foamflow.base.graphic.graphics_db import GraphicsDB
    try:
        GraphicsDB().getVisualReport(graphic.uuid)
    except KeyError:
        return False
    return True


def discardUnadded(graphic) -> bool:
    """Remove the stored copy of ``graphic`` when it was never added to the
    project.  True when a copy was removed."""
    if graphic is None or isAdded(graphic):
        return False
    from foamflow.coredb import coredb
    path = graphic.GRAPHICS_PATH + graphic.xpath()
    with coredb.CoreDB():
        db = coredb.CoreDB()
        if not db.exists(path):
            return False
        db.removeElement(path)
    return True
