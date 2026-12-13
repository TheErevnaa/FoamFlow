#!/usr/bin/env python
# -*- coding: utf-8 -*-

# Split out of supersonic_inflow_dialog.py: two RELATIVE_XPATH values in one module are
# resolved last-wins by the address scanners (test_writer_idioms_left_operand).

from .supersonic_inflow_dialog import SupersonicInflowDialog


class SupersonicFreestreamDialog(SupersonicInflowDialog):
    """GG-360/GG-439: OpenFOAM supersonicFreestream U patch field (v13
    nacaAirfoil INLE1, prism walls): the free-stream state UInf/pInf/TInf and
    gamma (supersonicFreestreamType; u.py _constructSupersonicFreestream)."""

    RELATIVE_XPATH = '/supersonicFreestream'
    TITLE = 'Supersonic Freestream'
    HAS_GAMMA = True

    def _loadExtra(self, db, xp):
        self._gamma.setText(db.getValue(xp + '/gamma'))

    def _extraValues(self):
        return {'gamma': self._gamma.text()}, {'gamma': self.tr('Gamma')}

# ------------------------------------------------------- MRMP lane C: gas phase of a multiphase region (module tail)
# On a multiphase region the patch takes R = 1/(psi*T) of one phase: the form shows a Gas Phase row with the
# region's perfect-gas phases when boundary.fields.get says the value applies (a multiphase region, and a schema
# that holds <supersonicFreestream>/gasPhase), and the OK button sends it through boundary.fields.set, which
# refuses what the writer refuses (commands/boundary/outlets.py, ssf_gas_phase_refusal).
GAS_PHASE_NOT_CHOSEN = 'Not chosen (the single perfect-gas phase)'
GAS_PHASE_TOOLTIP = ('The perfect-gas phase whose psi and T the free-stream state uses: OpenFOAM 13 takes the gas '
                     'constant as R = 1/(psi*T) of one phase.')


def _SupersonicFreestreamDialog_load(self):
    SupersonicInflowDialog._load(self)
    self._loadGasPhase()


def _SupersonicFreestreamDialog_loadGasPhase(self):
    from PySide6.QtWidgets import QComboBox, QFormLayout
    from foamflow.commands.session import session
    from foamflow.coredb.material_db import MaterialDB
    got = session().call('boundary.fields.get', {'bcid': int(self._bcid)}, raw=True)
    if getattr(self, '_gasPhase', None) is None:
        from foamflow.view.widgets.layout_items import childLayouts
        form = next(lay for lay in childLayouts(self.layout()) if isinstance(lay, QFormLayout))
        self._gasPhase = QComboBox()
        self._gasPhase.setObjectName('gasPhase')
        self._gasPhase.setToolTip(self.tr(GAS_PHASE_TOOLTIP))
        form.addRow(self.tr('Gas Phase'), self._gasPhase)
        self._gasForm = form
    self._gasApplies = bool((got.get('applies') or {}).get('gas_phase'))
    choices = next((f.get('choices') or [] for f in got.get('fields') or [] if f.get('name') == 'gas_phase'), [])
    self._gasPhase.clear()
    for mid in choices:
        self._gasPhase.addItem(self.tr(GAS_PHASE_NOT_CHOSEN) if mid == '' else MaterialDB.getName(mid), mid)
    index = self._gasPhase.findData(str((got.get('values') or {}).get('gas_phase') or ''))
    self._gasPhase.setCurrentIndex(max(index, 0))
    self._gasForm.setRowVisible(self._gasPhase, self._gasApplies)


def _SupersonicFreestreamDialog_extraValues(self):
    values, labels = {'gamma': self._gamma.text()}, {'gamma': self.tr('Gamma')}
    if getattr(self, '_gasApplies', False):
        values['gas_phase'] = self._gasPhase.currentData() or ''
        labels['gas_phase'] = self.tr('Gas Phase')
    return values, labels


SupersonicFreestreamDialog._load = _SupersonicFreestreamDialog_load
SupersonicFreestreamDialog._loadGasPhase = _SupersonicFreestreamDialog_loadGasPhase
SupersonicFreestreamDialog._extraValues = _SupersonicFreestreamDialog_extraValues


# ------------------------------------------------------- GW.6 (widget audit bc/10_supersonicFreestream, owner yes 2026-12-07)
# 'Gamma' reads 'Ratio of specific heats, gamma [-]' (the Plenum dialog's name for the same quantity) and the
# multiphase Gas phase row sits directly above it. No default is added: v13 reads UInf, pInf, TInf and gamma
# with no default (supersonicFreestreamFvPatchVectorField.C:45-48), so the fields still open empty (DF-12).
GAMMA_LABEL = 'Ratio of specific heats, gamma [-]'
_loadGasPhaseBefore = SupersonicFreestreamDialog._loadGasPhase


def _SupersonicFreestreamDialog_loadGasPhase_gw6(self):
    first = getattr(self, '_gasPhase', None) is None
    _loadGasPhaseBefore(self)
    form = self._gasForm
    label = form.labelForField(self._gamma)
    if label is not None:
        label.setText(self.tr(GAMMA_LABEL))
    if first:
        gRow, _r = form.getWidgetPosition(self._gamma)
        pRow, _r = form.getWidgetPosition(self._gasPhase)
        if 0 <= gRow < pRow:
            taken = form.takeRow(pRow)
            form.insertRow(gRow, taken.labelItem.widget(), taken.fieldItem.widget())
        form.setRowVisible(self._gasPhase, self._gasApplies)


SupersonicFreestreamDialog._loadGasPhase = _SupersonicFreestreamDialog_loadGasPhase_gw6
