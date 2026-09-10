# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'copy_dialog.ui'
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
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QFormLayout,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QPushButton, QSizePolicy,
    QSpacerItem, QVBoxLayout, QWidget)

class Ui_CopyDialog(object):
    def setupUi(self, CopyDialog):
        if not CopyDialog.objectName():
            CopyDialog.setObjectName(u"CopyDialog")
        CopyDialog.resize(400, 300)
        self.verticalLayout_3 = QVBoxLayout(CopyDialog)
        self.verticalLayout_3.setObjectName(u"verticalLayout_3")
        self.widget_3 = QWidget(CopyDialog)
        self.widget_3.setObjectName(u"widget_3")
        self.formLayout = QFormLayout(self.widget_3)
        self.formLayout.setObjectName(u"formLayout")
        self.widget = QWidget(self.widget_3)
        self.widget.setObjectName(u"widget")
        self.verticalLayout = QVBoxLayout(self.widget)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.verticalLayout.setContentsMargins(0, 0, 4, -1)
        self.label = QLabel(self.widget)
        self.label.setObjectName(u"label")

        self.verticalLayout.addWidget(self.label)


        self.formLayout.setWidget(0, QFormLayout.ItemRole.LabelRole, self.widget)

        self.source = QLineEdit(self.widget_3)
        self.source.setObjectName(u"source")
        self.source.setEnabled(False)

        self.formLayout.setWidget(0, QFormLayout.ItemRole.FieldRole, self.source)


        self.verticalLayout_3.addWidget(self.widget_3)

        self.groupBox = QGroupBox(CopyDialog)
        self.groupBox.setObjectName(u"groupBox")
        self.verticalLayout_2 = QVBoxLayout(self.groupBox)
        self.verticalLayout_2.setObjectName(u"verticalLayout_2")
        self.formLayout_2 = QFormLayout()
        self.formLayout_2.setObjectName(u"formLayout_2")
        self.label_2 = QLabel(self.groupBox)
        self.label_2.setObjectName(u"label_2")

        self.formLayout_2.setWidget(0, QFormLayout.ItemRole.LabelRole, self.label_2)

        self.targetFilter = QLineEdit(self.groupBox)
        self.targetFilter.setObjectName(u"targetFilter")

        self.formLayout_2.setWidget(0, QFormLayout.ItemRole.FieldRole, self.targetFilter)


        self.verticalLayout_2.addLayout(self.formLayout_2)

        self.targets = QListWidget(self.groupBox)
        self.targets.setObjectName(u"targets")
        self.targets.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.targets.setSortingEnabled(True)

        self.verticalLayout_2.addWidget(self.targets)


        self.verticalLayout_3.addWidget(self.groupBox)

        self.widget_4 = QWidget(CopyDialog)
        self.widget_4.setObjectName(u"widget_4")
        self.horizontalLayout_3 = QHBoxLayout(self.widget_4)
        self.horizontalLayout_3.setObjectName(u"horizontalLayout_3")
        self.horizontalLayout_3.setContentsMargins(-1, -1, 0, -1)
        self.horizontalSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.horizontalLayout_3.addItem(self.horizontalSpacer)

        self.copy = QPushButton(self.widget_4)
        self.copy.setObjectName(u"copy")

        self.horizontalLayout_3.addWidget(self.copy)

        self.close = QPushButton(self.widget_4)
        self.close.setObjectName(u"close")

        self.horizontalLayout_3.addWidget(self.close)


        self.verticalLayout_3.addWidget(self.widget_4)


        self.retranslateUi(CopyDialog)

        self.copy.setDefault(True)


        QMetaObject.connectSlotsByName(CopyDialog)
    # setupUi

    def retranslateUi(self, CopyDialog):
        CopyDialog.setWindowTitle(QCoreApplication.translate("CopyDialog", u"Copy Cell Zone Conditions", None))
        self.label.setText(QCoreApplication.translate("CopyDialog", u"Source", None))
        self.groupBox.setTitle(QCoreApplication.translate("CopyDialog", u"Select Targets", None))
        self.label_2.setText(QCoreApplication.translate("CopyDialog", u"Filter", None))
        self.copy.setText(QCoreApplication.translate("CopyDialog", u"Copy", None))
        self.close.setText(QCoreApplication.translate("CopyDialog", u"Close", None))
    # retranslateUi

