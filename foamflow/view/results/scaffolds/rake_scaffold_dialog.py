#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Rake scaffold dialog.

Uses the same endpoint/sample controls as LineScaffoldDialog while naming
the surface explicitly as a rake in the UI.
"""
from foamflow.base.scaffold.rake_scaffold import RakeScaffold
from foamflow.view.results.scaffolds.line_scaffold_dialog import LineScaffoldDialog


class RakeScaffoldDialog(LineScaffoldDialog):
    def __init__(self, parent, rake: RakeScaffold, isNew=False):
        super().__init__(parent, rake, isNew=isNew)
        self.setWindowTitle(self.tr('Rake'))
