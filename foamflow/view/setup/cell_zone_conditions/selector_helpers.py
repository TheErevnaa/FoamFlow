#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Selector-mode policy for cell-zone combos — Phase 5 track C.

Decides whether a suggestion combo can safely become a HARD (non-editable)
selector, or must stay EDITABLE. The overriding rule is NO DATA LOSS: a stored
value that is not in the suggestion set must keep the editable control so it is
never silently replaced. Only when the valid set is closed, non-empty, and the
current value is in it (or empty) do we lock the control.
"""


def selector_mode(suggestions, current_value, *, closed_set):
    """Return 'hard' or 'editable'.

    - closed_set=False                -> editable (set may be incomplete)
    - empty suggestions               -> editable (nothing to pick from)
    - current_value set but not listed -> editable (preserve the stored value)
    - otherwise                       -> hard
    """
    if not closed_set:
        return 'editable'
    if not suggestions:
        return 'editable'
    if current_value and current_value not in suggestions:
        return 'editable'
    return 'hard'
