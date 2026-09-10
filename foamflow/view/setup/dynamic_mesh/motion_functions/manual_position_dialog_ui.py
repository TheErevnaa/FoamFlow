# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'manual_position_dialog.ui'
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
    QFormLayout, QGroupBox, QLabel, QPushButton,
    QSizePolicy, QVBoxLayout, QWidget)

from foamflow.view.widgets.vector_widget import VectorWidget

class Ui_ManualPositionDialog(object):
    def setupUi(self, ManualPositionDialog):
        if not ManualPositionDialog.objectName():
            ManualPositionDialog.setObjectName(u"ManualPositionDialog")
        ManualPositionDialog.resize(400, 160)
        self.verticalLayout = QVBoxLayout(ManualPositionDialog)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.groupBox = QGroupBox(ManualPositionDialog)
        self.groupBox.setObjectName(u"groupBox")
        self.formLayout = QFormLayout(self.groupBox)
        self.formLayout.setObjectName(u"formLayout")
        self.cogLabel = QLabel(self.groupBox)
        self.cogLabel.setObjectName(u"cogLabel")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.LabelRole, self.cogLabel)

        self.cog = VectorWidget(self.groupBox)
        self.cog.setObjectName(u"cog")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.FieldRole, self.cog)

        self.positionsLabel = QLabel(self.groupBox)
        self.positionsLabel.setObjectName(u"positionsLabel")

        self.formLayout.setWidget(1, QFormLayout.ItemRole.LabelRole, self.positionsLabel)

        self.positionsButton = QPushButton(self.groupBox)
        self.positionsButton.setObjectName(u"positionsButton")

        self.formLayout.setWidget(1, QFormLayout.ItemRole.FieldRole, self.positionsButton)


        self.verticalLayout.addWidget(self.groupBox)

        self.buttonBox = QDialogButtonBox(ManualPositionDialog)
        self.buttonBox.setObjectName(u"buttonBox")
        self.buttonBox.setStandardButtons(QDialogButtonBox.Cancel|QDialogButtonBox.Ok)

        self.verticalLayout.addWidget(self.buttonBox)


        self.retranslateUi(ManualPositionDialog)

        QMetaObject.connectSlotsByName(ManualPositionDialog)
    # setupUi

    def retranslateUi(self, ManualPositionDialog):
        ManualPositionDialog.setWindowTitle(QCoreApplication.translate("ManualPositionDialog", u"Manual Position", None))
        self.groupBox.setTitle(QCoreApplication.translate("ManualPositionDialog", u"Manual Position Parameters", None))
        self.cogLabel.setText(QCoreApplication.translate("ManualPositionDialog", u"Center of Gravity (m)", None))
        self.positionsLabel.setText(QCoreApplication.translate("ManualPositionDialog", u"Positions", None))
        self.positionsButton.setText(QCoreApplication.translate("ManualPositionDialog", u"Show/Edit", None))
    # retranslateUi

