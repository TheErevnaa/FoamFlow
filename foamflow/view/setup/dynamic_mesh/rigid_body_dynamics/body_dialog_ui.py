# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'body_dialog.ui'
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
    QFormLayout, QGridLayout, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPushButton, QSizePolicy, QSpacerItem, QToolButton,
    QVBoxLayout, QWidget)

from foamflow.view.widgets.vector_widget import VectorWidget
from widgets.content_sized_list_widget import ContentSizedListWidget
from widgets.pfloat_line_edit import PFloatLineEdit
from widgets.python_combo_box import PythonComboBox

class Ui_BodyDialog(object):
    def setupUi(self, BodyDialog):
        if not BodyDialog.objectName():
            BodyDialog.setObjectName(u"BodyDialog")
        BodyDialog.resize(780, 749)
        BodyDialog.setMinimumSize(QSize(700, 0))
        self.verticalLayout = QVBoxLayout(BodyDialog)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.topFormWidget = QWidget(BodyDialog)
        self.topFormWidget.setObjectName(u"topFormWidget")
        self.gridLayout = QGridLayout(self.topFormWidget)
        self.gridLayout.setObjectName(u"gridLayout")
        self.nameLabel = QLabel(self.topFormWidget)
        self.nameLabel.setObjectName(u"nameLabel")

        self.gridLayout.addWidget(self.nameLabel, 0, 0, 1, 1)

        self.name = QLineEdit(self.topFormWidget)
        self.name.setObjectName(u"name")

        self.gridLayout.addWidget(self.name, 0, 1, 1, 1)

        self.parentLabel = QLabel(self.topFormWidget)
        self.parentLabel.setObjectName(u"parentLabel")

        self.gridLayout.addWidget(self.parentLabel, 1, 0, 1, 1)

        self.parentCombo = PythonComboBox(self.topFormWidget)
        self.parentCombo.setObjectName(u"parentCombo")

        self.gridLayout.addWidget(self.parentCombo, 1, 1, 1, 1)


        self.verticalLayout.addWidget(self.topFormWidget)

        self.deformationGroup = QGroupBox(BodyDialog)
        self.deformationGroup.setObjectName(u"deformationGroup")
        self.deformationFormLayout = QFormLayout(self.deformationGroup)
        self.deformationFormLayout.setObjectName(u"deformationFormLayout")
        self.offsetLabel = QLabel(self.deformationGroup)
        self.offsetLabel.setObjectName(u"offsetLabel")

        self.deformationFormLayout.setWidget(0, QFormLayout.ItemRole.LabelRole, self.offsetLabel)

        self.deformationOffset = PFloatLineEdit(self.deformationGroup)
        self.deformationOffset.setObjectName(u"deformationOffset")

        self.deformationFormLayout.setWidget(0, QFormLayout.ItemRole.FieldRole, self.deformationOffset)

        self.distanceLabel = QLabel(self.deformationGroup)
        self.distanceLabel.setObjectName(u"distanceLabel")

        self.deformationFormLayout.setWidget(1, QFormLayout.ItemRole.LabelRole, self.distanceLabel)

        self.deformationDistance = PFloatLineEdit(self.deformationGroup)
        self.deformationDistance.setObjectName(u"deformationDistance")

        self.deformationFormLayout.setWidget(1, QFormLayout.ItemRole.FieldRole, self.deformationDistance)


        self.verticalLayout.addWidget(self.deformationGroup)

        self.widget_2 = QWidget(BodyDialog)
        self.widget_2.setObjectName(u"widget_2")
        self.horizontalLayout_3 = QHBoxLayout(self.widget_2)
        self.horizontalLayout_3.setObjectName(u"horizontalLayout_3")
        self.horizontalLayout_3.setContentsMargins(0, 0, 0, 0)
        self.groupBox = QGroupBox(self.widget_2)
        self.groupBox.setObjectName(u"groupBox")
        self.verticalLayout_2 = QVBoxLayout(self.groupBox)
        self.verticalLayout_2.setObjectName(u"verticalLayout_2")
        self.widget_3 = QWidget(self.groupBox)
        self.widget_3.setObjectName(u"widget_3")
        self.horizontalLayout_4 = QHBoxLayout(self.widget_3)
        self.horizontalLayout_4.setObjectName(u"horizontalLayout_4")
        self.horizontalLayout_4.setContentsMargins(0, 0, 0, 0)
        self.massLabel = QLabel(self.widget_3)
        self.massLabel.setObjectName(u"massLabel")

        self.horizontalLayout_4.addWidget(self.massLabel)

        self.mass = PFloatLineEdit(self.widget_3)
        self.mass.setObjectName(u"mass")

        self.horizontalLayout_4.addWidget(self.mass)


        self.verticalLayout_2.addWidget(self.widget_3)

        self.widget_5 = QWidget(self.groupBox)
        self.widget_5.setObjectName(u"widget_5")
        self.horizontalLayout_6 = QHBoxLayout(self.widget_5)
        self.horizontalLayout_6.setObjectName(u"horizontalLayout_6")
        self.horizontalLayout_6.setContentsMargins(0, 0, 0, 0)
        self.comLabel = QLabel(self.widget_5)
        self.comLabel.setObjectName(u"comLabel")

        self.horizontalLayout_6.addWidget(self.comLabel)

        self.com = VectorWidget(self.widget_5)
        self.com.setObjectName(u"com")

        self.horizontalLayout_6.addWidget(self.com)


        self.verticalLayout_2.addWidget(self.widget_5)

        self.moiGroup = QGroupBox(self.groupBox)
        self.moiGroup.setObjectName(u"moiGroup")
        self.moiGrid = QGridLayout(self.moiGroup)
        self.moiGrid.setObjectName(u"moiGrid")
        self.moiLabelIxx = QLabel(self.moiGroup)
        self.moiLabelIxx.setObjectName(u"moiLabelIxx")
        self.moiLabelIxx.setStyleSheet(u"color:grey; font-size:8pt")

        self.moiGrid.addWidget(self.moiLabelIxx, 0, 0, 1, 1)

        self.moi21 = PFloatLineEdit(self.moiGroup)
        self.moi21.setObjectName(u"moi21")
        self.moi21.setEnabled(False)

        self.moiGrid.addWidget(self.moi21, 5, 1, 1, 1)

        self.moiLabelIzy = QLabel(self.moiGroup)
        self.moiLabelIzy.setObjectName(u"moiLabelIzy")
        self.moiLabelIzy.setStyleSheet(u"color:grey; font-size:8pt")

        self.moiGrid.addWidget(self.moiLabelIzy, 4, 1, 1, 1)

        self.moiLabelIyy = QLabel(self.moiGroup)
        self.moiLabelIyy.setObjectName(u"moiLabelIyy")
        self.moiLabelIyy.setStyleSheet(u"color:grey; font-size:8pt")

        self.moiGrid.addWidget(self.moiLabelIyy, 2, 1, 1, 1)

        self.moi02 = PFloatLineEdit(self.moiGroup)
        self.moi02.setObjectName(u"moi02")

        self.moiGrid.addWidget(self.moi02, 1, 2, 1, 1)

        self.moiLabelIzz = QLabel(self.moiGroup)
        self.moiLabelIzz.setObjectName(u"moiLabelIzz")
        self.moiLabelIzz.setStyleSheet(u"color:grey; font-size:8pt")

        self.moiGrid.addWidget(self.moiLabelIzz, 4, 2, 1, 1)

        self.moi10 = PFloatLineEdit(self.moiGroup)
        self.moi10.setObjectName(u"moi10")
        self.moi10.setEnabled(False)

        self.moiGrid.addWidget(self.moi10, 3, 0, 1, 1)

        self.moiLabelIxy = QLabel(self.moiGroup)
        self.moiLabelIxy.setObjectName(u"moiLabelIxy")
        self.moiLabelIxy.setStyleSheet(u"color:grey; font-size:8pt")

        self.moiGrid.addWidget(self.moiLabelIxy, 0, 1, 1, 1)

        self.moiLabelIzx = QLabel(self.moiGroup)
        self.moiLabelIzx.setObjectName(u"moiLabelIzx")
        self.moiLabelIzx.setStyleSheet(u"color:grey; font-size:8pt")

        self.moiGrid.addWidget(self.moiLabelIzx, 4, 0, 1, 1)

        self.moi22 = PFloatLineEdit(self.moiGroup)
        self.moi22.setObjectName(u"moi22")

        self.moiGrid.addWidget(self.moi22, 5, 2, 1, 1)

        self.moi01 = PFloatLineEdit(self.moiGroup)
        self.moi01.setObjectName(u"moi01")

        self.moiGrid.addWidget(self.moi01, 1, 1, 1, 1)

        self.moiLabelIyx = QLabel(self.moiGroup)
        self.moiLabelIyx.setObjectName(u"moiLabelIyx")
        self.moiLabelIyx.setStyleSheet(u"color:grey; font-size:8pt")

        self.moiGrid.addWidget(self.moiLabelIyx, 2, 0, 1, 1)

        self.moi11 = PFloatLineEdit(self.moiGroup)
        self.moi11.setObjectName(u"moi11")

        self.moiGrid.addWidget(self.moi11, 3, 1, 1, 1)

        self.moiLabelIyz = QLabel(self.moiGroup)
        self.moiLabelIyz.setObjectName(u"moiLabelIyz")
        self.moiLabelIyz.setStyleSheet(u"color:grey; font-size:8pt")

        self.moiGrid.addWidget(self.moiLabelIyz, 2, 2, 1, 1)

        self.moi00 = PFloatLineEdit(self.moiGroup)
        self.moi00.setObjectName(u"moi00")

        self.moiGrid.addWidget(self.moi00, 1, 0, 1, 1)

        self.moi20 = PFloatLineEdit(self.moiGroup)
        self.moi20.setObjectName(u"moi20")
        self.moi20.setEnabled(False)

        self.moiGrid.addWidget(self.moi20, 5, 0, 1, 1)

        self.moiLabelIxz = QLabel(self.moiGroup)
        self.moiLabelIxz.setObjectName(u"moiLabelIxz")
        self.moiLabelIxz.setStyleSheet(u"color:grey; font-size:8pt")

        self.moiGrid.addWidget(self.moiLabelIxz, 0, 2, 1, 1)

        self.moi12 = PFloatLineEdit(self.moiGroup)
        self.moi12.setObjectName(u"moi12")

        self.moiGrid.addWidget(self.moi12, 3, 2, 1, 1)


        self.verticalLayout_2.addWidget(self.moiGroup)


        self.horizontalLayout_3.addWidget(self.groupBox)

        self.groupBox_2 = QGroupBox(self.widget_2)
        self.groupBox_2.setObjectName(u"groupBox_2")
        self.verticalLayout_3 = QVBoxLayout(self.groupBox_2)
        self.verticalLayout_3.setObjectName(u"verticalLayout_3")
        self.widget_4 = QWidget(self.groupBox_2)
        self.widget_4.setObjectName(u"widget_4")
        self.horizontalLayout_5 = QHBoxLayout(self.widget_4)
        self.horizontalLayout_5.setObjectName(u"horizontalLayout_5")
        self.corLabel = QLabel(self.widget_4)
        self.corLabel.setObjectName(u"corLabel")

        self.horizontalLayout_5.addWidget(self.corLabel)

        self.localOrigin = VectorWidget(self.widget_4)
        self.localOrigin.setObjectName(u"localOrigin")

        self.horizontalLayout_5.addWidget(self.localOrigin)


        self.verticalLayout_3.addWidget(self.widget_4)

        self.orientationGroup = QGroupBox(self.groupBox_2)
        self.orientationGroup.setObjectName(u"orientationGroup")
        self.orientationGrid = QGridLayout(self.orientationGroup)
        self.orientationGrid.setObjectName(u"orientationGrid")
        self.ori00 = PFloatLineEdit(self.orientationGroup)
        self.ori00.setObjectName(u"ori00")

        self.orientationGrid.addWidget(self.ori00, 0, 0, 1, 1)

        self.ori01 = PFloatLineEdit(self.orientationGroup)
        self.ori01.setObjectName(u"ori01")

        self.orientationGrid.addWidget(self.ori01, 0, 1, 1, 1)

        self.ori02 = PFloatLineEdit(self.orientationGroup)
        self.ori02.setObjectName(u"ori02")

        self.orientationGrid.addWidget(self.ori02, 0, 2, 1, 1)

        self.ori10 = PFloatLineEdit(self.orientationGroup)
        self.ori10.setObjectName(u"ori10")

        self.orientationGrid.addWidget(self.ori10, 1, 0, 1, 1)

        self.ori11 = PFloatLineEdit(self.orientationGroup)
        self.ori11.setObjectName(u"ori11")

        self.orientationGrid.addWidget(self.ori11, 1, 1, 1, 1)

        self.ori12 = PFloatLineEdit(self.orientationGroup)
        self.ori12.setObjectName(u"ori12")

        self.orientationGrid.addWidget(self.ori12, 1, 2, 1, 1)

        self.ori20 = PFloatLineEdit(self.orientationGroup)
        self.ori20.setObjectName(u"ori20")

        self.orientationGrid.addWidget(self.ori20, 2, 0, 1, 1)

        self.ori21 = PFloatLineEdit(self.orientationGroup)
        self.ori21.setObjectName(u"ori21")

        self.orientationGrid.addWidget(self.ori21, 2, 1, 1, 1)

        self.ori22 = PFloatLineEdit(self.orientationGroup)
        self.ori22.setObjectName(u"ori22")

        self.orientationGrid.addWidget(self.ori22, 2, 2, 1, 1)


        self.verticalLayout_3.addWidget(self.orientationGroup)

        self.verticalSpacer = QSpacerItem(20, 40, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.verticalLayout_3.addItem(self.verticalSpacer)


        self.horizontalLayout_3.addWidget(self.groupBox_2)


        self.verticalLayout.addWidget(self.widget_2)

        self.bottomWidget = QWidget(BodyDialog)
        self.bottomWidget.setObjectName(u"bottomWidget")
        self.horizontalLayout_2 = QHBoxLayout(self.bottomWidget)
        self.horizontalLayout_2.setObjectName(u"horizontalLayout_2")
        self.horizontalLayout_2.setContentsMargins(0, 0, 0, 0)
        self.boundariesGroup = QGroupBox(self.bottomWidget)
        self.boundariesGroup.setObjectName(u"boundariesGroup")
        self.boundariesLayout = QVBoxLayout(self.boundariesGroup)
        self.boundariesLayout.setObjectName(u"boundariesLayout")
        self.selectBoundariesButton = QPushButton(self.boundariesGroup)
        self.selectBoundariesButton.setObjectName(u"selectBoundariesButton")

        self.boundariesLayout.addWidget(self.selectBoundariesButton)

        self.boundariesList = QListWidget(self.boundariesGroup)
        self.boundariesList.setObjectName(u"boundariesList")

        self.boundariesLayout.addWidget(self.boundariesList)


        self.horizontalLayout_2.addWidget(self.boundariesGroup)

        self.jointGroup = QGroupBox(self.bottomWidget)
        self.jointGroup.setObjectName(u"jointGroup")
        self.jointLayout = QVBoxLayout(self.jointGroup)
        self.jointLayout.setObjectName(u"jointLayout")
        self.jointList = QListWidget(self.jointGroup)
        self.jointList.setObjectName(u"jointList")
        self.jointList.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

        self.jointLayout.addWidget(self.jointList)

        self.addJointWidget = QWidget(self.jointGroup)
        self.addJointWidget.setObjectName(u"addJointWidget")
        self.addJointLayout = QHBoxLayout(self.addJointWidget)
        self.addJointLayout.setObjectName(u"addJointLayout")
        self.addJointButton = QToolButton(self.addJointWidget)
        self.addJointButton.setObjectName(u"addJointButton")
        self.addJointButton.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)

        self.addJointLayout.addWidget(self.addJointButton)

        self.addJointSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.addJointLayout.addItem(self.addJointSpacer)


        self.jointLayout.addWidget(self.addJointWidget)


        self.horizontalLayout_2.addWidget(self.jointGroup)

        self.restraintsGroup = QGroupBox(self.bottomWidget)
        self.restraintsGroup.setObjectName(u"restraintsGroup")
        self.restraintsGroupLayout = QVBoxLayout(self.restraintsGroup)
        self.restraintsGroupLayout.setObjectName(u"restraintsGroupLayout")
        self.rbdRestraintList = ContentSizedListWidget(self.restraintsGroup)
        self.rbdRestraintList.setObjectName(u"rbdRestraintList")
        self.rbdRestraintList.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

        self.restraintsGroupLayout.addWidget(self.rbdRestraintList)

        self.addRestraintWidget = QWidget(self.restraintsGroup)
        self.addRestraintWidget.setObjectName(u"addRestraintWidget")
        self.addRestraintLayout = QHBoxLayout(self.addRestraintWidget)
        self.addRestraintLayout.setObjectName(u"addRestraintLayout")
        self.addRestraintLayout.setContentsMargins(0, -1, 0, -1)
        self.addRestraintButton = QToolButton(self.addRestraintWidget)
        self.addRestraintButton.setObjectName(u"addRestraintButton")
        self.addRestraintButton.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)

        self.addRestraintLayout.addWidget(self.addRestraintButton)

        self.addRestraintSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.addRestraintLayout.addItem(self.addRestraintSpacer)


        self.restraintsGroupLayout.addWidget(self.addRestraintWidget)


        self.horizontalLayout_2.addWidget(self.restraintsGroup)


        self.verticalLayout.addWidget(self.bottomWidget)

        self.buttonBox = QDialogButtonBox(BodyDialog)
        self.buttonBox.setObjectName(u"buttonBox")
        self.buttonBox.setStandardButtons(QDialogButtonBox.StandardButton.Cancel|QDialogButtonBox.StandardButton.Ok)

        self.verticalLayout.addWidget(self.buttonBox)


        self.retranslateUi(BodyDialog)

        QMetaObject.connectSlotsByName(BodyDialog)
    # setupUi

    def retranslateUi(self, BodyDialog):
        BodyDialog.setWindowTitle(QCoreApplication.translate("BodyDialog", u"Rigid Body", None))
        self.nameLabel.setText(QCoreApplication.translate("BodyDialog", u"Name", None))
        self.parentLabel.setText(QCoreApplication.translate("BodyDialog", u"Parent", None))
        self.deformationGroup.setTitle(QCoreApplication.translate("BodyDialog", u"Mesh Deformation Range", None))
        self.offsetLabel.setText(QCoreApplication.translate("BodyDialog", u"Offset from surface (m)", None))
        self.distanceLabel.setText(QCoreApplication.translate("BodyDialog", u"Outer Distance (m)", None))
        self.groupBox.setTitle(QCoreApplication.translate("BodyDialog", u"Inertia", None))
        self.massLabel.setText(QCoreApplication.translate("BodyDialog", u"Mass (kg)", None))
        self.comLabel.setText(QCoreApplication.translate("BodyDialog", u"Center of Mass in Local Frame (m)", None))
        self.moiGroup.setTitle(QCoreApplication.translate("BodyDialog", u"Moment of Inertia Tensor (kg\u2022m2)", None))
        self.moiLabelIxx.setText(QCoreApplication.translate("BodyDialog", u"Ixx", None))
        self.moiLabelIzy.setText(QCoreApplication.translate("BodyDialog", u"Izy", None))
        self.moiLabelIyy.setText(QCoreApplication.translate("BodyDialog", u"Iyy", None))
        self.moiLabelIzz.setText(QCoreApplication.translate("BodyDialog", u"Izz", None))
        self.moiLabelIxy.setText(QCoreApplication.translate("BodyDialog", u"Ixy", None))
        self.moiLabelIzx.setText(QCoreApplication.translate("BodyDialog", u"Izx", None))
        self.moiLabelIyx.setText(QCoreApplication.translate("BodyDialog", u"Iyx", None))
        self.moiLabelIyz.setText(QCoreApplication.translate("BodyDialog", u"Iyz", None))
        self.moiLabelIxz.setText(QCoreApplication.translate("BodyDialog", u"Ixz", None))
        self.groupBox_2.setTitle(QCoreApplication.translate("BodyDialog", u"Local Coordinate Frame", None))
        self.corLabel.setText(QCoreApplication.translate("BodyDialog", u"Local Origin\n"
"in Parent Frame (m)", None))
        self.orientationGroup.setTitle(QCoreApplication.translate("BodyDialog", u"Orientation (Rotation Tensor)", None))
        self.boundariesGroup.setTitle(QCoreApplication.translate("BodyDialog", u"Boundaries", None))
        self.selectBoundariesButton.setText(QCoreApplication.translate("BodyDialog", u"Select", None))
        self.jointGroup.setTitle(QCoreApplication.translate("BodyDialog", u"Joints", None))
        self.addJointButton.setText(QCoreApplication.translate("BodyDialog", u"Add Joint", None))
        self.restraintsGroup.setTitle(QCoreApplication.translate("BodyDialog", u"Restraints", None))
        self.addRestraintButton.setText(QCoreApplication.translate("BodyDialog", u"Add Restraint", None))
    # retranslateUi

