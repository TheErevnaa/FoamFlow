# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'translational_spring_dialog.ui'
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

class Ui_TranslationalSpringDialog(object):
    def setupUi(self, TranslationalSpringDialog):
        if not TranslationalSpringDialog.objectName():
            TranslationalSpringDialog.setObjectName(u"TranslationalSpringDialog")
        TranslationalSpringDialog.resize(400, 250)
        self.verticalLayout = QVBoxLayout(TranslationalSpringDialog)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.groupBox = QGroupBox(TranslationalSpringDialog)
        self.groupBox.setObjectName(u"groupBox")
        self.formLayout = QFormLayout(self.groupBox)
        self.formLayout.setObjectName(u"formLayout")
        self.attachmentPointLabel = QLabel(self.groupBox)
        self.attachmentPointLabel.setObjectName(u"attachmentPointLabel")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.LabelRole, self.attachmentPointLabel)

        self.attachmentPoint = VectorWidget(self.groupBox)
        self.attachmentPoint.setObjectName(u"attachmentPoint")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.FieldRole, self.attachmentPoint)

        self.anchorPointLabel = QLabel(self.groupBox)
        self.anchorPointLabel.setObjectName(u"anchorPointLabel")

        self.formLayout.setWidget(1, QFormLayout.ItemRole.LabelRole, self.anchorPointLabel)

        self.anchorPoint = VectorWidget(self.groupBox)
        self.anchorPoint.setObjectName(u"anchorPoint")

        self.formLayout.setWidget(1, QFormLayout.ItemRole.FieldRole, self.anchorPoint)

        self.restLengthLabel = QLabel(self.groupBox)
        self.restLengthLabel.setObjectName(u"restLengthLabel")

        self.formLayout.setWidget(2, QFormLayout.ItemRole.LabelRole, self.restLengthLabel)

        self.restLength = PFloatLineEdit(self.groupBox)
        self.restLength.setObjectName(u"restLength")

        self.formLayout.setWidget(2, QFormLayout.ItemRole.FieldRole, self.restLength)

        self.springConstantLabel = QLabel(self.groupBox)
        self.springConstantLabel.setObjectName(u"springConstantLabel")

        self.formLayout.setWidget(3, QFormLayout.ItemRole.LabelRole, self.springConstantLabel)

        self.springConstant = PFloatLineEdit(self.groupBox)
        self.springConstant.setObjectName(u"springConstant")

        self.formLayout.setWidget(3, QFormLayout.ItemRole.FieldRole, self.springConstant)

        self.dampingConstantLabel = QLabel(self.groupBox)
        self.dampingConstantLabel.setObjectName(u"dampingConstantLabel")

        self.formLayout.setWidget(4, QFormLayout.ItemRole.LabelRole, self.dampingConstantLabel)

        self.dampingConstant = PFloatLineEdit(self.groupBox)
        self.dampingConstant.setObjectName(u"dampingConstant")

        self.formLayout.setWidget(4, QFormLayout.ItemRole.FieldRole, self.dampingConstant)


        self.verticalLayout.addWidget(self.groupBox)

        self.buttonBox = QDialogButtonBox(TranslationalSpringDialog)
        self.buttonBox.setObjectName(u"buttonBox")
        self.buttonBox.setStandardButtons(QDialogButtonBox.Cancel|QDialogButtonBox.Ok)

        self.verticalLayout.addWidget(self.buttonBox)


        self.retranslateUi(TranslationalSpringDialog)

        QMetaObject.connectSlotsByName(TranslationalSpringDialog)
    # setupUi

    def retranslateUi(self, TranslationalSpringDialog):
        TranslationalSpringDialog.setWindowTitle(QCoreApplication.translate("TranslationalSpringDialog", u"Translational Spring", None))
        self.groupBox.setTitle(QCoreApplication.translate("TranslationalSpringDialog", u"Restraint Parameters", None))
        self.attachmentPointLabel.setText(QCoreApplication.translate("TranslationalSpringDialog", u"Attachment Point (m)", None))
        self.anchorPointLabel.setText(QCoreApplication.translate("TranslationalSpringDialog", u"Anchor Point (m)", None))
        self.restLengthLabel.setText(QCoreApplication.translate("TranslationalSpringDialog", u"Rest Length (m)", None))
        self.springConstantLabel.setText(QCoreApplication.translate("TranslationalSpringDialog", u"Spring Constant (N/m)", None))
        self.dampingConstantLabel.setText(QCoreApplication.translate("TranslationalSpringDialog", u"Damping Constant (Ns/m)", None))
    # retranslateUi

