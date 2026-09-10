#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from PySide6.QtWidgets import QVBoxLayout, QGroupBox, QLabel, QFormLayout
from PySide6.QtCore import Signal

from widgets.async_message_box import AsyncMessageBox

from foamflow.base.material.material import MaterialType
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb import coredb
from foamflow.coredb.configurations import ConfigurationException
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.project import Project
from foamflow.view.widgets.content_page import ContentPage
from foamflow.view.widgets.dialog_helper import DialogManagerMixin
from .material_add_dialog import MaterialAddDialog
from .material_card import MaterialCard
from .material_page_ui import Ui_MaterialPage
from .mixture_card import MixtureCard


class MaterialPage(ContentPage, DialogManagerMixin):
    pageReload = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_MaterialPage()
        self._ui.setupUi(self)

        self._cardListLayout = QVBoxLayout(self._ui.cardList)
        self._cardListLayout.addStretch()
        self._cardListLayout.setContentsMargins(0, 0, 0, 0)

        self._addDialog = None

        # Multicomponent status panel (visible only when species model is on)
        self._multicompGroup = QGroupBox(self.tr("Multicomponent Species Transport"))
        mc_layout = QFormLayout(self._multicompGroup)
        self._mcWorkflowLabel = QLabel()
        self._mcMixtureLabel = QLabel()
        self._mcTransportModeLabel = QLabel()
        self._mcSpeciesCountLabel = QLabel()
        mc_layout.addRow(self.tr("Active Workflow:"), self._mcWorkflowLabel)
        mc_layout.addRow(self.tr("Assigned Mixture:"), self._mcMixtureLabel)
        mc_layout.addRow(self.tr("Transport Mode:"), self._mcTransportModeLabel)
        mc_layout.addRow(self.tr("Species Count:"), self._mcSpeciesCountLabel)
        self._multicompGroup.setStyleSheet(
            "QGroupBox { font-weight: bold; border: 1px solid #07c; border-radius: 4px; "
            "margin-top: 8px; padding-top: 16px; }"
            "QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 3px; }")
        # Insert at the top of the main layout, before the card list
        main_layout = self._ui.cardList.parentWidget().layout()
        if main_layout:
            main_layout.insertWidget(0, self._multicompGroup)

        self._connectSignalsSlots()
        self._updateEnabled()
        self._load()

    def showEvent(self, ev):
        if not ev.spontaneous():
            self.pageReload.emit()
            self._updateMulticompPanel()

        return super().showEvent(ev)


    @qasync.asyncSlot()
    async def _remove(self, card: MaterialCard):
        # The count of the layout returns one more than the number of cards, because of the stretch.
        if self._cardListLayout.count() < 3:
            await AsyncMessageBox().information(self, self.tr("Remove material"),
                                                self.tr("At least one material is required and cannot be removed."))
            return

        if not await AsyncMessageBox().confirm(
                self, self.tr("Remove material"), self.tr('Remove material "{}"'.format(card.name))):
            return

        try:
            with coredb.CoreDB() as db:
                MaterialDB.removeMaterial(db, card.mid)
            self._cardListLayout.removeWidget(card)
            card.deleteLater()
        except ConfigurationException as ex:
            await AsyncMessageBox().information(self, self.tr('Material Removal Failed'), str(ex))

    def _connectSignalsSlots(self):
        Project.instance().solverStatusChanged.connect(self._updateEnabled)

        self._ui.add.clicked.connect(self._add)

    def _load(self):
        while self._cardListLayout.count() > 1:
            item = self._cardListLayout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for mid, name, formula, phase in MaterialDB.getMaterials():
            self._addCard(mid)
        self._updateMulticompPanel()

    def _updateMulticompPanel(self):
        """Update multicomponent info panel visibility and content."""
        try:
            from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
            workflow = SpeciesCombustionModelDB.getWorkflowType()
            if workflow == 'off':
                self._multicompGroup.setVisible(False)
                return

            self._multicompGroup.setVisible(True)
            workflow_labels = {
                'nonReactingMulticomponent': self.tr('Species Transport'),
                'reactingMulticomponent': self.tr('Reacting Species Transport'),
                'premixedXi': self.tr('Premixed Combustion (Xi)'),
                'zoneCombustion': self.tr('Zone Combustion'),
            }
            self._mcWorkflowLabel.setText(workflow_labels.get(workflow, workflow))

            params = SpeciesCombustionModelDB.getSpeciesTransportParams()
            mixture_mid = params.get('mixtureMaterial', '')
            if mixture_mid:
                # Get mixture name
                try:
                    for mid, name, _, _ in MaterialDB.getMaterials('mixture'):
                        if mid == mixture_mid:
                            self._mcMixtureLabel.setText(name)
                            break
                    else:
                        self._mcMixtureLabel.setText(mixture_mid)
                except Exception:
                    self._mcMixtureLabel.setText(mixture_mid)

                species = MaterialDB.getSpecies(mixture_mid)
                self._mcSpeciesCountLabel.setText(str(len(species)))
            else:
                self._mcMixtureLabel.setText(self.tr('(none selected)'))
                self._mcSpeciesCountLabel.setText('0')

            transport_mode = params.get('thermophysicalTransportMode', 'openfoamDefault')
            if transport_mode == 'openfoamDefault':
                self._mcTransportModeLabel.setText(self.tr('OpenFOAM Default'))
            else:
                model = params.get('thermophysicalTransportModel', '')
                self._mcTransportModeLabel.setText(self.tr(f'Explicit — {model}'))
        except Exception:
            self._multicompGroup.setVisible(False)

    def _updateEnabled(self):
        self._ui.add.setEnabled(not WorkflowAPIFacade.instance().is_solver_active())

    def _add(self):
        self._addDialog = MaterialAddDialog(self)
        self._addDialog.accepted.connect(self._addDialogAccepted)
        self._addDialog.open()

    def _addCard(self, mid: str, type_=None):
        if type_ is None:
            type_ = MaterialDB.getType(mid)

        if type_ == MaterialType.NONMIXTURE:
            card = MaterialCard(mid)
        elif type_ == MaterialType.MIXTURE:
            card = MixtureCard(mid)
        else:
            return

        self._cardListLayout.insertWidget(0, card)
        card.load()
        card.removeClicked.connect(self._remove)
        self.pageReload.connect(card.load)

    def _addDialogAccepted(self):
        type_, added = self._addDialog.result()
        for mid in added:
            self._addCard(mid, type_)
