# -*- coding: utf-8 -*-
"""The boundary temperature group (``boundary.fields`` group ``temperature``,
temperature.py) queued on a host dialog's batch writer.

The hosts that embed the temperature widget (free stream, flow-rate inlet,
intake fan, pressure inlet) save every group on one ``CoreDBWriter`` and
report its errors per label. The widget queues:

* ``queue_profile`` -- the profile with the label "Temperature Profile", and
  for a constant the temperature text as typed with the label "Temperature"
  (the store refuses a text that is no number, the writer names the label);
* ``queue_distribution`` -- for any other profile, one writer call (label
  "Temperature Profile") that runs ``temperature.data_steps`` in the writer's
  transaction: the outlet-mapped constant (stripped by its number check) and
  outlet patch, or the edited table / polynomial (None keeps the stored one).

``spatial_refusal`` is the widget's last check of a spatial table (every T > 0).
"""
from __future__ import annotations

from typing import Optional

from . import _bsteps
from . import temperature as _t

LABELS = {'profile': 'Temperature Profile', 'constant': 'Temperature'}


def queue_profile(writer, txpath: str, profile: str, constant: str, labels: Optional[dict] = None) -> None:
    labels = {**LABELS, **(labels or {})}
    writer.append(txpath + '/profile', profile, labels['profile'])
    if profile == _t.CONSTANT:
        writer.append(txpath + '/constant', constant, labels['constant'])


def distribution_steps(db, txpath: str, profile: str, constant=None, spec=None, spatial=None, piecewise=None,
                       polynomial=None, outlet_patch='', label: str = 'Temperature') -> list:
    """The writes of a profile other than constant (``BoundaryTemperature.applyToDB``)."""
    if profile == _t.OUTLET_MAPPED:
        constant = _t.constant_text(constant, label)
    return _t.data_steps(db, txpath, profile, constant, spec, spatial, piecewise, polynomial, outlet_patch or '',
                         raw=True)


def queue_distribution(writer, txpath: str, profile: str, constant=None, spec=None, spatial=None, piecewise=None,
                       polynomial=None, outlet_patch='', labels: Optional[dict] = None) -> None:
    labels = {**LABELS, **(labels or {})}

    def apply(db):
        _bsteps.apply_to_db(db, distribution_steps(db, txpath, profile, constant, spec, spatial, piecewise,
                                                   polynomial, outlet_patch, labels['constant']))
    writer.callFunction(apply, (), labels['profile'])


def spatial_refusal(rows, texts: Optional[dict] = None) -> Optional[str]:
    """The widget's last check of a spatial table before it queues it: every
    T > 0 (a cell that is no number raises the conversion's ValueError)."""
    t = {**_t.TEXTS, **(texts or {})}
    if not rows or any(float(row[3]) <= 0 for row in rows):
        return t['spatial_positive']
    return None


__all__ = ['LABELS', 'queue_profile', 'distribution_steps', 'queue_distribution', 'spatial_refusal']
