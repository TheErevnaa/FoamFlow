# -*- coding: utf-8 -*-
"""The Acceptance tab of the Moving-Body Remeshing panel (planning package A, user decision 2026-11-02).

Every acceptance criterion of a remesh event is an input here, with the recommended value as its default and the
source of that value in its tooltip (``services/dynamic_mesh/remesh/acceptance.py`` holds the sources). The panel
(``remesh_panel.py``) calls ``build`` once, ``load`` with its settings, ``values`` for the plain dict it applies and ``set_enabled`` from its enable
logic; the widgets are attributes of the panel under the names in ``ROWS`` and keep their object names.
"""
from PySide6.QtWidgets import QDoubleSpinBox, QFormLayout, QGroupBox, QLabel

from foamflow.services.dynamic_mesh.remesh.acceptance import DEFAULTS, SOURCES
from foamflow.view.setup.dynamic_mesh.remesh_panel_ux import SciSpinBox
from foamflow.view.widgets.layout_sizing import STANDARD_INPUT_HEIGHT
from foamflow.view.widgets.narrow_widgets import WrapCheckBox

# (panel attribute, objectName, settings attribute or 'recovery.max_continuity_error', label, lo, hi, decimals, step,
#  source key, what it does / when to change it)
ROWS = (
    ('_nonOrthTarget', 'remeshNonOrthTargetSpin', 'non_ortho_target', "Non-orthogonality target (deg)", 1.0, 90.0, 2, 1.0,
     'non_ortho_target',
     "A rebuilt mesh at or below this angle is a clean pass. Between the target and the fail line it is still "
     "accepted, and the event is marked above target in the event list. Lower it for a stricter study."),
    ('_nonOrthFail', 'remeshNonOrthFailSpin', 'non_ortho_fail', "Non-orthogonality fail line (deg)", 1.0, 90.0, 2, 1.0,
     'non_ortho_fail',
     "A rebuilt mesh with a face above this angle is rejected. checkMesh itself is run with this value, so its "
     "verdict follows. The mesher (snappyHexMesh maxNonOrtho) aims 5 degrees under it, so it keeps a margin. It "
     "cannot go above 90 degrees, where checkMesh reports a hard error."),
    ('_skewFail', 'remeshSkewFailSpin', 'skew_fail', "Max skewness", 0.1, 100.0, 3, 0.1, 'skew_fail',
     "A rebuilt mesh with a face more skew than this is rejected (a hard fail). checkMesh is run with this value, "
     "and the mesher (snappyHexMesh maxInternalSkewness) follows it."),
    ('_maxAspect', 'remeshMaxAspectRatioSpin', 'max_aspect_ratio', "Max aspect ratio", 2.0, 1e9, 2, 100.0,
     'max_aspect_ratio', "A rebuilt mesh with a cell more elongated than this is rejected."),
    ('_coverageMin', 'remeshInterfaceCoverageSpin', 'interface_coverage_min', "Interface coverage (%)", 50.0, 100.0, 3,
     0.1, 'interface_coverage_min',
     "The share of each interface between the rebuilt window and the retained mesh that the two sides must cover. "
     "Lower it only for a mesher that cannot reproduce every stair corner; the volume tolerance below follows."),
    ('_conservation', 'remeshConservationSpin', 'conservation_relative', "Conservation tolerance (relative)", 1e-9, 1.0,
     9, 1e-4, 'conservation_relative',
     "Largest relative change of mass, momentum or energy of the replaced region that one event may cause."),
    ('_volumeTol', 'remeshVolumeToleranceSpin', 'volume_tolerance', "Volume tolerance (%)", 0.0, 100.0, 4, 0.05,
     'volume_tolerance',
     "Largest difference between the volume of the removed cells and of the rebuilt region. The allowance of an "
     "event is this plus the coverage deficit the event passed."),
    ('_contErr', 'remeshMaxContinuityErrorSpin', 'recovery.max_continuity_error', "Max restart continuity error", 0.0,
     1.0, 9, 1e-6, 'max_continuity_error',
     "Largest continuity error (the solver's \"sum local\") the short restart test may print before the new mesh "
     "is rejected. 0 switches the check off."),
    ('_maxDrift', 'remeshMaxDriftSpin', 'max_cumulative_drift', "Max cumulative drift (%, 0 = off)", 0.0, 100.0, 4, 0.05,
     'max_cumulative_drift',
     "Cumulative volume drift as a fraction of the domain volume: the volume mismatch of every accepted event, "
     "times the share of the domain its window held, added up. When the sum goes over this the run stops with the named "
     "drift stop on the last accepted event. 0 switches the cap off."),
)
CHECKS = (
    ('_rejectOnWarning', 'remeshRejectOnTransferWarningCheck', 'reject_on_transfer_warning',
     "Reject an event on any transfer warning",
     "On: any warning of the field transfer rejects the event. Off: only a nonconservative fallback rejects it "
     "(for a compressible case; an incompressible case records the fallback as a warning)."),
    ('_rejectOnMissingContinuity', 'remeshRejectOnMissingContinuityCheck', 'reject_on_missing_continuity',
     "Reject when the solver prints no continuity line",
     "On: a restart test that printed no continuity error is rejected, because nothing proves the flow is "
     "consistent. Off: that test passes; a printed value above the limit is still rejected."),
)

_DEFAULT_TEXT = {'max_continuity_error': '1e-5', 'conservation_relative': '1e-3'}


def _default_text(key):
    value = DEFAULTS[key]
    return _DEFAULT_TEXT.get(key) or f'{value:g}'


def build(panel, parent):
    """The group (object name ``remeshAcceptanceGroup``); the widgets become attributes of ``panel``."""
    group = QGroupBox("Quality and acceptance", parent)
    group.setObjectName('remeshAcceptanceGroup')
    form = QFormLayout(group)
    form.setHorizontalSpacing(10)
    form.setVerticalSpacing(6)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    note = QLabel("A rebuilt mesh is accepted only when every check below passes. Defaults are the recommended "
                  "values; each tooltip names where its default comes from.", group)
    note.setObjectName('remeshAcceptanceGuidance')
    note.setWordWrap(True)
    form.addRow(note)
    for attr, name, key, label, lo, hi, decimals, step, src, text in ROWS:
        box = SciSpinBox(group)
        box.setObjectName(name)
        box.setFixedHeight(STANDARD_INPUT_HEIGHT)        # UI-F-017: one input height
        box.setDecimals(decimals)
        box.setRange(lo, hi)
        box.setSingleStep(step)
        dkey = 'max_continuity_error' if key.startswith('recovery.') else key
        box.setValue(DEFAULTS[dkey])
        box.setToolTip(f"{text}\nDefault {_default_text(dkey)}. Source: {SOURCES[src]}")
        setattr(panel, attr, box)
        form.addRow(label, box)
    for attr, name, key, label, text in CHECKS:
        box = WrapCheckBox(label, group)
        box.setObjectName(name)
        box.setChecked(DEFAULTS[key])
        box.setToolTip(f"{text}\nDefault: on (strict).")
        setattr(panel, attr, box)
        form.addRow(box)
    return group


def widgets(panel):
    return [getattr(panel, r[0]) for r in ROWS] + [getattr(panel, c[0]) for c in CHECKS]


def _get(s, key):
    obj = s
    for part in key.split('.'):
        obj = getattr(obj, part)
    return obj




def load(panel, s):
    for attr, _name, key, *_rest in ROWS:
        getattr(panel, attr).setValue(float(_get(s, key)))
    for attr, _name, key, *_rest in CHECKS:
        getattr(panel, attr).setChecked(bool(_get(s, key)))


def values(panel) -> dict:
    """The tab's values as plain-dict keys of foamflow.commands.remesh.rules (the panel's ``apply`` writes them)."""
    out = {key: getattr(panel, attr).value() for attr, _name, key, *_rest in ROWS}
    out.update({key: getattr(panel, attr).isChecked() for attr, _name, key, *_rest in CHECKS})
    return out


def set_enabled(panel, local):
    """The criteria apply to the local-window formulation only (the whole-mesh formulation never remeshes)."""
    why = "" if local else "Choose the local window formulation first: the whole-mesh formulation never remeshes."
    for w in widgets(panel):
        w.setEnabled(local)
        if why:
            w.setToolTip(w.toolTip().split('\n\n[')[0] + "\n\n[Disabled: " + why + "]")
        else:
            w.setToolTip(w.toolTip().split('\n\n[')[0])
