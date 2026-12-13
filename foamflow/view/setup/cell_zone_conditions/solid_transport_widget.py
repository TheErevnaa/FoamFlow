# -*- coding: utf-8 -*-
"""Solid thermal transport group for a solid Region Condition (MOD-013).

Mirrors what v13 solid/anisotropic/anisotropic.C reads: a default coordinate
system, an optional boundaryAligned switch and optional per-zone coordinate
systems. 'Default' stores nothing, so the case keeps v13's isotropic default.
"""
from PySide6.QtWidgets import (QCheckBox, QComboBox, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QVBoxLayout, QWidget)

from foamflow.coredb import coredb

_XMLNS = 'https://foamflow.org'


class _CoordinateSystemEdit(QGroupBox):
    """origin, rotation type (axes: e3 + e1 | cylindrical: e3), e3, e1."""

    def __init__(self, title, parent=None, name='solidCs'):
        super().__init__(title, parent)
        self.setObjectName(name)   # AB1.FXP2: the harvest addresses the rotation combo by name
        grid = QGridLayout(self)
        self.origin = [QLineEdit('0') for _ in range(3)]
        self.e3 = [QLineEdit(v) for v in ('0', '0', '1')]
        self.e1 = [QLineEdit(v) for v in ('1', '0', '0')]
        self.rotationType = QComboBox()
        self.rotationType.setObjectName(name + 'RotationType')
        self.rotationType.addItem(self.tr('Axes (e3, e1)'), 'axes')
        self.rotationType.addItem(self.tr('Cylindrical (axis e3)'), 'cylindrical')
        grid.addWidget(QLabel(self.tr('Origin')), 0, 0)
        grid.addWidget(QLabel(self.tr('Rotation')), 1, 0)
        grid.addWidget(self.rotationType, 1, 1, 1, 3)
        grid.addWidget(QLabel('e3'), 2, 0)
        self._e1Label = QLabel('e1')
        grid.addWidget(self._e1Label, 3, 0)
        for i in range(3):
            grid.addWidget(self.origin[i], 0, 1 + i)
            grid.addWidget(self.e3[i], 2, 1 + i)
            grid.addWidget(self.e1[i], 3, 1 + i)
        self.rotationType.currentIndexChanged.connect(self._typeChanged)
        self._typeChanged()

    def _typeChanged(self):
        axes = self.rotationType.currentData() == 'axes'
        self._e1Label.setVisible(axes)
        for e in self.e1:
            e.setVisible(axes)

    def values(self):
        return {'origin': [e.text() for e in self.origin], 'rotation_type': self.rotationType.currentData(),
                'e3': [e.text() for e in self.e3], 'e1': [e.text() for e in self.e1]}
    def load(self, db, xp):
        for tag, edits in (('origin', self.origin), ('e3', self.e3), ('e1', self.e1)):
            if db.exists(f'{xp}/{tag}'):
                for c, e in zip('xyz', edits):
                    e.setText(db.getValue(f'{xp}/{tag}/{c}'))
        i = self.rotationType.findData(db.getValue(xp + '/rotationType') or 'axes')
        self.rotationType.setCurrentIndex(max(i, 0))


class SolidTransportWidget(QGroupBox):
    """Model: Default | isotropic | anisotropic, plus the anisotropic coefficients."""

    def __init__(self, rxpath, parent=None):
        super().__init__(parent)
        self.setTitle(self.tr('Solid Thermal Transport'))
        self.setObjectName('solidTransportGroup')
        self._xpath = rxpath + '/solidTransport'
        self._zones = []   # (nameEdit, _CoordinateSystemEdit)

        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        row.addWidget(QLabel(self.tr('Model')))
        self.model = QComboBox()
        self.model.setObjectName('solidTransportModel')
        self.model.addItem(self.tr('Default (isotropic)'), '')
        self.model.addItem(self.tr('Isotropic'), 'isotropic')
        self.model.addItem(self.tr('Anisotropic'), 'anisotropic')
        row.addWidget(self.model, 1)
        layout.addLayout(row)

        self._aniso = QWidget()
        al = QVBoxLayout(self._aniso)
        al.setContentsMargins(0, 0, 0, 0)
        self.boundaryAligned = QCheckBox(self.tr('Enforce boundary alignment of kappa'))
        self.boundaryAligned.setObjectName('solidBoundaryAligned')
        al.addWidget(self.boundaryAligned)
        self.cs = _CoordinateSystemEdit(self.tr('Default coordinate system'))
        al.addWidget(self.cs)
        self._zonesBox = QGroupBox(self.tr('Zone coordinate systems'))
        self._zonesLayout = QVBoxLayout(self._zonesBox)
        add = QPushButton(self.tr('Add zone'))
        add.clicked.connect(lambda: self._addZone())
        self._zonesLayout.addWidget(add)
        al.addWidget(self._zonesBox)
        layout.addWidget(self._aniso)

        self.model.currentIndexChanged.connect(self._modelChanged)
        self._modelChanged()

    def _modelChanged(self):
        self._aniso.setVisible(self.model.currentData() == 'anisotropic')

    def _addZone(self, name=''):
        box = QGroupBox()
        v = QVBoxLayout(box)
        h = QHBoxLayout()
        h.addWidget(QLabel(self.tr('Cell zone')))
        nameEdit = QLineEdit(name)
        h.addWidget(nameEdit, 1)
        rm = QPushButton(self.tr('Remove'))
        h.addWidget(rm)
        v.addLayout(h)
        cs = _CoordinateSystemEdit(self.tr('Coordinate system'), name='solidZoneCs')
        v.addWidget(cs)
        self._zonesLayout.addWidget(box)
        entry = (nameEdit, cs)
        self._zones.append(entry)

        def remove():
            self._zones.remove(entry)
            box.setParent(None)
            box.deleteLater()
        rm.clicked.connect(remove)
        return entry

    def load(self):
        db = coredb.CoreDB()
        if not db.exists(self._xpath):
            self.model.setCurrentIndex(0)
            return
        i = self.model.findData(db.getValue(self._xpath + '/model') or 'isotropic')
        self.model.setCurrentIndex(max(i, 1))
        # FA-A04-1: isotropic is saved without boundaryAligned (xsd minOccurs=0)
        self.boundaryAligned.setChecked(db.exists(self._xpath + '/boundaryAligned')
                                        and db.getValue(self._xpath + '/boundaryAligned') == 'true')
        if db.exists(self._xpath + '/coordinateSystem'):
            self.cs.load(db, self._xpath + '/coordinateSystem')
        n = 1
        while db.exists(f'{self._xpath}/zone[{n}]'):
            zx = f'{self._xpath}/zone[{n}]'
            nameEdit, cs = self._addZone(db.getValue(zx + '/name'))
            cs.load(db, zx + '/coordinateSystem')
            n += 1

    def values(self):
        """The region.solid_transport settings of cell_zones.condition.set."""
        return {'model': self.model.currentData(), 'boundary_aligned': self.boundaryAligned.isChecked(),
                'coordinate_system': self.cs.values(),
                'zones': [{'name': nameEdit.text(), 'coordinate_system': cs.values()}
                          for nameEdit, cs in self._zones]}
