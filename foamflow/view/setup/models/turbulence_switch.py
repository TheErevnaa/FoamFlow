# -*- coding: utf-8 -*-
"""GG-157: the RAS/LES `turbulence on|off` switch of the Turbulence dialog.

/models/turbulenceModels/turbulence is written by momentum_transport.py as
`turbulence on|off`; XiFluid/1D sets it off.  Off keeps the model constructed
but freezes it: v13 kEpsilon::correct returns at once when turbulence_ is
false (RAS/kEpsilon/kEpsilon.C:176), and eddyViscosity::validate() still
computes nut once from the initial fields (eddyViscosity/eddyViscosity.C:93-96).

Kept out of turbulence_dialog.py so that file's register-cited lines stay put;
the dialog calls these from one line each.
"""
from PySide6.QtWidgets import QCheckBox, QFormLayout

XPATH_LEAF = '/turbulence'


def add_turbulence_switch(dialog, form: QFormLayout) -> QCheckBox:
    cb = QCheckBox(dialog.tr('Solve the turbulence model (turbulence on/off)'))
    cb.setObjectName('turbulenceSwitch')
    cb.setChecked(True)
    cb.setToolTip(dialog.tr(
        'OpenFOAM: momentumTransport -> turbulence. Off keeps the model '
        'constructed but skips its transport equations; nut stays at the '
        'value computed from the initial fields.'))
    form.addRow(cb)
    cb.toggled.connect(lambda _=False: dialog._updateV13SimTypeLabel())
    return cb


def load_turbulence_switch(dialog, eget) -> None:
    dialog._turbulenceCb.setChecked(
        eget(dialog._xpath + XPATH_LEAF, 'true').lower() != 'false')


def switch_value(dialog) -> bool:
    # The `turbulence` key of models.turbulence.save, which writes the leaf
    # (the default document carries the element and migrate.py:1686 adds it
    # to older ones, so a plain setValue reaches it).
    return dialog._turbulenceCb.isChecked()


def preview_text(dialog, is_laminar: bool) -> str:
    if is_laminar:
        return '—'
    cb = getattr(dialog, '_turbulenceCb', None)
    return 'on' if cb is None or cb.isChecked() else 'off'
