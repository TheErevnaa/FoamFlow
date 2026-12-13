# -*- coding: utf-8 -*-
"""LS-2 (owner answer 2026-11-19): the notices of a stored linear solver /
preconditioner pair OpenFOAM 13 does not run for the group's matrix in this
case (linear_solver_rules.stored_pair_refusals).

* :func:`flag_stored_pairs` -- when a project opens, a non-modal notice naming
  each such pair: the group, why v13 cannot run it and what is accepted. The
  pair is kept as stored; it is never converted.
* :func:`stored_pair_text` -- the same lines after a lead; Save shows it with
  ``STORED_PAIR_SAVE_REFUSED`` when it refuses the project (main_window), and
  Run refuses the pair at generation (setup_api rule numerics.linearSolverPair).

A separate module from the dialog: the dialog module holds no store write
(test_app_cmd_s4d_linear_solvers_commands scans it), and a message box's
setAttribute reads as one.
"""
from __future__ import annotations

import logging

from foamflow.coredb import coredb

logger = logging.getLogger(__name__)

STORED_PAIR_SAVE_REFUSED = ("The project was not saved: it stores a linear solver, preconditioner or smoother "
                            "OpenFOAM 13 does not run. Change it in Numerical Conditions > Linear Solvers, "
                            "then save.")


def stored_pair_text(lead=None, db=None):
    """The stored pairs v13 does not run, each with why and what to pick,
    after ``lead`` (default: the open notice's text); '' when there is none."""
    rules = _ls_rules()
    refusals = rules.stored_pair_refusals(db if db is not None else coredb.CoreDB())
    if not refusals:
        return ""
    return (lead or rules.STORED_PAIR_NOTICE) + "\n\n" + "\n\n".join(text for _g, _k, text in refusals)


def flag_stored_pairs(parent):
    """When a project opens: a non-modal notice naming each stored pair v13
    does not run (None when there is none). Kept on the parent as
    ``_linearSolverNotice``."""
    try:
        text = stored_pair_text()
    except Exception:
        logger.debug("stored linear solver pairs could not be checked", exc_info=True)
        return None
    if not text:
        return None
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMessageBox
    title = "Linear Solvers: pairs to change"
    box = QMessageBox(QMessageBox.Icon.Warning, title, text, QMessageBox.StandardButton.Ok, parent)
    box.setModal(False)
    box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    box.show()
    if parent is not None:
        parent._linearSolverNotice = box
    return box


def _ls_rules():
    from foamflow.commands.numerics import linear_solver_rules
    return linear_solver_rules
