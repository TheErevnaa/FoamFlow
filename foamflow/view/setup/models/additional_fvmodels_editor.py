# -*- coding: utf-8 -*-
"""Editor for the v13 fvModels that have no dedicated dialog.

One YAML list stored in the optional /models/fvModels/additionalModels leaf;
each item is ``kind: <v13 type>`` plus that model's own keys (the registry in
foamflow.base.fv_models.v13_registry lists required/optional keys with the v13
source line). Validation is advisory: problems are shown, the writer also warns.
"""
from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox, QGroupBox, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from foamflow.base.fv_models import v13_registry
from foamflow.coredb import coredb
from foamflow.view.setup.models.fvmodel_editor import FV_MODELS_XPATH, _call_or_cause
from foamflow.view.theming import status_colors
from foamflow.view.setup.models.themed_style import themedStyle

LEAF = 'additionalModels'


# S1-5: the case modules, the advisory validation and the templates live in
# foamflow/commands/models/fvmodel_editors.py (models.fvmodels.additional.*);
# the names stay importable from here.
from foamflow.commands.models.fvmodel_editors import (  # noqa: E402,F401
    case_modules as _caseModules, template_for, validation_messages)


class AdditionalFvModelsEditor(QGroupBox):
    def __init__(self, parent=None):
        super().__init__(self.tr('Additional v13 fvModels'), parent)
        self.setObjectName('additionalFvModels')
        self.path = f'{FV_MODELS_XPATH}/{LEAF}'
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.kind = QComboBox(self)
        self.kind.setObjectName('additionalKind')
        self._modules = _caseModules()
        self.kind.addItems(sorted(v13_registry.SPECS) if self._modules is None
                           else sorted(v13_registry.kinds_for_modules(self._modules)))
        self.insert_button = QPushButton(self.tr('Insert template'), self)
        self.insert_button.setObjectName('additionalInsert')
        self.insert_button.clicked.connect(self.insert_template)
        row.addWidget(self.kind, 1)
        row.addWidget(self.insert_button)
        layout.addLayout(row)
        self.edit = QPlainTextEdit(self)
        self.edit.setObjectName('additionalModels')
        layout.addWidget(self.edit)
        self.status = QLabel(self)
        self.status.setObjectName('additionalStatus')
        self.status.setWordWrap(True)
        themedStyle(self.status, lambda: f'color: {status_colors.warning()};')
        layout.addWidget(self.status)
        self.edit.textChanged.connect(self.validate)
        self.load()

    def insert_template(self):
        kind = self.kind.currentText()
        if kind not in v13_registry.SPECS:   # an empty list: no template, as before
            text = self.edit.toPlainText()
            self.edit.setPlainText(text + template_for(kind) if not text or text.endswith(chr(10))
                                   else text + chr(10))
            return
        # S1-5: models.fvmodels.additional.template (the text with the template appended)
        self.edit.setPlainText(_call_or_cause('models.fvmodels.additional.template', {
            'kind': kind, 'text': self.edit.toPlainText()})['text'])

    def validate(self):
        problems = validation_messages(self.edit.toPlainText(), self._modules)
        self.status.setText('\n'.join(problems))
        return problems

    def load(self):
        try:
            value = coredb.CoreDB().getValue(self.path) or ''
        except Exception:
            value = ''
        self.edit.setPlainText(value)
        self.validate()

    def save(self, db=None):
        # S1-5: models.fvmodels.additional.save (an empty text on an absent leaf writes nothing)
        return _call_or_cause('models.fvmodels.additional.save', {'text': self.edit.toPlainText()})['written']
