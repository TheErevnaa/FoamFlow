# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'scaffolds_page.ui'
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
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel,
    QListWidget, QListWidgetItem, QPushButton, QSizePolicy,
    QSpacerItem, QToolButton, QVBoxLayout, QWidget)

class Ui_ScaffoldsPage(object):
    def setupUi(self, ScaffoldsPage):
        if not ScaffoldsPage.objectName():
            ScaffoldsPage.setObjectName(u"ScaffoldsPage")
        ScaffoldsPage.resize(400, 300)
        self.verticalLayout = QVBoxLayout(ScaffoldsPage)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.title = QLabel(ScaffoldsPage)
        self.title.setObjectName(u"title")
        self.title.setMinimumSize(QSize(0, 24))
        font = QFont()
        font.setPointSize(12)
        font.setBold(True)
        self.title.setFont(font)

        self.verticalLayout.addWidget(self.title)

        self.line = QFrame(ScaffoldsPage)
        self.line.setObjectName(u"line")
        self.line.setFrameShape(QFrame.Shape.HLine)
        self.line.setFrameShadow(QFrame.Shadow.Sunken)

        self.verticalLayout.addWidget(self.line)

        self.list = QListWidget(ScaffoldsPage)
        self.list.setObjectName(u"list")

        self.verticalLayout.addWidget(self.list)

        self.widget_2 = QWidget(ScaffoldsPage)
        self.widget_2.setObjectName(u"widget_2")
        self.horizontalLayout_4 = QHBoxLayout(self.widget_2)
        self.horizontalLayout_4.setObjectName(u"horizontalLayout_4")
        self.horizontalSpacer = QSpacerItem(0, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.horizontalLayout_4.addItem(self.horizontalSpacer)

        self.add = QToolButton(self.widget_2)
        self.add.setObjectName(u"add")
        sizePolicy = QSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        sizePolicy.setHorizontalStretch(75)
        sizePolicy.setVerticalStretch(24)
        sizePolicy.setHeightForWidth(self.add.sizePolicy().hasHeightForWidth())
        self.add.setSizePolicy(sizePolicy)
        self.add.setMinimumSize(QSize(75, 24))
        self.add.setMaximumSize(QSize(75, 24))
        self.add.setPopupMode(QToolButton.InstantPopup)

        self.horizontalLayout_4.addWidget(self.add)

        self.edit = QPushButton(self.widget_2)
        self.edit.setObjectName(u"edit")
        self.edit.setEnabled(False)

        self.horizontalLayout_4.addWidget(self.edit)

        self.delete_ = QPushButton(self.widget_2)
        self.delete_.setObjectName(u"delete_")
        self.delete_.setEnabled(False)

        self.horizontalLayout_4.addWidget(self.delete_)


        self.verticalLayout.addWidget(self.widget_2)


        self.retranslateUi(ScaffoldsPage)

        QMetaObject.connectSlotsByName(ScaffoldsPage)
    # setupUi

    def retranslateUi(self, ScaffoldsPage):
        ScaffoldsPage.setWindowTitle(QCoreApplication.translate("ScaffoldsPage", u"Form", None))
        self.title.setText(QCoreApplication.translate("ScaffoldsPage", u"Surfaces", None))
        self.add.setText(QCoreApplication.translate("ScaffoldsPage", u"&Add", None))
        self.edit.setText(QCoreApplication.translate("ScaffoldsPage", u"&Edit", None))
        self.delete_.setText(QCoreApplication.translate("ScaffoldsPage", u"&Delete", None))
    # retranslateUi

