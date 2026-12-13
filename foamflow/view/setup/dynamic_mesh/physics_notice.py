# -*- coding: utf-8 -*-
"""DMPHYS A1-A3 (owner rule 2026-11-19): the notices of the dynamic-mesh windows.

* :func:`show_warnings` -- after the Dynamic Mesh page's Save, the ``warnings`` of
  dynamic_mesh.model.set: accepted values OpenFOAM 13 runs but whose physics breaks, each with
  its consequence (commands/dynamic_mesh/solver_limits.py). Nothing is refused by them.
* :func:`flag_stored_refusals` -- when a project opens, a stored Newmark beta OpenFOAM 13 would
  silently replace (Newmark.C:51-57), with the value v13 would use; Save refuses it until a
  value at or above that floor is entered.

Both are non-modal message boxes: they never block the window or a test driving it. The last
box shown is kept on the parent as ``_dynamicMeshNotice`` (window-level tests read it).
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def _show(parent, title: str, text: str):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMessageBox
    box = QMessageBox(QMessageBox.Icon.Warning, title, text, QMessageBox.StandardButton.Ok, parent)
    box.setModal(False)
    box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    box.show()
    if parent is not None:
        parent._dynamicMeshNotice = box
    return box


def warnings_text(warnings) -> str:
    return '\n\n'.join(w['text'] if isinstance(w, dict) else str(w) for w in warnings or [])


def show_warnings(parent, warnings):
    """A non-modal notice of the accepted values with a physics warning (None when there is none)."""
    if not warnings:
        return None
    title = parent.tr('Accepted with warnings') if parent is not None else 'Accepted with warnings'
    return _show(parent, title, warnings_text(warnings))


def refusal_lines(dynamic_mesh) -> list:
    from foamflow.commands.dynamic_mesh.solver_limits import stored_refusals
    return [f'{where}: {sentence}' for where, _field, sentence in stored_refusals(dynamic_mesh)]


def flag_stored_refusals(parent):
    """When a project opens: a non-modal notice of each stored rigid-body solver value OpenFOAM 13
    would replace (None when there is none, or no dynamic-mesh model can be read)."""
    try:
        from foamflow.commands.dynamic_mesh import model
        lines = refusal_lines(model.shared())
    except Exception:
        logger.debug('stored dynamic-mesh values could not be checked', exc_info=True)
        return None
    if not lines:
        return None
    title = parent.tr('Dynamic Mesh: values to change') if parent is not None else 'Dynamic Mesh: values to change'
    text = ('This project stores values OpenFOAM 13 would not run as stored. They are kept; Save refuses '
            'them until they are changed.\n\n' + '\n\n'.join(lines))
    return _show(parent, title, text)


# Q-DMPHYS-10 (owner yes 2026-11-19): when a project opens, a stored six-DoF axis angle limit
# (limitAngle, clockwise, counterclockwise; removed, OpenFOAM 13 axis.C:95 reads only axis) is
# named in one line. It is not a refusal: the values are ignored and dropped at the next Save.
_flag_stored_refusals_without_ignored = flag_stored_refusals


def ignored_line() -> str:
    """The notice line of the project file's dynamicMesh element ('' when nothing is ignored)."""
    from foamflow.base.dynamic_mesh.dynamic_mesh import DYNAMIC_MESH_PATH
    from foamflow.commands.dynamic_mesh.solver_limits import ignored_axis_limits_notice
    from foamflow.coredb import coredb
    return ignored_axis_limits_notice(coredb.CoreDB().getElement(DYNAMIC_MESH_PATH))


def flag_stored_refusals(parent):     # noqa: F811
    box = _flag_stored_refusals_without_ignored(parent)
    try:
        line = ignored_line()
    except Exception:
        logger.debug('stored dynamic-mesh axis limits could not be checked', exc_info=True)
        return box
    if not line:
        return box
    if box is not None:
        box.setText(box.text() + '\n\n' + line)
        return box
    title = parent.tr('Dynamic Mesh: values ignored') if parent is not None else 'Dynamic Mesh: values ignored'
    return _show(parent, title, line)


flag_stored_refusals.__wrapped__ = _flag_stored_refusals_without_ignored
