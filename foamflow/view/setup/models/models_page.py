#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

logger = logging.getLogger(__name__)

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QListWidgetItem

from foamflow.base.model.model import Models, DPMParticleType
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb import coredb
from foamflow.coredb.models_db import ModelsDB, MultiphaseModel, RadiationModel, FilmModel
from foamflow.coredb.scalar_model_db import UserDefinedScalarsDB
from foamflow.coredb.project import Project
from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
from foamflow.view.widgets.content_page import ContentPage
from foamflow.view.widgets.collapsible_group import CollapsibleGroup
from foamflow.view.widgets.dialog_helper import (
    DialogManagerMixin, mayOpenEditor, showModelessEditor)
from .DPM.DPM_dialog import DPMDialog
from .energy_dialog import EnergyDialog
from .models_page_ui import Ui_ModelsPage
from .multiphase_dialog import MultiphaseModelDialog
from .radiation_dialog import RadiationDialog
from .species_combustion_dialog import SpeciesCombustionDialog
from .phase_change.solidification_melting_dialog import SolidificationMeltingDialog
from .film_dialog import FilmDialog
from .structural_dialog import StructuralDialog
from .attached_files_panel import AttachedFilesPanel
from .turbulence_dialog import TurbulenceModelDialog
from .user_defined_scalars_dialog import UserDefinedScalarsDialog


class ModelItem(QListWidgetItem):
    def __init__(self, parent, model: Models, title, loadFunction, dialogClass = None):
        super().__init__(parent)
        self._model: Models = model
        self._title = title + ' / '
        self._load = loadFunction
        self._dialogClass = dialogClass

    def isEditable(self):
        return self._dialogClass is not None

    def openDialog(self, parent):
        if self._dialogClass:
            dialog = self._dialogClass(parent)
            dialog.accepted.connect(self.load)
            return showModelessEditor(
                parent, dialog, f'model.{self._model.value}', ('model', self._model.value))

        return None

    def load(self):
        self.setText(self._title + self._load())

        if self.isEditable():
            self.setFlags(self.flags() | Qt.ItemFlag.ItemIsEnabled)
        else:
            self.setFlags(self.flags() & ~Qt.ItemFlag.ItemIsEnabled)

    @property
    def model(self) -> Models:
        return self._model

    @property
    def dialogClass(self):
        return self._dialogClass

    @dialogClass.setter
    def dialogClass(self, dc):
        self._dialogClass = dc


class ModelsPage(ContentPage, DialogManagerMixin):
    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_ModelsPage()
        self._ui.setupUi(self)

        self._dialog = None
        self._modelessDialogs = set()

        self._items = {}

        multiphaseModelTexts = {
            MultiphaseModel.OFF: self.tr('Off'),
            MultiphaseModel.VOLUME_OF_FLUID: self.tr('Volume of Fluid'),
            MultiphaseModel.EULER_EULER: self.tr('Euler-Euler'),
            MultiphaseModel.DRIFT_FLUX: self.tr('Drift Flux'),
            MultiphaseModel.COMPRESSIBLE_VOF: self.tr('Compressible VOF'),
        }

        turbulenceModelTexts = {
            TurbulenceModel.INVISCID:           self.tr('Inviscid'),
            TurbulenceModel.LAMINAR:            self.tr('Laminar'),
            TurbulenceModel.SPALART_ALLMARAS:   self.tr('Spalart-Allmaras'),
            TurbulenceModel.K_EPSILON:          self.tr('k-epsilon'),
            TurbulenceModel.K_OMEGA:            self.tr('k-omega'),
            TurbulenceModel.TRANSITION_SST:     self.tr('Transition SST'),
            TurbulenceModel.DES:                self.tr('DES'),
            TurbulenceModel.LES:                self.tr('LES'),
        }

        DPMParticleTypeTexts = {
            DPMParticleType.NONE        : self.tr('None'),
            DPMParticleType.INERT       : self.tr('Inert'),
            DPMParticleType.DROPLET     : self.tr('Droplet'),
            DPMParticleType.COMBUSTING  : self.tr('Combusting'),
            DPMParticleType.DENSE       : self.tr('Dense'),
        }

        # Solver algorithm and flow formulation live on Setup > General.
        self._addModelItem(Models.TURBULENCE,
                           self.tr('Turbulence'),
                           self._getTurbulenceStatusText, TurbulenceModelDialog)

        self._addModelItem(Models.ENERGY,
                           self.tr('Energy'),
                           lambda: self.tr('Include') if self._summary('energy')['on'] else self.tr('Not Include'),
                           EnergyDialog)

        self._addModelItem(Models.MULTIPHASE,
                           self.tr('Multiphase'),
                           lambda: multiphaseModelTexts[MultiphaseModel(self._summary('multiphase')['model'])],
                           MultiphaseModelDialog)

        # -- Species & Combustion --
        workflow_names = {
            'off': self.tr('Off'),
            'nonReactingMulticomponent': self.tr('Species Transport'),
            'reactingMulticomponent': self.tr('Reacting Species Transport'),
            'premixedXi': self.tr('Premixed Combustion (Xi)'),
            'zoneCombustion': self.tr('Zone Combustion'),
        }
        self._addModelItem(Models.SPECIES_COMBUSTION,
                           self.tr('Species & Combustion'),
                           lambda: workflow_names.get(self._summary('species_combustion')['workflow'], self.tr('Off')),
                           SpeciesCombustionDialog)

        # -- Particle & Scalar Models --
        self._addModelItem(Models.DPM,
                           self.tr('DPM / Lagrangian'),
                           lambda: self._getDPMStatusText(DPMParticleTypeTexts),
                           DPMDialog)

        self._addModelItem(Models.SCALARS,
                           self.tr('User-defined Scalars'),
                           lambda: self.tr('Defined') if self._summary('scalars')['defined'] else self.tr('Not Defined'),
                           UserDefinedScalarsDialog)

        # -- Advanced Physics --
        self._addModelItem(Models.RADIATION,
                           self.tr('Radiation'),
                           lambda: self._getRadiationStatusText(),
                           RadiationDialog)

        film_names = {
            FilmModel.OFF: self.tr('Off'),
            FilmModel.ISOTHERMAL: self.tr('Isothermal'),
            FilmModel.THERMAL: self.tr('Thermal'),
        }
        self._addModelItem(Models.FILM,
                           self.tr('Thin Film'),
                           lambda: film_names.get(_enum(FilmModel, self._summary('film')['model']), self.tr('Off')),
                           FilmDialog)

        self._addModelItem(Models.STRUCTURAL,
                           self.tr('Structural Mechanics'),
                           self._getStructuralStatusText,
                           StructuralDialog)

        self._addModelItem(Models.SOLIDIFICATION_MELTING,
                           self.tr('Solidification & Melting'),
                           self._getSolidificationStatusText, SolidificationMeltingDialog)

        # V1 physics workflow order: establish energy and momentum modelling
        # first, then phase/radiation/species physics and specialised models.
        order = (
            Models.ENERGY, Models.SOLIDIFICATION_MELTING, Models.TURBULENCE, Models.MULTIPHASE,
            Models.RADIATION, Models.SPECIES_COMBUSTION, Models.DPM,
            Models.STRUCTURAL, Models.FILM, Models.SCALARS,
        )
        for target_row, model in enumerate(order):
            item = self._items[model]
            current_row = self._ui.list.row(item)
            self._ui.list.insertItem(target_row, self._ui.list.takeItem(current_row))
        self._ui.list.setUniformItemSizes(True)
        self._ui.list.setMinimumHeight(10 * 26 + 8)

        for i in range(self._ui.list.count()):
            self._ui.list.item(i).load()

        # F3: external data file attachments (picker/copy/provenance).
        self._attachedFilesGroup = CollapsibleGroup(
            self.tr('External Data Files'), 'modelsAttachedFiles', self)
        self._attachedFilesPanel = AttachedFilesPanel(self._attachedFilesGroup.body())
        self._attachedFilesGroup.setBodyWidget(self._attachedFilesPanel)
        self._ui.verticalLayout.insertWidget(self._ui.verticalLayout.count() - 1,
                                             self._attachedFilesGroup)

        self._connectSignalsSlots()
        self._updateEnabled()

    def _connectSignalsSlots(self):
        Project.instance().solverStatusChanged.connect(self._updateEnabled)
        # app.meshUpdated.connect(self._meshUpdated)

        self._ui.list.itemSelectionChanged.connect(self._selectionChanged)
        self._ui.list.itemDoubleClicked.connect(self._edit)

        self._ui.edit.clicked.connect(self._edit)

    def _updateEnabled(self):
        if WorkflowAPIFacade.instance().is_solver_active():
            self._ui.list.setEnabled(False)
            self._ui.edit.setEnabled(False)
        else:
            self._ui.list.setEnabled(True)
            self._selectionChanged()

    def _selectionChanged(self):
        if self._ui.list.selectedItems():
            self._ui.edit.setEnabled(True)
        else:
            self._ui.edit.setEnabled(False)

    def _edit(self):
        if WorkflowAPIFacade.instance().is_solver_active():
            return

        item = self._ui.list.currentItem()
        model = getattr(item, '_model', None)
        if not mayOpenEditor(self, ('model', getattr(model, 'value', model)), self._dialog):
            return
        self._dialog = item.openDialog(self)
        if self._dialog is not None:
            dialog = self._dialog
            self._modelessDialogs.add(dialog)
            dialog.destroyed.connect(
                lambda *_args, d=dialog: self._modelessDialogs.discard(d))
            self._dialog.accepted.connect(self._reloadAll)

    def closeEvent(self, event):
        for dialog in tuple(self._modelessDialogs):
            dialog.close()
        self._modelessDialogs.clear()
        super().closeEvent(event)

    def _reloadAll(self):
        """Reload all model items to reflect cross-item changes."""
        for i in range(self._ui.list.count()):
            self._ui.list.item(i).load()

    def _addModelItem(self, model, title, loadFunction, dialogClass=None):
        item = ModelItem(self._ui.list, model, title, loadFunction, dialogClass)
        self._items[model] = item

    def _getStructuralStatusText(self):
        # FA-A42-6: Structural is not offered on a multi-region case; the label
        # follows the dialog's rule (RegionDB.isMultiRegion()) and the writer
        # (models.summary answers both).
        if self._summary('structural')['structural']:
            return self.tr('Structural')
        return self.tr('Thermal Only')

    def _getSolidificationStatusText(self):
        # the count of enabled dedicated entries (models.summary)
        n = self._summary('solidification')['enabled']
        return self.tr('%1 enabled').replace('%1', str(n)) if n else self.tr('Off')

    def _getTurbulenceStatusText(self):
        # the registry label of the stored model key, or the legacy model value
        # when the registry cannot answer (models.summary)
        return self._summary('turbulence')['label']

    def _getDPMStatusText(self, texts):
        # the particle type of the DPM properties; None (shown as 'None') when
        # they cannot be read (models.summary logs why)
        return texts.get(_enum(DPMParticleType, self._summary('dpm')['particle_type']), self.tr('None'))

    def _getRadiationStatusText(self):
        model = _enum(RadiationModel, self._summary('radiation')['model'])
        names = {
            RadiationModel.OFF: self.tr('Off'),
            RadiationModel.P1: self.tr('P1'),
            RadiationModel.FVDOM: self.tr('fvDOM'),
            RadiationModel.VIEW_FACTOR: self.tr('viewFactor'),
            RadiationModel.OPAQUE_SOLID: self.tr('Opaque Solid'),
        }
        return names.get(model, self.tr('Off'))


# S1-6 part B: the rows read their values through models.summary (the page writes nothing).
def _summary(self, model: str) -> dict:
    """The values row ``model`` words (models.summary)."""
    from foamflow.commands import session
    return session().call('models.summary', {'model': model})[model]


def _enum(cls, value):
    """``cls(value)``, or None for a value the enum does not have."""
    try:
        return cls(value)
    except ValueError:
        return None


ModelsPage._summary = _summary



# R3 / FF-0342 (owner decision 2026-11-19): the New Project wizard's Species Model page records
# Include (/models/speciesRequested; models.summary species_combustion.requested) and leaves species
# off. While the Species & Combustion workflow is off, its row says the wizard asked for it and is
# preselected, so Edit opens the Species & Combustion dialog that completes the setup (workflow,
# mixture). Nothing is written by the page. EOF override; no line above moves.
_INIT_LOCAL_RMW_R3 = ModelsPage.__init__


def _speciesRequestedPending(page) -> bool:
    part = page._summary('species_combustion')
    return bool(part.get('requested')) and part.get('workflow', 'off') == 'off'


def _ModelsPage_init_rmw(self, parent):
    _INIT_LOCAL_RMW_R3(self, parent)
    item = self._items.get(Models.SPECIES_COMBUSTION)
    if item is None:
        return
    plain = item._load

    def load():
        text = plain()
        if _speciesRequestedPending(self):
            return text + ' ' + self.tr('(requested in the New Project wizard)')
        return text

    item._load = load
    item.load()
    if _speciesRequestedPending(self):
        self._ui.list.setCurrentItem(item)


def _installRMW_R3(cls) -> None:
    cls.__init__ = _ModelsPage_init_rmw


_installRMW_R3(ModelsPage)


# ---- FF-0769 (lane B): the Structural row in a multi-region case ------------------------------------------------
# Each solid region picks solid or solidDisplacement in Cell Zone Conditions (models.structural_region.save);
# models.summary answers {structural, multi_region, regions, count}. A multi-region case with structural regions
# reads "Per region (N structural)"; with none it keeps "Thermal Only". Appended so no cited line moves.
_structural_status_before_ff0769 = ModelsPage._getStructuralStatusText


def _ff0769_structural_status(self):
    row = self._summary('structural')
    if row.get('multi_region') and row.get('count'):
        return self.tr('Per region ({0} structural)').format(row['count'])
    return _structural_status_before_ff0769(self)


ModelsPage._getStructuralStatusText = _ff0769_structural_status


# ---- GW.6 lane A (widget audit out_D1 pages_setup/02_models, owner decision 2026-12-07; module tail) ------------
# The list is drawn as two aligned columns, Model | Current setting, by a delegate; rows whose setting is
# Off / None / Not Defined / Not Include are dimmed. Each item's text stays "Model / setting" (the recorded,
# searched form): the delegate draws it from two item roles set beside the text. The list is sized to its rows
# and a one-line hint sits under it, so Edit and External Data Files follow directly.
from PySide6.QtCore import QCoreApplication  # noqa: E402
from PySide6.QtGui import QPalette  # noqa: E402
from PySide6.QtWidgets import QLabel, QStyle, QStyledItemDelegate, QStyleOptionViewItem  # noqa: E402

_ROLE_MODEL = Qt.ItemDataRole.UserRole + 41
_ROLE_SETTING = Qt.ItemDataRole.UserRole + 42
_ROLE_INACTIVE = Qt.ItemDataRole.UserRole + 43
_INACTIVE_WORDS = ('Off', 'None', 'Not Defined', 'Not Include')


def _inactiveWords():
    return {QCoreApplication.translate('ModelsPage', w) for w in _INACTIVE_WORDS}


_ModelItem_load_noColumns = ModelItem.load


def _ModelItem_load_gw6(self):
    _ModelItem_load_noColumns(self)
    text = self.text()
    title = self._title
    setting = text[len(title):] if text.startswith(title) else text
    self.setData(_ROLE_MODEL, title[:-3] if title.endswith(' / ') else title)
    self.setData(_ROLE_SETTING, setting)
    self.setData(_ROLE_INACTIVE, setting.strip() in _inactiveWords())


ModelItem.load = _ModelItem_load_gw6


class _ModelColumnsDelegate(QStyledItemDelegate):
    """Model name in the first column, its current setting aligned in the second."""

    def __init__(self, view):
        super().__init__(view)
        self._view = view

    def _modelColumn(self, metrics, width):
        names = [self._view.item(i).data(_ROLE_MODEL) or '' for i in range(self._view.count())]
        widest = max((metrics.horizontalAdvance(n) for n in names), default=0)
        return min(widest + 18, int(width * 0.55))

    def paint(self, painter, option, index):
        model = index.data(_ROLE_MODEL)
        if model is None:
            return super().paint(painter, option, index)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ''
        widget = opt.widget
        style = widget.style() if widget is not None else None
        if style is not None:
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, widget)
        rect = opt.rect.adjusted(6, 0, -6, 0)
        metrics = opt.fontMetrics
        column = self._modelColumn(metrics, rect.width())
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        enabled = bool(opt.state & QStyle.StateFlag.State_Enabled)
        group = QPalette.ColorGroup.Normal if enabled else QPalette.ColorGroup.Disabled
        role = QPalette.ColorRole.HighlightedText if selected else QPalette.ColorRole.Text
        painter.save()
        painter.setFont(opt.font)
        painter.setPen(opt.palette.color(group, role))
        align = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        painter.drawText(rect.adjusted(0, 0, -(rect.width() - column), 0), align,
                         metrics.elidedText(model, Qt.TextElideMode.ElideRight, column - 6))
        if index.data(_ROLE_INACTIVE) and not selected:
            painter.setPen(opt.palette.color(QPalette.ColorGroup.Normal, QPalette.ColorRole.PlaceholderText))
        setting = index.data(_ROLE_SETTING) or ''
        painter.drawText(rect.adjusted(column, 0, 0, 0), align,
                         metrics.elidedText(setting, Qt.TextElideMode.ElideRight, rect.width() - column))
        painter.restore()

    def sizeHint(self, option, index):
        hint = super().sizeHint(option, index)
        hint.setHeight(max(hint.height(), option.fontMetrics.height() + 10))
        return hint


def _fitListToRows(page):
    lst = page._ui.list
    rows = lst.count()
    row_h = lst.sizeHintForRow(0) if rows else 0
    lst.setMinimumHeight(0)
    lst.setFixedHeight(row_h * rows + 2 * lst.frameWidth() + 2)
    lst.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)


_ModelsPage_init_noColumns = ModelsPage.__init__


def _ModelsPage_init_gw6(self, parent):
    _ModelsPage_init_noColumns(self, parent)
    try:
        lst = self._ui.list
        self._modelColumnsDelegate = _ModelColumnsDelegate(lst)
        lst.setItemDelegate(self._modelColumnsDelegate)
        _fitListToRows(self)
        hint = QLabel(self.tr('Double-click a row or click Edit to configure the model.'), self)
        hint.setObjectName('modelsListHint')
        hint.setWordWrap(True)
        layout = self._ui.verticalLayout
        layout.insertWidget(layout.indexOf(lst) + 1, hint)
        self._modelsListHint = hint
    except Exception:  # noqa: BLE001 - the page keeps the plain list rather than failing to open
        logger.warning('GW.6 Models page columns not applied', exc_info=True)


_ModelsPage_init_gw6.__wrapped__ = _ModelsPage_init_noColumns
ModelsPage.__init__ = _ModelsPage_init_gw6
