# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'surface_dialog.ui'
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
from PySide6.QtWidgets import (QApplication, QDialog, QFormLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QSizePolicy, QSpacerItem, QVBoxLayout, QWidget)

from foamflow.view.widgets.vector_component_combo_box import VectorComponentComboBox
from widgets.python_combo_box import PythonComboBox
from widgets.typed_edit import (FloatEdit, MonitorNameEdit)

class Ui_SurfaceDialog(object):
    def setupUi(self, SurfaceDialog):
        if not SurfaceDialog.objectName():
            SurfaceDialog.setObjectName(u"SurfaceDialog")
        SurfaceDialog.resize(303, 290)
        self.verticalLayout_2 = QVBoxLayout(SurfaceDialog)
        self.verticalLayout_2.setObjectName(u"verticalLayout_2")
        self.nameWidget = QWidget(SurfaceDialog)
        self.nameWidget.setObjectName(u"nameWidget")
        self.formLayout_8 = QFormLayout(self.nameWidget)
        self.formLayout_8.setObjectName(u"formLayout_8")
        self.formLayout_8.setContentsMargins(0, 0, 0, 0)
        self.label_1 = QLabel(self.nameWidget)
        self.label_1.setObjectName(u"label_1")

        self.formLayout_8.setWidget(0, QFormLayout.ItemRole.LabelRole, self.label_1)

        self.name = MonitorNameEdit(self.nameWidget)
        self.name.setObjectName(u"name")

        self.formLayout_8.setWidget(0, QFormLayout.ItemRole.FieldRole, self.name)


        self.verticalLayout_2.addWidget(self.nameWidget)

        self.monitor = QGroupBox(SurfaceDialog)
        self.monitor.setObjectName(u"monitor")
        self.verticalLayout = QVBoxLayout(self.monitor)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.properties = QWidget(self.monitor)
        self.properties.setObjectName(u"properties")
        self.formLayout = QFormLayout(self.properties)
        self.formLayout.setObjectName(u"formLayout")
        self.formLayout.setContentsMargins(-1, -1, -1, 0)
        self.label_4 = QLabel(self.properties)
        self.label_4.setObjectName(u"label_4")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.LabelRole, self.label_4)

        self.writeInterval = FloatEdit(self.properties)
        self.writeInterval.setObjectName(u"writeInterval")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.FieldRole, self.writeInterval)

        self.label = QLabel(self.properties)
        self.label.setObjectName(u"label")

        self.formLayout.setWidget(1, QFormLayout.ItemRole.LabelRole, self.label)

        self.reportType = PythonComboBox(self.properties)
        self.reportType.setObjectName(u"reportType")

        self.formLayout.setWidget(1, QFormLayout.ItemRole.FieldRole, self.reportType)

        self.label_2 = QLabel(self.properties)
        self.label_2.setObjectName(u"label_2")

        self.formLayout.setWidget(2, QFormLayout.ItemRole.LabelRole, self.label_2)

        self.field = PythonComboBox(self.properties)
        self.field.setObjectName(u"field")

        self.formLayout.setWidget(2, QFormLayout.ItemRole.FieldRole, self.field)

        self.label_5 = QLabel(self.properties)
        self.label_5.setObjectName(u"label_5")

        self.formLayout.setWidget(3, QFormLayout.ItemRole.LabelRole, self.label_5)

        self.fieldComponent = VectorComponentComboBox(self.properties)
        self.fieldComponent.setObjectName(u"fieldComponent")

        self.formLayout.setWidget(3, QFormLayout.ItemRole.FieldRole, self.fieldComponent)


        self.verticalLayout.addWidget(self.properties)

        self.widget = QWidget(self.monitor)
        self.widget.setObjectName(u"widget")
        self.horizontalLayout = QHBoxLayout(self.widget)
        self.horizontalLayout.setObjectName(u"horizontalLayout")
        self.horizontalLayout.setContentsMargins(9, 0, 9, 9)
        self.label_3 = QLabel(self.widget)
        self.label_3.setObjectName(u"label_3")

        self.horizontalLayout.addWidget(self.label_3)

        self.surface = QLineEdit(self.widget)
        self.surface.setObjectName(u"surface")
        self.surface.setEnabled(False)

        self.horizontalLayout.addWidget(self.surface)

        self.select = QPushButton(self.widget)
        self.select.setObjectName(u"select")

        self.horizontalLayout.addWidget(self.select)


        self.verticalLayout.addWidget(self.widget)


        self.verticalLayout_2.addWidget(self.monitor)

        self.widget_3 = QWidget(SurfaceDialog)
        self.widget_3.setObjectName(u"widget_3")
        self.horizontalLayout_2 = QHBoxLayout(self.widget_3)
        self.horizontalLayout_2.setObjectName(u"horizontalLayout_2")
        self.horizontalLayout_2.setContentsMargins(-1, -1, 0, -1)
        self.horizontalSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.horizontalLayout_2.addItem(self.horizontalSpacer)

        self.ok = QPushButton(self.widget_3)
        self.ok.setObjectName(u"ok")

        self.horizontalLayout_2.addWidget(self.ok)

        self.cancel = QPushButton(self.widget_3)
        self.cancel.setObjectName(u"cancel")

        self.horizontalLayout_2.addWidget(self.cancel)


        self.verticalLayout_2.addWidget(self.widget_3)


        self.retranslateUi(SurfaceDialog)
        self.cancel.clicked.connect(SurfaceDialog.reject)

        QMetaObject.connectSlotsByName(SurfaceDialog)
    # setupUi

    def retranslateUi(self, SurfaceDialog):
        SurfaceDialog.setWindowTitle(QCoreApplication.translate("SurfaceDialog", u"Surface Monitor", None))
        self.label_1.setText(QCoreApplication.translate("SurfaceDialog", u"Name", None))
        self.monitor.setTitle(QCoreApplication.translate("SurfaceDialog", u"Surface Monitor", None))
        self.label_4.setText(QCoreApplication.translate("SurfaceDialog", u"Write Interval", None))
        self.writeInterval.setText("")
        self.label.setText(QCoreApplication.translate("SurfaceDialog", u"Report Type", None))
        self.label_2.setText(QCoreApplication.translate("SurfaceDialog", u"Field", None))
        self.label_5.setText(QCoreApplication.translate("SurfaceDialog", u"Component", None))
        self.label_3.setText(QCoreApplication.translate("SurfaceDialog", u"Surface", None))
        self.select.setText(QCoreApplication.translate("SurfaceDialog", u"Select", None))
        self.ok.setText(QCoreApplication.translate("SurfaceDialog", u"OK", None))
        self.cancel.setText(QCoreApplication.translate("SurfaceDialog", u"Cancel", None))
    # retranslateUi

