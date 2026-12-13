#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The Region selector of the Linear Solvers dialog (GW.7 lane n1).

OpenFOAM 13 reads ``solvers`` from each region's own system/<region>/fvSolution. In a multi-region case the dialog
shows a Region selector above its groups: "All regions (case setting)" is the dialog as it was, and a region shows
the groups that region solves. A group follows the case setting until "Own settings for this region" is ticked; its
controls then start from the values shown. Unticking returns the group to the case setting.

Edits in several regions are kept until OK, which sends them with the case groups to numerics.linear_solvers.set
(``regions``); the rules are commands/numerics/region_linear_solver_rules.py. This module writes nothing itself. A
single-region case builds none of this.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLabel, QListWidget, QStackedWidget, QVBoxLayout,
                               QWidget)

from foamflow.commands.numerics import linear_solver_rules as rules, region_linear_solver_rules as region_rules
from foamflow.coredb import coredb


class RegionGroupPage(QWidget):
    """One group of one region: the own-settings box over the group's controls."""

    def __init__(self, dialog, rname, group, own, parent=None):
        super().__init__(parent)
        from . import linear_solvers_dialog as dlg
        self._dialog, self.rname, self.group = dialog, rname, group
        self.storedOwn = own
        self.ownCheck = QCheckBox(self.tr('Own settings for this region'), self)
        self.ownCheck.setObjectName(f'regionLinearSolver_{rname}_{group}_own')
        self.ownCheck.setToolTip(self.tr(
            'Ticked: this region writes these settings in its own system/<region>/fvSolution. Unticked: it follows '
            'the case setting (All regions).'))
        self.stateLabel = QLabel(self)
        self.stateLabel.setObjectName(f'regionLinearSolver_{rname}_{group}_state')
        self.stateLabel.setWordWrap(True)
        self.config = dlg.SolverConfigWidget(group, self)
        old, new = f'linearSolver_{group}_', f'regionLinearSolver_{rname}_{group}_'
        for child in self.config.findChildren(QObject):     # the case page of the same group holds the plain names
            if child.objectName().startswith(old):
                child.setObjectName(new + child.objectName()[len(old):])
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.ownCheck)
        layout.addWidget(self.stateLabel)
        layout.addWidget(self.config, 1)
        self.ownCheck.setChecked(own)
        self.showValues()
        self.ownCheck.toggled.connect(self._ownToggled)

    def showValues(self):
        """Fill the controls: the region's own values, or the case values it follows."""
        from . import linear_solvers_dialog as dlg
        db, own = coredb.CoreDB(), self.ownCheck.isChecked()
        with region_rules.scope(self.rname):
            shown = region_rules.view(db, self.rname, follow=() if own else (self.group,))
            self.config.load(shown, dlg.writer_linear_solver_defaults())
            dlg._restrict_alpha_offer(self.config, shown, self._pageAlphaState())
        if not own:
            self.config._dirty = False
        self._showOwn()

    def _pageAlphaState(self):
        """The page's unsaved MULES / phase-pressure state, when the page shows this region's numerics."""
        from . import linear_solvers_dialog as dlg
        from foamflow.commands.numerics.conditions_rules import mp_region
        return dlg._page_alpha_state(self._dialog.parent()) if mp_region() == self.rname else None

    def _showOwn(self):
        own = self.ownCheck.isChecked()
        self.config.setEnabled(own)
        self.stateLabel.setText(
            self.tr('These settings are written for region "{0}" only.').format(self.rname) if own else
            self.tr('Follows the case setting: the values below are the saved ones of All regions.'))

    def _ownToggled(self, own):
        if own:                                 # start from what is shown; OK then writes the group whole
            self.config._dirty = True
            self._showOwn()
        else:
            self.showValues()
        self._dialog.regionSolvers.refreshListTexts()

    def change(self):
        """('own', values) to write, ('follow', None) to return to the case, or None when nothing changed."""
        if self.ownCheck.isChecked():
            return ('own', self.config.values()) if self.config.isDirty() or not self.storedOwn else None
        return ('follow', None) if self.storedOwn else None

    def refusal(self):
        """The text of a stored pair OpenFOAM 13 does not run, for a group left as it is, or None."""
        if not (self.storedOwn and self.ownCheck.isChecked()) or self.config.isDirty():
            return None
        kinds = getattr(self.config, '_case_kinds', None)
        got = rules.ok_pair_refusal({self.group: (self.config.values(), kinds, False)}, {self.group: True})
        return self.tr('Region "{0}": ').format(self.rname) + got[2] if got else None


class RegionPanel(QWidget):
    """The groups one region solves."""

    def __init__(self, dialog, row, labels, parent=None):
        super().__init__(parent)
        rname = self.rname = row['region']
        self.pages, self._labels = {}, labels
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.groupList = QListWidget(self)
        self.groupList.setObjectName(f'regionGroupList_{rname}')
        self.groupList.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.stack = QStackedWidget(self)
        for group in row['offered']:
            page = RegionGroupPage(dialog, rname, group, group in row['own'], self)
            self.pages[group] = page
            self.stack.addWidget(page)
            self.groupList.addItem(labels[group])
        if self.pages:
            layout.addWidget(self.groupList)
            layout.addWidget(self.stack, 1)
            self.groupList.currentRowChanged.connect(self.stack.setCurrentIndex)
            self.groupList.setCurrentRow(0)
            self.refreshTexts()
        else:
            self.groupList.hide()
            self.stack.hide()
            note = QLabel(row['note'] or self.tr('This region solves none of the linear solver groups.'), self)
            note.setObjectName(f'regionLinearSolverNote_{rname}')
            note.setWordWrap(True)
            note.setAlignment(Qt.AlignmentFlag.AlignTop)
            layout.addWidget(note, 1)

    def refreshTexts(self):
        for i, (group, page) in enumerate(self.pages.items()):
            text = self._labels[group]
            self.groupList.item(i).setText(self.tr('{0} - own').format(text) if page.ownCheck.isChecked() else text)
        # as wide as the longest name with its mark, so ticking never clips it
        metrics = self.groupList.fontMetrics()
        self.groupList.setFixedWidth(max(180, 40 + max(
            metrics.horizontalAdvance(self.tr('{0} - own').format(self._labels[g])) for g in self.pages)))


class RegionSolvers(QObject):
    """The dialog's Region selector and its panels (made when a region is first chosen)."""

    def __init__(self, dialog, rows):
        super().__init__(dialog)
        self._dialog, self._rows = dialog, {r['region']: r for r in rows}
        self.panels = {}
        bar = QWidget(dialog)
        line = QHBoxLayout(bar)
        line.setContentsMargins(0, 0, 0, 0)
        self.regionCombo = QComboBox(bar)
        self.regionCombo.setObjectName('linearSolversRegion')
        self.regionCombo.setToolTip(dialog.tr(
            'All regions: the solvers every region uses. A region: its own solvers, for the groups it states itself.'))
        self.regionCombo.addItem(dialog.tr('All regions (case setting)'), '')
        for r in rows:
            self.regionCombo.addItem(r['label'], r['region'])
        line.addWidget(QLabel(dialog.tr('Region'), bar))
        line.addWidget(self.regionCombo, 1)
        line.addStretch(1)
        self.stack = QStackedWidget(dialog)
        self.stack.hide()
        dialog.main_layout.insertWidget(0, bar)
        dialog.main_layout.insertWidget(2, self.stack, 1)
        self.regionCombo.currentIndexChanged.connect(lambda _i: self._show(self.regionCombo.currentData()))

    def panel(self, rname) -> RegionPanel:
        if rname not in self.panels:
            panel = RegionPanel(self._dialog, self._rows[rname], dict(self._dialog.groups), self.stack)
            self.panels[rname] = panel
            self.stack.addWidget(panel)
        return self.panels[rname]

    def _show(self, rname):
        self._dialog.groupList.setVisible(not rname)
        self._dialog.configStack.setVisible(not rname)
        self.stack.setVisible(bool(rname))
        if rname:
            self.stack.setCurrentWidget(self.panel(rname))

    def refreshListTexts(self):
        for panel in self.panels.values():
            if panel.pages:
                panel.refreshTexts()

    def focus(self, rname, group=None):
        self.regionCombo.setCurrentIndex(self.regionCombo.findData(rname))
        pages = self.panel(rname).pages
        if group in pages:
            self.panel(rname).groupList.setCurrentRow(list(pages).index(group))

    def refusal(self):
        """A stored refused pair of a region shown and left as it is: (region, group, text), or None."""
        for rname, panel in self.panels.items():
            for group, page in panel.pages.items():
                text = page.refusal()
                if text:
                    return rname, group, text
        return None

    def changes(self) -> list:
        """The ``regions`` rows of numerics.linear_solvers.set; [] when no region changed."""
        out = []
        for rname, panel in self.panels.items():
            groups, follow = {}, []
            for group, page in panel.pages.items():
                kind, values = page.change() or (None, None)
                if kind == 'own':                # a key OK does not store is sent only empty, as for the case
                    keep = rules.written(group, values)
                    groups[group] = {k: v for k, v in values.items() if k in keep or v in ('', [])}
                elif kind == 'follow':
                    follow.append(group)
            if groups or follow:
                out.append({'region': rname, 'groups': groups, 'follow_case': follow})
        return out


def install(dialog):
    """Add the selector to a dialog opened in a multi-region case; None in a single-region one."""
    if not coredb.loaded():
        return None
    rows = region_rules.describe_regions(coredb.CoreDB())
    return RegionSolvers(dialog, rows) if rows else None


__all__ = ['RegionGroupPage', 'RegionPanel', 'RegionSolvers', 'install']
