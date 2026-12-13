#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Phase 4 (gfxb) rows of the inline graphics editor.

``install(GraphicEditor)`` wraps tab builders the way the region row does
(P3 G-17): the base builder runs first, then these rows are added.  Each row
writes the model key its backend reads, through the editor's ``_apply`` list
(after the panels' own save paths), so the save path is the editor's own.

* GFX-09  Glyphs tab: "Orient by" (vector.orientField) and "Scale by" = A field
          + "Scale field" (vector.scaleBy 'field', vector.scaleField).
* GFX-03  Data tab (contour): "Find field" above the grouped Field list (the
          GraphicDialog's own search box, re-housed).
* GFX-44  Cloud tab (dpm): "Injectors" (particles.injectors, the panel's box).
* GFX-12  Integration tab (pathlines): "Time" steady / pathlines / streaklines,
          "Release time", "Time steps" (stream.unsteady*).
* GFX-39  Footer: "Copy Settings To…" (base.graphic.copy_settings).
"""
from __future__ import annotations

from foamflow.base.constants import FieldType
from foamflow.base.graphic import props_xml as P
from foamflow.base.render import glyph_arrays as GA
from foamflow.view.widgets.layout_items import childLayouts

from .graphic_editor_forms import EditorForm, combo


def _keep(store: dict, key: str, value: str, default: str) -> None:
    if key in store or value != default:
        store[key] = value


def fieldOptions(data, vector: bool) -> list:
    """[(solver field name, display text)] of the dialog's fields, vectors or
    scalars only."""
    if data is None:
        return []
    from foamflow.openfoam.solver_field import getSolverFieldName
    out = []
    for field in getattr(data, '_fields', []):
        if (getattr(field, 'type', None) == FieldType.VECTOR) != vector:
            continue
        try:
            out.append((getSolverFieldName(field), field.text))
        except Exception:   # noqa: BLE001 - a field without a solver name is not drawable
            continue
    return out


def _withCurrent(options: list, current: str) -> list:
    if current and current not in [d for d, _ in options]:
        options = options + [(current, current)]
    return options


# --------------------------------------------------------------------------- #
# GFX-09: glyph orientation / scale arrays
# --------------------------------------------------------------------------- #
def glyphArrayRows(self, f: EditorForm) -> None:
    vp, item = self._panels.get('vectors'), self._item
    if vp is None or item is None:
        return
    props = item.properties
    data = self._panels.get('graphic')
    gu = self._ui('graphic')
    vectors = fieldOptions(data, vector=True)
    scalars = fieldOptions(data, vector=False)

    orientNow = str(props.get(GA.ORIENT_KEY, '') or '')
    orient = combo('glyphOrient', _withCurrent(
        [('', 'The vector field'), (GA.NO_ORIENTATION, 'Nothing (unoriented glyphs)')]
        + [(n, t) for n, t in vectors], orientNow), orientNow, self)
    orient.setToolTip(self.tr('The vector array that points each glyph; Nothing draws '
                              'every glyph the same way up (for a scalar field).'))
    f.row('Orient by', orient)

    scaleBy = f.field('Scale by')
    if scaleBy is not None and scaleBy.findData('field') < 0:
        scaleBy.addItem(self.tr('A field (scalar, or a vector magnitude)'), 'field')
        if P.getStr(props, GA.SCALE_BY_KEY, 'mag') == 'field':
            scaleBy.setCurrentIndex(scaleBy.findData('field'))
    scaleNow = str(props.get(GA.SCALE_FIELD_KEY, '') or '')
    options = _withCurrent([(n, t) for n, t in scalars]
                           + [(n, self.tr('|{}|').format(t)) for n, t in vectors], scaleNow)
    scaleField = combo('glyphScaleField', options, scaleNow or None, self)
    notFixed = (lambda: not gu.vectorFixedLength.isChecked()) if gu is not None else (lambda: True)
    byField = (lambda: scaleBy is not None and scaleBy.currentData() == 'field')
    f.row('Scale field', scaleField, when=lambda: notFixed() and byField())

    def check(problems):
        if byField() and notFixed() and not scaleField.currentData():
            problems.append(self.tr('Scale field: choose the field that scales the glyphs'))
    self._checks.append(check)

    def write():
        _keep(props, GA.ORIENT_KEY, orient.currentData() or '', '')
        if byField():
            props[GA.SCALE_FIELD_KEY] = scaleField.currentData() or ''
    self._apply.append(write)


# --------------------------------------------------------------------------- #
# GFX-03: the field search box on the contour Data tab
# --------------------------------------------------------------------------- #
def fieldSearchRow(self, f: EditorForm) -> None:
    data, gu = self._panels.get('graphic'), self._ui('graphic')
    search = getattr(data, '_fieldSearch', None)
    if search is None or gu is None:
        return
    f.rowBefore(gu.field, 'Find field', search)


# --------------------------------------------------------------------------- #
# GFX-44: show the cloud's injectors (Cloud tab)
# --------------------------------------------------------------------------- #
def injectorRow(self, f: EditorForm) -> None:
    pa = self._panels.get('particles')
    box = getattr(pa, '_showInjectors', None)
    if box is None:
        return
    box.setText(self.tr('Release points, cone directions, injection patches'))
    f.row('Injectors', box)


# --------------------------------------------------------------------------- #
# GFX-12: time-dependent pathlines / streaklines (Integration tab)
# --------------------------------------------------------------------------- #
def unsteadyRows(self, f: EditorForm) -> None:
    item = self._item
    if item is None:
        return
    from PySide6.QtWidgets import QLineEdit, QSpinBox
    from foamflow.base.render import unsteady_pathlines as UP
    props = item.properties
    cfg = UP.settings(props)
    mode = combo('unsteadyMode', (('steady', 'Steady (the current time only)'),
                                  ('pathlines', 'Pathlines through the written times'),
                                  ('streaklines', 'Streaklines through the written times')),
                 cfg.mode, self)
    mode.setToolTip(self.tr('Steady traces the velocity of the graphic time. Pathlines move '
                            'one particle per seed from the release time to the graphic time '
                            'through every written velocity field; streaklines release one '
                            'per time step (dye from the seed).'))
    f.row('Time', mode)
    unsteady = (lambda: mode.currentData() != 'steady')
    steady = (lambda: mode.currentData() == 'steady')
    for name in ('Step size', 'Max steps', 'Max length', 'Direction', 'Terminal speed',
                 'Method', 'Tolerance'):             # the unsteady tracer ignores these rows
        field = f.field(name)
        if field is None:
            continue
        held = [i for i, (w, _c) in enumerate(f._conditional) if w is field]
        for i in held:
            f._conditional[i] = (field, lambda old=f._conditional[i][1]: steady() and old())
        if not held:
            f._conditional.append((field, steady))
    release = QLineEdit(str(props.get(UP.RELEASE_KEY, '') or ''), self)
    release.setObjectName('results.graphicEditor.unsteadyRelease')
    release.setPlaceholderText(self.tr('first written time'))
    f.row('Release time', release, when=unsteady)
    steps = QSpinBox(self, minimum=1, maximum=UP.MAX_STEPS)
    steps.setObjectName('results.graphicEditor.unsteadySteps')
    steps.setValue(cfg.steps)
    steps.setToolTip(self.tr('Time steps from the release time to the graphic time'))
    f.row('Time steps', steps, when=unsteady)

    def values():
        return {UP.MODE_KEY: mode.currentData() or 'steady',
                UP.RELEASE_KEY: release.text().strip(),
                UP.STEPS_KEY: str(steps.value())}

    def check(problems):
        problems.extend(self.tr(p) for p in UP.problems(values()))
    self._checks.append(check)

    def write():
        v = values()
        _keep(props, UP.MODE_KEY, v[UP.MODE_KEY], 'steady')
        _keep(props, UP.RELEASE_KEY, v[UP.RELEASE_KEY], '')
        _keep(props, UP.STEPS_KEY, v[UP.STEPS_KEY], str(UP.DEFAULT_STEPS))
    self._apply.append(write)


def _after(build, *extras):
    def tab(self, f: EditorForm):
        build(self, f)
        for extra in extras:
            extra(self, f)
    tab.__name__ = build.__name__
    return tab


def install(cls) -> None:
    cls._tabGlyphs = _after(cls._tabGlyphs, glyphArrayRows)
    cls._tabContourData = _after(cls._tabContourData, fieldSearchRow)
    cls._tabCloud = _after(cls._tabCloud, injectorRow)
    cls._tabIntegration = _after(cls._tabIntegration, unsteadyRows)
    _installCopy(cls)


# --------------------------------------------------------------------------- #
# GFX-39: copy this graphic's settings to existing graphics
# --------------------------------------------------------------------------- #
def otherGraphics(graphic) -> list:
    """The graphics of the open case this one's settings can be copied to."""
    from foamflow.base.graphic import copy_settings as CS
    try:
        from foamflow.base.graphic.graphics_db import GraphicsDB
        graphics = list(GraphicsDB().getVisualReports().values())
    except Exception:   # noqa: BLE001 - no case open
        graphics = []
    return CS.candidates(graphic, graphics)


def copySettingsDialog(parent, source, targets):
    """A checkable list of the same-kind graphics; ``dlg.chosen()`` after it closes."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QLabel, QListWidget,
                                   QListWidgetItem, QVBoxLayout)
    dlg = QDialog(parent)
    dlg.setObjectName('results.graphicEditor.copySettingsDialog')
    dlg.setWindowTitle(dlg.tr('Copy Settings To'))
    lay = QVBoxLayout(dlg)
    lay.addWidget(QLabel(dlg.tr('Copy the saved settings of "{}" to:').format(source.name), dlg))
    lst = QListWidget(dlg)
    lst.setObjectName('results.graphicEditor.copySettingsTargets')
    for g in targets:
        it = QListWidgetItem(g.name, lst)
        it.setData(Qt.ItemDataRole.UserRole, g)
        it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        it.setCheckState(Qt.CheckState.Unchecked)
    lay.addWidget(lst)
    box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                           | QDialogButtonBox.StandardButton.Cancel, dlg)
    box.accepted.connect(dlg.accept)
    box.rejected.connect(dlg.reject)
    lay.addWidget(box)

    def chosen():
        return [lst.item(i).data(Qt.ItemDataRole.UserRole) for i in range(lst.count())
                if lst.item(i).checkState() == Qt.CheckState.Checked]
    dlg.chosen = chosen
    dlg.targetList = lst
    return dlg


async def copySettingsTo(self, targets) -> dict:
    """Copy the editor's graphic (as saved) onto ``targets``; reports it."""
    # S6A S6-3: copy_settings.copyTo through results.graphic_edit.copy_settings
    if self._graphic is None or not targets:
        return {}
    done = await _gfx.copy_settings(self._graphic, targets)
    self._message.setText(self.tr('Settings copied to {}.').format(
        ', '.join(t.name for t in targets)))
    return done


def openCopySettings(self):
    """The footer button: choose targets, then copy (non-modal-safe: the copy
    runs when the dialog is accepted)."""
    if self._graphic is None:
        return None
    targets = otherGraphics(self._graphic)
    if not targets:
        self._message.setText(self.tr('There is no other graphic of this kind to copy to.'))
        return None
    dlg = copySettingsDialog(self, self._graphic, targets)
    from foamflow.core_utils.tasks import spawn    # FA-A57-9: held until done, a failure is reported
    dlg.accepted.connect(lambda: spawn(copySettingsTo(self, dlg.chosen()), owner=self,
                                       name='copy settings'))
    self._copyDialog = dlg
    dlg.open()
    return dlg


def _footerLayout(self):
    def find(layout):
        if layout is None:
            return None
        if layout.indexOf(self._advancedButton) >= 0:
            return layout
        for sub in childLayouts(layout):
            hit = find(sub)
            if hit is not None:
                return hit
        return None
    return find(self.layout())


def _initWithCopyButton(init):
    def __init__(self, *args, **kwargs):
        init(self, *args, **kwargs)
        from PySide6.QtWidgets import QPushButton
        button = QPushButton(self.tr('Copy Settings To…'), self)
        button.setObjectName('results.graphicEditor.copySettings')
        button.setToolTip(self.tr('Copy this graphic\'s saved settings (colour map, range, '
                                  'display options) to other graphics of the same kind.'))
        button.clicked.connect(lambda: self.openCopySettings())
        foot = _footerLayout(self)
        if foot is not None:
            foot.insertWidget(foot.indexOf(self._advancedButton) + 1, button)
        self._copySettingsButton = button
    __init__.__name__ = '__init__'
    return __init__


def _installCopy(cls) -> None:
    cls.__init__ = _initWithCopyButton(cls.__init__)
    cls.openCopySettings = openCopySettings
    cls.copySettingsTo = copySettingsTo


# S6A (S6-3): Copy settings goes through the command layer
# (results.graphic_edit.copy_settings).
from foamflow.commands.results_graphics import client as _gfx  # noqa: E402
