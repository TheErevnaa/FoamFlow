#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import Enum, auto
from uuid import UUID

from PySide6.QtCore import QCoreApplication
from lxml import etree

from lxml.builder import ElementMaker


ns = 'https://foamflow.org'
nsmap = {'': ns}


class DBError(Enum):
    OUT_OF_RANGE    = auto()
    INTEGER_ONLY    = auto()
    FLOAT_ONLY      = auto()
    REFERENCED      = auto()
    EMPTY           = auto()


class ValueException(Exception):
    def __init__(self, error: DBError, xpath, note):
        super().__init__(error, note or xpath)


def getElement(parent, xpath):
    return parent.find(xpath, namespaces=nsmap)


def getElements(parent, xpath):
    return parent.findall(xpath, namespaces=nsmap)


def removeElement(parent, xpath):
    element = getElement(parent, xpath)
    element.getparent().remove(element)


def getText(parent, xpath):
    return getElement(parent, xpath).text


def setText(parent, xpath, value):
    getElement(parent, xpath).text = value


def getAttribute(element, name):
    return element.get(name)


def createElement(xml):
    return etree.fromstring(xml)


def dbErrorToMessage(exception: ValueException):
    if not isinstance(exception, ValueException):
        # FF-H1045: a schema refusal (lxml DocumentInvalid) carries no DBError.
        return validationErrorToMessage(exception)
    if isinstance(exception, RefusedValue):
        # FF-H1046: the refusal text already names the address, the value
        # and the allowed set; prefix the field's label when one is known.
        return f'{exception.note}: {exception}' if exception.note else str(exception)
    error, name = exception.args
    if error == DBError.OUT_OF_RANGE:
        return QCoreApplication.translate('CoreDBError', '{0} is out of range.').format(name)
    elif error == DBError.INTEGER_ONLY:
        return QCoreApplication.translate('CoreDBError', '{0} must be a integer.').format(name)
    elif error == DBError.FLOAT_ONLY:
        return QCoreApplication.translate('CoreDBError', '{0} must be a float.').format(name)
    elif error == DBError.REFERENCED:
        return QCoreApplication.translate('CoreDBError', '{0} is referenced by other configurations.').format(name)
    else:
        return QCoreApplication.translate('CoreDBError', '{0} is invalid. {1}').format(name, error)


def xmlToBool(text):
    assert text == 'true' or text == 'false'
    return text == 'true'


def boolToXml(value: bool) -> str:
    return 'true' if value else 'false'


def xmlToStr(text):
    return '' if text is None else text


def handle_bool(builder, value: bool) -> str:
    return boolToXml(value)


def handleEnum(builder, value: Enum) -> str:
    return value.value


def toStr(builder, value) -> str:
    return str(value)


E = ElementMaker(namespace=ns, typemap={
    bool: handle_bool,
    Enum: handleEnum,
    UUID: toStr
})


class ElementEnum(Enum):
    def toElement(self, tag:str):
        return E(tag, self.value)


def validationErrorToMessage(exception) -> str:
    """The user-facing text for a refused value: `ValueException` or `DocumentInvalid`.

    A `ValueException` gets `dbErrorToMessage`. Anything else -- lxml's
    `DocumentInvalid` from `assertValid` -- carries no DBError, so the
    message names the schema complaint itself (its first line): a refusal
    always says something instead of unwinding the sitting in silence.
    """
    if isinstance(exception, ValueException):
        return dbErrorToMessage(exception)
    detail = (str(exception).strip().splitlines() or [''])[0]
    text = QCoreApplication.translate(
        'CoreDBError', 'The settings could not be saved: a value is not valid '
                       'for its setting. Nothing was changed.')
    return f'{text}\n\n{detail}' if detail else text


# What `CoreDB._xmlSchema.assertValid` raises when a written value passes
# `CoreDB.validate` and still breaks the schema. It shares no base with
# ValueException but Exception, so a save path names both: catching only
# ValueException let a DocumentInvalid unwind the sitting with no message
# (FF-0014, NaN row).
DocumentInvalid = etree.DocumentInvalid


class RefusedValue(ValueException, ValueError):
    """FF-H1046: a string value the schema's enumeration or pattern refuses.

    `CoreDB.validate` raised a plain ValueError for these, and the dialog
    save handlers catch `(ValueException, DocumentInvalid)`, so the refusal
    unwound the async `_accept`, the transaction rolled back and the user
    saw nothing. It is a ValueException so those handlers show it, and
    still a ValueError so the callers that catch ValueError keep working.
    `args` is (message, label) like ValueException's (error, label), so a
    generic `'{0} is invalid. {1}'` formatter still names both.
    """
    def __init__(self, message: str, xpath, note=None):
        super().__init__(message, xpath, note)
        self.message = message
        self.xpath = xpath
        self.note = note

    def __str__(self):
        return self.message


# FF-0330: "must be an integer" (it read "must be a integer"); every other error
# keeps the text above.
_dbErrorToMessageAIntegerText = dbErrorToMessage


def dbErrorToMessage(exception: ValueException):  # noqa: F811
    if (isinstance(exception, ValueException) and not isinstance(exception, RefusedValue)
            and len(exception.args) == 2 and exception.args[0] == DBError.INTEGER_ONLY):
        return QCoreApplication.translate('CoreDBError', '{0} must be an integer.').format(exception.args[1])
    return _dbErrorToMessageAIntegerText(exception)


dbErrorToMessage.__wrapped__ = _dbErrorToMessageAIntegerText
