# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'rotational_spring_dialog.ui'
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
from PySide6.QtWidgets import (QAbstractButton, QApplication, QCheckBox, QDialog,
    QDialogButtonBox, QFormLayout, QGridLayout, QGroupBox,
    QLabel, QSizePolicy, QSpacerItem, QVBoxLayout,
    QWidget)

from foamflow.view.widgets.vector_widget import VectorWidget
from widgets.pfloat_line_edit import PFloatLineEdit

class Ui_RotationalSpringDialog(object):
    def setupUi(self, RotationalSpringDialog):
        if not RotationalSpringDialog.objectName():
            RotationalSpringDialog.setObjectName(u"RotationalSpringDialog")
        RotationalSpringDialog.resize(334, 373)
        self.verticalLayout = QVBoxLayout(RotationalSpringDialog)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.groupBox_2 = QGroupBox(RotationalSpringDialog)
        self.groupBox_2.setObjectName(u"groupBox_2")
        self.verticalLayout_2 = QVBoxLayout(self.groupBox_2)
        self.verticalLayout_2.setObjectName(u"verticalLayout_2")
        self.widget = QWidget(self.groupBox_2)
        self.widget.setObjectName(u"widget")
        self.formLayout = QFormLayout(self.widget)
        self.formLayout.setObjectName(u"formLayout")
        self.formLayout.setHorizontalSpacing(6)
        self.formLayout.setContentsMargins(0, 0, 0, 0)
        self.axisLabel = QLabel(self.widget)
        self.axisLabel.setObjectName(u"axisLabel")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.LabelRole, self.axisLabel)

        self.axis = VectorWidget(self.widget)
        self.axis.setObjectName(u"axis")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.FieldRole, self.axis)

        self.springConstantLabel = QLabel(self.widget)
        self.springConstantLabel.setObjectName(u"springConstantLabel")

        self.formLayout.setWidget(1, QFormLayout.ItemRole.LabelRole, self.springConstantLabel)

        self.springConstant = PFloatLineEdit(self.widget)
        self.springConstant.setObjectName(u"springConstant")

        self.formLayout.setWidget(1, QFormLayout.ItemRole.FieldRole, self.springConstant)

        self.dampingConstantLabel = QLabel(self.widget)
        self.dampingConstantLabel.setObjectName(u"dampingConstantLabel")

        self.formLayout.setWidget(2, QFormLayout.ItemRole.LabelRole, self.dampingConstantLabel)

        self.dampingConstant = PFloatLineEdit(self.widget)
        self.dampingConstant.setObjectName(u"dampingConstant")

        self.formLayout.setWidget(2, QFormLayout.ItemRole.FieldRole, self.dampingConstant)


        self.verticalLayout_2.addWidget(self.widget)

        self.orientation = QGroupBox(self.groupBox_2)
        self.orientation.setObjectName(u"orientation")
        self.verticalLayout_3 = QVBoxLayout(self.orientation)
        self.verticalLayout_3.setObjectName(u"verticalLayout_3")
        self.useBoundaryOrientation = QCheckBox(self.orientation)
        self.useBoundaryOrientation.setObjectName(u"useBoundaryOrientation")
        self.useBoundaryOrientation.setChecked(True)

        self.verticalLayout_3.addWidget(self.useBoundaryOrientation)

        self.privateOrientation = QWidget(self.orientation)
        self.privateOrientation.setObjectName(u"privateOrientation")
        self.privateOrientation.setEnabled(False)
        self.gridLayout_2 = QGridLayout(self.privateOrientation)
        self.gridLayout_2.setObjectName(u"gridLayout_2")
        self.gridLayout_2.setContentsMargins(0, 0, 0, 0)
        self.ori21 = PFloatLineEdit(self.privateOrientation)
        self.ori21.setObjectName(u"ori21")

        self.gridLayout_2.addWidget(self.ori21, 2, 1, 1, 1)

        self.ori10 = PFloatLineEdit(self.privateOrientation)
        self.ori10.setObjectName(u"ori10")

        self.gridLayout_2.addWidget(self.ori10, 1, 0, 1, 1)

        self.ori12 = PFloatLineEdit(self.privateOrientation)
        self.ori12.setObjectName(u"ori12")

        self.gridLayout_2.addWidget(self.ori12, 1, 2, 1, 1)

        self.ori22 = PFloatLineEdit(self.privateOrientation)
        self.ori22.setObjectName(u"ori22")

        self.gridLayout_2.addWidget(self.ori22, 2, 2, 1, 1)

        self.ori11 = PFloatLineEdit(self.privateOrientation)
        self.ori11.setObjectName(u"ori11")

        self.gridLayout_2.addWidget(self.ori11, 1, 1, 1, 1)

        self.ori01 = PFloatLineEdit(self.privateOrientation)
        self.ori01.setObjectName(u"ori01")

        self.gridLayout_2.addWidget(self.ori01, 0, 1, 1, 1)

        self.ori02 = PFloatLineEdit(self.privateOrientation)
        self.ori02.setObjectName(u"ori02")

        self.gridLayout_2.addWidget(self.ori02, 0, 2, 1, 1)

        self.ori20 = PFloatLineEdit(self.privateOrientation)
        self.ori20.setObjectName(u"ori20")

        self.gridLayout_2.addWidget(self.ori20, 2, 0, 1, 1)

        self.ori00 = PFloatLineEdit(self.privateOrientation)
        self.ori00.setObjectName(u"ori00")

        self.gridLayout_2.addWidget(self.ori00, 0, 0, 1, 1)


        self.verticalLayout_3.addWidget(self.privateOrientation)


        self.verticalLayout_2.addWidget(self.orientation)


        self.verticalLayout.addWidget(self.groupBox_2)

        self.verticalSpacer = QSpacerItem(20, 40, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.verticalLayout.addItem(self.verticalSpacer)

        self.buttonBox = QDialogButtonBox(RotationalSpringDialog)
        self.buttonBox.setObjectName(u"buttonBox")
        self.buttonBox.setStandardButtons(QDialogButtonBox.StandardButton.Cancel|QDialogButtonBox.StandardButton.Ok)

        self.verticalLayout.addWidget(self.buttonBox)


        self.retranslateUi(RotationalSpringDialog)

        QMetaObject.connectSlotsByName(RotationalSpringDialog)
    # setupUi

    def retranslateUi(self, RotationalSpringDialog):
        RotationalSpringDialog.setWindowTitle(QCoreApplication.translate("RotationalSpringDialog", u"Rotational Spring", None))
        self.groupBox_2.setTitle(QCoreApplication.translate("RotationalSpringDialog", u"Restraint Parameters", None))
        self.axisLabel.setText(QCoreApplication.translate("RotationalSpringDialog", u"Axis", None))
        self.springConstantLabel.setText(QCoreApplication.translate("RotationalSpringDialog", u"Spring Constant (N/m)", None))
        self.dampingConstantLabel.setText(QCoreApplication.translate("RotationalSpringDialog", u"Damping Constant (Ns/m)", None))
        self.orientation.setTitle(QCoreApplication.translate("RotationalSpringDialog", u"Orientation (Rotation Tensor)", None))
        self.useBoundaryOrientation.setText(QCoreApplication.translate("RotationalSpringDialog", u"Use the Orientation of the boundary", None))
    # retranslateUi

