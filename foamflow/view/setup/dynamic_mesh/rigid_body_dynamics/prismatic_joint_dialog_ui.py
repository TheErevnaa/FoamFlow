# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'prismatic_joint_dialog.ui'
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

class Ui_PrismaticJointDialog(object):
    def setupUi(self, PrismaticJointDialog):
        if not PrismaticJointDialog.objectName():
            PrismaticJointDialog.setObjectName(u"PrismaticJointDialog")
        PrismaticJointDialog.resize(350, 100)
        self.verticalLayout = QVBoxLayout(PrismaticJointDialog)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.formWidget = QWidget(PrismaticJointDialog)
        self.formWidget.setObjectName(u"formWidget")
        self.formLayout = QFormLayout(self.formWidget)
        self.formLayout.setObjectName(u"formLayout")
        self.directionLabel = QLabel(self.formWidget)
        self.directionLabel.setObjectName(u"directionLabel")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.LabelRole, self.directionLabel)

        self.direction = VectorWidget(self.formWidget)
        self.direction.setObjectName(u"direction")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.FieldRole, self.direction)


        self.verticalLayout.addWidget(self.formWidget)

        self.buttonBox = QDialogButtonBox(PrismaticJointDialog)
        self.buttonBox.setObjectName(u"buttonBox")
        self.buttonBox.setStandardButtons(QDialogButtonBox.Cancel|QDialogButtonBox.Ok)

        self.verticalLayout.addWidget(self.buttonBox)


        self.retranslateUi(PrismaticJointDialog)

        QMetaObject.connectSlotsByName(PrismaticJointDialog)
    # setupUi

    def retranslateUi(self, PrismaticJointDialog):
        PrismaticJointDialog.setWindowTitle(QCoreApplication.translate("PrismaticJointDialog", u"Prismatic Joint", None))
        self.directionLabel.setText(QCoreApplication.translate("PrismaticJointDialog", u"Direction", None))
    # retranslateUi

