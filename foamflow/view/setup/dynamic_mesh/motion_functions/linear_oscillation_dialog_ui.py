# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'linear_oscillation_dialog.ui'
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

class Ui_LinearOscillationDialog(object):
    def setupUi(self, LinearOscillationDialog):
        if not LinearOscillationDialog.objectName():
            LinearOscillationDialog.setObjectName(u"LinearOscillationDialog")
        LinearOscillationDialog.resize(400, 160)
        self.verticalLayout = QVBoxLayout(LinearOscillationDialog)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.groupBox = QGroupBox(LinearOscillationDialog)
        self.groupBox.setObjectName(u"groupBox")
        self.formLayout = QFormLayout(self.groupBox)
        self.formLayout.setObjectName(u"formLayout")
        self.amplitudeLabel = QLabel(self.groupBox)
        self.amplitudeLabel.setObjectName(u"amplitudeLabel")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.LabelRole, self.amplitudeLabel)

        self.amplitude = VectorWidget(self.groupBox)
        self.amplitude.setObjectName(u"amplitude")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.FieldRole, self.amplitude)

        self.frequencyLabel = QLabel(self.groupBox)
        self.frequencyLabel.setObjectName(u"frequencyLabel")

        self.formLayout.setWidget(1, QFormLayout.ItemRole.LabelRole, self.frequencyLabel)

        self.frequency = PFloatLineEdit(self.groupBox)
        self.frequency.setObjectName(u"frequency")

        self.formLayout.setWidget(1, QFormLayout.ItemRole.FieldRole, self.frequency)


        self.verticalLayout.addWidget(self.groupBox)

        self.buttonBox = QDialogButtonBox(LinearOscillationDialog)
        self.buttonBox.setObjectName(u"buttonBox")
        self.buttonBox.setStandardButtons(QDialogButtonBox.Cancel|QDialogButtonBox.Ok)

        self.verticalLayout.addWidget(self.buttonBox)


        self.retranslateUi(LinearOscillationDialog)

        QMetaObject.connectSlotsByName(LinearOscillationDialog)
    # setupUi

    def retranslateUi(self, LinearOscillationDialog):
        LinearOscillationDialog.setWindowTitle(QCoreApplication.translate("LinearOscillationDialog", u"Linear Oscillation", None))
        self.groupBox.setTitle(QCoreApplication.translate("LinearOscillationDialog", u"Linear Oscillation Parameters", None))
        self.amplitudeLabel.setText(QCoreApplication.translate("LinearOscillationDialog", u"Amplitude (m)", None))
        self.frequencyLabel.setText(QCoreApplication.translate("LinearOscillationDialog", u"Frequency (Hz)", None))
    # retranslateUi

