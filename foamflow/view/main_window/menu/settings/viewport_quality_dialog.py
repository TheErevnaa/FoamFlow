# -*- coding: utf-8 -*-
"""3D view preferences (GH S12): anti-aliasing, transparency, graphics processor."""

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QGroupBox, QLabel, QVBoxLayout)

from foamflow.base.render import gpu_select, quality
from foamflow.commands.app_settings import rules
from foamflow.tools import gpu_preference
from widgets.rendering.rendering_widget import viewportQualitySettings


class ViewportQualityDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr('3D view quality'))

        layout = QVBoxLayout(self)

        group = QGroupBox(self.tr('Display'), self)
        form = QFormLayout(group)

        self.antiAliasing = QComboBox(group, objectName='antiAliasing')
        for mode in quality.AA_MODES:
            self.antiAliasing.addItem(self.tr(quality.AA_LABELS[mode]), mode)
        form.addRow(self.tr('Anti-aliasing'), self.antiAliasing)

        self.betterTransparency = QCheckBox(self.tr('Better transparency'), group)
        self.betterTransparency.setToolTip(
            self.tr('Draws overlapping see-through surfaces in the right order. Used only while a '
                    'surface is see-through, with FXAA smoothing.'))
        form.addRow('', self.betterTransparency)

        hint = QLabel(self.tr('FXAA is the fastest smoothing. MSAA gives sharper edges and costs more '
                              'on large screens. Changes apply to open views at once.'), group)
        hint.setWordWrap(True)
        form.addRow(hint)
        layout.addWidget(group)

        gpuGroup = QGroupBox(self.tr('Graphics processor'), self)
        gpuForm = QFormLayout(gpuGroup)
        self.gpu = QComboBox(gpuGroup, objectName='gpu')
        for value in gpu_select.PREFERENCES:
            self.gpu.addItem(self.tr(gpu_select.PREF_LABELS[value]), value)
        gpuForm.addRow(self.tr('Use'), self.gpu)
        gpuHint = QLabel(self.tr('Applies the next time FoamFlow starts. System default leaves '
                                 'the choice to Windows.'), gpuGroup)
        gpuHint.setWordWrap(True)
        gpuForm.addRow(gpuHint)
        layout.addWidget(gpuGroup)

        self.buttonBox = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        layout.addWidget(self.buttonBox)
        self.buttonBox.accepted.connect(self.accept)
        self.buttonBox.rejected.connect(self.reject)

        mode, transparency = viewportQualitySettings()
        index = self.antiAliasing.findData(quality.normaliseMode(mode))
        self.antiAliasing.setCurrentIndex(max(0, index))
        self.betterTransparency.setChecked(transparency)
        self._gpuPreference = gpu_preference.preference()
        self.gpu.setCurrentIndex(max(0, self.gpu.findData(self._gpuPreference)))

    def values(self) -> dict:
        """The form as the plain dict of app_settings.viewport_quality.set."""
        return {'anti_aliasing': self.antiAliasing.currentData(),
                'better_transparency': self.betterTransparency.isChecked(), 'gpu': self.gpu.currentData()}

    def accept(self):
        # S5-6 part B: stored and applied by the rule of app_settings.viewport_quality.set
        rules.apply_viewport_quality(self.values(), self._gpuPreference)
        super().accept()


# --------------------------------------------------------------------------- #
# R-MW (one code path, 2026-11-18): OK calls app_settings.viewport_quality.set, the
# operation an API client calls. The former body stays as acceptLocal (no caller).
# A refusal (a value the combos never offer) keeps the dialog open and shows the
# operation's sentence. EOF override; no line above moves.
# --------------------------------------------------------------------------- #
def _ViewportQualityDialog_accept_routed(self):
    from PySide6.QtWidgets import QMessageBox
    from foamflow.commands import session
    from foamflow.commands.errors import CommandError
    try:
        session().call('app_settings.viewport_quality.set', {'values': self.values()})
    except CommandError as exc:
        QMessageBox.warning(self, self.tr('3D view quality'), exc.message)
        return
    QDialog.accept(self)


ViewportQualityDialog.acceptLocal = ViewportQualityDialog.accept
ViewportQualityDialog.accept = _ViewportQualityDialog_accept_routed
