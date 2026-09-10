# -*- coding: utf-8 -*-
from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

from foamflow.coredb.coredb import CoreDB, nsmap
from foamflow.coredb.libdb import E, xmlToStr


EXPRESSIONS_XPATH = '/expressions'
EXPRESSION_XPATH = '/expressions/expression'


def _expressionXPath(uuid):
    return f'{EXPRESSION_XPATH}[uuid="{uuid}"]'


@dataclass
class ExpressionConfiguration:
    uuid: UUID
    name: str
    expressionText: str
    dimensions: str = '[0 0 0 0 0 0 0]'
    fieldName: str = ''
    region: str = ''

    @classmethod
    def new(cls):
        uuid = uuid4()
        return ExpressionConfiguration(uuid, ExpressionManager.newName(), '0')

    @staticmethod
    def fromElement(e):
        return ExpressionConfiguration(
            uuid=UUID(e.find('uuid', namespaces=nsmap).text),
            name=e.find('name', namespaces=nsmap).text,
            expressionText=e.find('expressionText', namespaces=nsmap).text or '',
            dimensions=e.find('dimensions', namespaces=nsmap).text or '[0 0 0 0 0 0 0]',
            fieldName=e.find('fieldName', namespaces=nsmap).text or '',
            region=xmlToStr(e.find('region', namespaces=nsmap).text),
        )

    def toElement(self):
        return E('expression',
                 E('uuid', self.uuid),
                 E('name', self.name),
                 E('expressionText', self.expressionText),
                 E('dimensions', self.dimensions),
                 E('fieldName', self.fieldName),
                 E('region', self.region))


class ExpressionManager:
    @staticmethod
    def newName():
        i = 1
        name = 'expression-1'
        while ExpressionManager.isExistingName(name):
            i += 1
            name = f'expression-{i}'
        return name

    @staticmethod
    def ensureBranch():
        if not CoreDB().exists(EXPRESSIONS_XPATH):
            CoreDB().addElement('/configuration', E('expressions'))

    @staticmethod
    def isExistingName(name):
        return CoreDB().exists(f'expressions/expression[name="{name}"]')

    @staticmethod
    def getExpressions():
        if not CoreDB().exists(EXPRESSIONS_XPATH):
            return []
        return [ExpressionConfiguration.fromElement(e) for e in CoreDB().getElements(EXPRESSION_XPATH)]

    @staticmethod
    def addExpression(data: ExpressionConfiguration):
        # CoreDB writes must run inside a transaction (require_transaction).
        with CoreDB():
            ExpressionManager.ensureBranch()
            CoreDB().addElement(EXPRESSIONS_XPATH, data.toElement())

    @staticmethod
    def updateExpression(data: ExpressionConfiguration):
        with CoreDB():
            ExpressionManager.ensureBranch()
            CoreDB().replaceElement(_expressionXPath(data.uuid), data.toElement())

    @staticmethod
    def removeExpression(uuid):
        with CoreDB():
            if CoreDB().exists(EXPRESSIONS_XPATH):
                CoreDB().removeElement(_expressionXPath(uuid))
