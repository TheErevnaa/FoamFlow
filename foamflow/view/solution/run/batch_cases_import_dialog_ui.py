# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'batch_cases_import_dialog.ui'
##
## Created by: Qt User Interface Compiler version 6.9.2
##
## WARNING! All changes made in this file will be lost when recompiling UI file!
################################################################################

from PySide6.QtCore import (QCoreApplication, QDate, QDateTime, QLocale,
    QMetaObject, QObject, QPoint, QRect,
    QSize, QTime, QUrl, Qt)
from PySide6.QtGui import (QBrush, QColor, QConicalGradient, QCursor,
    QFont, QFontDatabase, QGradient, QIcon,
    QImage, QKeySequence, QLinearGradient, QPainter,
    QPalette, QPixmap, QRadialGradient, QTransform)
from PySide6.QtWidgets import (QAbstractButton, QApplication, QCheckBox, QDialog,
    QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QSizePolicy, QVBoxLayout, QWidget)

class Ui_BatchCasesImportDialog(object):
    def setupUi(self, BatchCasesImportDialog):
        if not BatchCasesImportDialog.objectName():
            BatchCasesImportDialog.setObjectName(u"BatchCasesImportDialog")
        BatchCasesImportDialog.resize(400, 134)
        self.verticalLayout_2 = QVBoxLayout(BatchCasesImportDialog)
        self.verticalLayout_2.setObjectName(u"verticalLayout_2")
        self.widget = QWidget(BatchCasesImportDialog)
        self.widget.setObjectName(u"widget")
        self.verticalLayout = QVBoxLayout(self.widget)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.widget_2 = QWidget(self.widget)
        self.widget_2.setObjectName(u"widget_2")
        self.horizontalLayout = QHBoxLayout(self.widget_2)
        self.horizontalLayout.setObjectName(u"horizontalLayout")
        self.horizontalLayout.setContentsMargins(0, -1, 0, -1)
        self.label = QLabel(self.widget_2)
        self.label.setObjectName(u"label")

        self.horizontalLayout.addWidget(self.label)

        self.file = QLineEdit(self.widget_2)
        self.file.setObjectName(u"file")
        self.file.setEnabled(False)

        self.horizontalLayout.addWidget(self.file)

        self.select = QPushButton(self.widget_2)
        self.select.setObjectName(u"select")

        self.horizontalLayout.addWidget(self.select)


        self.verticalLayout.addWidget(self.widget_2)

        self.clearOldCases = QCheckBox(self.widget)
        self.clearOldCases.setObjectName(u"clearOldCases")

        self.verticalLayout.addWidget(self.clearOldCases)


        self.verticalLayout_2.addWidget(self.widget)

        self.buttonBox = QDialogButtonBox(BatchCasesImportDialog)
        self.buttonBox.setObjectName(u"buttonBox")
        self.buttonBox.setOrientation(Qt.Horizontal)
        self.buttonBox.setStandardButtons(QDialogButtonBox.Cancel|QDialogButtonBox.Ok)

        self.verticalLayout_2.addWidget(self.buttonBox)


        self.retranslateUi(BatchCasesImportDialog)
        self.buttonBox.accepted.connect(BatchCasesImportDialog.accept)
        self.buttonBox.rejected.connect(BatchCasesImportDialog.reject)

        QMetaObject.connectSlotsByName(BatchCasesImportDialog)
    # setupUi

    def retranslateUi(self, BatchCasesImportDialog):
        BatchCasesImportDialog.setWindowTitle(QCoreApplication.translate("BatchCasesImportDialog", u"Import Batch Cases", None))
        self.label.setText(QCoreApplication.translate("BatchCasesImportDialog", u"File", None))
        self.select.setText(QCoreApplication.translate("BatchCasesImportDialog", u"Select", None))
        self.clearOldCases.setText(QCoreApplication.translate("BatchCasesImportDialog", u"Clear old cases", None))
    # retranslateUi

