# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'external_force_dialog.ui'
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

from foamflow.view.widgets.vector_widget import VectorWidget

class Ui_ExternalForceDialog(object):
    def setupUi(self, ExternalForceDialog):
        if not ExternalForceDialog.objectName():
            ExternalForceDialog.setObjectName(u"ExternalForceDialog")
        ExternalForceDialog.resize(380, 150)
        self.verticalLayout = QVBoxLayout(ExternalForceDialog)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.groupBox = QGroupBox(ExternalForceDialog)
        self.groupBox.setObjectName(u"groupBox")
        self.formLayout = QFormLayout(self.groupBox)
        self.formLayout.setObjectName(u"formLayout")
        self.locationLabel = QLabel(self.groupBox)
        self.locationLabel.setObjectName(u"locationLabel")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.LabelRole, self.locationLabel)

        self.location = VectorWidget(self.groupBox)
        self.location.setObjectName(u"location")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.FieldRole, self.location)

        self.forceLabel = QLabel(self.groupBox)
        self.forceLabel.setObjectName(u"forceLabel")

        self.formLayout.setWidget(1, QFormLayout.ItemRole.LabelRole, self.forceLabel)

        self.force = VectorWidget(self.groupBox)
        self.force.setObjectName(u"force")

        self.formLayout.setWidget(1, QFormLayout.ItemRole.FieldRole, self.force)


        self.verticalLayout.addWidget(self.groupBox)

        self.buttonBox = QDialogButtonBox(ExternalForceDialog)
        self.buttonBox.setObjectName(u"buttonBox")
        self.buttonBox.setStandardButtons(QDialogButtonBox.Cancel|QDialogButtonBox.Ok)

        self.verticalLayout.addWidget(self.buttonBox)


        self.retranslateUi(ExternalForceDialog)

        QMetaObject.connectSlotsByName(ExternalForceDialog)
    # setupUi

    def retranslateUi(self, ExternalForceDialog):
        ExternalForceDialog.setWindowTitle(QCoreApplication.translate("ExternalForceDialog", u"External Force", None))
        self.groupBox.setTitle(QCoreApplication.translate("ExternalForceDialog", u"Restraint Parameters", None))
        self.locationLabel.setText(QCoreApplication.translate("ExternalForceDialog", u"Location (m)", None))
        self.forceLabel.setText(QCoreApplication.translate("ExternalForceDialog", u"Force (N)", None))
    # retranslateUi

