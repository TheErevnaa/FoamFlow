#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.base.constants import FieldType
from foamflow.base.field import Field
from foamflow.openfoam.solver_field import getAvailableFields


def loadFieldsComboBox(fieldComboBox, includeCoordinate=False):
    for field in getAvailableFields(includeCoordinate):
        fieldComboBox.addItem(field.text, field)


def connectFieldsToComponents(fieldComboBox, componentComboBox):
    def updateComponentComboBox():
        field: Field = fieldComboBox.currentData()
        if field and field.type == FieldType.VECTOR:
            componentComboBox.setEnabled(True)
            componentComboBox.setCurrentIndex(0)
        else:
            componentComboBox.setEnabled(False)

    fieldComboBox.currentIndexChanged.connect(updateComponentComboBox)
    updateComponentComboBox()

# W4 REP D-1: the report dialogs' field list (static pressure p next to p_rgh).
def loadReportFieldsComboBox(fieldComboBox, includeCoordinate=False):
    from foamflow.openfoam.solver_field import reportFields
    for field in reportFields(includeCoordinate):
        fieldComboBox.addItem(field.text, field)


def loadMonitorFieldsComboBox(fieldComboBox, includeCoordinate=False):
    # X1a: a Surface / Volume monitor also reports a saved expression (surfaceFieldValue and
    # volFieldValue read any registered vol field; the expression's coded FO runs first).
    loadReportFieldsComboBox(fieldComboBox, includeCoordinate)
    from foamflow.base.expression.expression import ExpressionManager
    from foamflow.base.field import ExpressionField
    for x in ExpressionManager.getExpressions():
        field = ExpressionField(x.uuid)
        fieldComboBox.addItem(field.text, field)
