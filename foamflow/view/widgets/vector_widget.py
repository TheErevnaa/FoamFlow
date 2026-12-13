#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QWidget, QHBoxLayout, QLabel

from foamflow.base.xml_helper import Vector
from widgets.pfloat_line_edit import PFloatLineEdit


class VectorWidget(QWidget):
    def __init__(self, parent):
        super().__init__(parent)

        self._x = PFloatLineEdit('0')
        self._y = PFloatLineEdit('0')
        self._z = PFloatLineEdit('0')
        self._nameComponents()

        layout = QHBoxLayout(self)
        layout.addWidget(QLabel('('))
        layout.addWidget(self._x)
        layout.addWidget(QLabel(','))
        layout.addWidget(self._y)
        layout.addWidget(QLabel(','))
        layout.addWidget(self._z)
        layout.addWidget(QLabel(')'))
        layout.setContentsMargins(0, 0, 0, 0)

    def setObjectName(self, name):
        # The components are named FROM this widget's own name, because a
        # dialog can hold several vectors and they used to be called plain
        # 'x', 'y', 'z' -- every one of them. An objectName that resolves to
        # more than one widget addresses none of them: the harness resolves a
        # control with an untyped `findChild(QWidget, name)`, which returns the
        # first match, so only the FIRST vector in a dialog was reachable and
        # the rest were invisible. RigidBodyMotionDialog and
        # MovingBoundaryPresetDialog hold five vectors each -- twelve of their
        # fifteen components could not be addressed at all.
        #
        # Named here rather than in __init__ because the generated ui code sets
        # the name after construction, so this is the moment it becomes known.
        super().setObjectName(name)
        self._nameComponents()

    def _nameComponents(self):
        base = self.objectName()
        prefix = f'{base}_' if base else ''
        self._x.setObjectName(f'{prefix}x')
        self._y.setObjectName(f'{prefix}y')
        self._z.setObjectName(f'{prefix}z')

    def setVector(self, vector: Vector):
        self._x.setPFloat(vector.x)
        self._y.setPFloat(vector.y)
        self._z.setPFloat(vector.z)

    def vector(self, name):
        return Vector(self._x.pFloat(name), self._y.pFloat(name), self._z.pFloat(name))
