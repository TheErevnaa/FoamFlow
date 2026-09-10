# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'point_motion_type_dialog.ui'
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
    QGroupBox, QLabel, QRadioButton, QSizePolicy,
    QVBoxLayout, QWidget)

class Ui_PointMotionTypeDialog(object):
    def setupUi(self, PointMotionTypeDialog):
        if not PointMotionTypeDialog.objectName():
            PointMotionTypeDialog.setObjectName(u"PointMotionTypeDialog")
        PointMotionTypeDialog.resize(376, 194)
        self.verticalLayout = QVBoxLayout(PointMotionTypeDialog)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.groupBox = QGroupBox(PointMotionTypeDialog)
        self.groupBox.setObjectName(u"groupBox")
        self.verticalLayout_2 = QVBoxLayout(self.groupBox)
        self.verticalLayout_2.setObjectName(u"verticalLayout_2")
        self.fixedRadio = QRadioButton(self.groupBox)
        self.fixedRadio.setObjectName(u"fixedRadio")

        self.verticalLayout_2.addWidget(self.fixedRadio)

        self.slipRadio = QRadioButton(self.groupBox)
        self.slipRadio.setObjectName(u"slipRadio")

        self.verticalLayout_2.addWidget(self.slipRadio)

        self.prescribedMotionRadio = QRadioButton(self.groupBox)
        self.prescribedMotionRadio.setObjectName(u"prescribedMotionRadio")

        self.verticalLayout_2.addWidget(self.prescribedMotionRadio)


        self.verticalLayout.addWidget(self.groupBox)

        self.label = QLabel(PointMotionTypeDialog)
        self.label.setObjectName(u"label")
        self.label.setWordWrap(True)

        self.verticalLayout.addWidget(self.label)

        self.buttonBox = QDialogButtonBox(PointMotionTypeDialog)
        self.buttonBox.setObjectName(u"buttonBox")
        self.buttonBox.setStandardButtons(QDialogButtonBox.StandardButton.Cancel|QDialogButtonBox.StandardButton.Ok)

        self.verticalLayout.addWidget(self.buttonBox)


        self.retranslateUi(PointMotionTypeDialog)

        QMetaObject.connectSlotsByName(PointMotionTypeDialog)
    # setupUi

    def retranslateUi(self, PointMotionTypeDialog):
        PointMotionTypeDialog.setWindowTitle(QCoreApplication.translate("PointMotionTypeDialog", u"Point Motion Type", None))
        self.groupBox.setTitle(QCoreApplication.translate("PointMotionTypeDialog", u"Point Motion Type", None))
        self.fixedRadio.setText(QCoreApplication.translate("PointMotionTypeDialog", u"Fixed", None))
        self.slipRadio.setText(QCoreApplication.translate("PointMotionTypeDialog", u"Slip", None))
        self.prescribedMotionRadio.setText(QCoreApplication.translate("PointMotionTypeDialog", u"Prescribed Motion", None))
        self.label.setText(QCoreApplication.translate("PointMotionTypeDialog", u"\"Prescribed Motion\" is available only for walls defined as 'Moving Wall' > 'Mesh Motion' in the Wall Boundary Condition.", None))
    # retranslateUi

