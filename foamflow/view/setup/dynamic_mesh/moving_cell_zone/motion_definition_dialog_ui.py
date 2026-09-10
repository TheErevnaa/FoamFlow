# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'motion_definition_dialog.ui'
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
from PySide6.QtWidgets import (QAbstractItemView, QAbstractScrollArea, QApplication, QDialog,
    QFormLayout, QFrame, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPushButton, QScrollArea, QSizePolicy, QSpacerItem,
    QToolButton, QVBoxLayout, QWidget)

class Ui_MotionDefinitionDialog(object):
    def setupUi(self, MotionDefinitionDialog):
        if not MotionDefinitionDialog.objectName():
            MotionDefinitionDialog.setObjectName(u"MotionDefinitionDialog")
        MotionDefinitionDialog.resize(399, 551)
        self.verticalLayout = QVBoxLayout(MotionDefinitionDialog)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.scrollArea = QScrollArea(MotionDefinitionDialog)
        self.scrollArea.setObjectName(u"scrollArea")
        self.scrollArea.setFrameShape(QFrame.NoFrame)
        self.scrollArea.setWidgetResizable(True)
        self.scrollAreaWidgetContents = QWidget()
        self.scrollAreaWidgetContents.setObjectName(u"scrollAreaWidgetContents")
        self.verticalLayout_2 = QVBoxLayout(self.scrollAreaWidgetContents)
        self.verticalLayout_2.setObjectName(u"verticalLayout_2")
        self.nameWidget = QWidget(self.scrollAreaWidgetContents)
        self.nameWidget.setObjectName(u"nameWidget")
        self.nameLayout = QFormLayout(self.nameWidget)
        self.nameLayout.setObjectName(u"nameLayout")
        self.nameLabel = QLabel(self.nameWidget)
        self.nameLabel.setObjectName(u"nameLabel")

        self.nameLayout.setWidget(0, QFormLayout.ItemRole.LabelRole, self.nameLabel)

        self.name = QLineEdit(self.nameWidget)
        self.name.setObjectName(u"name")

        self.nameLayout.setWidget(0, QFormLayout.ItemRole.FieldRole, self.name)


        self.verticalLayout_2.addWidget(self.nameWidget)

        self.motionFunctionsGroup = QGroupBox(self.scrollAreaWidgetContents)
        self.motionFunctionsGroup.setObjectName(u"motionFunctionsGroup")
        self.motionFunctionsLayout = QVBoxLayout(self.motionFunctionsGroup)
        self.motionFunctionsLayout.setObjectName(u"motionFunctionsLayout")
        self.mfList = QListWidget(self.motionFunctionsGroup)
        self.mfList.setObjectName(u"mfList")
        self.mfList.setContextMenuPolicy(Qt.CustomContextMenu)
        self.mfList.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.mfList.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.mfList.setSizeAdjustPolicy(QAbstractScrollArea.AdjustToContents)

        self.motionFunctionsLayout.addWidget(self.mfList)

        self.addButtonWidget = QWidget(self.motionFunctionsGroup)
        self.addButtonWidget.setObjectName(u"addButtonWidget")
        self.horizontalLayout = QHBoxLayout(self.addButtonWidget)
        self.horizontalLayout.setObjectName(u"horizontalLayout")
        self.addButton = QToolButton(self.addButtonWidget)
        self.addButton.setObjectName(u"addButton")
        self.addButton.setPopupMode(QToolButton.InstantPopup)

        self.horizontalLayout.addWidget(self.addButton)

        self.addButtonSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.horizontalLayout.addItem(self.addButtonSpacer)


        self.motionFunctionsLayout.addWidget(self.addButtonWidget)


        self.verticalLayout_2.addWidget(self.motionFunctionsGroup)

        self.cellZonesGroup = QGroupBox(self.scrollAreaWidgetContents)
        self.cellZonesGroup.setObjectName(u"cellZonesGroup")
        self.cellZonesLayout = QVBoxLayout(self.cellZonesGroup)
        self.cellZonesLayout.setObjectName(u"cellZonesLayout")
        self.cellZonesRowWidget = QWidget(self.cellZonesGroup)
        self.cellZonesRowWidget.setObjectName(u"cellZonesRowWidget")
        self.cellZonesRow = QHBoxLayout(self.cellZonesRowWidget)
        self.cellZonesRow.setObjectName(u"cellZonesRow")
        self.cellZonesNote = QLabel(self.cellZonesRowWidget)
        self.cellZonesNote.setObjectName(u"cellZonesNote")
        self.cellZonesNote.setStyleSheet(u"color:grey; font-style:italic")
        self.cellZonesNote.setWordWrap(True)

        self.cellZonesRow.addWidget(self.cellZonesNote)

        self.selectButton = QPushButton(self.cellZonesRowWidget)
        self.selectButton.setObjectName(u"selectButton")

        self.cellZonesRow.addWidget(self.selectButton)

        self.cellZonesRow.setStretch(0, 1)

        self.cellZonesLayout.addWidget(self.cellZonesRowWidget)

        self.cellZones = QListWidget(self.cellZonesGroup)
        self.cellZones.setObjectName(u"cellZones")
        sizePolicy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        sizePolicy.setHorizontalStretch(0)
        sizePolicy.setVerticalStretch(0)
        sizePolicy.setHeightForWidth(self.cellZones.sizePolicy().hasHeightForWidth())
        self.cellZones.setSizePolicy(sizePolicy)
        self.cellZones.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.cellZones.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.cellZones.setSizeAdjustPolicy(QAbstractScrollArea.AdjustToContents)
        self.cellZones.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.cellZones.setSelectionMode(QAbstractItemView.NoSelection)

        self.cellZonesLayout.addWidget(self.cellZones)

        self.bottomNote = QLabel(self.cellZonesGroup)
        self.bottomNote.setObjectName(u"bottomNote")
        self.bottomNote.setStyleSheet(u"color:grey")
        self.bottomNote.setWordWrap(True)

        self.cellZonesLayout.addWidget(self.bottomNote)


        self.verticalLayout_2.addWidget(self.cellZonesGroup)

        self.scrollArea.setWidget(self.scrollAreaWidgetContents)

        self.verticalLayout.addWidget(self.scrollArea)

        self.buttonWidget = QWidget(MotionDefinitionDialog)
        self.buttonWidget.setObjectName(u"buttonWidget")
        self.buttonLayout = QHBoxLayout(self.buttonWidget)
        self.buttonLayout.setObjectName(u"buttonLayout")
        self.buttonSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.buttonLayout.addItem(self.buttonSpacer)

        self.ok = QPushButton(self.buttonWidget)
        self.ok.setObjectName(u"ok")

        self.buttonLayout.addWidget(self.ok)

        self.cancel = QPushButton(self.buttonWidget)
        self.cancel.setObjectName(u"cancel")

        self.buttonLayout.addWidget(self.cancel)


        self.verticalLayout.addWidget(self.buttonWidget)


        self.retranslateUi(MotionDefinitionDialog)

        QMetaObject.connectSlotsByName(MotionDefinitionDialog)
    # setupUi

    def retranslateUi(self, MotionDefinitionDialog):
        MotionDefinitionDialog.setWindowTitle(QCoreApplication.translate("MotionDefinitionDialog", u"Motion Definition", None))
        self.nameLabel.setText(QCoreApplication.translate("MotionDefinitionDialog", u"Name", None))
        self.motionFunctionsGroup.setTitle(QCoreApplication.translate("MotionDefinitionDialog", u"Motion Functions", None))
        self.addButton.setText(QCoreApplication.translate("MotionDefinitionDialog", u"Add Motion Function", None))
        self.cellZonesGroup.setTitle(QCoreApplication.translate("MotionDefinitionDialog", u"CellZones", None))
        self.cellZonesNote.setText(QCoreApplication.translate("MotionDefinitionDialog", u"The Motion Functions are applied to the entire domain if no cell zone is configured.", None))
        self.selectButton.setText(QCoreApplication.translate("MotionDefinitionDialog", u"Select", None))
        self.bottomNote.setText(QCoreApplication.translate("MotionDefinitionDialog", u"Note: The boundaries of moving Cell Zones must use one of the following types: interface, cyclic, or cyclicACMI.", None))
        self.ok.setText(QCoreApplication.translate("MotionDefinitionDialog", u"Ok", None))
        self.cancel.setText(QCoreApplication.translate("MotionDefinitionDialog", u"Cancel", None))
    # retranslateUi

