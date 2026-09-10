#!/usr/bin/env python
# -*- coding: utf-8 -*-


from PySide6.QtWidgets import QWidget

from .job_information_page_ui import Ui_JobInformationPage

class JobInformationPage(QWidget):
    def __init__(self):
        super().__init__()
        self._ui = Ui_JobInformationPage()
        self._ui.setupUi(self)