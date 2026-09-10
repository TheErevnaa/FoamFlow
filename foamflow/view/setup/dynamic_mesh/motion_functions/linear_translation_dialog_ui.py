# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'linear_translation_dialog.ui'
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

class Ui_LinearTranslationDialog(object):
    def setupUi(self, LinearTranslationDialog):
        if not LinearTranslationDialog.objectName():
            LinearTranslationDialog.setObjectName(u"LinearTranslationDialog")
        LinearTranslationDialog.resize(400, 130)
        self.verticalLayout = QVBoxLayout(LinearTranslationDialog)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.groupBox = QGroupBox(LinearTranslationDialog)
        self.groupBox.setObjectName(u"groupBox")
        self.formLayout = QFormLayout(self.groupBox)
        self.formLayout.setObjectName(u"formLayout")
        self.velocityLabel = QLabel(self.groupBox)
        self.velocityLabel.setObjectName(u"velocityLabel")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.LabelRole, self.velocityLabel)

        self.velocity = VectorWidget(self.groupBox)
        self.velocity.setObjectName(u"velocity")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.FieldRole, self.velocity)


        self.verticalLayout.addWidget(self.groupBox)

        self.buttonBox = QDialogButtonBox(LinearTranslationDialog)
        self.buttonBox.setObjectName(u"buttonBox")
        self.buttonBox.setStandardButtons(QDialogButtonBox.Cancel|QDialogButtonBox.Ok)

        self.verticalLayout.addWidget(self.buttonBox)


        self.retranslateUi(LinearTranslationDialog)

        QMetaObject.connectSlotsByName(LinearTranslationDialog)
    # setupUi

    def retranslateUi(self, LinearTranslationDialog):
        LinearTranslationDialog.setWindowTitle(QCoreApplication.translate("LinearTranslationDialog", u"Linear Translation", None))
        self.groupBox.setTitle(QCoreApplication.translate("LinearTranslationDialog", u"Linear Translation Parameters", None))
        self.velocityLabel.setText(QCoreApplication.translate("LinearTranslationDialog", u"Velocity (m/s)", None))
    # retranslateUi

