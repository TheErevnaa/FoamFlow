# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'motion_function_widget.ui'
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

class Ui_MotionFunctionWidget(object):
    def setupUi(self, MotionFunctionWidget):
        if not MotionFunctionWidget.objectName():
            MotionFunctionWidget.setObjectName(u"MotionFunctionWidget")
        MotionFunctionWidget.resize(300, 48)
        MotionFunctionWidget.setMaximumSize(QSize(16777215, 48))
        self.horizontalLayout = QHBoxLayout(MotionFunctionWidget)
        self.horizontalLayout.setObjectName(u"horizontalLayout")
        self.horizontalLayout.setContentsMargins(-1, 4, -1, 4)
        self.textWidget = QWidget(MotionFunctionWidget)
        self.textWidget.setObjectName(u"textWidget")
        self.textLayout = QVBoxLayout(self.textWidget)
        self.textLayout.setSpacing(0)
        self.textLayout.setObjectName(u"textLayout")
        self.nameLabel = QLabel(self.textWidget)
        self.nameLabel.setObjectName(u"nameLabel")
        font = QFont()
        font.setPointSize(9)
        font.setBold(True)
        self.nameLabel.setFont(font)

        self.textLayout.addWidget(self.nameLabel)

        self.detailLabel = QLabel(self.textWidget)
        self.detailLabel.setObjectName(u"detailLabel")
        self.detailLabel.setStyleSheet(u"color:grey")

        self.textLayout.addWidget(self.detailLabel)


        self.horizontalLayout.addWidget(self.textWidget)


        self.retranslateUi(MotionFunctionWidget)

        QMetaObject.connectSlotsByName(MotionFunctionWidget)
    # setupUi

    def retranslateUi(self, MotionFunctionWidget):
        self.nameLabel.setText("")
        self.detailLabel.setText("")
        pass
    # retranslateUi

