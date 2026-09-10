#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QWidget

from foamflow.base.dynamic_mesh.restraint import Restraint, RestraintType

from .restraint_widget_ui import Ui_RestraintWidget


RESTRAINT_TYPE_NAMES = {
    RestraintType.SIMPLE_DAMPER: 'Damper',
    RestraintType.TRANSLATIONAL_SPRING: 'Spring',
    RestraintType.ROTATIONAL_SPRING: 'R.Spring',
    RestraintType.SPHERICAL_ANGULAR_DAMPER: 'Sph.Damper',
    RestraintType.EXTERNAL_FORCE: 'Ext.Force',
}


class RestraintWidget(QWidget):
    def __init__(self, restraint: Restraint):
        super().__init__()

        self._restraint = restraint

        self._ui = Ui_RestraintWidget()
        self._ui.setupUi(self)

        self.setFixedHeight(48)
        self.load()

    @property
    def restraint(self) -> Restraint:
        return self._restraint

    def load(self):
        r = self._restraint
        self._ui.nameLabel.setText(RESTRAINT_TYPE_NAMES.get(r.restraintType, str(r.restraintType.value)))

        if r.restraintType == RestraintType.SIMPLE_DAMPER:
            self._ui.detailLabel.setText(f'{r.dampingConstant} Ns/m')
        elif r.restraintType == RestraintType.TRANSLATIONAL_SPRING:
            self._ui.detailLabel.setText(f'{r.restLength} m')
        elif r.restraintType == RestraintType.ROTATIONAL_SPRING:
            self._ui.detailLabel.setText(str(r.axis))
        elif r.restraintType == RestraintType.SPHERICAL_ANGULAR_DAMPER:
            self._ui.detailLabel.setText(f'{r.dampingConstant} Nms/rad')
        elif r.restraintType == RestraintType.EXTERNAL_FORCE:
            self._ui.detailLabel.setText(f'{r.force} N')
