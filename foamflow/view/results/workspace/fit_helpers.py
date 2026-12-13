"""Fit Results pages to the fixed 420 px side panel (UI2 PKG-01).

Nothing is widened: a combo shows about 12 characters with the whole text in
its tooltip and the opened list at full width; form rows put the field under
the label when they do not fit; long check-box captions wrap.
"""
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QComboBox, QWidget

from foamflow.view.widgets.narrow_widgets import fitFormsAndCombos

COMBO_MIN_CHARS = 12


class _Popup(QObject):
    """Opens the combo's list at the width of its longest item."""

    def __init__(self, combo: QComboBox):
        super().__init__(combo)
        self._combo = combo
        combo.view().installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Show:
            view = self._combo.view()
            need = view.sizeHintForColumn(0) + 2 * view.frameWidth() + 24
            if need > view.minimumWidth():
                view.setMinimumWidth(need)
        return False


def _mirrorTip(combo: QComboBox, _text: str = '') -> None:
    combo.setToolTip(combo.currentText())


def fitCombo(combo: QComboBox, minChars: int = COMBO_MIN_CHARS) -> None:
    """One combo: elided to `minChars`, full text in the tooltip, full-width list."""
    if combo.property('uiFitted'):
        return
    combo.setProperty('uiFitted', True)
    _Popup(combo)
    combo.currentTextChanged.connect(lambda t, c=combo: _mirrorTip(c, t))
    _mirrorTip(combo)
    fitFormsAndCombos(combo, minChars=minChars)


def fitResultsPage(root: QWidget, minChars: int = COMBO_MIN_CHARS) -> None:
    """Every form row and combo under `root` gives way to a narrow width."""
    fitFormsAndCombos(root, minChars=minChars)
    for combo in root.findChildren(QComboBox):
        fitCombo(combo, minChars)
