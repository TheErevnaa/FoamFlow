#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from PySide6.QtWidgets import QVBoxLayout, QGroupBox, QLabel, QFormLayout
from PySide6.QtCore import Signal
from foamflow.view.theming import status_colors
from foamflow.view.setup.themed_style import themedStyle

from widgets.async_message_box import AsyncMessageBox

from foamflow.base.material.material import MaterialType
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.commands import session
from foamflow.commands.errors import ValidationFailed
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.project import Project
from foamflow.view.widgets.content_page import ContentPage
from foamflow.view.widgets.dialog_helper import DialogManagerMixin
from foamflow.view.widgets.layout_items import layoutWidgets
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
        self._multicompGroup.setObjectName('multicompGroup')
        themedStyle(self._multicompGroup, lambda: (
            f"QGroupBox#multicompGroup {{ font-weight: bold; border: 1px solid {status_colors.accent()};"
            " border-radius: 4px; margin-top: 8px; padding-top: 16px; }"
            "QGroupBox#multicompGroup::title { subcontrol-origin: margin; left: 10px; padding: 0 3px; }"))
        # Insert at the top of the main layout, before the card list
        main_layout = self._ui.cardList.parentWidget().layout()
        if main_layout:
            main_layout.insertWidget(0, self._multicompGroup)

        self._connectSignalsSlots(); self._addUserLibraryButton()  # 06 section 4: "My library" manager
        self._updateEnabled()
        self._load()

    def showEvent(self, ev):
        if not ev.spontaneous():
            self._syncCards()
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
            # S3-2: materials.remove deletes the material (a mixture with its species) in one transaction
            session().call('materials.remove', {'mid': card.mid, 'confirm': True})
            self._dropCard(card)
        except ValidationFailed as refusal:
            await AsyncMessageBox().information(self, self.tr('Material Removal Failed'), refusal.message)

    def _dropCard(self, card):
        # Disconnect before deleteLater: a pageReload delivered before the
        # deferred delete ran card.load() on a removed mid -> LookupError
        # (LWB-075 / WB-071 / WB-110 / WB-197 / GG-156).
        try:
            self.pageReload.disconnect(card.load)
        except (RuntimeError, TypeError):
            pass
        self._cardListLayout.removeWidget(card)
        card.hide()
        card.deleteLater()

    def _cards(self):
        cards = []
        for w in layoutWidgets(self._cardListLayout):
            if isinstance(w, (MaterialCard, MixtureCard)):
                cards.append(w)
        return cards

    def _syncCards(self):
        """Make the card list match the DB: materials removed elsewhere (a
        region material change, the Cell Zone dialog, a species edit) left a
        card whose load() raised LookupError; ones added elsewhere had none."""
        live = {mid: type_ for mid, _name, type_, _phase in MaterialDB.getMaterials()}
        shown = set()
        for card in self._cards():
            if card.mid not in live or card.mid in shown:
                self._dropCard(card)
            else:
                shown.add(card.mid)
        for mid in live:
            if mid not in shown:
                self._addCard(mid)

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
                self._mcTransportModeLabel.setText(self.tr('Explicit — {0}').format(model))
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
        for mid in added or ():     # accepted without an add result: nothing to show
            self._addCard(mid, type_)

    def _addUserLibraryButton(self):
        from PySide6.QtWidgets import QPushButton
        self._userLibraryButton = QPushButton(self.tr('My Library...'), self._ui.add.parentWidget())
        self._userLibraryButton.setObjectName('userLibraryButton')
        self._userLibraryButton.setToolTip(self.tr('Manage your own material library: edit, duplicate, '
                                                   'delete, export and import entries.'))
        layout = self._ui.add.parentWidget().layout()
        layout.insertWidget(layout.indexOf(self._ui.add), self._userLibraryButton)
        self._userLibraryButton.clicked.connect(self.openUserLibraryManager)

    def openUserLibraryManager(self):
        from .user_library_dialog import UserLibraryDialog
        return UserLibraryDialog.openUserLibraryManager(self)
