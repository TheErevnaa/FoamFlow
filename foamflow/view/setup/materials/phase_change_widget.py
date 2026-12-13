# -*- coding: utf-8 -*-
"""Material dialog group "Solid-liquid phase change" (PCM plan 5.3).

Shown for a liquid non-mixture material, and for any material that already holds a block. Edits the three values
(solidus, liquidus, latent heat of fusion); a value changed here is graded ``user`` and loses its citation, an
unchanged one keeps both. Leaving all three empty removes the block. The page of the Solidification model reads this
block from the assigned material; it never writes it.

Usage (same shape as ThermoExtrasWidget):  ``w = PhaseChangeWidget.attach(dialog, layout, phase, type, mid)``
then ``w.load(db, xpath)`` / ``w.store(db, xpath)`` (inside the transaction).
"""
from __future__ import annotations

import html

from PySide6.QtGui import QDoubleValidator
from PySide6.QtWidgets import QFormLayout, QGroupBox, QLabel, QLineEdit

from foamflow.base.material.library import phase_change as PC
from foamflow.base.material.material import MaterialType, Phase
from foamflow.coredb import material_phase_change as MPC
from foamflow.coredb.configurations import ConfigurationException

ROWS = (('Tsolidus', 'Solidus temperature [K]', 'Temperature below which the material is fully solid.'),
        ('Tliquidus', 'Liquidus temperature [K]', 'Temperature above which the material is fully liquid. '
                                                    'Equal to the solidus for a pure substance.'),
        ('latentHeatFusion', 'Latent heat of fusion [J/kg]', 'Heat of fusion only, not a storage capacity over a '
                                                              'temperature range.'))


class PhaseChangeWidget(QGroupBox):
    @classmethod
    def attach(cls, dialog, layout, phase, materialType, mid):
        widget = cls(dialog, phase, materialType, mid)
        layout.addWidget(widget)
        return widget

    def __init__(self, parent, phase, materialType, mid):
        super().__init__(parent)
        self.setObjectName('phaseChangeGroup')
        self.setTitle(self.tr('Solid-liquid phase change'))
        self._mid = mid
        self._eligible = materialType == MaterialType.NONMIXTURE and phase == Phase.LIQUID
        self._before: PC.SolidLiquid | None = None
        self._editors = {}
        form = QFormLayout(self)
        for key, label, tip in ROWS:
            edit = QLineEdit(self)
            edit.setObjectName(f'phaseChange_{key}')
            edit.setToolTip(self.tr(tip))
            edit.setValidator(QDoubleValidator(0.0, 1e12, 9, edit))
            self._editors[key] = edit
            form.addRow(self.tr(label), edit)
        self._provenance = QLabel(self)
        self._provenance.setObjectName('phaseChangeProvenance')
        self._provenance.setWordWrap(True)
        form.addRow(self.tr('Source'), self._provenance)
        self.setVisible(self._eligible)

    # ------------------------------------------------------------------------------------ load
    def load(self, db, xpath):
        sl = MPC.readSolidLiquid(db, self._mid)
        self._before = sl
        for key, edit in self._editors.items():
            v = getattr(sl, key) if sl else None
            edit.setText('' if v is None else f'{v:.9g}')
        self.setVisible(self._eligible or sl is not None)
        self._provenance.setText(self._provenanceText(sl))

    def _provenanceText(self, sl):
        if sl is None:
            return self.tr('Not set. Values typed here are marked as user-entered, without a citation.')
        esc = html.escape
        parts = []
        for key, label, _tip in ROWS:
            if getattr(sl, key) is None:
                continue
            refs = ', '.join(sl.references.get(key) or []) or self.tr('no citation')
            parts.append(f'{esc(label.split(" [")[0])}: {esc(str(sl.quality.get(key, PC.USER_GRADE)))} ({esc(refs)})')
        return '; '.join(parts)

    # ------------------------------------------------------------------------------------ store
    def typed(self) -> dict:
        out = {}
        for key, edit in self._editors.items():
            text = edit.text().strip()
            try:
                out[key] = float(text) if text else None
            except ValueError:
                raise ConfigurationException(self.tr('{0}: "{1}" is not a number').format(key, text))
        return out

    def storeLocal(self, db, xpath):
        """Write the block (or remove it when all three are empty). Call inside the transaction."""
        if not self.isVisibleTo(self.parentWidget()) and self._before is None:
            return
        # S3-1: the Material dialog's OK sends the texts to materials.material.set; the write is the command's
        from foamflow.commands.materials.properties import write_phase_change
        typed = self.typed()
        if all(v is None for v in typed.values()):
            write_phase_change(db, self._mid, self._before, None)
            return
        sl = MPC.graded_for_edit(self._before, typed)
        err = PC.problems(sl)
        if err:
            raise ConfigurationException(self.tr('Solid-liquid phase change: ') + '; '.join(err))
        write_phase_change(db, self._mid, self._before, sl)

    def _unchanged(self, sl) -> bool:
        b = self._before
        return b is not None and sl.values() == b.values() and sl.quality == b.quality
# R-SOL (one code path, 2026-11-18): the group's store is storeLocal, an old write path: the
# Material dialog's OK sends this group with the whole dialog to 'materials.material.set' (the
# group's write depends on the dialog's specification choices, so it is not sent alone).
PhaseChangeWidget.store = PhaseChangeWidget.storeLocal
