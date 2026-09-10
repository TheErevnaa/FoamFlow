# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'solver_environment_widget.ui'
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
from PySide6.QtWidgets import (QApplication, QComboBox, QFormLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QSizePolicy, QSpacerItem, QVBoxLayout, QWidget)

class Ui_SolverEnvironmentWidget(object):
    def setupUi(self, SolverEnvironmentWidget):
        if not SolverEnvironmentWidget.objectName():
            SolverEnvironmentWidget.setObjectName(u"SolverEnvironmentWidget")
        SolverEnvironmentWidget.resize(550, 350)
        self.verticalLayout = QVBoxLayout(SolverEnvironmentWidget)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.backendGroup = QGroupBox(SolverEnvironmentWidget)
        self.backendGroup.setObjectName(u"backendGroup")
        self.backendFormLayout = QFormLayout(self.backendGroup)
        self.backendFormLayout.setObjectName(u"backendFormLayout")
        self.backendLabel = QLabel(self.backendGroup)
        self.backendLabel.setObjectName(u"backendLabel")

        self.backendFormLayout.setWidget(0, QFormLayout.ItemRole.LabelRole, self.backendLabel)

        self.solverBackendCombo = QComboBox(self.backendGroup)
        self.solverBackendCombo.setObjectName(u"solverBackendCombo")

        self.backendFormLayout.setWidget(0, QFormLayout.ItemRole.FieldRole, self.solverBackendCombo)


        self.verticalLayout.addWidget(self.backendGroup)

        self.v13Group = QGroupBox(SolverEnvironmentWidget)
        self.v13Group.setObjectName(u"v13Group")
        self.v13FormLayout = QFormLayout(self.v13Group)
        self.v13FormLayout.setObjectName(u"v13FormLayout")
        self.execModeLabel = QLabel(self.v13Group)
        self.execModeLabel.setObjectName(u"execModeLabel")

        self.v13FormLayout.setWidget(0, QFormLayout.ItemRole.LabelRole, self.execModeLabel)

        self.executionModeCombo = QComboBox(self.v13Group)
        self.executionModeCombo.setObjectName(u"executionModeCombo")

        self.v13FormLayout.setWidget(0, QFormLayout.ItemRole.FieldRole, self.executionModeCombo)

        self.wslModeLabel = QLabel(self.v13Group)
        self.wslModeLabel.setObjectName(u"wslModeLabel")

        self.v13FormLayout.setWidget(1, QFormLayout.ItemRole.LabelRole, self.wslModeLabel)

        self.wslModeCombo = QComboBox(self.v13Group)
        self.wslModeCombo.setObjectName(u"wslModeCombo")

        self.v13FormLayout.setWidget(1, QFormLayout.ItemRole.FieldRole, self.wslModeCombo)

        self.wslDistroLabel = QLabel(self.v13Group)
        self.wslDistroLabel.setObjectName(u"wslDistroLabel")

        self.v13FormLayout.setWidget(2, QFormLayout.ItemRole.LabelRole, self.wslDistroLabel)

        self.wslDistroCombo = QComboBox(self.v13Group)
        self.wslDistroCombo.setObjectName(u"wslDistroCombo")

        self.v13FormLayout.setWidget(2, QFormLayout.ItemRole.FieldRole, self.wslDistroCombo)

        self.wslUserLabel = QLabel(self.v13Group)
        self.wslUserLabel.setObjectName(u"wslUserLabel")

        self.v13FormLayout.setWidget(3, QFormLayout.ItemRole.LabelRole, self.wslUserLabel)

        self.wslUserEdit = QLineEdit(self.v13Group)
        self.wslUserEdit.setObjectName(u"wslUserEdit")

        self.v13FormLayout.setWidget(3, QFormLayout.ItemRole.FieldRole, self.wslUserEdit)

        self.bashrcLabel = QLabel(self.v13Group)
        self.bashrcLabel.setObjectName(u"bashrcLabel")

        self.v13FormLayout.setWidget(4, QFormLayout.ItemRole.LabelRole, self.bashrcLabel)

        self.bashrcEdit = QLineEdit(self.v13Group)
        self.bashrcEdit.setObjectName(u"bashrcEdit")

        self.v13FormLayout.setWidget(4, QFormLayout.ItemRole.FieldRole, self.bashrcEdit)

        self.installPathLabel = QLabel(self.v13Group)
        self.installPathLabel.setObjectName(u"installPathLabel")

        self.v13FormLayout.setWidget(5, QFormLayout.ItemRole.LabelRole, self.installPathLabel)

        self.installPathEdit = QLineEdit(self.v13Group)
        self.installPathEdit.setObjectName(u"installPathEdit")

        self.v13FormLayout.setWidget(5, QFormLayout.ItemRole.FieldRole, self.installPathEdit)

        self.containerEngineLabel = QLabel(self.v13Group)
        self.containerEngineLabel.setObjectName(u"containerEngineLabel")

        self.v13FormLayout.setWidget(6, QFormLayout.ItemRole.LabelRole, self.containerEngineLabel)

        self.containerEngineCombo = QComboBox(self.v13Group)
        self.containerEngineCombo.setObjectName(u"containerEngineCombo")

        self.v13FormLayout.setWidget(6, QFormLayout.ItemRole.FieldRole, self.containerEngineCombo)

        self.containerImageLabel = QLabel(self.v13Group)
        self.containerImageLabel.setObjectName(u"containerImageLabel")

        self.v13FormLayout.setWidget(7, QFormLayout.ItemRole.LabelRole, self.containerImageLabel)

        self.containerImageEdit = QLineEdit(self.v13Group)
        self.containerImageEdit.setObjectName(u"containerImageEdit")

        self.v13FormLayout.setWidget(7, QFormLayout.ItemRole.FieldRole, self.containerImageEdit)


        self.verticalLayout.addWidget(self.v13Group)

        self.validationLayout = QHBoxLayout()
        self.validationLayout.setObjectName(u"validationLayout")
        self.validateButton = QPushButton(SolverEnvironmentWidget)
        self.validateButton.setObjectName(u"validateButton")

        self.validationLayout.addWidget(self.validateButton)

        self.statusLabel = QLabel(SolverEnvironmentWidget)
        self.statusLabel.setObjectName(u"statusLabel")

        self.validationLayout.addWidget(self.statusLabel)

        self.horizontalSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.validationLayout.addItem(self.horizontalSpacer)


        self.verticalLayout.addLayout(self.validationLayout)

        self.verticalSpacer = QSpacerItem(20, 40, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.verticalLayout.addItem(self.verticalSpacer)


        self.retranslateUi(SolverEnvironmentWidget)

        QMetaObject.connectSlotsByName(SolverEnvironmentWidget)
    # setupUi

    def retranslateUi(self, SolverEnvironmentWidget):
        SolverEnvironmentWidget.setWindowTitle(QCoreApplication.translate("SolverEnvironmentWidget", u"Solver Environment Settings", None))
        self.backendGroup.setTitle(QCoreApplication.translate("SolverEnvironmentWidget", u"Solver Backend", None))
        self.backendLabel.setText(QCoreApplication.translate("SolverEnvironmentWidget", u"Select Backend", None))
        self.v13Group.setTitle(QCoreApplication.translate("SolverEnvironmentWidget", u"OpenFOAM v13 Environment Configuration", None))
        self.execModeLabel.setText(QCoreApplication.translate("SolverEnvironmentWidget", u"Execution Mode", None))
        self.wslModeLabel.setText(QCoreApplication.translate("SolverEnvironmentWidget", u"WSL Environment Mode", None))
        self.wslDistroLabel.setText(QCoreApplication.translate("SolverEnvironmentWidget", u"WSL Distro", None))
        self.wslUserLabel.setText(QCoreApplication.translate("SolverEnvironmentWidget", u"WSL User", None))
        self.bashrcLabel.setText(QCoreApplication.translate("SolverEnvironmentWidget", u"Bashrc File Path", None))
        self.installPathLabel.setText(QCoreApplication.translate("SolverEnvironmentWidget", u"Install Path", None))
        self.containerEngineLabel.setText(QCoreApplication.translate("SolverEnvironmentWidget", u"Container Engine", None))
        self.containerImageLabel.setText(QCoreApplication.translate("SolverEnvironmentWidget", u"Container Image", None))
        self.validateButton.setText(QCoreApplication.translate("SolverEnvironmentWidget", u"Validate Environment", None))
        self.statusLabel.setText(QCoreApplication.translate("SolverEnvironmentWidget", u"Not Validated", None))
    # retranslateUi

