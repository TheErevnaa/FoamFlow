#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""D9 FA-RF2-3 / FA-A74-3: per-phase inlet values of a multiphaseEuler inlet.

OpenFOAM 13 has one velocity field per phase (U.<phase>), so a velocity inlet
needs one velocity per phase, and a flow-rate inlet one rate per phase, divided
by the phase fraction (flowRateInletVelocityFvPatchVectorField.C:152, :325-330
`alpha`; tutorials/multiphaseEuler/aeratedStirredTankMRF/0/U.gas `alpha alpha.gas`).

The rows live under ``<boundary>/<velocityInlet|flowRateInlet>/phaseInlets``.
A project without them writes what it wrote before (phase initial U; one
shared rate), so nothing changes until the user saves the per-phase block.
"""
from __future__ import annotations

EPS = 1e-9

VELOCITY_INLET = '/velocityInlet'
FLOW_RATE_INLET = '/flowRateInlet'


def row_xpath(bc_xpath: str, relative: str, mid) -> str:
    return f'{bc_xpath}{relative}/phaseInlets/phaseInlet[material="{mid}"]'


def stored_velocity(db, bc_xpath: str, mid):
    """The saved inlet velocity [x, y, z] of phase ``mid``, or None."""
    if mid is None:
        return None
    path = row_xpath(bc_xpath, VELOCITY_INLET, mid) + '/velocity'
    try:
        if not db.exists(path):
            return None
        return [float(db.getValue(f'{path}/{axis}')) for axis in ('x', 'y', 'z')]
    except (LookupError, TypeError, ValueError):
        return None


def stored_flow_rate(db, bc_xpath: str, mid):
    """The saved flow rate of phase ``mid`` (text, the unit of the shared form), or None."""
    if mid is None:
        return None
    path = row_xpath(bc_xpath, FLOW_RATE_INLET, mid) + '/flowRate'
    try:
        return db.getValue(path) if db.exists(path) else None
    except (LookupError, TypeError):
        return None


def inlet_fraction(db, bc_xpath: str, mid, continuous: bool) -> float:
    """Volume fraction of phase ``mid`` at the inlet.

    Secondary phases are stored under volumeFractions; the continuous phase is
    what is left (alpha.py writes 1 - sum for it).
    """
    fractions = {}
    try:
        for el in db.getElements(bc_xpath + '/volumeFractions/volumeFraction'):
            m = el.find('{https://foamflow.org}material')
            f = el.find('{https://foamflow.org}fraction')
            if m is not None and f is not None:
                fractions[str(m.text)] = float(f.text)
    except (LookupError, TypeError, ValueError, AttributeError):
        fractions = {}
    if continuous:
        return 1.0 - sum(v for k, v in fractions.items() if k != str(mid))
    return fractions.get(str(mid), 0.0)


def write_rows(db, bc_xpath: str, relative: str, rows: dict):
    """Save the per-phase rows. ``db`` is an open CoreDB transaction.

    ``rows`` maps a material id to an [x, y, z] velocity (relative
    VELOCITY_INLET) or to a flow-rate text (relative FLOW_RATE_INLET).
    """
    from foamflow.coredb.libdb import E
    parent = bc_xpath + relative
    if not db.exists(parent + '/phaseInlets'):
        db.addElement(parent, E('phaseInlets'))
    for mid, value in rows.items():
        row = row_xpath(bc_xpath, relative, mid)
        if relative == VELOCITY_INLET:
            x, y, z = (str(float(c)) for c in value)
            if not db.exists(row):
                db.addElement(parent + '/phaseInlets',
                              E('phaseInlet', E('material', str(mid)),
                                E('velocity', E('x', x), E('y', y), E('z', z))))
            elif not db.exists(row + '/velocity'):
                db.addElement(row, E('velocity', E('x', x), E('y', y), E('z', z)))
            else:
                for axis, v in zip(('x', 'y', 'z'), (x, y, z)):
                    db.setValue(f'{row}/velocity/{axis}', v)
        else:
            text = str(value)
            if not db.exists(row):
                db.addElement(parent + '/phaseInlets',
                              E('phaseInlet', E('material', str(mid)), E('flowRate', text)))
            elif not db.exists(row + '/flowRate'):
                db.addElement(row, E('flowRate', text))
            else:
                db.setValue(row + '/flowRate', text)
