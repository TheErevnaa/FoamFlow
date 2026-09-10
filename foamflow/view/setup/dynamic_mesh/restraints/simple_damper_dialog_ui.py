# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'simple_damper_dialog.ui'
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
    QFormLayout, QGroupBox, QLabel, QSizePolicy,
    QVBoxLayout, QWidget)

from widgets.pfloat_line_edit import PFloatLineEdit

class Ui_SimpleDamperDialog(object):
    def setupUi(self, SimpleDamperDialog):
        if not SimpleDamperDialog.objectName():
            SimpleDamperDialog.setObjectName(u"SimpleDamperDialog")
        SimpleDamperDialog.resize(350, 120)
        self.verticalLayout = QVBoxLayout(SimpleDamperDialog)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.groupBox = QGroupBox(SimpleDamperDialog)
        self.groupBox.setObjectName(u"groupBox")
        self.formLayout = QFormLayout(self.groupBox)
        self.formLayout.setObjectName(u"formLayout")
        self.dampingConstantLabel = QLabel(self.groupBox)
        self.dampingConstantLabel.setObjectName(u"dampingConstantLabel")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.LabelRole, self.dampingConstantLabel)

        self.dampingConstant = PFloatLineEdit(self.groupBox)
        self.dampingConstant.setObjectName(u"dampingConstant")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.FieldRole, self.dampingConstant)


        self.verticalLayout.addWidget(self.groupBox)

        self.buttonBox = QDialogButtonBox(SimpleDamperDialog)
        self.buttonBox.setObjectName(u"buttonBox")
        self.buttonBox.setStandardButtons(QDialogButtonBox.Cancel|QDialogButtonBox.Ok)

        self.verticalLayout.addWidget(self.buttonBox)


        self.retranslateUi(SimpleDamperDialog)

        QMetaObject.connectSlotsByName(SimpleDamperDialog)
    # setupUi

    def retranslateUi(self, SimpleDamperDialog):
        SimpleDamperDialog.setWindowTitle(QCoreApplication.translate("SimpleDamperDialog", u"Simple Damper", None))
        self.groupBox.setTitle(QCoreApplication.translate("SimpleDamperDialog", u"Restraint Parameters", None))
        self.dampingConstantLabel.setText(QCoreApplication.translate("SimpleDamperDialog", u"Damping Constant (Ns/m)", None))
    # retranslateUi

