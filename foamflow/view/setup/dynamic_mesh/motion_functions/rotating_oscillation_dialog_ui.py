# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'rotating_oscillation_dialog.ui'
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
from widgets.pfloat_line_edit import PFloatLineEdit

class Ui_RotatingOscillationDialog(object):
    def setupUi(self, RotatingOscillationDialog):
        if not RotatingOscillationDialog.objectName():
            RotatingOscillationDialog.setObjectName(u"RotatingOscillationDialog")
        RotatingOscillationDialog.resize(400, 200)
        self.verticalLayout = QVBoxLayout(RotatingOscillationDialog)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.groupBox = QGroupBox(RotatingOscillationDialog)
        self.groupBox.setObjectName(u"groupBox")
        self.formLayout = QFormLayout(self.groupBox)
        self.formLayout.setObjectName(u"formLayout")
        self.originLabel = QLabel(self.groupBox)
        self.originLabel.setObjectName(u"originLabel")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.LabelRole, self.originLabel)

        self.origin = VectorWidget(self.groupBox)
        self.origin.setObjectName(u"origin")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.FieldRole, self.origin)

        self.amplitudeLabel = QLabel(self.groupBox)
        self.amplitudeLabel.setObjectName(u"amplitudeLabel")

        self.formLayout.setWidget(1, QFormLayout.ItemRole.LabelRole, self.amplitudeLabel)

        self.amplitude = VectorWidget(self.groupBox)
        self.amplitude.setObjectName(u"amplitude")

        self.formLayout.setWidget(1, QFormLayout.ItemRole.FieldRole, self.amplitude)

        self.speedLabel = QLabel(self.groupBox)
        self.speedLabel.setObjectName(u"speedLabel")

        self.formLayout.setWidget(2, QFormLayout.ItemRole.LabelRole, self.speedLabel)

        self.speed = PFloatLineEdit(self.groupBox)
        self.speed.setObjectName(u"speed")

        self.formLayout.setWidget(2, QFormLayout.ItemRole.FieldRole, self.speed)


        self.verticalLayout.addWidget(self.groupBox)

        self.buttonBox = QDialogButtonBox(RotatingOscillationDialog)
        self.buttonBox.setObjectName(u"buttonBox")
        self.buttonBox.setStandardButtons(QDialogButtonBox.Cancel|QDialogButtonBox.Ok)

        self.verticalLayout.addWidget(self.buttonBox)


        self.retranslateUi(RotatingOscillationDialog)

        QMetaObject.connectSlotsByName(RotatingOscillationDialog)
    # setupUi

    def retranslateUi(self, RotatingOscillationDialog):
        RotatingOscillationDialog.setWindowTitle(QCoreApplication.translate("RotatingOscillationDialog", u"Rotating Oscillation", None))
        self.groupBox.setTitle(QCoreApplication.translate("RotatingOscillationDialog", u"Rotating Oscillation Parameters", None))
        self.originLabel.setText(QCoreApplication.translate("RotatingOscillationDialog", u"Origin (m)", None))
        self.amplitudeLabel.setText(QCoreApplication.translate("RotatingOscillationDialog", u"Amplitude (deg)", None))
        self.speedLabel.setText(QCoreApplication.translate("RotatingOscillationDialog", u"Speed (rpm)", None))
    # retranslateUi

