# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'valve_dialog.ui'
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
from PySide6.QtWidgets import (QAbstractButton, QApplication, QComboBox, QDialog,
    QDialogButtonBox, QFormLayout, QLabel, QLineEdit,
    QSizePolicy, QVBoxLayout, QWidget)

class Ui_ValveDialog(object):
    def setupUi(self, ValveDialog):
        if not ValveDialog.objectName():
            ValveDialog.setObjectName(u"ValveDialog")
        ValveDialog.resize(440, 460)
        self.formLayout = QFormLayout(ValveDialog)
        self.formLayout.setObjectName(u"formLayout")
        self.nameLabel = QLabel(ValveDialog)
        self.nameLabel.setObjectName(u"nameLabel")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.LabelRole, self.nameLabel)

        self.name = QLineEdit(ValveDialog)
        self.name.setObjectName(u"name")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.FieldRole, self.name)

        self.patchesLabel = QLabel(ValveDialog)
        self.patchesLabel.setObjectName(u"patchesLabel")

        self.formLayout.setWidget(1, QFormLayout.ItemRole.LabelRole, self.patchesLabel)

        self.patches = QLineEdit(ValveDialog)
        self.patches.setObjectName(u"patches")

        self.formLayout.setWidget(1, QFormLayout.ItemRole.FieldRole, self.patches)

        self.axisLabel = QLabel(ValveDialog)
        self.axisLabel.setObjectName(u"axisLabel")

        self.formLayout.setWidget(2, QFormLayout.ItemRole.LabelRole, self.axisLabel)

        self.axis = QLineEdit(ValveDialog)
        self.axis.setObjectName(u"axis")

        self.formLayout.setWidget(2, QFormLayout.ItemRole.FieldRole, self.axis)

        self.minLiftLabel = QLabel(ValveDialog)
        self.minLiftLabel.setObjectName(u"minLiftLabel")

        self.formLayout.setWidget(3, QFormLayout.ItemRole.LabelRole, self.minLiftLabel)

        self.minLift = QLineEdit(ValveDialog)
        self.minLift.setObjectName(u"minLift")

        self.formLayout.setWidget(3, QFormLayout.ItemRole.FieldRole, self.minLift)

        self.frozenLabel = QLabel(ValveDialog)
        self.frozenLabel.setObjectName(u"frozenLabel")

        self.formLayout.setWidget(4, QFormLayout.ItemRole.LabelRole, self.frozenLabel)

        self.frozen = QLineEdit(ValveDialog)
        self.frozen.setObjectName(u"frozen")

        self.formLayout.setWidget(4, QFormLayout.ItemRole.FieldRole, self.frozen)

        self.travelLabel = QLabel(ValveDialog)
        self.travelLabel.setObjectName(u"travelLabel")

        self.formLayout.setWidget(5, QFormLayout.ItemRole.LabelRole, self.travelLabel)

        self.travel = QLineEdit(ValveDialog)
        self.travel.setObjectName(u"travel")

        self.formLayout.setWidget(5, QFormLayout.ItemRole.FieldRole, self.travel)

        self.cosineLabel = QLabel(ValveDialog)
        self.cosineLabel.setObjectName(u"cosineLabel")

        self.formLayout.setWidget(6, QFormLayout.ItemRole.LabelRole, self.cosineLabel)

        self.cosine = QLineEdit(ValveDialog)
        self.cosine.setObjectName(u"cosine")

        self.formLayout.setWidget(6, QFormLayout.ItemRole.FieldRole, self.cosine)

        self.outOfBoundsLabel = QLabel(ValveDialog)
        self.outOfBoundsLabel.setObjectName(u"outOfBoundsLabel")

        self.formLayout.setWidget(7, QFormLayout.ItemRole.LabelRole, self.outOfBoundsLabel)

        self.outOfBounds = QComboBox(ValveDialog)
        self.outOfBounds.setObjectName(u"outOfBounds")

        self.formLayout.setWidget(7, QFormLayout.ItemRole.FieldRole, self.outOfBounds)

        self.interpLabel = QLabel(ValveDialog)
        self.interpLabel.setObjectName(u"interpLabel")

        self.formLayout.setWidget(8, QFormLayout.ItemRole.LabelRole, self.interpLabel)

        self.interp = QLineEdit(ValveDialog)
        self.interp.setObjectName(u"interp")

        self.formLayout.setWidget(8, QFormLayout.ItemRole.FieldRole, self.interp)

        self.liftTableLabel = QLabel(ValveDialog)
        self.liftTableLabel.setObjectName(u"liftTableLabel")

        self.formLayout.setWidget(9, QFormLayout.ItemRole.SpanningRole, self.liftTableLabel)

        self.liftTableContainer = QWidget(ValveDialog)
        self.liftTableContainer.setObjectName(u"liftTableContainer")
        self.liftTableLayout = QVBoxLayout(self.liftTableContainer)
        self.liftTableLayout.setObjectName(u"liftTableLayout")
        self.liftTableLayout.setContentsMargins(0, 0, 0, 0)

        self.formLayout.setWidget(10, QFormLayout.ItemRole.SpanningRole, self.liftTableContainer)

        self.buttonBox = QDialogButtonBox(ValveDialog)
        self.buttonBox.setObjectName(u"buttonBox")
        self.buttonBox.setStandardButtons(QDialogButtonBox.Cancel|QDialogButtonBox.Ok)

        self.formLayout.setWidget(11, QFormLayout.ItemRole.SpanningRole, self.buttonBox)


        self.retranslateUi(ValveDialog)

        QMetaObject.connectSlotsByName(ValveDialog)
    # setupUi

    def retranslateUi(self, ValveDialog):
        ValveDialog.setWindowTitle(QCoreApplication.translate("ValveDialog", u"Valve", None))
        self.nameLabel.setText(QCoreApplication.translate("ValveDialog", u"Name", None))
        self.patchesLabel.setText(QCoreApplication.translate("ValveDialog", u"Patches (space-separated)", None))
        self.axisLabel.setText(QCoreApplication.translate("ValveDialog", u"Axis (x y z)", None))
        self.minLiftLabel.setText(QCoreApplication.translate("ValveDialog", u"Min Lift", None))
        self.frozenLabel.setText(QCoreApplication.translate("ValveDialog", u"Moving Frozen Layer", None))
        self.travelLabel.setText(QCoreApplication.translate("ValveDialog", u"Travel Interval", None))
        self.cosineLabel.setText(QCoreApplication.translate("ValveDialog", u"Cosine Scale", None))
        self.outOfBoundsLabel.setText(QCoreApplication.translate("ValveDialog", u"Out Of Bounds", None))
        self.interpLabel.setText(QCoreApplication.translate("ValveDialog", u"Interpolation", None))
        self.liftTableLabel.setText(QCoreApplication.translate("ValveDialog", u"Lift table (crank angle \u2192 lift):", None))
    # retranslateUi

