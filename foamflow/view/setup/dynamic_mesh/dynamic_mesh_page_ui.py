# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'dynamic_mesh_page.ui'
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
from PySide6.QtWidgets import (QAbstractScrollArea, QApplication, QFormLayout, QFrame,
    QGridLayout, QGroupBox, QHBoxLayout, QLabel,
    QListWidget, QListWidgetItem, QPushButton, QScrollArea,
    QSizePolicy, QSpacerItem, QStackedWidget, QVBoxLayout,
    QWidget)

from widgets.content_sized_list_widget import ContentSizedListWidget
from widgets.pfloat_line_edit import PFloatLineEdit
from widgets.python_combo_box import PythonComboBox

class Ui_DynamicMeshPage(object):
    def setupUi(self, DynamicMeshPage):
        if not DynamicMeshPage.objectName():
            DynamicMeshPage.setObjectName(u"DynamicMeshPage")
        DynamicMeshPage.resize(304, 572)
        self.mainLayout = QVBoxLayout(DynamicMeshPage)
        self.mainLayout.setObjectName(u"mainLayout")
        self.title = QLabel(DynamicMeshPage)
        self.title.setObjectName(u"title")
        self.title.setMinimumSize(QSize(0, 24))
        font = QFont()
        font.setPointSize(12)
        font.setBold(True)
        self.title.setFont(font)

        self.mainLayout.addWidget(self.title)

        self.line = QFrame(DynamicMeshPage)
        self.line.setObjectName(u"line")
        self.line.setFrameShape(QFrame.Shape.HLine)
        self.line.setFrameShadow(QFrame.Shadow.Sunken)

        self.mainLayout.addWidget(self.line)

        self.typeWidget = QWidget(DynamicMeshPage)
        self.typeWidget.setObjectName(u"typeWidget")
        self.typeLayout = QHBoxLayout(self.typeWidget)
        self.typeLayout.setObjectName(u"typeLayout")
        self.typeTextLabel = QLabel(self.typeWidget)
        self.typeTextLabel.setObjectName(u"typeTextLabel")

        self.typeLayout.addWidget(self.typeTextLabel)

        self.motionTypeLabel = QLabel(self.typeWidget)
        self.motionTypeLabel.setObjectName(u"motionTypeLabel")
        self.motionTypeLabel.setStyleSheet(u"font-weight:bold")

        self.typeLayout.addWidget(self.motionTypeLabel)

        self.changeTypeButton = QPushButton(self.typeWidget)
        self.changeTypeButton.setObjectName(u"changeTypeButton")

        self.typeLayout.addWidget(self.changeTypeButton)

        self.typeSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.typeLayout.addItem(self.typeSpacer)


        self.mainLayout.addWidget(self.typeWidget)

        self.stack = QStackedWidget(DynamicMeshPage)
        self.stack.setObjectName(u"stack")
        self.nonePage = QWidget()
        self.nonePage.setObjectName(u"nonePage")
        self.stack.addWidget(self.nonePage)
        self.movingCellZonePage = QWidget()
        self.movingCellZonePage.setObjectName(u"movingCellZonePage")
        self.mczLayout = QVBoxLayout(self.movingCellZonePage)
        self.mczLayout.setObjectName(u"mczLayout")
        self.mczLayout.setContentsMargins(0, 0, 0, 0)
        self.mdGroup = QGroupBox(self.movingCellZonePage)
        self.mdGroup.setObjectName(u"mdGroup")
        self.mdGroupLayout = QVBoxLayout(self.mdGroup)
        self.mdGroupLayout.setObjectName(u"mdGroupLayout")
        self.mdList = QListWidget(self.mdGroup)
        self.mdList.setObjectName(u"mdList")
        self.mdList.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

        self.mdGroupLayout.addWidget(self.mdList)

        self.addMdWidget = QWidget(self.mdGroup)
        self.addMdWidget.setObjectName(u"addMdWidget")
        self.addMdLayout = QHBoxLayout(self.addMdWidget)
        self.addMdLayout.setObjectName(u"addMdLayout")
        self.addMdButton = QPushButton(self.addMdWidget)
        self.addMdButton.setObjectName(u"addMdButton")

        self.addMdLayout.addWidget(self.addMdButton)

        self.addMdSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.addMdLayout.addItem(self.addMdSpacer)


        self.mdGroupLayout.addWidget(self.addMdWidget)


        self.mczLayout.addWidget(self.mdGroup)

        self.stack.addWidget(self.movingCellZonePage)
        self.movingBoundaryPage = QWidget()
        self.movingBoundaryPage.setObjectName(u"movingBoundaryPage")
        self.mbLayout = QVBoxLayout(self.movingBoundaryPage)
        self.mbLayout.setObjectName(u"mbLayout")
        self.mbLayout.setContentsMargins(0, 0, 0, 0)
        self.mbGroup = QGroupBox(self.movingBoundaryPage)
        self.mbGroup.setObjectName(u"mbGroup")
        self.mbGroupLayout = QVBoxLayout(self.mbGroup)
        self.mbGroupLayout.setObjectName(u"mbGroupLayout")
        self.mbList = QListWidget(self.mbGroup)
        self.mbList.setObjectName(u"mbList")
        self.mbList.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.mbList.setSizeAdjustPolicy(QAbstractScrollArea.SizeAdjustPolicy.AdjustToContents)

        self.mbGroupLayout.addWidget(self.mbList)

        self.editMbWidget = QWidget(self.mbGroup)
        self.editMbWidget.setObjectName(u"editMbWidget")
        self.editMbLayout = QHBoxLayout(self.editMbWidget)
        self.editMbLayout.setObjectName(u"editMbLayout")
        self.editBoundaryButton = QPushButton(self.editMbWidget)
        self.editBoundaryButton.setObjectName(u"editBoundaryButton")
        self.editBoundaryButton.setEnabled(False)

        self.editMbLayout.addWidget(self.editBoundaryButton)

        self.editMbSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.editMbLayout.addItem(self.editMbSpacer)


        self.mbGroupLayout.addWidget(self.editMbWidget)


        self.mbLayout.addWidget(self.mbGroup)

        self.stack.addWidget(self.movingBoundaryPage)
        self.rigidBodyDynamicsPage = QWidget()
        self.rigidBodyDynamicsPage.setObjectName(u"rigidBodyDynamicsPage")
        self.rbdLayout = QVBoxLayout(self.rigidBodyDynamicsPage)
        self.rbdLayout.setObjectName(u"rbdLayout")
        self.rbdLayout.setContentsMargins(0, 0, 0, 0)
        self.rbdScrollArea = QScrollArea(self.rigidBodyDynamicsPage)
        self.rbdScrollArea.setObjectName(u"rbdScrollArea")
        self.rbdScrollArea.setFrameShape(QFrame.Shape.NoFrame)
        self.rbdScrollArea.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.rbdScrollArea.setSizeAdjustPolicy(QAbstractScrollArea.SizeAdjustPolicy.AdjustToContents)
        self.rbdScrollArea.setWidgetResizable(True)
        self.rbdScrollContents = QWidget()
        self.rbdScrollContents.setObjectName(u"rbdScrollContents")
        self.rbdScrollContents.setGeometry(QRect(0, 0, 286, 465))
        self.rbdScrollLayout = QVBoxLayout(self.rbdScrollContents)
        self.rbdScrollLayout.setObjectName(u"rbdScrollLayout")
        self.rbdScrollLayout.setContentsMargins(0, 0, 0, 0)
        self.solverGroup = QGroupBox(self.rbdScrollContents)
        self.solverGroup.setObjectName(u"solverGroup")
        sizePolicy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        sizePolicy.setHorizontalStretch(0)
        sizePolicy.setVerticalStretch(0)
        sizePolicy.setHeightForWidth(self.solverGroup.sizePolicy().hasHeightForWidth())
        self.solverGroup.setSizePolicy(sizePolicy)
        self.solverFormLayout = QFormLayout(self.solverGroup)
        self.solverFormLayout.setObjectName(u"solverFormLayout")
        self.solverLabel = QLabel(self.solverGroup)
        self.solverLabel.setObjectName(u"solverLabel")

        self.solverFormLayout.setWidget(0, QFormLayout.ItemRole.LabelRole, self.solverLabel)

        self.rbdSolverCombo = PythonComboBox(self.solverGroup)
        self.rbdSolverCombo.setObjectName(u"rbdSolverCombo")

        self.solverFormLayout.setWidget(0, QFormLayout.ItemRole.FieldRole, self.rbdSolverCombo)

        self.rbdSolverStack = QStackedWidget(self.solverGroup)
        self.rbdSolverStack.setObjectName(u"rbdSolverStack")
        self.integrationPage = QWidget()
        self.integrationPage.setObjectName(u"integrationPage")
        self.integFormLayout = QFormLayout(self.integrationPage)
        self.integFormLayout.setObjectName(u"integFormLayout")
        self.integFormLayout.setContentsMargins(0, 0, 0, 0)
        self.groupBox = QGroupBox(self.integrationPage)
        self.groupBox.setObjectName(u"groupBox")
        self.gridLayout = QGridLayout(self.groupBox)
        self.gridLayout.setObjectName(u"gridLayout")
        self.rbdPosCoeff = PFloatLineEdit(self.groupBox)
        self.rbdPosCoeff.setObjectName(u"rbdPosCoeff")

        self.gridLayout.addWidget(self.rbdPosCoeff, 1, 1, 1, 1)

        self.posCoeffLabel = QLabel(self.groupBox)
        self.posCoeffLabel.setObjectName(u"posCoeffLabel")

        self.gridLayout.addWidget(self.posCoeffLabel, 1, 0, 1, 1)

        self.rbdVelCoeff = PFloatLineEdit(self.groupBox)
        self.rbdVelCoeff.setObjectName(u"rbdVelCoeff")

        self.gridLayout.addWidget(self.rbdVelCoeff, 0, 1, 1, 1)

        self.velCoeffLabel = QLabel(self.groupBox)
        self.velCoeffLabel.setObjectName(u"velCoeffLabel")

        self.gridLayout.addWidget(self.velCoeffLabel, 0, 0, 1, 1)


        self.integFormLayout.setWidget(0, QFormLayout.ItemRole.FieldRole, self.groupBox)

        self.rbdSolverStack.addWidget(self.integrationPage)
        self.offCenteringPage = QWidget()
        self.offCenteringPage.setObjectName(u"offCenteringPage")
        self.offFormLayout = QFormLayout(self.offCenteringPage)
        self.offFormLayout.setObjectName(u"offFormLayout")
        self.offFormLayout.setContentsMargins(0, 0, 0, 0)
        self.groupBox_2 = QGroupBox(self.offCenteringPage)
        self.groupBox_2.setObjectName(u"groupBox_2")
        self.gridLayout_2 = QGridLayout(self.groupBox_2)
        self.gridLayout_2.setObjectName(u"gridLayout_2")
        self.velOffCoeffLabel = QLabel(self.groupBox_2)
        self.velOffCoeffLabel.setObjectName(u"velOffCoeffLabel")

        self.gridLayout_2.addWidget(self.velOffCoeffLabel, 1, 0, 1, 1)

        self.accOffCoeffLabel = QLabel(self.groupBox_2)
        self.accOffCoeffLabel.setObjectName(u"accOffCoeffLabel")

        self.gridLayout_2.addWidget(self.accOffCoeffLabel, 0, 0, 1, 1)

        self.rbdAccOffCoeff = PFloatLineEdit(self.groupBox_2)
        self.rbdAccOffCoeff.setObjectName(u"rbdAccOffCoeff")

        self.gridLayout_2.addWidget(self.rbdAccOffCoeff, 0, 1, 1, 1)

        self.rbdVelOffCoeff = PFloatLineEdit(self.groupBox_2)
        self.rbdVelOffCoeff.setObjectName(u"rbdVelOffCoeff")

        self.gridLayout_2.addWidget(self.rbdVelOffCoeff, 1, 1, 1, 1)


        self.offFormLayout.setWidget(0, QFormLayout.ItemRole.FieldRole, self.groupBox_2)

        self.rbdSolverStack.addWidget(self.offCenteringPage)
        self.page = QWidget()
        self.page.setObjectName(u"page")
        self.rbdSolverStack.addWidget(self.page)

        self.solverFormLayout.setWidget(1, QFormLayout.ItemRole.SpanningRole, self.rbdSolverStack)


        self.rbdScrollLayout.addWidget(self.solverGroup)

        self.accGroup = QGroupBox(self.rbdScrollContents)
        self.accGroup.setObjectName(u"accGroup")
        sizePolicy.setHeightForWidth(self.accGroup.sizePolicy().hasHeightForWidth())
        self.accGroup.setSizePolicy(sizePolicy)
        self.accFormLayout = QFormLayout(self.accGroup)
        self.accFormLayout.setObjectName(u"accFormLayout")
        self.relaxationLabel = QLabel(self.accGroup)
        self.relaxationLabel.setObjectName(u"relaxationLabel")

        self.accFormLayout.setWidget(0, QFormLayout.ItemRole.LabelRole, self.relaxationLabel)

        self.rbdRelaxation = PFloatLineEdit(self.accGroup)
        self.rbdRelaxation.setObjectName(u"rbdRelaxation")

        self.accFormLayout.setWidget(0, QFormLayout.ItemRole.FieldRole, self.rbdRelaxation)

        self.dampingLabel = QLabel(self.accGroup)
        self.dampingLabel.setObjectName(u"dampingLabel")

        self.accFormLayout.setWidget(1, QFormLayout.ItemRole.LabelRole, self.dampingLabel)

        self.rbdDamping = PFloatLineEdit(self.accGroup)
        self.rbdDamping.setObjectName(u"rbdDamping")

        self.accFormLayout.setWidget(1, QFormLayout.ItemRole.FieldRole, self.rbdDamping)


        self.rbdScrollLayout.addWidget(self.accGroup)

        self.bodiesGroup = QGroupBox(self.rbdScrollContents)
        self.bodiesGroup.setObjectName(u"bodiesGroup")
        self.bodiesGroupLayout = QVBoxLayout(self.bodiesGroup)
        self.bodiesGroupLayout.setObjectName(u"bodiesGroupLayout")
        self.bodyList = ContentSizedListWidget(self.bodiesGroup)
        self.bodyList.setObjectName(u"bodyList")
        self.bodyList.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.bodyList.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.bodyList.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.bodyList.setSizeAdjustPolicy(QAbstractScrollArea.SizeAdjustPolicy.AdjustToContents)

        self.bodiesGroupLayout.addWidget(self.bodyList)

        self.bodyButtonWidget = QWidget(self.bodiesGroup)
        self.bodyButtonWidget.setObjectName(u"bodyButtonWidget")
        self.bodyButtonLayout = QHBoxLayout(self.bodyButtonWidget)
        self.bodyButtonLayout.setObjectName(u"bodyButtonLayout")
        self.bodyButtonLayout.setContentsMargins(0, -1, 0, -1)
        self.addBodyButton = QPushButton(self.bodyButtonWidget)
        self.addBodyButton.setObjectName(u"addBodyButton")

        self.bodyButtonLayout.addWidget(self.addBodyButton)

        self.bodyButtonSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.bodyButtonLayout.addItem(self.bodyButtonSpacer)


        self.bodiesGroupLayout.addWidget(self.bodyButtonWidget)


        self.rbdScrollLayout.addWidget(self.bodiesGroup)

        self.rbdScrollArea.setWidget(self.rbdScrollContents)

        self.rbdLayout.addWidget(self.rbdScrollArea)

        self.stack.addWidget(self.rigidBodyDynamicsPage)

        self.mainLayout.addWidget(self.stack)


        self.retranslateUi(DynamicMeshPage)

        self.stack.setCurrentIndex(3)
        self.rbdSolverStack.setCurrentIndex(0)


        QMetaObject.connectSlotsByName(DynamicMeshPage)
    # setupUi

    def retranslateUi(self, DynamicMeshPage):
        DynamicMeshPage.setWindowTitle(QCoreApplication.translate("DynamicMeshPage", u"Form", None))
        self.title.setText(QCoreApplication.translate("DynamicMeshPage", u"Dynamic Mesh", None))
        self.typeTextLabel.setText(QCoreApplication.translate("DynamicMeshPage", u"Motion Type :", None))
        self.motionTypeLabel.setText("")
        self.changeTypeButton.setText(QCoreApplication.translate("DynamicMeshPage", u"Change", None))
        self.mdGroup.setTitle(QCoreApplication.translate("DynamicMeshPage", u"Motion Definitions", None))
        self.addMdButton.setText(QCoreApplication.translate("DynamicMeshPage", u"Add Motion", None))
        self.mbGroup.setTitle(QCoreApplication.translate("DynamicMeshPage", u"Boundaries", None))
        self.editBoundaryButton.setText(QCoreApplication.translate("DynamicMeshPage", u"Edit", None))
        self.solverGroup.setTitle(QCoreApplication.translate("DynamicMeshPage", u"Solver", None))
        self.solverLabel.setText(QCoreApplication.translate("DynamicMeshPage", u"Solver", None))
        self.groupBox.setTitle(QCoreApplication.translate("DynamicMeshPage", u"Integration Coefficient", None))
        self.posCoeffLabel.setText(QCoreApplication.translate("DynamicMeshPage", u"For Position && Orientation", None))
        self.velCoeffLabel.setText(QCoreApplication.translate("DynamicMeshPage", u"For Velocity", None))
        self.groupBox_2.setTitle(QCoreApplication.translate("DynamicMeshPage", u"Off-centering Coefficient", None))
        self.velOffCoeffLabel.setText(QCoreApplication.translate("DynamicMeshPage", u"Velocity", None))
        self.accOffCoeffLabel.setText(QCoreApplication.translate("DynamicMeshPage", u"Acceleration", None))
        self.accGroup.setTitle(QCoreApplication.translate("DynamicMeshPage", u"Acceleration Factors", None))
        self.relaxationLabel.setText(QCoreApplication.translate("DynamicMeshPage", u"Relaxation", None))
        self.dampingLabel.setText(QCoreApplication.translate("DynamicMeshPage", u"Damping", None))
        self.bodiesGroup.setTitle(QCoreApplication.translate("DynamicMeshPage", u"Rigid Bodies", None))
        self.addBodyButton.setText(QCoreApplication.translate("DynamicMeshPage", u"Add", None))
    # retranslateUi

