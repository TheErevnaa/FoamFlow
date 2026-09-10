# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'point_motion_dialog.ui'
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
    QFormLayout, QGroupBox, QHBoxLayout, QLabel,
    QListWidget, QListWidgetItem, QPushButton, QSizePolicy,
    QSpacerItem, QStackedWidget, QToolButton, QVBoxLayout,
    QWidget)

from foamflow.view.widgets.vector_widget import VectorWidget

class Ui_PointMotionDialog(object):
    def setupUi(self, PointMotionDialog):
        if not PointMotionDialog.objectName():
            PointMotionDialog.setObjectName(u"PointMotionDialog")
        PointMotionDialog.resize(370, 370)
        self.verticalLayout = QVBoxLayout(PointMotionDialog)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.typeWidget = QWidget(PointMotionDialog)
        self.typeWidget.setObjectName(u"typeWidget")
        self.typeLayout = QHBoxLayout(self.typeWidget)
        self.typeLayout.setObjectName(u"typeLayout")
        self.typeTextLabel = QLabel(self.typeWidget)
        self.typeTextLabel.setObjectName(u"typeTextLabel")

        self.typeLayout.addWidget(self.typeTextLabel)

        self.typeLabel = QLabel(self.typeWidget)
        self.typeLabel.setObjectName(u"typeLabel")
        self.typeLabel.setStyleSheet(u"font-weight:bold")

        self.typeLayout.addWidget(self.typeLabel)

        self.changeButton = QPushButton(self.typeWidget)
        self.changeButton.setObjectName(u"changeButton")

        self.typeLayout.addWidget(self.changeButton)

        self.typeSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.typeLayout.addItem(self.typeSpacer)


        self.verticalLayout.addWidget(self.typeWidget)

        self.stack = QStackedWidget(PointMotionDialog)
        self.stack.setObjectName(u"stack")
        self.emptyPage = QWidget()
        self.emptyPage.setObjectName(u"emptyPage")
        self.stack.addWidget(self.emptyPage)
        self.slipPage = QWidget()
        self.slipPage.setObjectName(u"slipPage")
        self.normalPageLayout = QVBoxLayout(self.slipPage)
        self.normalPageLayout.setObjectName(u"normalPageLayout")
        self.normalPageLayout.setContentsMargins(0, 0, 0, 0)
        self.normalGroup = QGroupBox(self.slipPage)
        self.normalGroup.setObjectName(u"normalGroup")
        self.normalGroup.setCheckable(True)
        self.normalGroup.setChecked(False)
        self.normalFormLayout = QFormLayout(self.normalGroup)
        self.normalFormLayout.setObjectName(u"normalFormLayout")
        self.normalVectorLabel = QLabel(self.normalGroup)
        self.normalVectorLabel.setObjectName(u"normalVectorLabel")

        self.normalFormLayout.setWidget(0, QFormLayout.ItemRole.LabelRole, self.normalVectorLabel)

        self.normal = VectorWidget(self.normalGroup)
        self.normal.setObjectName(u"normal")

        self.normalFormLayout.setWidget(0, QFormLayout.ItemRole.FieldRole, self.normal)


        self.normalPageLayout.addWidget(self.normalGroup)

        self.stack.addWidget(self.slipPage)
        self.prescribedPage = QWidget()
        self.prescribedPage.setObjectName(u"prescribedPage")
        self.prescribedPageLayout = QVBoxLayout(self.prescribedPage)
        self.prescribedPageLayout.setObjectName(u"prescribedPageLayout")
        self.prescribedPageLayout.setContentsMargins(0, 0, 0, 0)
        self.mfGroup = QGroupBox(self.prescribedPage)
        self.mfGroup.setObjectName(u"mfGroup")
        self.mfGroupLayout = QVBoxLayout(self.mfGroup)
        self.mfGroupLayout.setObjectName(u"mfGroupLayout")
        self.mfList = QListWidget(self.mfGroup)
        self.mfList.setObjectName(u"mfList")
        self.mfList.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

        self.mfGroupLayout.addWidget(self.mfList)

        self.addMfWidget = QWidget(self.mfGroup)
        self.addMfWidget.setObjectName(u"addMfWidget")
        self.addMfLayout = QHBoxLayout(self.addMfWidget)
        self.addMfLayout.setObjectName(u"addMfLayout")
        self.addMfButton = QToolButton(self.addMfWidget)
        self.addMfButton.setObjectName(u"addMfButton")
        self.addMfButton.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)

        self.addMfLayout.addWidget(self.addMfButton)

        self.addMfSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.addMfLayout.addItem(self.addMfSpacer)


        self.mfGroupLayout.addWidget(self.addMfWidget)


        self.prescribedPageLayout.addWidget(self.mfGroup)

        self.stack.addWidget(self.prescribedPage)
        self.rigidBodyPage = QWidget()
        self.rigidBodyPage.setObjectName(u"rigidBodyPage")
        self.rigidBodyPageLayout = QVBoxLayout(self.rigidBodyPage)
        self.rigidBodyPageLayout.setObjectName(u"rigidBodyPageLayout")
        self.rigidBodyPageLayout.setContentsMargins(0, 0, 0, 0)
        self.verticalSpacer = QSpacerItem(20, 40, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.rigidBodyPageLayout.addItem(self.verticalSpacer)

        self.widget = QWidget(self.rigidBodyPage)
        self.widget.setObjectName(u"widget")
        self.horizontalLayout = QHBoxLayout(self.widget)
        self.horizontalLayout.setObjectName(u"horizontalLayout")
        self.horizontalSpacer = QSpacerItem(0, 0, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.horizontalLayout.addItem(self.horizontalSpacer)

        self.editRigidBodyButton = QPushButton(self.widget)
        self.editRigidBodyButton.setObjectName(u"editRigidBodyButton")

        self.horizontalLayout.addWidget(self.editRigidBodyButton)

        self.horizontalSpacer_2 = QSpacerItem(0, 0, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.horizontalLayout.addItem(self.horizontalSpacer_2)


        self.rigidBodyPageLayout.addWidget(self.widget)

        self.rigidBodySpacer = QSpacerItem(20, 40, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.rigidBodyPageLayout.addItem(self.rigidBodySpacer)

        self.stack.addWidget(self.rigidBodyPage)

        self.verticalLayout.addWidget(self.stack)

        self.buttonBox = QDialogButtonBox(PointMotionDialog)
        self.buttonBox.setObjectName(u"buttonBox")
        self.buttonBox.setStandardButtons(QDialogButtonBox.StandardButton.Cancel|QDialogButtonBox.StandardButton.Ok)

        self.verticalLayout.addWidget(self.buttonBox)


        self.retranslateUi(PointMotionDialog)

        self.stack.setCurrentIndex(0)


        QMetaObject.connectSlotsByName(PointMotionDialog)
    # setupUi

    def retranslateUi(self, PointMotionDialog):
        PointMotionDialog.setWindowTitle(QCoreApplication.translate("PointMotionDialog", u"Point Motion", None))
        self.typeTextLabel.setText(QCoreApplication.translate("PointMotionDialog", u"Point Motion Type :", None))
        self.typeLabel.setText("")
        self.changeButton.setText(QCoreApplication.translate("PointMotionDialog", u"Change", None))
        self.normalGroup.setTitle(QCoreApplication.translate("PointMotionDialog", u"Use Fixed Normal Vector", None))
        self.normalVectorLabel.setText(QCoreApplication.translate("PointMotionDialog", u"Normal Vector", None))
        self.mfGroup.setTitle(QCoreApplication.translate("PointMotionDialog", u"Motion Functions", None))
        self.addMfButton.setText(QCoreApplication.translate("PointMotionDialog", u"Add Motion Function", None))
        self.editRigidBodyButton.setText(QCoreApplication.translate("PointMotionDialog", u"Edit Rigid Body Motion", None))
    # retranslateUi

