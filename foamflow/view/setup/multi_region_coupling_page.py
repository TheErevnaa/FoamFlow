# -*- coding: utf-8 -*-
"""Setup page for volumetric inter-region fvModels coupling."""
import qasync
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QLabel, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget, QFormLayout, QLineEdit, QPushButton, QCheckBox, QDialog,
    QMessageBox,
)

from widgets.async_message_box import AsyncMessageBox

from foamflow.coredb import coredb
from foamflow.view.widgets.content_page import ContentPage
from foamflow.view.setup.models.fvmodel_editor import FvModelEditor, editor_specs
from foamflow.view.setup.models.additional_fvmodels_editor import AdditionalFvModelsEditor
from foamflow.view.setup.mesh_interfaces.baffle_editor import BaffleEditor
from foamflow.coredb.region_db import RegionDB
from foamflow.view.theming import status_colors
from foamflow.view.setup.themed_style import themedStyle, mutedStyle


class MultiRegionCouplingPage(ContentPage):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        title = QLabel(self.tr('Multi-Region Coupling'), self)
        title.setStyleSheet('font-size: 14px; font-weight: bold;')
        layout.addWidget(title)
        note = QLabel(self.tr(
            'Volumetric coupling is emitted from each owning region. Coupled '
            'temperature wall patches remain under Boundary Conditions.'), self)
        note.setWordWrap(True)
        mutedStyle(note)
        layout.addWidget(note)

        self._ownershipTable = QTableWidget(0, 3, self)
        self._ownershipTable.setHorizontalHeaderLabels([
            self.tr('Owning Region'), self.tr('Neighbour'), self.tr('fvModels Output')])
        header = self._ownershipTable.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setStretchLastSection(True)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap)
        self._ownershipTable.setWordWrap(True)
        self._ownershipTable.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self._ownershipTable.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._expandButton = QPushButton(self.tr('Expand'), self)
        self._expandButton.setObjectName('ownershipExpandButton')
        self._expandButton.setToolTip(self.tr('Show the ownership table in a larger window'))
        self._expandButton.clicked.connect(self._expandOwnership)
        layout.addWidget(self._expandButton, 0, Qt.AlignmentFlag.AlignRight)
        layout.addWidget(self._ownershipTable)

        specs = editor_specs()
        self._interRegionHeatEditor = FvModelEditor(
            self.tr('Inter-Region Heat Transfer'),
            'inter_region_heat_transfer', 'interRegionHeatTransfer',
            specs['inter_region_heat'], self)
        self._interRegionHeatEditor.bind(
            self, enable_attr='_irhtEnable', fields={
                'nbrRegion': '_irhtNbr', 'master': '_irhtMaster',
                'interpolationMethod': '_irhtInterp', 'semiImplicit': '_irhtSemi',
                'Av': '_irhtAv', 'AoV': '_irhtAoV',
                'heatTransferCoefficientModel': '_irhtHtcModel', 'htc': '_irhtHtc',
                'htcFunc': '_irhtHtcFunc', 'htcU': '_irhtHtcU', 'htcUNbr': '_irhtHtcUNbr',
                'htcA': '_irhtHtcA', 'htcB': '_irhtHtcB', 'htcC': '_irhtHtcC',
                'htcL': '_irhtHtcL', 'htcPr': '_irhtHtcPr',
                'fieldNames': '_irhtFieldNames'})
        layout.addWidget(self._interRegionHeatEditor)

        self._interRegionPorosityEditor = FvModelEditor(
            self.tr('Inter-Region Porosity Force'),
            'inter_region_porosity_force', 'interRegionPorosityForce',
            specs['inter_region_porosity'], self)
        self._interRegionPorosityEditor.bind(
            self, enable_attr='_irpfEnable', fields={
                'nbrRegion': '_irpfNbr', 'interpolationMethod': '_irpfInterp',
                'd': '_irpfD', 'f': '_irpfF', 'origin': '_irpfOrigin',
                'e1': '_irpfE1', 'e2': '_irpfE2',
                'fieldNames': '_irpfFieldNames', 'coordinateSystemName': '_irpfCoordinateSystem'})
        layout.addWidget(self._interRegionPorosityEditor)

        # v13 fvModels without a dedicated dialog (SMC-004..025): shown in
        # single-region cases too.
        self._additionalModelsEditor = AdditionalFvModelsEditor(self)
        layout.addWidget(self._additionalModelsEditor)

        # Mesh Interfaces: createBaffles cuts internal faces into a patch pair.
        # It sits with the inter-region editors because it is the other way one
        # part of the mesh is made to interface with another.
        self._baffleRegionShown = None   # region currently loaded in the editor
        self._regionSelector = QComboBox(self)
        self._regionSelector.setObjectName('baffleRegionSelector')
        self._baffleEditor = BaffleEditor(self)
        selectorRow = QWidget(self)
        selectorLayout = QHBoxLayout(selectorRow)
        selectorLayout.setContentsMargins(0, 0, 0, 0)
        selectorLayout.addWidget(QLabel(self.tr('Region'), selectorRow))
        selectorLayout.addWidget(self._regionSelector)
        selectorLayout.addStretch()
        self._baffleEditor.layout().insertWidget(1, selectorRow)
        layout.addWidget(self._baffleEditor)

        # Inter-region coupling is meaningless with a single region; the baffle
        # editor below still applies, so hide only the parts that don't.
        singleRegion = len(list(coredb.CoreDB().getRegions())) <= 1
        self._singleRegion = singleRegion
        for w in (self._ownershipTable, self._expandButton, self._interRegionHeatEditor,
                  self._interRegionPorosityEditor):
            w.setVisible(not singleRegion)
        if singleRegion:
            note.setText(self.tr(
                'Single-region case: only mesh interfaces apply. Baffles split '
                'internal faces into a facing pair of patches before the solver runs.'))

        layout.addStretch()
        self._fitToPanel()
        self._loadOwnership()
        self._loadBaffleRegions()
        self._regionSelector.currentIndexChanged.connect(self._onBaffleRegionChanged)
        self._baffleEditor.createNowRequested.connect(self._onCreateBafflesNow)   # FA-RB2-8

    def _fitToPanel(self):
        """Make the page fit the fixed 420 px settings panel (PKG-01): fields shrink,
        long form rows wrap the label above the field, nothing needs a sideways scroll."""
        for form in self.findChildren(QFormLayout):
            form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
            form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        for combo in self.findChildren(QComboBox):
            if combo.objectName().startswith('qt_'):
                continue
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(12)
            if combo.view() is not None and combo.count():
                combo.view().setMinimumWidth(combo.view().sizeHintForColumn(0) + 24)
            if combo.toolTip() == '':
                combo.setToolTip(combo.currentText())
        for edit in self.findChildren(QLineEdit):
            if not edit.objectName().startswith('qt_'):
                edit.setMinimumWidth(48)
        for box in self.findChildren(QCheckBox):
            box.setMinimumWidth(0)

    def _expandOwnership(self):
        """Pop the (wide) ownership table out so it can be read without cut cells."""
        src = self._ownershipTable
        dialog = QDialog(self)
        dialog.setWindowTitle(self.tr('Region ownership'))
        box = QVBoxLayout(dialog)
        table = QTableWidget(src.rowCount(), src.columnCount(), dialog)
        table.setHorizontalHeaderLabels([src.horizontalHeaderItem(c).text() for c in range(src.columnCount())])
        for r in range(src.rowCount()):
            for c in range(src.columnCount()):
                item = src.item(r, c)
                table.setItem(r, c, QTableWidgetItem(item.text() if item else ''))
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        table.horizontalHeader().setStretchLastSection(True)
        box.addWidget(table)
        dialog.resize(640, 320)
        dialog.exec()

    def _loadOwnership(self):
        """S5c: mesh_interfaces.coupling.ownership, per region; FF-0413: "neighbour (group)", where stored."""
        from foamflow.commands.session import Session
        rows = Session().call('mesh_interfaces.coupling.ownership', {})['rows']
        self._ownershipTable.setRowCount(len(rows))
        for row, r in enumerate(rows):
            nbrs = ', '.join(f"{e['neighbour']} ({e['group']})" for e in r.get('entries', ())) or '—'
            tip = self.tr('Written to {0}; the inter-region groups are stored once for the case ({1})').format(r['fvmodels_file'], r.get('stored', ''))
            for col, text in enumerate((r['region'] or self.tr('default region'), nbrs, r['fvmodels_file'])):
                item = QTableWidgetItem(text)
                item.setToolTip(tip if col == 2 else text)
                self._ownershipTable.setItem(row, col, item)

    def _loadBaffleRegions(self):
        self._regionSelector.blockSignals(True)
        self._regionSelector.clear()
        for region in coredb.CoreDB().getRegions():
            self._regionSelector.addItem(region or self.tr('default region'), region)
        self._regionSelector.blockSignals(False)
        self._loadBaffleWorkflow()

    def _loadBaffleWorkflow(self):
        rname = self._regionSelector.currentData()
        if rname is None:
            return
        self._baffleEditor.setWorkflow(RegionDB.getBaffleWorkflow(rname))
        self._baffleRegionShown = rname

    def _onBaffleRegionChanged(self):
        # Keep the region the user just left, then show the new one.
        if not self._saveBaffleWorkflow(self._baffleRegionShown):   # FF-0838: refused, stay with the edits
            self._regionSelector.blockSignals(True)
            self._regionSelector.setCurrentIndex(self._regionSelector.findData(self._baffleRegionShown))
            self._regionSelector.blockSignals(False)
            return
        self._loadBaffleWorkflow()

    def _saveBaffleWorkflow(self, rname) -> bool:
        """False when the save was refused (the box said why); FF-0838: callers then stop."""
        if rname is None:
            return True
        from foamflow.commands.errors import CommandError
        try:
            self._setBaffles(rname)
        except CommandError as e:    # T3-07: refused and rolled back; say why
            text = _refusal(e)
            if text is None:
                raise
            QMessageBox.critical(self, self.tr('Input Error'), text)
            return False
        return True

    def _setBaffles(self, rname):
        """mesh_interfaces.baffles.set with the workflow shown."""
        from foamflow.commands.session import Session
        Session().call('mesh_interfaces.baffles.set', {'region': rname, 'workflow': self._baffleEditor.values()})

    def _couplingParams(self):
        """The page's values as the plain dict of mesh_interfaces.coupling.save."""
        from foamflow.view.setup.models.fvmodel_editor import editor_values
        rname = self._regionSelector.currentData()
        groups = {} if self._singleRegion else {
            'inter_region_heat': editor_values(self._interRegionHeatEditor),
            'inter_region_porosity': editor_values(self._interRegionPorosityEditor)}
        baffles = {} if rname is None else {'region': rname, 'workflow': self._baffleEditor.values()}
        return dict(groups, additional=self._additionalModelsEditor.edit.toPlainText(), **baffles)

    @qasync.asyncSlot()
    async def save(self):
        from foamflow.commands.errors import CommandError
        from foamflow.commands.session import Session
        try:
            # S5c: one command, one transaction: the inter-region groups, the Additional v13
            # fvModels text and the baffles of the region shown, in that order.
            Session().call('mesh_interfaces.coupling.save', self._couplingParams())
        except CommandError as e:    # T3-07: refused and rolled back; say why, stay on the page
            text = _refusal(e)
            if text is None:
                raise
            await AsyncMessageBox().critical(self, self.tr('Input Error'), text)
            return False
        self._loadOwnership()
        return True

    # ------------------------------------------------ FA-RB2-8: createBaffles as a Mesh Interfaces action
    _baffleRunner = None   # injectable runner(argv, cwd, onOutput); None = the Solver Environment

    @qasync.asyncSlot()
    async def _onCreateBafflesNow(self):
        await self.createBafflesNow()

    async def createBafflesNowLocal(self, runner=None):
        """Save the shown region's baffles, write createBafflesDict, back the polyMesh up, run createBaffles and
        register the new patches in CoreDB (``foamflow.services.create_baffles``). Returns the result."""
        from foamflow.commands.errors import PreconditionFailed
        from foamflow.commands.mesh_interfaces import ops as mesh_interfaces
        from foamflow.view.main_window.menu.mesh.mesh_repair_dialog import _console
        rname = self._regionSelector.currentData()
        if rname is None or not self._saveBaffleWorkflow(rname):   # FF-0838: a refused save runs nothing
            return None
        self._baffleEditor.baffleCreateNowButton.setEnabled(False)
        try:
            res = await mesh_interfaces.create_now(rname, runner or self._baffleRunner, _console)
        except PreconditionFailed as e:      # a baffle the dialog would refuse: its first sentence
            self._baffleEditor.setCreateStatus(e.message)
            return None
        finally:
            self._baffleEditor.baffleCreateNowButton.setEnabled(self._baffleEditor.baffleWorkflowEnabled.isChecked())
        self._baffleEditor.setCreateStatus(res.message)
        return res


def _refusal(e):
    """The sentence the Input Error box shows for a refused save (the ValueError
    the store write raised), or None for an error the page does not handle."""
    from foamflow.commands.errors import ValidationFailed
    cause = e.cause
    if isinstance(cause, ValueError):
        return str(cause)
    if isinstance(e, ValidationFailed):
        return e.message
    return None


# R-SOL (owner's answer, 2026-11-18): Create Baffles Now calls mesh_interfaces.baffles.create
# (multi_region_coupling_routes.py binds it); the body above is kept as createBafflesNowLocal and
# runs only with no project open.
from foamflow.view.setup import multi_region_coupling_routes as _routes  # noqa: E402,F401


# ------------------------------------------------- GW.6 lane A (widget audit out_D1 pages_setup/06_multi_region_coupling,
# owner decision 2026-12-07; module tail). Baffles first (the part a single-region case uses): its Options, table,
# Add / Edit / Remove and Create Baffles Now (the primary action, on its own row) show once "Create baffles for
# this region" is ticked. Then Region Coupling (the ownership table and Expand under a title), the two
# inter-region blocks with their fields shown once Enable is ticked and sub-grouped (Exchange area and Heat
# transfer coefficient with only the chosen model's rows; Resistance and Coordinate system), and the raw
# "Additional v13 fvModels" editor last, collapsed. Controls are moved, never renamed: values() and
# editor_values() read the same controls, shown or not.
from PySide6.QtWidgets import QBoxLayout, QGroupBox  # noqa: E402

# v13 src/fvModels/interRegion/heatTransferCoefficientModels: constant reads htc; function1 htcFunc and U
# (function1.C:52); function2 also UNbr (function2.C:52-53); variable U, a, b, c, L, Pr (variable.C:54-60)
_IRHT_HTC_ROWS = {
    '': (),
    'constant': ('htc',),
    'function1': ('htcFunc', 'htcU'),
    'function2': ('htcFunc', 'htcU', 'htcUNbr'),
    'variable': ('htcU', 'htcA', 'htcB', 'htcC', 'htcL', 'htcPr'),
}
_IRHT_HTC_KEYS = ('htc', 'htcFunc', 'htcU', 'htcUNbr', 'htcA', 'htcB', 'htcC', 'htcL', 'htcPr')


def _subgroup(editor, title, object_name, keys):
    from foamflow.view.setup.gw6_regroup import take_row, add_row, group
    box, form = group(editor.form_host, title, object_name)
    for key in keys:
        add_row(form, take_row(editor.form, editor.controls[key]))
    return box, form


def _showFieldsWhenEnabled(editor):
    def sync(*_):
        editor.form_host.setVisible(editor.enable.isChecked())
    editor.enable.toggled.connect(sync)
    sync()


def _regroupInterRegionHeat(page):
    editor = page._interRegionHeatEditor
    area, _ = _subgroup(editor, page.tr('Exchange area'), 'irhtExchangeAreaGroup', ('Av', 'AoV'))
    htc, htc_form = _subgroup(editor, page.tr('Heat transfer coefficient'), 'irhtHtcGroup',
                              ('heatTransferCoefficientModel',) + _IRHT_HTC_KEYS)
    from foamflow.view.setup.gw6_regroup import take_row
    names = take_row(editor.form, editor.controls['fieldNames'])
    editor.form.addRow(area)
    editor.form.addRow(htc)
    if names:
        editor.form.addRow(*names)
    model = editor.controls['heatTransferCoefficientModel']

    def rows(*_):
        shown = _IRHT_HTC_ROWS.get(model.currentData() or '', _IRHT_HTC_KEYS)
        for key in _IRHT_HTC_KEYS:
            htc_form.setRowVisible(editor.controls[key], key in shown)
    model.currentIndexChanged.connect(rows)
    page._irhtHtcRows = rows
    rows()
    _showFieldsWhenEnabled(editor)


def _regroupInterRegionPorosity(page):
    editor = page._interRegionPorosityEditor
    resistance, _ = _subgroup(editor, page.tr('Resistance'), 'irpfResistanceGroup', ('d', 'f'))
    frame, _ = _subgroup(editor, page.tr('Coordinate system'), 'irpfCoordinateSystemGroup',
                         ('origin', 'e1', 'e2', 'coordinateSystemName', 'fieldNames'))
    editor.form.addRow(resistance)
    editor.form.addRow(frame)
    _showFieldsWhenEnabled(editor)


def _regroupBaffles(page):
    editor = page._baffleEditor
    lay = editor.layout()
    options_row = editor.baffleInternalFacesOnly.parentWidget()
    index = lay.indexOf(options_row)
    lay.removeWidget(options_row)
    options = QGroupBox(page.tr('Options'), editor)
    options.setObjectName('baffleOptionsGroup')
    QVBoxLayout(options).addWidget(options_row)
    options_row.layout().setDirection(QBoxLayout.Direction.TopToBottom)
    lay.insertWidget(index, options)

    button_row = editor.baffleAddButton.parentWidget()
    button_row.layout().removeWidget(editor.baffleCreateNowButton)
    create_row = QWidget(editor)
    create_row.setObjectName('baffleCreateNowRow')
    create_layout = QHBoxLayout(create_row)
    create_layout.setContentsMargins(0, 6, 0, 0)
    create_layout.addStretch(1)
    create_layout.addWidget(editor.baffleCreateNowButton)
    editor.baffleCreateNowButton.setDefault(True)      # the primary action of the block
    lay.insertWidget(lay.indexOf(button_row) + 1, create_row)

    shown = (options, editor.baffleTable, button_row, create_row)

    def sync(*_):
        on = editor.baffleWorkflowEnabled.isChecked()
        for w in shown:
            w.setVisible(on)
    editor.baffleWorkflowEnabled.toggled.connect(sync)
    page._syncBaffleRows = sync
    sync()


def _regroupMultiRegionCoupling(page):
    from foamflow.view.widgets.collapsible_group import CollapsibleGroup
    layout = page.layout()
    _regroupBaffles(page)
    _regroupInterRegionHeat(page)
    _regroupInterRegionPorosity(page)

    for w in (page._expandButton, page._ownershipTable, page._interRegionHeatEditor,
              page._interRegionPorosityEditor, page._additionalModelsEditor, page._baffleEditor):
        layout.removeWidget(w)
    coupling = QGroupBox(page.tr('Region Coupling'), page)
    coupling.setObjectName('regionCouplingGroup')
    coupling_layout = QVBoxLayout(coupling)
    coupling_layout.addWidget(page._expandButton, 0, Qt.AlignmentFlag.AlignRight)
    coupling_layout.addWidget(page._ownershipTable)
    page._expandButton.setVisible(True)
    page._ownershipTable.setVisible(True)
    coupling.setVisible(not page._singleRegion)
    page._regionCouplingGroup = coupling

    additional = CollapsibleGroup(page.tr('Additional v13 fvModels (raw dictionary)'),
                                  'additionalFvModelsSection', page)
    editor = page._additionalModelsEditor
    editor.setTitle('')
    editor.setFlat(True)
    editor.edit.setPlaceholderText(page.tr(
        'One YAML list item per fvModel, e.g.\n- kind: <v13 fvModel type>\n  <key>: <value>\n'
        'Insert template adds a filled item for the type chosen above.'))
    additional.setBodyWidget(editor)
    additional.setCollapsed(True)
    page._additionalModelsSection = additional

    # the layout ends with its stretch: title, note, then the blocks in their new order
    at = layout.count() - 1
    for w in (page._baffleEditor, coupling, page._interRegionHeatEditor, page._interRegionPorosityEditor,
              additional):
        layout.insertWidget(at, w)
        at += 1
    page._fitToPanel()


_MultiRegionCouplingPage_init_noGw6 = MultiRegionCouplingPage.__init__


def _MultiRegionCouplingPage_init_gw6(self, parent=None):
    _MultiRegionCouplingPage_init_noGw6(self, parent)
    try:
        _regroupMultiRegionCoupling(self)
    except Exception:  # noqa: BLE001 - the page keeps its old layout rather than failing to open
        import logging
        logging.getLogger(__name__).warning('GW.6 Multi-Region Coupling regroup not applied', exc_info=True)


_MultiRegionCouplingPage_init_gw6.__wrapped__ = _MultiRegionCouplingPage_init_noGw6
MultiRegionCouplingPage.__init__ = _MultiRegionCouplingPage_init_gw6
