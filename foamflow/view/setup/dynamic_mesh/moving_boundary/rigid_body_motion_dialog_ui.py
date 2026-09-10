# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'rigid_body_motion_dialog.ui'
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
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog,
    QGridLayout, QGroupBox, QHBoxLayout, QLabel,
    QPushButton, QRadioButton, QScrollArea, QSizePolicy,
    QSpacerItem, QStackedWidget, QVBoxLayout, QWidget)

from foamflow.view.widgets.vector_widget import VectorWidget
from widgets.pfloat_line_edit import PFloatLineEdit

class Ui_RigidBodyMotionDialog(object):
    def setupUi(self, RigidBodyMotionDialog):
        if not RigidBodyMotionDialog.objectName():
            RigidBodyMotionDialog.setObjectName(u"RigidBodyMotionDialog")
        RigidBodyMotionDialog.resize(1155, 762)
        self.verticalLayout = QVBoxLayout(RigidBodyMotionDialog)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.widget_12 = QWidget(RigidBodyMotionDialog)
        self.widget_12.setObjectName(u"widget_12")
        self.horizontalLayout_8 = QHBoxLayout(self.widget_12)
        self.horizontalLayout_8.setObjectName(u"horizontalLayout_8")
        self.horizontalLayout_8.setContentsMargins(0, 0, 0, 0)
        self.widget_13 = QWidget(self.widget_12)
        self.widget_13.setObjectName(u"widget_13")
        self.verticalLayout_7 = QVBoxLayout(self.widget_13)
        self.verticalLayout_7.setObjectName(u"verticalLayout_7")
        self.verticalLayout_7.setContentsMargins(0, 0, 0, 0)
        self.groupBox = QGroupBox(self.widget_13)
        self.groupBox.setObjectName(u"groupBox")
        self.horizontalLayout = QHBoxLayout(self.groupBox)
        self.horizontalLayout.setObjectName(u"horizontalLayout")
        self.widget_8 = QWidget(self.groupBox)
        self.widget_8.setObjectName(u"widget_8")
        self.gridLayout_11 = QGridLayout(self.widget_8)
        self.gridLayout_11.setObjectName(u"gridLayout_11")
        self.label_42 = QLabel(self.widget_8)
        self.label_42.setObjectName(u"label_42")

        self.gridLayout_11.addWidget(self.label_42, 1, 0, 1, 1)

        self.label = QLabel(self.widget_8)
        self.label.setObjectName(u"label")

        self.gridLayout_11.addWidget(self.label, 0, 0, 1, 1)

        self.mass = PFloatLineEdit(self.widget_8)
        self.mass.setObjectName(u"mass")

        self.gridLayout_11.addWidget(self.mass, 0, 1, 1, 1)

        self.centerOfRotation = VectorWidget(self.widget_8)
        self.centerOfRotation.setObjectName(u"centerOfRotation")

        self.gridLayout_11.addWidget(self.centerOfRotation, 2, 1, 1, 1)

        self.label_8 = QLabel(self.widget_8)
        self.label_8.setObjectName(u"label_8")

        self.gridLayout_11.addWidget(self.label_8, 2, 0, 1, 1)

        self.centerOfMass = VectorWidget(self.widget_8)
        self.centerOfMass.setObjectName(u"centerOfMass")

        self.gridLayout_11.addWidget(self.centerOfMass, 1, 1, 1, 1)

        self.verticalSpacer_6 = QSpacerItem(20, 40, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.gridLayout_11.addItem(self.verticalSpacer_6, 3, 0, 1, 1)


        self.horizontalLayout.addWidget(self.widget_8)

        self.groupBox_6 = QGroupBox(self.groupBox)
        self.groupBox_6.setObjectName(u"groupBox_6")
        self.gridLayout_6 = QGridLayout(self.groupBox_6)
        self.gridLayout_6.setObjectName(u"gridLayout_6")
        self.moi22 = PFloatLineEdit(self.groupBox_6)
        self.moi22.setObjectName(u"moi22")

        self.gridLayout_6.addWidget(self.moi22, 5, 2, 1, 1)

        self.label_29 = QLabel(self.groupBox_6)
        self.label_29.setObjectName(u"label_29")

        self.gridLayout_6.addWidget(self.label_29, 2, 0, 1, 1)

        self.label_27 = QLabel(self.groupBox_6)
        self.label_27.setObjectName(u"label_27")

        self.gridLayout_6.addWidget(self.label_27, 0, 1, 1, 1)

        self.moi20 = PFloatLineEdit(self.groupBox_6)
        self.moi20.setObjectName(u"moi20")
        self.moi20.setEnabled(False)

        self.gridLayout_6.addWidget(self.moi20, 5, 0, 1, 1)

        self.label_33 = QLabel(self.groupBox_6)
        self.label_33.setObjectName(u"label_33")

        self.gridLayout_6.addWidget(self.label_33, 4, 1, 1, 1)

        self.label_30 = QLabel(self.groupBox_6)
        self.label_30.setObjectName(u"label_30")

        self.gridLayout_6.addWidget(self.label_30, 2, 1, 1, 1)

        self.label_26 = QLabel(self.groupBox_6)
        self.label_26.setObjectName(u"label_26")

        self.gridLayout_6.addWidget(self.label_26, 0, 0, 1, 1)

        self.moi02 = PFloatLineEdit(self.groupBox_6)
        self.moi02.setObjectName(u"moi02")
        self.moi02.setEnabled(False)

        self.gridLayout_6.addWidget(self.moi02, 1, 2, 1, 1)

        self.moi21 = PFloatLineEdit(self.groupBox_6)
        self.moi21.setObjectName(u"moi21")
        self.moi21.setEnabled(False)

        self.gridLayout_6.addWidget(self.moi21, 5, 1, 1, 1)

        self.moi12 = PFloatLineEdit(self.groupBox_6)
        self.moi12.setObjectName(u"moi12")
        self.moi12.setEnabled(False)

        self.gridLayout_6.addWidget(self.moi12, 3, 2, 1, 1)

        self.moi00 = PFloatLineEdit(self.groupBox_6)
        self.moi00.setObjectName(u"moi00")

        self.gridLayout_6.addWidget(self.moi00, 1, 0, 1, 1)

        self.label_28 = QLabel(self.groupBox_6)
        self.label_28.setObjectName(u"label_28")

        self.gridLayout_6.addWidget(self.label_28, 0, 2, 1, 1)

        self.moi01 = PFloatLineEdit(self.groupBox_6)
        self.moi01.setObjectName(u"moi01")
        self.moi01.setEnabled(False)

        self.gridLayout_6.addWidget(self.moi01, 1, 1, 1, 1)

        self.moi10 = PFloatLineEdit(self.groupBox_6)
        self.moi10.setObjectName(u"moi10")
        self.moi10.setEnabled(False)

        self.gridLayout_6.addWidget(self.moi10, 3, 0, 1, 1)

        self.label_31 = QLabel(self.groupBox_6)
        self.label_31.setObjectName(u"label_31")

        self.gridLayout_6.addWidget(self.label_31, 2, 2, 1, 1)

        self.moi11 = PFloatLineEdit(self.groupBox_6)
        self.moi11.setObjectName(u"moi11")

        self.gridLayout_6.addWidget(self.moi11, 3, 1, 1, 1)

        self.label_32 = QLabel(self.groupBox_6)
        self.label_32.setObjectName(u"label_32")

        self.gridLayout_6.addWidget(self.label_32, 4, 0, 1, 1)

        self.label_34 = QLabel(self.groupBox_6)
        self.label_34.setObjectName(u"label_34")

        self.gridLayout_6.addWidget(self.label_34, 4, 2, 1, 1)

        self.verticalSpacer_7 = QSpacerItem(20, 40, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.gridLayout_6.addItem(self.verticalSpacer_7, 6, 0, 1, 1)


        self.horizontalLayout.addWidget(self.groupBox_6)

        self.groupBox_2 = QGroupBox(self.groupBox)
        self.groupBox_2.setObjectName(u"groupBox_2")
        self.gridLayout_2 = QGridLayout(self.groupBox_2)
        self.gridLayout_2.setObjectName(u"gridLayout_2")
        self.ori21 = PFloatLineEdit(self.groupBox_2)
        self.ori21.setObjectName(u"ori21")

        self.gridLayout_2.addWidget(self.ori21, 2, 1, 1, 1)

        self.ori10 = PFloatLineEdit(self.groupBox_2)
        self.ori10.setObjectName(u"ori10")

        self.gridLayout_2.addWidget(self.ori10, 1, 0, 1, 1)

        self.ori12 = PFloatLineEdit(self.groupBox_2)
        self.ori12.setObjectName(u"ori12")

        self.gridLayout_2.addWidget(self.ori12, 1, 2, 1, 1)

        self.ori22 = PFloatLineEdit(self.groupBox_2)
        self.ori22.setObjectName(u"ori22")

        self.gridLayout_2.addWidget(self.ori22, 2, 2, 1, 1)

        self.ori11 = PFloatLineEdit(self.groupBox_2)
        self.ori11.setObjectName(u"ori11")

        self.gridLayout_2.addWidget(self.ori11, 1, 1, 1, 1)

        self.ori01 = PFloatLineEdit(self.groupBox_2)
        self.ori01.setObjectName(u"ori01")

        self.gridLayout_2.addWidget(self.ori01, 0, 1, 1, 1)

        self.ori02 = PFloatLineEdit(self.groupBox_2)
        self.ori02.setObjectName(u"ori02")

        self.gridLayout_2.addWidget(self.ori02, 0, 2, 1, 1)

        self.ori20 = PFloatLineEdit(self.groupBox_2)
        self.ori20.setObjectName(u"ori20")

        self.gridLayout_2.addWidget(self.ori20, 2, 0, 1, 1)

        self.ori00 = PFloatLineEdit(self.groupBox_2)
        self.ori00.setObjectName(u"ori00")

        self.gridLayout_2.addWidget(self.ori00, 0, 0, 1, 1)


        self.horizontalLayout.addWidget(self.groupBox_2)


        self.verticalLayout_7.addWidget(self.groupBox)

        self.groupBox_12 = QGroupBox(self.widget_13)
        self.groupBox_12.setObjectName(u"groupBox_12")
        self.horizontalLayout_3 = QHBoxLayout(self.groupBox_12)
        self.horizontalLayout_3.setObjectName(u"horizontalLayout_3")
        self.groupBox_3 = QGroupBox(self.groupBox_12)
        self.groupBox_3.setObjectName(u"groupBox_3")
        self.gridLayout_3 = QGridLayout(self.groupBox_3)
        self.gridLayout_3.setObjectName(u"gridLayout_3")
        self.translationalDirectionalRadio = QRadioButton(self.groupBox_3)
        self.translationalDirectionalRadio.setObjectName(u"translationalDirectionalRadio")

        self.gridLayout_3.addWidget(self.translationalDirectionalRadio, 2, 0, 1, 1)

        self.translationalFreeRadio = QRadioButton(self.groupBox_3)
        self.translationalFreeRadio.setObjectName(u"translationalFreeRadio")

        self.gridLayout_3.addWidget(self.translationalFreeRadio, 0, 0, 1, 1)

        self.normal = VectorWidget(self.groupBox_3)
        self.normal.setObjectName(u"normal")

        self.gridLayout_3.addWidget(self.normal, 3, 1, 1, 1)

        self.translationalFixedRadio = QRadioButton(self.groupBox_3)
        self.translationalFixedRadio.setObjectName(u"translationalFixedRadio")

        self.gridLayout_3.addWidget(self.translationalFixedRadio, 1, 0, 1, 1)

        self.translationalPlanarRadio = QRadioButton(self.groupBox_3)
        self.translationalPlanarRadio.setObjectName(u"translationalPlanarRadio")

        self.gridLayout_3.addWidget(self.translationalPlanarRadio, 3, 0, 1, 1)

        self.direction = VectorWidget(self.groupBox_3)
        self.direction.setObjectName(u"direction")

        self.gridLayout_3.addWidget(self.direction, 2, 1, 1, 1)

        self.verticalSpacer_2 = QSpacerItem(20, 40, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.gridLayout_3.addItem(self.verticalSpacer_2, 4, 0, 1, 1)


        self.horizontalLayout_3.addWidget(self.groupBox_3)

        self.groupBox_4 = QGroupBox(self.groupBox_12)
        self.groupBox_4.setObjectName(u"groupBox_4")
        self.gridLayout_4 = QGridLayout(self.groupBox_4)
        self.gridLayout_4.setObjectName(u"gridLayout_4")
        self.axis = VectorWidget(self.groupBox_4)
        self.axis.setObjectName(u"axis")

        self.gridLayout_4.addWidget(self.axis, 2, 1, 1, 1)

        self.rotationalFixedRadio = QRadioButton(self.groupBox_4)
        self.rotationalFixedRadio.setObjectName(u"rotationalFixedRadio")

        self.gridLayout_4.addWidget(self.rotationalFixedRadio, 1, 0, 1, 1)

        self.limitAngleGroup = QGroupBox(self.groupBox_4)
        self.limitAngleGroup.setObjectName(u"limitAngleGroup")
        self.limitAngleGroup.setCheckable(True)
        self.verticalLayout_6 = QVBoxLayout(self.limitAngleGroup)
        self.verticalLayout_6.setObjectName(u"verticalLayout_6")
        self.widget_2 = QWidget(self.limitAngleGroup)
        self.widget_2.setObjectName(u"widget_2")
        self.gridLayout = QGridLayout(self.widget_2)
        self.gridLayout.setObjectName(u"gridLayout")
        self.gridLayout.setContentsMargins(0, 0, 0, 0)
        self.label_25 = QLabel(self.widget_2)
        self.label_25.setObjectName(u"label_25")

        self.gridLayout.addWidget(self.label_25, 0, 0, 1, 1)

        self.counterclockwise = PFloatLineEdit(self.widget_2)
        self.counterclockwise.setObjectName(u"counterclockwise")

        self.gridLayout.addWidget(self.counterclockwise, 1, 1, 1, 1)

        self.clockwise = PFloatLineEdit(self.widget_2)
        self.clockwise.setObjectName(u"clockwise")

        self.gridLayout.addWidget(self.clockwise, 0, 1, 1, 1)

        self.label_24 = QLabel(self.widget_2)
        self.label_24.setObjectName(u"label_24")

        self.gridLayout.addWidget(self.label_24, 1, 0, 1, 1)


        self.verticalLayout_6.addWidget(self.widget_2)

        self.widget = QWidget(self.limitAngleGroup)
        self.widget.setObjectName(u"widget")
        self.verticalLayout_9 = QVBoxLayout(self.widget)
        self.verticalLayout_9.setObjectName(u"verticalLayout_9")
        self.verticalLayout_9.setContentsMargins(0, 0, 0, 0)
        self.groupBox_13 = QGroupBox(self.widget)
        self.groupBox_13.setObjectName(u"groupBox_13")
        self.verticalLayout_10 = QVBoxLayout(self.groupBox_13)
        self.verticalLayout_10.setObjectName(u"verticalLayout_10")
        self.useBoundaryOrientation = QCheckBox(self.groupBox_13)
        self.useBoundaryOrientation.setObjectName(u"useBoundaryOrientation")
        self.useBoundaryOrientation.setChecked(True)

        self.verticalLayout_10.addWidget(self.useBoundaryOrientation)

        self.privateOrientation = QWidget(self.groupBox_13)
        self.privateOrientation.setObjectName(u"privateOrientation")
        self.privateOrientation.setEnabled(False)
        self.gridLayout_5 = QGridLayout(self.privateOrientation)
        self.gridLayout_5.setObjectName(u"gridLayout_5")
        self.cori00 = PFloatLineEdit(self.privateOrientation)
        self.cori00.setObjectName(u"cori00")

        self.gridLayout_5.addWidget(self.cori00, 0, 0, 1, 1)

        self.cori01 = PFloatLineEdit(self.privateOrientation)
        self.cori01.setObjectName(u"cori01")

        self.gridLayout_5.addWidget(self.cori01, 0, 1, 1, 1)

        self.cori02 = PFloatLineEdit(self.privateOrientation)
        self.cori02.setObjectName(u"cori02")

        self.gridLayout_5.addWidget(self.cori02, 0, 2, 1, 1)

        self.cori10 = PFloatLineEdit(self.privateOrientation)
        self.cori10.setObjectName(u"cori10")

        self.gridLayout_5.addWidget(self.cori10, 1, 0, 1, 1)

        self.cori11 = PFloatLineEdit(self.privateOrientation)
        self.cori11.setObjectName(u"cori11")

        self.gridLayout_5.addWidget(self.cori11, 1, 1, 1, 1)

        self.cori12 = PFloatLineEdit(self.privateOrientation)
        self.cori12.setObjectName(u"cori12")

        self.gridLayout_5.addWidget(self.cori12, 1, 2, 1, 1)

        self.cori20 = PFloatLineEdit(self.privateOrientation)
        self.cori20.setObjectName(u"cori20")

        self.gridLayout_5.addWidget(self.cori20, 2, 0, 1, 1)

        self.cori21 = PFloatLineEdit(self.privateOrientation)
        self.cori21.setObjectName(u"cori21")

        self.gridLayout_5.addWidget(self.cori21, 2, 1, 1, 1)

        self.cori22 = PFloatLineEdit(self.privateOrientation)
        self.cori22.setObjectName(u"cori22")

        self.gridLayout_5.addWidget(self.cori22, 2, 2, 1, 1)


        self.verticalLayout_10.addWidget(self.privateOrientation)


        self.verticalLayout_9.addWidget(self.groupBox_13)


        self.verticalLayout_6.addWidget(self.widget)


        self.gridLayout_4.addWidget(self.limitAngleGroup, 3, 1, 1, 1)

        self.rotationalFreeRadio = QRadioButton(self.groupBox_4)
        self.rotationalFreeRadio.setObjectName(u"rotationalFreeRadio")

        self.gridLayout_4.addWidget(self.rotationalFreeRadio, 0, 0, 1, 1)

        self.rotationalAxisRadio = QRadioButton(self.groupBox_4)
        self.rotationalAxisRadio.setObjectName(u"rotationalAxisRadio")

        self.gridLayout_4.addWidget(self.rotationalAxisRadio, 2, 0, 1, 1)


        self.horizontalLayout_3.addWidget(self.groupBox_4)

        self.groupBox_11 = QGroupBox(self.groupBox_12)
        self.groupBox_11.setObjectName(u"groupBox_11")
        self.verticalLayout_4 = QVBoxLayout(self.groupBox_11)
        self.verticalLayout_4.setObjectName(u"verticalLayout_4")
        self.scrollArea = QScrollArea(self.groupBox_11)
        self.scrollArea.setObjectName(u"scrollArea")
        self.scrollArea.setMinimumSize(QSize(170, 0))
        self.scrollArea.setWidgetResizable(True)
        self.scrollAreaWidgetContents = QWidget()
        self.scrollAreaWidgetContents.setObjectName(u"scrollAreaWidgetContents")
        self.scrollAreaWidgetContents.setGeometry(QRect(0, 0, 228, 364))
        self.scrollArea.setWidget(self.scrollAreaWidgetContents)

        self.verticalLayout_4.addWidget(self.scrollArea)


        self.horizontalLayout_3.addWidget(self.groupBox_11)


        self.verticalLayout_7.addWidget(self.groupBox_12)


        self.horizontalLayout_8.addWidget(self.widget_13)

        self.widget_14 = QWidget(self.widget_12)
        self.widget_14.setObjectName(u"widget_14")
        self.verticalLayout_8 = QVBoxLayout(self.widget_14)
        self.verticalLayout_8.setObjectName(u"verticalLayout_8")
        self.verticalLayout_8.setContentsMargins(0, 0, 0, 0)
        self.groupBox_7 = QGroupBox(self.widget_14)
        self.groupBox_7.setObjectName(u"groupBox_7")
        self.verticalLayout_2 = QVBoxLayout(self.groupBox_7)
        self.verticalLayout_2.setObjectName(u"verticalLayout_2")
        self.widget_7 = QWidget(self.groupBox_7)
        self.widget_7.setObjectName(u"widget_7")
        self.horizontalLayout_7 = QHBoxLayout(self.widget_7)
        self.horizontalLayout_7.setObjectName(u"horizontalLayout_7")
        self.label_35 = QLabel(self.widget_7)
        self.label_35.setObjectName(u"label_35")

        self.horizontalLayout_7.addWidget(self.label_35)

        self.solverCombo = QComboBox(self.widget_7)
        self.solverCombo.setObjectName(u"solverCombo")

        self.horizontalLayout_7.addWidget(self.solverCombo)

        self.horizontalLayout_7.setStretch(1, 1)

        self.verticalLayout_2.addWidget(self.widget_7)

        self.solverStack = QStackedWidget(self.groupBox_7)
        self.solverStack.setObjectName(u"solverStack")
        self.page = QWidget()
        self.page.setObjectName(u"page")
        self.verticalLayout_3 = QVBoxLayout(self.page)
        self.verticalLayout_3.setObjectName(u"verticalLayout_3")
        self.verticalLayout_3.setContentsMargins(0, 0, 0, 0)
        self.groupBox_8 = QGroupBox(self.page)
        self.groupBox_8.setObjectName(u"groupBox_8")
        self.gridLayout_7 = QGridLayout(self.groupBox_8)
        self.gridLayout_7.setObjectName(u"gridLayout_7")
        self.label_37 = QLabel(self.groupBox_8)
        self.label_37.setObjectName(u"label_37")

        self.gridLayout_7.addWidget(self.label_37, 0, 0, 1, 1)

        self.velocityIntegrationCoefficient = PFloatLineEdit(self.groupBox_8)
        self.velocityIntegrationCoefficient.setObjectName(u"velocityIntegrationCoefficient")

        self.gridLayout_7.addWidget(self.velocityIntegrationCoefficient, 0, 1, 1, 1)

        self.label_36 = QLabel(self.groupBox_8)
        self.label_36.setObjectName(u"label_36")

        self.gridLayout_7.addWidget(self.label_36, 1, 0, 1, 1)

        self.positionIntegrationCoefficient = PFloatLineEdit(self.groupBox_8)
        self.positionIntegrationCoefficient.setObjectName(u"positionIntegrationCoefficient")

        self.gridLayout_7.addWidget(self.positionIntegrationCoefficient, 1, 1, 1, 1)


        self.verticalLayout_3.addWidget(self.groupBox_8)

        self.solverStack.addWidget(self.page)
        self.page_2 = QWidget()
        self.page_2.setObjectName(u"page_2")
        self.verticalLayout_5 = QVBoxLayout(self.page_2)
        self.verticalLayout_5.setObjectName(u"verticalLayout_5")
        self.verticalLayout_5.setContentsMargins(0, 0, 0, 0)
        self.groupBox_9 = QGroupBox(self.page_2)
        self.groupBox_9.setObjectName(u"groupBox_9")
        self.gridLayout_8 = QGridLayout(self.groupBox_9)
        self.gridLayout_8.setObjectName(u"gridLayout_8")
        self.label_38 = QLabel(self.groupBox_9)
        self.label_38.setObjectName(u"label_38")

        self.gridLayout_8.addWidget(self.label_38, 0, 0, 1, 1)

        self.offCenteringVelocityCoefficient = PFloatLineEdit(self.groupBox_9)
        self.offCenteringVelocityCoefficient.setObjectName(u"offCenteringVelocityCoefficient")

        self.gridLayout_8.addWidget(self.offCenteringVelocityCoefficient, 1, 1, 1, 1)

        self.offCenteringAccelerationCoefficient = PFloatLineEdit(self.groupBox_9)
        self.offCenteringAccelerationCoefficient.setObjectName(u"offCenteringAccelerationCoefficient")

        self.gridLayout_8.addWidget(self.offCenteringAccelerationCoefficient, 0, 1, 1, 1)

        self.label_39 = QLabel(self.groupBox_9)
        self.label_39.setObjectName(u"label_39")

        self.gridLayout_8.addWidget(self.label_39, 1, 0, 1, 1)


        self.verticalLayout_5.addWidget(self.groupBox_9)

        self.solverStack.addWidget(self.page_2)
        self.page_3 = QWidget()
        self.page_3.setObjectName(u"page_3")
        self.solverStack.addWidget(self.page_3)

        self.verticalLayout_2.addWidget(self.solverStack)


        self.verticalLayout_8.addWidget(self.groupBox_7)

        self.groupBox_10 = QGroupBox(self.widget_14)
        self.groupBox_10.setObjectName(u"groupBox_10")
        self.gridLayout_10 = QGridLayout(self.groupBox_10)
        self.gridLayout_10.setObjectName(u"gridLayout_10")
        self.accelerationDampingFactor = PFloatLineEdit(self.groupBox_10)
        self.accelerationDampingFactor.setObjectName(u"accelerationDampingFactor")

        self.gridLayout_10.addWidget(self.accelerationDampingFactor, 1, 1, 1, 1)

        self.accelerationRelaxationFactor = PFloatLineEdit(self.groupBox_10)
        self.accelerationRelaxationFactor.setObjectName(u"accelerationRelaxationFactor")

        self.gridLayout_10.addWidget(self.accelerationRelaxationFactor, 0, 1, 1, 1)

        self.label_40 = QLabel(self.groupBox_10)
        self.label_40.setObjectName(u"label_40")

        self.gridLayout_10.addWidget(self.label_40, 0, 0, 1, 1)

        self.label_41 = QLabel(self.groupBox_10)
        self.label_41.setObjectName(u"label_41")

        self.gridLayout_10.addWidget(self.label_41, 1, 0, 1, 1)


        self.verticalLayout_8.addWidget(self.groupBox_10)

        self.verticalSpacer_5 = QSpacerItem(20, 40, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.verticalLayout_8.addItem(self.verticalSpacer_5)

        self.verticalLayout_8.setStretch(2, 1)

        self.horizontalLayout_8.addWidget(self.widget_14)


        self.verticalLayout.addWidget(self.widget_12)

        self.verticalSpacer = QSpacerItem(20, 40, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.verticalLayout.addItem(self.verticalSpacer)

        self.widget_10 = QWidget(RigidBodyMotionDialog)
        self.widget_10.setObjectName(u"widget_10")
        self.horizontalLayout_10 = QHBoxLayout(self.widget_10)
        self.horizontalLayout_10.setObjectName(u"horizontalLayout_10")
        self.horizontalSpacer_2 = QSpacerItem(701, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.horizontalLayout_10.addItem(self.horizontalSpacer_2)

        self.okButton = QPushButton(self.widget_10)
        self.okButton.setObjectName(u"okButton")

        self.horizontalLayout_10.addWidget(self.okButton)

        self.cancelButton = QPushButton(self.widget_10)
        self.cancelButton.setObjectName(u"cancelButton")

        self.horizontalLayout_10.addWidget(self.cancelButton)


        self.verticalLayout.addWidget(self.widget_10)


        self.retranslateUi(RigidBodyMotionDialog)

        self.solverStack.setCurrentIndex(0)


        QMetaObject.connectSlotsByName(RigidBodyMotionDialog)
    # setupUi

    def retranslateUi(self, RigidBodyMotionDialog):
        RigidBodyMotionDialog.setWindowTitle(QCoreApplication.translate("RigidBodyMotionDialog", u"Dialog", None))
        self.groupBox.setTitle(QCoreApplication.translate("RigidBodyMotionDialog", u"Mass Properties", None))
        self.label_42.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Center of Mass (m)", None))
        self.label.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Mass (kg)", None))
        self.label_8.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Center of Rotation (m)", None))
        self.groupBox_6.setTitle(QCoreApplication.translate("RigidBodyMotionDialog", u"Moment of Inertia Tensor (kg\u2022m2)", None))
        self.label_29.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Iyx", None))
        self.label_27.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Ixy", None))
        self.label_33.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Izy", None))
        self.label_30.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Iyy", None))
        self.label_26.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Ixx", None))
        self.label_28.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Ixz", None))
        self.label_31.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Iyz", None))
        self.label_32.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Izx", None))
        self.label_34.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Izz", None))
        self.groupBox_2.setTitle(QCoreApplication.translate("RigidBodyMotionDialog", u"Orientation (Rotation Tensor)", None))
        self.groupBox_12.setTitle(QCoreApplication.translate("RigidBodyMotionDialog", u"Constraints and Restraints", None))
        self.groupBox_3.setTitle(QCoreApplication.translate("RigidBodyMotionDialog", u"Translational Constraint", None))
        self.translationalDirectionalRadio.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Directional", None))
        self.translationalFreeRadio.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Free", None))
        self.translationalFixedRadio.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Fixed", None))
        self.translationalPlanarRadio.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Planar", None))
        self.groupBox_4.setTitle(QCoreApplication.translate("RigidBodyMotionDialog", u"Rotational Constraint", None))
        self.rotationalFixedRadio.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Fixed", None))
        self.limitAngleGroup.setTitle(QCoreApplication.translate("RigidBodyMotionDialog", u"Limit Angle (deg)", None))
        self.label_25.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Clockwise", None))
        self.label_24.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Counterclockwise", None))
        self.groupBox_13.setTitle(QCoreApplication.translate("RigidBodyMotionDialog", u"Orientation (Rotation Tensor)", None))
        self.useBoundaryOrientation.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Use the Orientation of the boundary", None))
        self.rotationalFreeRadio.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Free", None))
        self.rotationalAxisRadio.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Axis", None))
        self.groupBox_11.setTitle(QCoreApplication.translate("RigidBodyMotionDialog", u"Restraints", None))
        self.groupBox_7.setTitle(QCoreApplication.translate("RigidBodyMotionDialog", u"Solver", None))
        self.label_35.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Solver:", None))
        self.groupBox_8.setTitle(QCoreApplication.translate("RigidBodyMotionDialog", u"Integration Coefficient", None))
        self.label_37.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"For Velocity", None))
        self.label_36.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"For Position & Orientation", None))
        self.groupBox_9.setTitle(QCoreApplication.translate("RigidBodyMotionDialog", u"Off-centering Coefficient", None))
        self.label_38.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Acceleration", None))
        self.label_39.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Velocity", None))
        self.groupBox_10.setTitle(QCoreApplication.translate("RigidBodyMotionDialog", u"Acceleration Factors", None))
        self.label_40.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Relaxation", None))
        self.label_41.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Damping", None))
        self.okButton.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Ok", None))
        self.cancelButton.setText(QCoreApplication.translate("RigidBodyMotionDialog", u"Cancel", None))
    # retranslateUi

