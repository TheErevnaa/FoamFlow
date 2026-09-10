# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'motion_type_dialog.ui'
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
    QRadioButton, QSizePolicy, QVBoxLayout, QWidget)

class Ui_MotionTypeDialog(object):
    def setupUi(self, MotionTypeDialog):
        if not MotionTypeDialog.objectName():
            MotionTypeDialog.setObjectName(u"MotionTypeDialog")
        MotionTypeDialog.resize(400, 200)
        self.verticalLayout = QVBoxLayout(MotionTypeDialog)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.noneRadio = QRadioButton(MotionTypeDialog)
        self.noneRadio.setObjectName(u"noneRadio")

        self.verticalLayout.addWidget(self.noneRadio)

        self.movingCellZoneRadio = QRadioButton(MotionTypeDialog)
        self.movingCellZoneRadio.setObjectName(u"movingCellZoneRadio")

        self.verticalLayout.addWidget(self.movingCellZoneRadio)

        self.movingBoundaryRadio = QRadioButton(MotionTypeDialog)
        self.movingBoundaryRadio.setObjectName(u"movingBoundaryRadio")

        self.verticalLayout.addWidget(self.movingBoundaryRadio)

        self.rigidBodyDynamicsRadio = QRadioButton(MotionTypeDialog)
        self.rigidBodyDynamicsRadio.setObjectName(u"rigidBodyDynamicsRadio")

        self.verticalLayout.addWidget(self.rigidBodyDynamicsRadio)

        self.engineRadio = QRadioButton(MotionTypeDialog)
        self.engineRadio.setObjectName(u"engineRadio")

        self.verticalLayout.addWidget(self.engineRadio)

        self.buttonBox = QDialogButtonBox(MotionTypeDialog)
        self.buttonBox.setObjectName(u"buttonBox")
        self.buttonBox.setStandardButtons(QDialogButtonBox.StandardButton.Cancel|QDialogButtonBox.StandardButton.Ok)

        self.verticalLayout.addWidget(self.buttonBox)


        self.retranslateUi(MotionTypeDialog)

        QMetaObject.connectSlotsByName(MotionTypeDialog)
    # setupUi

    def retranslateUi(self, MotionTypeDialog):
        MotionTypeDialog.setWindowTitle(QCoreApplication.translate("MotionTypeDialog", u"Motion Type", None))
        self.noneRadio.setText(QCoreApplication.translate("MotionTypeDialog", u"None", None))
        self.movingCellZoneRadio.setText(QCoreApplication.translate("MotionTypeDialog", u"Moving Cell Zone (No mesh deformation)", None))
        self.movingBoundaryRadio.setText(QCoreApplication.translate("MotionTypeDialog", u"Moving Boundary (Small displacement)", None))
        self.rigidBodyDynamicsRadio.setText(QCoreApplication.translate("MotionTypeDialog", u"Rigid Body Dynamics", None))
        self.engineRadio.setText(QCoreApplication.translate("MotionTypeDialog", u"Prescribed Engine / Reciprocating (multiValveEngine)", None))
    # retranslateUi

