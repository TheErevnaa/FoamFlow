# -*- coding: utf-8 -*-
"""Presentation layer of the Moving-Body Remeshing panel (planning package B, user request 2026-11-02).

Nothing here is a setting. ``decorate`` runs once after ``RemeshPanel`` has built its controls and adds, by object
name, what a new user needs next to each control:

* a unit suffix and a tooltip with what it does, when to change it, its range, its default and the default's source;
* an inline hint for the thresholds that have an OpenFOAM limit (``checkMesh flags > 70 deg``) and a warning label
  that shows only while the value is outside the recommended range;
* a "Reset to recommended" button per group (enabled only while the group differs from the recommended values);
* a summary of the essentials and a count of the settings that differ from the recommended values;
* the reason a control is disabled, appended to its tooltip (``refresh_tooltips``).

The recommended values are the defaults of ``RemeshSettings`` read back through the panel's own ``load`` (a probe
panel, once), so the panel and the settings model cannot drift. Colours come from the theming tokens
(``foamflow.view.theming.status_colors``) and are re-applied when the theme changes.
"""
from __future__ import annotations

from PySide6.QtGui import QValidator
from PySide6.QtWidgets import (
    QAbstractSpinBox, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox, QLabel, QLineEdit, QPushButton,
    QWidget,
)

from foamflow.services.dynamic_mesh.remesh.acceptance import SOURCES as ACCEPT_SOURCES

class SciSpinBox(QDoubleSpinBox):
    """A spin box that shows a value below 0.01 in scientific notation (1e-3) and 0 as plain 0; same range and value."""

    @staticmethod
    def sci(value: float) -> str:
        mant, exp = f'{value:.3e}'.split('e')
        mant = mant.rstrip('0').rstrip('.')
        return f'{mant}e{int(exp)}'

    def textFromValue(self, value):
        if value == 0.0:
            return '0'
        if abs(value) < 0.01:
            return self.sci(value)
        return super().textFromValue(value)

    def valueFromText(self, text):
        try:
            return float(text.strip())
        except ValueError:
            return super().valueFromText(text)

    def validate(self, text, pos):
        body = text
        if self.suffix() and body.endswith(self.suffix()):
            body = body[:-len(self.suffix())]
        body = body.strip()
        if body in ('', '-', '+') or body[-1:] in ('e', 'E', '-', '+', '.'):
            return (QValidator.State.Intermediate, text, pos)
        try:
            float(body)
        except ValueError:
            return (QValidator.State.Invalid, text, pos)
        return (QValidator.State.Acceptable, text, pos)


SINGULAR = {'steps': 'step', 'times': 'time', 'cells': 'cell', 'levels': 'level', 'layers': 'layer', 'rings': 'ring',
            'checkpoints': 'checkpoint', 'candidates': 'candidate', 'halvings': 'halving',
            'cell sizes': 'cell size', 'outerDistances': 'outerDistance'}


def unit_text(name, value):
    """The unit of a spin box for its current value: singular at exactly 1 ('1 level'), plural otherwise."""
    unit = UNITS.get(name, '')
    return SINGULAR.get(unit, unit) if value == 1 else unit


def sync_suffix(w):
    unit = unit_text(w.objectName(), w.value())
    suffix = ' ' + unit if unit else ''
    if w.suffix() != suffix:
        w.setSuffix(suffix)


DISABLED_MARK = '\n\n[Disabled: '

#: unit suffix of a spin box (a leading space is added here)
UNITS = {
    'remeshCheckIntervalSpin': 'steps', 'remeshMaxNonOrthSpin': 'deg', 'remeshLookAheadStepsSpin': 'steps',
    'remeshKeepTimesSpin': 'times', 'remeshMaxTotalCellsSpin': 'cells', 'remeshDiskBudgetSpin': 'GB',
    'remeshDiskFloorSpin': 'GB', 'remeshCheckpointsKeptSpin': 'checkpoints', 'remeshGapCellsSpin': 'cells',
    'remeshMaxLayerSizeJumpSpin': 'x', 'remeshBackgroundCellSizeSpin': 'm', 'remeshInterfaceLevelsSpin': 'levels',
    'remeshFeatureExtraLevelsSpin': 'levels', 'remeshWindowReleaseDistanceSpin': 'outerDistances',
    'remeshBodyLayerCountSpin': 'layers', 'remeshBodyLayerFirstSpin': 'm', 'remeshBodyLayerExpansionSpin': 'x',
    'remeshMinProtectedRingsSpin': 'rings', 'remeshMinBufferCellsFloorSpin': 'cells',
    'remeshContactGapCellsSpin': 'cell sizes', 'remeshContactDistanceSpin': 'm', 'remeshContactTimeSpin': 's',
    'remeshContactStiffnessSpin': 'N/m', 'remeshContactResolvedCellsSpin': 'cell sizes',
    'remeshURefSpin': 'm/s', 'remeshGasConstantSpin': 'J/(kg K)', 'remeshCvSpin': 'J/(kg K)',
    'remeshExtraRingsSpin': 'rings', 'remeshMinBufferCellsSpin': 'cells', 'remeshDisplacementSafetySpin': 'x',
    'remeshPredictedDisplacementSpin': 'm', 'remeshClearanceFactorSpin': 'cell sizes',
    'remeshMinBodyGapFactorSpin': 'cell sizes', 'remeshMaxNormalTurnSpin': 'deg',
    'remeshMaxCandidatesSpin': 'candidates', 'remeshMaxWindowGrowthSpin': 'x', 'remeshMaxDtHalvingsSpin': 'halvings',
    'remeshMaxExtraRingsSpin': 'rings', 'remeshSmoothSkewSpin': '',
    'remeshNonOrthTargetSpin': 'deg', 'remeshNonOrthFailSpin': 'deg', 'remeshInterfaceCoverageSpin': '%',
    'remeshVolumeToleranceSpin': '%', 'remeshMaxDriftSpin': '%', 'remeshMaxAspectRatioSpin': '',
}

#: when to change the setting (one sentence; the tooltip's first paragraph says what it does)
WHEN = {
    'remeshFormulationCombo': "Choose Local window remesh for a body that travels far enough to stretch the mesh; leave Off otherwise.",
    'remeshBackendOverrideCombo': "Use it only when the mesh generator cannot be detected.",
    'remeshRunModeCombo': "Use Preview mesh motion first on a new case: it shows whether the mesh survives the motion without paying for the flow solution.",
    'remeshArchiveOldTimesCheck': "Turn it on for long runs, where the old time directories fill the disk.",
    'remeshKeepTimesSpin': "Raise it when you want more recent results left in the case folder to look at.",
    'remeshCheckMeshEveryStepCheck': "Turn it on while you tune a difficult case; leave it off for production runs.",
    'remeshMaxTotalCellsSpin': "Set it when the machine or the licence cannot take a larger mesh than the original one by a known factor.",
    'remeshArchiveModeCombo': "Change it when the run drive is short of space: only compressing, moving to another drive or deleting frees space.",
    'remeshArchiveDirEdit': "Point it at a drive with more space than the run drive.",
    'remeshDiskBudgetSpin': "Set it on a shared or small drive so the run stops by itself before the drive is full.",
    'remeshDiskFloorSpin': "Set it when other programs use the same drive and need free space.",
    'remeshCheckpointsKeptSpin': "Raise it only to inspect earlier events; each checkpoint is a full copy of the restart state.",
    'remeshCompressCheckpointsCheck': "Turn it on when the checkpoints take too much disk.",
    'remeshKeepInteriorRefinementCheck': "Leave it on when the original mesh has refinement regions inside the window; turn it off to mesh the window at one size.",
    'remeshGapCellsSpin': "Raise it when a body passes close to a wall and the flow in the gap is under-resolved; 0 switches gap refinement off.",
    'remeshMaxLayerSizeJumpSpin': "Lower it when the cells next to the layers change size too fast; raise it to allow a coarser window.",
    'remeshBackgroundCellSizeSpin': "Leave 0 unless the automatic size is too coarse or too fine for the rebuilt window.",
    'remeshInterfaceLevelsSpin': "Raise it when the interface between the window and the retained mesh shows a poor cell-size match.",
    'remeshFeatureExtraLevelsSpin': "Lower it to 0 only when the window grows too much and you accept a rougher interface.",
    'remeshInterfaceCornersOnlyCheck': "Turn it on when the window has too many cells after refinement.",
    'remeshWindowReleaseDistanceSpin': "On by default at 3 outerDistances, so the trail of fine cells of a far-travelling body does not keep growing the mesh; set 0 to keep the trail.",
    'remeshWindowReleaseHysteresisSpin': "Raise it if cells are refined and coarsened on alternate events.",
    'remeshKeepWallLayersCheck': "Leave it on unless the wall layers themselves are bad.",
    'remeshRebuildBodyLayersCheck': "Turn it on when the body rotates or changes shape so much that its moved layers stop fitting.",
    'remeshBodyLayerCountSpin': "Leave 0 to copy the mesh; set it to change the layers of the rebuilt body.",
    'remeshBodyLayerFirstSpin': "Leave 0 to copy the mesh; set it to match a wall-function or y+ target.",
    'remeshBodyLayerExpansionSpin': "Leave 0 to copy the mesh; set it to change how fast the layers grow.",
    'remeshAdaptiveNarrowingCheck': "Turn it on when the run stops as contact before the body is as close to the wall as you want.",
    'remeshMinProtectedRingsSpin': "Raise it to keep more cells moving with the body when the zone is narrowed.",
    'remeshMinBufferCellsFloorSpin': "Lower it to let adaptive narrowing thin the buffer further; the window then has fewer cells to absorb the motion.",
    'remeshContactGapCellsSpin': "Lower it to let the body come closer to the wall before the run stops; the cells across the gap must still hold.",
    'remeshContactModelCheck': "Turn it on for a body that lands on a wall and bounces; leave it off to stop the run at contact.",
    'remeshContactRestitutionSpin': "Set it for the material of the body and the wall.",
    'remeshContactDistanceSpin': "Set it to the roughness height when you know it; 0 uses the numerical minimum gap only.",
    'remeshContactTimeSpin': "Raise it if the bounce is not smooth; it must span at least 8 steps.",
    'remeshContactStiffnessSpin': "Leave 0 (recommended); set it only when you know the contact stiffness.",
    'remeshContactLubricationCombo': "Choose the shape that fits the body when the film between body and wall is thinner than the mesh resolves.",
    'remeshContactResolvedCellsSpin': "Raise it when the flow in the gap is resolved only above a larger gap.",
    'remeshContactWallEdit': "Name the patch when the body can bounce on more than one wall.",
    'remeshMappingMethodCombo': "Leave Conservative; Nearest cell is a fallback that does not conserve.",
    'remeshURefSpin': "Set it to the inlet or characteristic speed of the case (the default is 1 m/s).",
    'remeshCompressibleTransferCombo': "Leave Automatic; change it only if the case is detected wrongly.",
    'remeshGasConstantSpin': "Set it only when it cannot be read from the case.",
    'remeshCvSpin': "Set it only when it cannot be read from the case.",
    'remeshVolumePolicyCombo': "Choose Conserve the integral for budget studies; Preserve constants when a uniform field must stay uniform.",
    'remeshTransferOrderCombo': "Use Second order when sharp features in the window smear; it costs more time and memory per event.",
    'remeshDtAfterEventCombo': "Use Reduce when the first steps after an event come out unstable.",
    'remeshFluxTransferCheck': "Turn it on for an incompressible case when the first pressure correction after an event is large.",
    'remeshKeepRateStateCheck': "Turn it on for a CrankNicolson case when the steps right after an event jump; off, the time scheme restarts from first order.",
    'remeshSharpenInterfaceCheck': "Leave it on for a VoF case; turn it off only if the sharpened alpha interface oscillates after an event.",
    'remeshExtraRingsSpin': "Raise it only if the body gets too close to the edge of its protected zone; the default normally stays.",
    'remeshMinBufferCellsSpin': "Raise it if the mesh degrades before the trigger can act.",
    'remeshDisplacementSafetySpin': "Raise it if the body moves farther than predicted between checks.",
    'remeshPredictedDisplacementSpin': "Leave 0 (automatic) unless the motion is hard to predict from its first steps.",
    'remeshClearanceFactorSpin': "Raise it to keep the zones farther from walls and other bodies.",
    'remeshMinBodyGapFactorSpin': "Raise it when the protected zones of two bodies come too close.",
    'remeshMaxNormalTurnSpin': "Raise it only when the window cut fails on a sharply curved interface.",
    'remeshLayerAspectMinSpin': "Change it only when boundary-layer cells are detected wrongly.",
    'remeshLayerGrowthTolSpin': "Change it only when boundary-layer cells are detected wrongly.",
    'remeshCheckIntervalSpin': "Lower it for a fast-moving body; raise it to save checking time on a slow one.",
    'remeshMaxNonOrthSpin': "Lower it to remesh earlier, before the mesh is near the fail line.",
    'remeshMaxSkewnessSpin': "Lower it to remesh earlier, before the mesh is near the fail line.",
    'remeshMinVolumeRatioSpin': "Raise it to remesh before cells get small; lower it to wait longer.",
    'remeshLookAheadStepsSpin': "Raise it for a fast body so a negative volume is seen before it happens.",
    'remeshQuadraticLookAheadCheck': "Leave it on; turn it off only for a body moving at constant speed in a straight line.",
    'remeshMorphPredictiveCheck': "Leave it on so the event comes before a fold; off gives fixed-length chunks.",
    'remeshMorphMaxStrainSpin': "Lower it to remesh sooner (more events, fewer folds).",
    'remeshMaxCandidatesSpin': "Raise it when events fail after the first candidate and later ones succeed.",
    'remeshMaxWindowGrowthSpin': "Raise it when events fail for lack of room; the window gets more cells.",
    'remeshMaxDtHalvingsSpin': "Raise it when a gentler event succeeds where a rough one fails.",
    'remeshMaxExtraRingsSpin': "Raise it when the mesher refuses its input geometry.",
    'remeshPostSnapSmoothingCheck': "Leave on; turn it off only to see the raw mesher output.",
    'remeshSmoothSkewSpin': "Lower it for a smoother 2D cap; 0 ignores skewness.",
    'remeshLastResortWindowCheck': "Turn it on for runs that must not stop on a single hard event.",
    'remeshNonOrthTargetSpin': "Lower it for a stricter study; events above it are marked above target.",
    'remeshNonOrthFailSpin': "Change it only for a deliberate study; checkMesh is run with this value.",
    'remeshSkewFailSpin': "Change it only for a deliberate study; checkMesh is run with this value.",
    'remeshMaxAspectRatioSpin': "Change it only if your mesh has elongated layer cells by design.",
    'remeshInterfaceCoverageSpin': "Lower it only for a mesher that cannot reproduce every stair corner.",
    'remeshConservationSpin': "Tighten it for budget studies; loosen it if good events are rejected on round-off.",
    'remeshVolumeToleranceSpin': "Loosen it only if good events are rejected for a small volume difference.",
    'remeshMaxContinuityErrorSpin': "Tighten it for a stricter restart test; 0 switches the test off.",
    'remeshMaxDriftSpin': "Set it to the cumulative volume drift, as a fraction of the domain volume, you accept over the whole run.",
    'remeshRejectOnTransferWarningCheck': "Turn it off only if you accept fallbacks in the field transfer.",
    'remeshRejectOnMissingContinuityCheck': "Turn it off only if the solver prints no continuity line for your case.",
}

# D10: the Advanced group (remesh_advanced_panel); every default is the constant the remesh pipeline always used
def _advancedWhen():
    from foamflow.base.dynamic_mesh import remesh_advanced
    from foamflow.view.setup.dynamic_mesh.remesh_advanced_panel import object_name
    return {object_name(r): "Leave it at the default, the value the remesh pipeline always used; change it only "
                            "for a case whose events fail on what this value controls." for r in remesh_advanced.ROWS}


WHEN.update(_advancedWhen())

#: where the default comes from, when it is not in the control's own tooltip
SOURCE = {
    'remeshMaxNonOrthSpin': ACCEPT_SOURCES['non_ortho_target'],
    'remeshMaxSkewnessSpin': ACCEPT_SOURCES['skew_fail'],
    'remeshMorphMaxStrainSpin': "REPORT_morph.md: matches the min volume ratio 0.2 trigger, about today's event count on the 2D ladder.",
    'remeshMorphPredictiveCheck': "REPORT_defaults.md: on the 2D quick ladder it gave 2 PASS (1 PASS + 1 ACCEPTABLE off) and no fold to non-orthogonality 180.",
    'remeshQuadraticLookAheadCheck': "REPORT_defaults.md: measured together with the morph prediction on the 2D quick ladder.",
    'remeshFeatureExtraLevelsSpin': "REPORT_windows2.md (3D coverage and window growth).",
    'remeshSmoothSkewSpin': "FoamFlow default, kept under the checkMesh skewness limit 4.",
    'remeshContactRestitutionSpin': "A generic mid-range placeholder, not a measured value: set it for your material.",
}
GENERIC_SOURCE = "FoamFlow's own default (not taken from OpenFOAM)."

#: inline hint under a threshold: OpenFOAM's own limit
HINTS = {
    'remeshMaxNonOrthSpin': "checkMesh flags faces above 70 deg; snappyHexMesh's maxNonOrtho default is 65.",
    'remeshMaxSkewnessSpin': "checkMesh flags highly skew faces above 4.",
    'remeshNonOrthTargetSpin': "snappyHexMesh's maxNonOrtho default is 65; keep it at or below the fail line.",
    'remeshNonOrthFailSpin': "checkMesh flags faces above 70 deg; above 90 it reports a hard error.",
    'remeshSkewFailSpin': "checkMesh flags highly skew faces above 4.",
    'remeshMaxAspectRatioSpin': "checkMesh's aspect-ratio threshold is 1000.",
    'remeshSmoothSkewSpin': "The mesh check limit is 4.",
    'remeshMorphMaxStrainSpin': "0.75 matches the min volume ratio 0.2 trigger; from 1 up the strain trips only after a cell has collapsed.",
    'remeshMaxContinuityErrorSpin': "Recommended 1e-5 (600 times the worst healthy restart chunk); 0 is off.",
    'remeshURefSpin': "Must be above 0 m/s; 0 cannot be entered.",
}

# (predicate(panel) -> True when the value is outside the recommended range, message)
WARNINGS = {
    'remeshMaxNonOrthSpin': [(lambda p: p._maxNonOrtho.value() > 70.0,
                              "Above 70 deg checkMesh already counts the mesh as failed, so remeshing would start only "
                              "after the mesh is bad. Recommended: 65 or less.")],
    'remeshMaxSkewnessSpin': [(lambda p: p._maxSkew.value() > 4.0,
                               "Above 4 checkMesh already counts the mesh as failed. Recommended: 4 or less.")],
    'remeshNonOrthTargetSpin': [(lambda p: p._nonOrthTarget.value() > p._nonOrthFail.value(),
                                 "The target is above the fail line, so no accepted mesh could be above target. "
                                 "Put the target at or below the fail line.")],
    'remeshNonOrthFailSpin': [(lambda p: p._nonOrthFail.value() > 70.0,
                               "Above 70 deg: this accepts faces that checkMesh calls severely non-orthogonal by "
                               "default. Recommended: 70 or less unless it is a deliberate study.")],
    'remeshSkewFailSpin': [(lambda p: p._skewFail.value() > 4.0,
                            "Above 4: this accepts faces that checkMesh calls highly skew by default. Recommended: "
                            "4 or less unless it is a deliberate study.")],
    'remeshMaxAspectRatioSpin': [(lambda p: p._maxAspect.value() > 1000.0,
                                  "Above checkMesh's aspect-ratio threshold of 1000.")],
    'remeshSmoothSkewSpin': [(lambda p: p._smoothSkew.value() > 4.0,
                              "Above the mesh check limit 4: smoothing would stop at faces the check rejects.")],
    'remeshMorphMaxStrainSpin': [(lambda p: p._morphMaxStrain.value() >= 1.0,
                                  "From 1 up the strain trips only after a cell has collapsed: the event comes after "
                                  "the fold. Recommended: below 1.")],
    'remeshMaxContinuityErrorSpin': [(lambda p: p._contErr.value() == 0.0,
                                      "The restart continuity test is off: a diverging restart would not be caught.")],
    'remeshMaxDriftSpin': [(lambda p: p._maxDrift.value() == 0.0,
                            "The cumulative drift cap is off: the volume drift of the events (as a fraction of the domain volume) adds up unchecked.")],
    'remeshInterfaceCoverageSpin': [(lambda p: p._coverageMin.value() < 99.5,
                                     "Below the recommended 99.5 %: more of the interface may be left uncovered.")],
}   # FF-0795: no U_ref warning, 0 cannot be entered (minimum U_REF_MIN, default 1 m/s)

#: groups that get a "Reset to recommended" button
RESET_GROUPS = ('remeshRunGroup', 'remeshStorageGroup', 'remeshTriggerGroup', 'remeshSizingGroup', 'remeshLayersGroup',
                'remeshContactGroup', 'remeshContactModelGroup', 'remeshRecoveryGroup', 'remeshTransferGroup',
                'remeshAcceptanceGroup', 'remeshZonesBody')

#: controls that hold user data or case data, not a recommendation: never reset, never counted as "edited"
NOT_RECOMMENDED = {'remeshFormulationCombo', 'remeshBackendOverrideCombo', 'remeshArchiveDirEdit',
                   'remeshContactWallEdit', 'remeshURefSpin', 'remeshGasConstantSpin', 'remeshCvSpin',
                   'remeshPresetCombo'}
#: owned by the preset combo, which shows Custom itself: not counted again as "other settings"
PRESET_OWNED = {'remeshCheckIntervalSpin', 'remeshCheckMeshEveryStepCheck', 'remeshWindowReleaseDistanceSpin',
                'remeshMaxContinuityErrorSpin'}
CONTACT_DEPENDENT = ('remeshContactRestitutionSpin', 'remeshContactDistanceSpin', 'remeshContactTimeSpin',
                     'remeshContactStiffnessSpin', 'remeshContactLubricationCombo', 'remeshContactWallEdit')

_DEFAULTS = None


# ── helpers ───────────────────────────────────────────────────────────────

def controls(panel):
    """Every settings control of the panel (spin, check, combo, line edit), by creation order."""
    out = []
    for w in panel.findChildren(QWidget):
        name = w.objectName()
        if (name.startswith('remesh') and isinstance(w, (QAbstractSpinBox, QCheckBox, QComboBox, QLineEdit))
                and name != 'remeshPresetCombo'):
            out.append(w)
    return out


def value_of(w):
    if isinstance(w, QCheckBox):
        return w.isChecked()
    if isinstance(w, QComboBox):
        return w.currentData()
    if isinstance(w, QLineEdit):
        return w.text()
    return w.value()


def set_value(w, value):
    if isinstance(w, QCheckBox):
        w.setChecked(bool(value))
    elif isinstance(w, QComboBox):
        w.setCurrentIndex(max(0, w.findData(value)))
    elif isinstance(w, QLineEdit):
        w.setText(value)
    else:
        w.setValue(value)


def same(a, b):
    if isinstance(a, float) or isinstance(b, float):
        try:
            return abs(float(a) - float(b)) <= 1e-9 * max(1.0, abs(float(b)))
        except (TypeError, ValueError):
            return False
    return a == b


def defaults():
    """{objectName: recommended value}: the settings model's defaults read back through the panel's own load."""
    global _DEFAULTS
    if _DEFAULTS is None:
        from foamflow.base.dynamic_mesh.dynamic_mesh import DynamicMesh
        from foamflow.view.setup.dynamic_mesh.remesh_panel import RemeshPanel
        probe = RemeshPanel(ux=False)
        probe.load(DynamicMesh())
        _DEFAULTS = {w.objectName(): value_of(w) for w in controls(probe)}
        probe.deleteLater()
    return _DEFAULTS


def _text_of_default(w, value):
    if isinstance(w, QCheckBox):
        return 'on' if value else 'off'
    if isinstance(w, QComboBox):
        return w.itemText(max(0, w.findData(value)))
    if isinstance(w, QLineEdit):
        return 'empty' + (f' ({w.placeholderText()})' if w.placeholderText() else '')
    unit = (' ' + UNITS[w.objectName()]) if UNITS.get(w.objectName()) else ''
    if value == w.minimum() and w.specialValueText():
        return f'{w.specialValueText()} (0)'
    return f'{value:g}{unit}'


def _range_text(w):
    if isinstance(w, QDoubleSpinBox):
        lo, hi = w.minimum(), w.maximum()
    elif isinstance(w, QAbstractSpinBox):
        lo, hi = w.minimum(), w.maximum()
    else:
        return ''
    unit = (' ' + UNITS[w.objectName()]) if UNITS.get(w.objectName()) else ''
    if hi >= 1e9:
        return f'{lo:g}{unit} and above'
    return f'{lo:g} to {hi:g}{unit}'


def enclosing_group(w):
    p = w.parentWidget()
    while p is not None:
        if isinstance(p, QGroupBox) and p.objectName():
            return p
        p = p.parentWidget()
    return None


# ── decoration ────────────────────────────────────────────────────────────

def decorate(panel):
    """Called once by ``RemeshPanel.__init__`` after the controls and their signals exist."""
    from foamflow.view.theming.theme_manager import themeManager
    dflt = defaults()
    panel._uxBusy = False
    panel._uxHints = {}
    panel._uxWarnings = {}
    panel._uxResets = {}
    for w in controls(panel):
        name = w.objectName()
        if isinstance(w, QAbstractSpinBox) and UNITS.get(name):
            sync_suffix(w)
            w.valueChanged.connect(lambda _v, box=w: sync_suffix(box))
        base = w.toolTip()
        parts = [base] if base else []
        if name in WHEN:
            parts.append('When to change: ' + WHEN[name])
        facts = []
        rng = _range_text(w)
        if rng:
            facts.append('Range: ' + rng + '.')
        if name in dflt and 'Source:' not in base and name not in NOT_RECOMMENDED:
            facts.append('Default: ' + _text_of_default(w, dflt[name]) + '. Source: ' + SOURCE.get(name, GENERIC_SOURCE))
        if facts:
            parts.append(' '.join(facts))
        w.setToolTip('\n\n'.join(parts))
        w.setProperty('uxTip', w.toolTip())
        for sig in _signals(w):
            sig.connect(panel._uxChanged)
    _addHints(panel)
    _addResetButtons(panel)
    themeManager.themeChanged.connect(panel._uxRestyle)
    restyle(panel)


def _signals(w):
    if isinstance(w, QCheckBox):
        return (w.toggled,)
    if isinstance(w, QComboBox):
        return (w.currentIndexChanged,)
    if isinstance(w, QLineEdit):
        return (w.textChanged,)
    return (w.valueChanged,)


def _addHints(panel):
    for name in sorted(set(HINTS) | set(WARNINGS)):
        w = panel.findChild(QWidget, name)
        group = enclosing_group(w) if w is not None else None
        form = group.layout() if group is not None else None
        if not isinstance(form, QFormLayout):
            continue
        row, _role = form.getWidgetPosition(w)
        if row < 0:
            continue
        stem = name[:-4] if name.endswith(('Spin', 'Edit')) else name
        extra = 1
        if name in HINTS:
            hint = QLabel(HINTS[name], group)
            hint.setObjectName(stem + 'Hint')
            hint.setWordWrap(True)
            form.insertRow(row + extra, hint)
            panel._uxHints[name] = hint
            extra += 1
        if name in WARNINGS:
            warn = QLabel('', group)
            warn.setObjectName(stem + 'Warning')
            warn.setWordWrap(True)
            warn.hide()
            form.insertRow(row + extra, warn)
            panel._uxWarnings[name] = warn


def _addResetButtons(panel):
    for gname in RESET_GROUPS:
        group = panel.findChild(QGroupBox, gname)
        if group is None or not isinstance(group.layout(), QFormLayout):
            continue
        btn = QPushButton('Reset to recommended', group)
        btn.setObjectName(gname + 'ResetButton')
        btn.clicked.connect(lambda _=False, g=gname: reset_group(panel, g))
        group.layout().addRow(btn)
        panel._uxResets[gname] = btn


def group_controls(panel, gname):
    group = panel.findChild(QGroupBox, gname)
    return [w for w in controls(panel) if enclosing_group(w) is group and w.objectName() not in NOT_RECOMMENDED]


def reset_group(panel, gname):
    """Put every control of the group back to its recommended value (the preset watchers see the change)."""
    from foamflow.base.dynamic_mesh.remesh_settings import RunMode
    dflt = defaults()
    panel._uxBusy = True
    try:
        for w in group_controls(panel, gname):
            name = w.objectName()
            if name == 'remeshCheckMeshEveryStepCheck' and panel._runMode.currentData() == RunMode.MESH_PREVIEW:
                continue                       # forced on by the run mode; the user's own value is restored with it
            if name in dflt:
                set_value(w, dflt[name])
    finally:
        panel._uxBusy = False
    panel._uxChanged()


def edited(panel, gname=None):
    """Controls that differ from the recommended values (all of them, or those of one group)."""
    dflt = defaults()
    pool = group_controls(panel, gname) if gname else [
        w for w in controls(panel) if w.objectName() not in NOT_RECOMMENDED | PRESET_OWNED]
    return [w for w in pool if w.objectName() in dflt and not same(value_of(w), dflt[w.objectName()])]


# ── state refresh ─────────────────────────────────────────────────────────

def refresh(panel):
    """Warnings, the essentials summary, the edited-count and the reset buttons. Cheap: runs on every edit."""
    if getattr(panel, '_uxBusy', True):
        return
    for name, rules in WARNINGS.items():
        label = panel._uxWarnings.get(name)
        if label is None:
            continue
        msgs = [m for fn, m in rules if fn(panel)]
        label.setText('Warning: ' + ' '.join(msgs) if msgs else '')
        label.setVisible(bool(msgs))
        w = panel.findChild(QWidget, name)
        if w is not None:
            w.setProperty('uxWarn', bool(msgs))
    local = panel._local()
    n = len(edited(panel))
    panel._modifiedLabel.setText(
        "All other settings are at the recommended values." if n == 0 else
        f"{n} other setting{'s differ' if n != 1 else ' differs'} from the recommended values; each group has "
        f"'Reset to recommended'.")
    for gname, btn in panel._uxResets.items():
        differs = bool(edited(panel, gname))
        btn.setEnabled(local and differs)
        if not local:
            btn.setToolTip("Choose the formulation 'Local window remesh' first.")
        elif not differs:
            btn.setToolTip("This group is already at the recommended values.")
        else:
            names = ', '.join(w.objectName().removeprefix('remesh') for w in edited(panel, gname)[:6])
            btn.setToolTip("Put every setting of this group back to its recommended value (the default shown in "
                           "each tooltip). Differs now: " + names + ('...' if len(edited(panel, gname)) > 6 else ''))
    panel._essentialsSummary.setText(essentials_text(panel))


def essentials_text(panel):
    form = panel._formulation.currentText()
    run = panel._runMode.currentText()
    return (f"<b>Mode:</b> {form}. <b>Run:</b> {run}.<br>"
            f"<b>Window:</b> {panel._rings.value()} extra protected rings, {panel._bufferCells.value()} buffer cells.<br>"
            f"<b>Quality target:</b> non-orthogonality {panel._nonOrthTarget.value():g} deg (fail "
            f"{panel._nonOrthFail.value():g}), skewness fail {panel._skewFail.value():g}.")


def disabled_reason(panel, w):
    """Why ``w`` is disabled, in plain words; '' while it is enabled."""
    from foamflow.base.dynamic_mesh.remesh_settings import ArchiveMode, CompressibleTransfer, ContactLubrication, RunMode
    if w.isEnabled():
        return ''
    name = w.objectName()
    if not panel._local():
        return "Choose the formulation 'Local window remesh' first: the other formulations never remesh."
    if name in CONTACT_DEPENDENT:
        return "Turn on 'Bounce on the wall (contact model)' first."
    if name == 'remeshContactResolvedCellsSpin':
        if not panel._contactModel.isChecked():
            return "Turn on 'Bounce on the wall (contact model)' first."
        return "Choose a lubrication model other than Off first."
    if name == 'remeshMinProtectedRingsSpin':
        return "Turn on 'Adaptive narrowing' first."
    if name in ('remeshArchiveDirEdit', 'remeshArchiveDirBrowseButton'):
        return "Set 'Old time directories' to 'Move to another folder or drive' first."
    if name in ('remeshGasConstantSpin', 'remeshCvSpin'):
        return "Set 'Compressible transfer' to Automatic or On first: Off transfers no density or temperature."
    if name == 'remeshCheckMeshEveryStepCheck' and panel._runMode.currentData() == RunMode.MESH_PREVIEW:
        return "Always on in Preview mesh motion, where the mesh is checked at every step."
    return ''


def refresh_tooltips(panel):
    """Append the reason to the tooltip of every disabled control (and take it off again once enabled)."""
    for w in controls(panel) + [panel._archiveDirBrowse, panel._preset]:
        base = w.property('uxTip')
        if base is None:
            base = w.toolTip().split(DISABLED_MARK)[0]
            w.setProperty('uxTip', base)
        reason = disabled_reason(panel, w)
        w.setToolTip(base + (DISABLED_MARK + reason + ']' if reason else ''))


# ── theme ─────────────────────────────────────────────────────────────────

def restyle(panel):
    from foamflow.view.theming import status_colors as sc
    for label in panel._uxHints.values():
        label.setStyleSheet(f'color: {sc.muted()};')
    for label in panel._uxWarnings.values():
        label.setStyleSheet(f'color: {sc.warning()}; font-weight: bold;')
    panel._modifiedLabel.setStyleSheet(f'color: {sc.muted()};')
