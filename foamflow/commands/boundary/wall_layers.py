# -*- coding: utf-8 -*-
"""The wall layers of a wall's temperature (wall_layers_widget.py): the rule
the thermally coupled wall dialog and the wall dialog's heat transfer save
through.

``rows`` are ``[thickness, thermal conductivity]`` pairs, in the box's order
(a removed row is not in them). On: the ``disabled`` attribute ``false``, then
the two space-joined lists, written with the box's labels ("Thickness",
"Thermal Conductivity"; the store refuses a text that is no number). Off: the
attribute ``true`` only (the stored lists stay).

``partner_steps`` -- the thermally coupled wall's partner: its layers
switched off, and when the boundary's are on the same lists reversed (the
partner sees the layers from its side).
"""
from __future__ import annotations

from typing import Optional

from . import _bsteps

LABELS = {'thickness': 'Thickness', 'thermal_conductivity': 'Thermal Conductivity'}


def _cell(v) -> str:
    if isinstance(v, float):
        text = repr(v)
        return text[:-2] if text.endswith('.0') else text
    return '' if v is None else str(v).strip()


def lists(rows) -> tuple:
    """The two space-joined texts of ``rows``."""
    rows = rows or []
    return ' '.join(_cell(r[0]) for r in rows), ' '.join(_cell(r[1]) for r in rows)


def read(db, xpath: str) -> dict:
    """``{'on', 'rows'}`` as the box loads them (pairs up to the shorter list)."""
    thickness = db.getValue(xpath + '/thicknessLayers').split()
    conductivity = db.getValue(xpath + '/thermalConductivityLayers').split()
    return {'on': db.getAttribute(xpath, 'disabled') == 'false',
            'rows': [[t, k] for t, k in zip(thickness, conductivity)]}


def list_steps(xpath: str, rows, labels: Optional[dict] = None) -> list:
    """The two lists, written with the box's labels."""
    labels = {**LABELS, **(labels or {})}
    thickness, conductivity = lists(rows)
    return [_bsteps.setNoted(xpath + '/thicknessLayers', thickness, 'wall_layers', labels['thickness']),
            _bsteps.setNoted(xpath + '/thermalConductivityLayers', conductivity, 'wall_layers',
                             labels['thermal_conductivity'])]


def steps(xpath: str, on: bool, rows, labels: Optional[dict] = None) -> list:
    if not on:
        return [_bsteps._steps.set_attribute(xpath, 'disabled', 'true')]
    return [_bsteps._steps.set_attribute(xpath, 'disabled', 'false')] + list_steps(xpath, rows, labels)


def _reverse(text: str) -> str:
    return ' '.join(text.split()[::-1])


def partner_steps(partner_xpath: str, on: bool, rows) -> list:
    out = [_bsteps._steps.set_attribute(partner_xpath, 'disabled', 'true')]
    if on:
        thickness, conductivity = lists(rows)
        out += [_bsteps.setNoted(partner_xpath + '/thicknessLayers', _reverse(thickness), 'wall_layers', None),
                _bsteps.setNoted(partner_xpath + '/thermalConductivityLayers', _reverse(conductivity), 'wall_layers',
                                 None)]
    return out


__all__ = ['LABELS', 'lists', 'read', 'list_steps', 'steps', 'partner_steps']


# ------------------------------------------------------- GW.6 NEW-DF-X2 (owner yes 2026-12-07; module tail)
# The wall layers start EMPTY (boundary_condition.xml wall and thermoCoupledWall wallLayers, migrate.py): the old
# 0.001 m / 10 W/(m K) were FoamFlow-invented. OpenFOAM 13 has no default for them: with thicknessLayers present
# it reads both lists (coupledTemperatureFvPatchScalarField.C:156-159; the wall's externalTemperature the same,
# externalTemperatureFvPatchScalarField.C:145-156, 194-199). So while the layers are ON, Save refuses no row or an empty
# cell, says why and what to enter; with the layers off nothing is refused (the stored lists are not written).
# No v13 tutorial sets thicknessLayers, so no number is offered as a placeholder.
COUPLED_T_REF = ('src/ThermophysicalTransportModels/coupledThermophysicalTransportModels/coupledTemperature/'
                 'coupledTemperatureFvPatchScalarField.C:156-159')
PLACEHOLDERS = {'thickness': 'thickness, m', 'thermal_conductivity': 'kappa, W/(m·K)'}


def blank_refusal(on, rows, labels: Optional[dict] = None) -> Optional[tuple]:
    """``('wall_layers', 'missing', message)`` while the layers are on and a row is missing or has an empty
    cell; else None."""
    from . import v13_values as _v13
    if not on:
        return None
    labels = {**LABELS, **(labels or {})}
    rows = list(rows or [])
    if not rows:
        return 'wall_layers', 'missing', _v13.required_text(
            'Wall Layers', 'thicknessLayers and kappaLayers once the wall layers are on', COUPLED_T_REF,
            'at least one layer (thickness in m, thermal conductivity in W/(m·K)), or turn the wall layers off')
    for i, row in enumerate(rows, 1):
        for cell, key, entry, enter in ((row[0] if len(row) > 0 else None, 'thickness', 'thicknessLayers',
                                         'the layer thickness in m'),
                                        (row[1] if len(row) > 1 else None, 'thermal_conductivity', 'kappaLayers',
                                         'the layer thermal conductivity in W/(m·K)')):
            if _v13.blank(_cell(cell)):
                return 'wall_layers', 'missing', _v13.required_text(
                    f'Wall layer {i}, {labels[key]}', entry, COUPLED_T_REF, f'{enter}, or turn the wall layers off')
    return None


__all__ = __all__ + ['COUPLED_T_REF', 'PLACEHOLDERS', 'blank_refusal']
