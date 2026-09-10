# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'cyclicACMI_dialog.ui'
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
from PySide6.QtWidgets import (QAbstractButton, QApplication, QDialog, QDialogButtonBox,
    QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QSizePolicy, QVBoxLayout, QWidget)

class Ui_CyclicACMIDialog(object):
    def setupUi(self, CyclicACMIDialog):
        if not CyclicACMIDialog.objectName():
            CyclicACMIDialog.setObjectName(u"CyclicACMIDialog")
        CyclicACMIDialog.resize(400, 130)
        CyclicACMIDialog.setMinimumSize(QSize(400, 0))
        self.verticalLayout = QVBoxLayout(CyclicACMIDialog)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.dialogContents = QWidget(CyclicACMIDialog)
        self.dialogContents.setObjectName(u"dialogContents")
        self.formLayout = QFormLayout(self.dialogContents)
        self.formLayout.setObjectName(u"formLayout")
        self.coupledBoundaryLabel = QLabel(self.dialogContents)
        self.coupledBoundaryLabel.setObjectName(u"coupledBoundaryLabel")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.LabelRole, self.coupledBoundaryLabel)

        self.fallbackBoundaryLabel = QLabel(self.dialogContents)
        self.fallbackBoundaryLabel.setObjectName(u"fallbackBoundaryLabel")

        self.formLayout.setWidget(1, QFormLayout.ItemRole.LabelRole, self.fallbackBoundaryLabel)

        self.widget_1 = QWidget(self.dialogContents)
        self.widget_1.setObjectName(u"widget_1")
        self.coupledBoundaryLayout = QHBoxLayout(self.widget_1)
        self.coupledBoundaryLayout.setObjectName(u"coupledBoundaryLayout")
        self.coupledBoundary = QLineEdit(self.widget_1)
        self.coupledBoundary.setObjectName(u"coupledBoundary")
        self.coupledBoundary.setEnabled(False)

        self.coupledBoundaryLayout.addWidget(self.coupledBoundary)

        self.selectCoupledBoundary = QPushButton(self.widget_1)
        self.selectCoupledBoundary.setObjectName(u"selectCoupledBoundary")

        self.coupledBoundaryLayout.addWidget(self.selectCoupledBoundary)


        self.formLayout.setWidget(0, QFormLayout.ItemRole.FieldRole, self.widget_1)

        self.widget_2 = QWidget(self.dialogContents)
        self.widget_2.setObjectName(u"widget_2")
        self.fallbackBoundaryLayout = QHBoxLayout(self.widget_2)
        self.fallbackBoundaryLayout.setObjectName(u"fallbackBoundaryLayout")
        self.fallbackBoundary = QLineEdit(self.widget_2)
        self.fallbackBoundary.setObjectName(u"fallbackBoundary")
        self.fallbackBoundary.setEnabled(False)

        self.fallbackBoundaryLayout.addWidget(self.fallbackBoundary)

        self.selectFallbackBoundary = QPushButton(self.widget_2)
        self.selectFallbackBoundary.setObjectName(u"selectFallbackBoundary")

        self.fallbackBoundaryLayout.addWidget(self.selectFallbackBoundary)


        self.formLayout.setWidget(1, QFormLayout.ItemRole.FieldRole, self.widget_2)


        self.verticalLayout.addWidget(self.dialogContents)

        self.buttonBox = QDialogButtonBox(CyclicACMIDialog)
        self.buttonBox.setObjectName(u"buttonBox")
        self.buttonBox.setOrientation(Qt.Orientation.Horizontal)
        self.buttonBox.setStandardButtons(QDialogButtonBox.StandardButton.Cancel|QDialogButtonBox.StandardButton.Ok)

        self.verticalLayout.addWidget(self.buttonBox)


        self.retranslateUi(CyclicACMIDialog)
        self.buttonBox.accepted.connect(CyclicACMIDialog.accept)
        self.buttonBox.rejected.connect(CyclicACMIDialog.reject)

        QMetaObject.connectSlotsByName(CyclicACMIDialog)
    # setupUi

    def retranslateUi(self, CyclicACMIDialog):
        CyclicACMIDialog.setWindowTitle(QCoreApplication.translate("CyclicACMIDialog", u"CyclicACMI Boundary Condition", None))
        self.coupledBoundaryLabel.setText(QCoreApplication.translate("CyclicACMIDialog", u"Coupled Boundary", None))
        self.fallbackBoundaryLabel.setText(QCoreApplication.translate("CyclicACMIDialog", u"Fallback Boundary", None))
        self.selectCoupledBoundary.setText(QCoreApplication.translate("CyclicACMIDialog", u"Select", None))
        self.selectFallbackBoundary.setText(QCoreApplication.translate("CyclicACMIDialog", u"Select", None))
    # retranslateUi

