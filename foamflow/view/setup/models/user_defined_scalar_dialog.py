#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import Enum, auto

import qasync
from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QRegularExpressionValidator

from widgets.async_message_box import AsyncMessageBox
from widgets.validation.validation import FormValidator

from foamflow.coredb import coredb
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.scalar_model_db import ScalarSpecificationMethod, UserDefinedScalar
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from .user_defined_scalar_dialog_ui import Ui_UserDefinedScalarDialog


RESERVED_FIELDS = [
    'alphat', 'epsilon', 'k', 'nut', 'nuTilda', 'omega',
    'p', 'p_rgh',
    'T',
    'U', 'Ux', 'Uy', 'Uz',
    'rho'
]


ALL_MATERIALS_TEXT = QCoreApplication.translate('UserDefinedScalar', 'All')
ALL_MATERIALS_MID = '0'

SCALAR_SPECIFICATION_METHODS = {
    ScalarSpecificationMethod.CONSTANT:                         QCoreApplication.translate('UserDefinedScalar', 'Constant'),
    # ScalarSpecificationMethod.TURBULENT_VISCOSITY:              QCoreApplication.translate('UserDefinedScalar', 'Turbulent Viscosity'),
    ScalarSpecificationMethod.LAMINAR_AND_TURBULENT_VISCOSITY:  QCoreApplication.translate('UserDefinedScalar', 'Laminar and Turbulent Viscosity')
}


class Mode(Enum):
    Add = auto()
    Edit = auto()


class UserDefinedScalarDialog(ResizableDialog):
    def __init__(self, parent, scalar: UserDefinedScalar):
        super().__init__(parent)
        self._ui = Ui_UserDefinedScalarDialog()
        self._ui.setupUi(self)

        self._scalar = scalar
        self._target = None
        self._mode = Mode.Add

        db = coredb.CoreDB()
        if ModelsDB.anyMultiphaseRegion():
            self._ui.targetLabel.setText(self.tr('Material'))
            self._ui.target.addItem(ALL_MATERIALS_TEXT, ALL_MATERIALS_MID)
            for mid, name, _, _ in MaterialDB.getMaterials():
                self._ui.target.addItem(name, mid)
        elif RegionDB.isMultiRegion():
            # FA-RL1-20: scalarTransport solves on phi (scalarTransport.C:122-134,
            # 216); a solid region has none.
            for rname in db.getRegions():
                if RegionDB.getRegionProperties(rname).isFluid():
                    self._ui.target.addItem(rname)
        else:
            self._ui.basicsLayout.setRowVisible(self._ui.target, False)

        self._ui.specificationMethod.addEnumItems(SCALAR_SPECIFICATION_METHODS)
        # GG-333 / WB-115: schemesField scalar (today) or the field's own name.
        self._ui.schemesField.addItem(self.tr('scalar (shared)'), 'scalar')
        self._ui.schemesField.addItem(self.tr('Field name'), 'field')

        if scalar.fieldName:
            self._ui.fieldName.setEnabled(False)
            self._ui.fieldName.setText(scalar.fieldName)
            self._mode = Mode.Edit
        else:
            self._ui.fieldName.setValidator(QRegularExpressionValidator('^[A-Za-z][A-Za-z0-9]*'))

        self._connectSignalsSlots()
        self._load(scalar)

    def scalar(self) -> UserDefinedScalar:
        self._scalar.fieldName = self._ui.fieldName.text()

        if ModelsDB.anyMultiphaseRegion():
            self._scalar.material = self._ui.target.currentData()
        elif RegionDB.isMultiRegion():
            self._scalar.rname = self._ui.target.currentText()

        self._scalar.specificationMethod = self._ui.specificationMethod.currentData()
        if self._scalar.specificationMethod == ScalarSpecificationMethod.CONSTANT:
            self._scalar.constantDiffusivity = self._ui.diffusivity.text()
        else:
            self._scalar.laminarViscosityCoefficient = self._ui.laminarViscosityCoefficient.text()
            self._scalar.turbulentViscosityCoefficient = self._ui.turbulentViscosityCoefficient.text()

        self._scalar.schemesField = self._ui.schemesField.currentData()
        self._scalar.nCorr = str(self._ui.nCorr.value())

        return self._scalar

    def _connectSignalsSlots(self):
        self._ui.specificationMethod.currentDataChanged.connect(self._specificationMethodChanged)
        self._ui.ok.clicked.connect(self._accept)

    def _load(self, scalar):
        if ModelsDB.anyMultiphaseRegion():
            if scalar.material != '0':
                self._ui.target.setCurrentText(MaterialDB.getName(scalar.material))
            else:
                self._ui.target.setCurrentIndex(0)
        elif RegionDB.isMultiRegion() and scalar.rname:
            self._ui.target.setCurrentText(scalar.rname)

        self._ui.fieldName.setText(scalar.fieldName)
        self._setSpecificationMethod(scalar.specificationMethod)  # DF-22: None = not chosen yet
        self._ui.diffusivity.setText(scalar.constantDiffusivity)
        self._ui.laminarViscosityCoefficient.setText(scalar.laminarViscosityCoefficient)
        self._ui.turbulentViscosityCoefficient.setText(scalar.turbulentViscosityCoefficient)
        self._ui.schemesField.setCurrentIndex(max(0, self._ui.schemesField.findData(scalar.schemesField)))
        self._ui.nCorr.setValue(int(scalar.nCorr) if str(scalar.nCorr).isdigit() else 0)

    def _specificationMethodChanged(self, method):
        self._ui.constant.setVisible(method == ScalarSpecificationMethod.CONSTANT)
        self._ui.laminarAndTurbulentViscosity.setVisible(
            method == ScalarSpecificationMethod.LAMINAR_AND_TURBULENT_VISCOSITY)

    @qasync.asyncSlot()
    async def _accept(self):
        fieldName = self._ui.fieldName.text()

        if fieldName in RESERVED_FIELDS and not self._reservedFieldAllowed(fieldName):
            await AsyncMessageBox().information(self, 'Input Error', 'Field Name is not available.')
            return

        if self._mode == Mode.Add and self.parent().fieldNameExists(fieldName):
            await AsyncMessageBox().information(self, 'Input Error', 'Field Name already exists.')
            return

        validator = FormValidator()
        validator.addRequiredValidation(self._ui.fieldName, self.tr('Field Name'))
        validator.addRequiredValidation(self._ui.diffusivity, self.tr('Diffusivity'))
        validator.addRequiredValidation(self._ui.laminarViscosityCoefficient, self.tr('Laminar Viscosity Coefficient'))
        validator.addRequiredValidation(self._ui.turbulentViscosityCoefficient,
                                        self.tr('Turbulent Viscosity Coefficient'))

        valid, msg = validator.validate()
        if not valid:
            await AsyncMessageBox().information(self, self.tr('Input Error'), msg)
            return

        self.accept()

    def _reservedFieldAllowed(self, fieldName):
        # OpenFOAM's scalarTransport tutorials commonly solve a passive scalar
        # named T with energy disabled. Keep thermal T protected when Energy is on.
        return fieldName == 'T' and not ModelsDB.isEnergyModelOn()


# ---- DF-22 + GW.6 (owner-approved 2026-12-07) -------------------------------------------------------------------
# DF-22: v13 scalarTransport reads `diffusivity` none | constant | viscosity with no default and D / alphal /
# alphat with none (scalarTransport.C:178-193). 'None (pure advection)' is offered; a new scalar starts with no
# method chosen and empty coefficients, and OK refuses until a method is picked (the command refuses the same,
# models.user_defined_scalars.save). GW.6 (widget decision models/14_user_defined_scalar): the Diffusivity and
# Transport Solver groups share one label-column width. Appended so no cited line moves.
SCALAR_SPECIFICATION_METHODS[ScalarSpecificationMethod.NONE] = QCoreApplication.translate(
    'UserDefinedScalar', 'None (pure advection)')

_init_before_df22 = UserDefinedScalarDialog.__init__
_accept_before_df22 = UserDefinedScalarDialog._accept


def _df22_setSpecificationMethod(self, method):
    combo = self._ui.specificationMethod
    if method is None:
        combo.setCurrentIndex(-1)
        self._specificationMethodChanged(None)
    else:
        combo.setCurrentData(method)


def _gw6_alignLabelColumns(self):
    from PySide6.QtWidgets import QFormLayout
    labels = []
    for lay in (self._ui.formLayout_2, self._ui.formLayout_3, self._ui.formLayout_5, self._ui.transportLayout):
        for row in range(lay.rowCount()):
            item = lay.itemAt(row, QFormLayout.ItemRole.LabelRole)
            if item is not None and item.widget() is not None:
                labels.append(item.widget())
    width = max((w.sizeHint().width() for w in labels), default=0)
    for w in labels:
        w.setMinimumWidth(width)


def _df22_init(self, parent, scalar):
    _init_before_df22(self, parent, scalar)
    self._ui.specificationMethod.setPlaceholderText(self.tr('Choose a method'))
    self._ui.diffusivity.setToolTip(self.tr(
        'D in m2/s (scalarTransport.C:185-187). 0 is accepted and means no diffusion; '
        'for pure advection choose None.'))
    self._alignLabelColumns()


async def _df22_accept(self):
    if self._ui.specificationMethod.currentData() is None:
        from widgets.async_message_box import AsyncMessageBox as _Box
        await _Box().information(self, self.tr('Input Error'), self.tr(
            'Choose a diffusivity specification method: None (pure advection), Constant (enter D) or '
            'Laminar and Turbulent Viscosity (enter both coefficients). OpenFOAM v13 has no default.'))
        return
    inner = getattr(_accept_before_df22, '__wrapped__', None)
    if inner is not None:
        await inner(self)
    else:
        _accept_before_df22(self)


UserDefinedScalarDialog.__init__ = _df22_init
UserDefinedScalarDialog._setSpecificationMethod = _df22_setSpecificationMethod
UserDefinedScalarDialog._alignLabelColumns = _gw6_alignLabelColumns
UserDefinedScalarDialog._accept = UserDefinedScalarDialog._df22_accept = qasync.asyncSlot()(_df22_accept)

# GW.7 t5: keep the wrapped __init__'s annotations, which typing.get_type_hints reads (FF-0770, as panel_layout.wrapInit).
import functools  # noqa: E402
functools.update_wrapper(_df22_init, _init_before_df22)
