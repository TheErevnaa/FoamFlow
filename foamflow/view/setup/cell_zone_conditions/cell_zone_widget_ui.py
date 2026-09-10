# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'cell_zone_widget.ui'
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
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QSizePolicy,
    QVBoxLayout, QWidget)

class Ui_CellZoneWidget(object):
    def setupUi(self, CellZoneWidget):
        if not CellZoneWidget.objectName():
            CellZoneWidget.setObjectName(u"CellZoneWidget")
        CellZoneWidget.resize(400, 40)
        self.horizontalLayout_2 = QHBoxLayout(CellZoneWidget)
        self.horizontalLayout_2.setObjectName(u"horizontalLayout_2")
        self.horizontalLayout_2.setContentsMargins(-1, 4, -1, 4)
        self.widget_2 = QWidget(CellZoneWidget)
        self.widget_2.setObjectName(u"widget_2")
        self.widget_2.setMinimumSize(QSize(32, 32))
        self.widget_2.setMaximumSize(QSize(32, 32))
        self.horizontalLayout_3 = QHBoxLayout(self.widget_2)
        self.horizontalLayout_3.setObjectName(u"horizontalLayout_3")
        self.horizontalLayout_3.setContentsMargins(0, 2, 0, 0)
        self.tag = QLabel(self.widget_2)
        self.tag.setObjectName(u"tag")
        sizePolicy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        sizePolicy.setHorizontalStretch(0)
        sizePolicy.setVerticalStretch(0)
        sizePolicy.setHeightForWidth(self.tag.sizePolicy().hasHeightForWidth())
        self.tag.setSizePolicy(sizePolicy)
        self.tag.setMinimumSize(QSize(24, 24))
        self.tag.setMaximumSize(QSize(24, 24))
        self.tag.setStyleSheet(u"background-color:skyblue; border-radius:12px")

        self.horizontalLayout_3.addWidget(self.tag)


        self.horizontalLayout_2.addWidget(self.widget_2)

        self.widget = QWidget(CellZoneWidget)
        self.widget.setObjectName(u"widget")
        self.verticalLayout = QVBoxLayout(self.widget)
        self.verticalLayout.setSpacing(0)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.verticalLayout.setContentsMargins(0, 0, 0, 0)
        self.name = QLabel(self.widget)
        self.name.setObjectName(u"name")
        font = QFont()
        font.setPointSize(9)
        font.setBold(True)
        self.name.setFont(font)

        self.verticalLayout.addWidget(self.name)

        self.type = QLabel(self.widget)
        self.type.setObjectName(u"type")
        self.type.setStyleSheet(u"color:grey")

        self.verticalLayout.addWidget(self.type)


        self.horizontalLayout_2.addWidget(self.widget)


        self.retranslateUi(CellZoneWidget)

        QMetaObject.connectSlotsByName(CellZoneWidget)
    # setupUi

    def retranslateUi(self, CellZoneWidget):
        CellZoneWidget.setWindowTitle(QCoreApplication.translate("CellZoneWidget", u"Form", None))
        self.tag.setText("")
        self.name.setText(QCoreApplication.translate("CellZoneWidget", u"TextLabel", None))
        self.type.setText(QCoreApplication.translate("CellZoneWidget", u"TextLabel", None))
    # retranslateUi

