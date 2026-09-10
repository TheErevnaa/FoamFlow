# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'open_channel_outlet_dialog.ui'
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
from PySide6.QtWidgets import (QApplication, QDialog, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QSizePolicy,
    QSpacerItem, QVBoxLayout, QWidget)

class Ui_OpenChannelOutletDialog(object):
    def setupUi(self, OpenChannelOutletDialog):
        if not OpenChannelOutletDialog.objectName():
            OpenChannelOutletDialog.setObjectName(u"OpenChannelOutletDialog")
        OpenChannelOutletDialog.resize(420, 106)
        OpenChannelOutletDialog.setMinimumSize(QSize(420, 0))
        self.verticalLayout_2 = QVBoxLayout(OpenChannelOutletDialog)
        self.verticalLayout_2.setObjectName(u"verticalLayout_2")
        self.dialogContents = QWidget(OpenChannelOutletDialog)
        self.dialogContents.setObjectName(u"dialogContents")
        self.verticalLayout_4 = QVBoxLayout(self.dialogContents)
        self.verticalLayout_4.setObjectName(u"verticalLayout_4")
        self.verticalLayout_4.setContentsMargins(0, 0, 0, 0)
        self.widget = QWidget(self.dialogContents)
        self.widget.setObjectName(u"widget")
        self.formLayout = QFormLayout(self.widget)
        self.formLayout.setObjectName(u"formLayout")
        self.label = QLabel(self.widget)
        self.label.setObjectName(u"label")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.LabelRole, self.label)

        self.meanVelocity = QLineEdit(self.widget)
        self.meanVelocity.setObjectName(u"meanVelocity")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.FieldRole, self.meanVelocity)


        self.verticalLayout_4.addWidget(self.widget)


        self.verticalLayout_2.addWidget(self.dialogContents)

        self.widget_4 = QWidget(OpenChannelOutletDialog)
        self.widget_4.setObjectName(u"widget_4")
        self.horizontalLayout_5 = QHBoxLayout(self.widget_4)
        self.horizontalLayout_5.setObjectName(u"horizontalLayout_5")
        self.horizontalLayout_5.setContentsMargins(-1, -1, 0, -1)
        self.horizontalSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.horizontalLayout_5.addItem(self.horizontalSpacer)

        self.ok = QPushButton(self.widget_4)
        self.ok.setObjectName(u"ok")

        self.horizontalLayout_5.addWidget(self.ok)

        self.cancel = QPushButton(self.widget_4)
        self.cancel.setObjectName(u"cancel")

        self.horizontalLayout_5.addWidget(self.cancel)


        self.verticalLayout_2.addWidget(self.widget_4)


        self.retranslateUi(OpenChannelOutletDialog)
        self.cancel.clicked.connect(OpenChannelOutletDialog.reject)

        QMetaObject.connectSlotsByName(OpenChannelOutletDialog)
    # setupUi

    def retranslateUi(self, OpenChannelOutletDialog):
        OpenChannelOutletDialog.setWindowTitle(QCoreApplication.translate("OpenChannelOutletDialog", u"Open Channel Outlet Boundary Condition", None))
        self.label.setText(QCoreApplication.translate("OpenChannelOutletDialog", u"Mean Velocity, U<sub>mean</sub> (m/s)", None))
        self.ok.setText(QCoreApplication.translate("OpenChannelOutletDialog", u"OK", None))
        self.cancel.setText(QCoreApplication.translate("OpenChannelOutletDialog", u"Cancel", None))
    # retranslateUi

