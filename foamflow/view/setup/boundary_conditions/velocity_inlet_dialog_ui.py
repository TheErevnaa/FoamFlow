# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'velocity_inlet_dialog.ui'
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
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QFormLayout,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QSizePolicy, QSpacerItem, QVBoxLayout,
    QWidget)

from foamflow.view.widgets.vector_widget import VectorWidget
from widgets.python_combo_box import PythonComboBox

class Ui_VelocityInletDialog(object):
    def setupUi(self, VelocityInletDialog):
        if not VelocityInletDialog.objectName():
            VelocityInletDialog.setObjectName(u"VelocityInletDialog")
        VelocityInletDialog.resize(420, 660)
        VelocityInletDialog.setMinimumSize(QSize(420, 0))
        self.verticalLayout_3 = QVBoxLayout(VelocityInletDialog)
        self.verticalLayout_3.setObjectName(u"verticalLayout_3")
        self.dialogContents = QWidget(VelocityInletDialog)
        self.dialogContents.setObjectName(u"dialogContents")
        self.verticalLayout_4 = QVBoxLayout(self.dialogContents)
        self.verticalLayout_4.setObjectName(u"verticalLayout_4")
        self.verticalLayout_4.setContentsMargins(0, 0, 0, 0)
        self.velocity = QGroupBox(self.dialogContents)
        self.velocity.setObjectName(u"velocity")
        self.verticalLayout_2 = QVBoxLayout(self.velocity)
        self.verticalLayout_2.setObjectName(u"verticalLayout_2")
        self.verticalLayout_2.setContentsMargins(9, 9, 9, 9)
        self.velocitySettingsType = QWidget(self.velocity)
        self.velocitySettingsType.setObjectName(u"velocitySettingsType")
        self.formLayout = QFormLayout(self.velocitySettingsType)
        self.formLayout.setObjectName(u"formLayout")
        self.formLayout.setContentsMargins(0, 0, 0, 0)
        self.label = QLabel(self.velocitySettingsType)
        self.label.setObjectName(u"label")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.LabelRole, self.label)

        self.velocitySpecificationMethod = QComboBox(self.velocitySettingsType)
        self.velocitySpecificationMethod.setObjectName(u"velocitySpecificationMethod")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.FieldRole, self.velocitySpecificationMethod)

        self.label_2 = QLabel(self.velocitySettingsType)
        self.label_2.setObjectName(u"label_2")

        self.formLayout.setWidget(2, QFormLayout.ItemRole.LabelRole, self.label_2)

        self.velocityProfileType = QComboBox(self.velocitySettingsType)
        self.velocityProfileType.setObjectName(u"velocityProfileType")

        self.formLayout.setWidget(2, QFormLayout.ItemRole.FieldRole, self.velocityProfileType)

        self.label_9 = QLabel(self.velocitySettingsType)
        self.label_9.setObjectName(u"label_9")

        self.formLayout.setWidget(1, QFormLayout.ItemRole.LabelRole, self.label_9)

        self.coordinateSystem = PythonComboBox(self.velocitySettingsType)
        self.coordinateSystem.setObjectName(u"coordinateSystem")

        self.formLayout.setWidget(1, QFormLayout.ItemRole.FieldRole, self.coordinateSystem)


        self.verticalLayout_2.addWidget(self.velocitySettingsType)

        self.componentConstant = QWidget(self.velocity)
        self.componentConstant.setObjectName(u"componentConstant")
        self.formLayout_2 = QFormLayout(self.componentConstant)
        self.formLayout_2.setObjectName(u"formLayout_2")
        self.label_3 = QLabel(self.componentConstant)
        self.label_3.setObjectName(u"label_3")

        self.formLayout_2.setWidget(0, QFormLayout.ItemRole.LabelRole, self.label_3)

        self.xVelocity = QLineEdit(self.componentConstant)
        self.xVelocity.setObjectName(u"xVelocity")

        self.formLayout_2.setWidget(0, QFormLayout.ItemRole.FieldRole, self.xVelocity)

        self.label_4 = QLabel(self.componentConstant)
        self.label_4.setObjectName(u"label_4")

        self.formLayout_2.setWidget(1, QFormLayout.ItemRole.LabelRole, self.label_4)

        self.yVelocity = QLineEdit(self.componentConstant)
        self.yVelocity.setObjectName(u"yVelocity")

        self.formLayout_2.setWidget(1, QFormLayout.ItemRole.FieldRole, self.yVelocity)

        self.label_5 = QLabel(self.componentConstant)
        self.label_5.setObjectName(u"label_5")

        self.formLayout_2.setWidget(2, QFormLayout.ItemRole.LabelRole, self.label_5)

        self.zVelocity = QLineEdit(self.componentConstant)
        self.zVelocity.setObjectName(u"zVelocity")

        self.formLayout_2.setWidget(2, QFormLayout.ItemRole.FieldRole, self.zVelocity)


        self.verticalLayout_2.addWidget(self.componentConstant)

        self.magnitudeConsant = QWidget(self.velocity)
        self.magnitudeConsant.setObjectName(u"magnitudeConsant")
        self.formLayout_3 = QFormLayout(self.magnitudeConsant)
        self.formLayout_3.setObjectName(u"formLayout_3")
        self.label_6 = QLabel(self.magnitudeConsant)
        self.label_6.setObjectName(u"label_6")

        self.formLayout_3.setWidget(1, QFormLayout.ItemRole.LabelRole, self.label_6)

        self.velocityMagnitude = QLineEdit(self.magnitudeConsant)
        self.velocityMagnitude.setObjectName(u"velocityMagnitude")

        self.formLayout_3.setWidget(1, QFormLayout.ItemRole.FieldRole, self.velocityMagnitude)


        self.verticalLayout_2.addWidget(self.magnitudeConsant)

        self.spatialDistribution = QWidget(self.velocity)
        self.spatialDistribution.setObjectName(u"spatialDistribution")
        self.horizontalLayout = QHBoxLayout(self.spatialDistribution)
        self.horizontalLayout.setObjectName(u"horizontalLayout")
        self.label_7 = QLabel(self.spatialDistribution)
        self.label_7.setObjectName(u"label_7")
        sizePolicy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        sizePolicy.setHorizontalStretch(0)
        sizePolicy.setVerticalStretch(0)
        sizePolicy.setHeightForWidth(self.label_7.sizePolicy().hasHeightForWidth())
        self.label_7.setSizePolicy(sizePolicy)

        self.horizontalLayout.addWidget(self.label_7)

        self.spatialDistributionEdit = QPushButton(self.spatialDistribution)
        self.spatialDistributionEdit.setObjectName(u"spatialDistributionEdit")

        self.horizontalLayout.addWidget(self.spatialDistributionEdit)


        self.verticalLayout_2.addWidget(self.spatialDistribution)

        self.cartesianTemporalDistribution = QWidget(self.velocity)
        self.cartesianTemporalDistribution.setObjectName(u"cartesianTemporalDistribution")
        sizePolicy1 = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        sizePolicy1.setHorizontalStretch(0)
        sizePolicy1.setVerticalStretch(0)
        sizePolicy1.setHeightForWidth(self.cartesianTemporalDistribution.sizePolicy().hasHeightForWidth())
        self.cartesianTemporalDistribution.setSizePolicy(sizePolicy1)
        self.verticalLayout = QVBoxLayout(self.cartesianTemporalDistribution)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.widget_3 = QWidget(self.cartesianTemporalDistribution)
        self.widget_3.setObjectName(u"widget_3")
        self.horizontalLayout_2 = QHBoxLayout(self.widget_3)
        self.horizontalLayout_2.setObjectName(u"horizontalLayout_2")
        self.horizontalLayout_2.setContentsMargins(0, 0, 0, 9)
        self.label_8 = QLabel(self.widget_3)
        self.label_8.setObjectName(u"label_8")
        sizePolicy.setHeightForWidth(self.label_8.sizePolicy().hasHeightForWidth())
        self.label_8.setSizePolicy(sizePolicy)

        self.horizontalLayout_2.addWidget(self.label_8)

        self.piecewiseLinearEdit = QPushButton(self.widget_3)
        self.piecewiseLinearEdit.setObjectName(u"piecewiseLinearEdit")

        self.horizontalLayout_2.addWidget(self.piecewiseLinearEdit)


        self.verticalLayout.addWidget(self.widget_3)


        self.verticalLayout_2.addWidget(self.cartesianTemporalDistribution)

        self.localCylindricalConstant = QWidget(self.velocity)
        self.localCylindricalConstant.setObjectName(u"localCylindricalConstant")
        self.formLayout_4 = QFormLayout(self.localCylindricalConstant)
        self.formLayout_4.setObjectName(u"formLayout_4")
        self.label_10 = QLabel(self.localCylindricalConstant)
        self.label_10.setObjectName(u"label_10")

        self.formLayout_4.setWidget(0, QFormLayout.ItemRole.LabelRole, self.label_10)

        self.axialVelocity = QLineEdit(self.localCylindricalConstant)
        self.axialVelocity.setObjectName(u"axialVelocity")

        self.formLayout_4.setWidget(0, QFormLayout.ItemRole.FieldRole, self.axialVelocity)

        self.label_11 = QLabel(self.localCylindricalConstant)
        self.label_11.setObjectName(u"label_11")

        self.formLayout_4.setWidget(1, QFormLayout.ItemRole.LabelRole, self.label_11)

        self.radialVelocity = QLineEdit(self.localCylindricalConstant)
        self.radialVelocity.setObjectName(u"radialVelocity")

        self.formLayout_4.setWidget(1, QFormLayout.ItemRole.FieldRole, self.radialVelocity)

        self.label_12 = QLabel(self.localCylindricalConstant)
        self.label_12.setObjectName(u"label_12")

        self.formLayout_4.setWidget(2, QFormLayout.ItemRole.LabelRole, self.label_12)

        self.angularSpeed = QLineEdit(self.localCylindricalConstant)
        self.angularSpeed.setObjectName(u"angularSpeed")

        self.formLayout_4.setWidget(2, QFormLayout.ItemRole.FieldRole, self.angularSpeed)


        self.verticalLayout_2.addWidget(self.localCylindricalConstant)

        self.localCylindricalTemporalDistribution = QWidget(self.velocity)
        self.localCylindricalTemporalDistribution.setObjectName(u"localCylindricalTemporalDistribution")
        sizePolicy1.setHeightForWidth(self.localCylindricalTemporalDistribution.sizePolicy().hasHeightForWidth())
        self.localCylindricalTemporalDistribution.setSizePolicy(sizePolicy1)
        self.verticalLayout_5 = QVBoxLayout(self.localCylindricalTemporalDistribution)
        self.verticalLayout_5.setObjectName(u"verticalLayout_5")
        self.widget_5 = QWidget(self.localCylindricalTemporalDistribution)
        self.widget_5.setObjectName(u"widget_5")
        self.horizontalLayout_4 = QHBoxLayout(self.widget_5)
        self.horizontalLayout_4.setObjectName(u"horizontalLayout_4")
        self.horizontalLayout_4.setContentsMargins(0, 0, 0, 9)
        self.label_13 = QLabel(self.widget_5)
        self.label_13.setObjectName(u"label_13")
        sizePolicy.setHeightForWidth(self.label_13.sizePolicy().hasHeightForWidth())
        self.label_13.setSizePolicy(sizePolicy)

        self.horizontalLayout_4.addWidget(self.label_13)

        self.velocityComponentsEdit = QPushButton(self.widget_5)
        self.velocityComponentsEdit.setObjectName(u"velocityComponentsEdit")

        self.horizontalLayout_4.addWidget(self.velocityComponentsEdit)


        self.verticalLayout_5.addWidget(self.widget_5)


        self.verticalLayout_2.addWidget(self.localCylindricalTemporalDistribution)

        self.localCylindrical = QWidget(self.velocity)
        self.localCylindrical.setObjectName(u"localCylindrical")
        self.formLayout_5 = QFormLayout(self.localCylindrical)
        self.formLayout_5.setObjectName(u"formLayout_5")
        self.label_14 = QLabel(self.localCylindrical)
        self.label_14.setObjectName(u"label_14")

        self.formLayout_5.setWidget(0, QFormLayout.ItemRole.LabelRole, self.label_14)

        self.label_15 = QLabel(self.localCylindrical)
        self.label_15.setObjectName(u"label_15")

        self.formLayout_5.setWidget(1, QFormLayout.ItemRole.LabelRole, self.label_15)

        self.axisOrigin = VectorWidget(self.localCylindrical)
        self.axisOrigin.setObjectName(u"axisOrigin")

        self.formLayout_5.setWidget(0, QFormLayout.ItemRole.FieldRole, self.axisOrigin)

        self.axisDirection = VectorWidget(self.localCylindrical)
        self.axisDirection.setObjectName(u"axisDirection")

        self.formLayout_5.setWidget(1, QFormLayout.ItemRole.FieldRole, self.axisDirection)


        self.verticalLayout_2.addWidget(self.localCylindrical)


        self.verticalLayout_4.addWidget(self.velocity)


        self.verticalLayout_3.addWidget(self.dialogContents)

        self.widget_4 = QWidget(VelocityInletDialog)
        self.widget_4.setObjectName(u"widget_4")
        self.horizontalLayout_3 = QHBoxLayout(self.widget_4)
        self.horizontalLayout_3.setObjectName(u"horizontalLayout_3")
        self.horizontalLayout_3.setContentsMargins(-1, -1, 0, -1)
        self.horizontalSpacer_2 = QSpacerItem(208, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.horizontalLayout_3.addItem(self.horizontalSpacer_2)

        self.ok = QPushButton(self.widget_4)
        self.ok.setObjectName(u"ok")

        self.horizontalLayout_3.addWidget(self.ok)

        self.cancel = QPushButton(self.widget_4)
        self.cancel.setObjectName(u"cancel")

        self.horizontalLayout_3.addWidget(self.cancel)


        self.verticalLayout_3.addWidget(self.widget_4)


        self.retranslateUi(VelocityInletDialog)
        self.cancel.clicked.connect(VelocityInletDialog.reject)

        QMetaObject.connectSlotsByName(VelocityInletDialog)
    # setupUi

    def retranslateUi(self, VelocityInletDialog):
        VelocityInletDialog.setWindowTitle(QCoreApplication.translate("VelocityInletDialog", u"Velocity Inlet Boundary Condition", None))
        self.velocity.setTitle(QCoreApplication.translate("VelocityInletDialog", u"Velocity", None))
        self.label.setText(QCoreApplication.translate("VelocityInletDialog", u"Velocity Specification Method", None))
        self.label_2.setText(QCoreApplication.translate("VelocityInletDialog", u"Profile Type", None))
        self.label_9.setText(QCoreApplication.translate("VelocityInletDialog", u"Coordinate System", None))
        self.label_3.setText(QCoreApplication.translate("VelocityInletDialog", u"X-Velocity, Ux (m/s)", None))
        self.label_4.setText(QCoreApplication.translate("VelocityInletDialog", u"Y-Velocity, Uy (m/s)", None))
        self.label_5.setText(QCoreApplication.translate("VelocityInletDialog", u"Z-Velocity, Uz (m/s)", None))
        self.label_6.setText(QCoreApplication.translate("VelocityInletDialog", u"Velocity Magnitude (m/s)", None))
        self.label_7.setText(QCoreApplication.translate("VelocityInletDialog", u"Spatia Distibution", None))
        self.spatialDistributionEdit.setText(QCoreApplication.translate("VelocityInletDialog", u"Show/Edit", None))
        self.label_8.setText(QCoreApplication.translate("VelocityInletDialog", u"Piecewise Linear", None))
        self.piecewiseLinearEdit.setText(QCoreApplication.translate("VelocityInletDialog", u"Show/Edit", None))
        self.label_10.setText(QCoreApplication.translate("VelocityInletDialog", u"Axial Velocity (m/s)", None))
        self.label_11.setText(QCoreApplication.translate("VelocityInletDialog", u"Radial Velocity (m/s)", None))
        self.label_12.setText(QCoreApplication.translate("VelocityInletDialog", u"Angular Speed, \u03c9 (rpm)", None))
        self.label_13.setText(QCoreApplication.translate("VelocityInletDialog", u"Velocity Components", None))
        self.velocityComponentsEdit.setText(QCoreApplication.translate("VelocityInletDialog", u"Show/Edit", None))
        self.label_14.setText(QCoreApplication.translate("VelocityInletDialog", u"Axis Origin", None))
        self.label_15.setText(QCoreApplication.translate("VelocityInletDialog", u"Axis Direction", None))
        self.ok.setText(QCoreApplication.translate("VelocityInletDialog", u"OK", None))
        self.cancel.setText(QCoreApplication.translate("VelocityInletDialog", u"Cancel", None))
    # retranslateUi

