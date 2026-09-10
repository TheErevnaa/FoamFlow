# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'wall_heat_transfer_content.ui'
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
from PySide6.QtWidgets import (QApplication, QFormLayout, QHBoxLayout, QLabel,
    QPushButton, QSizePolicy, QSpacerItem, QVBoxLayout,
    QWidget)

from foamflow.view.setup.boundary_conditions.wall_layers_widget import WallLayersBox
from foamflow.view.widgets.batchable_float_edit import BatchableFloatEdit
from widgets.python_combo_box import PythonComboBox
import resource_rc

class Ui_WallHeatTransferContent(object):
    def setupUi(self, WallHeatTransferContent):
        if not WallHeatTransferContent.objectName():
            WallHeatTransferContent.setObjectName(u"WallHeatTransferContent")
        WallHeatTransferContent.resize(400, 322)
        self.verticalLayout = QVBoxLayout(WallHeatTransferContent)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.widget = QWidget(WallHeatTransferContent)
        self.widget.setObjectName(u"widget")
        self.formLayout_10 = QFormLayout(self.widget)
        self.formLayout_10.setObjectName(u"formLayout_10")
        self.formLayout_10.setContentsMargins(0, 0, 0, 0)
        self.label_13 = QLabel(self.widget)
        self.label_13.setObjectName(u"label_13")

        self.formLayout_10.setWidget(0, QFormLayout.ItemRole.LabelRole, self.label_13)

        self.mode = PythonComboBox(self.widget)
        self.mode.setObjectName(u"mode")

        self.formLayout_10.setWidget(0, QFormLayout.ItemRole.FieldRole, self.mode)


        self.verticalLayout.addWidget(self.widget)

        self.constantTemperature = QWidget(WallHeatTransferContent)
        self.constantTemperature.setObjectName(u"constantTemperature")
        self.formLayout_11 = QFormLayout(self.constantTemperature)
        self.formLayout_11.setObjectName(u"formLayout_11")
        self.formLayout_11.setContentsMargins(0, -1, 0, -1)
        self.label = QLabel(self.constantTemperature)
        self.label.setObjectName(u"label")

        self.formLayout_11.setWidget(0, QFormLayout.ItemRole.LabelRole, self.label)

        self.temperature = BatchableFloatEdit(self.constantTemperature)
        self.temperature.setObjectName(u"temperature")
        sizePolicy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        sizePolicy.setHorizontalStretch(0)
        sizePolicy.setVerticalStretch(0)
        sizePolicy.setHeightForWidth(self.temperature.sizePolicy().hasHeightForWidth())
        self.temperature.setSizePolicy(sizePolicy)

        self.formLayout_11.setWidget(0, QFormLayout.ItemRole.FieldRole, self.temperature)


        self.verticalLayout.addWidget(self.constantTemperature)

        self.constantHeatFlux = QWidget(WallHeatTransferContent)
        self.constantHeatFlux.setObjectName(u"constantHeatFlux")
        self.formLayout_12 = QFormLayout(self.constantHeatFlux)
        self.formLayout_12.setObjectName(u"formLayout_12")
        self.formLayout_12.setContentsMargins(0, -1, 0, -1)
        self.label_2 = QLabel(self.constantHeatFlux)
        self.label_2.setObjectName(u"label_2")

        self.formLayout_12.setWidget(0, QFormLayout.ItemRole.LabelRole, self.label_2)

        self.heatFlux = BatchableFloatEdit(self.constantHeatFlux)
        self.heatFlux.setObjectName(u"heatFlux")
        sizePolicy.setHeightForWidth(self.heatFlux.sizePolicy().hasHeightForWidth())
        self.heatFlux.setSizePolicy(sizePolicy)

        self.formLayout_12.setWidget(0, QFormLayout.ItemRole.FieldRole, self.heatFlux)


        self.verticalLayout.addWidget(self.constantHeatFlux)

        self.temperatureDistribution = QWidget(WallHeatTransferContent)
        self.temperatureDistribution.setObjectName(u"temperatureDistribution")
        self.horizontalLayout = QHBoxLayout(self.temperatureDistribution)
        self.horizontalLayout.setObjectName(u"horizontalLayout")
        self.horizontalLayout.setContentsMargins(0, -1, 0, -1)
        self.label_6 = QLabel(self.temperatureDistribution)
        self.label_6.setObjectName(u"label_6")

        self.horizontalLayout.addWidget(self.label_6)

        self.horizontalSpacer = QSpacerItem(160, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.horizontalLayout.addItem(self.horizontalSpacer)

        self.editTemperatureDistribution = QPushButton(self.temperatureDistribution)
        self.editTemperatureDistribution.setObjectName(u"editTemperatureDistribution")

        self.horizontalLayout.addWidget(self.editTemperatureDistribution)


        self.verticalLayout.addWidget(self.temperatureDistribution)

        self.convection = QWidget(WallHeatTransferContent)
        self.convection.setObjectName(u"convection")
        self.verticalLayout_7 = QVBoxLayout(self.convection)
        self.verticalLayout_7.setObjectName(u"verticalLayout_7")
        self.verticalLayout_7.setContentsMargins(0, -1, 0, -1)
        self.widget_5 = QWidget(self.convection)
        self.widget_5.setObjectName(u"widget_5")
        self.formLayout_13 = QFormLayout(self.widget_5)
        self.formLayout_13.setObjectName(u"formLayout_13")
        self.formLayout_13.setContentsMargins(0, -1, 0, -1)
        self.label_3 = QLabel(self.widget_5)
        self.label_3.setObjectName(u"label_3")

        self.formLayout_13.setWidget(0, QFormLayout.ItemRole.LabelRole, self.label_3)

        self.heatTransferCoefficient = BatchableFloatEdit(self.widget_5)
        self.heatTransferCoefficient.setObjectName(u"heatTransferCoefficient")
        sizePolicy.setHeightForWidth(self.heatTransferCoefficient.sizePolicy().hasHeightForWidth())
        self.heatTransferCoefficient.setSizePolicy(sizePolicy)

        self.formLayout_13.setWidget(0, QFormLayout.ItemRole.FieldRole, self.heatTransferCoefficient)

        self.label_4 = QLabel(self.widget_5)
        self.label_4.setObjectName(u"label_4")

        self.formLayout_13.setWidget(1, QFormLayout.ItemRole.LabelRole, self.label_4)

        self.freeStreamTemperature = BatchableFloatEdit(self.widget_5)
        self.freeStreamTemperature.setObjectName(u"freeStreamTemperature")
        sizePolicy.setHeightForWidth(self.freeStreamTemperature.sizePolicy().hasHeightForWidth())
        self.freeStreamTemperature.setSizePolicy(sizePolicy)

        self.formLayout_13.setWidget(1, QFormLayout.ItemRole.FieldRole, self.freeStreamTemperature)

        self.label_5 = QLabel(self.widget_5)
        self.label_5.setObjectName(u"label_5")

        self.formLayout_13.setWidget(2, QFormLayout.ItemRole.LabelRole, self.label_5)

        self.externalEmissivity = BatchableFloatEdit(self.widget_5)
        self.externalEmissivity.setObjectName(u"externalEmissivity")
        sizePolicy.setHeightForWidth(self.externalEmissivity.sizePolicy().hasHeightForWidth())
        self.externalEmissivity.setSizePolicy(sizePolicy)

        self.formLayout_13.setWidget(2, QFormLayout.ItemRole.FieldRole, self.externalEmissivity)


        self.verticalLayout_7.addWidget(self.widget_5)

        self.wallLayers = WallLayersBox(self.convection)
        self.wallLayers.setObjectName(u"wallLayers")
        self.wallLayers.setCheckable(True)
        self.wallLayers.setChecked(False)

        self.verticalLayout_7.addWidget(self.wallLayers)


        self.verticalLayout.addWidget(self.convection)


        self.retranslateUi(WallHeatTransferContent)

        QMetaObject.connectSlotsByName(WallHeatTransferContent)
    # setupUi

    def retranslateUi(self, WallHeatTransferContent):
        WallHeatTransferContent.setWindowTitle(QCoreApplication.translate("WallHeatTransferContent", u"Form", None))
        self.label_13.setText(QCoreApplication.translate("WallHeatTransferContent", u"Mode", None))
        self.label.setText(QCoreApplication.translate("WallHeatTransferContent", u"Temperature (K)", None))
        self.label_2.setText(QCoreApplication.translate("WallHeatTransferContent", u"Heat Flux (W/\u33a1)", None))
        self.label_6.setText(QCoreApplication.translate("WallHeatTransferContent", u"Temperature Distribution", None))
        self.editTemperatureDistribution.setText(QCoreApplication.translate("WallHeatTransferContent", u"Show/Edit", None))
        self.label_3.setText(QCoreApplication.translate("WallHeatTransferContent", u"Heat Transfer Coefficient (W/\u33a1\u22c5K)", None))
        self.label_4.setText(QCoreApplication.translate("WallHeatTransferContent", u"Free Stream Temperature (K)", None))
        self.label_5.setText(QCoreApplication.translate("WallHeatTransferContent", u"External Emissivity (0~1)", None))
        self.wallLayers.setTitle(QCoreApplication.translate("WallHeatTransferContent", u"Wall Layers", None))
    # retranslateUi

