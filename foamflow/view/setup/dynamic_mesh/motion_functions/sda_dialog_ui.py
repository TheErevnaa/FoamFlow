# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'sda_dialog.ui'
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
    QFormLayout, QLabel, QLineEdit, QSizePolicy,
    QVBoxLayout, QWidget)

from foamflow.view.widgets.vector_widget import VectorWidget

class Ui_SDADialog(object):
    def setupUi(self, SDADialog):
        if not SDADialog.objectName():
            SDADialog.setObjectName(u"SDADialog")
        SDADialog.resize(380, 420)
        self.verticalLayout = QVBoxLayout(SDADialog)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.formLayout = QFormLayout()
        self.formLayout.setObjectName(u"formLayout")
        self.cogLabel = QLabel(SDADialog)
        self.cogLabel.setObjectName(u"cogLabel")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.LabelRole, self.cogLabel)

        self.cog = VectorWidget(SDADialog)
        self.cog.setObjectName(u"cog")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.FieldRole, self.cog)

        self.scaleRatioLabel = QLabel(SDADialog)
        self.scaleRatioLabel.setObjectName(u"scaleRatioLabel")

        self.formLayout.setWidget(1, QFormLayout.ItemRole.LabelRole, self.scaleRatioLabel)

        self.scaleRatio = QLineEdit(SDADialog)
        self.scaleRatio.setObjectName(u"scaleRatio")

        self.formLayout.setWidget(1, QFormLayout.ItemRole.FieldRole, self.scaleRatio)

        self.rollAmaxLabel = QLabel(SDADialog)
        self.rollAmaxLabel.setObjectName(u"rollAmaxLabel")

        self.formLayout.setWidget(2, QFormLayout.ItemRole.LabelRole, self.rollAmaxLabel)

        self.rollAmax = QLineEdit(SDADialog)
        self.rollAmax.setObjectName(u"rollAmax")

        self.formLayout.setWidget(2, QFormLayout.ItemRole.FieldRole, self.rollAmax)

        self.rollAminLabel = QLabel(SDADialog)
        self.rollAminLabel.setObjectName(u"rollAminLabel")

        self.formLayout.setWidget(3, QFormLayout.ItemRole.LabelRole, self.rollAminLabel)

        self.rollAmin = QLineEdit(SDADialog)
        self.rollAmin.setObjectName(u"rollAmin")

        self.formLayout.setWidget(3, QFormLayout.ItemRole.FieldRole, self.rollAmin)

        self.heaveALabel = QLabel(SDADialog)
        self.heaveALabel.setObjectName(u"heaveALabel")

        self.formLayout.setWidget(4, QFormLayout.ItemRole.LabelRole, self.heaveALabel)

        self.heaveA = QLineEdit(SDADialog)
        self.heaveA.setObjectName(u"heaveA")

        self.formLayout.setWidget(4, QFormLayout.ItemRole.FieldRole, self.heaveA)

        self.swayALabel = QLabel(SDADialog)
        self.swayALabel.setObjectName(u"swayALabel")

        self.formLayout.setWidget(5, QFormLayout.ItemRole.LabelRole, self.swayALabel)

        self.swayA = QLineEdit(SDADialog)
        self.swayA.setObjectName(u"swayA")

        self.formLayout.setWidget(5, QFormLayout.ItemRole.FieldRole, self.swayA)

        self.QLabel_ = QLabel(SDADialog)
        self.QLabel_.setObjectName(u"QLabel_")

        self.formLayout.setWidget(6, QFormLayout.ItemRole.LabelRole, self.QLabel_)

        self.Q = QLineEdit(SDADialog)
        self.Q.setObjectName(u"Q")

        self.formLayout.setWidget(6, QFormLayout.ItemRole.FieldRole, self.Q)

        self.TpLabel = QLabel(SDADialog)
        self.TpLabel.setObjectName(u"TpLabel")

        self.formLayout.setWidget(7, QFormLayout.ItemRole.LabelRole, self.TpLabel)

        self.Tp = QLineEdit(SDADialog)
        self.Tp.setObjectName(u"Tp")

        self.formLayout.setWidget(7, QFormLayout.ItemRole.FieldRole, self.Tp)

        self.TpnLabel = QLabel(SDADialog)
        self.TpnLabel.setObjectName(u"TpnLabel")

        self.formLayout.setWidget(8, QFormLayout.ItemRole.LabelRole, self.TpnLabel)

        self.Tpn = QLineEdit(SDADialog)
        self.Tpn.setObjectName(u"Tpn")

        self.formLayout.setWidget(8, QFormLayout.ItemRole.FieldRole, self.Tpn)

        self.dTiLabel = QLabel(SDADialog)
        self.dTiLabel.setObjectName(u"dTiLabel")

        self.formLayout.setWidget(9, QFormLayout.ItemRole.LabelRole, self.dTiLabel)

        self.dTi = QLineEdit(SDADialog)
        self.dTi.setObjectName(u"dTi")

        self.formLayout.setWidget(9, QFormLayout.ItemRole.FieldRole, self.dTi)

        self.dTpLabel = QLabel(SDADialog)
        self.dTpLabel.setObjectName(u"dTpLabel")

        self.formLayout.setWidget(10, QFormLayout.ItemRole.LabelRole, self.dTpLabel)

        self.dTp = QLineEdit(SDADialog)
        self.dTp.setObjectName(u"dTp")

        self.formLayout.setWidget(10, QFormLayout.ItemRole.FieldRole, self.dTp)


        self.verticalLayout.addLayout(self.formLayout)

        self.buttonBox = QDialogButtonBox(SDADialog)
        self.buttonBox.setObjectName(u"buttonBox")
        self.buttonBox.setStandardButtons(QDialogButtonBox.Cancel|QDialogButtonBox.Ok)

        self.verticalLayout.addWidget(self.buttonBox)


        self.retranslateUi(SDADialog)

        QMetaObject.connectSlotsByName(SDADialog)
    # setupUi

    def retranslateUi(self, SDADialog):
        SDADialog.setWindowTitle(QCoreApplication.translate("SDADialog", u"Ship Motion (SDA)", None))
        self.cogLabel.setText(QCoreApplication.translate("SDADialog", u"Center of Gravity", None))
        self.scaleRatioLabel.setText(QCoreApplication.translate("SDADialog", u"Model-Scale Ratio (lambda)", None))
        self.rollAmaxLabel.setText(QCoreApplication.translate("SDADialog", u"Max Roll Amplitude (rad)", None))
        self.rollAminLabel.setText(QCoreApplication.translate("SDADialog", u"Min Roll Amplitude (rad)", None))
        self.heaveALabel.setText(QCoreApplication.translate("SDADialog", u"Heave Amplitude (m)", None))
        self.swayALabel.setText(QCoreApplication.translate("SDADialog", u"Sway Amplitude (m)", None))
        self.QLabel_.setText(QCoreApplication.translate("SDADialog", u"Damping Coefficient (Q)", None))
        self.TpLabel.setText(QCoreApplication.translate("SDADialog", u"Liquid Time Period (Tp) (s)", None))
        self.TpnLabel.setText(QCoreApplication.translate("SDADialog", u"Ship Natural Period (Tpn) (s)", None))
        self.dTiLabel.setText(QCoreApplication.translate("SDADialog", u"Reference Time Step (dTi) (s)", None))
        self.dTpLabel.setText(QCoreApplication.translate("SDADialog", u"Tp Increment (dTp) (s)", None))
    # retranslateUi

