# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'revolute_joint_dialog.ui'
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
    QFormLayout, QLabel, QSizePolicy, QVBoxLayout,
    QWidget)

from foamflow.view.widgets.vector_widget import VectorWidget

class Ui_RevoluteJointDialog(object):
    def setupUi(self, RevoluteJointDialog):
        if not RevoluteJointDialog.objectName():
            RevoluteJointDialog.setObjectName(u"RevoluteJointDialog")
        RevoluteJointDialog.resize(350, 100)
        self.verticalLayout = QVBoxLayout(RevoluteJointDialog)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.formWidget = QWidget(RevoluteJointDialog)
        self.formWidget.setObjectName(u"formWidget")
        self.formLayout = QFormLayout(self.formWidget)
        self.formLayout.setObjectName(u"formLayout")
        self.axisLabel = QLabel(self.formWidget)
        self.axisLabel.setObjectName(u"axisLabel")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.LabelRole, self.axisLabel)

        self.axis = VectorWidget(self.formWidget)
        self.axis.setObjectName(u"axis")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.FieldRole, self.axis)


        self.verticalLayout.addWidget(self.formWidget)

        self.buttonBox = QDialogButtonBox(RevoluteJointDialog)
        self.buttonBox.setObjectName(u"buttonBox")
        self.buttonBox.setStandardButtons(QDialogButtonBox.Cancel|QDialogButtonBox.Ok)

        self.verticalLayout.addWidget(self.buttonBox)


        self.retranslateUi(RevoluteJointDialog)

        QMetaObject.connectSlotsByName(RevoluteJointDialog)
    # setupUi

    def retranslateUi(self, RevoluteJointDialog):
        RevoluteJointDialog.setWindowTitle(QCoreApplication.translate("RevoluteJointDialog", u"Revolute Joint", None))
        self.axisLabel.setText(QCoreApplication.translate("RevoluteJointDialog", u"Axis", None))
    # retranslateUi

